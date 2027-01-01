"""Cayden ruled 2026-12-31: Bdog420.2022 is replaced by Tbone on the
GGA Teams Cowboys from Week 5 onward.

Production shape these tests seed: Cowboys in every season-8 Teams
tournament are Bdog (the sole REAL member) plus the SKOL and
Hulk0331 placeholders. Weeks 1-4 (ids 55-58) are completed; Week 5
(id 59, Alpine) is in progress with the Cowboys' team scramble card
posted and a SKOL singles import in, but no Bdog single. Tbone has
no app profile, so he must enter as a team_placeholder named TBONE.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..",
                                "tools"))

import replace_bdog_with_tbone as tool  # noqa: E402
from src import db  # noqa: E402

GUILD = tool.GUILD_ID
BDOG_ID = "111111111111111111"

# (id, start, end, status) -- real season-8 shape around the cutover.
WEEKS = [
    (55, "2026-11-30", "2026-12-05", "completed"),
    (56, "2026-12-05", "2026-12-10", "completed"),
    (57, "2026-12-12", "2026-12-17", "completed"),
    (58, "2026-12-19", "2026-12-24", "completed"),
    (59, "2026-12-26", "2026-12-31", "in_progress"),
    (60, "2027-01-02", "2027-01-07", "registration_open"),
    (61, "2027-01-09", "2027-01-14", "registration_open"),
    (62, "2027-01-16", "2027-01-21", "registration_open"),
    (63, "2027-01-23", "2027-01-28", "registration_open"),
    (64, "2027-01-30", "2027-02-04", "registration_open"),
    (65, "2027-02-06", "2027-02-11", "registration_open"),
    (66, "2027-02-13", "2027-02-18", "registration_open"),
    (67, "2027-02-20", "2027-02-25", "registration_open"),
    (68, "2027-02-27", "2027-03-04", "registration_open"),
]


class ReplaceBdogWithTboneTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "test.db")
        self._db_path = tool.DB_PATH
        tool.DB_PATH = self.path
        await db.init_db(self.path)
        await db._execute(
            self.path,
            "INSERT INTO seasons (id, guild_id, name, league, status,"
            " created_by, created_at) VALUES (8, ?, 'GGA Teams"
            " Season 1', 'gga_teams', 'active', 'admin',"
            " '2026-11-01T00:00:00+00:00')",
            (GUILD,))
        await db._execute(
            self.path,
            "INSERT INTO players (discord_id, display_name,"
            " golfplus_handle) VALUES (?, 'Bdog420.2022',"
            " 'Bdog420.2022')",
            (BDOG_ID,))
        self.cowboys = {}
        for tid, start, end, status in WEEKS:
            await db._execute(
                self.path,
                "INSERT INTO tournaments (id, guild_id, name, format,"
                " league, team_scoring, holes, course, status,"
                " created_by, created_at, start_date, end_date)"
                " VALUES (?, ?, ?, 'mixed', 'gga_teams',"
                " 'cumulative', 18, 'Course', ?, 'admin',"
                " '2026-11-01T00:00:00+00:00', ?, ?)",
                (tid, GUILD, f"Week {tid - 54}", status, start, end))
            await db._execute(
                self.path,
                "INSERT INTO season_tournaments (season_id,"
                " tournament_id) VALUES (8, ?)",
                (tid,))
            team_id = await db.create_team(self.path, tid, "Cowboys",
                                           "admin")
            self.cowboys[tid] = team_id
            await db.add_team_placeholder(self.path, team_id, "SKOL")
            await db.add_team_placeholder(self.path, team_id,
                                          "Hulk0331")
            await db.add_team_member(self.path, team_id, BDOG_ID)
        # Week 5 live state: the Cowboys' scramble card (a TEAM card)
        # and SKOL's posted single (an import) are already in.
        await db._execute(
            self.path,
            "INSERT INTO scorecards (tournament_id, round_number,"
            " player_discord_id, team_id, holes_json, total, status,"
            " submitted_at) VALUES (59, 1, NULL, ?, '[]', -9,"
            " 'verified', '2026-12-28T00:00:00+00:00')",
            (self.cowboys[59],))
        await db.ensure_team_placeholder_identities(self.path)
        skol = await db._fetchone(
            self.path,
            "SELECT id FROM league_placeholders WHERE guild_id = ?"
            " AND league = 'gga_teams' AND normalized_name = ?",
            (GUILD, db.normalize_placeholder_name("SKOL")))
        self.skol_identity = skol["id"]
        await db._execute(
            self.path,
            "INSERT INTO imported_scores (tournament_id,"
            " round_number, slot_key, kind, placeholder_id,"
            " source_name, to_par, updated_at) VALUES (59, 2,"
            " 'skol', 'team_player', ?, 'SKOL', -2,"
            " '2026-12-30T00:00:00+00:00')",
            (self.skol_identity,))

    async def asyncTearDown(self):
        tool.DB_PATH = self._db_path
        self.tmp.cleanup()

    async def _cowboys(self, tid):
        labels, ids, placeholders = await tool._composition(
            self.cowboys[tid])
        return labels, ids, placeholders

    def _total(self, lines):
        return next(l for l in lines if l.startswith("TOTAL"))

    async def test_dry_run_changes_nothing(self):
        lines = await tool.replace()
        self.assertIn("changed=0", self._total(lines))
        self.assertIn("mode=dry_run", self._total(lines))
        self.assertFalse(any(l.startswith("ABORT") for l in lines))
        labels, ids, placeholders = await self._cowboys(59)
        self.assertEqual(ids, [BDOG_ID])
        self.assertEqual({p.lower() for p in placeholders},
                         {"skol", "hulk0331"})

    async def test_apply_swaps_59_through_68_only(self):
        lines = await tool.replace(apply=True)
        self.assertIn("changed=10", self._total(lines))
        self.assertIn("already_done=0", self._total(lines))
        self.assertTrue(any(l.startswith("IDENTITY tbone_id=")
                            for l in lines))
        for tid in range(59, 69):
            labels, ids, placeholders = await self._cowboys(tid)
            self.assertEqual(ids, [], f"tournament {tid}")
            self.assertEqual({p.lower() for p in placeholders},
                             {"skol", "hulk0331", "tbone"},
                             f"tournament {tid}")
        # Completed Weeks 1-4 are history: Bdog stays rostered there.
        for tid in range(55, 59):
            labels, ids, placeholders = await self._cowboys(tid)
            self.assertEqual(ids, [BDOG_ID], f"tournament {tid}")
            self.assertNotIn("tbone",
                             {p.lower() for p in placeholders})
        # The Week 5 team scramble card and SKOL's import survive.
        card = await db._fetchone(
            self.path,
            "SELECT total, status FROM scorecards"
            " WHERE tournament_id = 59 AND team_id = ?",
            (self.cowboys[59],))
        self.assertEqual((card["total"], card["status"]),
                         (-9, "verified"))
        imp = await db._fetchone(
            self.path,
            "SELECT to_par FROM imported_scores"
            " WHERE tournament_id = 59 AND placeholder_id = ?",
            (self.skol_identity,))
        self.assertEqual(imp["to_par"], -2)
        # TBONE got a league placeholder identity for the next sync.
        row = await db._fetchone(
            self.path,
            "SELECT status FROM league_placeholders"
            " WHERE guild_id = ? AND league = 'gga_teams'"
            " AND normalized_name = ?",
            (GUILD, db.normalize_placeholder_name("TBONE")))
        self.assertEqual(row["status"], "active")

    async def test_second_run_is_idempotent(self):
        await tool.replace(apply=True)
        lines = await tool.replace(apply=True)
        self.assertIn("changed=0", self._total(lines))
        self.assertIn("already_done=10", self._total(lines))
        for tid in range(59, 69):
            labels, ids, placeholders = await self._cowboys(tid)
            self.assertEqual(ids, [])
            self.assertEqual({p.lower() for p in placeholders},
                             {"skol", "hulk0331", "tbone"})

    async def test_unexpected_composition_aborts_everything(self):
        await db.add_team_placeholder(self.path, self.cowboys[64],
                                      "ExtraGuy")
        lines = await tool.replace(apply=True)
        self.assertTrue(any(l.startswith("ABORT") for l in lines))
        self.assertTrue(any("id=64" in l and
                            "stop=unexpected_placeholders" in l
                            for l in lines))
        # Not even the clean tournaments were written.
        for tid in range(59, 69):
            labels, ids, placeholders = await self._cowboys(tid)
            self.assertEqual(ids, [BDOG_ID], f"tournament {tid}")
            self.assertNotIn("tbone",
                             {p.lower() for p in placeholders})

    async def test_bdog_scorecard_aborts_everything(self):
        await db._execute(
            self.path,
            "INSERT INTO scorecards (tournament_id, round_number,"
            " player_discord_id, team_id, holes_json, total, status,"
            " submitted_at) VALUES (59, 2, ?, NULL, '[]', 4,"
            " 'pending', '2026-12-30T00:00:00+00:00')",
            (BDOG_ID,))
        lines = await tool.replace(apply=True)
        self.assertTrue(any(l.startswith("ABORT") for l in lines))
        self.assertTrue(any("id=59" in l and
                            "stop=bdog_has_scorecards_1" in l
                            for l in lines))
        labels, ids, placeholders = await self._cowboys(60)
        self.assertEqual(ids, [BDOG_ID])

    async def test_affected_set_mismatch_aborts(self):
        await db._execute(
            self.path,
            "DELETE FROM season_tournaments WHERE season_id = 8"
            " AND tournament_id = 67")
        lines = await tool.replace(apply=True)
        self.assertTrue(lines[0].startswith(
            "REPLACE stop=affected_set_mismatch"))
        labels, ids, placeholders = await self._cowboys(59)
        self.assertEqual(ids, [BDOG_ID])


if __name__ == "__main__":
    unittest.main()
