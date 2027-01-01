"""Week 6 Teams Squabbit link script (Cayden, 2027-01-01)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..",
                                "tools"))

import link_week6_squabbit as week6  # noqa: E402
import setup_squabbit_placeholders as setup  # noqa: E402
from src import db  # noqa: E402
from test_squabbit import PARS, teams_page  # noqa: E402

GUILD = setup.GUILD_ID
TEAMS = [f"Team{i:02d}" for i in range(1, 13)]
PLAYERS = [f"Player{i:02d}" for i in range(1, 37)]


def page(teams=TEAMS, players=PLAYERS):
    return teams_page(
        [(name, ["-", "-"]) for name in teams],
        [(name, ["-", "-"]) for name in players] + [("StrayMan", ["-", "-"])])


class LinkWeek6SquabbitTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "test.db")
        self._db_path = setup.DB_PATH
        setup.DB_PATH = self.path
        await db.init_db(self.path)
        rounds = [{"tee_position": "back", "pin_position": "white",
                   "wind_strength": "moderate", "format": "scramble"},
                  {"tee_position": "middle", "pin_position": "red",
                   "wind_strength": "moderate", "format": "strokeplay"}]
        self.tid = await db.create_tournament(
            self.path, GUILD, "Fazio Canyon", "mixed", 18, "Fazio Canyon",
            PARS, None, "admin", start_date="2027-01-02",
            end_date="2027-01-07", league="gga_teams",
            team_scoring="cumulative", rounds=rounds)
        await db._execute(
            self.path,
            "INSERT INTO seasons (id, guild_id, name, league, created_by,"
            " created_at) VALUES (8, ?, 'GGA Teams Season 1',"
            " 'gga_teams', 'admin', ?)", (GUILD, db.utcnow_iso()))
        await db.add_tournament_to_season(self.path, 8, self.tid)
        # Rosters exactly as the fake page carries them.
        for i, name in enumerate(TEAMS):
            team = await db.create_team(self.path, self.tid, name, "admin")
            for ph in PLAYERS[i * 3:(i + 1) * 3]:
                await db.add_team_placeholder(self.path, team, ph)
        # A neighbouring event with a source that must stay untouched.
        self.other = await db.create_tournament(
            self.path, GUILD, "Alpine", "mixed", 18, "Alpine",
            PARS, None, "admin", start_date="2026-12-26",
            end_date="2026-12-31", league="gga_teams",
            team_scoring="cumulative", rounds=rounds)
        await db.set_squabbit_source(
            self.path, self.other,
            "https://app.squabbitgolf.com/w/tournament/9ks0nrqTaUL", True)
        # The production id guard is 60; the seeded tournament carries
        # a temp id, so point the guard at it (restored in tearDown).
        self._expected_id = week6.EXPECTED_ID
        week6.EXPECTED_ID = self.tid
        self.page = page()

    async def asyncTearDown(self):
        week6.EXPECTED_ID = self._expected_id
        setup.DB_PATH = self._db_path
        self.tmp.cleanup()

    async def fetch(self, url):
        self.assertEqual(url, week6.URL)
        return self.page

    async def test_dry_run_plans_and_writes_nothing(self):
        lines = await week6.link(fetch=self.fetch)
        self.assertIn("WEEK6", lines[0])
        self.assertIn("source_before=none", lines[0])
        self.assertIn("PLAN state=would_attach", lines[1])
        self.assertIn("page_teams=12", lines[1])
        self.assertIn("page_players=37", lines[1])
        self.assertIn("changed=false", lines[1])
        self.assertIsNone(await db.get_squabbit_source(self.path, self.tid))

    async def test_apply_attaches_syncs_and_rerun_already_done(self):
        lines = await week6.link(apply=True, fetch=self.fetch)
        self.assertIn("LINK state=attached", lines[1])
        self.assertIn("enabled=1", lines[1])
        self.assertIn("in_poll=true", lines[1])
        self.assertIn("course_unchanged=true", lines[1])
        self.assertIn("other_configs_unchanged=true", lines[2])
        self.assertIn("UNMATCHED1 StrayMan", lines[-1])
        source = await db.get_squabbit_source(self.path, self.tid)
        self.assertEqual(source["url"], week6.URL)
        self.assertTrue(source["enabled"])
        again = await week6.link(apply=True, fetch=self.fetch)
        self.assertIn("state=already_done", again[1])
        self.assertIn("changed=false", again[1])
        dry = await week6.link(fetch=self.fetch)
        self.assertIn("state=already_done", dry[1])

    async def test_unexpected_id_stops(self):
        week6.EXPECTED_ID = self.tid + 1000
        lines = await week6.link(apply=True, fetch=self.fetch)
        self.assertIn("stop=unexpected_id", lines[0])
        self.assertIsNone(await db.get_squabbit_source(self.path, self.tid))

    async def test_different_source_stops(self):
        await db.set_squabbit_source(
            self.path, self.tid,
            "https://app.squabbitgolf.com/w/tournament/other", True)
        lines = await week6.link(apply=True, fetch=self.fetch)
        self.assertIn("stop=unexpected_source", lines[0])
        source = await db.get_squabbit_source(self.path, self.tid)
        self.assertTrue(source["url"].endswith("/other"))

    async def test_unusable_page_stops(self):
        async def bad_fetch(url):
            return page(teams=TEAMS[:2], players=PLAYERS[:3])
        lines = await week6.link(apply=True, fetch=bad_fetch)
        self.assertIn("stop=page_unusable", lines[0])
        self.assertIsNone(await db.get_squabbit_source(self.path, self.tid))


if __name__ == "__main__":
    unittest.main()
