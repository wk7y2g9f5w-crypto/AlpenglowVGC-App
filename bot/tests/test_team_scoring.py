"""GGA Teams team scoring (Cayden 2026-12-01): Mixed tournaments.

DB-level coverage: 'mixed' in the tournaments format CHECK, the
team_scoring column + rounds.format column (including the migration
that adds them to pre-feature databases), effective_round_format,
_team_rows on a mixed tournament (R1 scramble shared card + R2
strokeplay member cards summed, partial handled), season points from
the team ranking, and reset-ids preserving the new fields.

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
    from src import leaderboard_render as lr
    from src.cogs import tournaments as tc
except ImportError:  # pragma: no cover - envs without optional deps
    aiosqlite = None
    db = None
    lr = None
    tc = None

requires_aiosqlite = unittest.skipIf(
    aiosqlite is None, "aiosqlite not installed"
)

PARS_18 = "4,4,3,4,5,4,3,4,4,4,4,3,4,5,4,3,4,4"
ROUNDS_MIXED = [
    {"tee_position": "middle", "pin_position": "white",
     "wind_strength": "moderate", "format": "scramble"},
    {"tee_position": "middle", "pin_position": "white",
     "wind_strength": "moderate", "format": "strokeplay"},
]


@requires_aiosqlite
class TeamScoringDbTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        await db.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def _make_mixed(self, name="GGA Teams Week", **over):
        kw = dict(league="gga_teams", team_scoring="cumulative",
                  rounds=ROUNDS_MIXED)
        kw.update(over)
        return await db.create_tournament(
            self.db_path, "guild1", name, "mixed", 18,
            "Pebble Beach Golf Links", PARS_18, None, "admin1", **kw)

    async def _make_squad(self, tid, name, members):
        team = await db.create_team(self.db_path, tid, name, members[0])
        for m in members:
            await db.add_team_member(self.db_path, team, m)
        return team

    async def _finish_two_squads(self, vikings_r2=("p1", "p2", "p3")):
        """Two 3-player squads, both rounds carded.

        Vikings (p1-p3) shoot all 4s; Bears (p4-p6) all 5s. R1 is the
        shared scramble card; R2 is three solo cards per team.
        vikings_r2 lists which Vikings post an R2 card (partial team).
        """
        tid = await self._make_mixed()
        vikings = await self._make_squad(tid, "Vikings", ["p1", "p2", "p3"])
        bears = await self._make_squad(tid, "Bears", ["p4", "p5", "p6"])
        # R1 scramble: one shared card per team (72 / 90).
        await db.upsert_scorecard(self.db_path, tid, None, vikings, None,
                                  [4] * 18, "verified", round_number=1)
        await db.upsert_scorecard(self.db_path, tid, None, bears, None,
                                  [5] * 18, "verified", round_number=1)
        # R2 strokeplay: one card per member (72 each / 90 each).
        for pid in vikings_r2:
            await db.upsert_scorecard(self.db_path, tid, pid, vikings, None,
                                      [4] * 18, "verified", round_number=2)
        for pid in ("p4", "p5", "p6"):
            await db.upsert_scorecard(self.db_path, tid, pid, bears, None,
                                      [5] * 18, "verified", round_number=2)
        return tid, vikings, bears

    # -- validation ----------------------------------------------------
    def test_validate_team_scoring(self):
        self.assertEqual(db.validate_team_scoring("cumulative"),
                         "cumulative")
        self.assertIsNone(db.validate_team_scoring(None))
        with self.assertRaises(ValueError):
            db.validate_team_scoring("best_ball")

    def test_validate_round_format(self):
        for fmt in ("scramble", "strokeplay"):
            self.assertEqual(db.validate_round_format(fmt), fmt)
        self.assertIsNone(db.validate_round_format(None))
        with self.assertRaises(ValueError):
            db.validate_round_format("best_ball")

    async def test_effective_round_format(self):
        tid = await self._make_mixed()
        t = await db.get_tournament(self.db_path, tid)
        rounds = await db.list_rounds(self.db_path, tid)
        self.assertEqual(db.effective_round_format(t, rounds[0]),
                         "scramble")
        self.assertEqual(db.effective_round_format(t, rounds[1]),
                         "strokeplay")
        # A non-mixed tournament: every round inherits its format.
        sid = await db.create_tournament(
            self.db_path, "guild1", "Scramble", "scramble", 18,
            "Pebble Beach Golf Links", PARS_18, None, "admin1")
        st = await db.get_tournament(self.db_path, sid)
        srounds = await db.list_rounds(self.db_path, sid)
        self.assertEqual(db.effective_round_format(st, srounds[0]),
                         "scramble")

    # -- creation ------------------------------------------------------
    async def test_create_mixed_tournament(self):
        tid = await self._make_mixed()
        t = await db.get_tournament(self.db_path, tid)
        self.assertEqual(t["format"], "mixed")
        self.assertEqual(t["league"], "gga_teams")
        self.assertEqual(t["team_scoring"], "cumulative")
        rounds = await db.list_rounds(self.db_path, tid)
        self.assertEqual([r["format"] for r in rounds],
                         ["scramble", "strokeplay"])

    async def test_update_tournament_team_scoring(self):
        tid = await self._make_mixed()
        await db.update_tournament(self.db_path, tid,
                                   team_scoring="cumulative")
        t = await db.get_tournament(self.db_path, tid)
        self.assertEqual(t["team_scoring"], "cumulative")
        # Clearing the choice stores NULL again.
        await db.update_tournament(self.db_path, tid, team_scoring=None)
        t = await db.get_tournament(self.db_path, tid)
        self.assertIsNone(t["team_scoring"])

    async def test_update_round_format(self):
        tid = await self._make_mixed()
        rnd = await db.update_round(self.db_path, tid, 2,
                                    format="scramble")
        self.assertEqual(rnd["format"], "scramble")
        t = await db.get_tournament(self.db_path, tid)
        rounds = await db.list_rounds(self.db_path, tid)
        self.assertEqual(db.effective_round_format(t, rounds[1]),
                         "scramble")

    # -- the board -----------------------------------------------------
    async def test_team_rows_mixed_cumulative(self):
        tid, _, _ = await self._finish_two_squads()
        rows, scoreless = await lr._team_rows(
            self.db_path, await db.get_tournament(self.db_path, tid))
        self.assertEqual(scoreless, [])
        self.assertEqual(len(rows), 2)
        vikings, bears = rows
        # Vikings: R1 72 (+2) + R2 216 (+6) = 288 (+8).
        self.assertEqual(vikings["name"], "Vikings")
        self.assertEqual(vikings["total"], 288)
        self.assertEqual(vikings["to_par"], 8)
        self.assertEqual(vikings["rounds_played"], 2)
        # Bears: R1 90 (+20) + R2 270 (+60) = 360 (+80).
        self.assertEqual(bears["total"], 360)
        self.assertEqual(bears["to_par"], 80)
        # Per-round breakdown carries the format and member scores.
        r1, r2 = vikings["rounds"]
        self.assertEqual(r1["format"], "scramble")
        self.assertEqual(r1["total"], 72)
        self.assertEqual(r1["to_par"], 2)
        self.assertEqual(r2["format"], "strokeplay")
        self.assertEqual(r2["total"], 216)
        self.assertEqual(r2["to_par"], 6)
        self.assertFalse(r2.get("partial", False))
        self.assertEqual(sorted(m["total"]
                                for m in r2["member_scores"]),
                         [72, 72, 72])

    async def test_team_rows_partial_strokeplay(self):
        # Only 2 of the 3 Vikings post R2 — the round is a partial sum
        # (144), flagged, and the board still ranks the team.
        tid, _, _ = await self._finish_two_squads(vikings_r2=("p1", "p2"))
        rows, scoreless = await lr._team_rows(
            self.db_path, await db.get_tournament(self.db_path, tid))
        self.assertEqual(scoreless, [])
        vikings = rows[0]
        # R1 72 + partial R2 144 = 216; to_par +2 +4 = +6.
        self.assertEqual(vikings["total"], 216)
        self.assertEqual(vikings["to_par"], 6)
        r2 = vikings["rounds"][1]
        self.assertEqual(r2["total"], 144)
        self.assertTrue(r2["partial"])
        missing = [m for m in r2["member_scores"]
                   if m["total"] is None]
        self.assertEqual(len(missing), 1)

    async def test_team_rows_missing_strokeplay_round(self):
        # The Vikings post no R2 cards at all: the team still ranks on
        # R1 alone, with R2 shown as not started.
        tid, _, _ = await self._finish_two_squads(vikings_r2=())
        rows, scoreless = await lr._team_rows(
            self.db_path, await db.get_tournament(self.db_path, tid))
        self.assertEqual(scoreless, [])
        vikings = next(r for r in rows if r["name"] == "Vikings")
        self.assertEqual(vikings["total"], 72)
        self.assertEqual(vikings["to_par"], 2)
        self.assertEqual(vikings["rounds_played"], 1)
        r2 = vikings["rounds"][1]
        self.assertIsNone(r2["total"])
        self.assertEqual(r2["status"], "not_started")

    async def test_final_standings_points_mixed(self):
        tid, _, _ = await self._finish_two_squads()
        pts = await lr.final_standings_points(self.db_path, tid)
        by_pid = {p["player_discord_id"]: p for p in pts}
        # 1st = 100 -> 50 each; 2nd = 90 -> 45 each.
        for pid in ("p1", "p2", "p3"):
            self.assertEqual(by_pid[pid]["points"], 50)
            self.assertEqual(by_pid[pid]["position"], 1)
        for pid in ("p4", "p5", "p6"):
            self.assertEqual(by_pid[pid]["points"], 45)
            self.assertEqual(by_pid[pid]["position"], 2)

    async def test_embed_renders_mixed_board(self):
        tid, _, _ = await self._finish_two_squads()
        embed = await lr.build_leaderboard_embed(self.db_path, tid)
        self.assertIsNotNone(embed)
        # Team rows are embed fields, not the description (which is
        # just the header: format • course • rounds).
        fields = " ".join(f"{f.name} {f.value}" for f in embed.fields)
        self.assertIn("Vikings", fields)
        self.assertIn("288", fields)

    # -- migration -----------------------------------------------------
    async def test_migration_adds_team_scoring_and_round_format(self):
        # A database created before team scoring existed: no
        # team_scoring column, no 'mixed' in the format CHECK, no
        # rounds.format column. init_db must add all three and keep
        # the old rows usable.
        path = os.path.join(self.tmp.name, "old.db")
        con = sqlite3.connect(path)
        con.execute(
            "CREATE TABLE tournaments("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " guild_id TEXT NOT NULL, name TEXT NOT NULL,"
            " format TEXT NOT NULL CHECK(format IN"
            " ('stroke','match','best_ball','alt_shot','scramble')),"
            " league TEXT NOT NULL DEFAULT 'protour',"
            " holes INTEGER NOT NULL,"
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
            "CREATE TABLE rounds("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " tournament_id INTEGER NOT NULL,"
            " round_number INTEGER NOT NULL CHECK(round_number BETWEEN 1 AND 5),"
            " tee_position TEXT NOT NULL DEFAULT 'middle',"
            " pin_position TEXT NOT NULL DEFAULT 'white',"
            " wind_strength TEXT NOT NULL DEFAULT 'moderate',"
            " start_date TEXT, end_date TEXT, course TEXT, pars TEXT,"
            " UNIQUE(tournament_id, round_number))")
        con.execute(
            "INSERT INTO tournaments (guild_id, name, format, holes,"
            " course, created_by, created_at)"
            " VALUES ('guild1', 'Old', 'scramble', 18, 'Course A',"
            " 'admin1', '2026-01-01')")
        con.commit()
        con.close()
        await db.init_db(path)
        t = await db.get_tournament(path, 1)
        self.assertIsNone(t["team_scoring"])
        # The migrated schema accepts a mixed tournament + formats.
        tid = await db.create_tournament(
            path, "guild1", "New Mixed", "mixed", 18,
            "Pebble Beach Golf Links", PARS_18, None, "admin1",
            league="gga_teams", team_scoring="cumulative",
            rounds=ROUNDS_MIXED)
        t = await db.get_tournament(path, tid)
        self.assertEqual(t["team_scoring"], "cumulative")
        rounds = await db.list_rounds(path, tid)
        self.assertEqual([r["format"] for r in rounds],
                         ["scramble", "strokeplay"])
        # The old row survived the table rebuild.
        old = await db.get_tournament(path, 1)
        self.assertEqual(old["name"], "Old")

    # -- reset-ids -----------------------------------------------------
    async def test_reset_ids_preserves_new_fields(self):
        doomed = await db.create_tournament(
            self.db_path, "guild1", "Doomed", "stroke", 18,
            "Pebble Beach Golf Links", PARS_18, None, "admin1")
        tid, _, _ = await self._finish_two_squads()
        self.assertEqual(tid, doomed + 1)
        report = await db.reset_tournament_ids(self.db_path,
                                               keep_ids=(tid,))
        self.assertEqual(report["deleted"], [doomed])
        self.assertEqual(report["renumbered"], {tid: 1})
        t = await db.get_tournament(self.db_path, 1)
        self.assertEqual(t["format"], "mixed")
        self.assertEqual(t["team_scoring"], "cumulative")
        rounds = await db.list_rounds(self.db_path, 1)
        self.assertEqual([r["format"] for r in rounds],
                         ["scramble", "strokeplay"])


@unittest.skipIf(tc is None, "tournaments cog not importable")
class ResolveRoundFormatsTest(unittest.TestCase):
    """Per-round formats given without Mixed derive Mixed when the
    rounds differ (Cayden 2026-12-01) — the creator never has to pick
    Mixed first."""

    def test_differing_rounds_derive_mixed(self):
        fmt, n, fmts = tc.resolve_round_formats(
            "scramble", ["scramble", "strokeplay"], "gga_teams")
        self.assertEqual(fmt, "mixed")
        self.assertEqual(n, 2)
        self.assertEqual(fmts, ["scramble", "strokeplay"])

    def test_uniform_rounds_keep_format_and_drop_list(self):
        fmt, n, fmts = tc.resolve_round_formats(
            "stroke", ["strokeplay", "strokeplay"], "gga_teams")
        self.assertEqual(fmt, "stroke")
        self.assertEqual(n, 2)
        self.assertIsNone(fmts)

    def test_no_list_passthrough(self):
        self.assertEqual(
            tc.resolve_round_formats("scramble", None, "gga_teams"),
            ("scramble", None, None))

    def test_non_teams_league_rejected(self):
        with self.assertRaises(ValueError):
            tc.resolve_round_formats(
                "scramble", ["scramble", "strokeplay"], "protour")


if __name__ == "__main__":
    unittest.main()
