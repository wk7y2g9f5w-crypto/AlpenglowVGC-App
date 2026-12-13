"""Fazio Canyon Squabbit link script (Cayden, 2026-12-13)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..",
                                "tools"))

import link_fazio_squabbit as fazio  # noqa: E402
import setup_squabbit_placeholders as setup  # noqa: E402
from src import db  # noqa: E402
from test_squabbit import PARS, table  # noqa: E402

GUILD = setup.GUILD_ID


class LinkFazioSquabbitTest(unittest.IsolatedAsyncioTestCase):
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
        # An existing source that must come through untouched.
        self.south = await db.create_tournament(
            self.path, GUILD, "Southwind The Masters", "stroke", 18,
            "TPC Southwind", PARS, None, "admin", start_date="2026-12-07",
            end_date="2026-12-12", league="ggaccessible", rounds=rounds)
        await db.set_squabbit_source(
            self.path, self.south,
            "https://app.squabbitgolf.com/w/tournament/l47KkFq84WU", True)

        # Confirmed identities exactly as production carries them.
        for pid, handle, alias in (("gaz", "GazPotts65", "gazpotts1035"),
                                   ("mike", "BigDawgMike", "Mike Roberts")):
            await db.upsert_player(self.path, pid, handle)
            await db.set_golfplus_handle(self.path, pid, handle)
            ident = await db.ensure_league_placeholder(
                self.path, GUILD, "ggaccessible", handle, self.south,
                auto_match=False)
            await db.add_placeholder_alias(self.path, ident, alias)
            await db.claim_league_placeholder(self.path, ident["id"], pid)
        # A real Hulk0331 in the app must NOT capture Hulk31: the pair is
        # below the auto-match bar and no link has been confirmed here.
        await db.upsert_player(self.path, "hulk", "Hulk0331")
        await db.set_golfplus_handle(self.path, "hulk", "Hulk0331")

        page = table([("Tom Hiensch", ["-", "-"]),
                      ("gazpotts1035", ["-", "-"]),
                      ("Mike Roberts", ["-", "-"]),
                      ("Hulk31", ["-", "-"]),
                      ("SandTrap", ["-", "-"])])
        # Squabbit labelled some empty pre-start rows DNF.
        self.page = page.replace("<td>1</td>", "<td>DNF</td>", 1)

    async def asyncTearDown(self):
        setup.DB_PATH = self._db_path
        self.tmp.cleanup()

    async def fetch(self, url):
        self.assertEqual(url, fazio.URL)
        return self.page

    async def test_attach_sync_empty_page_and_rerun(self):
        lines = await fazio.link(fetch=self.fetch)
        self.assertIn("source=attached enabled=1 net_official=true"
                      " mode=standard", lines[0])
        self.assertIn("season=7", lines[0])
        self.assertEqual(
            lines[1],
            "SYNC rows=5 matched=2 placeholders=3 scores_db=0"
            " imported_rows=0 error=none other_sources=1"
            " other_configs_unchanged=true")
        self.assertEqual(
            lines[2],
            "NAMES gazpotts1035=claimed:GazPotts65"
            " Mike_Roberts=claimed:BigDawgMike"
            " Hulk31=active:Hulk31 SandTrap=active:SandTrap")
        self.assertEqual(lines[3], "REVIEW1 Tom_Hiensch|Hulk31|SandTrap")
        self.assertEqual(await db.list_imported_scores(self.path, self.fazio),
                         [])
        self.assertEqual(
            await db.tournament_scoring_mode(self.path, self.fazio),
            "standard")

        again = await fazio.link(fetch=self.fetch)
        self.assertIn("source=already_attached", again[0])
        self.assertEqual(again[1:], lines[1:])

    async def test_different_existing_source_stops_unchanged(self):
        other = "https://app.squabbitgolf.com/w/tournament/other"
        await db.set_squabbit_source(self.path, self.fazio, other, True)
        lines = await fazio.link(fetch=self.fetch)
        self.assertEqual(len(lines), 1)
        self.assertIn(f"stop=existing_source url={other}", lines[0])
        self.assertTrue(lines[0].endswith("changed=false"))
        source = await db.get_squabbit_source(self.path, self.fazio)
        self.assertEqual(source["url"], other)
        self.assertIsNone(source["last_attempt_at"])


if __name__ == "__main__":
    unittest.main()
