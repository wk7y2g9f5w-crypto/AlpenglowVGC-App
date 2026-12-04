"""Post the live gate-status board once (one-off apply, Cayden 2026-12-02).

Logs in a throwaway client with the bot token, creates the admin-only
#gate-status channel in the Welcome category when missing, and posts (or
refreshes) the board message — the same code /post-gate-status runs.

Dry-run by default; --apply does it. Guild-guarded to AlpenglowVGC.

Usage (Render shell):
  cd /opt/render/project/src/bot
  PYTHONPATH=/opt/render/project/src/bot python3 post_gate_status.py --apply
"""
import asyncio
import os
import sys
from datetime import datetime, timezone

import discord
from discord.ext import commands

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src import config, db  # noqa: E402
from src import gate_config as gc  # noqa: E402
from src.cogs import gate  # noqa: E402

TARGET_GUILD_ID = 1552784688576466994  # AlpenglowVGC


async def apply_board(bot, guild) -> str:
    """Ensure the channel and post/refresh the board. Returns a status line."""
    cfg = gc.get_config(guild.id)
    channel = await gate.ensure_gate_status_channel(guild, cfg)
    row = await db.get_gate_board(bot.db_path, guild.id)
    if row is not None:
        return await gate.refresh_gate_board(bot, guild)
    profiles = await db.list_gate_profiles(bot.db_path, guild.id)
    text = gate.render_gate_status(
        profiles, datetime.now(timezone.utc), cfg)
    message = await channel.send(text)
    await db.set_gate_board(bot.db_path, guild.id, channel.id, message.id)
    return f"board posted in {channel.mention}"


async def main(apply: bool) -> int:
    token = os.environ.get("DISCORD_TOKEN")
    if not token:
        print("DISCORD_TOKEN is not set.")
        return 1
    bot = commands.Bot(command_prefix="!",
                       intents=discord.Intents.default())
    bot.db_path = config.DB_PATH
    await db.init_db(bot.db_path)

    done = asyncio.Event()
    result = {}

    @bot.event
    async def on_ready():
        try:
            guild = bot.get_guild(TARGET_GUILD_ID)
            if guild is None:
                result["error"] = "bot is not in the target guild"
                return
            existing = discord.utils.get(
                guild.text_channels, name=gc.GATE_STATUS_CHANNEL_NAME)
            if not apply:
                result["ok"] = (
                    "dry run — would create #gate-status in ⛳ Welcome "
                    "(admin-only) and post the board" +
                    (" (channel already exists)" if existing else ""))
                return
            result["ok"] = await apply_board(bot, guild)
        except Exception as exc:  # noqa: BLE001 - report and exit nonzero
            result["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            done.set()

    async with bot:
        task = asyncio.create_task(bot.start(token))
        try:
            await asyncio.wait_for(done.wait(), timeout=90)
        except asyncio.TimeoutError:
            result["error"] = "timed out waiting for the board apply"
        finally:
            await bot.close()
            task.cancel()
    if "error" in result:
        print("FAILED:", result["error"])
        return 1
    print(result["ok"])
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main("--apply" in sys.argv)))
