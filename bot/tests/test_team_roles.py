"""Tests for the team-role maker (bot/make_team_roles.py).

The overwrite helpers are pure: given the guild id, a team role id and the
bot's role ids they say what a locked team channel looks like. No Discord
calls here.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import make_team_roles as mtr  # noqa: E402

GUILD = "1552784688576466994"
ROLE = "111"
BOT_ROLE = "222"
VIEW = str(1 << 10)


class DesiredOverwritesTest(unittest.TestCase):
    def test_everyone_denied_team_and_bot_allowed(self):
        want = mtr.desired_overwrites(GUILD, ROLE, [BOT_ROLE])
        by_id = {o["id"]: o for o in want}
        self.assertEqual(by_id[GUILD]["deny"], VIEW)
        self.assertEqual(by_id[GUILD]["allow"], "0")
        self.assertEqual(by_id[ROLE]["allow"], VIEW)
        self.assertEqual(by_id[ROLE]["deny"], "0")
        self.assertEqual(by_id[BOT_ROLE]["allow"], VIEW)
        self.assertTrue(all(o["type"] == 0 for o in want))

    def test_twelve_teams_unique_names(self):
        self.assertEqual(len(mtr.TEAMS), 12)
        chans = [c for c, _ in mtr.TEAMS]
        roles = [r for _, r in mtr.TEAMS]
        self.assertEqual(len(set(chans)), 12)
        self.assertEqual(len(set(roles)), 12)
        self.assertTrue(all(c == c.lower() for c in chans))
        self.assertIn(("49ers", "49ers"), mtr.TEAMS)


class MergeOverwritesTest(unittest.TestCase):
    def test_unrelated_overwrites_survive(self):
        current = [
            {"id": "999", "type": 0, "allow": "2048", "deny": "0"},
            {"id": GUILD, "type": 0, "allow": VIEW, "deny": "0"},
        ]
        want = mtr.desired_overwrites(GUILD, ROLE, [BOT_ROLE])
        merged = mtr.merge_overwrites(current, want)
        by_id = {o["id"]: o for o in merged}
        self.assertEqual(by_id["999"]["allow"], "2048")
        self.assertEqual(by_id[GUILD]["deny"], VIEW)
        self.assertEqual(by_id[GUILD]["allow"], "0")
        self.assertEqual(by_id[ROLE]["allow"], VIEW)

    def test_merge_is_idempotent(self):
        want = mtr.desired_overwrites(GUILD, ROLE, [BOT_ROLE])
        once = mtr.merge_overwrites([], want)
        twice = mtr.merge_overwrites(once, want)
        self.assertEqual(
            sorted(o["id"] for o in once), sorted(o["id"] for o in twice))
        self.assertTrue(mtr.overwrites_satisfy(twice, want))


class OverwritesSatisfyTest(unittest.TestCase):
    def test_exact_match_satisfies(self):
        want = mtr.desired_overwrites(GUILD, ROLE, [BOT_ROLE])
        self.assertTrue(mtr.overwrites_satisfy(list(want), want))

    def test_missing_team_entry_fails(self):
        want = mtr.desired_overwrites(GUILD, ROLE, [BOT_ROLE])
        current = [o for o in want if o["id"] != ROLE]
        self.assertFalse(mtr.overwrites_satisfy(current, want))

    def test_everyone_allowed_instead_of_denied_fails(self):
        want = mtr.desired_overwrites(GUILD, ROLE, [BOT_ROLE])
        current = [dict(o) for o in want]
        for o in current:
            if o["id"] == GUILD:
                o["allow"], o["deny"] = VIEW, "0"
        self.assertFalse(mtr.overwrites_satisfy(current, want))

    def test_empty_channel_fails(self):
        want = mtr.desired_overwrites(GUILD, ROLE, [BOT_ROLE])
        self.assertFalse(mtr.overwrites_satisfy([], want))


if __name__ == "__main__":
    unittest.main()
