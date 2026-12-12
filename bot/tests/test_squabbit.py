"""League placeholders and Squabbit score sync (Cayden, 2026-12-11)."""
import asyncio
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src import db, squabbit
from src import leaderboard_render as lr
from src.cogs.squabbit_sync import SquabbitSync

PARS = ",".join(["4"] * 17 + ["3"])  # par 71


def table(rows, rounds=2):
    head = "".join(f"<th>{x}</th>" for x in
                   ["#", "Name"] + [f"R{i}" for i in range(1, rounds + 1)]
                   + ["Tot"])
    body = ""
    for i, (name, scores) in enumerate(rows, 1):
        body += "<tr>" + "".join(
            f"<td>{x}</td>" for x in [i, name, *scores, "-"]) + "</tr>"
    return f"<table><tr>{head}</tr>{body}</table>"


def teams_page(scramble, stroke):
    return (
        '<button class="format-chip" data-format="b">Strokeplay</button>'
        '<button class="format-chip" data-format="a">Round 1 Scramble</button>'
        '<button class="format-chip" data-format="c">'
        'Overall Team Total (Team Sum)</button>'
        f'<div data-format="c">{table([("Raiders", ["+99", "+99"])])}</div>'
        f'<div data-format="b">{table(stroke)}</div>'
        f'<div data-format="a">{table(scramble)}</div>')


class SquabbitTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "test.db")
        await db.init_db(self.path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def player(self, pid, handle):
        await db.upsert_player(self.path, pid, handle)
        await db.set_golfplus_handle(self.path, pid, handle)

    async def tournament(self, name="Sawgrass", league="protour",
                         start="2099-01-10", end="2099-01-15", rounds=2):
        return await db.create_tournament(
            self.path, "g1", name, "stroke", 18, "Course", PARS, None,
            "admin", start_date=start, end_date=end, league=league,
            rounds=[{"tee_position": "middle", "pin_position": "white",
                     "wind_strength": "moderate"} for _ in range(rounds)])

    async def sync(self, tid, html):
        await db.set_squabbit_source(
            self.path, tid, "https://app.squabbitgolf.com/w/tournament/x")
        return await squabbit.sync_squabbit_source(
            self.path, tid, fetch=lambda url: self._html(html))

    async def _html(self, html):
        return html

    async def test_close_unique_ambiguous_and_review_names(self):
        self.assertGreaterEqual(
            db.placeholder_name_match("Bdog420", "Bdog420.2022")["confidence"], .9)
        self.assertGreaterEqual(
            db.placeholder_name_match("P-Lottery", "P_Lottery")["confidence"], .9)
        self.assertLess(
            db.placeholder_name_match("Hulk31", "Hulk0331")["confidence"], .9)
        self.assertLess(
            db.placeholder_name_match("Fuller Jay", "Fullerbigjay")["confidence"], .9)
        tid = await self.tournament()
        await self.player("w17", "WaterBoy17")
        await self.player("w18", "WaterBoy18")
        p = await db.ensure_league_placeholder(
            self.path, "g1", "protour", "Water Boy", tid)
        self.assertEqual(p["status"], "active")
        self.assertEqual(len(await db.placeholder_match_candidates(
            self.path, p)), 2)
        none = await db.ensure_league_placeholder(
            self.path, "g1", "protour", "Completely Different", tid)
        self.assertEqual(none["status"], "active")

    async def test_solo_entries_scores_app_card_and_last_good(self):
        earlier = await self.tournament("Earlier", start="2099-01-01",
                                        end="2099-01-05")
        tid = await self.tournament()
        future = await self.tournament("Future", start="2099-02-01",
                                       end="2099-02-05")
        await self.player("bdog", "Bdog420.2022")
        await self.player("hulk", "Hulk0331")
        html = table([("Bdog420", ["-3", "E"]),
                      ("Unknown Ace", ["+2", "-1"]),
                      ("Hulk31", ["+4", "-"])])
        result = await self.sync(tid, html)
        self.assertEqual((result["matched"], result["placeholders"]), (1, 2))
        self.assertEqual(len(await db.list_tournament_placeholders(
            self.path, earlier)), 0)
        self.assertEqual(len(await db.list_tournament_placeholders(
            self.path, future)), 2)
        ranked, _ = await lr._stroke_ranked(
            self.path, await db.get_tournament(self.path, tid))
        self.assertEqual(ranked[0]["player_discord_id"], "bdog")
        self.assertEqual(ranked[0]["rounds"][0]["source"], "Squabbit")
        self.assertTrue(next(r for r in ranked
                             if r["name"] == "Unknown Ace")["is_placeholder"])

        # A submitted app card permanently owns Bdog's R1 slot.
        await db.upsert_scorecard(self.path, tid, "bdog", None, None,
                                  [4] * 18, "verified", round_number=1)
        await self.sync(tid, table([("Bdog420", ["-20", "E"]),
                                    ("Unknown Ace", ["-", "-1"])]))
        ranked, _ = await lr._stroke_ranked(
            self.path, await db.get_tournament(self.path, tid))
        bdog = next(r for r in ranked if r["player_discord_id"] == "bdog")
        self.assertEqual(bdog["rounds"][0]["total"], 72)
        unknown = next(r for r in ranked if r["name"] == "Unknown Ace")
        self.assertEqual(unknown["rounds"][0]["to_par"], 2)  # dash kept

        with self.assertRaises(ValueError):
            await self.sync(tid, "<html>login</html>")
        self.assertTrue(await db.list_imported_scores(self.path, tid))
        self.assertIn("ValueError", (await db.get_squabbit_source(
            self.path, tid))["last_error"])

    async def test_placeholder_points_claim_transfer_and_undo(self):
        tid = await self.tournament()
        season = await db.create_season(self.path, "g1", "S", "admin",
                                        league="protour")
        await db.add_tournament_to_season(self.path, season, tid)
        await self.sync(tid, table([("Unknown Ace", ["-3", "-2"]),
                                    ("Partial Person", ["-20", "-"])]))
        rows = await lr.final_standings_points(self.path, tid)
        self.assertEqual(len(rows), 1)  # complete finishes only
        self.assertIsNotNone(rows[0]["placeholder_id"])
        await db.record_final_standings_points(self.path, season, tid, rows)
        standings = await db.get_season_standings(self.path, season)
        self.assertTrue(standings[0]["is_placeholder"])
        await self.player("ace", "RealAce")
        pid = rows[0]["placeholder_id"]
        await db.claim_league_placeholder(self.path, pid, "ace")
        standings = await db.get_season_standings(self.path, season)
        self.assertEqual(standings[0]["discord_id"], "ace")
        self.assertEqual(len(standings), 1)
        await db.undo_league_placeholder_claim(self.path, pid)
        standings = await db.get_season_standings(self.path, season)
        self.assertTrue(standings[0]["is_placeholder"])

    async def test_future_signup_close_claim(self):
        tid = await self.tournament()
        p = await db.ensure_league_placeholder(
            self.path, "g1", "protour", "TGC_Mkey44", tid)
        self.assertEqual(p["status"], "active")
        await self.player("mkey", "Mkey44")
        p = await db.get_league_placeholder(self.path, p["id"])
        self.assertEqual((p["status"], p["claimed_by"]), ("claimed", "mkey"))
        self.assertEqual(p["match_method"], "short_prefix")

    async def test_teams_partial_stray_play_order_and_points(self):
        tid = await db.create_tournament(
            self.path, "g1", "Te Arai North", "mixed", 18, "Te Arai North",
            PARS, None, "admin", start_date="2099-01-10",
            end_date="2099-01-15", league="gga_teams",
            team_scoring="cumulative", rounds=[
                {"tee_position": "back", "pin_position": "white",
                 "wind_strength": "moderate", "format": "scramble"},
                {"tee_position": "middle", "pin_position": "red",
                 "wind_strength": "moderate", "format": "strokeplay"}])
        await self.player("alumec", "Alumec")
        teams = {}
        for name, placeholders in (
                ("Raiders", ["Azmonsoon", "Gtimes2"]),
                ("Bills", ["Almost Neo", "Deetz", "Ephraim Israel"])):
            teams[name] = await db.create_team(self.path, tid, name, "admin")
            for ph in placeholders:
                await db.add_team_placeholder(self.path, teams[name], ph)
        await db.add_team_member(self.path, teams["Raiders"], "alumec")
        html = teams_page(
            [("Raiders", ["-8", "-"]), ("Bills", ["-6", "-"])],
            [("Alumec", ["-8", "-2"]), ("Azmonsoon", ["-8", "E"]),
             ("Gtimes2", ["-8", "+1"]), ("Almost Neo", ["-6", "-1"]),
             ("Deetz", ["-6", "+2"]), ("Ephraim Israel", ["-6", "-"]),
             ("SandTrap", ["-", "-20"])])
        result = await self.sync(tid, html)
        self.assertEqual(result["unmatched"], ["SandTrap"])
        self.assertTrue(await db.has_completed_round_team_card(
            self.path, tid, teams["Raiders"], 1))
        rows, _ = await lr._team_rows(
            self.path, await db.get_tournament(self.path, tid))
        raiders = next(r for r in rows if r["name"] == "Raiders")
        bills = next(r for r in rows if r["name"] == "Bills")
        self.assertEqual(raiders["to_par"], -9)
        self.assertEqual(raiders["rounds"][0]["source"], "Squabbit")
        self.assertEqual((bills["rounds"][1]["posted"],
                          bills["rounds"][1]["roster_size"]), (2, 3))
        points = await lr.final_standings_points(self.path, tid)
        self.assertEqual(len(points), 3)  # complete Raiders only
        self.assertEqual(sum(bool(r["placeholder_id"]) for r in points), 2)

    async def test_concurrent_placeholder_alias_source_and_score_inserts(self):
        # Render starts the API and bot against one SQLite file. Their
        # startup sweeps used to check for a placeholder, both see it
        # missing, and one crash on the UNIQUE identity constraint.
        # Separate aiosqlite connections exercise the same SQLite locks
        # as the two processes.
        tid = await self.tournament()
        names = ["Race Player", "Race-Player", "race player"]
        rows = await asyncio.gather(*(
            db.ensure_league_placeholder(
                self.path, "g1", "protour", names[i % len(names)], tid,
                auto_match=False)
            for i in range(18)))
        self.assertEqual(len({r["id"] for r in rows}), 1)
        self.assertEqual(len(await db._fetchall(
            self.path, "SELECT * FROM league_placeholders")), 1)
        self.assertEqual(len(await db._fetchall(
            self.path, "SELECT * FROM placeholder_aliases")), 1)
        self.assertEqual(len(await db._fetchall(
            self.path, "SELECT * FROM placeholder_entries")), 1)

        # An alias being attached to an existing identity can also race
        # creation of that spelling. Whichever writer wins, both callers
        # must agree on the identity the alias actually points to.
        canonical = await db.ensure_league_placeholder(
            self.path, "g1", "protour", "Canonical Person", tid,
            auto_match=False)
        aliased, ensured = await asyncio.gather(
            db.add_placeholder_alias(self.path, canonical, "Shared Alias"),
            db.ensure_league_placeholder(
                self.path, "g1", "protour", "Shared Alias", tid,
                auto_match=False))
        self.assertEqual(aliased["id"], ensured["id"])

        await asyncio.gather(*(
            db.set_squabbit_source(
                self.path, tid,
                "https://app.squabbitgolf.com/w/tournament/x")
            for _ in range(8)))
        self.assertEqual(len(await db._fetchall(
            self.path, "SELECT * FROM squabbit_sources")), 1)
        results = await asyncio.gather(*(
            db.upsert_imported_score(
                self.path, tid, 1, f"solo:{rows[0]['id']}", "solo",
                "Race Player", -3, placeholder_id=rows[0]["id"])
            for _ in range(18)))
        self.assertEqual(results.count("created"), 1)
        self.assertEqual(len(await db.list_imported_scores(self.path, tid)), 1)

    async def test_admin_clear_lock_and_loop(self):
        tid = await self.tournament()
        await self.sync(tid, table([("Unknown Ace", ["-3", "-"])]))
        score = (await db.list_imported_scores(self.path, tid))[0]
        await db.admin_update_imported_score(self.path, score["id"], clear=True)
        await self.sync(tid, table([("Unknown Ace", ["-9", "-"])]))
        score = (await db.list_imported_scores(self.path, tid))[0]
        self.assertIsNone(score["to_par"])
        self.assertEqual(SquabbitSync.squabbit_loop.minutes, 15.0)

    # -- GGAccessible: Squabbit's handicap-adjusted score is official
    # (Cayden, 2026-12-11). Squabbit applies the handicaps itself; an
    # app card is straight strokes and never overrides or ranks
    # against the net scores. ProTour app-card-wins is covered by
    # test_solo_entries_scores_app_card_and_last_good above.
    async def test_accessible_import_after_app_card_and_card_after(self):
        tid = await self.tournament("Southwind", league="ggaccessible")
        await self.player("net", "NetPlayer")
        # Verified gross cards first: 72/72 (+1 a round on par 71).
        for rn in (1, 2):
            await db.upsert_scorecard(self.path, tid, "net", None, None,
                                      [4] * 18, "verified", round_number=rn)
        # The import arriving afterwards is not suppressed/skipped.
        await self.sync(tid, table([("NetPlayer", ["-3", "-2"]),
                                    ("Unknown Ace", ["+1", "E"])]))
        t = await db.get_tournament(self.path, tid)
        ranked, pending = await lr._stroke_ranked(self.path, t)
        self.assertEqual(pending, [])
        row = ranked[0]
        self.assertEqual(row["player_discord_id"], "net")
        self.assertEqual([d["source"] for d in row["rounds"]],
                         ["Squabbit", "Squabbit"])
        self.assertEqual(row["to_par"], -5)
        # A later (much better) gross submission does not displace it.
        for rn in (1, 2):
            await db.upsert_scorecard(self.path, tid, "net", None, None,
                                      [3] * 18, "verified", round_number=rn)
        self.assertTrue(all(not r["suppressed"] for r in
                            await db.list_imported_scores(self.path, tid)))
        ranked, _ = await lr._stroke_ranked(
            self.path, t, include_in_progress=True)
        self.assertEqual(ranked[0]["to_par"], -5)
        # Leader/top-three and official points read the same ranking.
        self.assertEqual((await lr.get_leader(self.path, tid))["key"], "net")
        points = await lr.final_standings_points(self.path, tid)
        self.assertEqual(points[0]["player_discord_id"], "net")
        self.assertEqual(points[0]["position"], 1)
        # A row suppressed under the old app-card-wins rule heals on
        # the next sync instead of staying hidden forever.
        await db._execute(
            self.path, "UPDATE imported_scores SET suppressed = 1"
            " WHERE tournament_id = ? AND player_discord_id = 'net'",
            (tid,))
        await self.sync(tid, table([("NetPlayer", ["-3", "-2"]),
                                    ("Unknown Ace", ["+1", "E"])]))
        ranked, _ = await lr._stroke_ranked(self.path, t)
        self.assertEqual(ranked[0]["to_par"], -5)

    async def test_accessible_gross_only_unranked_and_no_points(self):
        tid = await self.tournament("Southwind", league="ggaccessible")
        await self.player("gross", "GrossOnly")
        await self.player("half", "HalfNet")
        # GrossOnly shoots the best straight strokes in the field and
        # HalfNet has a gross R2; neither gross score may count.
        for rn in (1, 2):
            await db.upsert_scorecard(self.path, tid, "gross", None, None,
                                      [3] * 18, "verified", round_number=rn)
        await db.upsert_scorecard(self.path, tid, "half", None, None,
                                  [3] * 18, "verified", round_number=2)
        await self.sync(tid, table([("Unknown Ace", ["-3", "-2"]),
                                    ("HalfNet", ["+2", "-"])]))
        t = await db.get_tournament(self.path, tid)
        ranked, pending = await lr._stroke_ranked(
            self.path, t, include_in_progress=True)
        self.assertEqual(pending, [])  # not appended after standings
        self.assertNotIn("gross", [r["player_discord_id"] for r in ranked])
        half = next(r for r in ranked if r["player_discord_id"] == "half")
        self.assertEqual((half["rounds_played"], half["to_par"]), (1, 2))
        self.assertEqual(half["rounds"][1]["status"], "awaiting_squabbit")
        self.assertIsNone(half["rounds"][1]["total"])
        points = await lr.final_standings_points(self.path, tid)
        self.assertEqual(len(points), 1)  # complete net finish only
        self.assertIsNotNone(points[0]["placeholder_id"])
        # The cards themselves are still stored; entry stayed open.
        self.assertEqual(len([c for c in await db.get_scorecards(self.path, tid)
                              if c["player_discord_id"] == "gross"]), 2)

    async def test_accessible_clear_lock_never_falls_back_to_gross(self):
        tid = await self.tournament("Southwind", league="ggaccessible")
        await self.player("net", "NetPlayer")
        for rn in (1, 2):
            await db.upsert_scorecard(self.path, tid, "net", None, None,
                                      [3] * 18, "verified", round_number=rn)
        await self.sync(tid, table([("NetPlayer", ["-3", "-2"])]))
        r2 = next(r for r in await db.list_imported_scores(self.path, tid)
                  if r["round_number"] == 2)
        await db.admin_update_imported_score(self.path, r2["id"], clear=True)
        await self.sync(tid, table([("NetPlayer", ["-3", "-9"])]))
        t = await db.get_tournament(self.path, tid)
        ranked, _ = await lr._stroke_ranked(self.path, t)
        self.assertEqual((ranked[0]["rounds_played"], ranked[0]["to_par"]),
                         (1, -3))
        self.assertEqual(await lr.final_standings_points(self.path, tid), [])

    async def test_accessible_pause_remove_and_no_source(self):
        # No source, no imports: Accessible behaves exactly as before.
        plain = await self.tournament("Plain", league="ggaccessible",
                                      start="2099-03-01", end="2099-03-05")
        await self.player("gross", "GrossOnly")
        for rn in (1, 2):
            await db.upsert_scorecard(self.path, plain, "gross", None, None,
                                      [4] * 18, "verified", round_number=rn)
        ranked, _ = await lr._stroke_ranked(
            self.path, await db.get_tournament(self.path, plain))
        self.assertEqual(ranked[0]["to_par"], 2)
        self.assertEqual(len(await lr.final_standings_points(
            self.path, plain)), 1)

        tid = await self.tournament("Southwind", league="ggaccessible")
        for rn in (1, 2):
            await db.upsert_scorecard(self.path, tid, "gross", None, None,
                                      [3] * 18, "verified", round_number=rn)
        await self.sync(tid, table([("GrossOnly", ["+4", "+5"])]))
        t = await db.get_tournament(self.path, tid)
        # Pausing only stops polling; the net stays official.
        await db.set_squabbit_source(
            self.path, tid, "https://app.squabbitgolf.com/w/tournament/x",
            enabled=False)
        ranked, _ = await lr._stroke_ranked(self.path, t)
        self.assertEqual(ranked[0]["to_par"], 9)
        # Removing the link stops the sync but keeps the net scores,
        # so gross still may not mix with them...
        await db.remove_squabbit_source(self.path, tid)
        ranked, _ = await lr._stroke_ranked(self.path, t)
        self.assertEqual(ranked[0]["to_par"], 9)
        # ...until an admin clears every imported score: then the
        # event is back to normal gross scoring.
        for r in await db.list_imported_scores(self.path, tid):
            await db.admin_update_imported_score(
                self.path, r["id"], clear=True)
        ranked, _ = await lr._stroke_ranked(self.path, t)
        self.assertEqual(ranked[0]["rounds"][0]["source"], "Alpenglow")
        self.assertEqual(ranked[0]["total"], 108)


if __name__ == "__main__":
    unittest.main()
