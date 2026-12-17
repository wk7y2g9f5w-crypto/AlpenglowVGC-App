"""League handicap shadow trial activation (Cayden, 2026-12-16)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..",
                                "tools"))

import activate_league_handicap_trial as trial  # noqa: E402
import setup_squabbit_placeholders as setup  # noqa: E402
from src import db  # noqa: E402

PARS = ",".join(["4"] * 18)


class ActivateTrialTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "test.db")
        self._db_path = setup.DB_PATH
        setup.DB_PATH = self.path
        await db.init_db(self.path)
        self.season = await db.create_season(
            self.path, setup.GUILD_ID, "GGAAccessible Regular Season #2",
            "admin", start_date="2026-11-09", end_date="2027-02-20",
            league="ggaccessible")
        for name, start, end in (("Southwind", "2026-12-07", "2026-12-12"),
                                 ("Fazio Canyon", "2026-12-14", "2026-12-19"),
                                 ("Tobacco Road", "2026-12-21", "2026-12-26")):
            tid = await db.create_tournament(
                self.path, setup.GUILD_ID, name, "stroke", 18, name, PARS,
                None, "admin", start_date=start, end_date=end,
                league="ggaccessible", rounds=[{}] * 2)
            await db.add_tournament_to_season(self.path, self.season, tid)

    async def asyncTearDown(self):
        setup.DB_PATH = self._db_path
        self.tmp.cleanup()

    async def test_activates_current_event_onward_idempotently(self):
        lines = await trial.activate()
        self.assertIn("state=activated counts_from=2026-12-16", lines[0])
        self.assertIn("season=3 counted=2", lines[1])
        self.assertIn("first_name=Fazio_Canyon first_end=2026-12-19", lines[1])
        self.assertIn("modes_unchanged=true", lines[1])
        again = await trial.activate()
        self.assertIn("state=already_active counts_from=2026-12-16", again[0])


if __name__ == "__main__":
    unittest.main()
