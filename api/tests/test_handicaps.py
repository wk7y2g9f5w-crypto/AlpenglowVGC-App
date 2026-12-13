"""Alpenglow course-adjusted handicaps + Squabbit comparison (2026-12-13)."""
import asyncio
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main  # noqa: E402
from src import db, scoring_logic as sl  # noqa: E402


def run(coro):
    return asyncio.run(coro)


class FormulaTest(unittest.TestCase):
    def test_approved_southwind_examples(self):
        f = sl.course_handicap_strokes
        self.assertEqual([f(h, 71, 77.5) for h in (10, 20, 0, -6)],
                         [17, 28, 7, 0])

    def test_under_par_shrinks_and_half_rounding(self):
        f = sl.course_handicap_strokes
        self.assertLess(f(20, 72, 66), 20 - 6 + 1)  # scaled down, not just -6
        self.assertEqual(f(20, 72, 66), 12)
        self.assertEqual(f(0, 71, 77.5), 7)      # 6.5 -> 7
        self.assertEqual(f(0, 72, 70.5), -1)     # -1.5 -> -1 (.5 up)
        self.assertEqual(f(-6, 72, 72), -6)      # plus handicap, neutral


class HandicapApiTest(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.addCleanup(lambda: os.path.exists(self.path) and os.remove(self.path))
        run(db.init_db(self.path))
        main.DB_PATH = self.path
        main.GUILD_ID = "g1"
        self.golfplus = {}  # golf_user_id -> handicap; absent = Golf+ down

        async def user(token):
            return {"id": token.removeprefix("token-"), "display_name": "A"}

        async def admin(uid):
            return uid == "1"

        async def stats(user_id):
            return ({"handicap": self.golfplus[user_id]}
                    if user_id in self.golfplus else None)

        main.fetch_discord_user = user
        main.fetch_admin_status = admin
        main.fetch_golfplus_pro_stats = stats
        from fastapi.testclient import TestClient
        self.client = TestClient(main.app)
        self.client.__enter__()
        self.addCleanup(lambda: self.client.__exit__(None, None, None))
        today = date.today()
        self.tid = run(db.create_tournament(
            self.path, "g1", "Accessible", "stroke", 18, "TPC Southwind",
            ",".join(["4"] * 17 + ["3"]), None, "1",
            start_date=today.isoformat(),
            end_date=(today + timedelta(days=20)).isoformat(),
            league="ggaccessible", green_speed="pro",
            rounds=[{"tee_position": "back", "pin_position": "black",
                     "wind_strength": "low"}] * 2, purse=1000))
        run(db.set_adjusted_par_override(
            self.path, "TPC Southwind", "back", "black", "low", "pro", 77.5))

    def h(self, uid="1"):
        return {"Authorization": f"Bearer token-{uid}"}

    def player(self, pid, handicap=None, golf_id=None, card=None, register=True):
        run(db.upsert_player(self.path, pid, f"P{pid}"))
        run(db.set_golfplus_handle(self.path, pid, f"P{pid}"))
        if handicap is not None:
            run(db.save_gate_profile(
                self.path, "g1", pid, f"P{pid}", golf_id or int(pid) + 1000,
                handicap, ["ggaccessible"]))
        if register:
            run(db.register_player(self.path, self.tid, pid))
        if card is not None:
            for rn, total in enumerate(card, 1):
                holes = [4] * 18
                holes[0] += total - 72
                run(db.upsert_scorecard(self.path, self.tid, pid, None, None,
                                        holes, "verified", round_number=rn))

    def board(self):
        r = self.client.get(f"/api/tournaments/{self.tid}/leaderboard",
                            headers=self.h())
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def switch(self, mode="alpenglow_handicap"):
        return self.client.put(f"/api/tournaments/{self.tid}/scoring-mode",
                               headers=self.h(), json={"mode": mode})

    def test_default_unchanged_then_net_ranking_points_and_corrections(self):
        self.player("10", 10.0, card=(80, 80))    # net 63+63
        self.player("11", -6.0, card=(70, 70))    # net 70+70
        self.player("12", None, card=(60, 60))    # no handicap
        b = self.board()
        self.assertEqual(b["scoring_mode"], "standard")
        self.assertEqual(b["standings"][0]["discord_id"], "12")  # gross
        self.assertEqual(self.switch().status_code, 200)
        b = self.board()
        self.assertEqual([(r["discord_id"], r["total"], r["gross_total"])
                          for r in b["standings"]],
                         [("10", 126, 160), ("11", 140, 140)])
        rows = run(main.lr.final_standings_points(self.path, self.tid))
        self.assertEqual([r["player_discord_id"] for r in rows], ["10", "11"])
        # Admin enters the missing handicap: 12 now ranks and wins.
        r = self.client.put(f"/api/tournaments/{self.tid}/handicaps/12",
                            headers=self.h(), json={"handicap": 0})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.board()["standings"][0]["discord_id"], "12")
        # Correcting the adjusted par recalculates (neutral setup).
        self.client.put(f"/api/tournaments/{self.tid}/adjusted-par",
                        headers=self.h(),
                        json={"round_number": 1, "adjusted_par": 71})
        row = next(r for r in self.board()["standings"]
                   if r["discord_id"] == "10")
        self.assertEqual(row["rounds"][0]["total"], 70)  # 80 - 10

    def test_lock_fresh_fallback_and_idempotent(self):
        self.player("10", 10.0, golf_id=5010)
        self.player("11", 5.0, golf_id=5011)  # Golf+ down -> last known
        self.golfplus[5010] = 12.5
        self.switch()
        locks = run(db.list_tournament_handicaps(self.path, self.tid))
        self.assertEqual((locks["10"]["handicap"], locks["10"]["source"]),
                         (12.5, "golfplus"))
        self.assertEqual((locks["11"]["handicap"], locks["11"]["source"]),
                         (5.0, "last_known"))
        self.golfplus[5010] = 99
        self.board()  # locked: never moves on its own
        self.assertEqual(run(db.list_tournament_handicaps(
            self.path, self.tid))["10"]["handicap"], 12.5)

    def test_squabbit_excluded_completed_protected_missing_par(self):
        self.player("10", 10.0, card=(80, 80))
        run(db.set_squabbit_source(
            self.path, self.tid, "https://app.squabbitgolf.com/w/tournament/x"))
        run(db.upsert_imported_score(
            self.path, self.tid, 1, "solo:x", "solo", "P10", -20,
            player_discord_id="10"))
        self.switch()
        self.assertEqual(self.board()["standings"][0]["total"], 126)
        # Missing adjusted par fails safe: unranked, admin sees it.
        run(db.clear_adjusted_par_override(
            self.path, "TPC Southwind", "back", "black", "low", "pro"))
        seeded = run(db.get_adjusted_par(
            self.path, "TPC Southwind", "back", "black", "low", "pro"))[0]
        if seeded is None:
            self.assertEqual(self.board()["standings"], [])
        run(db.set_tournament_status(self.path, self.tid, "completed"))
        self.switch("standard")
        r = self.switch()
        self.assertEqual(r.status_code, 409)

    def test_missing_adjusted_par_unknown_course(self):
        today = date.today()
        tid = run(db.create_tournament(
            self.path, "g1", "Nowhere", "stroke", 18, "No Such Course",
            ",".join(["4"] * 18), None, "1", start_date=today.isoformat(),
            end_date=(today + timedelta(days=20)).isoformat(),
            league="ggaccessible", rounds=[{}]))
        run(db.upsert_player(self.path, "10", "P10"))
        run(db.save_gate_profile(self.path, "g1", "10", "P10", 5010, 10.0,
                                 ["ggaccessible"]))
        run(db.register_player(self.path, tid, "10"))
        run(db.upsert_scorecard(self.path, tid, "10", None, None, [4] * 18,
                                "verified", round_number=1))
        self.client.put(f"/api/tournaments/{tid}/scoring-mode",
                        headers=self.h(), json={"mode": "alpenglow_handicap"})
        r = self.client.get(f"/api/tournaments/{tid}/leaderboard",
                            headers=self.h())
        self.assertEqual(r.json()["standings"], [])
        admin = self.client.get(f"/api/tournaments/{tid}/handicap-admin",
                                headers=self.h()).json()
        self.assertIsNone(admin["rounds"][0]["adjusted_par"])

    def test_comparison_only_app_cards_official_unchanged(self):
        self.player("10", 10.0, card=(80, 80))
        self.player("11", 5.0)  # Squabbit only
        run(db.set_squabbit_source(
            self.path, self.tid, "https://app.squabbitgolf.com/w/tournament/x"))
        for pid, net in (("10", 3), ("11", -2)):
            for rn in (1, 2):
                run(db.upsert_imported_score(
                    self.path, self.tid, rn, f"solo:{pid}", "solo", f"P{pid}",
                    net, player_discord_id=pid))
        b = self.board()
        self.assertTrue(b["comparison"])
        self.assertEqual([r["discord_id"] for r in b["standings"]],
                         ["11", "10"])  # Squabbit order, untouched
        rows = {r["discord_id"]: r for r in b["standings"]}
        self.assertIsNone(rows["11"]["comparison_net_to_par"])  # dash
        # Ours: (80 - 17 - 71) x2 = -16
        self.assertEqual(rows["10"]["comparison_net_to_par"], -16)
        pts = run(main.lr.final_standings_points(self.path, self.tid))
        self.assertEqual([r["player_discord_id"] for r in pts], ["11", "10"])


if __name__ == "__main__":
    unittest.main()
