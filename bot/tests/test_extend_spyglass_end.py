"""Spyglass Open end-date extension script (Cayden, 2027-01-01).

The extension moves the tournament end AND the last round's end
(score entry locks at a round's own end date), never the start or
the Round 1/2 windows. Dry-run writes nothing, a re-run is a clean
already_done, and any unexpected state stops the run untouched.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..",
                                "tools"))

import extend_spyglass_end as extend_spyglass  # noqa: E402
import setup_squabbit_placeholders as setup  # noqa: E402
from src import db  # noqa: E402
from test_squabbit import PARS  # noqa: E402

GUILD = setup.GUILD_ID
ROUNDS = [{"tee_position": "back", "pin_position": "red",
           "wind_strength": "moderate"},
          {"tee_position": "middle", "pin_position": "white",
           "wind_strength": "low"},
          {"tee_position": "back", "pin_position": "black",
           "wind_strength": "moderate"}]


class ExtendSpyglassEndTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "test.db")
        self._db_path = setup.DB_PATH
        setup.DB_PATH = self.path
        await db.init_db(self.path)
        # No explicit round dates: the even split over
        # 2026-12-26..2027-01-03 leaves R3 at 2027-01-01..2027-01-03,
        # exactly the production shape.
        self.tid = await db.create_tournament(
            self.path, GUILD, "Spyglass Hill", "stroke", 18,
            "Spyglass Hill", PARS, None, "admin",
            start_date="2026-12-26", end_date="2027-01-03",
            league="protour", rounds=ROUNDS)
        await db._execute(
            self.path,
            "INSERT INTO seasons (id, guild_id, name, league, created_by,"
            " created_at) VALUES (6, ?, 'GGA ProTour Regular Season 2',"
            " 'protour', 'admin', ?)", (GUILD, db.utcnow_iso()))
        await db.add_tournament_to_season(self.path, 6, self.tid)
        self._target_id = extend_spyglass.TARGET_ID
        extend_spyglass.TARGET_ID = self.tid

    async def asyncTearDown(self):
        setup.DB_PATH = self._db_path
        extend_spyglass.TARGET_ID = self._target_id
        self.tmp.cleanup()

    async def _rounds(self):
        rows = await db.list_rounds(self.path, self.tid)
        return {r["round_number"]: r for r in rows}

    async def test_dry_run_plans_and_writes_nothing(self):
        lines = await extend_spyglass.extend()
        self.assertTrue(any("state=would_extend" in ln for ln in lines),
                        lines)
        self.assertTrue(any("changed=false" in ln for ln in lines), lines)
        t = await db.get_tournament(self.path, self.tid)
        self.assertEqual(t["end_date"], "2027-01-03")
        rounds = await self._rounds()
        self.assertEqual(rounds[3]["end_date"], "2027-01-03")

    async def test_apply_moves_tournament_and_round3_end_only(self):
        before = await self._rounds()
        self.assertEqual(before[3]["start_date"], "2027-01-01")
        self.assertEqual(before[3]["end_date"], "2027-01-03")
        lines = await extend_spyglass.extend(apply=True)
        self.assertTrue(any("changed=true" in ln for ln in lines), lines)
        self.assertTrue(any("verified=true" in ln for ln in lines), lines)
        t = await db.get_tournament(self.path, self.tid)
        self.assertEqual(t["end_date"], "2027-01-04")
        self.assertEqual(t["start_date"], "2026-12-26")
        after = await self._rounds()
        self.assertEqual(after[3]["end_date"], "2027-01-04")
        self.assertEqual(after[3]["start_date"], "2027-01-01")
        for num in (1, 2):
            self.assertEqual(after[num]["start_date"],
                             before[num]["start_date"])
            self.assertEqual(after[num]["end_date"],
                             before[num]["end_date"])

    async def test_second_run_already_done(self):
        await extend_spyglass.extend(apply=True)
        lines = await extend_spyglass.extend(apply=True)
        self.assertTrue(any("state=already_done" in ln for ln in lines),
                        lines)
        self.assertTrue(any("changed=false" in ln for ln in lines), lines)
        t = await db.get_tournament(self.path, self.tid)
        self.assertEqual(t["end_date"], "2027-01-04")

    async def test_unexpected_end_stops(self):
        await db.update_tournament(self.path, self.tid,
                                   end_date="2027-01-05")
        lines = await extend_spyglass.extend(apply=True)
        self.assertTrue(any("stop=unexpected_end" in ln for ln in lines),
                        lines)
        t = await db.get_tournament(self.path, self.tid)
        self.assertEqual(t["end_date"], "2027-01-05")

    async def test_completed_stops(self):
        await db._execute(
            self.path,
            "UPDATE tournaments SET status = 'completed' WHERE id = ?",
            (self.tid,))
        lines = await extend_spyglass.extend(apply=True)
        self.assertTrue(any("stop=completed" in ln for ln in lines), lines)
        t = await db.get_tournament(self.path, self.tid)
        self.assertEqual(t["end_date"], "2027-01-03")

    async def test_unexpected_round3_end_stops(self):
        await db.update_round(self.path, self.tid, 3,
                              end_date="2027-01-02")
        lines = await extend_spyglass.extend(apply=True)
        self.assertTrue(
            any("stop=unexpected_round3_end" in ln for ln in lines), lines)
        t = await db.get_tournament(self.path, self.tid)
        self.assertEqual(t["end_date"], "2027-01-03")
        rounds = await self._rounds()
        self.assertEqual(rounds[3]["end_date"], "2027-01-02")


if __name__ == "__main__":
    unittest.main()
