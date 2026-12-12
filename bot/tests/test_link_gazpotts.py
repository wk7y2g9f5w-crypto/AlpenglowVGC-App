"""Admin-confirmed gazpotts1035 -> GazPotts65 link (Cayden, 2026-12-11).

Simulates production as verified that night: a real GazPotts65 app
player, active gazpotts1035 placeholders with imported scores in both
solo leagues (0.818 confidence, below the auto bar), and a real Teams
member whose Squabbit strokeplay row stays unmatched until the link.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..",
                                "tools"))

import link_gazpotts  # noqa: E402
import setup_squabbit_placeholders as setup  # noqa: E402
from src import db, squabbit  # noqa: E402
from src import leaderboard_render as lr  # noqa: E402
from test_squabbit import PARS, table, teams_page  # noqa: E402

GUILD = setup.GUILD_ID
SPECS = {s["key"]: s for s in setup.SOURCES}


class LinkGazpottsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "test.db")
        self._db_path = setup.DB_PATH
        setup.DB_PATH = self.path
        await db.init_db(self.path)

        await db.upsert_player(self.path, "gaz", "GazPotts65")
        await db.set_golfplus_handle(self.path, "gaz", "GazPotts65")

        self.tids = {}
        for key, name in (("protour_sawgrass", "Players @ Sawgrass"),
                          ("ggaccessible_southwind", "Southwind")):
            spec = SPECS[key]
            self.tids[key] = await db.create_tournament(
                self.path, GUILD, name, "stroke", 18, "Course", PARS,
                None, "admin", start_date=spec["start"],
                end_date=spec["end"], league=spec["league"],
                rounds=[{"tee_position": "middle",
                         "pin_position": "white",
                         "wind_strength": "moderate"} for _ in range(2)])
        spec = SPECS["gga_teams_te_arai"]
        self.tids["gga_teams_te_arai"] = await db.create_tournament(
            self.path, GUILD, "Te Arai North", "mixed", 18,
            "Te Arai North", PARS, None, "admin",
            start_date=spec["start"], end_date=spec["end"],
            league="gga_teams", team_scoring="cumulative", rounds=[
                {"tee_position": "back", "pin_position": "white",
                 "wind_strength": "moderate", "format": "scramble"},
                {"tee_position": "middle", "pin_position": "red",
                 "wind_strength": "moderate", "format": "strokeplay"}])
        packers = await db.create_team(
            self.path, self.tids["gga_teams_te_arai"], "Packers", "admin")
        await db.add_team_member(self.path, packers, "gaz")
        for ph in ("Bushido", "Mike Roberts"):
            await db.add_team_placeholder(self.path, packers, ph)
        self.packers = packers

        self.pages = {
            SPECS["protour_sawgrass"]["url"]: table(
                [("gazpotts1035", ["-3", "-2"]),
                 ("Unknown Ace", ["+1", "E"])]),
            SPECS["ggaccessible_southwind"]["url"]: table(
                [("gazpotts1035", ["+7", "-"]),
                 ("Unknown Ace", ["+1", "E"])]),
            SPECS["gga_teams_te_arai"]["url"]: teams_page(
                [("Packers", ["-8", "-"])],
                [("gazpotts1035", ["-8", "-2"]),
                 ("Bushido", ["-8", "E"]),
                 ("Mike Roberts", ["-8", "+1"]),
                 ("SandTrap", ["-", "-20"])]),
        }
        for key, tid in self.tids.items():
            await db.set_squabbit_source(self.path, tid, SPECS[key]["url"])

    async def asyncTearDown(self):
        setup.DB_PATH = self._db_path
        self.tmp.cleanup()

    async def fetch(self, url):
        return self.pages[url]

    async def sync(self, key):
        return await squabbit.sync_squabbit_source(
            self.path, self.tids[key], fetch=self.fetch)

    async def test_link_claims_all_leagues_and_rerun_is_idempotent(self):
        # Production before the link: solo placeholders with scores,
        # Teams row unmatched beside the stray.
        for key in self.tids:
            await self.sync(key)
        teams = await self.sync("gga_teams_te_arai")
        self.assertEqual(teams["unmatched"], ["gazpotts1035", "SandTrap"])
        for league in ("protour", "ggaccessible"):
            ident = await link_gazpotts._identity(league)
            self.assertEqual(ident["status"], "active")

        # Official placeholder points on the completed Sawgrass finish,
        # so the claim has something real to transfer.
        season = await db.create_season(self.path, GUILD, "S", "admin",
                                        league="protour")
        saw = self.tids["protour_sawgrass"]
        await db.add_tournament_to_season(self.path, season, saw)
        await db.record_final_standings_points(
            self.path, season, saw,
            await lr.final_standings_points(self.path, saw))

        lines = await link_gazpotts.link(fetch=self.fetch)
        self.assertEqual(
            lines[0],
            "GAZ player=GazPotts65 protour=claimed"
            " ggaccessible=claimed gga_teams=claimed team=Packers")
        self.assertEqual(len(lines), 5)  # GAZ + SAW/SOUTH/TEAMS/SOURCES
        self.assertIn("matched=1 placeholders=1", lines[1])
        self.assertIn("matched=1 placeholders=1", lines[2])
        self.assertIn("matched_players=3", lines[3])
        self.assertTrue(lines[3].endswith("unmatched=SandTrap"))
        self.assertIn("attached=3/3", lines[4])
        self.assertIn("last_errors=0", lines[4])

        # Imported solo scores now belong to the real player, points
        # transferred exactly once, no placeholder left on the boards.
        for key in ("protour_sawgrass", "ggaccessible_southwind"):
            scores = [r for r in await db.list_imported_scores(
                self.path, self.tids[key])
                if r["source_name"] == "gazpotts1035"]
            self.assertTrue(scores)
            self.assertTrue(all(r["player_discord_id"] == "gaz"
                                for r in scores))
        standings = await db.get_season_standings(self.path, season)
        self.assertEqual([r["discord_id"] for r in standings
                          if not r["is_placeholder"]], ["gaz"])
        # His Teams strokeplay score imported onto his real slot.
        team_scores = [r for r in await db.list_imported_scores(
            self.path, self.tids["gga_teams_te_arai"])
            if r["source_name"] == "gazpotts1035"]
        self.assertEqual([(r["player_discord_id"], r["team_id"], r["to_par"])
                          for r in team_scores], [("gaz", self.packers, -2)])
        # No duplicate roster slot was created.
        self.assertEqual(await db.team_slot_count(self.path, self.packers), 3)

        # Rerun: same lines, same rows, points still counted once.
        before = {t: len(await db._fetchall(self.path, f"SELECT * FROM {t}"))
                  for t in ("league_placeholders", "placeholder_aliases",
                            "imported_scores", "season_points",
                            "placeholder_season_points", "team_members",
                            "team_placeholders")}
        self.assertEqual(await link_gazpotts.link(fetch=self.fetch), lines)
        after = {t: len(await db._fetchall(self.path, f"SELECT * FROM {t}"))
                 for t in before}
        self.assertEqual(after, before)

    async def test_teams_placeholder_slot_is_claimed(self):
        # Same link when Te Arai still holds him as a roster placeholder
        # rather than a real member.
        await db.remove_team_member(self.path, self.packers, "gaz")
        await db._execute(
            self.path,
            "INSERT INTO team_placeholders (team_id, placeholder_name,"
            " created_at) VALUES (?, 'gazpotts1035', ?)",
            (self.packers, db.utcnow_iso()))
        for key in self.tids:
            await self.sync(key)
        lines = await link_gazpotts.link(fetch=self.fetch)
        self.assertIn("gga_teams=claimed team=Packers", lines[0])
        self.assertIsNotNone(await db.get_player_team(
            self.path, self.tids["gga_teams_te_arai"], "gaz"))
        self.assertEqual(await db.team_slot_count(self.path, self.packers), 3)
        self.assertEqual(await link_gazpotts.link(fetch=self.fetch), lines)

    async def test_missing_player_stops_clearly(self):
        await db._execute(
            self.path, "UPDATE players SET golfplus_handle = 'SomeoneElse'")
        with self.assertRaisesRegex(RuntimeError, "exactly one"):
            await link_gazpotts.link(fetch=self.fetch)


if __name__ == "__main__":
    unittest.main()
