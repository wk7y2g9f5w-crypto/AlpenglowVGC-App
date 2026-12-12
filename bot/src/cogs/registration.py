"""Automatic registration in Discord: /roster + legacy buttons.

Registration matches the app (Cayden 2026-12-11): there are no
/register or /unregister commands and new posts carry no Register
button. ProTour placement, a Golf+ name (GGAccessible), or a GGA
Teams roster spot decides eligibility via db.sync_automatic_
registrations; historical events are unchanged. Buttons on
already-posted messages only re-run that sync and report the result
— they can never manually add an ineligible player or remove an
eligible one.
"""
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from src import db
from src.cogs.common import (
    active_tournament_autocomplete,
    automatic_eligibility_text,
    resolve_tournament,
    sync_and_is_registered,
)


async def handle_legacy_register_button(
        interaction: discord.Interaction, tournament_id: int) -> None:
    """Persistent handler for Register buttons posted before automatic
    registration. Syncs the rules; never registers/unregisters by hand."""
    db_path = interaction.client.db_path
    t = await db.get_tournament(db_path, tournament_id)
    if not t or t["guild_id"] != str(interaction.guild_id):
        await interaction.response.send_message(
            "❌ That tournament wasn't found in this server.", ephemeral=True
        )
        return
    registered = await sync_and_is_registered(
        db_path, t, str(interaction.user.id))
    if db.tournament_is_historical(t):
        await interaction.response.send_message(
            f"**{t['name']}** has ended, so its roster is historical. "
            "Registration is automatic now — there is no button to tap "
            "for current or future events.",
            ephemeral=True,
        )
        return
    if registered:
        await interaction.response.send_message(
            f"✅ You're automatically registered for **{t['name']}** — "
            "no sign-up step needed. Grab a tee time with "
            "`/tee_time create` or join one via `/tee_times`.",
            ephemeral=True,
        )
    else:
        await interaction.response.send_message(
            f"Registration for **{t['name']}** is automatic, and you're "
            "not currently eligible. This event is for "
            f"{automatic_eligibility_text(t)}.",
            ephemeral=True,
        )


class Registration(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(
        name="roster",
        description="Show automatically registered players")
    @app_commands.autocomplete(tournament=active_tournament_autocomplete)
    @app_commands.describe(tournament="Defaults to the single active tournament")
    async def roster(self, interaction: discord.Interaction,
                     tournament: Optional[int] = None):
        t, err = await resolve_tournament(
            interaction, tournament, ["registration_open", "in_progress", "completed"]
        )
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        # Current/future rosters always reflect the automatic rules;
        # the sync itself leaves historical events untouched.
        await db.sync_automatic_registrations(
            self.bot.db_path, tournament_id=t["id"])
        roster = await db.get_roster(self.bot.db_path, t["id"])
        embed = discord.Embed(
            title=f"📋 {t['name']} — Roster ({len(roster)})",
            color=0x1B6CA8,
        )
        if roster:
            lines = [f"{i}. {db.display_name_of(p, p['discord_id'])}"
                     for i, p in enumerate(roster[:50], start=1)]
            embed.description = "\n".join(lines)
            if len(roster) > 50:
                embed.set_footer(text=f"…and {len(roster) - 50} more")
        else:
            embed.description = (
                "Nobody is automatically registered yet. This event is "
                f"for {automatic_eligibility_text(t)}.")
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Registration(bot))
