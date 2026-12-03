"""Tests for the gate cog (src/cogs/gate.py): verification flow, role
granting, and the gate profile DB helpers.

Run with:  .venv/bin/python -m unittest discover -s tests
"""
import os
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import discord

from src import db, gate_config as gc, golfplus
from src.cogs import gate


class FakeRole:
    def __init__(self, name):
        self.name = name


class FakeMember:
    def __init__(self, id, roles=None, forbid_add=False):
        self.id = id
        self.display_name = f"Member{id}"
        self.roles = list(roles or [])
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
    def __init__(self, roles=None, forbid_create=False):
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
        msg = gate.success_message("Alumec", -5.9, ["ProTour"], ["Teams"], [])
        self.assertIn("Verified as **Alumec**", msg)
        self.assertIn("+5.9", msg)
        self.assertIn("ProTour", msg)
        self.assertIn("**Teams**", msg)

    def test_failed_roles_noted(self):
        msg = gate.success_message("Alumec", -5.9, [], ["Teams"], ["ProTour"])
        self.assertIn("couldn't hand out", msg)
        self.assertIn("**ProTour**", msg)


class TestGrantGateRoles(unittest.IsolatedAsyncioTestCase):
    async def test_creates_missing_and_grants(self):
        guild = FakeGuild()
        member = FakeMember(1)
        granted, already, failed = await gate.grant_gate_roles(
            guild, member, ["ProTour", "Teams"])
        self.assertEqual(granted, ["ProTour", "Teams"])
        self.assertEqual(already, [])
        self.assertEqual(failed, [])
        self.assertEqual(guild.created, ["ProTour", "Teams"])

    async def test_already_held(self):
        role = FakeRole("Teams")
        guild = FakeGuild([role])
        member = FakeMember(1, roles=[role])
        granted, already, failed = await gate.grant_gate_roles(
            guild, member, ["Teams"])
        self.assertEqual(granted, [])
        self.assertEqual(already, ["Teams"])
        self.assertEqual(failed, [])

    async def test_forbidden_add_is_reported(self):
        guild = FakeGuild([FakeRole("ProTour")])
        member = FakeMember(1, forbid_add=True)
        granted, already, failed = await gate.grant_gate_roles(
            guild, member, ["ProTour"])
        self.assertEqual(failed, ["ProTour"])

    async def test_forbidden_create_is_reported(self):
        guild = FakeGuild(forbid_create=True)
        member = FakeMember(1)
        granted, already, failed = await gate.grant_gate_roles(
            guild, member, ["ProTour"])
        self.assertEqual(failed, ["ProTour"])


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

    async def test_happy_path_grants_roles_and_saves_profile(self):
        ix = self._interaction()

        async def _verify(session, name):
            return ok_verification()

        with patch.object(golfplus, "verify_username",
                          side_effect=_verify):
            await gate.handle_verification(ix, "Alumec", ["protour"])
        self.assertTrue(ix.response.deferred)
        self.assertEqual(len(ix.followup.sent), 1)
        content, ephemeral = ix.followup.sent[0]
        self.assertIn("Verified as **Alumec**", content)
        self.assertIn("+5.9", content)
        self.assertTrue(ephemeral)
        profile = await db.get_gate_profile(
            self.db_path, "636300639814549513")
        self.assertIsNotNone(profile)
        self.assertEqual(profile["golf_username"], "Alumec")
        self.assertEqual(profile["golf_user_id"], 1341525)
        self.assertEqual(profile["pro_handicap"], -5.9)
        self.assertEqual(profile["tours"], ["protour"])
        player = await db.get_player(self.db_path, "636300639814549513")
        self.assertEqual(player["golfplus_handle"], "Alumec")
        self.assertEqual(
            sorted(r.name for r in ix.user.roles), ["ProTour", "Teams"])

    async def test_not_found_saves_nothing(self):
        ix = self._interaction()
        async def _verify(session, name):
            return golfplus.Verification(status=golfplus.NOT_FOUND)
        with patch.object(golfplus, "verify_username",
                          side_effect=_verify):
            await gate.handle_verification(ix, "Nobody", ["protour"])
        content, _ = ix.followup.sent[0]
        self.assertIn("No Golf+ player named **Nobody**", content)
        self.assertIsNone(await db.get_gate_profile(
            self.db_path, "636300639814549513"))
        self.assertEqual(ix.user.roles, [])

    async def test_unavailable_saves_nothing(self):
        ix = self._interaction()
        async def _verify(session, name):
            return golfplus.Verification(status=golfplus.UNAVAILABLE)
        with patch.object(golfplus, "verify_username",
                          side_effect=_verify):
            await gate.handle_verification(ix, "Alumec", ["protour"])
        self.assertIn("Golf+ didn't answer", ix.followup.sent[0][0])
        self.assertIsNone(await db.get_gate_profile(
            self.db_path, "636300639814549513"))

    async def test_ambiguous(self):
        ix = self._interaction()
        async def _verify(session, name):
            return golfplus.Verification(status=golfplus.AMBIGUOUS)
        with patch.object(golfplus, "verify_username",
                          side_effect=_verify):
            await gate.handle_verification(ix, "Alumec", ["protour"])
        self.assertIn("More than one Golf+ player", ix.followup.sent[0][0])

    async def test_bad_username_rejected_before_verify(self):
        ix = self._interaction()
        with patch.object(golfplus, "verify_username") as mock_verify:
            await gate.handle_verification(ix, "   ", ["protour"])
            mock_verify.assert_not_called()
        self.assertEqual(len(ix.response.sent), 1)
        self.assertIn("doesn't look like a Golf+ username",
                      ix.response.sent[0][0])
        self.assertFalse(ix.response.deferred)

    async def test_no_tour_rejected(self):
        ix = self._interaction()
        with patch.object(golfplus, "verify_username") as mock_verify:
            await gate.handle_verification(ix, "Alumec", [])
            mock_verify.assert_not_called()
        self.assertIn("Pick at least one tour", ix.response.sent[0][0])

    async def test_reverify_adds_new_tour_keeps_old_role(self):
        teams = FakeRole("Teams")
        protour = FakeRole("ProTour")
        guild = FakeGuild([teams, protour])
        member = FakeMember(636300639814549513, roles=[teams, protour])
        ix = self._interaction(member=member, guild=guild)
        await db.save_gate_profile(self.db_path, "636300639814549513",
                                   "Alumec", 1341525, -5.9, ["protour"])
        async def _verify(session, name):
            return ok_verification()
        with patch.object(golfplus, "verify_username",
                          side_effect=_verify):
            await gate.handle_verification(
                ix, "Alumec", ["protour", "ggaccessible"])
        profile = await db.get_gate_profile(
            self.db_path, "636300639814549513")
        self.assertEqual(profile["tours"], ["protour", "ggaccessible"])
        # Accessible was created and granted; ProTour/Teams were already held.
        self.assertIn("Accessible", [r.name for r in member.roles])
        content, _ = ix.followup.sent[0]
        self.assertIn("ProTour", content)
        self.assertIn("Accessible", content)

    async def test_failed_grant_is_reported_not_fatal(self):
        guild = FakeGuild([FakeRole("ProTour"), FakeRole("Teams")])
        member = FakeMember(636300639814549513, forbid_add=True)
        ix = self._interaction(member=member, guild=guild)
        async def _verify(session, name):
            return ok_verification()
        with patch.object(golfplus, "verify_username",
                          side_effect=_verify):
            await gate.handle_verification(ix, "Alumec", ["protour"])
        content, _ = ix.followup.sent[0]
        self.assertIn("Verified as **Alumec**", content)
        self.assertIn("couldn't hand out", content)
        # Profile still saved even though roles failed.
        self.assertIsNotNone(await db.get_gate_profile(
            self.db_path, "636300639814549513"))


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
        inner = [row["component"]["type"] for row in payload["components"]]
        self.assertEqual(inner, [4, 3])  # text input, then string select
        select = payload["components"][1]["component"]
        self.assertEqual(select["min_values"], 1)
        self.assertEqual(select["max_values"], 2)
        self.assertEqual(
            [o["value"] for o in select["options"]],
            ["protour", "ggaccessible"])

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


class TestGateProfileDb(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        await db.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_save_get_list_round_trip(self):
        await db.save_gate_profile(self.db_path, "111", "Alumec", 1341525,
                                   -5.9, ["protour"])
        await db.save_gate_profile(self.db_path, "222", "Stoogetime", 999,
                                   2.5, ["ggaccessible"])
        row = await db.get_gate_profile(self.db_path, "111")
        self.assertEqual(row["golf_username"], "Alumec")
        self.assertEqual(row["golf_user_id"], 1341525)
        self.assertEqual(row["pro_handicap"], -5.9)
        self.assertEqual(row["tours"], ["protour"])
        rows = await db.list_gate_profiles(self.db_path)
        self.assertEqual(len(rows), 2)
        self.assertIsNone(await db.get_gate_profile(self.db_path, "999"))

    async def test_resave_updates_in_place(self):
        await db.save_gate_profile(self.db_path, "111", "Alumec", 1341525,
                                   -5.9, ["protour"])
        await db.save_gate_profile(self.db_path, "111", "Alumec", 1341525,
                                   -6.1, ["protour", "ggaccessible"])
        row = await db.get_gate_profile(self.db_path, "111")
        self.assertEqual(row["pro_handicap"], -6.1)
        self.assertEqual(row["tours"], ["protour", "ggaccessible"])
        self.assertEqual(len(await db.list_gate_profiles(self.db_path)), 1)


if __name__ == "__main__":
    unittest.main()
