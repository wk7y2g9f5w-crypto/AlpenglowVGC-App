"""Tests for the gate setup script (bot/setup_gate.py).

The overwrite helpers are pure: given ids they say what a gated target
looks like and whether a channel's effective state matches. No Discord
calls here.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import setup_gate as sg

GUILD = "1552784688576466994"
ROLE = "111"
BOT_ROLE = "222"
VIEW = str(1 << 10)


def entry(id, allow="0", deny="0"):
    return {"id": id, "type": 0, "allow": allow, "deny": deny}


class DesiredOverwritesTest(unittest.TestCase):
    def test_role_gated(self):
        want = sg.desired_overwrites(GUILD, ROLE, [BOT_ROLE])
        by_id = {o["id"]: o for o in want}
        self.assertEqual(by_id[GUILD]["deny"], VIEW)
        self.assertEqual(by_id[GUILD]["allow"], "0")
        self.assertEqual(by_id[ROLE]["allow"], VIEW)
        self.assertEqual(by_id[BOT_ROLE]["allow"], VIEW)
        self.assertTrue(all(o["type"] == 0 for o in want))

    def test_closed_to_all(self):
        # No gate role: @everyone denied, only the bot can see it.
        want = sg.desired_overwrites(GUILD, None, [BOT_ROLE])
        by_id = {o["id"]: o for o in want}
        self.assertEqual(by_id[GUILD]["deny"], VIEW)
        self.assertEqual(by_id[BOT_ROLE]["allow"], VIEW)
        self.assertNotIn(ROLE, by_id)


class MergeOverwritesTest(unittest.TestCase):
    def test_merges_and_keeps_unrelated(self):
        current = [entry("999", allow=VIEW), entry(GUILD, allow="0", deny="0")]
        want = sg.desired_overwrites(GUILD, ROLE, [BOT_ROLE])
        merged = sg.merge_overwrites(current, want)
        by_id = {o["id"]: o for o in merged}
        self.assertEqual(by_id["999"]["allow"], VIEW)  # unrelated kept
        self.assertEqual(by_id[GUILD]["deny"], VIEW)   # desired replaced
        self.assertEqual(by_id[ROLE]["allow"], VIEW)   # desired appended

    def test_satisfy(self):
        want = sg.desired_overwrites(GUILD, ROLE, [BOT_ROLE])
        self.assertTrue(sg.overwrites_satisfy(want, want))
        self.assertFalse(sg.overwrites_satisfy([], want))
        partial = [entry(GUILD, deny=VIEW)]
        self.assertFalse(sg.overwrites_satisfy(partial, want))


class EffectiveEntryTest(unittest.TestCase):
    def test_channel_wins_over_category(self):
        chan = [entry(GUILD, allow=VIEW)]
        cat = [entry(GUILD, deny=VIEW)]
        self.assertEqual(sg.effective_entry(chan, cat, GUILD)["allow"], VIEW)

    def test_falls_back_to_category(self):
        cat = [entry(GUILD, deny=VIEW)]
        self.assertEqual(sg.effective_entry([], cat, GUILD)["deny"], VIEW)

    def test_none_when_absent(self):
        self.assertIsNone(sg.effective_entry([], [], GUILD))

    def test_view_denied_and_allowed(self):
        self.assertTrue(sg.view_denied(entry(GUILD, deny=VIEW)))
        self.assertFalse(sg.view_denied(entry(GUILD, allow=VIEW)))
        self.assertTrue(sg.view_allowed(entry(GUILD, allow=VIEW)))
        self.assertFalse(sg.view_allowed(entry(GUILD, deny=VIEW)))
        self.assertFalse(sg.view_allowed(None))
        self.assertFalse(sg.view_denied(None))


class EffectivelyGatedTest(unittest.TestCase):
    def setUp(self):
        self.cat = sg.desired_overwrites(GUILD, ROLE, [BOT_ROLE])
        self.chan = {"permission_overwrites": []}

    def test_clean_channel_inherits_gated_category(self):
        self.assertTrue(sg.channel_effectively_gated(
            self.chan, self.cat, GUILD, ROLE, [BOT_ROLE]))

    def test_channel_everyone_allow_defeats_category(self):
        chan = {"permission_overwrites": [entry(GUILD, allow=VIEW)]}
        self.assertFalse(sg.channel_effectively_gated(
            chan, self.cat, GUILD, ROLE, [BOT_ROLE]))

    def test_channel_role_deny_defeats_category(self):
        chan = {"permission_overwrites": [entry(ROLE, deny=VIEW)]}
        self.assertFalse(sg.channel_effectively_gated(
            chan, self.cat, GUILD, ROLE, [BOT_ROLE]))

    def test_closed_target_needs_no_role(self):
        cat = sg.desired_overwrites(GUILD, None, [BOT_ROLE])
        self.assertTrue(sg.channel_effectively_gated(
            self.chan, cat, GUILD, None, [BOT_ROLE]))

    def test_open_category_is_not_gated(self):
        self.assertFalse(sg.channel_effectively_gated(
            self.chan, [], GUILD, ROLE, [BOT_ROLE]))


if __name__ == "__main__":
    unittest.main()
