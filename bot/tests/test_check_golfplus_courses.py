"""Golf+ new-course watch parser (repaired 2026-12-17, 2026-12-24).

Golf+ moved the course array out of the Courses page chunk into a
separate chunk it imports — courses.<hash>.js, then
shownGuides.<hash>.js — so the daily check parsed zero courses. The
shownGuides chunk also carries a slug -> {version, pars} map whose
extra pars arrays are not course entries. The entry format itself
did not change (a course:e.<ID> field was added before name,
keywords/description after pars). These tests pin the layouts plus
the refusal to use a partial parse.
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..",
                                "tools"))

import check_golfplus_courses as watch  # noqa: E402

ALPINE = (
    "{course:e.ALPINE,name:`Alpine`,category:`original`,"
    "location:`Switzerland`,elevation:`4,000 ft`,par:71,"
    "yards:[5171,5973,6724],"
    "pars:[4,3,4,5,3,4,4,4,4,5,4,3,4,3,4,5,4,4],"
    "keywords:[`Alps`],description:`A GOLF+ Original.`}"
)
TOP_OF_THE_ROCK = (
    "{course:e.TOP_OF_THE_ROCK,name:`Top of the Rock`,"
    "category:`short`,location:`Ridgedale, MO`,"
    "elevation:`1,000 ft`,par:27,yards:[1000,1200,1400],"
    "pars:[3,3,3,3,3,3,3,3,3],keywords:[],description:`Par 3.`}"
)
DATA_CHUNK = f"var t=[{ALPINE},{TOP_OF_THE_ROCK}];export{{t}};"
# Page chunk after the move: UI code only, pars:e.pars but no data,
# and a course-pictures import the courses import must not match.
PAGE_CHUNK = (
    'import{a as d}from"./course-pictures.G-cyfjxL.js";'
    'import{t as y}from"./courses.BisyWb8P.js";'
    "var N=({pars:e})=>e.length;"
)
# shownGuides layout (2026-12-24): course array plus a guide
# slug -> {version, pars} map with extra pars arrays.
SHOWN_GUIDES_CHUNK = (
    f"var t=[{ALPINE},{TOP_OF_THE_ROCK}].map(e=>e),"
    "n={alpine:{version:`2f97a2546f`,"
    "pars:[4,3,4,5,3,4,4,4,4,5,4,3,4,3,4,5,4,4]}};"
    "export{t,n};"
)
PAGE_CHUNK_SHOWN_GUIDES = (
    'import{a as p}from"./course-pictures.G-cyfjxL.js";'
    'import{n as d,t as f}from"./shownGuides.Dj6lNsrB.js";'
    "var N=({pars:e})=>e.length;"
)


class ParseCoursesTest(unittest.TestCase):
    def test_current_data_chunk_format(self):
        out = watch.parse_courses(DATA_CHUNK)
        self.assertEqual(
            out["Alpine"],
            [4, 3, 4, 5, 3, 4, 4, 4, 4, 5, 4, 3, 4, 3, 4, 5, 4, 4])
        self.assertEqual(out["Top of the Rock"], [3] * 9)

    def test_page_chunk_without_data_is_empty(self):
        self.assertEqual(watch.parse_courses(PAGE_CHUNK), {})

    def test_shown_guides_extra_pars_map_ignored(self):
        out = watch.parse_courses(SHOWN_GUIDES_CHUNK)
        self.assertEqual(sorted(out), ["Alpine", "Top of the Rock"])

    def test_partial_parse_refused(self):
        # One entry in a changed format beside a good one must fail
        # loudly, not silently drop a course.
        changed = TOP_OF_THE_ROCK.replace("par:27", "par:`27`")
        with self.assertRaisesRegex(RuntimeError, "format changed"):
            watch.parse_courses(f"[{ALPINE},{changed}]")

    def test_inconsistent_par_refused(self):
        bad = ALPINE.replace("par:71", "par:72")
        with self.assertRaisesRegex(RuntimeError, "inconsistent"):
            watch.parse_courses(bad)


class GolfplusCoursesChainTest(unittest.TestCase):
    def run_chain(self, page_chunk):
        pages = {
            watch.HOME: '<script src="/code/index.CkLCtr1n.js">',
            "https://golfplusvr.com/code/index.CkLCtr1n.js":
                'x="Courses.ksntBZFm.js";',
            "https://golfplusvr.com/code/Courses.ksntBZFm.js":
                page_chunk,
            "https://golfplusvr.com/code/courses.BisyWb8P.js":
                DATA_CHUNK,
            "https://golfplusvr.com/code/shownGuides.Dj6lNsrB.js":
                SHOWN_GUIDES_CHUNK,
        }
        with mock.patch.object(watch, "fetch", pages.__getitem__):
            return watch.golfplus_courses()

    def test_follows_courses_data_import(self):
        out = self.run_chain(PAGE_CHUNK)
        self.assertEqual(sorted(out), ["Alpine", "Top of the Rock"])

    def test_follows_shown_guides_import(self):
        out = self.run_chain(PAGE_CHUNK_SHOWN_GUIDES)
        self.assertEqual(sorted(out), ["Alpine", "Top of the Rock"])

    def test_inline_data_still_works(self):
        out = self.run_chain(DATA_CHUNK)
        self.assertEqual(sorted(out), ["Alpine", "Top of the Rock"])

    def test_no_data_no_import_fails(self):
        with self.assertRaisesRegex(RuntimeError, "no courses parsed"):
            self.run_chain("var x=1;")


if __name__ == "__main__":
    unittest.main()
