"""Cliffs Teams Squabbit backfill (Cayden, 2026-12-15).

Week 2 was never linked, so its past leaderboard was empty. The
backfill syncs it once and leaves the source paused; it completes
nothing, awards no points, pays no purse, and touches no other event.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..",
                                "tools"))

import backfill_cliffs_squabbit as cliffs  # noqa: E402
import setup_squabbit_placeholders as setup  # noqa: E402
from src import db  # noqa: E402
from test_squabbit import PARS, table, teams_page  # noqa: E402

GUILD = setup.GUILD_ID
PAGE = teams_page(
    [("Raiders", ["-14", "-"]), ("Bills", ["-15", "-"])],
    [("Alumec", ["-14", "-2"]), ("Azmonsoon", ["-", "-4"]),
     ("Gtimes2", ["-14", "-2"]), ("Almost Neo", ["-15", "+11"]),
     ("Deetz", ["-15", "-9"]), ("Ephraim Israel", ["-15", "-4"]),
     ("SandTrap", ["-", "-"])])


class BackfillCliffsSquabbitTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "test.db")
        self._db_path = setup.DB_PATH
        setup.DB_PATH = self.path
        await db.init_db(self.path)
        rounds = [
            {"tee_position": "back", "pin_position": "white",
             "wind_strength": "moderate", "format": "scramble",
             "start_date": "2026-12-05", "end_date": "2026-12-07"},
            {"tee_position": "middle", "pin_position": "red",
             "wind_strength": "moderate", "format": "strokeplay",
             "start_date": "2026-12-08", "end_date": "2026-12-10"}]
        self.cliffs = await db.create_tournament(
            self.path, GUILD, "Cliffs", "mixed", 18, "Cliffs", PARS, None,
            "admin", start_date="2026-12-05", end_date="2026-12-10",
            league="gga_teams", team_scoring="cumulative", rounds=rounds)
        await db._execute(
            self.path,
            "INSERT INTO seasons (id, guild_id, name, league, created_by,"
            " created_at) VALUES (8, ?, 'GGA Teams Season 1',"
            " 'gga_teams', 'admin', ?)", (GUILD, db.utcnow_iso()))
        await db.add_tournament_to_season(self.path, 8, self.cliffs)
        # A live neighbour whose source config must not move.
        self.te_arai = await db.create_tournament(
            self.path, GUILD, "Te Arai North", "mixed", 18, "Te Arai North",
            PARS, None, "admin", start_date="2026-12-12",
            end_date="2026-12-17", league="gga_teams",
            team_scoring="cumulative", rounds=rounds)
        await db.set_squabbit_source(
            self.path, self.te_arai,
            "https://app.squabbitgolf.com/w/tournament/pX2uYMyE0Ia", True)
        await db.upsert_player(self.path, "alumec", "Alumec")
        await db.set_golfplus_handle(self.path, "alumec", "Alumec")
        for name, placeholders in (
                ("Raiders", ["Azmonsoon", "Gtimes2"]),
                ("Bills", ["Almost Neo", "Deetz", "Ephraim Israel"])):
            team = await db.create_team(self.path, self.cliffs, name, "admin")
            for ph in placeholders:
                await db.add_team_placeholder(self.path, team, ph)
            if name == "Raiders":
                await db.add_team_member(self.path, team, "alumec")

    async def asyncTearDown(self):
        setup.DB_PATH = self._db_path
        self.tmp.cleanup()

    def fetch_of(self, page):
        async def fetch(url):
            self.assertEqual(url, cliffs.URL)
            return page
        return fetch

    async def scored(self):
        return {(r["source_name"], r["round_number"]): r["to_par"]
                for r in await db.list_imported_scores(self.path, self.cliffs)
                if r["to_par"] is not None and not r["suppressed"]}

    async def test_backfill_paused_no_points_and_rerun_keeps_lock(self):
        lines = await cliffs.backfill(fetch=self.fetch_of(PAGE))
        self.assertIn("season=8", lines[0])
        self.assertIn("source_before=none enabled=none imported_rows=0"
                      " app_cards=0 points_rows=0 purse_rows=0", lines[0])
        self.assertEqual(
            lines[1],
            f"BACKFILL state=attached_paused url={cliffs.URL} enabled=0"
            f" status={(await db.get_tournament(self.path, self.cliffs))['status']}")
        self.assertIn("SYNC teams=2 players=7 matched_players=6"
                      " r1_scores=2 r2_scores=6 imported_rows=8"
                      " app_cards=0 points_rows=0 purse_rows=0"
                      " error=none other_sources=1"
                      " other_configs_unchanged=true", lines[2])
        self.assertEqual(lines[3], "UNMATCHED1 SandTrap")
        self.assertNotEqual(
            (await db.get_tournament(self.path, self.cliffs))["status"],
            "completed")
        source = await db.get_squabbit_source(self.path, self.cliffs)
        self.assertEqual((source["url"], source["enabled"]),
                         (cliffs.URL, 0))
        # Paused means the regular poll never sees it.
        polled = [s["tournament_id"]
                  for s in await db.list_squabbit_sources(self.path)]
        self.assertNotIn(self.cliffs, polled)

        # An admin correction, locked, survives a re-run; no duplicates.
        alumec = next(r for r in await db.list_imported_scores(
            self.path, self.cliffs) if r["source_name"] == "Alumec")
        await db.admin_update_imported_score(
            self.path, alumec["id"], to_par=-3, locked=True)
        again = await cliffs.backfill(fetch=self.fetch_of(PAGE))
        self.assertIn("state=already_attached", again[1])
        self.assertIn("enabled=0", again[1])
        self.assertIn("imported_rows=8", again[2])
        self.assertEqual((await self.scored())[("Alumec", 2)], -3)
        self.assertEqual(len(await self.scored()), 8)

    async def test_unexpected_source_stops_unchanged(self):
        other = "https://app.squabbitgolf.com/w/tournament/other"
        await db.set_squabbit_source(self.path, self.cliffs, other, True)
        lines = await cliffs.backfill(fetch=self.fetch_of(PAGE))
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].endswith(
            "stop=unexpected_source changed=false"))
        source = await db.get_squabbit_source(self.path, self.cliffs)
        self.assertEqual((source["url"], source["enabled"]), (other, 1))
        self.assertEqual(await db.list_imported_scores(self.path, self.cliffs),
                         [])

    async def test_page_that_is_not_teams_stops_unchanged(self):
        solo = table([("Alumec", ["-2", "-4"])])
        lines = await cliffs.backfill(fetch=self.fetch_of(solo))
        self.assertEqual(len(lines), 1)
        self.assertIn("stop=page_unusable changed=false", lines[0])
        self.assertIsNone(await db.get_squabbit_source(self.path,
                                                       self.cliffs))
        self.assertEqual(await db.list_imported_scores(self.path, self.cliffs),
                         [])


if __name__ == "__main__":
    unittest.main()
