"""Squabbit admin and placeholder API surfaces."""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main  # noqa: E402
from src import db  # noqa: E402


def run(coro):
    return asyncio.run(coro)


CAYDEN = "636300639814549513"


class SquabbitAdminApiTest(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.addCleanup(lambda: os.path.exists(self.path) and os.remove(self.path))
        run(db.init_db(self.path))
        main.DB_PATH = self.path
        main.GUILD_ID = "g1"

        async def user(token):
            return {"id": token.removeprefix("token-"), "display_name": "Admin"}

        async def admin(uid):
            return uid in ("1", CAYDEN)

        main.fetch_discord_user = user
        main.fetch_admin_status = admin
        from fastapi.testclient import TestClient
        self.client = TestClient(main.app)
        self.client.__enter__()
        self.addCleanup(lambda: self.client.__exit__(None, None, None))
        self.tid = run(db.create_tournament(
            self.path, "g1", "Sawgrass", "stroke", 18, "Course",
            ",".join(["4"] * 18), None, "1", start_date="2099-01-10",
            end_date="2099-01-15", league="protour",
            rounds=[{}, {}]))
        run(db.upsert_player(self.path, "1", "Admin"))
        run(db.set_golfplus_handle(self.path, "1", "AdminAce"))
        self.placeholder = run(db.ensure_league_placeholder(
            self.path, "g1", "protour", "Unknown Ace", self.tid))
        run(db.upsert_imported_score(
            self.path, self.tid, 1, f"solo:{self.placeholder['id']}",
            "solo", "Unknown Ace", -3, placeholder_id=self.placeholder["id"]))

    def h(self, uid="1"):
        return {"Authorization": f"Bearer token-{uid}"}

    def test_players_leaderboard_and_admin_corrections(self):
        r = self.client.get(f"/api/tournaments/{self.tid}/players",
                            headers=self.h())
        self.assertEqual(r.status_code, 200, r.text)
        ph = next(p for p in r.json()["players"] if p["is_placeholder"])
        self.assertIsNone(ph["discord_id"])

        r = self.client.get(f"/api/tournaments/{self.tid}/leaderboard",
                            headers=self.h())
        self.assertEqual(r.status_code, 200, r.text)
        row = r.json()["standings"][0]
        self.assertTrue(row["is_placeholder"])
        self.assertEqual(row["rounds"][0]["source"], "Squabbit")

        self.assertEqual(self.client.get(
            f"/api/tournaments/{self.tid}/squabbit-admin",
            headers=self.h("2")).status_code, 403)
        r = self.client.put(
            f"/api/tournaments/{self.tid}/squabbit-source", headers=self.h(),
            json={"url": "https://app.squabbitgolf.com/w/tournament/x",
                  "enabled": True})
        self.assertEqual(r.status_code, 200, r.text)
        score = r.json()["imported_scores"][0]
        r = self.client.patch(
            f"/api/tournaments/{self.tid}/imported-scores/{score['id']}",
            headers=self.h(), json={"to_par": -4, "locked": True})
        self.assertEqual(r.json()["imported_scores"][0]["to_par"], -4)

        pid = self.placeholder["id"]
        r = self.client.post(
            f"/api/tournaments/{self.tid}/placeholders/{pid}/claim",
            headers=self.h(), json={"discord_id": "1"})
        self.assertEqual(r.status_code, 200, r.text)
        # Unlinking is Cayden's option alone (2026-12-13): another
        # full admin neither sees the option nor can call the endpoint.
        r = self.client.get(
            f"/api/tournaments/{self.tid}/squabbit-admin", headers=self.h())
        self.assertFalse(r.json()["can_unlink_placeholders"])
        r = self.client.post(
            f"/api/tournaments/{self.tid}/placeholders/{pid}/undo",
            headers=self.h())
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(
            run(db.get_league_placeholder(self.path, pid))["status"],
            "claimed")
        r = self.client.get(
            f"/api/tournaments/{self.tid}/squabbit-admin",
            headers=self.h(CAYDEN))
        self.assertTrue(r.json()["can_unlink_placeholders"])
        r = self.client.post(
            f"/api/tournaments/{self.tid}/placeholders/{pid}/undo",
            headers=self.h(CAYDEN))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["placeholders"][0]["status"], "active")

    def test_cayden_unlink_sticks_restores_standings_and_reverses(self):
        # An exact-name identity auto-claims; Cayden's unlink must not
        # be silently re-claimed by the next sync/startup sweep, the
        # placeholder ranks with its imported score again, and a
        # deliberate re-link still works.
        ident = run(db.ensure_league_placeholder(
            self.path, "g1", "protour", "ExactAce", self.tid,
            auto_match=False))
        run(db.upsert_imported_score(
            self.path, self.tid, 1, f"solo:{ident['id']}", "solo",
            "ExactAce", -5, placeholder_id=ident["id"]))
        run(db.upsert_player(self.path, "10", "ExactAce"))
        run(db.set_golfplus_handle(self.path, "10", "ExactAce"))
        ident = run(db.get_league_placeholder(self.path, ident["id"]))
        self.assertEqual((ident["status"], ident["claimed_by"]),
                         ("claimed", "10"))

        r = self.client.post(
            f"/api/tournaments/{self.tid}/placeholders/{ident['id']}/undo",
            headers=self.h("2"))
        self.assertEqual(r.status_code, 403, r.text)
        r = self.client.post(
            f"/api/tournaments/{self.tid}/placeholders/{ident['id']}/undo",
            headers=self.h(CAYDEN))
        self.assertEqual(r.status_code, 200, r.text)
        run(db.auto_claim_league_placeholders(self.path))
        ident = run(db.get_league_placeholder(self.path, ident["id"]))
        self.assertEqual((ident["status"], ident["claimed_by"]),
                         ("active", None))
        r = self.client.get(f"/api/tournaments/{self.tid}/leaderboard",
                            headers=self.h())
        row = next(x for x in r.json()["standings"]
                   if x.get("placeholder_id") == ident["id"])
        self.assertTrue(row["is_placeholder"])
        self.assertIsNone(row["discord_id"])
        self.assertEqual(row["to_par"], -5)

        r = self.client.post(
            f"/api/tournaments/{self.tid}/placeholders/{ident['id']}/claim",
            headers=self.h(), json={"discord_id": "10"})
        self.assertEqual(r.status_code, 200, r.text)
        ident = run(db.get_league_placeholder(self.path, ident["id"]))
        self.assertEqual((ident["status"], ident["claimed_by"]),
                         ("claimed", "10"))

    def test_accessible_net_correction_reawards_points_and_purse(self):
        # Cayden 2026-12-11: Squabbit applies Accessible handicaps, so
        # its net score is official. A gross-only player earns neither
        # points nor purse, and an admin net correction to a completed
        # event re-awards its official points.
        tid = run(db.create_tournament(
            self.path, "g1", "Southwind", "stroke", 18, "Course",
            ",".join(["4"] * 17 + ["3"]), None, "1",
            start_date="2099-01-10", end_date="2099-01-15",
            league="ggaccessible", rounds=[{}, {}], purse=1000))
        season = run(db.create_season(self.path, "g1", "A", "1",
                                      league="ggaccessible"))
        run(db.add_tournament_to_season(self.path, season, tid))
        run(db.set_squabbit_source(
            self.path, tid, "https://app.squabbitgolf.com/w/tournament/x"))
        scores = {}
        for pid, handle, net in (("10", "NetAlpha", (-1, -1)),
                                 ("11", "NetBravo", (2, 2))):
            run(db.upsert_player(self.path, pid, handle))
            run(db.set_golfplus_handle(self.path, pid, handle))
            ident = run(db.ensure_league_placeholder(
                self.path, "g1", "ggaccessible", handle, tid))
            self.assertEqual(ident["claimed_by"], pid)
            for rn, to_par in enumerate(net, 1):
                run(db.upsert_imported_score(
                    self.path, tid, rn, f"solo:{ident['id']}", "solo",
                    handle, to_par, placeholder_id=ident["id"],
                    player_discord_id=pid))
            scores[pid] = {r["round_number"]: r for r in
                           run(db.list_imported_scores(self.path, tid))
                           if r["player_discord_id"] == pid}
        # Best straight strokes in the field, but no Squabbit net.
        run(db.upsert_player(self.path, "12", "GrossOnly"))
        run(db.set_golfplus_handle(self.path, "12", "GrossOnly"))
        for rn in (1, 2):
            run(db.upsert_scorecard(self.path, tid, "12", None, None,
                                    [3] * 18, "verified", round_number=rn))
        r = self.client.get(f"/api/tournaments/{tid}/leaderboard",
                            headers=self.h())
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([row["discord_id"] for row in r.json()["standings"]],
                         ["10", "11"])
        self.assertEqual(r.json()["pending"], [])

        run(db.set_tournament_status(self.path, tid, "completed"))
        rows = run(main.lr.final_standings_points(self.path, tid))
        run(db.record_final_standings_points(self.path, season, tid, rows))
        standings = run(db.get_season_standings(self.path, season))
        self.assertEqual([(s["discord_id"], s["total_points"])
                          for s in standings],
                         [("10", rows[0]["points"]),
                          ("11", rows[1]["points"])])

        # Correcting Bravo's net R1 makes Bravo the winner; the patch
        # re-awards points and the (not yet paid) purse follows the
        # corrected net positions, gross-only still earning nothing.
        r = self.client.patch(
            f"/api/tournaments/{tid}/imported-scores/{scores['11'][1]['id']}",
            headers=self.h(), json={"to_par": -10, "locked": True})
        self.assertEqual(r.status_code, 200, r.text)
        standings = run(db.get_season_standings(self.path, season))
        self.assertEqual([s["discord_id"] for s in standings], ["11", "10"])
        self.assertEqual(standings[0]["total_points"], rows[0]["points"])
        earnings = {pid: run(db.get_wallet_earnings(self.path, pid))
                    for pid in ("10", "11", "12")}
        self.assertEqual(earnings["12"], [])
        self.assertGreater(earnings["11"][0]["amount"],
                           earnings["10"][0]["amount"])


if __name__ == "__main__":
    unittest.main()
