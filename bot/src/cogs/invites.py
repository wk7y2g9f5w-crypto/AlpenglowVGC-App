"""GGA invite tracking + live inviters leaderboard (Cayden, 2026-12-14).

His rules:
- Clean start when live: everyone at zero, no historical invite uses
  credited. The startup baseline only snapshots current uses.
- When someone joins GGA, work out whose invite link they used by
  diffing the invite list against the last snapshot, and remember it.
- A credit counts ONLY once that person verifies through the gate.
  Never verify = no credit (the leaderboard query joins gate_profiles).
  The board also shows each inviter's pending count on the same line —
  invites attributed but not yet verified (Cayden, 2026-12-19).
- Leave/rejoin still counts once; unknown joins stay uncredited and are
  never guessed at (vanity URL, no diff, or more than one invite
  changed = unknown).
- Admins can correct the inviter or remove a credit, with the member's
  gate "heard from" answer shown. A removal sticks — a later rejoin
  never silently re-credits anyone.
- The leaderboard is ONE Discord message edited in place, refreshed
  right away when a credit changes (gate verification, admin
  correction/removal) and on a 15-minute loop, like the gate board.

GGA only: the commands are guild-scoped to GGA and the listeners ignore
every other guild. Tracking needs two things the code cannot grant
itself, and says so plainly instead of dying or guessing:
- the privileged Server Members intent (bot.py falls back to default
  intents when the portal has it off, so the rest of the bot still runs);
- the Manage Server (Manage Guild) permission to list invites.
/invite-status reports which of those is missing and exactly where to
turn it on. Nothing here changes Discord permissions or roles.

Joins while the bot is down are honest unknowns: every startup
re-baselines current invite uses without crediting anyone, so a use
that changed while down can never be pinned on the next joiner.
Persisted attributions are untouched by restarts.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks

from src import db
from src import gate_config as gc
from src.cogs.gate import _chunk_lines, _is_gate_admin

log = logging.getLogger(__name__)

GGA_GUILD_ID = int(gc.GGA_GUILD_ID)
BOARD_TOP = 20

# A deleted invite only counts as "the one that disappeared" for a join
# when the delete was recent — a single-use invite an admin deleted
# hours ago must not collect credit for an unrelated vanity join.
_DELETED_WINDOW = timedelta(minutes=15)

INTENT_HELP = (
    "Invite tracking is INACTIVE: the Server Members intent is off, so "
    "Discord never tells the bot someone joined. To turn it on: Discord "
    "Developer Portal → this app → Bot → Privileged Gateway Intents → "
    "Server Members Intent, then restart/redeploy the bot. Everything "
    "else in the bot keeps working either way."
)
MANAGE_GUILD_HELP = (
    "Invite tracking is INACTIVE: the bot needs the Manage Server "
    "(Manage Guild) permission in GGA to see the invite list. Grant it "
    "to the bot's role in Server Settings → Roles; tracking baselines "
    "itself within 15 minutes (uses before that are not credited)."
)


def invite_snapshot(invite) -> dict:
    """One discord Invite as the plain dict the DB/diff use."""
    inviter = getattr(invite, "inviter", None)
    return {
        "code": invite.code,
        "inviter_id": str(inviter.id) if inviter is not None else None,
        "inviter_name": (getattr(inviter, "display_name", None)
                         or getattr(inviter, "name", None))
        if inviter is not None else None,
        "uses": int(getattr(invite, "uses", 0) or 0),
        "max_uses": int(getattr(invite, "max_uses", 0) or 0),
    }


def _recently_deleted(row, now) -> bool:
    raw = row.get("deleted_at")
    if not raw:
        return True  # no delete event seen — it just vanished from the list
    try:
        deleted = datetime.fromisoformat(raw)
    except (ValueError, TypeError):
        return False
    if deleted.tzinfo is None:
        deleted = deleted.replace(tzinfo=timezone.utc)
    return now - deleted <= _DELETED_WINDOW


def diff_invites(old: dict, new: list, now=None) -> dict | None:
    """The invite a join used, or None when it can't be known honestly.

    old is the cached snapshot keyed by code; new is the freshly fetched
    list of snapshot dicts. Candidates: an invite whose uses went up, a
    brand-new invite that already has uses, or an invite that
    disappeared on its last allowed use (the single-use case — Discord
    deletes it when consumed). Exactly one candidate with a known
    inviter attributes the join; zero (vanity URL, no diff) or several
    (ambiguous) return None — never a guess.
    """
    now = now or datetime.now(timezone.utc)
    candidates = []
    new_codes = set()
    for inv in new:
        new_codes.add(inv["code"])
        before = old.get(inv["code"])
        if before is None:
            if inv["uses"] > 0:
                candidates.append(inv)
        elif inv["uses"] > int(before.get("uses") or 0):
            candidates.append(inv)
    for code, before in old.items():
        if code in new_codes:
            continue
        max_uses = int(before.get("max_uses") or 0)
        uses = int(before.get("uses") or 0)
        if (max_uses > 0 and uses + 1 >= max_uses
                and _recently_deleted(before, now)):
            candidates.append({
                "code": code,
                "inviter_id": before.get("inviter_id"),
                "inviter_name": before.get("inviter_name"),
                "uses": uses + 1,
                "max_uses": max_uses,
            })
    if len(candidates) == 1 and candidates[0].get("inviter_id"):
        return candidates[0]
    return None


# ------------------------------ live board ---------------------------------

def render_invite_leaderboard(rows) -> str:
    """Board text for the live inviters message. Pure function.

    Names, never mentions — posting or editing the board pings nobody.
    Each line shows the player's verified count first, then how many
    of their invites are still pending gate verification (Cayden,
    2026-12-19). The empty state means no verified AND no pending
    attributions — a pending-only board still lists its players.
    """
    lines = [
        "**🏆 GGA Inviters Leaderboard**",
        "Credit counts once the person you invited verifies through "
        "the gate. Pending invites are still waiting on verification.",
        "",
    ]
    if not rows:
        lines.append("No invites yet — everyone starts at zero. "
                     "Bring someone in! ⛳")
        return "\n".join(lines)
    for i, row in enumerate(rows[:BOARD_TOP], start=1):
        name = discord.utils.escape_markdown(str(row["display_name"]))
        verified = int(row["verified_count"])
        pending = int(row.get("pending_count") or 0)
        lines.append(f"{i}. **{name}** — {verified} verified "
                     f"· {pending} pending")
    total = sum(int(r["verified_count"]) for r in rows)
    pending_total = sum(int(r.get("pending_count") or 0) for r in rows)
    lines.append("")
    lines.append(f"{total} verified {'member' if total == 1 else 'members'}"
                 f" invited in total"
                 + (f" · {pending_total} pending verification"
                    if pending_total else "")
                 + (f" · top {BOARD_TOP} shown" if len(rows) > BOARD_TOP
                    else ""))
    return "\n".join(lines)


def _short_date(raw) -> str:
    """'2026-12-29T21:41:01+00:00' -> 'Dec 29, 2026'. An unparseable
    stored value falls back to its first 10 chars rather than dying."""
    try:
        when = datetime.fromisoformat(str(raw))
    except (ValueError, TypeError):
        return str(raw)[:10]
    return when.strftime("%b %d, %Y")


def render_pending_invites(rows) -> list[str]:
    """Lines for /list-pending (Cayden, 2026-12-29): one line per
    pending member — the member, who invited them, and when they
    joined. Newest first is list_pending_invites' ordering, kept.
    Mentions are wanted here, unlike the public board: the list is
    ephemeral and admin-only, and a mention is how an admin finds
    the member."""
    lines = [f"**Pending invites ({len(rows)}):**"]
    for row in rows:
        lines.append(
            f"• <@{row['member_id']}> — invited by "
            f"<@{row['inviter_id']}> · joined "
            f"{_short_date(row['joined_at'])}")
    return lines


async def refresh_invite_board(bot, guild) -> str:
    """Re-render the GGA inviters board, editing its one message in place.

    Same contract as the gate board: a deleted message is re-posted in
    the same channel, a deleted channel clears the stored location so
    /post-invite-leaderboard can post it again. No board posted yet is a
    quiet no-op, so verification/corrections can call this blindly.
    """
    if guild is None or int(guild.id) != GGA_GUILD_ID:
        return "invite tracking is GGA-only"
    db_path = bot.db_path
    row = await db.get_invite_board(db_path, guild.id)
    if row is None:
        return "no board posted yet"
    rows = await db.invite_leaderboard(db_path, guild.id)
    text = render_invite_leaderboard(rows)
    channel = guild.get_channel(int(row["channel_id"]))
    if channel is None:
        try:
            channel = await guild.fetch_channel(int(row["channel_id"]))
        except (discord.NotFound, discord.Forbidden):
            await db.clear_invite_board(db_path, guild.id)
            return ("board channel is gone — run "
                    "/post-invite-leaderboard again")
    try:
        message = await channel.fetch_message(int(row["message_id"]))
    except (discord.NotFound, discord.Forbidden):
        message = await channel.send(
            text, allowed_mentions=discord.AllowedMentions.none())
        await db.set_invite_board(db_path, guild.id, channel.id, message.id)
        return f"board re-posted in {channel.mention}"
    await message.edit(content=text,
                       allowed_mentions=discord.AllowedMentions.none())
    return f"board updated in {channel.mention}"


async def tracking_status_text(bot, guild) -> str:
    """Admin-facing tracking state, live checks first, then the DB row."""
    intents = getattr(bot, "intents", None)
    if intents is not None and not getattr(intents, "members", False):
        return INTENT_HELP
    me = getattr(guild, "me", None) if guild is not None else None
    perms = getattr(me, "guild_permissions", None)
    if perms is not None and not perms.manage_guild:
        return MANAGE_GUILD_HELP
    row = await db.get_invite_tracking_status(bot.db_path, GGA_GUILD_ID)
    if row is None:
        return ("Invite tracking has not baselined yet — it does so at "
                "startup and retries every 15 minutes.")
    if row["status"] == "active":
        return (f"Invite tracking is ACTIVE ({row['detail']}). "
                "Credits count once the invited member verifies "
                "through the gate.")
    if row["status"] == "intent_missing":
        return INTENT_HELP
    if row["status"] == "manage_guild_missing":
        return MANAGE_GUILD_HELP
    return (f"Invite tracking is not active ({row['status']}: "
            f"{row['detail']}). It retries every 15 minutes.")


class Invites(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # One lock for every join/invite event: concurrent joins are
        # diffed one at a time against the snapshot the previous join
        # left behind, never against the same stale snapshot.
        self._lock = asyncio.Lock()
        self._baselined = False

    async def cog_load(self):
        if not self.invite_loop.is_running():
            self.invite_loop.start()

    async def cog_unload(self):
        self.invite_loop.cancel()

    @tasks.loop(minutes=15)
    async def invite_loop(self):
        """Baseline once (retrying until it works), keep the board live."""
        try:
            guild = self.bot.get_guild(GGA_GUILD_ID)
            if guild is None:
                await db.set_invite_tracking_status(
                    self.bot.db_path, GGA_GUILD_ID, "not_in_guild",
                    "the bot is not in the GGA guild")
                return
            if not self._baselined:
                async with self._lock:
                    self._baselined = await self.baseline(guild)
            await refresh_invite_board(self.bot, guild)
        except Exception:
            log.exception("invite tracking loop failed")

    @invite_loop.before_loop
    async def _invite_wait(self):
        await self.bot.wait_until_ready()

    async def baseline(self, guild) -> bool:
        """Snapshot current invites WITHOUT crediting anyone.

        This is the clean start, and the honest restart: uses that
        changed while the bot was down become the new baseline, never
        credit for whoever joins next. Returns True when tracking is
        live. Missing intent/permission is persisted and logged clearly
        — never raised, the rest of the bot keeps running.
        """
        intents = getattr(self.bot, "intents", None)
        if intents is not None and not getattr(intents, "members", False):
            await db.set_invite_tracking_status(
                self.bot.db_path, guild.id, "intent_missing", INTENT_HELP)
            log.warning(INTENT_HELP)
            print(INTENT_HELP)
            return False
        try:
            invites = await guild.invites()
        except discord.Forbidden:
            await db.set_invite_tracking_status(
                self.bot.db_path, guild.id, "manage_guild_missing",
                MANAGE_GUILD_HELP)
            log.warning(MANAGE_GUILD_HELP)
            print(MANAGE_GUILD_HELP)
            return False
        except discord.HTTPException as e:
            await db.set_invite_tracking_status(
                self.bot.db_path, guild.id, "error", str(e))
            log.warning("invite baseline failed: %s", e)
            return False
        snapshots = [invite_snapshot(i) for i in invites]
        await db.replace_invite_cache(self.bot.db_path, guild.id, snapshots)
        await db.set_invite_tracking_status(
            self.bot.db_path, guild.id, "active",
            f"baselined {len(snapshots)} invites, no historical uses "
            "credited")
        log.info("invite tracking active: baselined %d GGA invites",
                 len(snapshots))
        return True

    async def handle_join(self, member):
        """Attribute one GGA join (or record it unknown). Testable core
        of on_member_join; returns the credited invite dict or None."""
        guild = getattr(member, "guild", None)
        if guild is None or int(guild.id) != GGA_GUILD_ID:
            return None
        if getattr(member, "bot", False):
            return None
        async with self._lock:
            if not self._baselined:
                # A join raced the startup baseline: baseline first, so
                # this join's use is already in the snapshot and lands
                # honest-unknown rather than guessed.
                self._baselined = await self.baseline(guild)
                if not self._baselined:
                    await db.record_invite_join(
                        self.bot.db_path, guild.id, member.id)
                    return None
            try:
                fetched = [invite_snapshot(i) for i in await guild.invites()]
            except discord.Forbidden:
                await db.set_invite_tracking_status(
                    self.bot.db_path, guild.id, "manage_guild_missing",
                    MANAGE_GUILD_HELP)
                self._baselined = False
                log.warning(MANAGE_GUILD_HELP)
                await db.record_invite_join(
                    self.bot.db_path, guild.id, member.id)
                return None
            except discord.HTTPException as e:
                log.warning("invite fetch on join failed: %s", e)
                await db.record_invite_join(
                    self.bot.db_path, guild.id, member.id)
                return None
            old = await db.get_invite_cache(self.bot.db_path, guild.id)
            used = diff_invites(old, fetched)
            # The fetched list is the new truth even for a rejoin or an
            # unknown — a stale snapshot would poison the next diff.
            await db.replace_invite_cache(self.bot.db_path, guild.id, fetched)
            if used is not None and str(used["inviter_id"]) == str(member.id):
                used = None  # nobody invites themselves
            recorded = await db.record_invite_join(
                self.bot.db_path, guild.id, member.id,
                inviter_id=used["inviter_id"] if used else None,
                inviter_name=used["inviter_name"] if used else None,
                invite_code=used["code"] if used else None)
            # A rejoin (row already there) credits nobody new.
            return used if recorded else None

    @commands.Cog.listener()
    async def on_member_join(self, member):
        try:
            await self.handle_join(member)
        except Exception:
            log.exception("invite tracking failed for join of %s",
                          getattr(member, "id", "?"))

    @commands.Cog.listener()
    async def on_invite_create(self, invite):
        guild = getattr(invite, "guild", None)
        if guild is None or int(guild.id) != GGA_GUILD_ID:
            return
        async with self._lock:
            await db.upsert_invite_cache(
                self.bot.db_path, guild.id, invite_snapshot(invite))

    @commands.Cog.listener()
    async def on_invite_delete(self, invite):
        guild = getattr(invite, "guild", None)
        if guild is None or int(guild.id) != GGA_GUILD_ID:
            return
        async with self._lock:
            # Kept, not dropped: a consumed single-use invite's delete
            # can land before the join it caused (see db.mark_invite_deleted).
            await db.mark_invite_deleted(
                self.bot.db_path, guild.id, invite.code)

    # ------------------------------ commands ------------------------------
    async def _admin(self, interaction) -> bool:
        if (interaction.guild is None
                or int(interaction.guild.id) != GGA_GUILD_ID):
            await interaction.response.send_message(
                "Invite tracking is GGA-only.", ephemeral=True)
            return False
        return await _is_gate_admin(interaction, gc.GGA_CONFIG)

    async def _refresh_note(self, guild) -> str:
        try:
            return await refresh_invite_board(self.bot, guild)
        except Exception:
            log.exception("invite board refresh failed")
            return "board refresh failed (the 15-minute loop will retry)"

    async def _heard_from_note(self, guild, member_id) -> str:
        profile = await db.get_gate_profile(
            self.bot.db_path, guild.id, str(member_id))
        if profile is None:
            return "They have not verified through the gate yet."
        heard = (profile.get("heard_from") or "").strip()
        return (f'Gate "heard from": "{heard}".' if heard
                else 'Verified, but no gate "heard from" on file.')

    @app_commands.command(
        name="post-invite-leaderboard",
        description="Post the live inviters leaderboard here (admins only)",
    )
    @app_commands.guilds(discord.Object(id=GGA_GUILD_ID))
    async def post_invite_leaderboard(self,
                                      interaction: discord.Interaction):
        if not await self._admin(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        # Reset/repost: one board message ever — the old one goes away
        # best-effort, then the board lives in this channel.
        row = await db.get_invite_board(self.bot.db_path, guild.id)
        if row is not None:
            try:
                channel = guild.get_channel(int(row["channel_id"]))
                if channel is not None:
                    old = await channel.fetch_message(int(row["message_id"]))
                    await old.delete()
            except (discord.NotFound, discord.Forbidden,
                    discord.HTTPException):
                pass
        rows = await db.invite_leaderboard(self.bot.db_path, guild.id)
        try:
            message = await interaction.channel.send(
                render_invite_leaderboard(rows),
                allowed_mentions=discord.AllowedMentions.none())
        except discord.Forbidden:
            await interaction.followup.send(
                "❌ I can't post in this channel — I need View Channel "
                "and Send Messages here.", ephemeral=True)
            return
        await db.set_invite_board(self.bot.db_path, guild.id,
                                  interaction.channel.id, message.id)
        status = await tracking_status_text(self.bot, guild)
        await interaction.followup.send(
            f"✅ Inviters leaderboard is live in "
            f"{interaction.channel.mention} — it updates in place when "
            f"someone verifies or a credit is corrected, and every 15 "
            f"minutes.\n{status}", ephemeral=True)

    @app_commands.command(
        name="invite-credit",
        description="Credit an inviter for a member (admins only)",
    )
    @app_commands.guilds(discord.Object(id=GGA_GUILD_ID))
    @app_commands.describe(member="The member who joined",
                           inviter="Who gets the credit")
    async def invite_credit(self, interaction: discord.Interaction,
                            member: discord.Member,
                            inviter: discord.Member):
        if not await self._admin(interaction):
            return
        if member.bot or inviter.bot:
            await interaction.response.send_message(
                "❌ Bots don't earn or carry invite credit.",
                ephemeral=True)
            return
        if member.id == inviter.id:
            await interaction.response.send_message(
                "❌ Nobody invites themselves.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        await db.set_invite_credit(self.bot.db_path, guild.id, member.id,
                                   inviter.id, inviter.display_name)
        note = await self._refresh_note(guild)
        heard = await self._heard_from_note(guild, member.id)
        await interaction.followup.send(
            f"✅ **{inviter.display_name}** is credited for "
            f"**{member.display_name}** (counts once they are "
            f"gate-verified). {heard} Board: {note}.", ephemeral=True)

    @app_commands.command(
        name="invite-uncredit",
        description="Remove invite credit for a member (admins only)",
    )
    @app_commands.guilds(discord.Object(id=GGA_GUILD_ID))
    @app_commands.describe(member="The member whose credit is removed")
    async def invite_uncredit(self, interaction: discord.Interaction,
                              member: discord.Member):
        if not await self._admin(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        await db.remove_invite_credit(self.bot.db_path, guild.id, member.id)
        note = await self._refresh_note(guild)
        heard = await self._heard_from_note(guild, member.id)
        await interaction.followup.send(
            f"✅ Nobody is credited for **{member.display_name}** — a "
            f"rejoin won't re-credit anyone unless an admin sets it "
            f"again. {heard} Board: {note}.", ephemeral=True)

    @app_commands.command(
        name="invite-status",
        description="Invite tracking state, or one member's credit (admins)",
    )
    @app_commands.guilds(discord.Object(id=GGA_GUILD_ID))
    @app_commands.describe(member="Optional: show this member's credit")
    async def invite_status(self, interaction: discord.Interaction,
                            member: discord.Member | None = None):
        if not await self._admin(interaction):
            return
        guild = interaction.guild
        lines = [await tracking_status_text(self.bot, guild)]
        if member is not None:
            row = await db.get_invite_attribution(
                self.bot.db_path, guild.id, member.id)
            if row is None:
                lines.append(
                    f"**{member.display_name}**: no tracked join (joined "
                    "before tracking, or while the bot was down) — "
                    "/invite-credit can set one.")
            elif row["inviter_id"]:
                lines.append(
                    f"**{member.display_name}**: credited to "
                    f"**{row['inviter_name'] or row['inviter_id']}** "
                    f"({row['source']}"
                    + (f", invite {row['invite_code']}"
                       if row["invite_code"] else "") + ").")
            else:
                lines.append(
                    f"**{member.display_name}**: no credit "
                    f"({'removed by an admin' if row['source'] == 'admin_removed' else 'unknown invite'}).")
            lines.append(await self._heard_from_note(guild, member.id))
        await interaction.response.send_message(
            "\n".join(lines), ephemeral=True)

    @app_commands.command(
        name="list-pending",
        description="List invited members not yet gate-verified (admins only)",
    )
    @app_commands.guilds(discord.Object(id=GGA_GUILD_ID))
    async def list_pending(self, interaction: discord.Interaction):
        if not await self._admin(interaction):
            return
        rows = await db.list_pending_invites(
            self.bot.db_path, interaction.guild.id)
        if not rows:
            await interaction.response.send_message(
                "No pending invites — everyone with a tracked inviter "
                "has verified through the gate. 🎉", ephemeral=True)
            return
        # A long pending list outgrows Discord's 2000-char message
        # limit the same way /gate_status did (fixed 2026-12-29) —
        # defer, then send in line-boundary chunks via followups.
        await interaction.response.defer(ephemeral=True)
        for chunk in _chunk_lines(render_pending_invites(rows)):
            await interaction.followup.send(chunk, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Invites(bot))
