"""Tests for the gate cog (src/cogs/gate.py): verification flow (which
grants NO roles since 2026-12-22 — admins assign league roles manually),
and the gate profile DB helpers.

Run with:  .venv/bin/python -m unittest discover -s tests
"""
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import discord

from src import cards, db, gate_config as gc, golfplus
from src.cogs import gate, invites


class FakeRole:
    def __init__(self, name):
        self.name = name


class FakePermissions:
    def __init__(self, manage_guild=False):
        self.manage_guild = manage_guild


class FakeMember:
    def __init__(self, id, roles=None, forbid_add=False, manage_guild=False):
        self.id = id
        self.display_name = f"Member{id}"
        self.roles = list(roles or [])
        self.guild_permissions = FakePermissions(manage_guild)
        self.added = []
        self._forbid_add = forbid_add

    async def add_roles(self, role):
        if self._forbid_add:
            resp = Mock()
            resp.status = 403
            resp.reason = "Forbidden"
            raise discord.Forbidden(resp, {})
        self.roles.append(role)
        self.added.append(role.name)


class FakeGuild:
    def __init__(self, roles=None, forbid_create=False, id=None):
        # Default is the Alpenglow guild; pass id=int(gc.GGA_GUILD_ID)
        # for GGA (the cog resolves config from the guild id).
        self.id = id if id is not None else int(gc.ALPENGLOW_GUILD_ID)
        self.roles = list(roles or [])
        self._forbid_create = forbid_create
        self.created = []

    async def create_role(self, name, permissions=None, reason=None):
        if self._forbid_create:
            resp = Mock()
            resp.status = 403
            resp.reason = "Forbidden"
            raise discord.Forbidden(resp, {})
        role = FakeRole(name)
        self.roles.append(role)
        self.created.append(name)
        return role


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


class FakeClient:
    def __init__(self, db_path):
        self.db_path = db_path


class FakeInteraction:
    def __init__(self, member, guild, db_path):
        self.user = member
        self.guild = guild
        self.response = FakeResponse()
        self.followup = FakeFollowup()
        self.client = FakeClient(db_path)


def ok_verification(username="Alumec", handicap=-5.9):
    return golfplus.Verification(
        status=golfplus.OK,
        user={"userId": 1341525, "username": username,
              "discriminator": "8204"},
        handicap=handicap,
    )


class TestParseAge(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(gate.parse_age("34"), 34)
        self.assertEqual(gate.parse_age(" 13 "), 13)
        self.assertEqual(gate.parse_age("100"), 100)

    def test_invalid(self):
        for bad in ("thirty", "9", "101", "3.5", "", None, "  "):
            self.assertIsNone(gate.parse_age(bad), bad)


class TestStatusMessages(unittest.TestCase):
    def test_not_found(self):
        msg = gate.status_message(golfplus.NOT_FOUND, "Nobody")
        self.assertIn("No Golf+ player named **Nobody**", msg)

    def test_ambiguous(self):
        msg = gate.status_message(golfplus.AMBIGUOUS, "Alumec")
        self.assertIn("More than one Golf+ player", msg)

    def test_unavailable(self):
        msg = gate.status_message(golfplus.UNAVAILABLE, "Alumec")
        self.assertIn("Golf+ didn't answer", msg)


class TestSuccessMessage(unittest.TestCase):
    def test_full(self):
        msg = gate.success_message(
            "Alumec", -5.9, tours=["protour", "ggaccessible"])
        self.assertIn("Verified as **Alumec**", msg)
        self.assertIn("+5.9", msg)
        self.assertIn("your handicap places you in: ProTour, GGAccessible",
                      msg)
        # No roles are promised or handed out (Cayden, 2026-12-22).
        self.assertIn("An admin will assign your league roles.", msg)
        self.assertNotIn("Your roles:", msg)
        self.assertNotIn("couldn't hand out", msg)

    def test_accessible_only_placement(self):
        msg = gate.success_message("Alumec", 10.0, tours=["ggaccessible"])
        self.assertIn("your handicap places you in: GGAccessible", msg)

    def test_timezone_note_appended(self):
        note = "⚠️ I couldn't match the timezone you typed"
        msg = gate.success_message("Alumec", -5.9, tz_note=note,
                                   tours=["protour", "ggaccessible"])
        self.assertIn(note, msg)
        self.assertIn("your handicap places you in: ProTour", msg)

    def test_gga_labels(self):
        msg = gate.success_message("Alumec", -5.9,
                                   tours=["protour", "ggaccessible"],
                                   config=gc.GGA_CONFIG)
        self.assertIn("your handicap places you in: Pro, GGAccessible", msg)
        self.assertIn("Welcome to Golf Geeks Association!", msg)
        self.assertNotIn("ProTour", msg)


class TestHandleVerification(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        await db.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    def _interaction(self, member=None, guild=None):
        return FakeInteraction(member or FakeMember(636300639814549513),
                               guild or FakeGuild(), self.db_path)

    async def test_happy_path_saves_profile_and_grants_no_roles(self):
        ix = self._interaction()

        async def _verify(session, name):
            return ok_verification()

        with patch.object(golfplus, "verify_username",
                          side_effect=_verify):
            await gate.handle_verification(
                ix, "Alumec", "Cayden", "A friend", "34")
        self.assertTrue(ix.response.deferred)
        self.assertEqual(len(ix.followup.sent), 1)
        content, ephemeral = ix.followup.sent[0]
        self.assertIn("Verified as **Alumec**", content)
        self.assertIn("+5.9", content)
        self.assertIn("your handicap places you in: ProTour, GGAccessible",
                      content)
        self.assertIn("An admin will assign your league roles.", content)
        self.assertTrue(ephemeral)
        profile = await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "636300639814549513")
        self.assertIsNotNone(profile)
        self.assertEqual(profile["golf_username"], "Alumec")
        self.assertEqual(profile["golf_user_id"], 1341525)
        self.assertEqual(profile["pro_handicap"], -5.9)
        # -5.9 is a plus handicap, better than 5: both tours.
        self.assertEqual(profile["tours"], ["protour", "ggaccessible"])
        self.assertEqual(profile["first_name"], "Cayden")
        self.assertEqual(profile["heard_from"], "A friend")
        self.assertEqual(profile["age"], 34)
        # Form v4 (Cayden, 2027-01-01): the form asks no timezone, so
        # a fresh signup stores none — on the profile or the player.
        self.assertIsNone(profile["timezone"])
        player = await db.get_player(self.db_path, "636300639814549513")
        self.assertEqual(player["golfplus_handle"], "Alumec")
        self.assertIsNone(player["timezone"])
        # No roles granted and none created (Cayden, 2026-12-22).
        self.assertEqual(ix.user.roles, [])
        self.assertEqual(ix.user.added, [])
        self.assertEqual(ix.guild.created, [])

    async def test_high_handicap_gets_accessible_only(self):
        ix = self._interaction()

        async def _verify(session, name):
            return ok_verification(handicap=10.0)

        with patch.object(golfplus, "verify_username",
                          side_effect=_verify):
            await gate.handle_verification(
                ix, "Alumec", "Cayden", "Discord", "41")
        profile = await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "636300639814549513")
        self.assertEqual(profile["tours"], ["ggaccessible"])
        self.assertEqual(ix.user.roles, [])

    async def test_mint_pulls_full_stats(self):
        # Full Golf+ stats at mint (Cayden, 2026-12-09): HASKE23's
        # card minted partial because the gate skipped the Golf+ call.
        ix = self._interaction()
        full = cards.parse_pro_stats({
            "handicap": -5.9, "strokesGained": 8.26,
            "strokesGainedOffTheTee": 0.4,
            "strokesGainedApproachTheGreen": 2.69,
            "strokesGainedAroundTheGreen": 0.29,
            "strokesGainedPutting": 4.89, "bestRoundScore": 57,
            "bestRoundCourse": "wolf creek",
            "numBirdies": 3496, "numEagles": 280,
            "numAlbatrosses": 3, "numCondors": 0, "numHoleInOnes": 6,
            "numFairwaysHit": 4843, "numHolesWithFairwaysPlayed": 12824,
            "numGreensInRegulation": 9994, "numHolesPlayed": 17066,
        })

        async def _verify(session, name):
            return ok_verification()

        async def _stats(session, user_id):
            return full

        with patch.object(golfplus, "verify_username",
                          side_effect=_verify), \
                patch.object(golfplus, "fetch_pro_stats",
                             side_effect=_stats):
            await gate.handle_verification(
                ix, "Alumec", "Cayden", "A friend", "34")
        card = await db.get_player_card(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "636300639814549513")
        self.assertIsNotNone(card)
        self.assertFalse(card["stats"]["partial"])
        self.assertEqual(card["stats"]["strokes_gained"], 8.26)
        self.assertEqual(card["stats"]["best_round"],
                         {"score": 57, "course": "Wolf Creek"})

    async def test_mint_partial_when_golfplus_unreachable(self):
        # Minting must never fail verification: when the full-stats
        # fetch fails, the card still mints with the handicap only.
        ix = self._interaction()

        async def _verify(session, name):
            return ok_verification()

        async def _stats(session, user_id):
            return None

        with patch.object(golfplus, "verify_username",
                          side_effect=_verify), \
                patch.object(golfplus, "fetch_pro_stats",
                             side_effect=_stats):
            await gate.handle_verification(
                ix, "Alumec", "Cayden", "A friend", "34")
        card = await db.get_player_card(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "636300639814549513")
        self.assertIsNotNone(card)
        self.assertTrue(card["stats"]["partial"])
        self.assertEqual(card["stats"]["pro_handicap_display"], "+5.9")

    async def test_gate_stores_golfplus_avatar_as_likeness(self):
        # Automatic first generation (Cayden, 2026-12-09): the gate
        # downloads the player's Golf+ avatar and stores it as the
        # likeness (source 'golfplus') at verification. No
        # generation trigger from the bot -- the portrait waits in
        # the crew queue.
        ix = self._interaction(member=FakeMember("123"))
        avatar = bytes.fromhex(
            "89504e470d0a1a0a0000000d494844520000000100000001080200"
            "0000907753de0000000c4944415478da6360000000020001e221"
            "bc330000000049454e44ae426082")

        async def _verify(session, name):
            return ok_verification()

        async def _stats(session, user_id):
            return None

        async def _url(session, name):
            return "https://example.invalid/avatar.png"

        async def _dl(session, url):
            return (avatar, "image/png")

        with patch.object(golfplus, "verify_username",
                          side_effect=_verify), \
                patch.object(golfplus, "fetch_pro_stats",
                             side_effect=_stats), \
                patch.object(golfplus, "fetch_profile_image_url",
                             side_effect=_url), \
                patch.object(golfplus, "download_profile_image",
                             side_effect=_dl):
            await gate.handle_verification(
                ix, "Alumec", "Cayden", "A friend", "34")
        photo = await db.get_card_photo(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "123")
        self.assertIsNotNone(photo)
        self.assertEqual(photo["source"], "golfplus")
        self.assertEqual(photo["photo"], avatar)
        self.assertEqual(photo["content_type"], "image/png")
        self.assertEqual(
            await db.get_portrait_status(
                self.db_path, gc.ALPENGLOW_GUILD_ID, "123"),
            "pending")

    async def test_gate_skips_avatar_when_likeness_already_on_file(
            self):
        # A photo the player uploaded wins: the Golf+ avatar never
        # overwrites it.
        await db.save_card_photo(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "123",
            b"uploaded-bytes", "image/png", source="upload")
        ix = self._interaction(member=FakeMember("123"))

        async def _verify(session, name):
            return ok_verification()

        async def _stats(session, user_id):
            return None

        async def _url(session, name):
            return "https://example.invalid/avatar.png"

        async def _dl(session, url):
            return (b"avatar-bytes", "image/png")

        with patch.object(golfplus, "verify_username",
                          side_effect=_verify), \
                patch.object(golfplus, "fetch_pro_stats",
                             side_effect=_stats), \
                patch.object(golfplus, "fetch_profile_image_url",
                             side_effect=_url), \
                patch.object(golfplus, "download_profile_image",
                             side_effect=_dl):
            await gate.handle_verification(
                ix, "Alumec", "Cayden", "A friend", "34")
        photo = await db.get_card_photo(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "123")
        self.assertEqual(photo["source"], "upload")
        self.assertEqual(photo["photo"], b"uploaded-bytes")

    async def test_gate_skips_avatar_for_placed_player(self):
        # A placed portrait (patched-in test id; AVATAR_PORTRAITS
        # is empty since Josh was un-placed, 2026-12-10): no
        # likeness is ever stored for them at verification.
        with patch.object(cards, "AVATAR_PORTRAITS",
                          frozenset({"777"})):
            ix = self._interaction(member=FakeMember("777"))

            async def _verify(session, name):
                return ok_verification()

            async def _stats(session, user_id):
                return None

            async def _url(session, name):
                return "https://example.invalid/avatar.png"

            async def _dl(session, url):
                return (b"avatar-bytes", "image/png")

            with patch.object(golfplus, "verify_username",
                              side_effect=_verify), \
                    patch.object(golfplus, "fetch_pro_stats",
                                 side_effect=_stats), \
                    patch.object(golfplus, "fetch_profile_image_url",
                                 side_effect=_url), \
                    patch.object(golfplus, "download_profile_image",
                                 side_effect=_dl):
                await gate.handle_verification(
                    ix, "Placed", "Cayden", "A friend", "34")
        self.assertIsNone(await db.get_card_photo(
            self.db_path, gc.ALPENGLOW_GUILD_ID,
            "777"))

    async def test_gate_verification_succeeds_when_golfplus_avatar_unreachable(
            self):
        # The avatar download is best-effort: a Golf+ outage never
        # fails a verification (no likeness stored, card still
        # mints).
        ix = self._interaction(member=FakeMember("123"))

        async def _verify(session, name):
            return ok_verification()

        async def _stats(session, user_id):
            return None

        async def _url(session, name):
            raise RuntimeError("golfplus down")

        async def _dl(session, url):
            raise RuntimeError("golfplus down")

        with patch.object(golfplus, "verify_username",
                          side_effect=_verify), \
                patch.object(golfplus, "fetch_pro_stats",
                             side_effect=_stats), \
                patch.object(golfplus, "fetch_profile_image_url",
                             side_effect=_url), \
                patch.object(golfplus, "download_profile_image",
                             side_effect=_dl):
            await gate.handle_verification(
                ix, "Alumec", "Cayden", "A friend", "34")
        self.assertEqual(len(ix.followup.sent), 1)
        self.assertIn("Verified as **Alumec**", ix.followup.sent[0][0])
        self.assertIsNone(await db.get_card_photo(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "123"))
        card = await db.get_player_card(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "123")
        self.assertIsNotNone(card)

    async def test_signup_stores_no_timezone(self):
        # Form v4 (Cayden, 2027-01-01): the timezone question is gone,
        # so a signup completes with no timezone anywhere — the gate
        # profile's stays NULL and the player row's is never written
        # (it reads back as "never set"; readers fall back to the
        # default zone, and /set_timezone remains the member's own
        # way to set one).
        ix = self._interaction()

        async def _verify(session, name):
            return ok_verification()

        with patch.object(golfplus, "verify_username",
                          side_effect=_verify):
            await gate.handle_verification(
                ix, "Alumec", "Cayden", "YouTube", "28")
        profile = await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "636300639814549513")
        self.assertIsNone(profile["timezone"])
        player = await db.get_player(self.db_path, "636300639814549513")
        self.assertIsNone(player["timezone"])
        self.assertIsNone(await db.get_timezone(
            self.db_path, "636300639814549513"))
        content, _ = ix.followup.sent[0]
        self.assertIn("Verified as **Alumec**", content)

    async def test_reverify_preserves_stored_timezones(self):
        # A member who signed up under v3 has a timezone on file (gate
        # profile AND player row). Re-running setup under v4 must not
        # wipe either: the form collects none, so the stored values
        # are carried through untouched.
        await db.save_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "636300639814549513",
            "Alumec", 1341525, 10.0, ["ggaccessible"],
            heard_from="Discord", age=34, timezone="America/Chicago",
            first_name="Cayden")
        await db.upsert_player(self.db_path, "636300639814549513",
                               "Alumec")
        await db.set_timezone(self.db_path, "636300639814549513",
                              "America/Chicago")
        ix = self._interaction()

        async def _verify(session, name):
            return ok_verification()

        with patch.object(golfplus, "verify_username",
                          side_effect=_verify):
            await gate.handle_verification(
                ix, "Alumec", "Cayden", "YouTube", "28")
        profile = await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "636300639814549513")
        self.assertEqual(profile["timezone"], "America/Chicago")
        # The rest of the re-verify still updated as usual.
        self.assertEqual(profile["tours"], ["protour", "ggaccessible"])
        player = await db.get_player(self.db_path, "636300639814549513")
        self.assertEqual(player["timezone"], "America/Chicago")

    async def test_empty_first_name_rejected_before_verify(self):
        ix = self._interaction()
        with patch.object(golfplus, "verify_username") as mock_verify:
            await gate.handle_verification(
                ix, "Alumec", "   ", "A friend", "34")
            mock_verify.assert_not_called()
        self.assertIn("first name", ix.response.sent[0][0])
        self.assertIsNone(await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "636300639814549513"))

    async def test_not_found_saves_nothing(self):
        ix = self._interaction()
        async def _verify(session, name):
            return golfplus.Verification(status=golfplus.NOT_FOUND)
        with patch.object(golfplus, "verify_username",
                          side_effect=_verify):
            await gate.handle_verification(
                ix, "Nobody", "Cayden", "A friend", "34")
        content, _ = ix.followup.sent[0]
        self.assertIn("No Golf+ player named **Nobody**", content)
        self.assertIsNone(await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "636300639814549513"))
        self.assertEqual(ix.user.roles, [])

    async def test_unavailable_saves_nothing(self):
        ix = self._interaction()
        async def _verify(session, name):
            return golfplus.Verification(status=golfplus.UNAVAILABLE)
        with patch.object(golfplus, "verify_username",
                          side_effect=_verify):
            await gate.handle_verification(
                ix, "Alumec", "Cayden", "A friend", "34")
        self.assertIn("Golf+ didn't answer", ix.followup.sent[0][0])
        self.assertIsNone(await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "636300639814549513"))

    async def test_ambiguous(self):
        ix = self._interaction()
        async def _verify(session, name):
            return golfplus.Verification(status=golfplus.AMBIGUOUS)
        with patch.object(golfplus, "verify_username",
                          side_effect=_verify):
            await gate.handle_verification(
                ix, "Alumec", "Cayden", "A friend", "34")
        self.assertIn("More than one Golf+ player", ix.followup.sent[0][0])

    async def test_bad_username_rejected_before_verify(self):
        ix = self._interaction()
        with patch.object(golfplus, "verify_username") as mock_verify:
            await gate.handle_verification(
                ix, "   ", "Cayden", "A friend", "34")
            mock_verify.assert_not_called()
        self.assertEqual(len(ix.response.sent), 1)
        self.assertIn("doesn't look like a Golf+ username",
                      ix.response.sent[0][0])
        self.assertFalse(ix.response.deferred)

    async def test_bad_age_rejected_before_verify(self):
        ix = self._interaction()
        for bad_age in ("thirty", "9", "101", "3.5"):
            with patch.object(golfplus, "verify_username") as mock_verify:
                await gate.handle_verification(
                    ix, "Alumec", "Cayden", "A friend", bad_age)
                mock_verify.assert_not_called()
            self.assertIn("Age needs to be a whole number",
                          ix.response.sent[-1][0])
        self.assertIsNone(await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "636300639814549513"))

    async def test_empty_heard_from_rejected_before_verify(self):
        ix = self._interaction()
        with patch.object(golfplus, "verify_username") as mock_verify:
            await gate.handle_verification(
                ix, "Alumec", "Cayden", "   ", "34")
            mock_verify.assert_not_called()
        self.assertIn("where you heard about us", ix.response.sent[0][0])

    async def test_mint_failure_does_not_break_verification(self):
        # Trading cards (Cayden, 2026-12-09): the mint runs best-effort
        # after verification — a mint failure must never fail the verify.
        ix = self._interaction()

        async def _verify(session, name):
            return ok_verification()

        async def _boom(*args, **kwargs):
            raise RuntimeError("mint exploded")

        with patch.object(golfplus, "verify_username",
                          side_effect=_verify), \
                patch.object(db, "mint_player_card",
                             side_effect=_boom):
            await gate.handle_verification(
                ix, "Alumec", "Cayden", "A friend", "34")
        self.assertEqual(len(ix.followup.sent), 1)
        content, _ = ix.followup.sent[0]
        self.assertIn("Verified as **Alumec**", content)
        profile = await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "636300639814549513")
        self.assertIsNotNone(profile)

    async def test_happy_path_mints_card(self):
        # Trading cards (Cayden, 2026-12-09): a successful verification
        # mints the member's S1 card (partial stats — handicap only).
        ix = self._interaction()

        async def _verify(session, name):
            return ok_verification()

        with patch.object(golfplus, "verify_username",
                          side_effect=_verify):
            await gate.handle_verification(
                ix, "Alumec", "Cayden", "A friend", "34")
        card = await db.get_player_card(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "636300639814549513")
        self.assertIsNotNone(card)
        self.assertEqual(card["serial"], "GGA-S1-0001")
        self.assertEqual(card["rarity"], "common")
        self.assertEqual(card["golfplus_username"], "Alumec")
        self.assertTrue(cards.is_partial(card["stats"]))
        self.assertEqual(card["stats"]["pro_handicap_display"], "+5.9")

    async def test_reverify_updates_placement_grants_no_roles(self):
        teams = FakeRole("Teams")
        accessible = FakeRole("Accessible")
        guild = FakeGuild([teams, accessible])
        member = FakeMember(636300639814549513, roles=[teams, accessible])
        ix = self._interaction(member=member, guild=guild)
        # First verified with a bad handicap: Accessible only.
        await db.save_gate_profile(self.db_path, gc.ALPENGLOW_GUILD_ID, "636300639814549513",
                                   "Alumec", 1341525, 10.0, ["ggaccessible"])
        async def _verify(session, name):
            return ok_verification()
        with patch.object(golfplus, "verify_username",
                          side_effect=_verify):
            await gate.handle_verification(
                ix, "Alumec", "Cayden", "A friend", "34")
        profile = await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "636300639814549513")
        # Placement on the profile updates to both tours…
        self.assertEqual(profile["tours"], ["protour", "ggaccessible"])
        # …but no role is granted or created: the member keeps exactly
        # the roles they already had (Cayden, 2026-12-22).
        self.assertEqual(sorted(r.name for r in member.roles),
                         ["Accessible", "Teams"])
        self.assertEqual(member.added, [])
        self.assertEqual(guild.created, [])
        content, _ = ix.followup.sent[0]
        self.assertIn("your handicap places you in: ProTour, GGAccessible",
                      content)

    async def test_verification_never_touches_roles(self):
        # Even a member whose add_roles would fail verifies cleanly:
        # verification makes no role call at all anymore.
        guild = FakeGuild([FakeRole("ProTour"), FakeRole("Teams")])
        member = FakeMember(636300639814549513, forbid_add=True)
        ix = self._interaction(member=member, guild=guild)
        async def _verify(session, name):
            return ok_verification()
        with patch.object(golfplus, "verify_username",
                          side_effect=_verify):
            await gate.handle_verification(
                ix, "Alumec", "Cayden", "A friend", "34")
        content, _ = ix.followup.sent[0]
        self.assertIn("Verified as **Alumec**", content)
        self.assertNotIn("couldn't hand out", content)
        self.assertEqual(member.roles, [])
        self.assertEqual(member.added, [])
        self.assertIsNotNone(await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "636300639814549513"))


class TestGateModalPayload(unittest.IsolatedAsyncioTestCase):
    """Regression test (2026-12-02): the first GateModal sent its fields
    in bare ActionRows and Discord rejected it, so the button timed out
    with "The application didn't respond in time". Discord's current
    modal rules require selects AND text inputs to sit inside a Label."""

    def test_modal_fields_are_label_wrapped(self):
        payload = gate.GateModal().to_dict()
        self.assertTrue(payload["components"])
        for row in payload["components"]:
            # No bare ActionRows in a modal — every field is a Label.
            self.assertEqual(row["type"], 18, row)
        # Form v4: four text inputs, no select — username, first
        # name, heard-from, age. (The timezone question was dropped
        # entirely, Cayden 2027-01-01.)
        inner = [row["component"]["type"] for row in payload["components"]]
        self.assertEqual(inner, [4, 4, 4, 4])
        labels = [row["label"] for row in payload["components"]]
        self.assertEqual(labels, ["Golf+ username", "First name",
                                  "Where did you hear about us",
                                  "What's your age"])
        # Every field is required.
        for row in payload["components"]:
            self.assertTrue(row["component"]["required"], row)

    def test_modal_prefills_first_name(self):
        # Re-running setup: the first name on file comes prefilled so
        # the member edits it instead of retyping (form v3). A stored
        # timezone no longer maps to any field (form v4) — the modal
        # simply has no timezone input.
        modal = gate.GateModal({"first_name": "Cayden",
                                "timezone": "America/Denver"})
        self.assertEqual(modal.first_name.default, "Cayden")
        self.assertFalse(hasattr(modal, "timezone"))
        payload = modal.to_dict()
        self.assertEqual(payload["components"][1]["component"]["value"],
                         "Cayden")
        # A fresh signup (no saved profile) starts blank.
        fresh = gate.GateModal()
        self.assertIsNone(fresh.first_name.default)
        self.assertFalse(hasattr(fresh, "timezone"))

    def test_heard_from_placeholder_shows_current_examples(self):
        # Cayden (2027-01-01): the examples read "a friend(name),
        # Golf+ discord, Socials" — replacing "A friend, Discord,
        # YouTube". Free text: the placeholder is a prompt, stored
        # answers are whatever the member types.
        payload = gate.GateModal().to_dict()
        heard = payload["components"][2]["component"]
        self.assertEqual(
            heard["placeholder"],
            "a friend(name), Golf+ discord, Socials…")

    async def test_button_callback_sends_label_modal(self):
        class FakeResponse:
            def __init__(self):
                self.modals = []

            async def send_modal(self, modal):
                self.modals.append(modal)

        class FakeInteraction:
            def __init__(self):
                self.response = FakeResponse()

        ix = FakeInteraction()
        await gate.GateButton().callback(ix)
        self.assertEqual(len(ix.response.modals), 1)
        modal = ix.response.modals[0]
        self.assertTrue(all(c["type"] == 18
                            for c in modal.to_dict()["components"]))

    async def test_button_callback_prefills_saved_profile(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db_path = os.path.join(tmp.name, "test.db")
        await db.init_db(db_path)
        await db.save_gate_profile(
            db_path, gc.ALPENGLOW_GUILD_ID, "111", "Alumec", 1341525,
            -5.9, ["protour"], first_name="Cayden",
            timezone="America/Chicago")

        class FakeResponse:
            def __init__(self):
                self.modals = []

            async def send_modal(self, modal):
                self.modals.append(modal)

        member = FakeMember(111)
        guild = FakeGuild()
        ix = FakeInteraction(member, guild, db_path)
        ix.response = FakeResponse()
        await gate.GateButton().callback(ix)
        self.assertEqual(len(ix.response.modals), 1)
        modal = ix.response.modals[0]
        self.assertEqual(modal.first_name.default, "Cayden")
        # The saved timezone has no field to prefill anymore (form v4).
        self.assertFalse(hasattr(modal, "timezone"))


class TestGateProfileDb(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        await db.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_save_get_list_round_trip(self):
        await db.save_gate_profile(self.db_path, gc.ALPENGLOW_GUILD_ID, "111", "Alumec", 1341525,
                                   -5.9, ["protour"],
                                   heard_from="Discord", age=34,
                                   timezone="America/Denver",
                                   first_name="Cayden")
        await db.save_gate_profile(self.db_path, gc.ALPENGLOW_GUILD_ID, "222", "Stoogetime", 999,
                                   2.5, ["ggaccessible"])
        row = await db.get_gate_profile(self.db_path, gc.ALPENGLOW_GUILD_ID, "111")
        self.assertEqual(row["golf_username"], "Alumec")
        self.assertEqual(row["golf_user_id"], 1341525)
        self.assertEqual(row["pro_handicap"], -5.9)
        self.assertEqual(row["tours"], ["protour"])
        self.assertEqual(row["first_name"], "Cayden")
        self.assertEqual(row["heard_from"], "Discord")
        self.assertEqual(row["age"], 34)
        self.assertEqual(row["timezone"], "America/Denver")
        rows = await db.list_gate_profiles(self.db_path, gc.ALPENGLOW_GUILD_ID)
        self.assertEqual(len(rows), 2)
        self.assertIsNone(await db.get_gate_profile(self.db_path, gc.ALPENGLOW_GUILD_ID, "999"))

    async def test_resave_updates_in_place(self):
        await db.save_gate_profile(self.db_path, gc.ALPENGLOW_GUILD_ID, "111", "Alumec", 1341525,
                                   -5.9, ["protour"], first_name="Cayden")
        await db.save_gate_profile(self.db_path, gc.ALPENGLOW_GUILD_ID, "111", "Alumec", 1341525,
                                   -6.1, ["protour", "ggaccessible"],
                                   first_name="Cay")
        row = await db.get_gate_profile(self.db_path, gc.ALPENGLOW_GUILD_ID, "111")
        self.assertEqual(row["pro_handicap"], -6.1)
        self.assertEqual(row["tours"], ["protour", "ggaccessible"])
        self.assertEqual(row["first_name"], "Cay")
        self.assertEqual(len(await db.list_gate_profiles(self.db_path, gc.ALPENGLOW_GUILD_ID)), 1)

    async def test_first_name_migration_defaults_existing_rows(self):
        # A database from before form v3: gate_profiles in the current
        # (guild-scoped) shape but with no first_name column. init_db
        # must add it and default the existing rows to ''.
        path = os.path.join(self.tmp.name, "v2.db")
        con = sqlite3.connect(path)
        con.execute(
            "CREATE TABLE gate_profiles("
            " guild_id TEXT NOT NULL, discord_id TEXT NOT NULL,"
            " golf_username TEXT NOT NULL, golf_user_id INTEGER NOT NULL,"
            " pro_handicap REAL, tours TEXT NOT NULL DEFAULT '[]',"
            " heard_from TEXT, age INTEGER, timezone TEXT,"
            " verified_at TEXT NOT NULL, first_verified_at TEXT,"
            " PRIMARY KEY (guild_id, discord_id))")
        con.execute(
            "INSERT INTO gate_profiles (guild_id, discord_id,"
            " golf_username, golf_user_id, pro_handicap, tours,"
            " verified_at, first_verified_at)"
            " VALUES ('1552784688576466994', '111', 'Alumec', 1341525,"
            " -5.9, '[\"protour\"]', '2026-12-02T00:00:00+00:00',"
            " '2026-12-02T00:00:00+00:00')")
        con.commit()
        con.close()
        await db.init_db(path)
        row = await db.get_gate_profile(path, gc.ALPENGLOW_GUILD_ID, "111")
        self.assertIsNotNone(row)
        self.assertEqual(row["first_name"], "")
        # And the column takes a value on the next save.
        await db.save_gate_profile(path, gc.ALPENGLOW_GUILD_ID, "111",
                                   "Alumec", 1341525, -5.9, ["protour"],
                                   first_name="Cayden")
        row = await db.get_gate_profile(path, gc.ALPENGLOW_GUILD_ID, "111")
        self.assertEqual(row["first_name"], "Cayden")


class TestFirstVerifiedDb(unittest.IsolatedAsyncioTestCase):
    """first_verified_at never moves on re-verify (board "new" window)."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        await db.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_resave_keeps_first_verified(self):
        await db.save_gate_profile(self.db_path, gc.ALPENGLOW_GUILD_ID, "111", "Alumec", 1341525,
                                   -5.9, ["protour"])
        first = (await db.get_gate_profile(self.db_path, gc.ALPENGLOW_GUILD_ID, "111"))[
            "first_verified_at"]
        self.assertIsNotNone(first)
        await db.save_gate_profile(self.db_path, gc.ALPENGLOW_GUILD_ID, "111", "Alumec", 1341525,
                                   -6.1, ["protour", "ggaccessible"])
        row = await db.get_gate_profile(self.db_path, gc.ALPENGLOW_GUILD_ID, "111")
        self.assertEqual(row["first_verified_at"], first)
        self.assertNotEqual(row["verified_at"], first)

    async def test_gate_board_round_trip(self):
        self.assertIsNone(await db.get_gate_board(self.db_path, "1"))
        await db.set_gate_board(self.db_path, "1", "10", "20")
        row = await db.get_gate_board(self.db_path, "1")
        self.assertEqual((row["channel_id"], row["message_id"]), ("10", "20"))
        await db.set_gate_board(self.db_path, "1", "11", "21")
        self.assertEqual(
            (await db.get_gate_board(self.db_path, "1"))["channel_id"], "11")
        await db.clear_gate_board(self.db_path, "1")
        self.assertIsNone(await db.get_gate_board(self.db_path, "1"))


def _profile(name, days_ago, now, handicap=-5.9, tours=("protour",)):
    from datetime import timedelta
    first = (now - timedelta(days=days_ago)).isoformat()
    return {"discord_id": name, "golf_username": name, "golf_user_id": 1,
            "pro_handicap": handicap, "tours": list(tours),
            "verified_at": first, "first_verified_at": first}


class TestGateBoardRender(unittest.TestCase):
    def setUp(self):
        from datetime import datetime, timezone
        self.now = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)

    def test_empty(self):
        self.assertIn("Nobody has verified",
                      gate.render_gate_status([], self.now))

    def test_new_old_split_and_order(self):
        profiles = [
            _profile("zebra", 5, self.now),
            _profile("Alumec", 1, self.now),
            _profile("banana", 0, self.now),
            _profile("Mango", 4, self.now),
        ]
        new, old = gate.split_gate_profiles(profiles, self.now)
        self.assertEqual([p["golf_username"] for p in new],
                         ["banana", "Alumec"])  # newest first
        self.assertEqual([p["golf_username"] for p in old],
                         ["Mango", "zebra"])  # alphabetical
        text = gate.render_gate_status(profiles, self.now)
        self.assertIn("🆕 **New signups (last 3 days)**", text)
        self.assertIn("**All members**", text)
        self.assertLess(text.index("banana"), text.index("Alumec"))
        self.assertLess(text.index("Mango"), text.index("zebra"))

    def test_exactly_three_days_is_old(self):
        profiles = [_profile("edge", 3, self.now)]
        new, old = gate.split_gate_profiles(profiles, self.now)
        self.assertEqual(new, [])
        self.assertEqual(len(old), 1)

    def test_unparseable_date_is_old(self):
        profiles = [_profile("broken", 0, self.now)]
        profiles[0]["first_verified_at"] = "not-a-date"
        profiles[0]["verified_at"] = "not-a-date"
        new, old = gate.split_gate_profiles(profiles, self.now)
        self.assertEqual(new, [])
        self.assertEqual(len(old), 1)

    def test_board_stays_under_message_limit(self):
        profiles = [_profile(f"Player{i:03d}", 10, self.now)
                    for i in range(60)]
        text = gate.render_gate_status(profiles, self.now)
        self.assertLessEqual(len(text), 2000)
        self.assertIn("more verified members", text)

    def test_new_signups_burst_stays_under_message_limit(self):
        # A signup burst inside the 3-day new window must cap the
        # new section too — uncapped, ~35 new rows alone cross
        # Discord's 2000-char cap and every board refresh fails.
        profiles = [_profile(f"Player{i:03d}", 0, self.now)
                    for i in range(60)]
        text = gate.render_gate_status(profiles, self.now)
        self.assertLessEqual(len(text), 2000)
        self.assertIn("more new signups", text)

    def test_mixed_burst_and_old_stays_under_message_limit(self):
        profiles = ([_profile(f"New{i:03d}", 0, self.now)
                     for i in range(60)]
                    + [_profile(f"Old{i:03d}", 10, self.now)
                       for i in range(60)])
        text = gate.render_gate_status(profiles, self.now)
        self.assertLessEqual(len(text), 2000)
        self.assertIn("verified members (120)", text)

    def test_board_row_shows_first_name_when_present(self):
        # Form v3: the first name rides in parens next to the Golf+
        # name; profiles without one (pre-v3 rows) render as before.
        named = _profile("Alumec", 1, self.now)
        named["first_name"] = "Cayden"
        self.assertIn("**Alumec** (Cayden)",
                      gate.render_gate_status([named], self.now))
        unnamed = _profile("Alumec", 1, self.now)
        text = gate.render_gate_status([unnamed], self.now)
        self.assertIn("**Alumec** (Pro", text)
        blank = _profile("Alumec", 1, self.now)
        blank["first_name"] = ""
        self.assertIn("**Alumec** (Pro",
                      gate.render_gate_status([blank], self.now))


class FakeBoardRole:
    def __init__(self, name):
        self.name = name


class FakeBoardMember:
    def __init__(self, id):
        self.id = id
        self.name = f"Member{id}"


class FakeBoardMessage:
    def __init__(self, id, content=""):
        self.id = id
        self.content = content
        self.edited = []

    async def edit(self, content=None):
        self.content = content
        self.edited.append(content)


class FakeBoardChannel:
    def __init__(self, id, name, overwrites=None):
        self.id = id
        self.name = name
        self.overwrites = dict(overwrites or {})
        self.sent = []
        self.messages = {}
        self.edited = []

    @property
    def mention(self):
        return f"<#{self.id}>"

    async def edit(self, overwrites=None, reason=None):
        self.overwrites = dict(overwrites or {})
        self.edited.append(reason)

    async def send(self, content):
        msg = FakeBoardMessage(len(self.sent) + 100, content)
        self.sent.append(msg)
        self.messages[msg.id] = msg
        return msg

    async def fetch_message(self, message_id):
        if message_id not in self.messages:
            resp = Mock()
            resp.status = 404
            resp.reason = "Not Found"
            raise discord.NotFound(resp, {})
        return self.messages[message_id]


class FakeBoardGuild:
    def __init__(self, roles=None, id=None):
        self.id = id if id is not None else 1552784688576466994
        self.roles = list(roles or [])
        self.text_channels = []
        self.categories = []
        self.default_role = FakeBoardRole("@everyone")
        self.me = FakeBoardMember(1552734026069053510)
        self._channels_by_id = {}

    def get_channel(self, channel_id):
        return self._channels_by_id.get(channel_id)

    async def fetch_channel(self, channel_id):
        if channel_id not in self._channels_by_id:
            resp = Mock()
            resp.status = 404
            resp.reason = "Not Found"
            raise discord.NotFound(resp, {})
        return self._channels_by_id[channel_id]

    async def create_text_channel(self, name, category=None, overwrites=None,
                                  topic=None, reason=None):
        chan = FakeBoardChannel(len(self._channels_by_id) + 1, name,
                                overwrites)
        chan.category = category
        self.text_channels.append(chan)
        self._channels_by_id[chan.id] = chan
        return chan

    async def create_role(self, name, permissions=None, reason=None):
        role = FakeBoardRole(name)
        self.roles.append(role)
        return role


class FakeBoardCategory:
    def __init__(self, name):
        self.name = name


class FakeBoardBot:
    def __init__(self, db_path, guilds=None):
        self.db_path = db_path
        self.guilds = list(guilds or [])


class TestGateBoardOverwrites(unittest.TestCase):
    def test_admins_only(self):
        guild = FakeBoardGuild(roles=[FakeBoardRole("Admin"),
                                      FakeBoardRole("Tournament Director"),
                                      FakeBoardRole("Mod")])
        overwrites = gate.gate_status_overwrites(guild)
        self.assertFalse(overwrites[guild.default_role].view_channel)
        self.assertTrue(overwrites[guild.roles[0]].view_channel)
        self.assertTrue(overwrites[guild.roles[1]].view_channel)
        self.assertNotIn(guild.roles[2], overwrites)  # Mods can't see it
        self.assertTrue(overwrites[guild.me].view_channel)
        self.assertTrue(overwrites[guild.me].send_messages)

    def test_missing_admin_roles_skipped(self):
        guild = FakeBoardGuild(roles=[])
        overwrites = gate.gate_status_overwrites(guild)
        self.assertEqual(len(overwrites), 2)  # @everyone + the bot

    def test_gga_admin_role(self):
        # GGA's admin role is lowercase "admin"; "Admin" is not it.
        guild = FakeBoardGuild(id=int(gc.GGA_GUILD_ID),
                               roles=[FakeBoardRole("admin"),
                                      FakeBoardRole("Admin")])
        overwrites = gate.gate_status_overwrites(guild, gc.GGA_CONFIG)
        self.assertTrue(overwrites[guild.roles[0]].view_channel)
        self.assertNotIn(guild.roles[1], overwrites)


class TestGateBoardChannel(unittest.IsolatedAsyncioTestCase):
    async def test_creates_in_welcome_category(self):
        guild = FakeBoardGuild(roles=[FakeBoardRole("Admin")])
        guild.categories.append(FakeBoardCategory("⛳ Welcome"))
        channel = await gate.ensure_gate_status_channel(guild)
        self.assertEqual(channel.name, "gate-status")
        self.assertEqual(channel.category.name, "⛳ Welcome")
        self.assertFalse(
            channel.overwrites[guild.default_role].view_channel)

    async def test_existing_channel_reused_and_relocked(self):
        guild = FakeBoardGuild(roles=[FakeBoardRole("Admin")])
        channel = FakeBoardChannel(7, "gate-status")
        guild.text_channels.append(channel)
        guild._channels_by_id[7] = channel
        found = await gate.ensure_gate_status_channel(guild)
        self.assertIs(found, channel)
        self.assertFalse(
            channel.overwrites[guild.default_role].view_channel)
        self.assertTrue(
            channel.overwrites[guild.roles[0]].view_channel)

    async def test_creates_with_gga_config(self):
        guild = FakeBoardGuild(id=int(gc.GGA_GUILD_ID),
                               roles=[FakeBoardRole("admin")])
        guild.categories.append(FakeBoardCategory("⛳ Welcome"))
        channel = await gate.ensure_gate_status_channel(guild, gc.GGA_CONFIG)
        self.assertEqual(channel.name, "gate-status")
        self.assertEqual(channel.category.name, "⛳ Welcome")
        self.assertTrue(
            channel.overwrites[guild.roles[0]].view_channel)


class TestGateBoardRefresh(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        await db.init_db(self.db_path)
        await db.save_gate_profile(self.db_path, gc.ALPENGLOW_GUILD_ID, "111", "Alumec", 1341525,
                                   -5.9, ["protour"])
        self.guild = FakeBoardGuild()
        self.bot = FakeBoardBot(self.db_path, [self.guild])

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_no_board_yet(self):
        self.assertEqual(await gate.refresh_gate_board(self.bot, self.guild),
                         "no board posted yet")

    async def test_edits_existing_message(self):
        channel = FakeBoardChannel(10, "gate-status")
        msg = FakeBoardMessage(20, "old")
        channel.messages[20] = msg
        self.guild._channels_by_id[10] = channel
        await db.set_gate_board(self.db_path, self.guild.id, 10, 20)
        status = await gate.refresh_gate_board(self.bot, self.guild)
        self.assertIn("board updated", status)
        self.assertEqual(len(msg.edited), 1)
        self.assertIn("Alumec", msg.edited[0])

    async def test_deleted_message_is_reposted(self):
        channel = FakeBoardChannel(10, "gate-status")
        self.guild._channels_by_id[10] = channel
        await db.set_gate_board(self.db_path, self.guild.id, 10, 20)
        status = await gate.refresh_gate_board(self.bot, self.guild)
        self.assertIn("board re-posted", status)
        self.assertEqual(len(channel.sent), 1)
        row = await db.get_gate_board(self.db_path, self.guild.id)
        self.assertEqual(row["message_id"], str(channel.sent[0].id))

    async def test_deleted_channel_clears_board(self):
        await db.set_gate_board(self.db_path, self.guild.id, 99, 20)
        status = await gate.refresh_gate_board(self.bot, self.guild)
        self.assertIn("run /post-gate-status again", status)
        self.assertIsNone(await db.get_gate_board(self.db_path,
                                                   self.guild.id))


class TestGateGuildScoping(unittest.IsolatedAsyncioTestCase):
    """Profiles are keyed per guild (Cayden, 2026-12-04): a member in
    both guilds holds one profile per guild, and neither guild's board
    ever lists the other's verifiers."""

    ALP = gc.ALPENGLOW_GUILD_ID
    GGA = gc.GGA_GUILD_ID

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        await db.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_same_member_two_guilds_no_leak(self):
        await db.save_gate_profile(self.db_path, self.ALP, "111", "Alumec",
                                   1341525, -5.9, ["protour"])
        await db.save_gate_profile(self.db_path, self.GGA, "111", "Alumec",
                                   1341525, 10.0, ["ggaccessible"])
        alp = await db.get_gate_profile(self.db_path, self.ALP, "111")
        gga = await db.get_gate_profile(self.db_path, self.GGA, "111")
        self.assertEqual(alp["pro_handicap"], -5.9)
        self.assertEqual(alp["tours"], ["protour"])
        self.assertEqual(gga["pro_handicap"], 10.0)
        self.assertEqual(gga["tours"], ["ggaccessible"])
        alp_rows = await db.list_gate_profiles(self.db_path, self.ALP)
        gga_rows = await db.list_gate_profiles(self.db_path, self.GGA)
        self.assertEqual(len(alp_rows), 1)
        self.assertEqual(len(gga_rows), 1)
        self.assertEqual(alp_rows[0]["pro_handicap"], -5.9)
        self.assertEqual(gga_rows[0]["pro_handicap"], 10.0)

    async def test_resave_in_one_guild_leaves_the_other(self):
        await db.save_gate_profile(self.db_path, self.ALP, "111", "Alumec",
                                   1341525, -5.9, ["protour"])
        await db.save_gate_profile(self.db_path, self.GGA, "111", "Alumec",
                                   1341525, -5.9, ["protour"])
        await db.save_gate_profile(self.db_path, self.ALP, "111", "Alumec",
                                   1341525, -6.1,
                                   ["protour", "ggaccessible"])
        self.assertEqual(
            (await db.get_gate_profile(self.db_path, self.ALP, "111"))[
                "pro_handicap"],
            -6.1)
        self.assertEqual(
            (await db.get_gate_profile(self.db_path, self.GGA, "111"))[
                "pro_handicap"],
            -5.9)

    async def test_migration_backfills_legacy_rows_to_alpenglow(self):
        # A database from before guild scoping: gate_profiles keyed on
        # discord_id alone, no guild_id column. init_db must rebuild
        # the table and backfill every row to Alpenglow — the live DB
        # only ever held Alpenglow profiles.
        path = os.path.join(self.tmp.name, "old.db")
        con = sqlite3.connect(path)
        con.execute(
            "CREATE TABLE gate_profiles("
            " discord_id TEXT PRIMARY KEY,"
            " golf_username TEXT NOT NULL,"
            " golf_user_id INTEGER NOT NULL,"
            " pro_handicap REAL,"
            " tours TEXT NOT NULL DEFAULT '[]',"
            " heard_from TEXT, age INTEGER, timezone TEXT,"
            " verified_at TEXT NOT NULL,"
            " first_verified_at TEXT)")
        con.execute(
            "INSERT INTO gate_profiles (discord_id, golf_username,"
            " golf_user_id, pro_handicap, tours, verified_at,"
            " first_verified_at)"
            " VALUES ('111', 'Alumec', 1341525, -5.9, '[\"protour\"]',"
            " '2026-12-02T00:00:00+00:00', '2026-12-02T00:00:00+00:00')")
        con.commit()
        con.close()
        await db.init_db(path)
        row = await db.get_gate_profile(path, self.ALP, "111")
        self.assertIsNotNone(row)
        self.assertEqual(row["golf_username"], "Alumec")
        self.assertEqual(row["guild_id"], self.ALP)
        self.assertEqual(row["pro_handicap"], -5.9)
        self.assertEqual(row["tours"], ["protour"])
        self.assertEqual(await db.list_gate_profiles(path, self.GGA), [])
        # A later GGA verify of the same member doesn't clobber it.
        await db.save_gate_profile(path, self.GGA, "111", "Alumec", 1341525,
                                   10.0, ["ggaccessible"])
        self.assertEqual(
            (await db.get_gate_profile(path, self.ALP, "111"))[
                "pro_handicap"],
            -5.9)


class TestHandleVerificationGGA(unittest.IsolatedAsyncioTestCase):
    """The same button flow in GGA: GGA labels, and no roles granted."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        await db.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    def _interaction(self, member=None, guild=None):
        return FakeInteraction(
            member or FakeMember(636300639814549513),
            guild or FakeGuild(id=int(gc.GGA_GUILD_ID)), self.db_path)

    async def test_gga_verifies_and_grants_no_roles(self):
        ix = self._interaction()

        async def _verify(session, name):
            return ok_verification()

        with patch.object(golfplus, "verify_username",
                          side_effect=_verify):
            await gate.handle_verification(
                ix, "Alumec", "Cayden", "A friend", "34")
        content, _ = ix.followup.sent[0]
        self.assertIn("Verified as **Alumec**", content)
        self.assertIn("your handicap places you in: Pro, GGAccessible",
                      content)
        self.assertIn("An admin will assign your league roles.", content)
        self.assertIn("Welcome to Golf Geeks Association!", content)
        self.assertNotIn("ProTour", content)
        # No GGA roles granted or created (Cayden, 2026-12-22).
        self.assertEqual(ix.user.roles, [])
        self.assertEqual(ix.user.added, [])
        self.assertEqual(ix.guild.created, [])
        profile = await db.get_gate_profile(
            self.db_path, gc.GGA_GUILD_ID, "636300639814549513")
        self.assertIsNotNone(profile)
        self.assertEqual(profile["tours"], ["protour", "ggaccessible"])
        # Nothing landed in Alpenglow.
        self.assertIsNone(await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "636300639814549513"))

    async def test_unknown_guild_raises_not_falls_back(self):
        ix = self._interaction(guild=FakeGuild(id=123))
        with self.assertRaises(ValueError):
            await gate.handle_verification(
                ix, "Alumec", "Cayden", "A friend", "34")
        self.assertIsNone(await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "636300639814549513"))
        self.assertEqual(ix.user.roles, [])


class TestGateBoardRefreshMultiGuild(unittest.IsolatedAsyncioTestCase):
    """The 15-minute refresh covers every guild with a board, each
    with its own profiles and tour labels."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        await db.init_db(self.db_path)
        await db.save_gate_profile(self.db_path, gc.ALPENGLOW_GUILD_ID,
                                   "111", "Alumec", 1341525, -5.9,
                                   ["protour"])
        await db.save_gate_profile(self.db_path, gc.GGA_GUILD_ID,
                                   "222", "Stoogetime", 999, 10.0,
                                   ["ggaccessible"])
        self.alp = FakeBoardGuild(id=int(gc.ALPENGLOW_GUILD_ID))
        self.gga = FakeBoardGuild(id=int(gc.GGA_GUILD_ID))
        self.bot = FakeBoardBot(self.db_path, [self.alp, self.gga])

    async def asyncTearDown(self):
        self.tmp.cleanup()

    def _post_board(self, guild, channel_id, message_id):
        channel = FakeBoardChannel(channel_id, "gate-status")
        msg = FakeBoardMessage(message_id, "old")
        channel.messages[message_id] = msg
        guild._channels_by_id[channel_id] = channel
        return channel, msg

    async def test_refresh_all_updates_each_guilds_board(self):
        _, alp_msg = self._post_board(self.alp, 10, 20)
        _, gga_msg = self._post_board(self.gga, 11, 21)
        await db.set_gate_board(self.db_path, self.alp.id, 10, 20)
        await db.set_gate_board(self.db_path, self.gga.id, 11, 21)
        await gate.refresh_all_gate_boards(self.bot)
        self.assertEqual(len(alp_msg.edited), 1)
        self.assertEqual(len(gga_msg.edited), 1)
        self.assertIn("Alumec", alp_msg.edited[0])
        self.assertNotIn("Stoogetime", alp_msg.edited[0])
        self.assertIn("Stoogetime", gga_msg.edited[0])
        self.assertNotIn("Alumec", gga_msg.edited[0])
        # Each board uses its own guild's tour labels.
        self.assertIn("ProTour", alp_msg.edited[0])
        self.assertIn("GGAccessible", gga_msg.edited[0])
        self.assertNotIn("ProTour", gga_msg.edited[0])

    async def test_guild_without_board_is_skipped(self):
        _, alp_msg = self._post_board(self.alp, 10, 20)
        await db.set_gate_board(self.db_path, self.alp.id, 10, 20)
        await gate.refresh_all_gate_boards(self.bot)
        self.assertEqual(len(alp_msg.edited), 1)

    async def test_refresh_gga_board_uses_gga_labels(self):
        _, gga_msg = self._post_board(self.gga, 11, 21)
        await db.set_gate_board(self.db_path, self.gga.id, 11, 21)
        status = await gate.refresh_gate_board(self.bot, self.gga)
        self.assertIn("board updated", status)
        self.assertIn("Stoogetime", gga_msg.edited[0])
        self.assertIn("GGAccessible", gga_msg.edited[0])


class TestGateAdmin(unittest.IsolatedAsyncioTestCase):
    """_is_gate_admin: per-guild admin roles, never common.require_admin.

    common.require_admin looks for Alpenglow's "Tournament Admin" role and
    auto-CREATES it when missing — in GGA that would plant a stray role in
    someone else's server, and GGA's "admin" role wouldn't count.
    """

    def _interaction(self, member, guild):
        return FakeInteraction(member, guild, ":memory:")

    async def test_alpenglow_tournament_admin_passes(self):
        guild = FakeGuild([FakeRole("Tournament Admin")])
        member = FakeMember(1, roles=[FakeRole("Tournament Admin")])
        ix = self._interaction(member, guild)
        self.assertTrue(await gate._is_gate_admin(ix, gc.ALPENGLOW_CONFIG))
        self.assertEqual(ix.response.sent, [])

    async def test_gga_admin_role_passes(self):
        guild = FakeGuild([FakeRole("admin")], id=int(gc.GGA_GUILD_ID))
        member = FakeMember(1, roles=[FakeRole("admin")])
        ix = self._interaction(member, guild)
        self.assertTrue(await gate._is_gate_admin(ix, gc.GGA_CONFIG))
        self.assertEqual(ix.response.sent, [])

    async def test_gga_tournament_admin_does_not_count(self):
        # Alpenglow's admin role name means nothing in GGA.
        guild = FakeGuild([FakeRole("Tournament Admin")],
                          id=int(gc.GGA_GUILD_ID))
        member = FakeMember(1, roles=[FakeRole("Tournament Admin")])
        ix = self._interaction(member, guild)
        self.assertFalse(await gate._is_gate_admin(ix, gc.GGA_CONFIG))
        self.assertEqual(len(ix.response.sent), 1)
        self.assertIn("admin", ix.response.sent[0][0])

    async def test_manage_guild_passes_anywhere(self):
        guild = FakeGuild(id=int(gc.GGA_GUILD_ID))
        member = FakeMember(1, manage_guild=True)
        ix = self._interaction(member, guild)
        self.assertTrue(await gate._is_gate_admin(ix, gc.GGA_CONFIG))

    async def test_plain_member_denied_and_told_which_role(self):
        guild = FakeGuild()
        member = FakeMember(1)
        ix = self._interaction(member, guild)
        self.assertFalse(
            await gate._is_gate_admin(ix, gc.ALPENGLOW_CONFIG))
        self.assertEqual(len(ix.response.sent), 1)
        self.assertIn("Tournament Admin", ix.response.sent[0][0])

    async def test_user_without_guild_permissions_denied(self):
        # A DM user has no guild_permissions attribute at all.
        guild = FakeGuild()
        member = FakeMember(1)
        del member.guild_permissions
        ix = self._interaction(member, guild)
        self.assertFalse(
            await gate._is_gate_admin(ix, gc.ALPENGLOW_CONFIG))


class TestHandleManualVerification(unittest.IsolatedAsyncioTestCase):
    """/verify-member (Cayden, 2026-12-23): an admin verifies a member
    by hand when the Golf+ lookup can never find them (DSG_TBONE's
    profile exists but is missing from Golf+'s search index). Same
    save path as handle_verification, minus the lookup — and minus
    roles, which are manual now."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        await db.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    def _admin_interaction(self, guild=None):
        admin = FakeMember(999, manage_guild=True)
        return FakeInteraction(admin, guild or FakeGuild(), self.db_path)

    async def test_admin_verifies_member_protour_placement(self):
        ix = self._admin_interaction()
        target = FakeMember(222)
        await gate.handle_manual_verification(ix, target, "DSG_TBONE", -2.5)
        # Saved under the TARGET member's id, not the admin's.
        profile = await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "222")
        self.assertIsNotNone(profile)
        self.assertEqual(profile["golf_username"], "DSG_TBONE")
        self.assertEqual(profile["pro_handicap"], -2.5)
        # -2.5 is a plus handicap, 5 or better: both tours.
        self.assertEqual(profile["tours"], ["protour", "ggaccessible"])
        # No Golf+ lookup happened, so no Golf+ user id exists yet.
        self.assertEqual(profile["golf_user_id"], 0)
        # The admin never invents the member's form answers.
        self.assertIsNone(profile["heard_from"])
        self.assertIsNone(profile["age"])
        self.assertIsNone(profile["timezone"])
        self.assertIsNone(await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "999"))
        player = await db.get_player(self.db_path, "222")
        self.assertEqual(player["golfplus_handle"], "DSG_TBONE")
        # Confirmation: ephemeral, names the skip, reminds about roles.
        self.assertEqual(len(ix.followup.sent), 1)
        content, ephemeral = ix.followup.sent[0]
        self.assertTrue(ephemeral)
        self.assertIn("Manually verified <@222>", content)
        self.assertIn("**DSG_TBONE**", content)
        self.assertIn("+2.5", content)
        self.assertIn("placement: ProTour, GGAccessible", content)
        self.assertIn("handicap-only stats", content)
        self.assertIn("League roles are manual — assign them yourself.",
                      content)
        self.assertNotIn("existing gate profile was updated", content)
        # Card minted with partial (handicap-only) stats.
        card = await db.get_player_card(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "222")
        self.assertIsNotNone(card)
        self.assertTrue(cards.is_partial(card["stats"]))
        # No roles granted to anyone, none created.
        self.assertEqual(target.roles, [])
        self.assertEqual(target.added, [])
        self.assertEqual(ix.guild.created, [])

    async def test_admin_verifies_member_accessible_only(self):
        ix = self._admin_interaction()
        target = FakeMember(222)
        await gate.handle_manual_verification(ix, target, "HighCap", 12.0)
        profile = await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "222")
        self.assertEqual(profile["pro_handicap"], 12.0)
        self.assertEqual(profile["tours"], ["ggaccessible"])
        content, _ = ix.followup.sent[0]
        self.assertIn("placement: GGAccessible", content)
        self.assertNotIn("ProTour", content)

    async def test_boundary_handicap_five_places_protour(self):
        ix = self._admin_interaction()
        target = FakeMember(222)
        await gate.handle_manual_verification(ix, target, "Edge", 5.0)
        profile = await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "222")
        self.assertEqual(profile["tours"], ["protour", "ggaccessible"])

    async def test_non_admin_refused_and_saves_nothing(self):
        member = FakeMember(555)  # no Manage Server, no admin role
        ix = FakeInteraction(member, FakeGuild(), self.db_path)
        target = FakeMember(222)
        await gate.handle_manual_verification(ix, target, "DSG_TBONE", -2.5)
        self.assertEqual(len(ix.response.sent), 1)
        content, ephemeral = ix.response.sent[0]
        self.assertTrue(ephemeral)
        self.assertIn("You need the", content)
        self.assertEqual(ix.followup.sent, [])
        self.assertIsNone(await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "222"))
        self.assertIsNone(await db.get_player_card(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "222"))

    async def test_bad_username_refused(self):
        ix = self._admin_interaction()
        target = FakeMember(222)
        await gate.handle_manual_verification(ix, target, "   ", -2.5)
        self.assertEqual(len(ix.response.sent), 1)
        self.assertIn("doesn't look like a Golf+ username",
                      ix.response.sent[0][0])
        self.assertIsNone(await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "222"))

    async def test_existing_profile_updated_and_answers_kept(self):
        # A member who verified normally once (real Golf+ id, form
        # answers on file) is re-verified by hand: placement updates,
        # but his Golf+ id and his own form answers are not clobbered.
        await db.save_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "222", "OldName", 12345,
            10.0, ["ggaccessible"], heard_from="Discord", age=30,
            timezone="America/Chicago", first_name="Tom")
        first = (await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "222"))[
                "first_verified_at"]
        ix = self._admin_interaction()
        target = FakeMember(222)
        await gate.handle_manual_verification(ix, target, "DSG_TBONE", -1.0)
        profile = await db.get_gate_profile(
            self.db_path, gc.ALPENGLOW_GUILD_ID, "222")
        self.assertEqual(profile["golf_username"], "DSG_TBONE")
        self.assertEqual(profile["pro_handicap"], -1.0)
        self.assertEqual(profile["tours"], ["protour", "ggaccessible"])
        self.assertEqual(profile["golf_user_id"], 12345)
        self.assertEqual(profile["first_name"], "Tom")
        self.assertEqual(profile["heard_from"], "Discord")
        self.assertEqual(profile["age"], 30)
        self.assertEqual(profile["timezone"], "America/Chicago")
        self.assertEqual(profile["first_verified_at"], first)
        content, _ = ix.followup.sent[0]
        self.assertIn("existing gate profile was updated", content)

    async def test_gga_verify_refreshes_invite_board(self):
        # Verification is the invite-credit moment: in GGA the manual
        # flow refreshes the inviters board just like the normal flow.
        guild = FakeGuild(id=int(gc.GGA_GUILD_ID))
        ix = self._admin_interaction(guild=guild)
        target = FakeMember(222)
        calls = []

        async def _refresh(bot, guild_):
            calls.append((bot, guild_))
            return "ok"

        with patch.object(invites, "refresh_invite_board",
                          side_effect=_refresh):
            await gate.handle_manual_verification(
                ix, target, "DSG_TBONE", -2.5)
        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0][1], guild)
        profile = await db.get_gate_profile(
            self.db_path, gc.GGA_GUILD_ID, "222")
        self.assertIsNotNone(profile)
        self.assertEqual(profile["tours"], ["protour", "ggaccessible"])
        content, _ = ix.followup.sent[0]
        self.assertIn("placement: Pro, GGAccessible", content)


class TestManualVerifyMessage(unittest.TestCase):
    def test_protour_wording(self):
        msg = gate.manual_verify_message(
            "<@222>", "DSG_TBONE", -2.5,
            tours=["protour", "ggaccessible"], card_minted=True)
        self.assertIn("Manually verified <@222> as **DSG_TBONE**", msg)
        self.assertIn("+2.5", msg)
        self.assertIn("placement: ProTour, GGAccessible", msg)
        self.assertIn("handicap-only stats", msg)
        self.assertIn("League roles are manual", msg)

    def test_card_not_minted_wording(self):
        msg = gate.manual_verify_message(
            "<@222>", "HighCap", 12.0, tours=["ggaccessible"],
            card_minted=False)
        self.assertIn("mint his card from the app", msg)
        self.assertIn("placement: GGAccessible", msg)


class TestGateStatusCommand(unittest.IsolatedAsyncioTestCase):
    """/gate_status: the ephemeral who-verified list. Regression cover
    for 2026-12-29 — in GGA (21 profiles, every line carrying
    heard_from/age/timezone) the single message ran 2416 chars, over
    Discord's 2000-char limit, so the response was rejected and the
    command showed "The application did not respond". The handler now
    defers and sends the list in <=1900-char line-boundary chunks.
    (The fixture rows keep their stored timezones — profiles saved
    under the old form still carry one and /gate_status still shows
    it; form v4 signups simply have none, covered separately below.)"""

    # (discord_id, golf_username, handicap) — GGA-shaped: the gate
    # there collects heard_from and age; the seeded rows also carry a
    # stored timezone, as pre-v4 profiles do.
    PROFILES = [
        (636300639814549513, "Alumec", -5.9),
        (919616973271355422, "bushido0714", -3.2),
        (100234857392847104, "Gtimes2", 4.1),
        (100394857291038475, "Azmonsoon", 8.7),
        (100485739201938475, "Haske23", -6.4),
        (100573920184756392, "G00dkn1ght", -7.1),
        (100665748392010293, "BARON_VonChippy", 2.3),
        (100756483920184736, "GazPotts65", 5.0),
        (100847392018475638, "BDOG420.2022", 11.2),
        (100938475610293847, "BigDawgMike", 14.6),
        (101029384756102938, "Stoogetime", 9.8),
        (101120293847561029, "Super.Dew", 18.3),
        (101211029384756102, "theTank1027", 6.5),
        (101302938475610293, "Rappinrabai89", 3.9),
        (101393847561029384, "Ephraim Israel", 12.4),
        (101484756102938475, "Deetz", -1.8),
        (101575610293847561, "TruRob", -4.6),
        (101666102938475610, "Risky Dmart", 0.7),
        (101757293847561029, "Jackdog", 7.9),
        (101848475610293847, "MayorNX", 16.1),
        (101939561029384756, "WaterBoy17", 21.5),
    ]
    HEARD = ["A friend", "Discord server invite", "YouTube", "A friend",
             "Golf+ clubhouse", "Reddit", "A friend", "Discord"]
    TZ = ["America/Denver", "America/Chicago", "America/New_York",
          "America/Los_Angeles", "America/Phoenix"]

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        await db.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def _save_profiles(self, rows):
        for i, (did, name, hcap) in enumerate(rows):
            tours = (["protour", "ggaccessible"] if hcap <= 5
                     else ["ggaccessible"])
            await db.save_gate_profile(
                self.db_path, gc.GGA_GUILD_ID, str(did), name, 1000 + i,
                hcap, tours, heard_from=self.HEARD[i % len(self.HEARD)],
                age=24 + (i % 30), timezone=self.TZ[i % len(self.TZ)],
                first_name=f"First{i}")

    def _admin_interaction(self):
        admin = FakeMember(999, manage_guild=True)
        guild = FakeGuild(id=int(gc.GGA_GUILD_ID))
        return FakeInteraction(admin, guild, self.db_path)

    async def _run(self, ix):
        cog = gate.Gate(ix.client)
        await gate.Gate.gate_status.callback(cog, ix)

    async def test_long_list_is_chunked_under_the_limit(self):
        await self._save_profiles(self.PROFILES)
        ix = self._admin_interaction()
        await self._run(ix)
        # Deferred first; nothing sent as the initial response.
        self.assertTrue(ix.response.deferred)
        self.assertEqual(ix.response.sent, [])
        chunks = ix.followup.sent
        self.assertGreaterEqual(len(chunks), 2)
        for content, ephemeral in chunks:
            self.assertTrue(ephemeral)
            self.assertLessEqual(len(content), 2000)
        self.assertTrue(chunks[0][0].startswith("**Verified members (21):**"))
        # Every profile appears exactly once across the chunks, and no
        # profile line was split (each chunk is whole lines).
        joined = "\n".join(content for content, _ in chunks)
        for _, name, _ in self.PROFILES:
            self.assertEqual(joined.count(f"**{name}**"), 1, name)
        bullet_lines = [ln for content, _ in chunks
                        for ln in content.splitlines()
                        if ln.startswith("• ")]
        self.assertEqual(len(bullet_lines), len(self.PROFILES))

    async def test_short_list_is_a_single_message(self):
        await self._save_profiles(self.PROFILES[:2])
        ix = self._admin_interaction()
        await self._run(ix)
        self.assertTrue(ix.response.deferred)
        self.assertEqual(ix.response.sent, [])
        self.assertEqual(len(ix.followup.sent), 1)
        content, ephemeral = ix.followup.sent[0]
        self.assertTrue(ephemeral)
        self.assertTrue(content.startswith("**Verified members (2):**"))
        # First names ride in parens next to the Golf+ names (form v3).
        self.assertIn("**Alumec** (First0)", content)
        self.assertIn("**bushido0714** (First1)", content)

    async def test_profile_without_timezone_renders(self):
        # Form v4 signups have no timezone on file: the row renders
        # with just the details that exist — no timezone tail, no gap,
        # no error (the reader treats a blank timezone like any other
        # blank optional detail).
        await db.save_gate_profile(
            self.db_path, gc.GGA_GUILD_ID, "424242", "NoZone", 777,
            9.0, ["ggaccessible"], heard_from="A friend", age=30,
            first_name="Ned")
        ix = self._admin_interaction()
        await self._run(ix)
        self.assertEqual(len(ix.followup.sent), 1)
        content, _ = ix.followup.sent[0]
        self.assertIn("**NoZone** (Ned)", content)
        self.assertIn("via A friend · age 30", content)
        self.assertNotIn("America/", content)

    async def test_list_is_newest_first(self):
        # Three profiles whose verification times are NOT in save
        # order — the listing must follow verified_at, newest first
        # (Cayden, 2026-12-29), not insertion/DB order.
        await self._save_profiles(self.PROFILES[:3])
        stamps = {
            str(self.PROFILES[0][0]): "2026-12-01T12:00:00+00:00",  # oldest
            str(self.PROFILES[1][0]): "2026-12-20T12:00:00+00:00",  # newest
            str(self.PROFILES[2][0]): "2026-12-10T12:00:00+00:00",  # middle
        }
        con = sqlite3.connect(self.db_path)
        for did, ts in stamps.items():
            con.execute(
                "UPDATE gate_profiles SET verified_at = ?"
                " WHERE discord_id = ?", (ts, did))
        con.commit()
        con.close()
        # The DB helper itself still returns ASC — only the command
        # reorders.
        db_rows = await db.list_gate_profiles(
            self.db_path, gc.GGA_GUILD_ID)
        self.assertEqual(
            [r["golf_username"] for r in db_rows],
            [self.PROFILES[0][1], self.PROFILES[2][1],
             self.PROFILES[1][1]])
        ix = self._admin_interaction()
        await self._run(ix)
        joined = "\n".join(content for content, _ in ix.followup.sent)
        bullet_names = [
            ln.split("**")[1] for ln in joined.splitlines()
            if ln.startswith("• ")]
        self.assertEqual(
            bullet_names,
            [self.PROFILES[1][1], self.PROFILES[2][1],
             self.PROFILES[0][1]])

    async def test_nobody_verified_responds_normally(self):
        ix = self._admin_interaction()
        await self._run(ix)
        self.assertFalse(ix.response.deferred)
        self.assertEqual(ix.followup.sent, [])
        self.assertEqual(len(ix.response.sent), 1)
        content, ephemeral = ix.response.sent[0]
        self.assertTrue(ephemeral)
        self.assertIn("Nobody has verified through the gate yet.", content)

    async def test_non_admin_gets_the_refusal_not_a_defer(self):
        await self._save_profiles(self.PROFILES[:2])
        member = FakeMember(555)  # no Manage Server, no admin role
        ix = FakeInteraction(member, FakeGuild(id=int(gc.GGA_GUILD_ID)),
                             self.db_path)
        await self._run(ix)
        self.assertFalse(ix.response.deferred)
        self.assertEqual(ix.followup.sent, [])
        self.assertEqual(len(ix.response.sent), 1)
        self.assertIn("You need the", ix.response.sent[0][0])


if __name__ == "__main__":
    unittest.main()
