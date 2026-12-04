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


class TestToursForHandicap(unittest.TestCase):
    """5 or better gets both tours (Cayden, 2026-12-03). Stored values
    are the Golf+ API's — plus-handicaps come back negative."""

    def test_plus_handicap_gets_both(self):
        self.assertEqual(gc.tours_for_handicap(-5.9),
                         ["protour", "ggaccessible"])

    def test_exactly_five_gets_both(self):
        self.assertEqual(gc.tours_for_handicap(5.0),
                         ["protour", "ggaccessible"])

    def test_worse_than_five_gets_accessible_only(self):
        self.assertEqual(gc.tours_for_handicap(5.1), ["ggaccessible"])
        self.assertEqual(gc.tours_for_handicap(10.0), ["ggaccessible"])

    def test_no_handicap_gets_accessible_only(self):
        self.assertEqual(gc.tours_for_handicap(None), ["ggaccessible"])


class TestResolveTimezone(unittest.TestCase):
    def test_exact_iana_name(self):
        self.assertEqual(gc.resolve_timezone("America/Denver"),
                         "America/Denver")

    def test_case_insensitive(self):
        self.assertEqual(gc.resolve_timezone("america/denver"),
                         "America/Denver")

    def test_city_name(self):
        self.assertEqual(gc.resolve_timezone("denver"), "America/Denver")
        self.assertEqual(gc.resolve_timezone("New York"), "America/New_York")

    def test_abbreviation(self):
        self.assertEqual(gc.resolve_timezone("EST"), "America/New_York")
        self.assertEqual(gc.resolve_timezone("PST"), "America/Los_Angeles")
        self.assertEqual(gc.resolve_timezone("GMT"), "UTC")

    def test_typo(self):
        self.assertEqual(gc.resolve_timezone("Denvr"), "America/Denver")
        self.assertEqual(gc.resolve_timezone("Los Angles"),
                         "America/Los_Angeles")

    def test_unresolvable(self):
        self.assertIsNone(gc.resolve_timezone("somewhere made up"))
        self.assertIsNone(gc.resolve_timezone(""))
        self.assertIsNone(gc.resolve_timezone(None))


class TestButtonConstants(unittest.TestCase):
    def test_custom_id_and_label(self):
        self.assertEqual(gc.GATE_BUTTON_CUSTOM_ID, "gate:verify")
        self.assertTrue(gc.GATE_BUTTON_LABEL)
        self.assertIn("Complete your profile", gc.GATE_MESSAGE_TEXT)


class TestGGAConfig(unittest.TestCase):
    """The GGA gate map (Cayden, 2026-12-04): same map as Alpenglow, but
    the ProTour role is named "Pro" and the board's admin role is "admin".
    Category names are the API listing's exact strings (2026-12-03) —
    the live dry run is what proves them against the real server."""

    GGA_CATEGORIES = [
        "🏢 Clubhouse", "⛳ Welcome", "🏌️ProTour", "📝 Text channels",
        "🎙️Voice Channels", "📢 Announcements", "🏌️‍♂️ GGAccessible",
        "⛳ GGA Teams", "GGA Qualifier Tour",
    ]

    def test_every_gga_category_resolves(self):
        for name in self.GGA_CATEGORIES:
            decision = gc.role_for_category(name, gc.GGA_CONFIG)
            self.assertNotEqual(decision, "skip", name)

    def test_gga_pro_role(self):
        self.assertEqual(
            gc.role_for_category("🏌️ProTour", gc.GGA_CONFIG), "Pro")
        self.assertEqual(
            gc.role_for_category("🏌️‍♂️ GGAccessible", gc.GGA_CONFIG),
            "Accessible")

    def test_gga_clubhouse_closed_and_welcome_open(self):
        self.assertIsNone(
            gc.role_for_category("🏢 Clubhouse", gc.GGA_CONFIG))
        self.assertEqual(
            gc.role_for_category("⛳ Welcome", gc.GGA_CONFIG), "open")

    def test_gga_hall_of_fame_stays_open(self):
        # Cayden 2026-12-04: protour-hall-of-fame stays open to everyone
        # (Discord won't hide an onboarding channel, code 350003).
        self.assertEqual(
            gc.role_for_channel(
                "protour-hall-of-fame", "Pro", gc.GGA_CONFIG),
            "open")

    def test_gga_onboarding_channels_stay_open(self):
        # Cayden 2026-12-04 (reversing the remove-from-onboarding call):
        # the other three onboarding channels stay open too.
        for name in ("protour-settings", "protour-schedule",
                     "protour-trophy-case"):
            self.assertEqual(
                gc.role_for_channel(name, "Pro", gc.GGA_CONFIG),
                "open", name)

    def test_gga_roles_for_tours(self):
        self.assertEqual(gc.roles_for_tours(["protour"], gc.GGA_CONFIG),
                         ["Pro", "Teams"])
        self.assertEqual(
            gc.roles_for_tours(["protour", "ggaccessible"], gc.GGA_CONFIG),
            ["Pro", "Accessible", "Teams"])
        self.assertEqual(gc.roles_for_tours(["ggaccessible"], gc.GGA_CONFIG),
                         ["Accessible", "Teams"])

    def test_get_config(self):
        self.assertIs(gc.get_config(gc.ALPENGLOW_GUILD_ID),
                      gc.ALPENGLOW_CONFIG)
        self.assertIs(gc.get_config(gc.GGA_GUILD_ID), gc.GGA_CONFIG)
        self.assertIs(gc.get_config(1494041887022121023), gc.GGA_CONFIG)
        with self.assertRaises(ValueError):
            gc.get_config("123")

    def test_gga_message_text(self):
        text = gc.GGA_CONFIG["gate_message_text"]
        self.assertIn("GGA", text)
        self.assertIn("5 or better gets Pro and", text)
        self.assertIn("Complete your profile", text)

    def test_gga_board_admin_role(self):
        self.assertEqual(gc.GGA_CONFIG["gate_status_admin_roles"], ("admin",))


if __name__ == "__main__":
    unittest.main()
