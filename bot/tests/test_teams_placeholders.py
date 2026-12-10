"""DB-level tests for GGA Teams placeholders + waitlist (Cayden 2026-12-10).

- Placeholders hold a roster slot by name until the player sets their
  Golf+ handle; claim_placeholders then promotes the placeholder into
  a real team member + tournament registration.
- The waitlist holds players who want a team but aren't on one yet.

Needs aiosqlite but no Discord connection. Run from bot/ so src imports
resolve: .venv/bin/python -m pytest tests/test_teams_placeholders.py -q
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

try:
    import aiosqlite

    from src import db
except ImportError:  # pragma: no cover - envs without optional deps
    aiosqlite = None
    db = None

requires_aiosqlite = unittest.skipIf(
    aiosqlite is None, "aiosqlite not installed"
)

PARS_18 = ",".join(["4"] * 18)


@requires_aiosqlite
class TempDbTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        await db.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def _gga_tournament(self):
        return await db.create_tournament(
            self.db_path, "guild1", "GGA Teams W1", "mixed", 18,
            "Pebble Beach Golf Links", PARS_18, "gga", "admin1",
            league="gga_teams", team_scoring="cumulative",
            rounds=[{"format": "scramble"}, {"format": "strokeplay"}],
        )

    async def _pro_tournament(self):
        return await db.create_tournament(
            self.db_path, "guild1", "Pro Open", "stroke", 18,
            "Pebble Beach Golf Links", PARS_18, "pro", "admin1",
            league="protour",
        )

    async def _team(self, tid, name="Alpha & Bravo", creator="1"):
        team_id = await db.create_team(self.db_path, tid, name, creator)
        await db.add_team_member(self.db_path, team_id, creator)
        return team_id


class TestPlaceholders(TempDbTest):
    async def test_add_and_list_placeholders(self):
        tid = await self._gga_tournament()
        team_id = await self._team(tid)
        self.assertTrue(
            await db.add_team_placeholder(self.db_path, team_id, "Ghost"))
        rows = await db.get_team_placeholders(self.db_path, team_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["placeholder_name"], "Ghost")
        self.assertEqual(rows[0]["team_id"], team_id)

    async def test_duplicate_placeholder_rejected_case_insensitive(self):
        tid = await self._gga_tournament()
        team_id = await self._team(tid)
        self.assertTrue(
            await db.add_team_placeholder(self.db_path, team_id, "Ghost"))
        self.assertFalse(
            await db.add_team_placeholder(self.db_path, team_id, "ghost"))
        self.assertFalse(
            await db.add_team_placeholder(self.db_path, team_id, "GHOST"))
        rows = await db.get_team_placeholders(self.db_path, team_id)
        self.assertEqual(len(rows), 1)

    async def test_remove_placeholder_case_insensitive(self):
        tid = await self._gga_tournament()
        team_id = await self._team(tid)
        await db.add_team_placeholder(self.db_path, team_id, "Ghost")
        self.assertTrue(
            await db.remove_team_placeholder(self.db_path, team_id, "GHOST"))
        self.assertFalse(
            await db.remove_team_placeholder(self.db_path, team_id, "Ghost"))
        self.assertEqual(
            await db.get_team_placeholders(self.db_path, team_id), [])

    async def test_team_slot_count_counts_real_and_placeholders(self):
        tid = await self._gga_tournament()
        team_id = await self._team(tid)  # 1 real member
        self.assertEqual(await db.team_slot_count(self.db_path, team_id), 1)
        await db.add_team_placeholder(self.db_path, team_id, "Ghost")
        self.assertEqual(await db.team_slot_count(self.db_path, team_id), 2)
        await db.add_team_member(self.db_path, team_id, "2")
        self.assertEqual(await db.team_slot_count(self.db_path, team_id), 3)
        await db.remove_team_placeholder(self.db_path, team_id, "Ghost")
        self.assertEqual(await db.team_slot_count(self.db_path, team_id), 2)

    async def test_claim_first_match_case_insensitive(self):
        tid = await self._gga_tournament()
        team_id = await self._team(tid)
        await db.add_team_placeholder(self.db_path, team_id, "GhostPlayer")
        claimed = await db.claim_placeholders(
            self.db_path, "99", "ghostplayer")
        self.assertEqual(len(claimed), 1)
        self.assertEqual(claimed[0]["team_id"], team_id)
        self.assertEqual(claimed[0]["tournament_id"], tid)
        self.assertEqual(claimed[0]["placeholder_name"], "GhostPlayer")
        # Placeholder is gone; the player is a real member + registered.
        self.assertEqual(
            await db.get_team_placeholders(self.db_path, team_id), [])
        self.assertTrue(
            await db.is_real_team_member(self.db_path, tid, "99"))
        self.assertTrue(await db.is_registered(self.db_path, tid, "99"))

    async def test_claim_is_idempotent(self):
        tid = await self._gga_tournament()
        team_id = await self._team(tid)
        await db.add_team_placeholder(self.db_path, team_id, "GhostPlayer")
        first = await db.claim_placeholders(self.db_path, "99", "GhostPlayer")
        self.assertEqual(len(first), 1)
        # Second claim is a no-op: the placeholder is gone.
        self.assertEqual(
            await db.claim_placeholders(self.db_path, "99", "GhostPlayer"),
            [])
        members = await db.get_team_members(self.db_path, team_id)
        self.assertEqual(
            len([m for m in members if m["discord_id"] == "99"]), 1)

    async def test_claim_noop_when_already_real_member(self):
        tid = await self._gga_tournament()
        team_id = await self._team(tid)
        await db.add_team_member(self.db_path, team_id, "99")
        # A placeholder under the same handle is left alone when the
        # player is already a real member of that team.
        await db.add_team_placeholder(self.db_path, team_id, "GhostPlayer")
        self.assertEqual(
            await db.claim_placeholders(self.db_path, "99", "GhostPlayer"),
            [])
        self.assertEqual(
            len(await db.get_team_placeholders(self.db_path, team_id)), 1)

    async def test_claim_empty_handle_noop(self):
        tid = await self._gga_tournament()
        team_id = await self._team(tid)
        await db.add_team_placeholder(self.db_path, team_id, "GhostPlayer")
        self.assertEqual(await db.claim_placeholders(self.db_path, "99", ""), [])
        self.assertEqual(
            await db.claim_placeholders(self.db_path, "99", None), [])
        self.assertEqual(
            len(await db.get_team_placeholders(self.db_path, team_id)), 1)

    async def test_claim_ignores_non_gga_tournaments(self):
        tid = await self._pro_tournament()
        team_id = await self._team(tid)
        await db.add_team_placeholder(self.db_path, team_id, "GhostPlayer")
        self.assertEqual(
            await db.claim_placeholders(self.db_path, "99", "GhostPlayer"),
            [])
        self.assertEqual(
            len(await db.get_team_placeholders(self.db_path, team_id)), 1)
        self.assertFalse(
            await db.is_real_team_member(self.db_path, tid, "99"))

    async def test_claim_first_of_two_matches_leaves_other(self):
        tid = await self._gga_tournament()
        t1 = await self._team(tid, name="Team One")
        t2 = await self._team(tid, name="Team Two", creator="3")
        await db.add_team_placeholder(self.db_path, t1, "GhostPlayer")
        await db.add_team_placeholder(self.db_path, t2, "ghostplayer")
        claimed = await db.claim_placeholders(
            self.db_path, "99", "GHOSTPLAYER")
        self.assertEqual(len(claimed), 1)
        self.assertEqual(claimed[0]["team_id"], t1)
        self.assertEqual(
            await db.get_team_placeholders(self.db_path, t1), [])
        self.assertEqual(
            len(await db.get_team_placeholders(self.db_path, t2)), 1)

    async def test_claim_same_team_across_tournaments(self):
        # A team lives per tournament, so one player holds the same team
        # slot in each tournament of the season — joining must place
        # them on that team everywhere at once (not just the first).
        tid1 = await self._gga_tournament()
        tid2 = await db.create_tournament(
            self.db_path, "guild1", "GGA Teams W2", "mixed", 18,
            "Pebble Beach Golf Links", PARS_18, "gga", "admin1",
            league="gga_teams", team_scoring="cumulative",
            rounds=[{"format": "scramble"}, {"format": "strokeplay"}],
        )
        t1 = await self._team(tid1, name="Raiders")
        t2 = await self._team(tid2, name="Raiders", creator="3")
        await db.add_team_placeholder(self.db_path, t1, "GhostPlayer")
        await db.add_team_placeholder(self.db_path, t2, "GhostPlayer")
        claimed = await db.claim_placeholders(
            self.db_path, "99", "ghostplayer")
        self.assertEqual(len(claimed), 2)
        self.assertEqual(
            {c["tournament_id"] for c in claimed}, {tid1, tid2})
        for team_id, tid in ((t1, tid1), (t2, tid2)):
            self.assertEqual(
                await db.get_team_placeholders(self.db_path, team_id), [])
            self.assertTrue(
                await db.is_real_team_member(self.db_path, tid, "99"))
            self.assertTrue(await db.is_registered(self.db_path, tid, "99"))
        # Second claim is a no-op: both placeholders are gone.
        self.assertEqual(
            await db.claim_placeholders(
                self.db_path, "99", "GhostPlayer"),
            [])

    async def test_get_player_team_and_any_gga_team(self):
        tid = await self._gga_tournament()
        team_id = await self._team(tid)
        self.assertIsNone(
            await db.get_player_team(self.db_path, tid, "7"))
        self.assertFalse(await db.is_on_any_gga_team(self.db_path, "7"))
        team = await db.get_player_team(self.db_path, tid, "1")
        self.assertIsNotNone(team)
        self.assertEqual(team["id"], team_id)
        self.assertTrue(await db.is_on_any_gga_team(self.db_path, "1"))
        # A member of a non-gga tournament team is not on any gga team.
        ptid = await self._pro_tournament()
        await self._team(ptid, name="Pro Team", creator="7")
        self.assertFalse(await db.is_on_any_gga_team(self.db_path, "7"))


class TestWaitlist(TempDbTest):
    async def test_add_remove_duplicate(self):
        self.assertTrue(
            await db.add_to_teams_waitlist(
                self.db_path, "guild1", "55", "Handle55"))
        # Duplicate (same guild + discord) is rejected.
        self.assertFalse(
            await db.add_to_teams_waitlist(self.db_path, "guild1", "55"))
        self.assertTrue(
            await db.is_on_teams_waitlist(self.db_path, "guild1", "55"))
        entries = await db.get_teams_waitlist(self.db_path, "guild1")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["discord_id"], "55")
        self.assertEqual(entries[0]["golfplus_handle"], "Handle55")
        self.assertTrue(entries[0]["created_at"])
        # Same player may waitlist in a different guild.
        self.assertTrue(
            await db.add_to_teams_waitlist(self.db_path, "guild2", "55"))
        self.assertTrue(
            await db.remove_from_teams_waitlist(self.db_path, "guild1", "55"))
        self.assertFalse(
            await db.is_on_teams_waitlist(self.db_path, "guild1", "55"))
        self.assertFalse(
            await db.remove_from_teams_waitlist(self.db_path, "guild1", "55"))

    async def test_waitlist_joins_player_display_name(self):
        await db.upsert_player(self.db_path, "55", "Fifty Five")
        await db.set_golfplus_handle(self.db_path, "55", "LiveHandle")
        await db.add_to_teams_waitlist(
            self.db_path, "guild1", "55", "StaleHandle")
        entries = await db.get_teams_waitlist(self.db_path, "guild1")
        self.assertEqual(entries[0]["display_name"], "Fifty Five")
        # The player's current handle wins over the join-time snapshot.
        self.assertEqual(entries[0]["golfplus_handle"], "LiveHandle")


if __name__ == "__main__":
    unittest.main()
