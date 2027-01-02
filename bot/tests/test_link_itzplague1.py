"""Admin-confirmed "ItzPlague 1" = Alumec (Cayden, 2027-01-01).

Production shape (from the widened tool's production dry run): the
renamed spelling created a separate active placeholder identity in
TWO leagues beside Cayden's claimed "Alumec" identity -- ProTour
stray holding his Spyglass rounds (+6/+4/-1) and a GGAccessible
stray holding his River Highlands rounds (-1/+6, total +5). At
River Highlands the admin later renamed him back to "Alumec" on the
page, so his claimed identity ALSO holds rows for the same rounds
there: the fold must dedupe, leaving each round counted exactly
once under him. The claim path refuses a second claimed identity
in a league, so the fold in tools/link_itzplague1.py is what
resolves both strays. Other Guy is a stranger on the same pages
and must never be touched.

The seeded Spyglass tournament carries the post-extension end date
2027-01-04 (the event was extended from 2027-01-03 after the tool
was written) and its season 6 membership; River Highlands carries
its season 7 membership: the tool finds both by stable identity
and never by end date.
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
SPYGLASS_URL = tool.SPYGLASS_URL
RH_URL = tool.RIVER_HIGHLANDS_URL
SPECS = {s["key"]: s for s in setup.SOURCES}
ROUND = {"tee_position": "middle", "pin_position": "white",
         "wind_strength": "moderate"}

PAGE_ALUMEC = table([("Alumec", ["+6", "-", "-"]),
                     ("Other Guy", ["+2", "-", "-"])], rounds=3)
PAGE_ITZPLAGUE = table([("ItzPlague 1", ["+6", "+4", "-1"]),
                        ("Other Guy", ["+2", "E", "+3"])], rounds=3)
PAGE_RH_ITZPLAGUE = table([("ItzPlague 1", ["-1", "+6"]),
                           ("Other Guy", ["+2", "E"])], rounds=2)
PAGE_RH_ALUMEC = table([("Alumec", ["-1", "+6"]),
                        ("Other Guy", ["+2", "E"])], rounds=2)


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

        self.river_highlands = await db.create_tournament(
            self.path, GUILD, "River Highlands", "stroke", 18,
            "TPC River Highlands", PARS, None, "admin",
            start_date="2026-12-28", end_date="2027-01-02",
            league="ggaccessible",
            rounds=[dict(ROUND) for _ in range(2)])
        await db.set_squabbit_source(self.path, self.river_highlands,
                                     RH_URL)
        await db._execute(
            self.path,
            "INSERT INTO seasons (id, guild_id, name, league, created_by,"
            " created_at) VALUES (7, ?, 'GGAccessible Regular Season 2',"
            " 'ggaccessible', 'admin', ?)", (GUILD, db.utcnow_iso()))
        await db.add_tournament_to_season(self.path, 7,
                                          self.river_highlands)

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
            RH_URL: PAGE_RH_ITZPLAGUE,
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

        # River Highlands lands under ItzPlague 1 (a second stray);
        # then the admin renames him back on that page, so his
        # claimed identity picks up rows for the same rounds too.
        await squabbit.sync_squabbit_source(
            self.path, self.river_highlands, fetch=self.fetch)
        self.pages[RH_URL] = PAGE_RH_ALUMEC
        await squabbit.sync_squabbit_source(
            self.path, self.river_highlands, fetch=self.fetch)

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
        # The second stray, and the dedupe shape at River Highlands:
        # BOTH GGAccessible identities hold R1 -1 / R2 +6 there.
        self.gga_claimed = await self.identity("ggaccessible", "Alumec")
        self.assertEqual(
            (self.gga_claimed["status"], self.gga_claimed["claimed_by"]),
            ("claimed", CAYDEN))
        self.gga_stray = await self.identity("ggaccessible",
                                             "ItzPlague 1")
        self.assertEqual(self.gga_stray["status"], "active")
        self.assertIsNone(self.gga_stray["claimed_by"])
        self.assertEqual(await tool._stray_scores(self.gga_stray["id"]),
                         [(self.river_highlands, 1, -1),
                          (self.river_highlands, 2, 6)])
        claimed_rh = [s for s in
                      await tool._identity_scores(self.gga_claimed["id"])
                      if s[0] == self.river_highlands]
        self.assertEqual(claimed_rh, [(self.river_highlands, 1, -1),
                                      (self.river_highlands, 2, 6)])
        return alumec, stray

    async def test_dry_run_changes_nothing(self):
        await self.seeded_state()
        before = await self.row_counts()
        lines = await tool.link(apply=False, fetch=self.fetch)
        self.assertIn("mode=dry_run", lines[0])
        for league in ("protour", "ggaccessible"):
            line = next(x for x in lines
                        if x.startswith(f"LEAGUE {league}"))
            self.assertIn("plan=fold", line)
            self.assertIn("changed=false", line)
            # Both identities' rows are printed for the audit.
            for who in ("claimed", "stray"):
                self.assertTrue(
                    any(x.startswith(f"ROWS league={league} who={who}")
                        for x in lines), (league, who))
        gg = next(x for x in lines if x.startswith("LEAGUE ggaccessible"))
        self.assertIn(f"stray_scores={self.river_highlands}:R1=-1,"
                      f"{self.river_highlands}:R2=+6", gg)
        teams = next(x for x in lines if x.startswith("LEAGUE gga_teams"))
        self.assertIn("plan=alias", teams)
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
        # No ItzPlague identity was invented in GGA Teams; the
        # GGAccessible one is the retired stray, not a new identity.
        self.assertIsNone(await self.identity("gga_teams", "ItzPlague 1"))
        gga_stray = await db.get_league_placeholder(
            self.path, self.gga_stray["id"])
        self.assertEqual(gga_stray["status"], "inactive")
        self.assertEqual(await tool._stray_scores(self.gga_stray["id"]),
                         [])

        # The ProTour stray is retired and empty; his rows are his.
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

        # River Highlands deduped: each round exactly once under his
        # claimed identity, at the stray's scores.
        rh_rows = await db._fetchall(
            self.path,
            "SELECT * FROM imported_scores WHERE tournament_id = ?"
            " AND placeholder_id = ? AND to_par IS NOT NULL"
            " ORDER BY round_number",
            (self.river_highlands, self.gga_claimed["id"]))
        self.assertEqual([(r["round_number"], r["to_par"]) for r in rh_rows],
                         [(1, -1), (2, 6)])
        self.assertTrue(all(r["player_discord_id"] == CAYDEN
                            and not r["missing"] and not r["suppressed"]
                            for r in rh_rows))

        # One ranked Cayden per board: Spyglass +9, River Highlands
        # +5; the stranger beside him is exactly as the syncs left
        # him in both events.
        tournament = await db.get_tournament(self.path, self.spyglass)
        ranked, _ = await lr._stroke_ranked(self.path, tournament)
        mine = [r for r in ranked if r["player_discord_id"] == CAYDEN]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["to_par"], 9)
        self.assertEqual(mine[0]["rounds_played"], 3)
        self.assertEqual([r for r in ranked if r["to_par"] == 9], mine)
        rh = await db.get_tournament(self.path, self.river_highlands)
        ranked, _ = await lr._stroke_ranked(self.path, rh)
        mine = [r for r in ranked if r["player_discord_id"] == CAYDEN]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["to_par"], 5)
        self.assertEqual(mine[0]["rounds_played"], 2)
        other = await self.identity("protour", "Other Guy")
        self.assertEqual(other["status"], "active")
        orows = await db._fetchall(
            self.path,
            "SELECT * FROM imported_scores WHERE placeholder_id = ?"
            " ORDER BY round_number", (other["id"],))
        self.assertEqual([(r["round_number"], r["to_par"]) for r in orows],
                         [(1, 2), (2, 0), (3, 3)])
        ogg = await self.identity("ggaccessible", "Other Guy")
        orows = await db._fetchall(
            self.path,
            "SELECT * FROM imported_scores WHERE placeholder_id = ?"
            " ORDER BY round_number", (ogg["id"],))
        self.assertEqual([(r["round_number"], r["to_par"]) for r in orows],
                         [(1, 2), (2, 0)])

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

    async def test_ggaccessible_stray_season_points_stop(self):
        await self.seeded_state()
        # Season 7 is seeded in asyncSetUp; tournament 45 has not
        # completed, so a points row for the GGAccessible stray is
        # exactly the anomaly the guard exists to stop on.
        await db._execute(
            self.path,
            "INSERT INTO placeholder_season_points (season_id,"
            " tournament_id, placeholder_id, position, points)"
            " VALUES (7, ?, ?, 3, 60)",
            (self.river_highlands, self.gga_stray["id"]))
        before = await self.row_counts()
        lines = await tool.link(apply=True, fetch=self.fetch)
        self.assertTrue(any("stop=stray_has_season_points" in x
                            for x in lines))
        self.assertTrue(any(x.startswith("ABORT no_changes")
                            for x in lines))
        self.assertEqual(await self.row_counts(), before)
        # Neither fold ran: both strays still hold their scores.
        await self.seeded_state()

    async def test_entries_only_tournament_does_not_stop_fold(self):
        _, stray = await self.seeded_state()
        # A future ProTour page already lists him as ItzPlague 1
        # with no scores: an entries-only presence for the stray.
        future_url = "https://example.test/future-classic"
        future = await db.create_tournament(
            self.path, GUILD, "Future Classic", "stroke", 18,
            "Future Course", PARS, None, "admin",
            start_date="2027-02-01", end_date="2027-02-06",
            league="protour",
            rounds=[dict(ROUND) for _ in range(2)])
        await db.set_squabbit_source(self.path, future, future_url)
        self.pages[future_url] = table(
            [("ItzPlague 1", ["-", "-"]), ("Other Guy", ["-", "-"])],
            rounds=2)
        await squabbit.sync_squabbit_source(
            self.path, future, fetch=self.fetch)
        self.assertEqual(await tool._stray_scores(stray["id"]),
                         [(self.spyglass, 1, 6), (self.spyglass, 2, 4),
                          (self.spyglass, 3, -1)])
        self.assertIn(future, await tool._identity_entries(stray["id"]))

        lines = await tool.link(apply=False, fetch=self.fetch)
        protour = next(x for x in lines if x.startswith("LEAGUE protour"))
        self.assertIn("plan=fold", protour)
        self.assertIn(f"stray_entries_only={future}", protour)
        self.assertIn("stopped=0", lines[-1])

        lines = await tool.link(apply=True, fetch=self.fetch)
        self.assertIn("changed=3", lines[-1])
        self.assertIn("stopped=0", lines[-1])
        alumec = await self.identity("protour", "Alumec")
        self.assertIn(future,
                      await tool._identity_entries(alumec["id"]))
        self.assertEqual(await tool._identity_entries(stray["id"]), [])
        after = await db.get_league_placeholder(self.path, stray["id"])
        self.assertEqual(after["status"], "inactive")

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
