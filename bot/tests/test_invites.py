"""Tests for GGA invite tracking + live inviters leaderboard
(Cayden, 2026-12-14): clean-start baseline, join diffing, verified-only
credit, rejoin-once, admin corrections, restart honesty, missing
intent/permission, board in-place edits, and the startup intent fallback.
"""
import asyncio
import importlib.util
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import discord  # noqa: E402
from discord.ext import commands  # noqa: E402

from src import db, gate_config as gc, golfplus  # noqa: E402
from src.cogs import gate, invites  # noqa: E402

GGA = int(gc.GGA_GUILD_ID)


def forbidden():
    resp = Mock()
    resp.status = 403
    resp.reason = "Forbidden"
    return discord.Forbidden(resp, {})


def not_found():
    resp = Mock()
    resp.status = 404
    resp.reason = "Not Found"
    return discord.NotFound(resp, {})


class FakePerms:
    def __init__(self, manage_guild=True):
        self.manage_guild = manage_guild


class FakeUser:
    def __init__(self, id, name=None, bot=False):
        self.id = id
        self.display_name = name or f"User{id}"
        self.name = self.display_name
        self.bot = bot


class FakeInvite:
    def __init__(self, code, inviter=None, uses=0, max_uses=0, guild=None):
        self.code = code
        self.inviter = inviter
        self.uses = uses
        self.max_uses = max_uses
        self.guild = guild


class FakeMember(FakeUser):
    def __init__(self, id, guild, name=None, bot=False, manage_guild=False,
                 roles=None):
        super().__init__(id, name, bot)
        self.guild = guild
        self.guild_permissions = FakePerms(manage_guild)
        self.roles = list(roles or [])
        self.added = []

    async def add_roles(self, role):
        self.roles.append(role)
        self.added.append(role.name)


class FakeRole:
    def __init__(self, name):
        self.name = name


class FakeMessage:
    _next = 5000

    def __init__(self, content=""):
        FakeMessage._next += 1
        self.id = FakeMessage._next
        self.content = content
        self.edited = []
        self.deleted = False

    async def edit(self, content=None, allowed_mentions=None):
        self.content = content
        self.edited.append(content)

    async def delete(self):
        self.deleted = True


class FakeChannel:
    def __init__(self, id=10):
        self.id = id
        self.mention = f"<#{id}>"
        self.messages = {}
        self.sent = []

    async def send(self, content, allowed_mentions=None):
        msg = FakeMessage(content)
        self.messages[msg.id] = msg
        self.sent.append(msg)
        return msg

    async def fetch_message(self, message_id):
        msg = self.messages.get(message_id)
        if msg is None or msg.deleted:
            raise not_found()
        return msg


class FakeGuild:
    def __init__(self, id=GGA, invite_list=None, manage_guild=True):
        self.id = id
        self.invite_list = list(invite_list or [])
        self.forbid_invites = False
        self.me = FakeMember(999, self, "Alpy", bot=True,
                             manage_guild=manage_guild)
        self.roles = []
        self._channels = {}

    async def invites(self):
        if self.forbid_invites:
            raise forbidden()
        return list(self.invite_list)

    def get_channel(self, channel_id):
        return self._channels.get(channel_id)

    async def fetch_channel(self, channel_id):
        channel = self._channels.get(channel_id)
        if channel is None:
            raise not_found()
        return channel

    async def create_role(self, name, permissions=None, reason=None):
        role = FakeRole(name)
        self.roles.append(role)
        return role


class FakeBot:
    def __init__(self, db_path, guild=None, members_intent=True):
        self.db_path = db_path
        self._guild = guild
        self.intents = discord.Intents.default()
        self.intents.members = members_intent

    def get_guild(self, guild_id):
        if self._guild is not None and self._guild.id == guild_id:
            return self._guild
        return None


class FakeResponse:
    def __init__(self):
        self.sent = []
        self.deferred = False

    async def send_message(self, content, ephemeral=False):
        self.sent.append((content, ephemeral))

    async def defer(self, ephemeral=False):
        self.deferred = True


class FakeFollowup:
    def __init__(self):
        self.sent = []

    async def send(self, content, ephemeral=False):
        self.sent.append((content, ephemeral))


class FakeInteraction:
    def __init__(self, user, guild, bot, channel=None):
        self.user = user
        self.guild = guild
        self.client = bot
        self.channel = channel
        self.response = FakeResponse()
        self.followup = FakeFollowup()


class InviteCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        await db.init_db(self.db_path)
        self.alice = FakeUser(111, "Alice")
        self.bob = FakeUser(222, "Bob")

    async def asyncTearDown(self):
        self.tmp.cleanup()

    def cog(self, guild, members_intent=True):
        bot = FakeBot(self.db_path, guild, members_intent)
        return invites.Invites(bot), bot

    async def verify(self, member_id, username="NewGolfer", heard="Alice"):
        await db.save_gate_profile(
            self.db_path, GGA, str(member_id), username, 12345, 10.0,
            ["ggaccessible"], heard_from=heard, age=30,
            timezone="America/Denver")


class TestDiff(unittest.TestCase):
    def snap(self, code, inviter="111", uses=0, max_uses=0, name="Alice"):
        return {"code": code, "inviter_id": inviter, "inviter_name": name,
                "uses": uses, "max_uses": max_uses}

    def test_single_increase_attributes(self):
        old = {"a": self.snap("a", uses=5), "b": self.snap("b", "222", 2)}
        used = invites.diff_invites(
            old, [self.snap("a", uses=6), self.snap("b", "222", 2)])
        self.assertEqual(used["code"], "a")

    def test_no_diff_is_unknown_vanity(self):
        old = {"a": self.snap("a", uses=5)}
        self.assertIsNone(invites.diff_invites(old, [self.snap("a", uses=5)]))

    def test_two_changed_is_ambiguous(self):
        old = {"a": self.snap("a", uses=5), "b": self.snap("b", "222", 2)}
        self.assertIsNone(invites.diff_invites(
            old, [self.snap("a", uses=6), self.snap("b", "222", 3)]))

    def test_single_use_disappearing_attributes(self):
        old = {"a": self.snap("a", uses=5),
               "s": self.snap("s", "222", 0, max_uses=1, name="Bob")}
        used = invites.diff_invites(old, [self.snap("a", uses=5)])
        self.assertEqual((used["code"], used["inviter_id"]), ("s", "222"))

    def test_disappeared_unlimited_or_unspent_is_not_credit(self):
        old = {"a": self.snap("a", uses=5),
               "m": self.snap("m", "222", 1, max_uses=10)}
        self.assertIsNone(invites.diff_invites(old, []))

    def test_long_deleted_single_use_collects_nothing(self):
        now = datetime.now(timezone.utc)
        row = self.snap("s", uses=0, max_uses=1)
        row["deleted_at"] = (now - timedelta(hours=3)).isoformat()
        self.assertIsNone(invites.diff_invites({"s": row}, [], now=now))

    def test_new_invite_with_a_use_and_inviterless(self):
        used = invites.diff_invites({}, [self.snap("n", uses=1)])
        self.assertEqual(used["code"], "n")
        self.assertIsNone(invites.diff_invites(
            {}, [self.snap("n", inviter=None, uses=1)]))


class TestTracking(InviteCase):
    async def test_baseline_credits_no_history(self):
        guild = FakeGuild(invite_list=[
            FakeInvite("a", self.alice, uses=40),
            FakeInvite("b", self.bob, uses=12)])
        cog, _ = self.cog(guild)
        self.assertTrue(await cog.baseline(guild))
        self.assertEqual(await db.invite_leaderboard(self.db_path, GGA), [])
        cache = await db.get_invite_cache(self.db_path, GGA)
        self.assertEqual(cache["a"]["uses"], 40)
        status = await db.get_invite_tracking_status(self.db_path, GGA)
        self.assertEqual(status["status"], "active")

    async def test_join_counts_only_after_gate_verification(self):
        guild = FakeGuild(invite_list=[FakeInvite("a", self.alice, uses=40)])
        cog, _ = self.cog(guild)
        cog._baselined = await cog.baseline(guild)
        guild.invite_list[0].uses = 41
        used = await cog.handle_join(FakeMember(333, guild, "New"))
        self.assertEqual(used["inviter_id"], "111")
        # Joined but never verified: no verified credit, one pending.
        rows = await db.invite_leaderboard(self.db_path, GGA)
        self.assertEqual([(r["display_name"], r["verified_count"],
                           r["pending_count"]) for r in rows],
                         [("Alice", 0, 1)])
        await self.verify(333)
        rows = await db.invite_leaderboard(self.db_path, GGA)
        self.assertEqual([(r["display_name"], r["verified_count"],
                           r["pending_count"])
                          for r in rows], [("Alice", 1, 0)])
        # Re-verify still once.
        await self.verify(333)
        self.assertEqual((await db.invite_leaderboard(
            self.db_path, GGA))[0]["verified_count"], 1)

    async def test_existing_member_verifying_later_credits_nobody(self):
        await self.verify(444)
        self.assertEqual(await db.invite_leaderboard(self.db_path, GGA), [])

    async def test_rejoin_counts_once_and_keeps_first_inviter(self):
        guild = FakeGuild(invite_list=[FakeInvite("a", self.alice, uses=0),
                                       FakeInvite("b", self.bob, uses=0)])
        cog, _ = self.cog(guild)
        cog._baselined = await cog.baseline(guild)
        guild.invite_list[0].uses = 1
        await cog.handle_join(FakeMember(333, guild))
        guild.invite_list[1].uses = 1  # rejoins on Bob's link
        self.assertIsNone(await cog.handle_join(FakeMember(333, guild)))
        await self.verify(333)
        rows = await db.invite_leaderboard(self.db_path, GGA)
        self.assertEqual([(r["inviter_id"], r["verified_count"])
                          for r in rows], [("111", 1)])
        # The rejoin's use was snapshotted, so the next join diffs clean.
        guild.invite_list[1].uses = 2
        used = await cog.handle_join(FakeMember(555, guild))
        self.assertEqual(used["inviter_id"], "222")

    async def test_unknown_and_bots_and_other_guilds(self):
        guild = FakeGuild(invite_list=[FakeInvite("a", self.alice, uses=3)])
        cog, _ = self.cog(guild)
        cog._baselined = await cog.baseline(guild)
        self.assertIsNone(await cog.handle_join(FakeMember(333, guild)))
        row = await db.get_invite_attribution(self.db_path, GGA, 333)
        self.assertEqual((row["inviter_id"], row["source"]), (None, "unknown"))
        guild.invite_list[0].uses = 4
        self.assertIsNone(await cog.handle_join(
            FakeMember(666, guild, bot=True)))
        self.assertIsNone(await db.get_invite_attribution(
            self.db_path, GGA, 666))
        other = FakeGuild(id=int(gc.ALPENGLOW_GUILD_ID))
        self.assertIsNone(await cog.handle_join(FakeMember(777, other)))
        self.assertIsNone(await db.get_invite_attribution(
            self.db_path, other.id, 777))

    async def test_single_use_delete_event_before_join(self):
        single = FakeInvite("s", self.bob, uses=0, max_uses=1)
        guild = FakeGuild(invite_list=[FakeInvite("a", self.alice, uses=3),
                                       single])
        single.guild = guild
        cog, _ = self.cog(guild)
        cog._baselined = await cog.baseline(guild)
        guild.invite_list.remove(single)  # consumed
        await cog.on_invite_delete(single)
        used = await cog.handle_join(FakeMember(333, guild))
        self.assertEqual(used["inviter_id"], "222")

    async def test_invite_create_event_is_cached(self):
        guild = FakeGuild()
        cog, _ = self.cog(guild)
        cog._baselined = await cog.baseline(guild)
        inv = FakeInvite("n", self.alice, uses=0, guild=guild)
        await cog.on_invite_create(inv)
        inv.uses = 1
        guild.invite_list = [inv]
        self.assertEqual((await cog.handle_join(
            FakeMember(333, guild)))["inviter_id"], "111")

    async def test_concurrent_joins_serialize(self):
        guild = FakeGuild(invite_list=[FakeInvite("a", self.alice, uses=0),
                                       FakeInvite("b", self.bob, uses=0)])
        cog, _ = self.cog(guild)
        cog._baselined = await cog.baseline(guild)
        # Both uses land before either handler fetches: serialized, the
        # first diff is ambiguous (never guessed), the snapshot is then
        # current, and no join is lost or double-recorded.
        guild.invite_list[0].uses = 1
        guild.invite_list[1].uses = 1
        await asyncio.gather(cog.handle_join(FakeMember(333, guild)),
                             cog.handle_join(FakeMember(444, guild)))
        for mid in (333, 444):
            row = await db.get_invite_attribution(self.db_path, GGA, mid)
            self.assertEqual(row["source"], "unknown")

    async def test_restart_rebaselines_without_crediting_downtime(self):
        guild = FakeGuild(invite_list=[FakeInvite("a", self.alice, uses=5)])
        cog, _ = self.cog(guild)
        cog._baselined = await cog.baseline(guild)
        guild.invite_list[0].uses = 6
        await cog.handle_join(FakeMember(333, guild))
        await self.verify(333)
        # Bot down: three more uses + a new invite. Restart = fresh cog.
        guild.invite_list[0].uses = 9
        guild.invite_list.append(FakeInvite("b", self.bob, uses=2))
        cog2, _ = self.cog(guild)
        cog2._baselined = await cog2.baseline(guild)
        # Persisted attribution survives; downtime uses credit nobody.
        rows = await db.invite_leaderboard(self.db_path, GGA)
        self.assertEqual([(r["inviter_id"], r["verified_count"])
                          for r in rows], [("111", 1)])
        self.assertIsNone(await cog2.handle_join(FakeMember(444, guild)))
        guild.invite_list[1].uses = 3
        self.assertEqual((await cog2.handle_join(
            FakeMember(555, guild)))["inviter_id"], "222")

    async def test_missing_manage_guild_fails_clearly(self):
        guild = FakeGuild(manage_guild=False)
        guild.forbid_invites = True
        cog, bot = self.cog(guild)
        self.assertFalse(await cog.baseline(guild))
        status = await db.get_invite_tracking_status(self.db_path, GGA)
        self.assertEqual(status["status"], "manage_guild_missing")
        text = await invites.tracking_status_text(bot, guild)
        self.assertIn("Manage Server", text)
        self.assertIn("INACTIVE", text)
        # A join meanwhile is an honest unknown, never a crash.
        self.assertIsNone(await cog.handle_join(FakeMember(333, guild)))
        self.assertEqual((await db.get_invite_attribution(
            self.db_path, GGA, 333))["source"], "unknown")

    async def test_missing_members_intent_fails_clearly(self):
        guild = FakeGuild(invite_list=[FakeInvite("a", self.alice, uses=1)])
        cog, bot = self.cog(guild, members_intent=False)
        self.assertFalse(await cog.baseline(guild))
        status = await db.get_invite_tracking_status(self.db_path, GGA)
        self.assertEqual(status["status"], "intent_missing")
        text = await invites.tracking_status_text(bot, guild)
        self.assertIn("Developer Portal", text)
        self.assertIn("Server Members Intent", text)
        self.assertEqual(await db.get_invite_cache(self.db_path, GGA), {})


class TestPendingCounts(InviteCase):
    """Pending = attributed, no gate profile yet (Cayden, 2026-12-19):
    shown on the board on the same line as the verified count."""

    async def test_pending_only_player_appears_with_zero_verified(self):
        for mid in (301, 302):
            await db.record_invite_join(self.db_path, GGA, mid,
                                        inviter_id=111, inviter_name="Alice",
                                        invite_code="x")
        rows = await db.invite_leaderboard(self.db_path, GGA)
        self.assertEqual([(r["display_name"], r["verified_count"],
                           r["pending_count"]) for r in rows],
                         [("Alice", 0, 2)])
        text = invites.render_invite_leaderboard(rows)
        self.assertIn("1. **Alice** — 0 verified · 2 pending", text)
        self.assertIn("0 verified members invited in total", text)
        self.assertIn("2 pending verification", text)
        # Not the empty state: pending alone fills the board.
        self.assertNotIn("No invites yet", text)
        self.assertNotIn("everyone starts at zero", text)

    async def test_ranking_verified_first_then_pending(self):
        # Carol 1 verified + 2 pending; Alice 1 verified + 0 pending;
        # Bob 0 verified + 3 pending. Verified outranks pending, and
        # pending breaks the verified tie.
        joins = [(401, 333, "Carol", True), (402, 333, "Carol", False),
                 (403, 333, "Carol", False), (404, 111, "Alice", True),
                 (405, 222, "Bob", False), (406, 222, "Bob", False),
                 (407, 222, "Bob", False)]
        for mid, inv, name, verified in joins:
            await db.record_invite_join(self.db_path, GGA, mid,
                                        inviter_id=inv, inviter_name=name,
                                        invite_code="x")
            if verified:
                await self.verify(mid)
        rows = await db.invite_leaderboard(self.db_path, GGA)
        self.assertEqual([(r["display_name"], r["verified_count"],
                           r["pending_count"]) for r in rows],
                         [("Carol", 1, 2), ("Alice", 1, 0), ("Bob", 0, 3)])
        text = invites.render_invite_leaderboard(rows)
        self.assertLess(text.index("**Carol**"), text.index("**Alice**"))
        self.assertLess(text.index("**Alice**"), text.index("**Bob**"))

    async def test_pending_flips_to_verified_on_gate_profile(self):
        await db.record_invite_join(self.db_path, GGA, 301, inviter_id=111,
                                    inviter_name="Alice", invite_code="x")
        rows = await db.invite_leaderboard(self.db_path, GGA)
        self.assertEqual([(r["verified_count"], r["pending_count"])
                          for r in rows], [(0, 1)])
        await self.verify(301)
        rows = await db.invite_leaderboard(self.db_path, GGA)
        self.assertEqual([(r["verified_count"], r["pending_count"])
                          for r in rows], [(1, 0)])

    async def test_unknown_joins_are_neither_verified_nor_pending(self):
        await db.record_invite_join(self.db_path, GGA, 301)  # no inviter
        self.assertEqual(await db.invite_leaderboard(self.db_path, GGA), [])
        self.assertIn("No invites yet",
                      invites.render_invite_leaderboard([]))


class TestListPending(InviteCase):
    """ /list-pending (Cayden, 2026-12-29): the individual members
    behind the leaderboard's pending counts — attributed with a known
    inviter, no gate profile yet. Newest first, chunked when long."""

    def _admin_ix(self, guild, bot):
        admin = FakeMember(1, guild, "Cayden", manage_guild=True)
        return FakeInteraction(admin, guild, bot)

    async def _join(self, member_id, inviter_id=111, inviter_name="Alice",
                    joined_at=None):
        await db.record_invite_join(
            self.db_path, GGA, member_id, inviter_id=inviter_id,
            inviter_name=inviter_name, invite_code="x")
        if joined_at is not None:
            await db._execute(
                self.db_path,
                "UPDATE invite_attributions SET joined_at = ?"
                " WHERE guild_id = ? AND member_id = ?",
                (joined_at, str(GGA), str(member_id)))

    async def test_lists_only_pending_with_inviter_and_date(self):
        guild = FakeGuild()
        cog, bot = self.cog(guild)
        await self._join(301, joined_at="2026-12-20T15:04:05+00:00")
        await self._join(302)          # verifies below -> not pending
        await self.verify(302)
        await self._join(303, inviter_id=None)   # unknown join
        await self._join(304)          # credit removed by an admin
        await db.remove_invite_credit(self.db_path, GGA, 304)

        rows = await db.list_pending_invites(self.db_path, GGA)
        self.assertEqual([(r["member_id"], r["inviter_id"],
                           r["inviter_name"]) for r in rows],
                         [("301", "111", "Alice")])
        # The helper's total matches the leaderboard's pending count.
        board = await db.invite_leaderboard(self.db_path, GGA)
        self.assertEqual(sum(r["pending_count"] for r in board), 1)

        ix = self._admin_ix(guild, bot)
        await invites.Invites.list_pending.callback(cog, ix)
        self.assertTrue(ix.response.deferred)
        self.assertEqual(len(ix.followup.sent), 1)
        text, ephemeral = ix.followup.sent[0]
        self.assertTrue(ephemeral)
        self.assertIn("**Pending invites (1):**", text)
        self.assertIn("<@301>", text)
        self.assertIn("invited by <@111>", text)
        self.assertIn("Dec 20, 2026", text)
        self.assertNotIn("<@302>", text)
        self.assertNotIn("<@303>", text)
        self.assertNotIn("<@304>", text)

    async def test_newest_first(self):
        guild = FakeGuild()
        cog, bot = self.cog(guild)
        await self._join(301, joined_at="2026-12-01T10:00:00+00:00")
        await self._join(302, joined_at="2026-12-20T10:00:00+00:00")
        await self._join(303, joined_at="2026-12-10T10:00:00+00:00")
        rows = await db.list_pending_invites(self.db_path, GGA)
        self.assertEqual([r["member_id"] for r in rows],
                         ["302", "303", "301"])
        ix = self._admin_ix(guild, bot)
        await invites.Invites.list_pending.callback(cog, ix)
        text = ix.followup.sent[0][0]
        self.assertLess(text.index("<@302>"), text.index("<@303>"))
        self.assertLess(text.index("<@303>"), text.index("<@301>"))

    async def test_empty_state(self):
        guild = FakeGuild()
        cog, bot = self.cog(guild)
        ix = self._admin_ix(guild, bot)
        await invites.Invites.list_pending.callback(cog, ix)
        self.assertIn("No pending invites", ix.response.sent[0][0])
        self.assertTrue(ix.response.sent[0][1])  # ephemeral
        self.assertFalse(ix.response.deferred)
        self.assertEqual(ix.followup.sent, [])
        # Everyone invited has verified -> still the empty state.
        await self._join(301)
        await self.verify(301)
        ix = self._admin_ix(guild, bot)
        await invites.Invites.list_pending.callback(cog, ix)
        self.assertIn("No pending invites", ix.response.sent[0][0])

    async def test_non_admin_refused(self):
        guild = FakeGuild()
        cog, bot = self.cog(guild)
        await self._join(301)
        ix = FakeInteraction(FakeMember(9, guild, "Rando"), guild, bot)
        await invites.Invites.list_pending.callback(cog, ix)
        self.assertIn("⛔", ix.response.sent[0][0])
        self.assertFalse(ix.response.deferred)
        self.assertEqual(ix.followup.sent, [])

    async def test_long_list_is_chunked(self):
        guild = FakeGuild()
        cog, bot = self.cog(guild)
        base = 1000000000000000000
        for i in range(40):
            await self._join(base + i, inviter_id=base + 900,
                             inviter_name="Alice")
        ix = self._admin_ix(guild, bot)
        await invites.Invites.list_pending.callback(cog, ix)
        self.assertTrue(ix.response.deferred)
        self.assertGreaterEqual(len(ix.followup.sent), 2)
        seen = []
        for text, ephemeral in ix.followup.sent:
            self.assertTrue(ephemeral)
            self.assertLessEqual(len(text), 2000)
            for line in text.split("\n"):
                # No line is ever split across chunks.
                self.assertTrue(
                    line.startswith("**Pending invites")
                    or line.startswith("• <@"), line)
                if line.startswith("• "):
                    seen.append(line)
        self.assertEqual(len(seen), 40)
        for i in range(40):
            self.assertIn(f"<@{base + i}>", "\n".join(seen))


class TestBoardAndCommands(InviteCase):
    async def _board(self, guild, bot):
        channel = FakeChannel(10)
        guild._channels[10] = channel
        msg = await channel.send("old")
        await db.set_invite_board(self.db_path, GGA, 10, msg.id)
        return channel, msg

    def _admin_ix(self, guild, bot, channel=None):
        admin = FakeMember(1, guild, "Cayden", manage_guild=True)
        return FakeInteraction(admin, guild, bot, channel)

    async def test_board_ordering_ties_names_and_empty(self):
        self.assertIn("everyone starts at zero",
                      invites.render_invite_leaderboard([]))
        # Bob 2; Alice and Zed 1 each (name breaks the tie). Alice has a
        # gate profile, so her Golf+ name wins over the stored name.
        for mid, inv, name in ((301, 222, "Bob"), (302, 222, "Bob"),
                               (303, 111, "alice_discord"),
                               (304, 333, "Zed")):
            await db.record_invite_join(self.db_path, GGA, mid,
                                        inviter_id=inv, inviter_name=name,
                                        invite_code="x")
            await self.verify(mid, username=f"Golfer{mid}")
        await self.verify(111, username="AliceGolf")
        rows = await db.invite_leaderboard(self.db_path, GGA)
        self.assertEqual([r["display_name"] for r in rows],
                         ["Bob", "AliceGolf", "Zed"])
        text = invites.render_invite_leaderboard(rows)
        self.assertIn("1. **Bob** — 2 verified · 0 pending", text)
        self.assertIn("4 verified members invited in total", text)
        self.assertNotIn("<@", text)  # names, never pings

    async def test_admin_correction_removal_sticks_and_edits_in_place(self):
        guild = FakeGuild(invite_list=[FakeInvite("a", self.alice, uses=0),
                                       FakeInvite("b", self.bob, uses=0)])
        cog, bot = self.cog(guild)
        cog._baselined = await cog.baseline(guild)
        channel, msg = await self._board(guild, bot)
        await cog.handle_join(FakeMember(333, guild, "New"))  # unknown
        await self.verify(333, heard="Bob from Golf+")
        member = FakeMember(333, guild, "New")
        bob = FakeMember(222, guild, "Bob")

        ix = self._admin_ix(guild, bot)
        await invites.Invites.invite_credit.callback(
            cog, ix, member=member, inviter=bob)
        self.assertIn('Gate "heard from": "Bob from Golf+"',
                      ix.followup.sent[0][0])
        self.assertEqual(len(msg.edited), 1)  # same message, edited
        self.assertIn("**Bob** — 1 verified · 0 pending", msg.content)
        self.assertEqual(len(channel.sent), 1)  # nothing re-posted

        ix = self._admin_ix(guild, bot)
        await invites.Invites.invite_uncredit.callback(
            cog, ix, member=member)
        self.assertEqual(len(msg.edited), 2)
        self.assertIn("No invites yet", msg.content)
        # Rejoin on Alice's link: removal sticks.
        guild.invite_list[0].uses = 1
        self.assertIsNone(await cog.handle_join(FakeMember(333, guild)))
        row = await db.get_invite_attribution(self.db_path, GGA, 333)
        self.assertEqual((row["inviter_id"], row["source"]),
                         (None, "admin_removed"))
        self.assertEqual(await db.invite_leaderboard(self.db_path, GGA), [])

    async def test_correction_for_untracked_member_and_guards(self):
        guild = FakeGuild()
        cog, bot = self.cog(guild)
        member = FakeMember(333, guild, "Old")
        await self.verify(333)
        ix = self._admin_ix(guild, bot)
        await invites.Invites.invite_credit.callback(
            cog, ix, member=member, inviter=FakeMember(111, guild, "Alice"))
        self.assertEqual((await db.invite_leaderboard(
            self.db_path, GGA))[0]["inviter_id"], "111")
        # Self-credit, bots, and non-admins are refused.
        ix = self._admin_ix(guild, bot)
        await invites.Invites.invite_credit.callback(
            cog, ix, member=member, inviter=member)
        self.assertIn("Nobody invites themselves", ix.response.sent[0][0])
        ix = FakeInteraction(FakeMember(9, guild, "Rando"), guild, bot)
        await invites.Invites.invite_uncredit.callback(cog, ix, member=member)
        self.assertIn("⛔", ix.response.sent[0][0])
        self.assertIsNotNone((await db.get_invite_attribution(
            self.db_path, GGA, 333))["inviter_id"])

    async def test_status_command_shows_credit_and_heard_from(self):
        guild = FakeGuild()
        cog, bot = self.cog(guild)
        cog._baselined = await cog.baseline(guild)
        await db.record_invite_join(self.db_path, GGA, 333, inviter_id=111,
                                    inviter_name="Alice", invite_code="abc")
        await self.verify(333, heard="a friend")
        ix = self._admin_ix(guild, bot)
        await invites.Invites.invite_status.callback(
            cog, ix, member=FakeMember(333, guild, "New"))
        text = ix.response.sent[0][0]
        self.assertIn("ACTIVE", text)
        self.assertIn("credited to **Alice**", text)
        self.assertIn('"a friend"', text)

    async def test_post_replaces_old_board_and_deleted_message_reposts(self):
        guild = FakeGuild()
        cog, bot = self.cog(guild)
        cog._baselined = await cog.baseline(guild)
        old_channel, old_msg = await self._board(guild, bot)
        new_channel = FakeChannel(20)
        guild._channels[20] = new_channel
        ix = self._admin_ix(guild, bot, channel=new_channel)
        await invites.Invites.post_invite_leaderboard.callback(cog, ix)
        self.assertTrue(old_msg.deleted)
        row = await db.get_invite_board(self.db_path, GGA)
        self.assertEqual(row["channel_id"], "20")
        # Deleted message -> re-posted in the same channel on refresh.
        new_channel.messages.clear()
        status = await invites.refresh_invite_board(bot, guild)
        self.assertIn("re-posted", status)
        # Deleted channel -> location cleared.
        guild._channels.clear()
        status = await invites.refresh_invite_board(bot, guild)
        self.assertIn("/post-invite-leaderboard again", status)
        self.assertIsNone(await db.get_invite_board(self.db_path, GGA))

    async def test_gate_verification_edits_board_in_place(self):
        guild = FakeGuild(invite_list=[FakeInvite("a", self.alice, uses=0)])
        cog, bot = self.cog(guild)
        cog._baselined = await cog.baseline(guild)
        channel, msg = await self._board(guild, bot)
        guild.invite_list[0].uses = 1
        member = FakeMember(333, guild, "New")
        await cog.handle_join(member)
        self.assertEqual(msg.edited, [])  # join alone changes nothing

        async def _verify(session, name):
            return golfplus.Verification(
                status=golfplus.OK,
                user={"userId": 4242, "username": "NewGolfer",
                      "discriminator": "1"},
                handicap=10.0)

        async def _stats(session, user_id):
            return None

        ix = FakeInteraction(member, guild, bot)
        with patch.object(golfplus, "verify_username",
                          side_effect=_verify), \
                patch.object(golfplus, "fetch_pro_stats",
                             side_effect=_stats):
            await gate.handle_verification(
                ix, "NewGolfer", "New", "Alice", "30", "America/Denver")
        self.assertIn("Verified as **NewGolfer**", ix.followup.sent[0][0])
        self.assertEqual(len(msg.edited), 1)  # prompt, in place
        self.assertIn("**Alice** — 1 verified · 0 pending", msg.content)
        self.assertEqual(len(channel.sent), 1)


class TestCommandSurface(unittest.IsolatedAsyncioTestCase):
    async def test_gga_scoped_and_descriptions_fit(self):
        bot = commands.Bot(command_prefix="!",
                           intents=discord.Intents.default())
        try:
            await bot.add_cog(invites.Invites(bot))
            gga = {c.name: c for c in bot.tree.get_commands(
                guild=discord.Object(id=GGA))}
            self.assertEqual(set(gga), {"post-invite-leaderboard",
                                        "invite-credit", "invite-uncredit",
                                        "invite-status", "list-pending"})
            self.assertEqual(bot.tree.get_commands(), [])  # never global
            bot.tree.copy_global_to(
                guild=discord.Object(id=int(gc.ALPENGLOW_GUILD_ID)))
            self.assertEqual(bot.tree.get_commands(
                guild=discord.Object(id=int(gc.ALPENGLOW_GUILD_ID))), [])
            for cmd in gga.values():
                self.assertLessEqual(len(cmd.description or ""), 100,
                                     cmd.name)
                for param in cmd.parameters:
                    self.assertLessEqual(len(param.description or ""), 100,
                                         f"{cmd.name}.{param.name}")
        finally:
            cog = bot.get_cog("Invites")
            if cog is not None:
                await bot.remove_cog("Invites")
            await bot.close()


def _load_bot_module():
    path = os.path.join(os.path.dirname(__file__), "..", "bot.py")
    spec = importlib.util.spec_from_file_location("alpenglow_bot", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestIntentFallback(unittest.IsolatedAsyncioTestCase):
    async def test_privileged_intents_required_falls_back(self):
        mod = _load_bot_module()
        attempts = []
        unloaded = []

        class FakeStartBot:
            def __init__(self, intents):
                self.intents = intents
                self.extensions = {"src.cogs.gate": None,
                                   "src.cogs.squabbit_sync": None}

            async def unload_extension(self, name):
                unloaded.append(name)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def start(self, token):
                attempts.append(self.intents)
                if self.intents.members:
                    # Exactly what discord.py 2.7.1 raises on close 4014.
                    raise discord.PrivilegedIntentsRequired(None)

        await mod.start_bot("token", bot_factory=FakeStartBot)
        self.assertEqual([i.members for i in attempts], [True, False])
        # The failed bot's cog loops are stopped, not left running
        # alongside the fallback bot's.
        self.assertEqual(sorted(unloaded),
                         ["src.cogs.gate", "src.cogs.squabbit_sync"])
        # The fallback is plain defaults: invites/guilds on, nothing
        # privileged requested.
        self.assertTrue(attempts[1].invites and attempts[1].guilds)
        self.assertFalse(attempts[1].presences)
        self.assertFalse(attempts[1].message_content)

    async def test_enabled_intent_starts_once_and_cog_is_loaded(self):
        mod = _load_bot_module()
        attempts = []

        class FakeStartBot:
            def __init__(self, intents):
                self.intents = intents

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def start(self, token):
                attempts.append(self.intents)

        await mod.start_bot("token", bot_factory=FakeStartBot)
        self.assertEqual([i.members for i in attempts], [True])
        self.assertIn("src.cogs.invites", mod.COGS)


if __name__ == "__main__":
    unittest.main()
