"""Muirfield The Masters Squabbit link script (Cayden, 2026-12-16).

A live ProTour event, so unlike the Cliffs backfill the source is
attached enabled and joins the poll. ProTour is gross and app cards
win their slots; Squabbit's DNF position label and empty cells
invent no scores.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..",
                                "tools"))

import link_masters_squabbit as masters  # noqa: E402
import setup_squabbit_placeholders as setup  # noqa: E402
from src import db  # noqa: E402
from test_squabbit import PARS, table  # noqa: E402

GUILD = setup.GUILD_ID
ROUNDS = [{"tee_position": "back", "pin_position": "red",
           "wind_strength": "moderate"},
          {"tee_position": "middle", "pin_position": "white",
           "wind_strength": "low"},
          {"tee_position": "back", "pin_position": "black",
           "wind_strength": "moderate"}]
# The 2026-12-16 page in miniature, plus two posted scores the real
# page did not have yet: a DNF-marked empty row, Alumec (whose app
# card must win), and an unclaimed name.
PAGE = table([("Bdog420", ["-", "-", "-"]),
              ("Alumec", ["-20", "-", "-"]),
              ("SandTrap", ["-3", "-", "-"])],
             rounds=3).replace("<td>1</td>", "<td>DNF</td>", 1)


class LinkMastersSquabbitTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "test.db")
        self._db_path = setup.DB_PATH
        setup.DB_PATH = self.path
        await db.init_db(self.path)
        self.masters = await db.create_tournament(
            self.path, GUILD, "Muirfield The Masters", "stroke", 18,
            "Muirfield Village", PARS, None, "admin",
            start_date="2026-12-16", end_date="2026-12-24",
            league="protour", rounds=ROUNDS)
        await db._execute(
            self.path,
            "INSERT INTO seasons (id, guild_id, name, league, created_by,"
            " created_at) VALUES (6, ?, 'GGA ProTour Regular Season 2',"
            " 'protour', 'admin', ?)", (GUILD, db.utcnow_iso()))
        await db.add_tournament_to_season(self.path, 6, self.masters)
        # A live neighbour whose source config must not move.
        self.sawgrass = await db.create_tournament(
            self.path, GUILD, "Sawgrass The Players", "stroke", 18,
            "TPC Sawgrass", PARS, None, "admin", start_date="2026-12-06",
            end_date="2026-12-14", league="protour", rounds=ROUNDS)
        await db.set_squabbit_source(
            self.path, self.sawgrass,
            "https://app.squabbitgolf.com/w/tournament/r6XRwFlw9qJ", True)
        # Alumec's claimed ProTour identity, as production carries it,
        # and a submitted app card that owns his Round 1 slot.
        await db.upsert_player(self.path, "alumec", "Alumec")
        await db.set_golfplus_handle(self.path, "alumec", "Alumec")
        ident = await db.ensure_league_placeholder(
            self.path, GUILD, "protour", "Alumec", self.sawgrass,
            auto_match=False)
        await db.claim_league_placeholder(self.path, ident["id"], "alumec")
        await db.upsert_scorecard(self.path, self.masters, "alumec", None,
                                  None, [4] * 18, "verified",
                                  round_number=1)

    async def asyncTearDown(self):
        setup.DB_PATH = self._db_path
        self.tmp.cleanup()

    def fetch_of(self, page):
        async def fetch(url):
            self.assertEqual(url, masters.URL)
            return page
        return fetch

    async def test_attach_enabled_gross_app_card_wins_and_rerun(self):
        lines = await masters.link(fetch=self.fetch_of(PAGE))
        self.assertIn("name=Muirfield_The_Masters"
                      " dates=2026-12-16..2026-12-24 season=6", lines[0])
        self.assertIn("rounds=1,2,3 source_before=none", lines[0])
        self.assertEqual(
            lines[1],
            f"LINK state=attached url={masters.URL} enabled=1"
            " in_poll=true net_official=false mode=standard")
        self.assertEqual(
            lines[2],
            "SYNC rows=3 matched=1 placeholders=2 page_scores=2"
            " dnf_rows=1 scores_db=1 imported_rows=1 app_card_slots=1"
            " error=none other_sources=1 other_configs_unchanged=true")
        self.assertEqual(lines[3], "REVIEW1 Bdog420|SandTrap")
        # Only SandTrap's posted round imported: the DNF row's empty
        # cells invented nothing, and Alumec's -20 never displaced
        # his gross app card.
        imported = await db.list_imported_scores(self.path, self.masters)
        self.assertEqual([(r["source_name"], r["round_number"],
                           r["to_par"]) for r in imported],
                         [("SandTrap", 1, -3)])
        source = await db.get_squabbit_source(self.path, self.masters)
        self.assertEqual((source["url"], source["enabled"]),
                         (masters.URL, 1))
        self.assertIn(self.masters,
                      [s["tournament_id"]
                       for s in await db.list_squabbit_sources(self.path)])

        again = await masters.link(fetch=self.fetch_of(PAGE))
        self.assertIn("state=already_attached", again[1])
        self.assertEqual(again[2:], lines[2:])
        self.assertEqual(
            len(await db.list_imported_scores(self.path, self.masters)), 1)

        # A paused copy of the same source is put back in the poll.
        await db.set_squabbit_source(self.path, self.masters,
                                     masters.URL, False)
        resumed = await masters.link(fetch=self.fetch_of(PAGE))
        self.assertIn("state=already_attached_paused_enabled", resumed[1])
        self.assertIn("enabled=1 in_poll=true", resumed[1])

    async def test_empty_page_with_dnf_rows_imports_no_scores(self):
        page = table([("Bdog420", ["-", "-", "-"]),
                      ("Andrew Storey", ["-", "-", "-"]),
                      ("Alumec", ["-", "-", "-"])],
                     rounds=3).replace("<td>1</td>", "<td>DNF</td>", 1) \
                              .replace("<td>2</td>", "<td>DNF</td>", 1)
        lines = await masters.link(fetch=self.fetch_of(page))
        self.assertIn("page_scores=0 dnf_rows=2 scores_db=0"
                      " imported_rows=0", lines[2])
        self.assertEqual(
            await db.list_imported_scores(self.path, self.masters), [])

    async def test_unexpected_source_stops_before_fetch_unchanged(self):
        other = "https://app.squabbitgolf.com/w/tournament/other"
        await db.set_squabbit_source(self.path, self.masters, other, True)

        async def boom(url):
            raise AssertionError("must not fetch past an unexpected source")

        lines = await masters.link(fetch=boom)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].endswith(
            "stop=unexpected_source enabled=1 changed=false"))
        source = await db.get_squabbit_source(self.path, self.masters)
        self.assertEqual((source["url"], source["enabled"]), (other, 1))
        self.assertIsNone(source["last_attempt_at"])
        self.assertEqual(
            await db.list_imported_scores(self.path, self.masters), [])

    async def test_wrong_rounds_page_stops_unchanged(self):
        two_rounds = table([("Alumec", ["-2", "-4"])])
        lines = await masters.link(fetch=self.fetch_of(two_rounds))
        self.assertEqual(len(lines), 1)
        self.assertIn("stop=page_unusable changed=false", lines[0])
        self.assertIsNone(await db.get_squabbit_source(self.path,
                                                       self.masters))
        self.assertEqual(
            await db.list_imported_scores(self.path, self.masters), [])


if __name__ == "__main__":
    unittest.main()
