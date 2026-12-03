"""New-member gate for AlpenglowVGC (Cayden, 2026-12-02).

A persistent button in #gga-profile-setup opens one form: Golf+ username
+ tour(s). The bot verifies the name exactly against Golf+ (src/golfplus),
saves the profile (Golf+ username + Pro handicap + tours) and hands out
ProTour and/or Accessible plus Teams. New members see only #start-here,
#server-rules and #gga-profile-setup until verified; the channel locks are
applied by setup_gate.py (one-time, REST) and the map lives in
src/gate_config.py.

Re-verifying updates the profile and grants any newly picked tour roles —
roles are never removed (a member keeps every role once acquired).
"""
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from src import db
from src import gate_config as gc
from src import golfplus
from src.cogs import common
from src.cogs.profile import MAX_HANDLE_LEN, clean_handle


def status_message(status: str, name: str) -> str:
    """User-facing text for a verification outcome. Pure function."""
    if status == golfplus.NOT_FOUND:
        return (
            f"❌ No Golf+ player named **{name}** — check the spelling "
            "(it has to match your in-game name exactly) and try again."
        )
    if status == golfplus.AMBIGUOUS:
        return (
            f"❌ More than one Golf+ player is named **{name}** — ask a crew "
            "member to verify you by hand."
        )
    return (
        "❌ Golf+ didn't answer — try again in a bit. "
        "If it keeps failing, ask a crew member."
    )


def success_message(username: str, handicap: float | None,
                    granted: list[str], already: list[str],
                    failed: list[str]) -> str:
    """User-facing text for a successful verification. Pure function."""
    tours = ", ".join(
        gc.TOUR_LABEL[t] for t in ("protour", "ggaccessible")
        if gc.TOUR_ROLE[t] in granted + already
    ) or "—"
    lines = [
        f"✅ Verified as **{username}** "
        f"(Golf+ Pro handicap {golfplus.display_handicap(handicap)}) — "
        f"tour(s): {tours}."
    ]
    roles = granted + already
    if roles:
        lines.append(f"Your roles: {', '.join(f'**{r}**' for r in roles)}.")
    if failed:
        lines.append(
            "⚠️ I couldn't hand out "
            + ", ".join(f"**{r}**" for r in failed)
            + " — an admin should move my role above the gate roles in "
            "Server Settings → Roles, then you can re-verify."
        )
    lines.append("Welcome to Alpenglow VGC! ⛳")
    return "\n".join(lines)


async def grant_gate_roles(guild: discord.Guild, member: discord.Member,
                           role_names: list[str]) -> tuple[list[str], list[str], list[str]]:
    """Grant gate roles (creating them when missing).

    Returns (granted, already_had, failed). A role the bot can't manage
    (Forbidden — its role sits too low) lands in `failed` with no exception.
    """
    granted, already, failed = [], [], []
    for name in role_names:
        role = discord.utils.get(guild.roles, name=name)
        if role is None:
            try:
                role = await guild.create_role(
                    name=name,
                    permissions=discord.Permissions.none(),
                    reason="New-member gate role (auto-created)",
                )
            except discord.Forbidden:
                failed.append(name)
                continue
        if role in member.roles:
            already.append(name)
            continue
        try:
            await member.add_roles(role)
            granted.append(name)
        except discord.Forbidden:
            failed.append(name)
    return granted, already, failed


async def handle_verification(interaction: discord.Interaction,
                              username: str, tours: list[str]) -> None:
    """Verify one member's Golf+ username and grant their roles.

    Called by the gate modal; kept separate from the modal so tests can
    drive it with fake interactions.
    """
    clean = clean_handle(username)
    if clean is None:
        await interaction.response.send_message(
            f"❌ That doesn't look like a Golf+ username — "
            f"keep it to 1–{MAX_HANDLE_LEN} characters.",
            ephemeral=True,
        )
        return
    picked = gc.validate_tours(tours)
    if picked is None:
        await interaction.response.send_message(
            "❌ Pick at least one tour — ProTour, GGAccessible, or both.",
            ephemeral=True,
        )
        return
    await interaction.response.defer(ephemeral=True)
    async with aiohttp.ClientSession() as session:
        result = await golfplus.verify_username(session, clean)
    if result.status != golfplus.OK:
        await interaction.followup.send(
            status_message(result.status, clean), ephemeral=True)
        return
    member = interaction.user
    db_path = interaction.client.db_path
    await db.upsert_player(db_path, str(member.id),
                           member.display_name[:80])
    await db.set_golfplus_handle(db_path, str(member.id),
                                 result.user["username"])
    await db.save_gate_profile(
        db_path, str(member.id), result.user["username"],
        int(result.user["userId"]), result.handicap, picked)
    role_names = gc.roles_for_tours(picked)
    granted, already, failed = await grant_gate_roles(
        interaction.guild, member, role_names)
    await interaction.followup.send(
        success_message(result.user["username"], result.handicap,
                        granted, already, failed),
        ephemeral=True,
    )


class GateModal(discord.ui.Modal, title="Verify your Golf+ account"):
    """One form: Golf+ username + tour(s).

    Both fields sit inside discord.ui.Label — Discord's current modal
    rules require selects AND text inputs in a modal to be Label-wrapped,
    not bare ActionRows. (The first version sent them in ActionRows and
    Discord rejected the modal, so the button timed out with "The
    application didn't respond in time" — Cayden, 2026-12-02.)
    """

    def __init__(self):
        super().__init__()
        self.username = discord.ui.TextInput(
            placeholder="Exactly as it appears in-game",
            max_length=MAX_HANDLE_LEN,
        )
        self.tours = discord.ui.Select(
            placeholder="Pick your tour(s)…",
            min_values=1,
            max_values=2,
            options=[
                discord.SelectOption(
                    label="ProTour", value="protour",
                    description="No handicap — the scratch tour"),
                discord.SelectOption(
                    label="GGAccessible", value="ggaccessible",
                    description="Handicap-based — graduate to ProTour when ready"),
            ],
        )
        self.add_item(discord.ui.Label(text="Golf+ username",
                                       component=self.username))
        self.add_item(discord.ui.Label(
            text="Pick your tour(s)",
            description="ProTour, GGAccessible, or both",
            component=self.tours))

    async def on_submit(self, interaction: discord.Interaction):
        await handle_verification(interaction, self.username.value,
                                  list(self.tours.values))


class GateButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label=gc.GATE_BUTTON_LABEL,
            style=discord.ButtonStyle.primary,
            custom_id=gc.GATE_BUTTON_CUSTOM_ID,
        )

    async def callback(self, interaction: discord.Interaction):
        try:
            await interaction.response.send_modal(GateModal())
        except Exception:
            # If the modal can't open, say so instead of timing out
            # silently — the member can retry, and the failure is visible.
            try:
                await interaction.response.send_message(
                    "❌ That didn't open — tap the button again. If it keeps "
                    "failing, tell a crew member.",
                    ephemeral=True,
                )
            except Exception:
                pass


class GateButtonView(discord.ui.View):
    """Persistent button view, re-attached on every startup (cog_load)."""

    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(GateButton())


class Gate(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        # Re-attach the persistent profile-setup button after a restart.
        self.bot.add_view(GateButtonView())

    @app_commands.command(
        name="gate_status",
        description="Show who's verified through the new-member gate",
    )
    async def gate_status(self, interaction: discord.Interaction):
        if not await common.require_admin(interaction):
            return
        profiles = await db.list_gate_profiles(self.bot.db_path)
        if not profiles:
            await interaction.response.send_message(
                "Nobody has verified through the gate yet.", ephemeral=True)
            return
        lines = [f"**Verified members ({len(profiles)}):**"]
        for p in profiles:
            tours = ", ".join(gc.TOUR_LABEL.get(t, t) for t in p["tours"])
            lines.append(
                f"• <@{p['discord_id']}> — **{p['golf_username']}** "
                f"(Pro {golfplus.display_handicap(p['pro_handicap'])}) — {tours}"
            )
        await interaction.response.send_message("\n".join(lines), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Gate(bot))
