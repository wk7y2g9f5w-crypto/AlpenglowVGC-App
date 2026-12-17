"""League handicap shadow trial (Cayden, 2026-12-16).

Squabbit net stays official; our handicap is seeded once from Golf+
and then moves only on verified app rounds in that league's season,
after a tournament ends.
"""
import unittest
from datetime import date, timedelta

from test_handicaps import HandicapApiTest, db, main, run, sl

PARS = [4] * 17 + [3]          # par 71, adjusted 77.5 in the harness
DENOM = 1 + 0.015 * 6.5


def holes_for(total):
    holes, left, i = list(PARS), total - sum(PARS), 0
    while left:
        step = 1 if left > 0 else -1
        if PARS[i] - 2 <= holes[i] + step <= PARS[i] + 3:
            holes[i] += step
            left -= step
        i = (i + 1) % 18
    return holes


class LeagueFormulaTest(unittest.TestCase):
    def test_differential_inverse_and_hole_cap(self):
        self.assertAlmostEqual(
            sl.handicap_differential(holes_for(80), PARS, 77.5),
            2.5 / DENOM)
        blowup = holes_for(80)
        blowup[0] += 8  # one disaster hole: capped at par+3
        self.assertAlmostEqual(
            sl.handicap_differential(blowup, PARS, 77.5),
            sl.handicap_differential(
                [7] + holes_for(80)[1:], PARS, 77.5))

    def test_best_forty_seed_weight_and_caps(self):
        self.assertEqual(sl.league_handicap(10, []), 10)
        # 2 rounds count the best 1; seed counts like four.
        self.assertAlmostEqual(sl.league_handicap(10, [2, 20]), 42 / 5)
        # 10 rounds count the best 4, never the average.
        diffs = [0, 2, 4, 6] + [30] * 6
        self.assertAlmostEqual(sl.league_handicap(10, diffs), 52 / 8)
        # Upward stops at seed+4; downward has no cap.
        self.assertEqual(sl.league_handicap(10, [40] * 30), 14)
        self.assertLess(sl.league_handicap(10, [-10] * 30), 0)


class ShadowTrialTest(unittest.TestCase):
    # Borrow the Dec 13 harness without inheriting its test methods.
    _harness_set_up = HandicapApiTest.setUp
    h = HandicapApiTest.h
    player = HandicapApiTest.player
    board = HandicapApiTest.board

    def setUp(self):
        self._harness_set_up()
        self.today = date.today()
        self.season = run(db.create_season(
            self.path, "g1", "Accessible S2", "1", league="ggaccessible"))
        run(db.add_tournament_to_season(self.path, self.season, self.tid))
        run(db.activate_season_handicap_trial(
            self.path, self.season,
            counts_from=(self.today - timedelta(days=3)).isoformat()))

    def event(self, name, start, end):
        tid = run(db.create_tournament(
            self.path, "g1", name, "stroke", 18, "TPC Southwind",
            ",".join(map(str, PARS)), None, "1",
            start_date=(self.today + timedelta(days=start)).isoformat(),
            end_date=(self.today + timedelta(days=end)).isoformat(),
            league="ggaccessible", green_speed="pro",
            rounds=[{"tee_position": "back", "pin_position": "black",
                     "wind_strength": "low"}] * 2))
        run(db.add_tournament_to_season(self.path, self.season, tid))
        return tid

    def card(self, tid, pid, rn, total, status="verified"):
        run(db.upsert_scorecard(self.path, tid, pid, None, None,
                                holes_for(total), status, round_number=rn))

    def squabbit(self, tid, nets):
        run(db.set_squabbit_source(
            self.path, tid, "https://app.squabbitgolf.com/w/tournament/x"))
        for pid, net in nets.items():
            for rn in (1, 2):
                run(db.upsert_imported_score(
                    self.path, tid, rn, f"solo:{pid}", "solo", f"P{pid}",
                    net, player_discord_id=pid))

    def board_of(self, tid):
        r = self.client.get(f"/api/tournaments/{tid}/leaderboard",
                            headers=self.h())
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def current(self, pid="10"):
        return run(db.current_league_handicap(self.path, self.season, pid))

    def test_shadow_seed_once_timing_corrections_and_joiner(self):
        self.player("10", 9.0, golf_id=5010)
        self.player("11", 5.0)  # Squabbit only: never seeded
        self.golfplus[5010] = 10.0  # fresh pull beats the gate 9
        # Already ended before the boundary: never counts.
        past = self.event("Past", -10, -5)
        self.card(past, "10", 1, 65)
        self.card(self.tid, "10", 1, 80)
        self.card(self.tid, "10", 2, 92)
        self.squabbit(self.tid, {"10": 3, "11": -2})

        b = self.board()
        self.assertEqual([r["discord_id"] for r in b["standings"]],
                         ["11", "10"])  # Squabbit official, untouched
        rows = {r["discord_id"]: r for r in b["standings"]}
        self.assertEqual(rows["10"]["handicap"], 10.0)
        self.assertIsNone(rows["11"]["handicap"])
        self.assertEqual(rows["10"]["comparison_net_to_par"],
                         (80 - 17 - 71) + (92 - 17 - 71))
        pts = run(main.lr.final_standings_points(self.path, self.tid))
        self.assertEqual([r["player_discord_id"] for r in pts], ["11", "10"])
        # Not ended: no round moves it yet, and Golf+ is never re-pulled.
        self.assertEqual((self.current()["handicap"],
                          self.current()["rounds"]), (10.0, 0))
        self.golfplus[5010] = 0.0
        self.board()
        self.assertEqual(self.current()["seed"], 10.0)
        self.assertIsNone(self.current("11"))

        # The tournament ends: both rounds arrive together, best 1
        # of 2 counts, the past event stays out.
        run(db._execute(self.path,
                        "UPDATE tournaments SET end_date = ? WHERE id = ?",
                        ((self.today - timedelta(days=2)).isoformat(),
                         self.tid)))
        expected = (40 + 2.5 / DENOM) / 5
        self.assertEqual(self.current()["rounds"], 2)
        self.assertAlmostEqual(self.current()["handicap"], expected)

        # Next event locks the league number; a mid-season joiner
        # seeds fresh from Golf+ at their first event.
        nxt = self.event("Next", 0, 6)
        self.player("12", 20.0, golf_id=5012, register=False)
        self.golfplus[5012] = 18.5
        self.card(nxt, "10", 1, 80)
        self.card(nxt, "12", 1, 95)
        self.board_of(nxt)
        locks = run(db.list_tournament_handicaps(self.path, nxt))
        self.assertAlmostEqual(locks["10"]["handicap"], expected)
        self.assertEqual(locks["10"]["source"], "league_season")
        self.assertEqual(locks["12"]["handicap"], 18.5)

        # Correcting the ended card moves future handicaps, never
        # the started event's lock. A seed correction does the same.
        self.card(self.tid, "10", 1, 74)
        self.assertLess(self.current()["handicap"], expected)
        self.board_of(nxt)
        self.assertAlmostEqual(
            run(db.list_tournament_handicaps(self.path, nxt))["10"]["handicap"],
            expected)
        r = self.client.put(f"/api/tournaments/{nxt}/handicap-seeds/10",
                            headers=self.h(), json={"handicap": 8})
        self.assertEqual(r.status_code, 200, r.text)
        admin = r.json()
        self.assertEqual(admin["league_handicap_trial"]["season_id"],
                         self.season)
        row = next(p for p in admin["players"] if p["discord_id"] == "10")
        self.assertEqual((row["league_seed"], row["league_rounds"]), (8.0, 2))
        self.assertAlmostEqual(row["handicap"], expected)  # lock still

    def test_dnf_round_counts_pending_does_not(self):
        self.player("10", 10.0, golf_id=5010)
        ended = self.event("Ended", -4, -2)
        self.card(ended, "10", 1, 80)                  # DNF single round
        self.card(ended, "10", 2, 65, status="pending")
        run(db.seed_season_handicap(self.path, self.season, "10", 10.0,
                                    "golfplus"))
        self.assertEqual(self.current()["rounds"], 1)
        self.assertAlmostEqual(self.current()["handicap"],
                               (40 + 2.5 / DENOM) / 5)

    def test_pre_trial_lock_becomes_seed(self):
        self.player("10", 9.0, golf_id=5010)
        self.golfplus[5010] = 3.0
        run(db.lock_tournament_handicap(self.path, self.tid, "10", 11.5,
                                        "golfplus"))
        self.card(self.tid, "10", 1, 80)
        self.board()
        self.assertEqual(self.current()["seed"], 11.5)


del HandicapApiTest

if __name__ == "__main__":
    unittest.main()
