"""Hulk31 -> Hulk0331 link script (Cayden, 2026-12-13)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..",
                                "tools"))

import link_hulk31 as hulk  # noqa: E402
import setup_squabbit_placeholders as setup  # noqa: E402
from src import db  # noqa: E402
from test_squabbit import PARS  # noqa: E402

GUILD = setup.GUILD_ID


class LinkHulk31Test(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "test.db")
        self._db_path = setup.DB_PATH
        setup.DB_PATH = self.path
        await db.init_db(self.path)
        self.tids = {}
        for league in ("ggaccessible", "protour", "gga_teams"):
            self.tids[league] = await db.create_tournament(
                self.path, GUILD, f"{league} event", "stroke", 18,
                "Course", PARS, None, "admin", start_date="2099-01-10",
                end_date="2099-01-15", league=league, rounds=[{}, {}])

    async def asyncTearDown(self):
        setup.DB_PATH = self._db_path
        self.tmp.cleanup()

    async def _player(self):
        await db.upsert_player(self.path, "hulk", "Fatboy")
        await db.set_golfplus_handle(self.path, "hulk", "Hulk0331")

    async def _hulk31(self, league, scores=()):
        ident = await db.ensure_league_placeholder(
            self.path, GUILD, league, "Hulk31", self.tids[league],
            auto_match=False)
        for rn, to_par in enumerate(scores, 1):
            await db.upsert_imported_score(
                self.path, self.tids[league], rn, f"solo:{ident['id']}",
                "solo", "Hulk31", to_par, placeholder_id=ident["id"])
        return ident

    async def test_no_player_changes_nothing(self):
        ident = await self._hulk31("ggaccessible", scores=(4,))
        self.assertEqual(
            await hulk.link(),
            ["HULK player=none stop=no_Hulk0331_player changed=false"])
        row = await db.get_league_placeholder(self.path, ident["id"])
        self.assertEqual((row["status"], row["claimed_by"]),
                         ("active", None))
        self.assertIsNone((await db.list_imported_scores(
            self.path, self.tids["ggaccessible"]))[0]["player_discord_id"])

    async def test_links_existing_leagues_only_and_reruns(self):
        await self._player()
        access = await self._hulk31("ggaccessible", scores=(4, 7))
        pro = await self._hulk31("protour")
        # No Teams Hulk31: none is invented.
        lines = await hulk.link()
        self.assertEqual(lines, [
            "HULK player=found handle=Hulk0331",
            "LEAGUE ggaccessible=claimed scores=2",
            "LEAGUE protour=claimed scores=0",
            "LEAGUE gga_teams=none scores=0",
        ])
        for ident in (access, pro):
            row = await db.get_league_placeholder(self.path, ident["id"])
            self.assertEqual((row["status"], row["claimed_by"],
                              row["match_method"]),
                             ("claimed", "hulk", "admin_confirmed"))
        scores = await db.list_imported_scores(
            self.path, self.tids["ggaccessible"])
        self.assertEqual({s["player_discord_id"] for s in scores},
                         {"hulk"})
        self.assertEqual(await hulk.link(), lines)

    async def test_other_league_conflict_skipped_not_merged(self):
        await self._player()
        await self._hulk31("ggaccessible")
        teams_hulk31 = await self._hulk31("gga_teams")
        own = await db.ensure_league_placeholder(
            self.path, GUILD, "gga_teams", "Hulk0331",
            self.tids["gga_teams"], auto_match=False)
        await db.claim_league_placeholder(self.path, own["id"], "hulk")
        lines = await hulk.link()
        self.assertIn("LEAGUE ggaccessible=claimed scores=0", lines)
        self.assertIn(
            "LEAGUE gga_teams=conflict_separate_identity scores=0", lines)
        row = await db.get_league_placeholder(self.path, teams_hulk31["id"])
        self.assertEqual(row["status"], "active")

    async def test_primary_conflict_stops_unchanged(self):
        await self._player()
        await db.upsert_player(self.path, "other", "Other")
        ident = await self._hulk31("ggaccessible")
        pro = await self._hulk31("protour")
        await db.claim_league_placeholder(self.path, ident["id"], "other")
        self.assertEqual(
            await hulk.link(),
            ["HULK player=found"
             " stop=ggaccessible_conflict_claimed_by_other"
             " changed=false"])
        row = await db.get_league_placeholder(self.path, pro["id"])
        self.assertEqual(row["status"], "active")


if __name__ == "__main__":
    unittest.main()
