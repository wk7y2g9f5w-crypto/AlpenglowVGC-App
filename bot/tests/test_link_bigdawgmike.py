"""Admin-confirmed BigDawgMike = Mike Roberts (Cayden, 2026-12-12).

Production shape: Sawgrass and the Teams Packers roster say
"Mike Roberts", Southwind says "BigDawgMike", Harley is a separate
row in both solo events, and Sawgrass showed a DNF for a man with all
three rounds posted (+4/+19/+10) -- a real registered player beside
the scored placeholder.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..",
                                "tools"))

import link_bigdawgmike  # noqa: E402
import setup_squabbit_placeholders as setup  # noqa: E402
from src import db, squabbit  # noqa: E402
from src import leaderboard_render as lr  # noqa: E402
from test_squabbit import PARS, table, teams_page  # noqa: E402

GUILD = setup.GUILD_ID
SPECS = {s["key"]: s for s in setup.SOURCES}
ROUND = {"tee_position": "middle", "pin_position": "white",
         "wind_strength": "moderate"}


class LinkBigDawgMikeTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "test.db")
        self._db_path = setup.DB_PATH
        setup.DB_PATH = self.path
        await db.init_db(self.path)

        self.tids = {}
        for key, name, rounds in (
                ("protour_sawgrass", "Players @ Sawgrass", 3),
                ("ggaccessible_southwind", "Southwind", 2)):
            spec = SPECS[key]
            self.tids[key] = await db.create_tournament(
                self.path, GUILD, name, "stroke", 18, "Course", PARS,
                None, "admin", start_date=spec["start"],
                end_date=spec["end"], league=spec["league"],
                rounds=[dict(ROUND) for _ in range(rounds)])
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
        self.packers = await db.create_team(
            self.path, self.tids["gga_teams_te_arai"], "Packers", "admin")
        for ph in ("Bushido", "gazpotts1035", "Mike Roberts"):
            await db.add_team_placeholder(self.path, self.packers, ph)

        self.pages = {
            SPECS["protour_sawgrass"]["url"]: table(
                [("Mike Roberts", ["+4", "+19", "+10"]),
                 ("Harley", ["+1", "E", "-2"])], rounds=3),
            SPECS["ggaccessible_southwind"]["url"]: table(
                [("BigDawgMike", ["+23", "+10"]),
                 ("Harley", ["E", "+5"])]),
            SPECS["gga_teams_te_arai"]["url"]: teams_page(
                [("Packers", ["-8", "-"])],
                [("Bushido", ["-8", "E"]),
                 ("gazpotts1035", ["-8", "-2"]),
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

    async def sync_all(self):
        for key, tid in self.tids.items():
            await squabbit.sync_squabbit_source(
                self.path, tid, fetch=self.fetch)

    async def aliases(self, league):
        return {r["normalized_name"] for r in await db._fetchall(
            self.path,
            "SELECT normalized_name FROM placeholder_aliases"
            " WHERE guild_id = ? AND league = ?", (GUILD, league))}

    async def harley_untouched(self):
        for league in ("protour", "ggaccessible"):
            ident = await link_bigdawgmike._identity(league, "Harley")
            self.assertEqual(ident["status"], "active")
            self.assertIsNone(ident["mapped_golfplus_handle"])
            rows = await db._fetchall(
                self.path, "SELECT * FROM placeholder_aliases"
                " WHERE placeholder_id = ?", (ident["id"],))
            self.assertEqual([r["source_name"] for r in rows], ["Harley"])

    async def row_counts(self):
        return {t: len(await db._fetchall(self.path, f"SELECT * FROM {t}"))
                for t in ("league_placeholders", "placeholder_aliases",
                          "imported_scores", "season_points",
                          "placeholder_season_points", "team_members",
                          "team_placeholders", "players")}

    async def test_real_player_false_dnf_cleared_and_rerun_idempotent(self):
        # In the app as Mike Roberts / BigDawgMike and registered for
        # Sawgrass, but the scored placeholder is a separate identity:
        # the real row has no scores, so a closed round makes him DNF.
        await db.upsert_player(self.path, "mike", "Mike Roberts")
        await db.set_golfplus_handle(self.path, "mike", "BigDawgMike")
        await self.sync_all()
        saw = self.tids["protour_sawgrass"]
        await db.register_player(self.path, saw, "mike")
        await db._execute(
            self.path, "UPDATE rounds SET end_date = '2026-12-08'"
            " WHERE tournament_id = ? AND round_number = 1", (saw,))
        tournament = await db.get_tournament(self.path, saw)
        self.assertIn("mike", {d["player_discord_id"]
                               for d in await lr.dnf_rows(self.path,
                                                          tournament)})

        lines = await link_bigdawgmike.link(fetch=self.fetch)
        self.assertEqual(
            lines[0],
            "MIKE player=found protour=claimed ggaccessible=claimed"
            " gga_teams=claimed team=Packers saw_dnf=false")
        self.assertEqual(len(lines), 5)
        self.assertIn("matched=1 placeholders=1", lines[1])  # Harley left
        self.assertIn("matched=1 placeholders=1", lines[2])
        self.assertIn("matched_players=3", lines[3])
        self.assertTrue(lines[3].endswith("unmatched=SandTrap"))
        self.assertIn("attached=3/3", lines[4])
        self.assertIn("last_errors=0", lines[4])

        # Not DNF, and ranked on the imported +4/+19/+10.
        self.assertNotIn("mike", {d["player_discord_id"]
                                  for d in await lr.dnf_rows(self.path,
                                                             tournament)})
        ranked, _ = await lr._stroke_ranked(self.path, tournament)
        mine = [r for r in ranked if r["player_discord_id"] == "mike"]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["to_par"], 33)
        self.assertEqual(mine[0]["rounds_played"], 3)
        # Both names alias in every league; Packers slot is his, once.
        for league in ("protour", "ggaccessible", "gga_teams"):
            self.assertLessEqual({"mikeroberts", "bigdawgmike"},
                                 await self.aliases(league))
        self.assertEqual((await db.get_player_team(
            self.path, self.tids["gga_teams_te_arai"], "mike"))["name"],
            "Packers")
        self.assertEqual(await db.team_slot_count(self.path, self.packers), 3)
        await self.harley_untouched()

        before = await self.row_counts()
        self.assertEqual(await link_bigdawgmike.link(fetch=self.fetch), lines)
        self.assertEqual(await self.row_counts(), before)

    async def no_player_then_joins_as(self, joining):
        await self.sync_all()
        lines = await link_bigdawgmike.link(fetch=self.fetch)
        self.assertEqual(
            lines[0],
            "MIKE player=none protour=aliased"
            " ggaccessible=aliased gga_teams=aliased"
            " team=Packers saw_dnf=false")
        # No player invented; display + mapped cover both names.
        self.assertEqual(await db._fetchall(
            self.path, "SELECT * FROM players"), [])
        for league, mapped in (("protour", "BigDawgMike"),
                               ("ggaccessible", "Mike Roberts"),
                               ("gga_teams", "BigDawgMike")):
            ident = await link_bigdawgmike._identity(
                league, "Mike Roberts")
            self.assertEqual(ident["status"], "active")
            self.assertEqual(ident["mapped_golfplus_handle"],
                             mapped)
            self.assertEqual(
                (await link_bigdawgmike._identity(
                    league, "BigDawgMike"))["id"], ident["id"])
        await self.harley_untouched()
        before = await self.row_counts()
        self.assertEqual(
            await link_bigdawgmike.link(fetch=self.fetch), lines)
        self.assertEqual(await self.row_counts(), before)

        # He joins later under either name and claims all three.
        await db.upsert_player(self.path, "mike", "Mike Roberts")
        await db.set_golfplus_handle(self.path, "mike", joining)
        for league in ("protour", "ggaccessible", "gga_teams"):
            ident = await link_bigdawgmike._identity(
                league, "Mike Roberts")
            self.assertEqual(
                (ident["status"], ident["claimed_by"]),
                ("claimed", "mike"), league)
        self.assertEqual((await db.get_player_team(
            self.path, self.tids["gga_teams_te_arai"],
            "mike"))["name"], "Packers")

    async def test_no_player_then_joins_as_bigdawgmike(self):
        await self.no_player_then_joins_as("BigDawgMike")

    async def test_no_player_then_joins_as_mike_roberts(self):
        await self.no_player_then_joins_as("Mike Roberts")

    async def test_multiple_players_stops_before_any_change(self):
        await db.upsert_player(self.path, "a", "Mike Roberts")
        await db.upsert_player(self.path, "b", "Someone")
        await db.set_golfplus_handle(self.path, "b", "BigDawgMike")
        await self.sync_all()
        before = await self.row_counts()
        with self.assertRaisesRegex(link_bigdawgmike.Stop,
                                    "stop=multiple_players"):
            await link_bigdawgmike.link(fetch=self.fetch)
        self.assertEqual(await self.row_counts(), before)

    async def test_separate_identities_in_one_league_stops(self):
        await self.sync_all()
        await db.ensure_league_placeholder(
            self.path, GUILD, "protour", "BigDawgMike",
            self.tids["protour_sawgrass"], auto_match=False)
        before = await self.row_counts()
        with self.assertRaisesRegex(link_bigdawgmike.Stop,
                                    "stop=separate_identities league=protour"):
            await link_bigdawgmike.link(fetch=self.fetch)
        self.assertEqual(await self.row_counts(), before)


if __name__ == "__main__":
    unittest.main()
