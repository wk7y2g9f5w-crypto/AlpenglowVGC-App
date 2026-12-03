"""Tests for the pure gate map (src/gate_config.py).

The layout ground truth is server_layout_gga.json — the 9 categories and
57 channels the remap produced. Every category and every channel must
resolve to a decision; only the 12 team channels are left untouched.
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src import gate_config as gc


def load_layout():
    path = os.path.join(os.path.dirname(__file__), "..", "server_layout_gga.json")
    with open(path) as f:
        return json.load(f)


class TestCategoryDecisions(unittest.TestCase):
    def test_every_layout_category_resolves(self):
        layout = load_layout()
        for cat in layout["categories"]:
            decision = gc.role_for_category(cat["name"])
            self.assertNotEqual(
                decision, "skip",
                f"category {cat['name']!r} has no gate decision")

    def test_tour_categories(self):
        self.assertEqual(gc.role_for_category("🏌️ ProTour"), "ProTour")
        self.assertEqual(gc.role_for_category("🏌️ GGAccessible"), "Accessible")

    def test_clubhouse_closed(self):
        self.assertIsNone(gc.role_for_category("🏢 Clubhouse"))

    def test_welcome_open(self):
        self.assertEqual(gc.role_for_category("⛳ Welcome"), "open")

    def test_general_categories_are_teams(self):
        for name in ("📝 Text channels", "🎙️ Voice Channels",
                     "📣 Announcements", "⛳ GGA Teams", "GGA Qualifier Tour"):
            self.assertEqual(gc.role_for_category(name), "Teams", name)

    def test_unknown_category_is_skipped(self):
        self.assertEqual(gc.role_for_category("Some New Category"), "skip")


class TestChannelDecisions(unittest.TestCase):
    def test_every_layout_channel_resolves(self):
        layout = load_layout()
        for cat in layout["categories"]:
            cat_decision = gc.role_for_category(cat["name"])
            for ch in cat["channels"]:
                decision = gc.role_for_channel(ch["name"], cat_decision)
                if ch["name"] in gc.TEAM_CHANNEL_NAMES:
                    self.assertEqual(decision, "skip", ch["name"])
                else:
                    self.assertNotEqual(decision, "skip", ch["name"])

    def test_open_channels(self):
        for name in ("start-here", "server-rules", "gga-profile-setup"):
            self.assertEqual(gc.role_for_channel(name, "open"), "open", name)

    def test_new_members_is_verified_only(self):
        self.assertEqual(gc.role_for_channel("new-members", "open"), "Teams")

    def test_moderator_only_closed(self):
        self.assertIsNone(gc.role_for_channel("moderator-only", "Teams"))

    def test_team_channels_untouched(self):
        layout = load_layout()
        team_names = {
            ch["name"]
            for cat in layout["categories"] if "Teams" in cat["name"]
            for ch in cat["channels"] if ch.get("private")
        }
        self.assertEqual(team_names, set(gc.TEAM_CHANNEL_NAMES))
        for name in team_names:
            self.assertEqual(gc.role_for_channel(name, "Teams"), "skip", name)

    def test_team_channels_inherit_nothing(self):
        # Even if the category decision changed, team channels stay untouched.
        self.assertEqual(gc.role_for_channel("packers", "Pro"), "skip")


class TestRolesForTours(unittest.TestCase):
    def test_pro_only(self):
        self.assertEqual(gc.roles_for_tours(["protour"]), ["ProTour", "Teams"])

    def test_accessible_only(self):
        self.assertEqual(gc.roles_for_tours(["ggaccessible"]),
                         ["Accessible", "Teams"])

    def test_both_tours(self):
        self.assertEqual(gc.roles_for_tours(["protour", "ggaccessible"]),
                         ["ProTour", "Accessible", "Teams"])

    def test_unknown_tour_ignored(self):
        self.assertEqual(gc.roles_for_tours(["bogus"]), ["Teams"])

    def test_validate_tours(self):
        self.assertEqual(gc.validate_tours(["protour", "bogus"]), ["protour"])
        self.assertIsNone(gc.validate_tours([]))
        self.assertIsNone(gc.validate_tours(None))


class TestButtonConstants(unittest.TestCase):
    def test_custom_id_and_label(self):
        self.assertEqual(gc.GATE_BUTTON_CUSTOM_ID, "gate:verify")
        self.assertTrue(gc.GATE_BUTTON_LABEL)
        self.assertIn("Complete your profile", gc.GATE_MESSAGE_TEXT)


if __name__ == "__main__":
    unittest.main()
