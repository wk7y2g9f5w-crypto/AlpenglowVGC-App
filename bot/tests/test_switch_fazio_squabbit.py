"""Fazio Canyon Squabbit replacement script (Cayden, 2026-12-14).

"Only the new tournament counts": the old page's posted scores must
not survive the switch, and clearing them must not lock their slots
against the scores those players post in the new tournament.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..",
                                "tools"))

import setup_squabbit_placeholders as setup  # noqa: E402
import switch_fazio_squabbit as switch  # noqa: E402
from src import db, squabbit  # noqa: E402
from test_squabbit import PARS, table  # noqa: E402

GUILD = setup.GUILD_ID
OLD_PAGE = table([("Bushido", ["-2", "-"]),
                  ("Tom Hiensch", ["+3", "-"]),
                  ("gazpotts1035", ["+3", "-"]),
                  ("Mike Roberts", ["+7", "-"]),
                  ("Hulk31", ["-", "-"]),
                  ("SandTrap", ["-", "-"])])
NEW_PAGE = table([("Baron Von Chippy", ["-1", "-"]),
                  ("Bushido", ["-", "-"]),
                  ("Tom Hiensch", ["-", "-"]),
                  ("gazpotts1035", ["-", "-"]),
                  ("BigDawgMike", ["-", "-"]),
                  ("STPMike", ["-", "-"]),
                  ("Hulk31", ["-", "-"]),
                  ("SandTrap", ["-", "-"])])


class SwitchFazioSquabbitTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "test.db")
        self._db_path = setup.DB_PATH
        setup.DB_PATH = self.path
        await db.init_db(self.path)
        rounds = [{"tee_position": "middle", "pin_position": "red",
                   "wind_strength": "moderate"},
                  {"tee_position": "back", "pin_position": "black",
                   "wind_strength": "low"}]
        self.fazio = await db.create_tournament(
            self.path, GUILD, "Fazio Canyon", "stroke", 18, "Fazio Canyon",
            PARS, None, "admin", start_date="2026-12-14",
            end_date="2026-12-19", league="ggaccessible", rounds=rounds)
        await db._execute(
            self.path,
            "INSERT INTO seasons (id, guild_id, name, league, created_by,"
            " created_at) VALUES (7, ?, 'GGAccessible Regular Season #2',"
            " 'ggaccessible', 'admin', ?)", (GUILD, db.utcnow_iso()))
        await db.add_tournament_to_season(self.path, 7, self.fazio)
        self.south = await db.create_tournament(
            self.path, GUILD, "Southwind The Masters", "stroke", 18,
            "TPC Southwind", PARS, None, "admin", start_date="2026-12-07",
            end_date="2026-12-12", league="ggaccessible", rounds=rounds)
        await db.set_squabbit_source(
            self.path, self.south,
            "https://app.squabbitgolf.com/w/tournament/l47KkFq84WU", True)
        for pid, handle, alias in (("gaz", "GazPotts65", "gazpotts1035"),
                                   ("mike", "BigDawgMike", "Mike Roberts")):
            await db.upsert_player(self.path, pid, handle)
            await db.set_golfplus_handle(self.path, pid, handle)
            ident = await db.ensure_league_placeholder(
                self.path, GUILD, "ggaccessible", handle, self.south,
                auto_match=False)
            await db.add_placeholder_alias(self.path, ident, alias)
            await db.claim_league_placeholder(self.path, ident["id"], pid)
        # The old tournament, synced, with its four posted scores.
        await db.set_squabbit_source(self.path, self.fazio,
                                     switch.OLD_URL, True)

        async def old_fetch(url):
            return OLD_PAGE

        await squabbit.sync_squabbit_source(self.path, self.fazio,
                                            fetch=old_fetch)

    async def asyncTearDown(self):
        setup.DB_PATH = self._db_path
        self.tmp.cleanup()

    def fetch_of(self, page):
        async def fetch(url):
            self.assertEqual(url, switch.NEW_URL)
            return page
        return fetch

    async def scored(self):
        return {(r["source_name"], r["round_number"]): r["to_par"]
                for r in await db.list_imported_scores(self.path, self.fazio)
                if r["to_par"] is not None and not r["suppressed"]}

    async def test_switch_clears_old_scores_points_and_purse(self):
        # Even a locked admin row and points/purse the old scores fed
        # must not survive "only the new tournament counts".
        mike = next(r for r in await db.list_imported_scores(
            self.path, self.fazio) if r["source_name"] == "Mike Roberts")
        await db.admin_update_imported_score(self.path, mike["id"],
                                             locked=True)
        bushido = next(r for r in await db.list_imported_scores(
            self.path, self.fazio) if r["source_name"] == "Bushido")
        await db._execute(
            self.path,
            "INSERT INTO season_points (season_id, tournament_id,"
            " player_discord_id, position, points) VALUES (7, ?, 'mike',"
            " 4, 100)", (self.fazio,))
        await db._execute(
            self.path,
            "INSERT INTO placeholder_season_points (season_id,"
            " tournament_id, placeholder_id, position, points)"
            " VALUES (7, ?, ?, 1, 500)",
            (self.fazio, bushido["placeholder_id"]))
        await db._execute(
            self.path,
            "INSERT INTO wallet_ledger (player_discord_id, amount, type,"
            " tournament_id, created_at) VALUES ('mike', 250,"
            " 'purse_earning', ?, ?)", (self.fazio, db.utcnow_iso()))

        lines = await switch.switch(fetch=self.fetch_of(NEW_PAGE))
        self.assertIn("source_before=old enabled=1 imported_rows=4"
                      " points_rows=2 purse_rows=1", lines[0])
        self.assertIn("Bushido:R1:-2", lines[1])
        self.assertIn("Mike_Roberts:R1:+7", lines[1])
        self.assertEqual(
            lines[2],
            f"SWITCH state=switched cleared_scores=4 cleared_points=2"
            f" cleared_purse=1 url={switch.NEW_URL} enabled=1"
            f" net_official=true mode=standard")
        self.assertIn("SYNC rows=8 matched=2 placeholders=6 scores_db=1"
                      " imported_rows=1 points_rows=0 purse_rows=0"
                      " error=none other_sources=1"
                      " other_configs_unchanged=true", lines[3])
        self.assertEqual(lines[4], "AFTER_SCORES1 Baron_Von_Chippy:R1:-1")
        self.assertIn("BigDawgMike=claimed:BigDawgMike", lines[5])
        self.assertEqual(await self.scored(),
                         {("Baron Von Chippy", 1): -1})

        # Re-run: nothing cleared, and Mike's once-locked slot takes
        # the score he posts in the new tournament.
        later = NEW_PAGE.replace("<td>BigDawgMike</td><td>-</td>",
                                 "<td>BigDawgMike</td><td>+2</td>")
        again = await switch.switch(fetch=self.fetch_of(later))
        self.assertIn("source_before=new", again[0])
        self.assertIn("state=already_switched cleared_scores=0"
                      " cleared_points=0 cleared_purse=0", again[2])
        self.assertEqual(await self.scored(),
                         {("Baron Von Chippy", 1): -1,
                          ("BigDawgMike", 1): 2})
        source = await db.get_squabbit_source(self.path, self.fazio)
        self.assertEqual((source["url"], source["enabled"]),
                         (switch.NEW_URL, 1))

    async def test_unusable_new_page_changes_nothing(self):
        async def dead(url):
            raise RuntimeError("404")

        lines = await switch.switch(fetch=dead)
        self.assertIn("stop=new_page_unusable changed=false", lines[-1])
        source = await db.get_squabbit_source(self.path, self.fazio)
        self.assertEqual((source["url"], source["enabled"]),
                         (switch.OLD_URL, 1))
        self.assertEqual(len(await self.scored()), 4)

    async def test_unexpected_source_stops_unchanged(self):
        other = "https://app.squabbitgolf.com/w/tournament/other"
        await db.set_squabbit_source(self.path, self.fazio, other, True)
        lines = await switch.switch(fetch=self.fetch_of(NEW_PAGE))
        self.assertEqual(len(lines), 1)
        self.assertIn(f"stop=unexpected_source url={other}", lines[0])
        self.assertTrue(lines[0].endswith("changed=false"))
        self.assertEqual(len(await self.scored()), 4)


if __name__ == "__main__":
    unittest.main()
