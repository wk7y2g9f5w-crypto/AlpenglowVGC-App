"""Admin-confirmed "ItzPlague 1" = Alumec (Cayden, 2027-01-01).

Production shape: Cayden's Spyglass Open entry was renamed on
Squabbit to "ItzPlague 1" (R1 +6 was first synced under "Alumec",
then the page started showing ItzPlague 1 with R1 +6 / R2 +4 /
R3 -1). The syncs created a separate active placeholder identity
for the new spelling beside his claimed "Alumec" identity, and the
claim path refuses a second claimed identity in the league -- the
fold in tools/link_itzplague1.py is what resolves it. Other Guy is
a stranger on the same page and must never be touched.

The seeded Spyglass tournament carries the post-extension end date
2027-01-04 (the event was extended from 2027-01-03 after the tool
was written) and its season 6 membership: the tool finds Spyglass
by that stable identity and never by its end date.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..",
                                "tools"))

import link_itzplague1 as tool  # noqa: E402
import setup_squabbit_placeholders as setup  # noqa: E402
from src import db, squabbit  # noqa: E402
from src import leaderboard_render as lr  # noqa: E402
from test_squabbit import PARS, table  # noqa: E402

GUILD = setup.GUILD_ID
CAYDEN = tool.EXPECTED_DISCORD_ID
SPYGLASS_URL = "https://app.squabbitgolf.com/w/tournament/PpzpV9eSY9G"
SPECS = {s["key"]: s for s in setup.SOURCES}
ROUND = {"tee_position": "middle", "pin_position": "white",
         "wind_strength": "moderate"}

PAGE_ALUMEC = table([("Alumec", ["+6", "-", "-"]),
                     ("Other Guy", ["+2", "-", "-"])], rounds=3)
PAGE_ITZPLAGUE = table([("ItzPlague 1", ["+6", "+4", "-1"]),
                        ("Other Guy", ["+2", "E", "+3"])], rounds=3)


class LinkItzPlague1Test(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "test.db")
        self._db_path = setup.DB_PATH
        setup.DB_PATH = self.path
        await db.init_db(self.path)

        await db.upsert_player(self.path, CAYDEN, "Alumec")
        await db.set_golfplus_handle(self.path, CAYDEN, "Alumec")

        self.spyglass = await db.create_tournament(
            self.path, GUILD, "Spyglass Hill", "stroke", 18,
            "Spyglass Hill", PARS, None, "admin",
            start_date="2026-12-26", end_date="2027-01-04",
            league="protour",
            rounds=[dict(ROUND) for _ in range(3)])
        await db.set_squabbit_source(self.path, self.spyglass,
                                     SPYGLASS_URL)
        await db._execute(
            self.path,
            "INSERT INTO seasons (id, guild_id, name, league, created_by,"
            " created_at) VALUES (6, ?, 'GGA ProTour Regular Season 2',"
            " 'protour', 'admin', ?)", (GUILD, db.utcnow_iso()))
        await db.add_tournament_to_season(self.path, 6, self.spyglass)
        spec = SPECS["ggaccessible_southwind"]
        self.southwind = await db.create_tournament(
            self.path, GUILD, "Southwind", "stroke", 18, "Course",
            PARS, None, "admin", start_date=spec["start"],
            end_date=spec["end"], league="ggaccessible",
            rounds=[dict(ROUND) for _ in range(2)])
        await db.set_squabbit_source(self.path, self.southwind,
                                     spec["url"])
        self.pages = {
            SPYGLASS_URL: PAGE_ALUMEC,
            spec["url"]: table([("Alumec", ["+3", "+1"])]),
        }
        # His GGAccessible identity, claimed the usual way (sync).
        await squabbit.sync_squabbit_source(
            self.path, self.southwind, fetch=self.fetch)
        # His GGA Teams identity, claimed outright.
        ident = await db.ensure_league_placeholder(
            self.path, GUILD, "gga_teams", "Alumec", None,
            auto_match=False)
        await db.claim_league_placeholder(
            self.path, ident["id"], CAYDEN,
            method="admin_confirmed", confidence=1.0)

        # Spyglass R1 lands under Alumec; then the page renames him.
        await squabbit.sync_squabbit_source(
            self.path, self.spyglass, fetch=self.fetch)
        self.pages[SPYGLASS_URL] = PAGE_ITZPLAGUE
        await squabbit.sync_squabbit_source(
            self.path, self.spyglass, fetch=self.fetch)

    async def asyncTearDown(self):
        setup.DB_PATH = self._db_path
        self.tmp.cleanup()

    async def fetch(self, url):
        return self.pages[url]

    async def identity(self, league, name):
        return await tool._by_name(league, name)

    async def row_counts(self):
        return {t: len(await db._fetchall(self.path, f"SELECT * FROM {t}"))
                for t in ("league_placeholders", "placeholder_aliases",
                          "imported_scores", "placeholder_entries",
                          "placeholder_season_points", "players")}

    async def seeded_state(self):
        """The production shape, asserted before every scenario."""
        alumec = await self.identity("protour", "Alumec")
        self.assertEqual((alumec["status"], alumec["claimed_by"]),
                         ("claimed", CAYDEN))
        stray = await self.identity("protour", "ItzPlague 1")
        self.assertEqual(stray["status"], "active")
        self.assertIsNone(stray["claimed_by"])
        scores = await tool._stray_scores(stray["id"])
        self.assertEqual(scores, [(self.spyglass, 1, 6),
                                  (self.spyglass, 2, 4),
                                  (self.spyglass, 3, -1)])
        return alumec, stray

    async def test_dry_run_changes_nothing(self):
        await self.seeded_state()
        before = await self.row_counts()
        lines = await tool.link(apply=False, fetch=self.fetch)
        self.assertIn("mode=dry_run", lines[0])
        protour = next(x for x in lines if x.startswith("LEAGUE protour"))
        self.assertIn("plan=fold", protour)
        self.assertIn("changed=false", protour)
        for league in ("ggaccessible", "gga_teams"):
            line = next(x for x in lines
                        if x.startswith(f"LEAGUE {league}"))
            self.assertIn("plan=alias", line)
        self.assertTrue(lines[-1].startswith("TOTAL leagues=3"))
        self.assertIn("stopped=0", lines[-1])
        self.assertEqual(await self.row_counts(), before)
        await self.seeded_state()

    async def test_apply_folds_itzplague_into_alumec(self):
        alumec, stray = await self.seeded_state()
        lines = await tool.link(apply=True, fetch=self.fetch)
        self.assertTrue(lines[-1].startswith("TOTAL leagues=3"))
        self.assertIn("changed=3", lines[-1])
        self.assertIn("stopped=0", lines[-1])

        # The spelling now resolves to Cayden's identity everywhere.
        for league in ("protour", "ggaccessible", "gga_teams"):
            target = await tool._by_alias(league, "ItzPlague 1")
            claimed = await tool._claimed(league, CAYDEN)
            self.assertEqual(len(claimed), 1, league)
            self.assertEqual(target["id"], claimed[0]["id"], league)
        # No ItzPlague identity was invented outside ProTour.
        for league in ("ggaccessible", "gga_teams"):
            self.assertIsNone(await self.identity(league, "ItzPlague 1"))

        # The stray is retired and empty; his rows are Cayden's.
        after = await db.get_league_placeholder(self.path, stray["id"])
        self.assertEqual(after["status"], "inactive")
        self.assertEqual(await tool._stray_scores(stray["id"]), [])
        rows = await db._fetchall(
            self.path,
            "SELECT * FROM imported_scores WHERE tournament_id = ?"
            " AND player_discord_id = ? ORDER BY round_number",
            (self.spyglass, CAYDEN))
        self.assertEqual([(r["round_number"], r["to_par"]) for r in rows],
                         [(1, 6), (2, 4), (3, -1)])
        self.assertTrue(all(r["placeholder_id"] == alumec["id"]
                            and not r["missing"] and not r["suppressed"]
                            for r in rows))

        # One ranked Cayden on the Spyglass board at +9; the stranger
        # beside him is exactly as the sync left him.
        tournament = await db.get_tournament(self.path, self.spyglass)
        ranked, _ = await lr._stroke_ranked(self.path, tournament)
        mine = [r for r in ranked if r["player_discord_id"] == CAYDEN]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["to_par"], 9)
        self.assertEqual(mine[0]["rounds_played"], 3)
        self.assertEqual([r for r in ranked if r["to_par"] == 9], mine)
        other = await self.identity("protour", "Other Guy")
        self.assertEqual(other["status"], "active")
        orows = await db._fetchall(
            self.path,
            "SELECT * FROM imported_scores WHERE placeholder_id = ?"
            " ORDER BY round_number", (other["id"],))
        self.assertEqual([(r["round_number"], r["to_par"]) for r in orows],
                         [(1, 2), (2, 0), (3, 3)])

    async def test_rerun_is_idempotent(self):
        await self.seeded_state()
        await tool.link(apply=True, fetch=self.fetch)
        before = await self.row_counts()
        lines = await tool.link(apply=True, fetch=self.fetch)
        self.assertIn("changed=0", lines[-1])
        self.assertIn("already_done=3", lines[-1])
        self.assertEqual(await self.row_counts(), before)

    async def test_stray_claimed_by_stranger_stops(self):
        _, stray = await self.seeded_state()
        await db.upsert_player(self.path, "rando", "Rando")
        await db.claim_league_placeholder(
            self.path, stray["id"], "rando",
            method="admin_confirmed", confidence=1.0)
        before = await self.row_counts()
        lines = await tool.link(apply=True, fetch=self.fetch)
        self.assertTrue(any("stop=stray_claimed_by_other" in x
                            for x in lines))
        self.assertTrue(any(x.startswith("ABORT no_changes")
                            for x in lines))
        self.assertEqual(await self.row_counts(), before)
        target = await tool._by_alias("protour", "ItzPlague 1")
        self.assertEqual(target["id"], stray["id"])

    async def test_stray_season_points_stop(self):
        _, stray = await self.seeded_state()
        # Season 6 itself is seeded in asyncSetUp; only the points
        # row for the stray is added here.
        await db._execute(
            self.path,
            "INSERT INTO placeholder_season_points (season_id,"
            " tournament_id, placeholder_id, position, points)"
            " VALUES (6, ?, ?, 16, 15)", (self.spyglass, stray["id"]))
        before = await self.row_counts()
        lines = await tool.link(apply=True, fetch=self.fetch)
        self.assertTrue(any("stop=stray_has_season_points" in x
                            for x in lines))
        self.assertEqual(await self.row_counts(), before)

    async def test_spyglass_end_date_not_part_of_identity(self):
        # Regression: the first production dry run aborted with
        # "protour_spyglass: expected one tournament, found []"
        # because the finder pinned Spyglass's pre-extension end
        # date (2027-01-03) after the event had been extended to
        # 2027-01-04. Any end date must find the same tournament.
        await self.seeded_state()
        await db.update_tournament(self.path, self.spyglass,
                                   end_date="2027-01-05")
        lines = await tool.link(apply=False, fetch=self.fetch)
        protour = next(x for x in lines if x.startswith("LEAGUE protour"))
        self.assertIn("plan=fold", protour)
        self.assertIn("stopped=0", lines[-1])

    async def test_missing_player_stops(self):
        await db._execute(
            self.path, "DELETE FROM players WHERE discord_id = ?",
            (CAYDEN,))
        before = await self.row_counts()
        lines = await tool.link(apply=True, fetch=self.fetch)
        self.assertTrue(any("stop=player_lookup" in x for x in lines))
        self.assertEqual(await self.row_counts(), before)


if __name__ == "__main__":
    unittest.main()
