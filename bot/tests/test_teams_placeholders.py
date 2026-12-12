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
from datetime import date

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

    async def _raw_placeholder(self, team_id, name):
        # Simulate a roster seeded before existing players were swept.
        await db._execute(
            self.db_path,
            "INSERT INTO team_placeholders"
            " (team_id, placeholder_name, created_at) VALUES (?,?,?)",
            (team_id, name, db.utcnow_iso()))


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

    async def test_claim_cleans_redundant_placeholder_for_real_member(self):
        tid = await self._gga_tournament()
        team_id = await self._team(tid)
        await db.add_team_member(self.db_path, team_id, "99")
        # A redundant placeholder beside the real member is removed
        # and the member's registration is ensured.
        await db.add_team_placeholder(self.db_path, team_id, "GhostPlayer")
        self.assertEqual(
            len(await db.claim_placeholders(
                self.db_path, "99", "GhostPlayer")),
            1)
        self.assertEqual(
            await db.get_team_placeholders(self.db_path, team_id), [])
        self.assertTrue(await db.is_registered(self.db_path, tid, "99"))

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




class TestExistingPlayerPlaceholders(TempDbTest):
    async def test_init_db_sweeps_existing_player_across_tournaments(self):
        await db.upsert_player(self.db_path, "99", "Cayden")
        await db.set_golfplus_handle(self.db_path, "99", "Alumec")
        teams = []
        for creator in ("1", "3"):
            tid = await self._gga_tournament()
            team_id = await self._team(tid, name="Raiders", creator=creator)
            await self._raw_placeholder(team_id, "alumec")
            teams.append((tid, team_id))
        await db.init_db(self.db_path)
        for tid, team_id in teams:
            self.assertEqual(
                await db.get_team_placeholders(self.db_path, team_id), [])
            self.assertTrue(
                await db.is_real_team_member(self.db_path, tid, "99"))
            self.assertTrue(await db.is_registered(self.db_path, tid, "99"))

    async def test_adding_placeholder_places_existing_real_player(self):
        await db.upsert_player(self.db_path, "99", "Cayden")
        await db.set_golfplus_handle(self.db_path, "99", "Alumec")
        tid = await self._gga_tournament()
        team_id = await self._team(tid, name="Raiders")
        self.assertTrue(
            await db.add_team_placeholder(self.db_path, team_id, "ALUMEC"))
        self.assertEqual(
            await db.get_team_placeholders(self.db_path, team_id), [])
        self.assertTrue(await db.is_real_team_member(self.db_path, tid, "99"))
        self.assertTrue(await db.is_registered(self.db_path, tid, "99"))
        self.assertFalse(
            await db.add_team_placeholder(self.db_path, team_id, "Alumec"))

    async def test_non_gga_placeholder_stays_name_only(self):
        await db.upsert_player(self.db_path, "99", "Cayden")
        await db.set_golfplus_handle(self.db_path, "99", "Alumec")
        tid = await self._pro_tournament()
        team_id = await self._team(tid)
        self.assertTrue(
            await db.add_team_placeholder(self.db_path, team_id, "Alumec"))
        self.assertEqual(
            len(await db.get_team_placeholders(self.db_path, team_id)), 1)
        self.assertFalse(
            await db.is_real_team_member(self.db_path, tid, "99"))

    async def test_set_golfplus_handle_claims_for_every_caller(self):
        # App profile, in-app verification, Discord gate/onboarding and
        # /link_golfplus all funnel through set_golfplus_handle.
        tid = await self._gga_tournament()
        team_id = await self._team(tid, name="Raiders")
        await db.add_team_placeholder(self.db_path, team_id, "NewPlayer")
        await db.upsert_player(self.db_path, "99", "New")
        await db.set_golfplus_handle(self.db_path, "99", "newplayer")
        self.assertEqual(
            await db.get_team_placeholders(self.db_path, team_id), [])
        self.assertTrue(await db.is_real_team_member(self.db_path, tid, "99"))
        self.assertTrue(await db.is_registered(self.db_path, tid, "99"))

    async def test_verified_duplicate_wins_over_unverified_handle(self):
        await db.upsert_player(self.db_path, "88", "Verified")
        await db.set_golfplus_handle(self.db_path, "88", "GhostPlayer")
        await db.save_gate_profile(
            self.db_path, "guild1", "88", "GhostPlayer", 123, None, [])
        tid = await self._gga_tournament()
        team_id = await self._team(tid, name="Raiders")
        await self._raw_placeholder(team_id, "GhostPlayer")
        await db.upsert_player(self.db_path, "77", "Duplicate")
        await db.set_golfplus_handle(self.db_path, "77", "ghostplayer")
        self.assertEqual(
            len(await db.get_team_placeholders(self.db_path, team_id)), 1)
        claimed = await db.claim_placeholders_for_existing_players(
            self.db_path)
        self.assertEqual([c["discord_id"] for c in claimed], ["88"])
        self.assertTrue(await db.is_real_team_member(self.db_path, tid, "88"))
        self.assertFalse(await db.is_real_team_member(self.db_path, tid, "77"))

    async def test_production_repair_script_hulk_and_idempotence(self):
        import importlib.util
        from pathlib import Path

        tools = Path(__file__).resolve().parents[2] / "tools"

        def load(name):
            spec = importlib.util.spec_from_file_location(
                name, tools / f"{name}.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module

        self.assertEqual(
            load("create_gga_teams_season1").TEAMS["Cowboys"],
            ["Storey", "Bdog420.2022", "Hulk0331"])
        repair_script = load("repair_gga_teams_placeholders")

        for uid, handle in (("99", "Alumec"), ("98", "Hulk0331")):
            await db.upsert_player(self.db_path, uid, handle)
            await db.set_golfplus_handle(self.db_path, uid, handle)
        for creator, conflict in (("1", False), ("3", True)):
            tid = await self._gga_tournament()
            raiders = await self._team(tid, name="Raiders", creator=creator)
            cowboys = await db.create_team(
                self.db_path, tid, "Cowboys", creator)
            await self._raw_placeholder(raiders, "Alumec")
            await self._raw_placeholder(cowboys, "Hulk31")
            if conflict:
                await self._raw_placeholder(cowboys, "Hulk0331")

        first = await repair_script.repair(self.db_path, guild_id="guild1")
        self.assertEqual(first["hulk_renamed"], 1)
        self.assertEqual(first["hulk_duplicates_removed"], 1)
        self.assertEqual(first["claimed_this_run"], 4)
        self.assertEqual(first["alumec_raiders_memberships"], 2)
        self.assertEqual(first["alumec_placeholders_remaining"], 0)
        self.assertEqual(first["hulk31_cowboys_placeholders"], 0)
        self.assertEqual(first["hulk0331_cowboys_placeholders"], 0)
        self.assertEqual(first["hulk0331_cowboys_memberships"], 2)
        second = await repair_script.repair(self.db_path, guild_id="guild1")
        self.assertEqual(second["claimed_this_run"], 0)
        self.assertEqual(second["hulk_renamed"], 0)

    async def test_automatic_league_registrations(self):
        async def event(name, league):
            return await db.create_tournament(
                self.db_path, "guild1", name, "stroke", 18,
                "Pebble Beach Golf Links", PARS_18, "", "admin",
                league=league)
        pro = await event("Pro", "protour")
        accessible = await event("Accessible", "ggaccessible")
        completed = await event("Old Accessible", "ggaccessible")
        await db.upsert_player(self.db_path, "old", "Old")
        await db.register_player(self.db_path, completed, "old")
        await db.set_tournament_status(self.db_path, completed, "completed")

        await db.upsert_player(self.db_path, "10", "Accessible")
        await db.set_golfplus_handle(self.db_path, "10", "AccessibleOnly")
        await db.upsert_player(self.db_path, "11", "Alumec")
        await db.set_golfplus_handle(self.db_path, "11", "Alumec")
        await db.save_gate_profile(
            self.db_path, "guild1", "11", "Alumec", 123, -5.9,
            ["protour", "ggaccessible"])
        await db.upsert_player(self.db_path, "12", "No Handle")
        self.assertTrue(await db.is_registered(self.db_path, accessible, "10"))
        self.assertFalse(await db.is_registered(self.db_path, pro, "10"))
        self.assertTrue(await db.is_registered(self.db_path, accessible, "11"))
        self.assertTrue(await db.is_registered(self.db_path, pro, "11"))
        self.assertFalse(await db.is_registered(self.db_path, accessible, "12"))

        # Handicap worsening never loses ProTour.
        await db.save_gate_profile(
            self.db_path, "guild1", "11", "Alumec", 123, 12,
            ["ggaccessible"])
        self.assertTrue(await db.is_registered(self.db_path, pro, "11"))

        # New events pull everyone eligible; league edits re-sync.
        new_pro = await event("New Pro", "protour")
        editable = await event("Editable", "ggaccessible")
        self.assertTrue(await db.is_registered(self.db_path, new_pro, "11"))
        self.assertTrue(await db.is_registered(self.db_path, editable, "10"))
        await db.update_tournament(self.db_path, editable, league="protour")
        self.assertFalse(await db.is_registered(self.db_path, editable, "10"))
        self.assertTrue(await db.is_registered(self.db_path, editable, "11"))

        # Teams is roster-only, and completed history is untouched.
        teams = await self._gga_tournament()
        team = await db.create_team(self.db_path, teams, "Raiders", "admin")
        await db.add_team_member(self.db_path, team, "11")
        await db.register_player(self.db_path, teams, "10")
        await db.sync_automatic_registrations(self.db_path)
        self.assertTrue(await db.is_registered(self.db_path, teams, "11"))
        self.assertFalse(await db.is_registered(self.db_path, teams, "10"))
        self.assertTrue(await db.is_registered(self.db_path, completed, "old"))
        self.assertFalse(await db.is_registered(self.db_path, completed, "11"))

    async def test_historical_boundary_registration_and_admin_roster(self):
        # Fixed Pacific today: no wall-clock/timezone flakiness.
        today = date(2026, 12, 11)
        windows = {
            "past": ("2026-12-05", "2026-12-10", "registration_open"),
            "today": ("2026-12-08", "2026-12-11", "in_progress"),
            "future": ("2026-12-12", "2026-12-17", "registration_open"),
            "completed_future": ("2026-12-19", "2026-12-24", "completed"),
        }
        self.assertTrue(db.tournament_is_historical(
            {"status": "registration_open", "end_date": "2026-12-10"},
            today=today))
        self.assertFalse(db.tournament_is_historical(
            {"status": "in_progress", "end_date": "2026-12-11"},
            today=today))
        self.assertFalse(db.tournament_is_historical(
            {"status": "registration_open", "end_date": None}, today=today))

        # Automatic registration: a stale ineligible registration is
        # history in past/completed events, cleaned in current/future.
        accessible = {}
        for label, (start, end, status) in windows.items():
            tid = await db.create_tournament(
                self.db_path, "guild1", label, "stroke", 18,
                "Pebble Beach Golf Links", PARS_18, "", "admin",
                league="ggaccessible", start_date=start, end_date=end)
            await db.set_tournament_status(self.db_path, tid, status)
            accessible[label] = tid
        await db._execute(
            self.db_path,
            "INSERT INTO players (discord_id, display_name, golfplus_handle)"
            " VALUES ('old', 'Old', NULL), ('11', 'Alumec', 'Alumec')")
        for tid in accessible.values():
            await db.register_player(self.db_path, tid, "old")
        result = await db.sync_automatic_registrations(
            self.db_path, today=today)
        self.assertEqual(result["tournaments"], 2)
        for label in ("past", "completed_future"):
            self.assertTrue(await db.is_registered(
                self.db_path, accessible[label], "old"))
            self.assertFalse(await db.is_registered(
                self.db_path, accessible[label], "11"))
        for label in ("today", "future"):
            self.assertFalse(await db.is_registered(
                self.db_path, accessible[label], "old"))
            self.assertTrue(await db.is_registered(
                self.db_path, accessible[label], "11"))

        # Admin Teams remainder, opened from the past-dated open card:
        # only ending-today Pacific + future change.
        season = await db.create_season(
            self.db_path, "guild1", "GGA Teams Season 1", "admin",
            league="gga_teams")
        events = {}
        for label, (start, end, status) in windows.items():
            tid = await db.create_tournament(
                self.db_path, "guild1", f"Teams {label}", "mixed", 18,
                "Pebble Beach Golf Links", PARS_18, "", "admin",
                league="gga_teams", team_scoring="cumulative",
                start_date=start, end_date=end,
                rounds=[{"format": "scramble"}, {"format": "strokeplay"}])
            await db.set_tournament_status(self.db_path, tid, status)
            await db.add_tournament_to_season(self.db_path, season, tid)
            team = await db.create_team(self.db_path, tid, "Raiders", "admin")
            await db.add_team_member(self.db_path, team, "old")
            await db.register_player(self.db_path, tid, "old")
            events[label] = (tid, team)
        past_tid, past_team = events["past"]
        scope = await db.gga_roster_admin_scope(
            self.db_path, past_tid, past_team, today=today)
        self.assertTrue(scope["source_historical"])
        self.assertFalse(scope["source_completed"])
        self.assertEqual(scope["tournament_ids"],
                         [events["today"][0], events["future"][0]])
        changed = await db.admin_gga_roster_change(
            self.db_path, past_tid, past_team, "add_player",
            discord_id="11", today=today)
        self.assertEqual(changed["changed_tournament_ids"],
                         [events["today"][0], events["future"][0]])
        for label in ("past", "completed_future"):
            tid, team = events[label]
            self.assertEqual(
                {m["discord_id"] for m in
                 await db.get_team_members(self.db_path, team)}, {"old"})
            self.assertTrue(await db.is_registered(self.db_path, tid, "old"))
            self.assertFalse(await db.is_registered(self.db_path, tid, "11"))
        for label in ("today", "future"):
            tid, team = events[label]
            self.assertEqual(
                {m["discord_id"] for m in
                 await db.get_team_members(self.db_path, team)},
                {"old", "11"})
            self.assertTrue(await db.is_registered(self.db_path, tid, "11"))


if __name__ == "__main__":
    unittest.main()
