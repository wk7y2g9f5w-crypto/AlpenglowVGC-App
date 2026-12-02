"""Tests for the remap planner (bot/remap_server.py build_plan).

The planner is pure: given the guild's current channels and the layout it
says what to keep, move, create and delete. No Discord calls here.
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import remap_server as remap  # noqa: E402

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


class NonCommunityTest(unittest.TestCase):
    """AlpenglowVGC is not a Community server, so its 9 announcement
    channels are plain text. The plan must treat them as matching — or a
    rerun would delete the text channel and fail to recreate the
    announcement one, forever (2026-12-02 live run)."""

    def _text_fallback_state(self):
        current = layout_as_current()
        for c in current:
            if c["type"] == NEWS:
                c["type"] = TEXT
        return current

    def test_text_fallback_state_is_a_noop(self):
        plan = remap.build_plan(self._text_fallback_state(), LAYOUT,
                                community=False)
        self.assertEqual(plan["create"], [])
        self.assertEqual(plan["delete_channels"], [])
        self.assertEqual(plan["move"], [])

    def test_community_true_would_churn_the_same_state(self):
        plan = remap.build_plan(self._text_fallback_state(), LAYOUT,
                                community=True)
        self.assertEqual(len(plan["create"]), 9)
        self.assertEqual(len(plan["delete_channels"]), 9)

    def test_effective_type(self):
        self.assertEqual(remap.effective_type("announcement", False), TEXT)
        self.assertEqual(remap.effective_type("announcement", True), NEWS)
        self.assertEqual(remap.effective_type("text", False), TEXT)


class PositionPayloadTest(unittest.TestCase):
    def test_no_parent_id_in_bulk_payload(self):
        # Discord rejects a bulk call that changes parent_id on more than
        # one channel at a time (40009) — 2026-12-02 live run.
        payload = remap.build_position_payload(layout_as_current(), LAYOUT)
        self.assertEqual(len(payload), 9 + 57)
        for entry in payload:
            self.assertEqual(set(entry), {"id", "position"})

    def test_categories_and_channels_in_layout_order(self):
        current = layout_as_current()
        payload = remap.build_position_payload(current, LAYOUT)
        by_id = {c["id"]: c for c in current}
        cat_entries = [e for e in payload
                       if by_id[e["id"]]["type"] == CATEGORY]
        self.assertEqual([by_id[e["id"]]["name"] for e in cat_entries],
                         [c["name"] for c in LAYOUT])
        self.assertEqual([e["position"] for e in cat_entries], list(range(9)))
        first_cat = cat_entries[0]["id"]
        kids = [e for e in payload
                if by_id[e["id"]].get("parent_id") == first_cat]
        self.assertEqual(by_id[kids[0]["id"]]["name"], "clubhouse")
        self.assertEqual(kids[0]["position"], 0)


class CheckOrderTest(unittest.TestCase):
    def _positioned(self):
        current = layout_as_current()
        pos = {}
        for cat in LAYOUT:
            pos[cat["name"]] = len(pos)
        cat_pos = {}
        chan_pos = {}
        for c in current:
            if c["type"] == CATEGORY:
                c["position"] = len(cat_pos)
                cat_pos[c["name"]] = c["id"]
        for c in current:
            if c["type"] != CATEGORY:
                pid = c["parent_id"]
                c["position"] = chan_pos.get(pid, 0)
                chan_pos[pid] = chan_pos.get(pid, 0) + 1
        return current

    def test_matching_order_is_clean(self):
        self.assertEqual(remap.check_order(self._positioned(), LAYOUT), [])

    def test_swapped_channels_are_reported(self):
        current = self._positioned()
        kids = [c for c in current
                if c.get("parent_id") == next(
                    x["id"] for x in current
                    if x["name"] == "🏌️ ProTour" and x["type"] == CATEGORY)]
        kids[0]["position"], kids[1]["position"] = \
            kids[1]["position"], kids[0]["position"]
        problems = remap.check_order(current, LAYOUT)
        self.assertEqual(len(problems), 1)
        self.assertIn("ProTour", problems[0])


if __name__ == "__main__":
    unittest.main()
