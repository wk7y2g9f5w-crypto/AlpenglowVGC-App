"""Tests for the remap planner (bot/remap_test_server.py build_plan).

The planner is pure: given the guild's current channels and the layout it
says what to keep, move, create and delete. No Discord calls here.
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import remap_test_server as remap  # noqa: E402

HERE = os.path.dirname(__file__)
with open(os.path.join(HERE, "..", "server_layout_gga.json")) as f:
    LAYOUT = json.load(f)["categories"]

TEXT, VOICE, NEWS, CATEGORY = 0, 2, 5, 4


def chan(cid, name, ctype, parent=None):
    c = {"id": str(cid), "name": name, "type": ctype}
    if parent is not None:
        c["parent_id"] = parent
    return c


def layout_as_current():
    """A channel list that already matches the layout exactly."""
    out = []
    cid = 1000
    for cat in LAYOUT:
        cid += 1
        cat_id = str(cid)
        out.append(chan(cid, cat["name"], CATEGORY))
        for spec in cat["channels"]:
            cid += 1
            out.append(chan(cid, spec["name"],
                            remap.TYPE_MAP[spec["type"]], parent=cat_id))
    return out


class BuildPlanTest(unittest.TestCase):
    def test_matching_server_is_a_noop(self):
        plan = remap.build_plan(layout_as_current(), LAYOUT)
        self.assertEqual(plan["create"], [])
        self.assertEqual(plan["delete_channels"], [])
        self.assertEqual(plan["move"], [])
        self.assertEqual(plan["create_categories"], [])
        self.assertEqual(plan["delete_categories"], [])

    def test_empty_server_creates_everything(self):
        plan = remap.build_plan([], LAYOUT)
        self.assertEqual(len(plan["create_categories"]), len(LAYOUT))
        self.assertEqual(len(plan["create"]),
                         sum(len(c["channels"]) for c in LAYOUT))
        self.assertEqual(plan["delete_channels"], [])
        self.assertEqual(plan["delete_categories"], [])

    def test_old_alpenglow_layout_is_fully_replaced(self):
        current = [
            chan(1, "The Front Gate", CATEGORY),
            chan(2, "welcome", TEXT, parent="1"),
            chan(3, "announcements", TEXT, parent="1"),
            chan(4, "The Clubhouse", CATEGORY),
            chan(5, "general", TEXT, parent="4"),
            chan(6, "looking-for-game", TEXT, parent="4"),
            chan(7, "tee-sheet", TEXT),
            chan(8, "The Office", CATEGORY),
        ]
        plan = remap.build_plan(current, LAYOUT)
        # looking-for-game is a layout channel (Text channels) but sits in
        # the wrong category -> moved, not recreated.
        self.assertEqual([c["name"] for c, _ in plan["move"]],
                         ["looking-for-game"])
        # Every other old channel is deleted, including the uncategorized one.
        deleted = sorted(c["name"] for c in plan["delete_channels"])
        self.assertEqual(deleted, ["announcements", "general", "tee-sheet",
                                   "welcome"])
        self.assertEqual(sorted(c["name"] for c in plan["delete_categories"]),
                         ["The Clubhouse", "The Front Gate", "The Office"])
        # ...and every layout channel except the moved one is created.
        self.assertEqual(len(plan["create"]),
                         sum(len(c["channels"]) for c in LAYOUT) - 1)
        self.assertEqual(len(plan["create_categories"]), len(LAYOUT))

    def test_wrong_type_is_recreated_not_reused(self):
        # A voice channel named like a layout text channel must not be kept.
        current = [chan(1, "📝 Text channels", CATEGORY),
                   chan(2, "ace-holes", VOICE, parent="1")]
        plan = remap.build_plan(current, LAYOUT)
        self.assertEqual([c["name"] for c in plan["delete_channels"]],
                         ["ace-holes"])
        self.assertIn(("📝 Text channels", {"name": "ace-holes", "type": "text"}),
                      [(cat, spec) for cat, spec in plan["create"]])

    def test_duplicate_names_keep_one(self):
        current = [chan(1, "📝 Text channels", CATEGORY),
                   chan(2, "ace-holes", TEXT, parent="1"),
                   chan(3, "ace-holes", TEXT, parent="1")]
        plan = remap.build_plan(current, LAYOUT)
        self.assertEqual([c["id"] for c in plan["delete_channels"]], ["3"])
        self.assertEqual(plan["keep"][0]["id"], "2")

    def test_announcement_types_come_from_layout(self):
        want = remap.desired_channels(LAYOUT)
        self.assertEqual(want[("protour-gameplay", NEWS)][1]["type"],
                         "announcement")
        self.assertEqual(want[("voice-chat", VOICE)][1]["type"], "voice")
        self.assertEqual(want[("qualifier-trophy-case", NEWS)][1]["type"],
                         "announcement")
        self.assertEqual(want[("teams-registration", TEXT)][1]["type"], "text")


if __name__ == "__main__":
    unittest.main()
