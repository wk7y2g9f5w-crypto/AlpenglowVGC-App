"""Entry point: python bot.py

Guild-scoped slash command sync when GUILD_ID is set (instant registration
while testing), otherwise global sync.

GGA invite tracking (2026-12-14) wants the privileged Server Members
intent for on_member_join. It is requested, but never required: if the
Developer Portal has it off, startup falls back to default intents and
the whole bot still runs — only invite tracking stays inactive, and
/invite-status says exactly what to enable. See start_bot().
"""
import asyncio
import os
import sys

import discord
from discord.ext import commands

from src import config, db

COGS = [
    "src.cogs.tournaments",
    "src.cogs.registration",
    "src.cogs.teetimes",
    "src.cogs.scoring",
    "src.cogs.leaderboard",
    "src.cogs.matches",
    "src.cogs.sidequests",
    "src.cogs.teesheet",
    "src.cogs.profile",
    "src.cogs.onboarding",
    "src.cogs.gate",
    "src.cogs.invites",
    "src.cogs.seasons",
    "src.cogs.stats",
    "src.cogs.guides",
    "src.cogs.squabbit_sync",
]


def make_intents(members: bool = True) -> discord.Intents:
    """Default intents, plus Server Members when asked.

    discord.Intents.default() (2.7.1) already has invites and guilds;
    members is the one privileged intent invite tracking needs, and no
    other privileged intent is ever requested — so a
    PrivilegedIntentsRequired at connect can only mean members is off
    in the portal.
    """
    intents = discord.Intents.default()
    intents.members = members
    return intents


class TournamentBot(commands.Bot):
    def __init__(self, intents=None):
        # Route through the egress proxy when one is configured (sandboxed envs).
        # aiohttp reads proxy credentials straight from the URL userinfo.
        proxy_url = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
        super().__init__(
            command_prefix="!",
            intents=intents if intents is not None else make_intents(),
            help_command=None,
            proxy=proxy_url,
        )
        self.db_path = config.DB_PATH

    async def setup_hook(self):
        await db.init_db(self.db_path)
        for ext in COGS:
            await self.load_extension(ext)
        if config.GUILD_ID:
            guild = discord.Object(id=config.GUILD_ID)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            print(f"Synced {len(synced)} commands to guild {config.GUILD_ID}")
            # The gate also lives in GGA — but ONLY the gate commands,
            # plus the invite commands, which are guild-scoped to GGA in
            # src/cogs/invites.py (@app_commands.guilds) so they are
            # already in GGA's mapping and never copied to Alpenglow.
            # A guild sync sends just that guild's mapping (global commands
            # are not included), so the rest of the tree stays
            # Alpenglow-only. If GGA sync fails the bot still starts;
            # /post-gate-status just won't exist there until it's fixed.
            try:
                from src import gate_config as gc

                gga = discord.Object(id=int(gc.GGA_GUILD_ID))
                for name in ("gate_status", "post-gate-status",
                             "verify-member"):
                    cmd = self.tree.get_command(name)
                    if cmd is not None:
                        self.tree.add_command(cmd, guild=gga)
                synced_gga = await self.tree.sync(guild=gga)
                print(f"Synced {len(synced_gga)} gate+invite commands to guild "
                      f"{gc.GGA_GUILD_ID}")
            except Exception as e:  # noqa: BLE001 - GGA sync is best-effort
                print(f"GGA gate sync failed: {e}")
        else:
            synced = await self.tree.sync()
            print(f"Synced {len(synced)} commands globally")

    async def on_ready(self):
        print(f"Logged in as {self.user} (id={self.user.id})")
        print(f"Connected to {len(self.guilds)} guild(s)")
        for _g in self.guilds:
            print(f"Guild: {_g.name} (id={_g.id})")
        from src import teesheet as ts
        from src.cogs import guides as guides_mod

        started = getattr(self, "_teesheet_started", None)
        if started is None:
            started = self._teesheet_started = set()
        for guild in self.guilds:
            if guild.id in started:
                continue
            try:
                await ts.startup(self, str(guild.id))
                started.add(guild.id)
            except Exception as e:  # noqa: BLE001 - board is best-effort
                print(f"tee-sheet startup failed for guild {guild.id}: {e}")
            try:
                await guides_mod.startup(self, str(guild.id))
            except Exception as e:  # noqa: BLE001 - guides are best-effort
                print(f"guide startup failed for guild {guild.id}: {e}")


async def start_bot(token, bot_factory=None):
    """Start with the Server Members intent; fall back without it.

    Verified against the installed discord.py 2.7.1: a gateway close
    4014 (privileged intents not enabled in the portal) is re-raised
    from Client.connect() as discord.PrivilegedIntentsRequired — it does
    not reconnect-loop. So the fallback is a fresh bot on default
    intents: the existing bot must never die because invite tracking's
    intent is off. The invites cog sees intents.members False, persists
    intent_missing, and /invite-status names the exact portal switch.
    bot_factory is injectable so tests can drive the selection logic.
    """
    factory = bot_factory or (lambda intents: TournamentBot(intents=intents))
    try:
        bot = factory(make_intents(members=True))
        async with bot:
            await bot.start(token)
    except discord.PrivilegedIntentsRequired:
        # setup_hook already ran on the failed bot, so its cog loops are
        # started; unload them or they would run alongside the fallback
        # bot's (duplicate Squabbit syncs, reminders, outbox drains).
        for ext in list(getattr(bot, "extensions", {}) or {}):
            try:
                await bot.unload_extension(ext)
            except Exception:  # noqa: BLE001 - fallback must still start
                pass
        print("Server Members intent is NOT enabled in the Discord "
              "Developer Portal (app > Bot > Privileged Gateway Intents "
              "> Server Members Intent). Starting without it: everything "
              "works except GGA invite tracking, which stays inactive "
              "until it is enabled and the bot is restarted/redeployed.")
        bot = factory(make_intents(members=False))
        async with bot:
            await bot.start(token)


async def main():
    if not config.DISCORD_TOKEN:
        print("ERROR: DISCORD_TOKEN is not set. Copy .env.example to .env and fill it in.")
        sys.exit(1)
    await start_bot(config.DISCORD_TOKEN)


if __name__ == "__main__":
    asyncio.run(main())
