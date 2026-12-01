"""Leagues (Cayden 2026-12-01): ProTour / GGAccessible / GGA Teams.

DB-level coverage: validate_league, the league column on tournaments
and seasons (including the migration that backfills pre-league rows to
protour), league filters, and the league edit paths
(update_tournament / update_season_league). Slash-command wiring
(/tournament create + /season create gaining a required league
parameter) is covered by the API tests in api/tests/test_leagues.py —
the commands call these same helpers.

Run with:  .venv/bin/python -m unittest discover -s tests
"""
import os
import sqlite3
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


@requires_aiosqlite
class LeagueDbTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        await db.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def _make_tournament(self, name="T1", league="protour"):
        return await db.create_tournament(
            self.db_path, "guild1", name, "stroke", 18, "Course A",
            None, None, "admin1",
            start_date="2026-10-03", end_date="2026-10-10",
            league=league,
        )

    async def _make_season(self, name="S1", league="protour"):
        return await db.create_season(
            self.db_path, "guild1", name, "admin1", league=league)

    # -- validation ----------------------------------------------------

    def test_validate_league_accepts_all_three(self):
        for code in ("protour", "ggaccessible", "gga_teams"):
            self.assertEqual(db.validate_league(code), code)

    def test_validate_league_normalises_case(self):
        self.assertEqual(db.validate_league("GGA_Teams"), "gga_teams")

    def test_validate_league_rejects_unknown(self):
        with self.assertRaises(ValueError):
            db.validate_league("nfl")

    # -- create / read ---------------------------------------------------

    async def test_create_tournament_stores_league(self):
        tid = await self._make_tournament(league="gga_teams")
        t = await db.get_tournament(self.db_path, tid)
        self.assertEqual(t["league"], "gga_teams")

    async def test_create_tournament_defaults_to_protour(self):
        tid = await db.create_tournament(
            self.db_path, "guild1", "T1", "stroke", 18, "Course A",
            None, None, "admin1",
        )
        t = await db.get_tournament(self.db_path, tid)
        self.assertEqual(t["league"], "protour")

    async def test_create_tournament_rejects_bad_league(self):
        with self.assertRaises(ValueError):
            await self._make_tournament(league="nfl")

    async def test_create_season_stores_league(self):
        sid = await self._make_season(league="ggaccessible")
        s = await db.get_season(self.db_path, sid)
        self.assertEqual(s["league"], "ggaccessible")

    async def test_create_season_defaults_to_protour(self):
        sid = await db.create_season(
            self.db_path, "guild1", "S1", "admin1")
        s = await db.get_season(self.db_path, sid)
        self.assertEqual(s["league"], "protour")

    async def test_create_season_rejects_bad_league(self):
        with self.assertRaises(ValueError):
            await self._make_season(league="nfl")

    # -- filters ---------------------------------------------------------

    async def test_list_tournaments_league_filter(self):
        a = await self._make_tournament("Pro", "protour")
        b = await self._make_tournament("Teams", "gga_teams")
        rows = await db.list_tournaments(
            self.db_path, "guild1", league="gga_teams")
        self.assertEqual([r["id"] for r in rows], [b])
        rows = await db.list_tournaments(
            self.db_path, "guild1", league="protour")
        self.assertEqual([r["id"] for r in rows], [a])

    async def test_list_seasons_league_filter(self):
        a = await self._make_season("Pro", "protour")
        b = await self._make_season("Teams", "gga_teams")
        rows = await db.list_seasons(
            self.db_path, "guild1", league="gga_teams")
        self.assertEqual([r["id"] for r in rows], [b])
        rows = await db.list_seasons(
            self.db_path, "guild1", league="protour")
        self.assertEqual([r["id"] for r in rows], [a])

    # -- edit paths ------------------------------------------------------

    async def test_update_tournament_league(self):
        tid = await self._make_tournament(league="protour")
        self.assertTrue(await db.update_tournament(
            self.db_path, tid, league="ggaccessible"))
        t = await db.get_tournament(self.db_path, tid)
        self.assertEqual(t["league"], "ggaccessible")

    async def test_update_tournament_league_rejects_bad(self):
        tid = await self._make_tournament()
        with self.assertRaises(ValueError):
            await db.update_tournament(self.db_path, tid, league="nfl")

    async def test_update_season_league(self):
        sid = await self._make_season(league="protour")
        self.assertTrue(await db.update_season_league(
            self.db_path, sid, "gga_teams"))
        s = await db.get_season(self.db_path, sid)
        self.assertEqual(s["league"], "gga_teams")

    async def test_update_season_league_rejects_bad(self):
        sid = await self._make_season()
        with self.assertRaises(ValueError):
            await db.update_season_league(self.db_path, sid, "nfl")

    async def test_reset_tournament_ids_keeps_league(self):
        tid = await self._make_tournament(league="gga_teams")
        await db.reset_tournament_ids(self.db_path, keep_ids=(tid,))
        t = await db.get_tournament(self.db_path, 1)
        self.assertIsNotNone(t)
        self.assertEqual(t["league"], "gga_teams")
        self.assertEqual(t["id"], 1)

    # -- migration --------------------------------------------------------

    async def test_migration_backfills_pre_league_rows(self):
        # A database created before leagues existed: no league column
        # at all. init_db must add it and backfill existing rows to
        # protour, whether or not the wipe landed first.
        path = os.path.join(self.tmp.name, "old.db")
        con = sqlite3.connect(path)
        con.execute(
            "CREATE TABLE tournaments("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " guild_id TEXT NOT NULL, name TEXT NOT NULL,"
            " format TEXT NOT NULL, holes INTEGER NOT NULL,"
            " course TEXT NOT NULL, pars TEXT, description TEXT,"
            " status TEXT NOT NULL DEFAULT 'registration_open',"
            " created_by TEXT NOT NULL, created_at TEXT NOT NULL,"
            " leaderboard_channel_id TEXT, leaderboard_message_id TEXT,"
            " start_date TEXT, end_date TEXT,"
            " tee_position TEXT NOT NULL DEFAULT 'middle',"
            " pin_position TEXT NOT NULL DEFAULT 'white',"
            " wind_strength TEXT NOT NULL DEFAULT 'moderate',"
            " green_speed TEXT NOT NULL DEFAULT 'pro')")
        con.execute(
            "CREATE TABLE seasons("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " guild_id TEXT NOT NULL, name TEXT NOT NULL,"
            " status TEXT NOT NULL DEFAULT 'active',"
            " created_by TEXT NOT NULL, created_at TEXT NOT NULL,"
            " start_date TEXT, end_date TEXT)")
        con.execute(
            "INSERT INTO tournaments (guild_id, name, format, holes,"
            " course, created_by, created_at)"
            " VALUES ('guild1', 'Old', 'stroke', 18, 'Course A',"
            " 'admin1', '2026-01-01')")
        con.execute(
            "INSERT INTO seasons (guild_id, name, created_by, created_at)"
            " VALUES ('guild1', 'Old S', 'admin1', '2026-01-01')")
        con.commit()
        con.close()
        await db.init_db(path)
        t = await db.get_tournament(path, 1)
        self.assertEqual(t["league"], "protour")
        s = await db.get_season(path, 1)
        self.assertEqual(s["league"], "protour")
