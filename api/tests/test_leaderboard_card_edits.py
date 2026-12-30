"""Admin scorecard editing from the leaderboard sheet (Cayden
2026-12-30).

Tapping a leaderboard score opens the read-only sheet; admins get an
editor on the app cards behind it. These tests pin the contract:

- the PUT resolves through the same path as the GET, so the edit
  lands on the card the board counts, and totals/to-par follow;
- non-admins get 403 — the gate is server-side, never a client flag;
- a completed tournament's card can be corrected, but season points
  and purse payouts (locked in at completion) do not move;
- a Squabbit score has no holes and no edit path here;
- a posted (pending/verified) card stays complete, and an edit based
  on stale scores (expected_scores mismatch) is refused.
"""
import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main  # noqa: E402
from src import db  # noqa: E402


def run(coro):
    return asyncio.run(coro)


PARS = ",".join(["4"] * 18)  # par 72


class LeaderboardCardEditApiTest(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.addCleanup(
            lambda: os.path.exists(self.path) and os.remove(self.path))
        run(db.init_db(self.path))
        main.DB_PATH = self.path
        main.GUILD_ID = "g1"

        async def user(token):
            return {"id": token.removeprefix("token-"), "display_name": "A"}

        async def admin(uid):
            return uid == "1"

        async def crew(uid):
            return uid == "1"

        async def stats(user_id):
            return None  # Golf+ down: locks use what is on file

        main.fetch_discord_user = user
        main.fetch_admin_status = admin
        main.fetch_crew_status = crew
        main.fetch_golfplus_pro_stats = stats
        from fastapi.testclient import TestClient
        self.client = TestClient(main.app)
        self.client.__enter__()
        self.addCleanup(lambda: self.client.__exit__(None, None, None))
        run(db.upsert_player(self.path, "1", "Admin"))

    # -- helpers ------------------------------------------------------
    def h(self, uid="1"):
        return {"Authorization": f"Bearer token-{uid}"}

    def tournament(self, name="ProTour", fmt="stroke", league="protour",
                   rounds=None, course="TPC Sawgrass", pars=PARS, **kw):
        return run(db.create_tournament(
            self.path, "g1", name, fmt, 18, course, pars, None, "1",
            start_date=kw.pop("start_date", "2099-01-10"),
            end_date=kw.pop("end_date", "2099-01-20"), league=league,
            rounds=rounds if rounds is not None else [{}, {}, {}], **kw))

    def player(self, pid, handle=None):
        run(db.upsert_player(self.path, pid, f"Real {pid}"))
        run(db.set_golfplus_handle(self.path, pid, handle or f"P{pid}"))

    def card(self, tid, pid, rn, scores, status="verified", team_id=None,
             **kw):
        return run(db.upsert_scorecard(
            self.path, tid, pid, team_id, kw.pop("tee_time_id", None),
            scores, status, submitted_by="777777", round_number=rn, **kw))

    def board(self, tid):
        r = self.client.get(f"/api/tournaments/{tid}/leaderboard",
                            headers=self.h())
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def get_card(self, tid, rn, uid="1", **params):
        return self.client.get(
            f"/api/tournaments/{tid}/rounds/{rn}/leaderboard-card",
            headers=self.h(uid), params=params)

    def put_card(self, tid, rn, uid="1", **body):
        return self.client.put(
            f"/api/tournaments/{tid}/rounds/{rn}/leaderboard-card",
            headers=self.h(uid), json=body)

    def edit(self, tid, rn, scores, uid="1", **body):
        body["scores"] = scores
        return self.put_card(tid, rn, uid=uid, **body)

    # -- solo stroke --------------------------------------------------
    def test_admin_edit_updates_card_and_leaderboard(self):
        tid = self.tournament()
        self.player("10", "AlphaAce")
        r1 = [3, 4, 4, 5, 4, 4, 3, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 3]  # 70
        card_id = self.card(tid, "10", 1, r1)

        body = self.get_card(tid, 1, discord_id="10").json()
        self.assertTrue(body["can_edit"])
        self.assertFalse(body["tournament_finished"])
        body = self.get_card(tid, 1, uid="2", discord_id="10").json()
        self.assertFalse(body["can_edit"])

        new = [3, 4, 4, 5, 4, 4, 3, 4, 4, 4, 4, 4, 4, 4, 4, 4, 3, 3]  # 69
        r = self.edit(tid, 1, new, discord_id="10", expected_scores=r1)
        self.assertEqual(r.status_code, 200, r.text)
        (c,) = r.json()["cards"]
        self.assertEqual((c["scores"], c["total"], c["to_par"]),
                         (new, 69, -3))

        row = run(db.get_scorecard(self.path, card_id))
        self.assertEqual(json.loads(row["holes_json"]), new)
        self.assertEqual((row["total"], row["status"]), (69, "verified"))

        rows = {r_["discord_id"]: r_ for r_ in self.board(tid)["standings"]}
        self.assertEqual(rows["10"]["rounds"][0]["to_par"], -3)
        self.assertEqual(rows["10"]["total"], 69)

    def test_non_admin_edit_is_forbidden(self):
        tid = self.tournament()
        self.player("10", "AlphaAce")
        self.card(tid, "10", 1, [4] * 18)
        r = self.edit(tid, 1, [3] * 18, uid="2", discord_id="10")
        self.assertEqual(r.status_code, 403, r.text)
        r = self.client.put(
            f"/api/tournaments/{tid}/rounds/1/leaderboard-card",
            json={"discord_id": "10", "scores": [3] * 18})
        self.assertEqual(r.status_code, 401, r.text)
        row = run(db.get_scorecards(self.path, tid))[0]
        self.assertEqual(row["total"], 72)  # untouched

    def test_edit_validation(self):
        tid = self.tournament()
        self.player("10", "AlphaAce")
        self.card(tid, "10", 1, [4] * 18)
        # Wrong length.
        r = self.edit(tid, 1, [4] * 17, discord_id="10")
        self.assertEqual(r.status_code, 422, r.text)
        # Blanking a hole of a posted card.
        r = self.edit(tid, 1, [4] * 17 + [None], discord_id="10")
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"], "scorecard_incomplete")
        # Out-of-range score.
        r = self.edit(tid, 1, [16] + [4] * 17, discord_id="10")
        self.assertEqual(r.status_code, 422, r.text)
        # Stale editor: the card moved since it was opened.
        r = self.edit(tid, 1, [3] * 18, discord_id="10",
                      expected_scores=[5] * 18)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "card_changed")
        # Selector discipline matches the GET.
        r = self.put_card(tid, 1, scores=[3] * 18)
        self.assertEqual(r.status_code, 422, r.text)
        r = self.put_card(tid, 1, scores=[3] * 18, discord_id="10",
                          team_id=3)
        self.assertEqual(r.status_code, 422, r.text)
        # Card index off the sheet.
        r = self.edit(tid, 1, [3] * 18, discord_id="10", card_index=4)
        self.assertEqual(r.status_code, 404, r.text)

    def test_live_partial_card_can_stay_partial(self):
        tid = self.tournament()
        self.player("11", "LiveLou")
        self.card(tid, "11", 1, [3, 4, 5, 4, 4, 3, 4] + [None] * 11,
                  "in_progress")
        new = [3, 4, 5, 4, 4, 3, 3] + [None] * 11
        r = self.edit(tid, 1, new, discord_id="11")
        self.assertEqual(r.status_code, 200, r.text)
        (c,) = r.json()["cards"]
        self.assertEqual((c["status"], c["thru"], c["total"]),
                         ("in_progress", 7, 26))

    # -- completed tournaments: points and purse stay put -------------
    def _points_and_purse_snapshot(self, tid):
        con = sqlite3.connect(self.path)
        try:
            points = con.execute(
                "SELECT season_id, tournament_id, player_discord_id,"
                " position, points FROM season_points"
                " WHERE tournament_id = ? ORDER BY player_discord_id",
                (tid,)).fetchall()
            ph_points = con.execute(
                "SELECT season_id, tournament_id, placeholder_id,"
                " position, points FROM placeholder_season_points"
                " WHERE tournament_id = ? ORDER BY placeholder_id",
                (tid,)).fetchall()
            purse = con.execute(
                "SELECT player_discord_id, amount, type, tournament_id"
                " FROM wallet_ledger WHERE tournament_id = ?"
                " ORDER BY player_discord_id", (tid,)).fetchall()
        finally:
            con.close()
        return points, ph_points, purse

    def test_completed_tournament_edit_moves_board_only(self):
        tid = self.tournament(
            name="Purse Open", start_date="2026-10-03",
            end_date="2026-10-10", purse=10000, rounds=[{}])
        season_id = run(db.create_season(self.path, "g1", "Season 1", "1"))
        run(db.add_tournament_to_season(self.path, season_id, tid))
        self.player("10", "WinnerWendy")
        self.player("11", "SecondSue")
        tt_id = run(db.create_tee_time(
            self.path, tid, "past flight", "2026-10-03T15:30:00+00:00",
            4, "10", None))
        run(db.join_tee_time(self.path, tt_id, "10"))
        run(db.join_tee_time(self.path, tt_id, "11"))
        run(db.start_tournament_tee_time(self.path, tt_id, "10"))
        self.card(tid, "10", 1, [4] * 18, tee_time_id=tt_id)          # 72
        self.card(tid, "11", 1, [4] * 17 + [8], tee_time_id=tt_id)    # 76

        r = self.client.post(f"/api/tournaments/{tid}/complete",
                             headers=self.h("1"))
        self.assertEqual(r.status_code, 200, r.text)
        before = self._points_and_purse_snapshot(tid)
        self.assertTrue(before[0], "completion awarded season points")
        self.assertTrue(before[2], "completion paid the purse")
        balances_before = {
            pid: run(db.get_wallet_balance(self.path, pid))
            for pid in ("10", "11")}

        body = self.get_card(tid, 1, discord_id="11").json()
        self.assertTrue(body["tournament_finished"])
        self.assertTrue(body["can_edit"])

        # Sue's card is corrected to a 70 — she now "won" the board.
        r = self.edit(tid, 1, [4] * 16 + [3, 3], discord_id="11")
        self.assertEqual(r.status_code, 200, r.text)
        rows = self.board(tid)["standings"]
        self.assertEqual([r_["discord_id"] for r_ in rows], ["11", "10"])
        self.assertEqual(rows[0]["total"], 70)

        # Points and purse are exactly as completion left them.
        self.assertEqual(self._points_and_purse_snapshot(tid), before)
        self.assertEqual(
            {pid: run(db.get_wallet_balance(self.path, pid))
             for pid in ("10", "11")}, balances_before)
        standings = run(db.get_season_standings(self.path, season_id))
        self.assertEqual(
            {r_["discord_id"]: r_["total_points"] for r_ in standings},
            {"10": 100, "11": 90})

    def test_past_end_date_flags_tournament_finished(self):
        tid = self.tournament(start_date="2020-01-01",
                              end_date="2020-01-10")
        self.player("10", "AlphaAce")
        self.card(tid, "10", 1, [4] * 18)
        body = self.get_card(tid, 1, discord_id="10").json()
        self.assertTrue(body["tournament_finished"])

    # -- Squabbit: no holes, no edit path ------------------------------
    def test_squabbit_score_has_no_edit_path(self):
        tid = self.tournament()
        self.player("10", "SquabbitSam")
        run(db.upsert_imported_score(
            self.path, tid, 1, "solo:10", "solo", "SquabbitSam", -3,
            player_discord_id="10"))
        ph = run(db.ensure_league_placeholder(
            self.path, "g1", "protour", "Unknown Ace", tid))
        run(db.upsert_imported_score(
            self.path, tid, 1, f"solo:{ph['id']}", "solo", "Unknown Ace",
            -5, placeholder_id=ph["id"]))

        r = self.edit(tid, 1, [4] * 18, discord_id="10")
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "squabbit_no_holes")
        r = self.edit(tid, 1, [4] * 18, placeholder_id=ph["id"])
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "squabbit_no_holes")

    # -- teams shapes ---------------------------------------------------
    def teams_tournament(self):
        return self.tournament(
            name="GGA Teams W1", fmt="mixed", league="gga_teams",
            team_scoring="cumulative",
            rounds=[{"format": "scramble"}, {"format": "strokeplay"}])

    def team(self, tid, name, pids):
        team_id = run(db.create_team(self.path, tid, name, "1"))
        for pid in pids:
            run(db.add_team_member(self.path, team_id, pid))
        return team_id

    def test_teams_scramble_and_singles_edits(self):
        tid = self.teams_tournament()
        for pid in ("10", "11", "12"):
            self.player(pid)
        raiders = self.team(tid, "Raiders", ["10", "11", "12"])
        scramble = [3] * 12 + [4] * 6  # 60
        self.card(tid, None, 1, scramble, team_id=raiders)
        self.card(tid, "10", 2, [4] * 18, team_id=raiders)
        # Awaiting verification: hidden on the sheet, no edit path.
        self.card(tid, "11", 2, [9] * 18, "pending", team_id=raiders)

        # Shared scramble card, via the team tap.
        fixed = [5] + scramble[1:]  # 62
        r = self.edit(tid, 1, fixed, team_id=raiders, card_index=0,
                      expected_scores=scramble)
        self.assertEqual(r.status_code, 200, r.text)
        (c,) = r.json()["cards"]
        self.assertEqual((c["scores"], c["total"]), (fixed, 62))

        # Singles sheet: index 0 is the one posted card; the hidden
        # pending slot is "missing" and refuses edits.
        r = self.edit(tid, 2, [3] * 18, team_id=raiders, card_index=1)
        self.assertEqual(r.status_code, 404, r.text)
        r = self.edit(tid, 2, [3] + [4] * 17, team_id=raiders,
                      card_index=0)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["cards"][0]["total"], 71)
        self.assertEqual(body["official"]["total"], 71)

        # The same member card through the player tap (Singles board).
        r = self.edit(tid, 2, [3, 3] + [4] * 16, discord_id="10")
        self.assertEqual(r.status_code, 200, r.text)
        (c,) = r.json()["cards"]
        self.assertEqual(c["total"], 70)

    def test_best_ball_member_card_edit(self):
        tid = self.tournament(name="Best Ball", fmt="best_ball",
                              rounds=[{}])
        for pid in ("10", "11", "12"):
            self.player(pid)
        team_id = self.team(tid, "Pair", ["10", "11", "12"])
        self.card(tid, "10", 1, [3] + [4] * 17, team_id=team_id)  # 71
        self.card(tid, "11", 1, [9] * 18, "pending", team_id=team_id)

        r = self.edit(tid, 1, [5] + [4] * 17, team_id=team_id,
                      card_index=0)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["cards"][0]["total"], 73)
        # Best ball now counts the 5 on hole 1: team to-par +1.
        self.assertEqual(body["official"]["to_par"], 1)
        # The hidden pending member stays missing and uneditable.
        r = self.edit(tid, 1, [3] * 18, team_id=team_id, card_index=1)
        self.assertEqual(r.status_code, 404, r.text)


if __name__ == "__main__":
    unittest.main()
