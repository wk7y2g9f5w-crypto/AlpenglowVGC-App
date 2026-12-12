"""Fifteen-minute Squabbit score poll (Cayden, 2026-12-11)."""
from discord.ext import commands, tasks

from src import leaderboard_render, squabbit


class SquabbitSync(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        if not self.squabbit_loop.is_running():
            self.squabbit_loop.start()

    async def cog_unload(self):
        self.squabbit_loop.cancel()

    @tasks.loop(minutes=15)
    async def squabbit_loop(self):
        # discord.ext.tasks runs the first iteration immediately after
        # before_loop, so this is both the startup poll and the timer.
        try:
            results = await squabbit.sync_all_squabbit(self.bot.db_path)
        except Exception as exc:  # the loop itself must survive
            print(f"Squabbit poll failed: {type(exc).__name__}: {exc}")
            return
        for result in results:
            print(f"Squabbit poll: {result}")
            if not result.get("error"):
                try:
                    await leaderboard_render.refresh_leaderboard(
                        self.bot, self.bot.db_path, result["tournament_id"])
                except Exception as exc:
                    print(f"Squabbit board refresh failed: {exc}")

    @squabbit_loop.before_loop
    async def _wait_until_ready(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(SquabbitSync(bot))
