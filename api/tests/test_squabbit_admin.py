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
            return uid == "1"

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
        r = self.client.post(
            f"/api/tournaments/{self.tid}/placeholders/{pid}/undo",
            headers=self.h())
        self.assertEqual(r.json()["placeholders"][0]["status"], "active")


if __name__ == "__main__":
    unittest.main()
