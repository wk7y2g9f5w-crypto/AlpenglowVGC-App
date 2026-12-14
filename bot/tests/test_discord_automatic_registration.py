"""Discord matches the app's automatic registration (Cayden 2026-12-11).

No /register or /unregister, no Register button on new announcements
or the tournaments board, and buttons on already-posted messages only
re-run the automatic sync — never a manual add/remove.
"""
import importlib
import os
import sys
import tempfile
import types
import unittest
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from discord import app_commands  # noqa: E402
from discord.ext import commands  # noqa: E402

from src import config, db  # noqa: E402
from src import teesheet as ts  # noqa: E402
from src.cogs import registration as reg  # noqa: E402
from src.cogs import tournaments as tc  # noqa: E402

COG_MODULES = [
    "tournaments", "registration", "teetimes", "scoring", "leaderboard",
    "matches", "sidequests", "teesheet", "profile", "onboarding", "gate",
    "seasons", "stats", "guides", "invites",
]


def _all_commands():
    out = []
    for name in COG_MODULES:
        mod = importlib.import_module(f"src.cogs.{name}")
        for obj in vars(mod).values():
            if (isinstance(obj, type) and issubclass(obj, commands.Cog)
                    and obj is not commands.Cog
                    and obj.__module__ == mod.__name__):
                out.extend(obj.__cog_app_commands__)
    return out


class CommandSurfaceTest(unittest.TestCase):
    def test_no_register_or_unregister_commands(self):
        names = {c.name for c in _all_commands()}
        self.assertNotIn("register", names)
        self.assertNotIn("unregister", names)
        self.assertIn("roster", names)

    def test_every_command_description_fits_discord_cap(self):
        def walk(cmd):
            yield cmd
            if isinstance(cmd, app_commands.Group):
                for sub in cmd.commands:
                    yield from walk(sub)
        for top in _all_commands():
            for cmd in walk(top):
                self.assertLessEqual(
                    len(cmd.description or ""), 100,
                    f"{cmd.qualified_name}: {cmd.description!r}")

    def test_new_announcement_has_no_register_button(self):
        old = config.APP_DOWNLOAD_URL
        try:
            config.APP_DOWNLOAD_URL = ""
            self.assertIsNone(tc.announcement_view(7))
            config.APP_DOWNLOAD_URL = "https://example.com/app"
            view = tc.announcement_view(7)
            self.assertEqual([b.label for b in view.children],
                             ["📲 Get the app"])
        finally:
            config.APP_DOWNLOAD_URL = old

    def test_announcement_copy_is_automatic_by_league(self):
        for league, needle in (
                ("protour", "placed in ProTour"),
                ("ggaccessible", "Golf+ name in the app"),
                ("gga_teams", "GGA Teams roster")):
            embed = tc.build_tournament_announce_embed(
                tournament_id=7, name="Demo", format="stroke", holes=18,
                course="Course A", start_date="2099-01-01",
                end_date="2099-01-07", description=None,
                rounds=[{"tee_position": "middle", "pin_position": "white",
                         "wind_strength": "moderate"}],
                green_speed="pro", pars=None, league=league)
            text = "\n".join(f.value for f in embed.fields)
            self.assertIn("automatic", text)
            self.assertIn(needle, text)
            self.assertIn("/tee_time create", text)
            self.assertNotIn("✅ Register", text)


class _Response:
    def __init__(self):
        self.sent = []

    async def send_message(self, content=None, **kwargs):
        self.sent.append((content, kwargs))


class _Channel:
    def __init__(self):
        self.sent = []
        self.message = types.SimpleNamespace(edits=[])

        async def edit(*, embed=None, view=None):
            self.message.edits.append((embed, view))
        self.message.edit = edit

    async def send(self, content=None, **kwargs):
        self.sent.append((content, kwargs))
        msg = types.SimpleNamespace(id=999)

        async def pin():
            pass
        msg.pin = pin
        return msg

    async def fetch_message(self, message_id):
        return self.message


class DiscordAutomaticTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        await db.init_db(self.db_path)
        self.channel = _Channel()
        self.bot = types.SimpleNamespace(
            db_path=self.db_path,
            get_guild=lambda gid: None,
            get_channel=lambda cid: self.channel,
            add_view=lambda view: None)
        # Accessible-only player (Golf+ name, no ProTour placement).
        await db.upsert_player(self.db_path, "10", "Accessible")
        await db.set_golfplus_handle(self.db_path, "10", "AccessibleOnly")
        await db.upsert_player(self.db_path, "12", "No Handle")

    async def asyncTearDown(self):
        self.tmp.cleanup()

    def _interaction(self, uid="10"):
        followup = _Response()
        return types.SimpleNamespace(
            client=self.bot, guild_id=12345,
            user=types.SimpleNamespace(id=int(uid), display_name="P"),
            response=_Response(),
            followup=types.SimpleNamespace(send=followup.send_message),
            channel=self.channel)

    async def _event(self, name="Cup", league="ggaccessible", **kw):
        return await db.create_tournament(
            self.db_path, "12345", name, "stroke", 18, "Course A", None,
            None, "admin", start_date="2099-01-01", end_date="2099-01-07",
            league=league, **kw)

    async def test_legacy_button_cannot_add_ineligible_or_remove_eligible(self):
        pro = await self._event("Pro", "protour")
        # Ineligible tap: no manual registration.
        i = self._interaction("10")
        await reg.handle_legacy_register_button(i, pro)
        self.assertFalse(await db.is_registered(self.db_path, pro, "10"))
        self.assertIn("not currently eligible", i.response.sent[0][0])
        self.assertTrue(i.response.sent[0][1]["ephemeral"])

        accessible = await self._event("Accessible", "ggaccessible")
        self.assertTrue(await db.is_registered(self.db_path, accessible, "10"))
        # Eligible tap: stays registered (no toggle/unregister), and a
        # stale manual row for an ineligible player is synced away.
        i = self._interaction("10")
        await reg.handle_legacy_register_button(i, accessible)
        self.assertTrue(await db.is_registered(self.db_path, accessible, "10"))
        self.assertIn("automatically registered", i.response.sent[0][0])
        await db.register_player(self.db_path, accessible, "12")
        await reg.handle_legacy_register_button(self._interaction("12"),
                                                accessible)
        self.assertFalse(await db.is_registered(self.db_path, accessible, "12"))

    async def test_legacy_views_dispatch_to_automatic_handler(self):
        tid = await self._event("Pro", "protour")
        view = tc.RegisterView(tid)
        i = self._interaction("10")
        i.data = {"custom_id": f"treg:{tid}"}
        await view.children[0].callback(i)
        self.assertFalse(await db.is_registered(self.db_path, tid, "10"))

    async def test_cog_load_registers_legacy_views(self):
        tid = await self._event()
        views = []
        self.bot.add_view = views.append
        cog = tc.Tournaments(self.bot)
        await cog.cog_load()
        try:
            self.assertEqual([v.children[0].custom_id for v in views],
                             [f"treg:{tid}"])
            self.assertTrue(cog._drain_outbox.is_running())
        finally:
            cog._drain_outbox.cancel()

    async def test_roster_still_works_and_syncs(self):
        tid = await self._event()
        # Stale state: eligible row missing, ineligible row present.
        await db.unregister_player(self.db_path, tid, "10")
        await db.register_player(self.db_path, tid, "12")
        cog = reg.Registration(self.bot)
        i = self._interaction("10")
        await reg.Registration.roster.callback(cog, i, tournament=tid)
        embed = i.response.sent[0][1]["embed"]
        self.assertIn("Accessible", embed.description)
        self.assertNotIn("No Handle", embed.description)

    async def test_board_is_informational_and_refresh_strips_buttons(self):
        open_id = await self._event("Open Cup")
        live_id = await self._event("Live Cup")
        await db.set_tournament_status(self.db_path, live_id, "in_progress")
        past = await db.create_tournament(
            self.db_path, "12345", "Past Cup", "stroke", 18, "Course A",
            None, None, "admin", start_date="2020-01-01",
            end_date="2020-01-07", league="ggaccessible")
        self.assertTrue(past)
        embed, tournaments = await ts.build_register_board(self.bot, "12345")
        self.assertEqual({t["id"] for t in tournaments}, {open_id, live_id})
        self.assertIn("automatic", embed.description)
        self.assertIsNone(ts._board_view(self.bot, "12345",
                                         ts.REGISTER_KIND, tournaments))
        await db.set_board(self.db_path, "12345", ts.REGISTER_KIND,
                           "123", "555")
        results = await ts.refresh_boards(self.bot, "12345")
        self.assertIsNone(results[ts.REGISTER_KIND])
        # Edit with view=None is what strips legacy buttons in Discord.
        self.assertEqual(self.channel.message.edits[-1][1], None)

    async def test_discord_creation_syncs_and_announces_without_button(self):
        cog = tc.Tournaments(self.bot)
        i = self._interaction("99")
        await cog._finish_create(
            i, season_row=None, name="Discord Cup", format="stroke",
            league="ggaccessible", holes=18, course="Course A",
            start_d=date(2099, 1, 1), end_d=date(2099, 1, 7),
            tee_position="middle", pin_position="white",
            wind_strength="moderate", green_speed="pro", rounds=1,
            pars_clean=None, pars_auto=False, description=None)
        rows = await db.list_tournaments(self.db_path, "12345")
        tid = rows[0]["id"]
        self.assertTrue(await db.is_registered(self.db_path, tid, "10"))
        self.assertFalse(await db.is_registered(self.db_path, tid, "12"))
        self.assertEqual(len(self.channel.sent), 1)
        old = config.APP_DOWNLOAD_URL
        if not old:  # default env: no link button either
            self.assertIsNone(self.channel.sent[0][1]["view"])


if __name__ == "__main__":
    unittest.main()
