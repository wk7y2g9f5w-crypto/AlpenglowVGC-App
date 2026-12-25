"""Native GGA Teams boards (Cayden 2026-12-18): Scoreboard /
Singles / Standings computed by src/teams_boards.py from the app's
own scores, porting the Discord bot's rules.

Pinned here:
- a matchup counts only when both scrambles are in and both teams
  are fully posted in R2 (a partial R2 never moves a record);
- the Week 1 Bills +8 missing-player penalty (Ephraim Israel) fires
  only when he is the Bills' sole unposted player, counts as his
  entered score, and closes the round;
- Week 1 has no app scores (Ozarks is blank in the app by Cayden's
  ruling), so its finals are the seeded historical totals — records
  only, never a Week 1 scoreboard;
- records after Week 3 equal the Discord-known records;
- singles groups keep teammates together, order by subtotal, and
  THRU is F once a player posts, — until then;
- admin corrections (matchups / historical finals / penalties)
  recompute the boards, and non-admins cannot make them.
"""
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

from test_api import ApiTestCase, run, GUILD, main  # noqa: E402

from src import db  # noqa: E402

PARS_18 = "4,4,3,4,5,4,3,4,4,4,4,3,4,5,4,3,4,4"  # par 70

ROSTERS = {
    "Bears": ["Dislord", "Mkey44", "Tom Hiensch"],
    "Vikings": ["Stoogetime", "Haske", "Super.Dew"],
    "Packers": ["Bushido", "GazPotts65", "Mike Roberts"],
    "Cowboys": ["SKOL", "Bdog420.2022", "Hulk0331"],
    "49ers": ["Eggsiethered", "Bill Whitacre", "Fullerbigjay"],
    "Rams": ["Baron Von Chippy", "WaterBoy", "BillyB"],
    "Raiders": ["Alumec", "Azmonsoon", "Gtimes2"],
    "Browns": ["GoofyNr1", "therick1313", "Phenominon Skies"],
    "Ravens": ["Desparaux", "G00dkn1ght", "Ozzy"],
    "Colts": ["Big O NC", "Banana Man", "MayorNX"],
    "Bills": ["Almost Neo", "Deetz", "Ephraim Israel"],
    "Dolphins": ["theTank1027", "P_Lottery", "Rappinrabai89"],
}

# Week 2 (Cliffs) final totals, as the Discord boards recorded them.
WEEK2_TOTALS = {
    "Dolphins": -29, "Colts": -27, "Cowboys": -26, "Vikings": -24,
    "Raiders": -22, "49ers": -18, "Bills": -17, "Browns": -17,
    "Packers": -12, "Bears": -10, "Ravens": -7, "Rams": -6,
}
# Week 3 (Te Arai North) totals with the outcomes the Discord
# records show (Cowboys -8 / Bills -16 / Vikings -22 / Raiders -12
# are the real finals; the rest are set to the same outcomes).
WEEK3_TOTALS = {
    "Bears": -10, "Rams": -5, "Vikings": -22, "Raiders": -12,
    "Packers": -8, "Ravens": -11, "49ers": -14, "Browns": -2,
    "Cowboys": -8, "Bills": -16, "Dolphins": -13, "Colts": -9,
}
EXPECTED_RECORDS_AFTER_WEEK3 = {
    "49ers": "3-0-0", "Bears": "2-1-0", "Vikings": "2-1-0",
    "Ravens": "2-1-0", "Dolphins": "2-1-0", "Colts": "2-1-0",
    "Bills": "2-1-0", "Packers": "1-2-0", "Raiders": "1-2-0",
    "Cowboys": "1-2-0", "Browns": "0-3-0", "Rams": "0-3-0",
}


class TeamsBoardsApiTestCase(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.with_tz("7")
        self.season_id = None
        self.weeks = {}

    # -- data builders -------------------------------------------------
    def _admin_only(self, uid="7"):
        async def fake(discord_id):
            return discord_id == uid
        main.fetch_admin_status = fake

    def _mk_week(self, number, name, start_date):
        tid = run(db.create_tournament(
            self.db_path, GUILD, name, "mixed", 18,
            "Pebble Beach Golf Links", PARS_18, "teams week", "7",
            start_date=start_date, end_date=start_date,
            league="gga_teams", team_scoring="cumulative",
            rounds=[{"format": "scramble"}, {"format": "strokeplay"}],
        ))
        if self.season_id is None:
            self.season_id = run(db.create_season(
                self.db_path, GUILD, "GGA Teams Season 1", "7",
                league="gga_teams"))
        run(db.add_tournament_to_season(self.db_path, self.season_id, tid))
        teams = {}
        for team_name, players in ROSTERS.items():
            team_id = run(db.create_team(self.db_path, tid, team_name, "7"))
            for player in players:
                run(db.add_team_placeholder(self.db_path, team_id, player))
            teams[team_name] = team_id
        self.weeks[number] = (tid, teams)
        return tid, teams

    def _seed_team(self, tid, teams, team_name, r1, singles):
        """Seed one team's week the way Squabbit sync stores it: an
        imported scramble score plus one imported singles score per
        posted player (None = not posted)."""
        team_id = teams[team_name]
        if r1 is not None:
            run(db.upsert_imported_score(
                self.db_path, tid, 1, f"team:{team_id}", "team",
                team_name, r1, team_id=team_id))
        for player, to_par in zip(ROSTERS[team_name], singles):
            if to_par is None:
                continue
            ident = run(db.ensure_league_placeholder(
                self.db_path, GUILD, "gga_teams", player, tid,
                auto_match=False))
            run(db.upsert_imported_score(
                self.db_path, tid, 2,
                f"team_player:{team_id}:placeholder:{ident['id']}",
                "team_player", player, to_par,
                placeholder_id=ident["id"], team_id=team_id))

    def _seed_week(self, number, totals, r1_share=0):
        """Seed a full week from final totals: R1 = r1_share of the
        total, the rest split across the three singles (x, 0, 0)."""
        tid, teams = self.weeks[number]
        for team_name, total in totals.items():
            r1 = r1_share
            self._seed_team(tid, teams, team_name, r1,
                            [total - r1, 0, 0])

    def _boards(self, tid, uid="7"):
        r = self.client.get(f"/api/tournaments/{tid}/teams-boards",
                            headers=self.h(uid))
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _records(self, body):
        out = {}
        for division in body["standings"]["divisions"]:
            for team in division["teams"]:
                out[team["team"]] = team["record"]
        return out

    def _build_three_weeks(self):
        self._mk_week(1, "Ozarks National", "2026-11-30")
        self._mk_week(2, "Cliffs", "2026-12-05")
        self._mk_week(3, "Te Arai North", "2026-12-12")
        # Week 1 stays blank in the app (the seeded historical
        # finals carry its records); Weeks 2-3 get real scores.
        self._seed_week(2, WEEK2_TOTALS, r1_share=-4)
        self._seed_week(3, WEEK3_TOTALS, r1_share=-5)

    # -- records / standings -------------------------------------------
    def test_records_after_week3_match_discord(self):
        self._build_three_weeks()
        tid, _ = self.weeks[3]
        body = self._boards(tid)
        self.assertTrue(body["available"])
        self.assertEqual(body["week"], 3)
        self.assertEqual(self._records(body),
                         EXPECTED_RECORDS_AFTER_WEEK3)
        # The scoreboard carries the same records under the names.
        lines = {}
        for matchup in body["scoreboard"]["matchups"]:
            for side in ("home", "away"):
                lines[matchup[side]["team"]] = matchup[side]
        self.assertEqual(lines["Cowboys"]["record"], "1-2-0")
        self.assertEqual(lines["Bills"]["record"], "2-1-0")
        cowboys_bills = next(
            m for m in body["scoreboard"]["matchups"]
            if {m["home"]["team"], m["away"]["team"]} == {"Cowboys", "Bills"})
        self.assertEqual(cowboys_bills["status"], "FINAL")
        self.assertEqual(lines["Cowboys"]["total_to_par"], -8)
        self.assertEqual(lines["Bills"]["total_to_par"], -16)
        self.assertEqual(body["scoreboard"]["status"], "FINAL")
        self.assertTrue(body["standings"]["latest_week_final"])

    def test_week1_scoreboard_blank_but_records_seeded(self):
        self._build_three_weeks()
        tid, _ = self.weeks[1]
        body = self._boards(tid)
        # The historical finals are never shown as a Week 1
        # scoreboard: every line is unposted...
        for matchup in body["scoreboard"]["matchups"]:
            self.assertEqual(matchup["status"], "1ST HALF")
            for side in ("home", "away"):
                self.assertIsNone(matchup[side]["total_to_par"])
        # ...but the records already include Week 1's finals.
        records = self._records(body)
        self.assertEqual(records["Cowboys"], "1-0-0")
        self.assertEqual(records["Bills"], "0-1-0")
        self.assertEqual(records["Colts"], "1-0-0")
        self.assertEqual(records["Raiders"], "0-1-0")

    def test_partial_r2_never_final_and_record_waits(self):
        self._mk_week(1, "Ozarks National", "2026-11-30")
        self._mk_week(2, "Cliffs", "2026-12-05")
        tid, teams = self.weeks[2]
        # Bears fully in; Raiders missing one singles card.
        self._seed_team(tid, teams, "Bears", -6, [-4, 0, 0])
        self._seed_team(tid, teams, "Raiders", -6, [-4, 0, None])
        body = self._boards(tid)
        matchup = next(
            m for m in body["scoreboard"]["matchups"]
            if {m["home"]["team"], m["away"]["team"]} == {"Bears", "Raiders"})
        self.assertNotEqual(matchup["status"], "FINAL")
        self.assertEqual(matchup["status"], "2ND HALF")
        raiders = matchup["home"] if matchup["home"]["team"] == "Raiders" \
            else matchup["away"]
        self.assertEqual(raiders["posted"], {"entered": 2, "size": 3})
        # Only the seeded Week 1 result counts for either team:
        # Bears won Week 1, Raiders lost it.
        records = self._records(body)
        self.assertEqual(records["Bears"], "1-0-0")
        self.assertEqual(records["Raiders"], "0-1-0")

    def test_tied_matchup_gives_both_a_tie(self):
        self._mk_week(1, "Ozarks National", "2026-11-30")
        self._mk_week(2, "Cliffs", "2026-12-05")
        tid, teams = self.weeks[2]
        self._seed_team(tid, teams, "Bears", -6, [-4, 0, 0])
        self._seed_team(tid, teams, "Raiders", -5, [-5, 0, 0])
        body = self._boards(tid)
        records = self._records(body)
        streaks = {}
        for division in body["standings"]["divisions"]:
            for team in division["teams"]:
                streaks[team["team"]] = team["streak"]
        # Week 1: Bears won, Raiders lost. Week 2 ties at -10.
        self.assertEqual(records["Bears"], "1-0-1")
        self.assertEqual(records["Raiders"], "0-1-1")
        self.assertEqual(streaks["Bears"], "T1")
        self.assertEqual(streaks["Raiders"], "T1")

    def test_standings_ordering_wins_then_ties_then_total(self):
        self._build_three_weeks()
        tid, _ = self.weeks[3]
        body = self._boards(tid)
        divisions = {d["division"]: [t["team"] for t in d["teams"]]
                     for d in body["standings"]["divisions"]}
        # GAC EAST: Bills and Dolphins both 2-1-0; the lower season
        # total over final matchups orders them (Dolphins -43
        # ahead of Bills -27 once Week 1's seeds count).
        self.assertEqual(divisions["GAC EAST"],
                         ["Dolphins", "Bills", "Raiders"])
        self.assertEqual(divisions["GNC WEST"],
                         ["49ers", "Cowboys", "Rams"])

    # -- the Week 1 penalty ---------------------------------------------
    def test_week1_bills_penalty_closes_round(self):
        self._mk_week(1, "Ozarks National", "2026-11-30")
        tid, teams = self.weeks[1]
        # Packers fully in at -10. Bills: scramble in, two singles
        # in, Ephraim Israel the sole holdout -> +8 fires.
        self._seed_team(tid, teams, "Packers", -6, [-4, 0, 0])
        self._seed_team(tid, teams, "Bills", -6, [-4, 0, None])
        body = self._boards(tid)
        matchup = next(
            m for m in body["scoreboard"]["matchups"]
            if {m["home"]["team"], m["away"]["team"]} == {"Packers", "Bills"})
        self.assertEqual(matchup["status"], "FINAL")
        bills = matchup["home"] if matchup["home"]["team"] == "Bills" \
            else matchup["away"]
        self.assertEqual(bills["penalty"], 8)
        self.assertEqual(bills["posted"], {"entered": 3, "size": 3})
        self.assertEqual(bills["r2_to_par"], 4)  # -4 + 0 + 8
        self.assertEqual(bills["total_to_par"], -2)
        # Real app scores exist for Week 1, so the records come from
        # the computed boards, not the historical seed: Packers won.
        records = self._records(body)
        self.assertEqual(records["Packers"], "1-0-0")
        self.assertEqual(records["Bills"], "0-1-0")
        # Singles: Ephraim's row shows the penalty as his score.
        bills_group = next(g for g in body["singles"]["groups"]
                           if g["team"] == "Bills")
        ephraim = next(p for p in bills_group["players"]
                       if p["display_name"] == "Ephraim Israel")
        self.assertEqual(ephraim["to_par"], 8)
        self.assertEqual(ephraim["thru"], "F")
        self.assertEqual(ephraim["penalty"], 8)
        self.assertEqual(bills_group["subtotal_to_par"], 4)

    def test_week4_c_pot_no_show_penalties(self):
        # Cayden 2026-12-25: the no-show scale by pot is A +3 /
        # B +5 / C +7. In Week 4 (Tobacco Road), Almost Neo (Bills)
        # and WaterBoy (Rams) — both C pot — were each their team's
        # sole unposted R2 player, so +7 lands on each team's
        # singles score and counts as the third entered score.
        # They play each other in Week 4 (Rams-Bills).
        self._mk_week(1, "Ozarks National", "2026-11-30")
        self._mk_week(2, "Cliffs", "2026-12-05")
        self._mk_week(3, "Te Arai North", "2026-12-12")
        tid, teams = self._mk_week(4, "Tobacco Road", "2026-12-19")
        # Bills: R1 -11; Deetz -6 and Ephraim E posted, Almost Neo
        # out -> R2 = -6 + 0 + 7 = +1, total -10.
        self._seed_team(tid, teams, "Bills", -11, [None, -6, 0])
        # Rams: R1 -8; Baron -5 and BillyB +1 posted, WaterBoy
        # out -> R2 = -5 + 1 + 7 = +3, total -5.
        self._seed_team(tid, teams, "Rams", -8, [-5, None, 1])
        body = self._boards(tid)
        self.assertEqual(body["week"], 4)
        matchup = next(
            m for m in body["scoreboard"]["matchups"]
            if {m["home"]["team"], m["away"]["team"]} == {"Rams", "Bills"})
        self.assertEqual(matchup["status"], "FINAL")
        lines = {matchup[s]["team"]: matchup[s] for s in ("home", "away")}
        bills, rams = lines["Bills"], lines["Rams"]
        self.assertEqual(bills["penalty"], 7)
        self.assertEqual(bills["posted"], {"entered": 3, "size": 3})
        self.assertEqual(bills["r2_to_par"], 1)
        self.assertEqual(bills["total_to_par"], -10)
        self.assertEqual(rams["penalty"], 7)
        self.assertEqual(rams["posted"], {"entered": 3, "size": 3})
        self.assertEqual(rams["r2_to_par"], 3)
        self.assertEqual(rams["total_to_par"], -5)
        # Singles: each no-show's row shows the +7 as his score.
        groups = {g["team"]: g for g in body["singles"]["groups"]}
        neo = next(p for p in groups["Bills"]["players"]
                   if p["display_name"] == "Almost Neo")
        self.assertEqual(neo["to_par"], 7)
        self.assertEqual(neo["thru"], "F")
        self.assertEqual(neo["penalty"], 7)
        self.assertEqual(groups["Bills"]["subtotal_to_par"], 1)
        waterboy = next(p for p in groups["Rams"]["players"]
                        if p["display_name"] == "WaterBoy")
        self.assertEqual(waterboy["to_par"], 7)
        self.assertEqual(waterboy["thru"], "F")
        self.assertEqual(waterboy["penalty"], 7)
        self.assertEqual(groups["Rams"]["subtotal_to_par"], 3)

    def test_penalty_waits_while_two_are_out(self):
        self._mk_week(1, "Ozarks National", "2026-11-30")
        tid, teams = self.weeks[1]
        self._seed_team(tid, teams, "Packers", -6, [-4, 0, 0])
        self._seed_team(tid, teams, "Bills", -6, [-4, None, None])
        body = self._boards(tid)
        matchup = next(
            m for m in body["scoreboard"]["matchups"]
            if {m["home"]["team"], m["away"]["team"]} == {"Packers", "Bills"})
        self.assertNotEqual(matchup["status"], "FINAL")
        bills = matchup["home"] if matchup["home"]["team"] == "Bills" \
            else matchup["away"]
        self.assertIsNone(bills["penalty"])
        self.assertEqual(bills["posted"], {"entered": 1, "size": 3})

    # -- singles ---------------------------------------------------------
    def test_singles_grouping_order_and_thru(self):
        self._build_three_weeks()
        tid, _ = self.weeks[3]
        body = self._boards(tid)
        groups = body["singles"]["groups"]
        self.assertEqual(len(groups), 12)
        subtotals = [g["subtotal_to_par"] for g in groups]
        self.assertEqual(subtotals, sorted(subtotals))
        vikings = next(g for g in groups if g["team"] == "Vikings")
        # Week 3 singles were seeded (total - R1): Vikings -17
        # split (-17, 0, 0) in roster order Stoogetime/Haske/
        # Super.Dew; players sort by score, unposted last.
        self.assertEqual(vikings["subtotal_to_par"], -17)
        self.assertEqual(
            [p["display_name"] for p in vikings["players"]],
            ["Stoogetime", "Haske", "Super.Dew"])
        self.assertTrue(all(p["thru"] == "F" for p in vikings["players"]))

    def test_singles_unposted_player_sinks_with_dash(self):
        self._mk_week(1, "Ozarks National", "2026-11-30")
        self._mk_week(2, "Cliffs", "2026-12-05")
        tid, teams = self.weeks[2]
        self._seed_team(tid, teams, "Rams", -3, [None, -2, -1])
        body = self._boards(tid)
        rams = next(g for g in body["singles"]["groups"]
                    if g["team"] == "Rams")
        self.assertEqual(rams["subtotal_to_par"], -3)
        self.assertEqual(rams["posted"], {"entered": 2, "size": 3})
        self.assertEqual(rams["players"][-1]["display_name"],
                         "Baron Von Chippy")
        self.assertEqual(rams["players"][-1]["thru"], "—")
        self.assertIsNone(rams["players"][-1]["to_par"])

    def test_singles_player_card_opens_by_placeholder(self):
        self._build_three_weeks()
        tid, _ = self.weeks[3]
        body = self._boards(tid)
        vikings = next(g for g in body["singles"]["groups"]
                       if g["team"] == "Vikings")
        haske = next(p for p in vikings["players"]
                     if p["display_name"] == "Haske")
        self.assertIsNotNone(haske["placeholder_id"])
        r = self.client.get(
            f"/api/tournaments/{tid}/rounds/2/leaderboard-card",
            headers=self.h("7"),
            params={"placeholder_id": haske["placeholder_id"]})
        self.assertEqual(r.status_code, 200, r.text)
        card = r.json()
        self.assertEqual(card["subject"]["display_name"], "Haske")
        self.assertEqual(card["cards"][0]["kind"], "squabbit")
        self.assertIn("no hole-by-hole", card["cards"][0]["note"])

    # -- availability -----------------------------------------------------
    def test_boards_404_for_non_teams(self):
        r = self.client.get(
            f"/api/tournaments/{self.t_open}/teams-boards",
            headers=self.h("7"))
        self.assertEqual(r.status_code, 404)

    def test_boards_unavailable_without_season(self):
        tid = run(db.create_tournament(
            self.db_path, GUILD, "Loose Teams", "mixed", 18,
            "Pebble Beach Golf Links", PARS_18, "no season", "7",
            league="gga_teams", team_scoring="cumulative",
            rounds=[{"format": "scramble"}, {"format": "strokeplay"}]))
        body = self._boards(tid)
        self.assertFalse(body["available"])
        self.assertEqual(body["reason"], "no_teams_season")

    # -- admin corrections --------------------------------------------------
    def test_config_corrections_recompute_boards(self):
        self._build_three_weeks()
        tid, _ = self.weeks[3]
        url = f"/api/tournaments/{tid}/teams-board-config"
        # Non-admins can neither read nor write the config.
        self.assertEqual(self.client.get(url, headers=self.h("7"))
                         .status_code, 403)
        self.assertEqual(
            self.client.put(url, headers=self.h("7"), json={
                "week": 3, "matchups": []}).status_code, 403)
        self._admin_only()
        # Swap Week 3's Cowboys-Bills pairing for Cowboys-Raiders /
        # Vikings-Bills: the records move with the new pairings.
        swapped = [
            ["Bears", "Rams"], ["Vikings", "Bills"],
            ["Packers", "Ravens"], ["49ers", "Browns"],
            ["Cowboys", "Raiders"], ["Dolphins", "Colts"],
        ]
        r = self.client.put(url, headers=self.h("7"),
                            json={"week": 3, "matchups": swapped})
        self.assertEqual(r.status_code, 200, r.text)
        body = self._boards(tid)
        pairings = {frozenset((m["home"]["team"], m["away"]["team"]))
                    for m in body["scoreboard"]["matchups"]}
        self.assertIn(frozenset(("Cowboys", "Raiders")), pairings)
        # Cowboys (-8) now beat the Raiders (-12)? No: -12 is lower,
        # so the Raiders win and the Cowboys drop to 1-2-0 still,
        # while the Bills lose to the Vikings (-22 vs -16)...
        records = self._records(body)
        self.assertEqual(records["Vikings"], "2-1-0")
        self.assertEqual(records["Bills"], "1-2-0")
        # A bad pairing set is refused.
        r = self.client.put(url, headers=self.h("7"), json={
            "week": 3,
            "matchups": [["Bears", "Bears"]] + swapped[1:]})
        self.assertEqual(r.status_code, 422)
        # Clearing the Week 1 seed: with no app scores for Week 1,
        # its results vanish from the records (Bears drop a win).
        r = self.client.put(url, headers=self.h("7"), json={
            "week": 1, "historical_finals": None})
        self.assertEqual(r.status_code, 200, r.text)
        records = self._records(self._boards(tid))
        self.assertEqual(records["Bears"], "1-1-0")
        # Deleting the correction restores the seed.
        r = self.client.delete(
            url, headers=self.h("7"),
            params={"week": 1, "kind": "historical_finals"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["removed"])
        records = self._records(self._boards(tid))
        self.assertEqual(records["Bears"], "2-1-0")


del ApiTestCase
