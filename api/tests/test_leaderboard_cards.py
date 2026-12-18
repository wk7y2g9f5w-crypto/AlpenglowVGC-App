"""Round columns + tappable read-only scorecards (Cayden 2026-12-14).

The card endpoint resolves through the same ranking helpers as the
leaderboard, so these tests pin the two together: whatever the board
counts opens, whatever it keeps back (hidden pending Teams card,
GGAccessible app-only gross, live handicap partial) 404s, Squabbit
never grows invented holes, and no private field — shots, hole times,
witnesses, tee-time ids, who submitted/verified, timestamps — ever
rides a public card.
"""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main  # noqa: E402
from src import db  # noqa: E402


def run(coro):
    return asyncio.run(coro)


PARS = ",".join(["4"] * 18)  # par 72
BANNED_KEYS = {
    "id", "shots", "hole_shots", "hole_times", "hole_times_json",
    "witness_name", "submitted_by", "verified_by", "created_by",
    "holes_json", "x", "y", "lie", "putts",
}


class LeaderboardCardApiTest(unittest.TestCase):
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

        async def stats(user_id):
            return None  # Golf+ down: locks use what is on file

        main.fetch_discord_user = user
        main.fetch_admin_status = admin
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
                   rounds=None, course="TPC Sawgrass", pars=PARS,
                   **kw):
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
            scores, status, submitted_by=kw.pop("submitted_by", "777777"),
            round_number=rn,
            witness_name=kw.pop("witness_name", "Secret Witness"), **kw))

    def board(self, tid):
        r = self.client.get(f"/api/tournaments/{tid}/leaderboard",
                            headers=self.h())
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def get_card(self, tid, rn, **params):
        return self.client.get(
            f"/api/tournaments/{tid}/rounds/{rn}/leaderboard-card",
            headers=self.h(), params=params)

    def card_ok(self, tid, rn, **params):
        r = self.get_card(tid, rn, **params)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assert_private(body)
        return body

    def assert_private(self, body):
        """No id, timestamp, witness, shot, or who-did-it anywhere."""
        def walk(node):
            if isinstance(node, dict):
                for k, v in node.items():
                    self.assertNotIn(k, BANNED_KEYS, k)
                    self.assertFalse(k.endswith("_id"), k)
                    self.assertFalse(k.endswith("_at"), k)
                    self.assertNotIn("witness", k)
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)
        walk(body)
        dump = json.dumps(body)
        self.assertNotIn("Secret Witness", dump)
        self.assertNotIn("777777", dump)

    # -- solo ---------------------------------------------------------
    def test_solo_verified_awaiting_witness_and_live(self):
        tid = self.tournament(rounds=[
            {"tee_position": "back", "pin_position": "black",
             "wind_strength": "severe"},
            {"tee_position": "middle", "pin_position": "white",
             "wind_strength": "low"},
            {}])
        self.player("10", "AlphaAce")
        self.player("11", "LiveLou")
        r1 = [3, 4, 4, 5, 4, 4, 3, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 3]
        card_id = self.card(tid, "10", 1, r1)
        # Plant the private stuff a public card must strip.
        run(db.set_hole_shots(self.path, card_id, 1, [
            {"x": 0.123, "y": 0.456, "lie": "fairway", "putts": 2}]))
        self.card(tid, "10", 2, [4] * 18, "pending", awaiting_witness=True)
        self.card(tid, "11", 1, [3, 4, 5, 4, 4, 3, 4] + [None] * 11,
                  "in_progress")

        rows = {r["discord_id"]: r for r in self.board(tid)["standings"]}
        self.assertEqual([d["to_par"] for d in rows["10"]["rounds"]],
                         [-2, 0, None])

        body = self.card_ok(tid, 1, discord_id="10")
        self.assertEqual(body["course"], "TPC Sawgrass")
        self.assertEqual(body["round_number"], 1)
        self.assertEqual(body["pars"], [4] * 18)
        self.assertEqual(body["setup"]["tee_position"], "back")
        self.assertIn("Back tees", body["setup"]["label"])
        self.assertIn("Severe wind", body["setup"]["label"])
        self.assertEqual(body["official"]["to_par"], -2)
        (c,) = body["cards"]
        self.assertEqual(c["kind"], "app")
        self.assertEqual(c["status"], "verified")
        self.assertEqual(c["scores"], r1)
        self.assertEqual((c["out_total"], c["in_total"], c["total"],
                          c["to_par"], c["thru"]), (35, 35, 70, -2, 18))
        self.assertNotIn("0.123", json.dumps(body))  # tracked shot

        body = self.card_ok(tid, 2, discord_id="10")
        self.assertEqual(body["cards"][0]["status"], "awaiting_witness")
        self.assertEqual(body["setup"]["wind_strength"], "low")

        # Live: score already on the board, so the card opens, and
        # to-par is against the 7 holes entered — never all 18.
        body = self.card_ok(tid, 1, discord_id="11")
        (c,) = body["cards"]
        self.assertEqual(c["status"], "in_progress")
        self.assertEqual((c["thru"], c["total"], c["to_par"]), (7, 27, -1))
        self.assertEqual((c["out_total"], c["in_total"]), (27, None))
        self.assertEqual(body["official"]["thru"], 7)

        # Unplayed, unknown round, unknown player, bad selectors.
        self.assertEqual(self.get_card(tid, 3, discord_id="10").status_code,
                         404)
        self.assertEqual(self.get_card(tid, 9, discord_id="10").status_code,
                         404)
        self.assertEqual(self.get_card(tid, 1, discord_id="99").status_code,
                         404)
        self.assertEqual(self.get_card(tid, 1).status_code, 422)
        self.assertEqual(self.get_card(
            tid, 1, discord_id="10", team_id=3).status_code, 422)
        self.assertEqual(self.get_card(tid, 1, team_id=3).status_code, 404)

    def test_squabbit_only_and_placeholder_never_invent_holes(self):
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

        body = self.card_ok(tid, 1, discord_id="10")
        (c,) = body["cards"]
        self.assertEqual(c["kind"], "squabbit")
        self.assertIsNone(c["scores"])
        self.assertEqual(c["note"],
                         "Squabbit score, no hole-by-hole card in the app")
        self.assertEqual((c["total"], c["to_par"]), (69, -3))
        self.assertEqual(body["official"]["source"], "Squabbit")

        body = self.card_ok(tid, 1, placeholder_id=ph["id"])
        self.assertTrue(body["subject"]["is_placeholder"])
        self.assertEqual(body["subject"]["display_name"], "Unknown Ace")
        self.assertEqual(body["cards"][0]["kind"], "squabbit")
        self.assertEqual(body["cards"][0]["to_par"], -5)

    def test_accessible_app_card_beside_official_net_app_only_hidden(self):
        tid = self.tournament(name="Accessible", league="ggaccessible",
                              rounds=[{}, {}])
        run(db.set_squabbit_source(
            self.path, tid, "https://app.squabbitgolf.com/w/tournament/x"))
        self.player("10", "NetNina")
        self.player("11", "GrossOnly")
        run(db.upsert_imported_score(
            self.path, tid, 1, "solo:10", "solo", "NetNina", 3,
            player_discord_id="10"))
        gross = [5] * 8 + [4] * 10  # 80
        self.card(tid, "10", 1, gross)
        self.card(tid, "11", 1, [3] * 18)

        self.assertEqual([r["discord_id"]
                          for r in self.board(tid)["standings"]], ["10"])
        body = self.card_ok(tid, 1, discord_id="10")
        # Official stays Squabbit's net; the holes are labelled hers.
        self.assertEqual((body["official"]["to_par"],
                          body["official"]["source"]), (3, "Squabbit"))
        (c,) = body["cards"]
        self.assertEqual(c["kind"], "app")
        self.assertEqual(c["label"], "Player's app card")
        self.assertEqual((c["scores"], c["total"], c["to_par"]),
                         (gross, 80, 8))
        # A gross-only player is not on the board, so no card either.
        self.assertEqual(self.get_card(tid, 1, discord_id="11").status_code,
                         404)

    def test_handicap_mode_gross_minus_strokes_equals_net(self):
        setup = {"tee_position": "back", "pin_position": "black",
                 "wind_strength": "low"}
        tid = self.tournament(
            name="Accessible", league="ggaccessible", course="TPC Southwind",
            pars=",".join(["4"] * 17 + ["3"]), rounds=[setup, setup])
        run(db.set_adjusted_par_override(
            self.path, "TPC Southwind", "back", "black", "low", "pro", 77.5))
        run(db.set_tournament_scoring_mode(self.path, tid,
                                           "alpenglow_handicap"))
        self.player("10", "HandicapHank")
        run(db.set_tournament_handicap(self.path, tid, "10", 10.0, "admin"))
        gross = [5] * 8 + [4] * 10  # 80 on par 71
        self.card(tid, "10", 1, gross)
        self.card(tid, "10", 2, [4] * 6 + [None] * 12, "in_progress")

        body = self.card_ok(tid, 1, discord_id="10")
        self.assertEqual(body["scoring_mode"], "alpenglow_handicap")
        (c,) = body["cards"]
        self.assertEqual(c["scores"], gross)
        self.assertEqual(c["total"], 80)  # holes are gross
        self.assertEqual(c["handicap"], {
            "gross_total": 80, "strokes": 17, "net_total": 63,
            "net_to_par": -8, "handicap": 10.0, "adjusted_par": 77.5})
        self.assertEqual(body["official"]["to_par"], -8)
        # Whole-round strokes can't apply to a live partial: unranked
        # on the board, no card here.
        self.assertEqual(self.get_card(tid, 2, discord_id="10").status_code,
                         404)

    def test_dnf_keeps_and_opens_rounds_played(self):
        today = date.today()

        def window(end_offset):
            end = today + timedelta(days=end_offset)
            return {"start_date": (end - timedelta(days=4)).isoformat(),
                    "end_date": end.isoformat()}

        tid = self.tournament(
            rounds=[window(-10), window(-3), window(10)],
            start_date=(today - timedelta(days=14)).isoformat(),
            end_date=(today + timedelta(days=10)).isoformat())
        self.player("10", "FinishedFran")
        self.player("11", "DnfDan")
        self.player("12", "NoShowNed")
        self.card(tid, "10", 1, [4] * 18)
        self.card(tid, "10", 2, [4] * 18)
        self.card(tid, "11", 1, [3] + [4] * 17)  # -1, then missed R2
        run(db.register_player(self.path, tid, "12"))
        ph = run(db.ensure_league_placeholder(
            self.path, "g1", "protour", "Gone Golfer", tid))
        run(db.upsert_imported_score(
            self.path, tid, 1, f"solo:{ph['id']}", "solo", "Gone Golfer",
            2, placeholder_id=ph["id"]))

        b = self.board(tid)
        self.assertEqual([r["discord_id"] for r in b["standings"]], ["10"])
        dnf = {r["discord_id"] or r["display_name"]: r for r in b["dnf"]}
        dan = dnf["11"]
        self.assertEqual(dan["missed_round"], 2)
        self.assertEqual([d["to_par"] for d in dan["rounds"]],
                         [-1, None, None])
        self.assertEqual((dan["total"], dan["to_par"],
                          dan["rounds_played"]), (71, -1, 1))
        # Nothing counted still gets a dash cell per round.
        self.assertEqual([d["total"] for d in dnf["12"]["rounds"]],
                         [None, None, None])
        self.assertEqual(dnf["Gone Golfer"]["rounds"][0]["to_par"], 2)

        body = self.card_ok(tid, 1, discord_id="11")
        self.assertEqual(body["cards"][0]["total"], 71)
        self.assertEqual(self.get_card(tid, 2, discord_id="11").status_code,
                         404)
        body = self.card_ok(tid, 1, placeholder_id=ph["id"])
        self.assertEqual(body["cards"][0]["kind"], "squabbit")

    # -- teams --------------------------------------------------------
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

    def test_teams_scramble_shared_and_singles_pending_hidden(self):
        tid = self.teams_tournament()
        for pid in ("10", "11", "12", "20", "21", "22"):
            self.player(pid)
        raiders = self.team(tid, "Raiders", ["10", "11", "12"])
        scramble = [3] * 12 + [4] * 6  # 60
        self.card(tid, None, 1, scramble, team_id=raiders)
        self.card(tid, "10", 2, [4] * 18, team_id=raiders)
        # Awaiting verification: the board counts nothing for this
        # slot, so the sheet must not show its score or holes.
        self.card(tid, "11", 2, [9] * 18, "pending", team_id=raiders)
        # Only a pending scramble: scoreless on the board, no card.
        bills = self.team(tid, "Bills", ["20", "21", "22"])
        self.card(tid, None, 1, [3] * 18, "pending", team_id=bills)

        body = self.card_ok(tid, 1, team_id=raiders)
        self.assertEqual(body["format"], "scramble")
        self.assertEqual(body["subject"]["display_name"], "Raiders")
        (c,) = body["cards"]
        self.assertEqual((c["scores"], c["total"], c["to_par"]),
                         (scramble, 60, -12))

        body = self.card_ok(tid, 2, team_id=raiders)
        self.assertEqual(body["format"], "strokeplay")
        self.assertEqual((body["official"]["posted"],
                          body["official"]["roster_size"],
                          body["official"]["partial"]), (1, 3, True))
        self.assertEqual([c["kind"] for c in body["cards"]],
                         ["app", "missing", "missing"])
        self.assertEqual(body["cards"][0]["total"], 72)
        for c in body["cards"][1:]:
            self.assertIsNone(c["scores"])
            self.assertIsNone(c["total"])
            self.assertIsNone(c["status"])
        self.assertNotIn("162", json.dumps(body))  # pending 9s
        self.assertNotIn("9, 9", json.dumps(body))

        self.assertEqual(self.get_card(tid, 1, team_id=bills).status_code,
                         404)
        # A member's player selector on the scramble round resolves to
        # their team's shared card (Cayden, 2026-12-18: tapping a
        # player score anywhere opens the relevant card). A player on
        # no team still 404s.
        body = self.card_ok(tid, 1, discord_id="10")
        self.assertEqual(body["format"], "scramble")
        self.assertEqual(body["subject"]["display_name"], "Raiders")
        self.assertEqual(self.get_card(tid, 1, discord_id="99").status_code,
                         404)

    def test_teams_squabbit_scramble_live_and_placeholder_single(self):
        tid = self.teams_tournament()
        self.player("10", "LiveLou")
        self.player("11", "MissingMoe")
        colts = self.team(tid, "Colts", ["10", "11"])
        run(db.add_team_placeholder(self.path, colts, "Squabbit Sue"))
        ident = run(db.ensure_league_placeholder(
            self.path, "g1", "gga_teams", "Squabbit Sue", tid,
            auto_match=False))
        run(db.upsert_imported_score(
            self.path, tid, 1, f"team:{colts}", "team", "Colts", -10,
            team_id=colts))
        self.card(tid, "10", 2, [3, 4, 4] + [None] * 15, "in_progress",
                  team_id=colts)
        run(db.upsert_imported_score(
            self.path, tid, 2, f"team_player:{ident['id']}", "team_player",
            "Squabbit Sue", 4, team_id=colts,
            placeholder_id=ident["id"]))

        body = self.card_ok(tid, 1, team_id=colts)
        (c,) = body["cards"]
        self.assertEqual((c["kind"], c["to_par"], c["scores"]),
                         ("squabbit", -10, None))
        self.assertEqual(c["note"],
                         "Squabbit score, no hole-by-hole card in the app")

        body = self.card_ok(tid, 2, team_id=colts)
        self.assertEqual([c["kind"] for c in body["cards"]],
                         ["app", "missing", "squabbit"])
        live = body["cards"][0]
        self.assertEqual((live["status"], live["thru"], live["to_par"]),
                         ("in_progress", 3, -1))
        sue = body["cards"][2]
        self.assertTrue(sue["is_placeholder"])
        self.assertEqual((sue["display_name"], sue["to_par"],
                          sue["scores"]), ("Squabbit Sue", 4, None))

    def test_best_ball_counted_member_cards_pending_hidden(self):
        tid = self.tournament(name="Best Ball", fmt="best_ball",
                              rounds=[{}])
        for pid in ("10", "11", "12"):
            self.player(pid)
        team_id = self.team(tid, "Pair", ["10", "11", "12"])
        self.card(tid, "10", 1, [3] + [4] * 17, team_id=team_id)
        self.card(tid, "11", 1, [9] * 18, "pending", team_id=team_id)
        body = self.card_ok(tid, 1, team_id=team_id)
        self.assertEqual(body["official"]["to_par"], -1)
        self.assertEqual([c["kind"] for c in body["cards"]],
                         ["app", "missing", "missing"])
        self.assertNotIn("162", json.dumps(body))

    def test_match_play_has_no_round_card(self):
        tid = self.tournament(name="Match", fmt="match", rounds=[{}])
        self.player("10")
        self.assertEqual(self.get_card(tid, 1, discord_id="10").status_code,
                         404)


if __name__ == "__main__":
    unittest.main()
