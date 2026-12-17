"""Top of the Rock is a 9-hole-only course (Cayden 2026-12-17).

Golf+ lists it as a 9-hole short course (nine par 3s, par 27). It may
host 9-hole rounds/tournaments, and every 18-hole creation/edit path —
tournaments, per-round courses, casual / alt-shot / match-play tee
times — must refuse it with a clear message instead of slicing or
padding its 9 pars into an 18-hole card.
"""
import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_api import ApiTestCase, run, GUILD  # noqa: E402
import main  # noqa: E402
from src import db  # noqa: E402

TOTR = "Top of the Rock"
PEBBLE = "Pebble Beach Golf Links"
STARTS_AT = "2030-10-04T14:00:00Z"

# The local test harness loads the API's course module from the
# golf-tournament-bot mirror, whose course list is an old snapshot
# without Top of the Rock. Production loads the companion repo's own
# bot/src/golfplus_courses.py (BOT_DIR=/opt/render/project/src/bot),
# so swap that module in for these tests and restore it afterwards.
_spec = importlib.util.spec_from_file_location(
    "companion_golfplus_courses",
    Path(__file__).resolve().parents[2] / "bot" / "src"
    / "golfplus_courses.py")
COMPANION_GC = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(COMPANION_GC)


class NineHoleCourseApiTest(ApiTestCase):
    def test_list_courses(self):
        # Inherited from ApiTestCase: it pins the catalog at the
        # mirror snapshot's 22 courses, which contradicts the
        # production course module swapped in below. It still runs
        # (and passes) under ApiTestCase itself in test_api.py.
        self.skipTest("catalog count pinned to the mirror snapshot; "
                      "covered by test_api.py's own run")

    def setUp(self):
        super().setUp()
        self._old_gc = main.gc
        main.gc = COMPANION_GC
        self.addCleanup(setattr, main, "gc", self._old_gc)

    def _create_tourney(self, **over):
        self._crew(True)
        r = self.client.post("/api/tournaments", headers=self.h("123"),
                             json=self._create_body(**over))
        return r

    # -- catalog ------------------------------------------------------

    def test_catalog_lists_top_of_the_rock_as_nine(self):
        r = self.client.get("/api/courses", headers=self.h("123"))
        self.assertEqual(r.status_code, 200, r.text)
        row = next(c for c in r.json() if c["name"] == TOTR)
        self.assertEqual(row["pars"], [3] * 9)
        self.assertEqual(row["par_total"], 27)

    # -- tournament creation ------------------------------------------

    def test_create_nine_hole_tournament_ok(self):
        r = self._create_tourney(name="Shorty", holes=9, course=TOTR,
                         start_date="2027-03-01", end_date="2027-03-07")
        self.assertEqual(r.status_code, 201, r.text)
        t = r.json()
        self.assertEqual(t["holes"], 9)
        self.assertEqual(t["pars"], [3] * 9)
        self.assertEqual(t["rounds"][0]["course"], TOTR)
        self.assertEqual(t["rounds"][0]["pars"], [3] * 9)

    def test_create_eighteen_hole_tournament_refused(self):
        r = self._create_tourney(name="Nope", holes=18, course=TOTR)
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("9-hole", r.json()["detail"])
        names = [x["name"] for x in
                 run(db.list_tournaments(self.db_path, GUILD))]
        self.assertNotIn("Nope", names)

    def test_create_eighteen_hole_with_manual_pars_still_refused(self):
        r = self._create_tourney(name="Nope2", holes=18, course=TOTR,
                         pars=",".join(["4"] * 18))
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("9-hole", r.json()["detail"])

    def test_round_course_top_of_the_rock_in_18_refused(self):
        r = self._create_tourney(
            name="Nope3", course=PEBBLE, start_date="2027-03-01",
            end_date="2027-03-14",
            rounds=[{"start_date": "2027-03-01", "end_date": "2027-03-07",
                     "course": TOTR},
                    {"start_date": "2027-03-08", "end_date": "2027-03-14"}])
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("9-hole", r.json()["detail"])

    def test_round_course_top_of_the_rock_in_9_ok(self):
        r = self._create_tourney(
            name="Shorty2", holes=9, course=PEBBLE,
            start_date="2027-03-01", end_date="2027-03-07",
            rounds=[{"start_date": "2027-03-01", "end_date": "2027-03-07",
                     "course": TOTR}])
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["rounds"][0]["pars"], [3] * 9)

    # -- tournament / round edits --------------------------------------

    def test_edit_tournament_course_to_top_of_the_rock_refused(self):
        t = self._create_tourney(name="EditMe").json()
        self._crew(True)
        r = self.client.patch(f"/api/tournaments/{t['id']}",
                              headers=self.h("123"), json={"course": TOTR})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("9-hole", r.json()["detail"])
        row = run(db.get_tournament(self.db_path, t["id"]))
        self.assertEqual(row["course"], PEBBLE)

    def test_edit_round_course_to_top_of_the_rock_refused(self):
        t = self._create_tourney(name="EditRound").json()
        self._crew(True)
        r = self.client.patch(
            f"/api/tournaments/{t['id']}/rounds/1", headers=self.h("123"),
            json={"course": TOTR})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("9-hole", r.json()["detail"])

    # -- 18-hole tee-time surfaces --------------------------------------

    def test_casual_create_and_patch_refused(self):
        r = self.client.post(
            "/api/casual-tee-times", headers=self.h("123"),
            json={"label": "Cas", "course": TOTR, "starts_at": STARTS_AT})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("9-hole", r.json()["detail"])
        ok = self.client.post(
            "/api/casual-tee-times", headers=self.h("123"),
            json={"label": "Cas2", "course": PEBBLE,
                  "starts_at": STARTS_AT})
        self.assertEqual(ok.status_code, 200, ok.text)
        r = self.client.patch(
            f"/api/casual-tee-times/{ok.json()['id']}",
            headers=self.h("123"), json={"course": TOTR})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("9-hole", r.json()["detail"])

    def test_altshot_create_refused(self):
        r = self.client.post(
            "/api/altshot-tee-times", headers=self.h("123"),
            json={"label": "Alt", "course": TOTR, "starts_at": STARTS_AT})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("9-hole", r.json()["detail"])

    def test_matchplay_create_refused(self):
        r = self.client.post(
            "/api/matchplay/tee-times", headers=self.h("123"),
            json={"label": "MP", "course": TOTR, "starts_at": STARTS_AT})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("9-hole", r.json()["detail"])

    # -- scorecards are 9 holes -----------------------------------------

    def test_nine_hole_scorecard_scores_against_par_27(self):
        t = self._create_tourney(name="Cards", holes=9, course=TOTR,
                         start_date="2027-03-01",
                         end_date="2027-03-07").json()
        run(db.upsert_player(self.db_path, "123", "Alumec"))
        run(db.register_player(self.db_path, t["id"], "123"))
        scores = [4, 3, 3, 3, 3, 3, 3, 3, 3]  # 28 gross, +1 on par 27
        run(db.upsert_scorecard(self.db_path, t["id"], "123", None, None,
                                scores, "verified", round_number=1))
        r = self.client.get(f"/api/tournaments/{t['id']}/leaderboard",
                            headers=self.h("123"))
        self.assertEqual(r.status_code, 200, r.text)
        row = r.json()["standings"][0]
        self.assertEqual(row["total"], 28)
        self.assertEqual(row["to_par"], 1)


del ApiTestCase  # keep pytest from re-collecting the imported suite
