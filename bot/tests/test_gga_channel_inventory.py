"""Tests for the read-only GGA channel inventory script
(bot/gga_channel_inventory.py).

The formatting/grouping helpers are pure and are fed mocked Discord API
payloads here — no network, no token. The API helper itself is checked
only for its read-only guard (it must refuse non-GET calls before any
request is built).
"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import gga_channel_inventory as inv

GUILD = inv.GUILD_ID
VIEW = str(1 << 10)
EPOCH = inv.DISCORD_EPOCH_MS
DAY = inv.MS_PER_DAY


def snowflake(age_days, now_ms):
    """A snowflake whose embedded timestamp is `age_days` before now."""
    return str(((now_ms - age_days * DAY - EPOCH) << 22) | 12345)


def entry(rid, allow="0", deny="0"):
    return {"id": rid, "type": 0, "allow": allow, "deny": deny}


def role(rid, name, position):
    return {"id": rid, "name": name, "position": position,
            "permissions": "0"}


def channel(cid, name, ctype, position, parent_id=None, topic=None,
            last_message_id=None, overwrites=None):
    return {"id": cid, "name": name, "type": ctype,
            "position": position, "parent_id": parent_id,
            "topic": topic, "last_message_id": last_message_id,
            "permission_overwrites": overwrites or []}


NOW = EPOCH + 40 * DAY  # fixed "now" for deterministic ages

ROLES = [
    role(GUILD, "@everyone", 0),
    role("222", "Pro", 5),
    role("333", "Teams", 4),
    role("444", "TourGuide", 9),
]
ROLE_BY_ID = {r["id"]: r for r in ROLES}


class SnowflakeTest(unittest.TestCase):
    def test_timestamp_round_trip(self):
        self.assertEqual(
            inv.snowflake_timestamp_ms(snowflake(3, NOW)),
            NOW - 3 * DAY)

    def test_age_in_whole_days(self):
        self.assertEqual(
            inv.last_message_age_days(snowflake(3, NOW), NOW), 3)
        self.assertEqual(
            inv.last_message_age_days(snowflake(0, NOW), NOW), 0)

    def test_no_last_message(self):
        self.assertIsNone(inv.snowflake_timestamp_ms(None))
        self.assertIsNone(inv.snowflake_timestamp_ms(""))
        self.assertIsNone(inv.last_message_age_days(None, NOW))
        self.assertIsNone(inv.last_message_age_days("not-a-number", NOW))


class TopicTest(unittest.TestCase):
    def test_empty_topic_is_dash(self):
        self.assertEqual(inv.topic_summary(None), "-")
        self.assertEqual(inv.topic_summary("   "), "-")

    def test_truncates_to_60_and_flattens(self):
        self.assertEqual(inv.topic_summary("a" * 100), "a" * 60)
        self.assertEqual(inv.topic_summary("one\n  two"), "one two")


class ViewSummaryTest(unittest.TestCase):
    def test_everyone_when_no_deny(self):
        chan = channel("1", "open", 0, 0)
        self.assertEqual(inv.view_summary(chan, None, ROLE_BY_ID),
                         "everyone")

    def test_channel_everyone_allow_beats_category_deny(self):
        cat = channel("9", "Cat", 4, 0,
                      overwrites=[entry(GUILD, deny=VIEW)])
        chan = channel("1", "open", 0, 0, parent_id="9",
                       overwrites=[entry(GUILD, allow=VIEW)])
        self.assertEqual(inv.view_summary(chan, cat, ROLE_BY_ID),
                         "everyone")

    def test_roles_from_category_when_everyone_denied(self):
        cat = channel("9", "Cat", 4, 0, overwrites=[
            entry(GUILD, deny=VIEW), entry("222", allow=VIEW),
            entry("444", allow=VIEW)])
        chan = channel("1", "locked", 0, 0, parent_id="9")
        ordered = {rid: ROLE_BY_ID[rid]
                   for rid in inv.role_map(ROLES)}
        self.assertEqual(inv.view_summary(chan, cat, ordered),
                         "roles:TourGuide,Pro")

    def test_role_deny_at_channel_level_wins(self):
        cat = channel("9", "Cat", 4, 0, overwrites=[
            entry(GUILD, deny=VIEW), entry("222", allow=VIEW)])
        chan = channel("1", "locked", 0, 0, parent_id="9",
                       overwrites=[entry("222", deny=VIEW)])
        self.assertEqual(inv.view_summary(chan, cat, ROLE_BY_ID),
                         "admin-only")

    def test_admin_only_when_nobody_allowed(self):
        chan = channel("1", "locked", 0, 0,
                       overwrites=[entry(GUILD, deny=VIEW)])
        self.assertEqual(inv.view_summary(chan, None, ROLE_BY_ID),
                         "admin-only")


class FormatLineTest(unittest.TestCase):
    def test_line_shape(self):
        cat = channel("9", "Welcome", 4, 0)
        chan = channel("1", "start-here", 0, 0, parent_id="9",
                       topic='Read "this" first',
                       last_message_id=snowflake(2, NOW))
        data = inv.build_inventory(ROLES, [cat, chan], now_ms=NOW)
        record = data["categories"][0]["channels"][0]
        self.assertEqual(
            record["line"],
            '#start-here [1] type=text parent=Welcome '
            'topic="Read \\"this\\" first" '
            "last_msg_age_days=2 view=everyone")

    def test_missing_topic_and_message_are_dashes(self):
        chan = channel("1", "quiet", 2, 0)
        data = inv.build_inventory(ROLES, [chan], now_ms=NOW)
        record = data["uncategorized"][0]
        self.assertIn('topic="-"', record["line"])
        self.assertIn("last_msg_age_days=-", record["line"])
        self.assertIn("type=voice", record["line"])
        self.assertIn("parent=-", record["line"])


class BuildInventoryTest(unittest.TestCase):
    def setUp(self):
        self.channels = [
            channel("20", "Later Cat", 4, 2),
            channel("10", "Early Cat", 4, 1),
            channel("12", "b-chan", 0, 2, parent_id="10"),
            channel("11", "a-chan", 0, 1, parent_id="10"),
            channel("21", "voice-hangout", 2, 1, parent_id="20"),
            channel("30", "lobby", 0, 0),
            channel("31", "stage-night", 13, 3),
        ]
        self.data = inv.build_inventory(ROLES, self.channels, now_ms=NOW)

    def test_role_map_is_id_to_name(self):
        self.assertEqual(self.data["roles"]["222"], "Pro")
        self.assertEqual(self.data["roles"][GUILD], "@everyone")

    def test_categories_in_position_order_children_sorted(self):
        cats = self.data["categories"]
        self.assertEqual([g["category"]["name"] for g in cats],
                         ["Early Cat", "Later Cat"])
        self.assertEqual([c["name"] for c in cats[0]["channels"]],
                         ["a-chan", "b-chan"])

    def test_thread_groups_under_its_channels_category(self):
        thread = channel("40", "a-thread", 11, 5, parent_id="11")
        data = inv.build_inventory(ROLES, self.channels + [thread],
                                   now_ms=NOW)
        early = data["categories"][0]
        self.assertIn("a-thread",
                      [c["name"] for c in early["channels"]])
        record = next(c for c in early["channels"]
                      if c["name"] == "a-thread")
        self.assertEqual(record["parent_name"], "Early Cat")
        self.assertEqual(record["type_label"], "public-thread")

    def test_uncategorized_grouped_separately(self):
        self.assertEqual(
            [c["name"] for c in self.data["uncategorized"]],
            ["lobby", "stage-night"])

    def test_counts(self):
        counts = self.data["counts"]
        self.assertEqual(counts["per_category"],
                         {"Early Cat": 2, "Later Cat": 1,
                          "(no category)": 2})
        self.assertEqual(counts["by_type"],
                         {"category": 2, "text": 3, "voice": 1,
                          "stage": 1})
        self.assertEqual(counts["total_channels"], 7)

    def test_text_report_has_footer_and_lines(self):
        text = inv.format_inventory(self.data)
        self.assertIn("#a-chan [11] type=text parent=Early Cat", text)
        self.assertIn("Total channels by type:", text)
        self.assertIn("text=3", text)
        self.assertIn("Total channels: 7", text)


class FetchInventoryTest(unittest.TestCase):
    def test_only_two_gets(self):
        calls = []

        def fake_api(method, path):
            calls.append((method, path))
            if path.endswith("/roles"):
                return ROLES
            if path.endswith("/channels"):
                return [channel("1", "lobby", 0, 0)]
            raise AssertionError(f"unexpected path {path}")

        data = inv.fetch_inventory(api_fn=fake_api, now_ms=NOW)
        self.assertEqual(calls, [
            ("GET", f"/guilds/{GUILD}/roles"),
            ("GET", f"/guilds/{GUILD}/channels"),
        ])
        self.assertEqual(data["uncategorized"][0]["name"], "lobby")


class JsonModeTest(unittest.TestCase):
    def test_json_mode_writes_file_and_prints_text(self):
        data = inv.build_inventory(
            ROLES, [channel("1", "lobby", 0, 0)], now_ms=NOW)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "nested", "inventory.json")
            out = io.StringIO()
            with mock.patch.object(inv, "fetch_inventory",
                                   return_value=data):
                with redirect_stdout(out):
                    rc = inv.main(["--json", path])
            self.assertEqual(rc, 0)
            with open(path, encoding="utf-8") as fh:
                written = json.load(fh)
            self.assertEqual(written["roles"]["222"], "Pro")
            self.assertEqual(
                written["uncategorized"][0]["line"],
                data["uncategorized"][0]["line"])
            self.assertIn("#lobby [1] type=text", out.getvalue())


class ReadOnlyGuardTest(unittest.TestCase):
    def test_api_refuses_non_get(self):
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            with self.assertRaises(ValueError):
                inv.api(method, "/guilds/whatever/channels")

    def test_token_comes_from_environment_only(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(SystemExit):
                inv.load_token()
        with mock.patch.dict(os.environ, {"DISCORD_TOKEN": "sentinel"},
                             clear=True):
            self.assertEqual(inv.load_token(), "sentinel")


if __name__ == "__main__":
    unittest.main()
