"""Tests for the Golf+ course picker (src/golfplus_courses.py)."""
import unittest

from src import golfplus_courses
from src.golfplus_courses import (
    COURSES,
    course_choices,
    course_holes,
    course_pars,
    is_nine_hole_only,
    nine_hole_only_message,
)


class TestCourseChoices(unittest.TestCase):
    def test_empty_returns_first_25(self):
        got = course_choices("")
        self.assertEqual(got, [(c, c) for c in COURSES[:25]])

    def test_none_returns_first_25(self):
        self.assertEqual(course_choices(None), [(c, c) for c in COURSES[:25]])

    def test_case_insensitive_substring(self):
        got = course_choices("pebble")
        self.assertEqual(got, [("Pebble Beach Golf Links", "Pebble Beach Golf Links")])

    def test_uppercase_query_matches(self):
        got = course_choices("TPC")
        names = [n for n, _ in got]
        self.assertEqual(
            names, ["TPC Sawgrass", "TPC Scottsdale", "TPC Southwind",
                    "TPC River Highlands"]
        )

    def test_partial_word_matches(self):
        got = course_choices("kiawah")
        self.assertEqual(
            got, [("The Ocean Course at Kiawah Island",
                   "The Ocean Course at Kiawah Island")]
        )

    def test_no_match_returns_empty(self):
        self.assertEqual(course_choices("zzzznope"), [])

    def test_whitespace_only_behaves_like_empty(self):
        self.assertEqual(course_choices("   "), course_choices(""))

    def test_limit_respected(self):
        # "e" matches many courses; limit caps the results.
        got = course_choices("e", limit=5)
        self.assertEqual(len(got), 5)
        self.assertTrue(all(isinstance(n, str) and isinstance(v, str)
                            for n, v in got))

    def test_list_is_nontrivial(self):
        # Real licensed courses, plus the Golf+ originals Cayden has
        # approved — Cliffs (licensed-only ruling lifted 2026-12-08) and
        # Alpine (GGA Teams schedule, 2026-12-10). The other fictional
        # originals (Castle Hill, Links) stay out.
        self.assertGreaterEqual(len(COURSES), 15)
        for fictional in ("Castle Hill", "Links"):
            self.assertNotIn(fictional, COURSES)
        self.assertIn("Cliffs", COURSES)
        self.assertIn("Alpine", COURSES)


class TestCoursePars(unittest.TestCase):
    def test_unknown_course_returns_none(self):
        self.assertIsNone(course_pars("Not A Real Course", 18))
        self.assertIsNone(course_pars("", 18))
        self.assertIsNone(course_pars(None, 18))

    def test_lookup_and_slicing(self):
        fake = [4, 5, 3, 4, 4, 5, 3, 4, 4,
                4, 3, 5, 4, 4, 3, 4, 5, 4]
        old = golfplus_courses.COURSE_PARS
        golfplus_courses.COURSE_PARS = {"Fake CC": fake}
        try:
            self.assertEqual(course_pars("Fake CC", 18), fake)
            self.assertEqual(course_pars("  Fake CC  ", 18), fake)  # whitespace tolerant
            self.assertEqual(course_pars("Fake CC", 9), fake[:9])   # front 9
        finally:
            golfplus_courses.COURSE_PARS = old

    def test_fuzzy_substring_match(self):
        old = golfplus_courses.COURSE_PARS
        golfplus_courses.COURSE_PARS = {
            "Pebble Beach Golf Links": [4] * 18,
            "TPC Scottsdale": [4] * 18,
            "TPC Sawgrass": [4] * 18,
        }
        try:
            # Unambiguous substring, case-insensitive.
            self.assertEqual(course_pars("pebble", 18), [4] * 18)
            self.assertEqual(course_pars("SCOTTSDALE", 9), [4] * 9)
            # Ambiguous ("tpc" matches two) -> None, not a guess.
            self.assertIsNone(course_pars("tpc", 18))
            # No match -> None.
            self.assertIsNone(course_pars("augusta", 18))
        finally:
            golfplus_courses.COURSE_PARS = old

    def test_database_shape(self):
        # Every researched entry: exact COURSES key, 18 holes, pars 3-6.
        # Vacuous until research lands; then it guards the data.
        # Exception: 9-hole-only courses (Top of the Rock, Cayden
        # 2026-12-17) hold exactly their 9 pars — and nothing else may.
        for name, pars in golfplus_courses.COURSE_PARS.items():
            self.assertIn(name, COURSES, f"{name} not in COURSES")
            if name in golfplus_courses.NINE_HOLE_ONLY:
                self.assertEqual(len(pars), 9, f"{name}: expected 9 pars")
            else:
                self.assertEqual(len(pars), 18, f"{name}: expected 18 pars")
            for p in pars:
                self.assertIsInstance(p, int)
                self.assertGreaterEqual(p, 3)
                self.assertLessEqual(p, 6)


class TestTopOfTheRockNineHoleOnly(unittest.TestCase):
    """Top of the Rock (Cayden 2026-12-17): Golf+'s 9-hole short
    course, added as 9-hole only. Its pars are Golf+'s: nine par 3s,
    total par 27."""

    NAME = "Top of the Rock"

    def test_in_catalog_with_golfplus_pars(self):
        self.assertIn(self.NAME, COURSES)
        self.assertEqual(golfplus_courses.COURSE_PARS[self.NAME], [3] * 9)
        self.assertEqual(sum(golfplus_courses.COURSE_PARS[self.NAME]), 27)

    def test_nine_hole_lookup_ok(self):
        self.assertEqual(course_pars(self.NAME, 9), [3] * 9)
        self.assertEqual(course_pars("top of the rock", 9), [3] * 9)

    def test_eighteen_hole_lookup_refused(self):
        # The guard at the source: no back 9 exists to slice from.
        self.assertIsNone(course_pars(self.NAME, 18))

    def test_nine_hole_only_flags(self):
        self.assertTrue(is_nine_hole_only(self.NAME))
        self.assertTrue(is_nine_hole_only("TOP OF THE ROCK"))
        self.assertFalse(is_nine_hole_only("Pebble Beach Golf Links"))
        self.assertFalse(is_nine_hole_only("Not A Real Course"))
        self.assertEqual(course_holes(self.NAME), 9)
        self.assertEqual(course_holes("Pebble Beach Golf Links"), 18)
        self.assertIsNone(course_holes("Not A Real Course"))
        self.assertIn(self.NAME, golfplus_courses.NINE_HOLE_ONLY)
        self.assertIn("9-hole", nine_hole_only_message(self.NAME))

    def test_eighteen_hole_course_still_slices_front_nine(self):
        pars = course_pars("Pebble Beach Golf Links", 9)
        self.assertEqual(len(pars), 9)
        self.assertEqual(pars, golfplus_courses.COURSE_PARS[
            "Pebble Beach Golf Links"][:9])


class TestAtolls(unittest.TestCase):
    """Atolls (Cayden 2026-12-29): Golf+'s tropical island original,
    added as a regular 18-hole course for the GGAccessible Season 2
    schedule. Its pars are Golf+'s own, total par 71 — NOT the
    Tobacco Road card stored on the finished Tour 7 tournament,
    which Cayden ruled to leave as-is."""

    NAME = "Atolls"
    PARS = [4, 3, 4, 5, 4, 3, 5, 4, 4, 4, 3, 4, 5, 4, 3, 4, 4, 4]

    def test_in_catalog_with_golfplus_pars(self):
        self.assertIn(self.NAME, COURSES)
        self.assertEqual(golfplus_courses.COURSE_PARS[self.NAME], self.PARS)
        self.assertEqual(sum(self.PARS), 71)

    def test_full_and_front_nine_lookups(self):
        self.assertEqual(course_pars(self.NAME, 18), self.PARS)
        self.assertEqual(course_pars("atolls", 18), self.PARS)
        self.assertEqual(course_pars(self.NAME, 9), self.PARS[:9])

    def test_not_nine_hole_only(self):
        self.assertFalse(is_nine_hole_only(self.NAME))
        self.assertNotIn(self.NAME, golfplus_courses.NINE_HOLE_ONLY)
        self.assertEqual(course_holes(self.NAME), 18)


if __name__ == "__main__":
    unittest.main()
