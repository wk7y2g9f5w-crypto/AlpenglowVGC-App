"""New-member gate for AlpenglowVGC (Cayden, 2026-12-02; form v2 2026-12-03).

A persistent button in #gga-profile-setup opens one form: Golf+ username,
first name, where they heard about us, age, and one typed timezone box
(form v3, Cayden 2027-01-01 — the timezone list + typed-other pair
merged into the single box, freeing the fifth field for the first name).
The bot verifies the name exactly against Golf+ (src/golfplus),
saves the profile (Golf+ username + Pro handicap + tours + form answers).
The handicap still places them on paper — 5 or better places ProTour and
Accessible, anything else Accessible — and that placement is recorded in
the profile, but the bot hands out NO roles (Cayden, 2026-12-22: league
roles are assigned manually by admins from now on).
New members see only #start-here, #server-rules and #gga-profile-setup
until verified; the channel locks are applied by setup_gate.py (one-time,
REST) and the map lives in src/gate_config.py.

Re-verifying updates the profile (including the form answers). It never
grants or removes roles.

/verify-member (admins only, Cayden 2026-12-23) is the by-hand escape
hatch for a member the Golf+ lookup can never find — a Golf+ profile
that exists but is missing from Golf+'s username-search index. It saves
the same profile from admin-supplied username + handicap, minus the
lookup-dependent steps (see handle_manual_verification).

The live board: /post-gate-status creates #gate-status (admin-only,
Welcome category) and posts one message the bot keeps updated — new
signups on top for 3 days, then the alphabetical list. The board refreshes
whenever someone verifies and every 15 minutes.

Guild-aware (Cayden, 2026-12-04 — the gate goes live in GGA too): every
place that touches role names, tour labels, the gate message, or the
board admin roles resolves its config from the interaction's guild via
gc.get_config(guild.id). The persistent button view is registered once
at cog load, but its callback resolves config per interaction, so the
same button serves both guilds. An unknown guild raises ValueError —
never a silent fall back to Alpenglow.
"""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import logging

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from src import cards
from src import db
from src import gate_config as gc
from src import golfplus
from src.cogs.profile import MAX_HANDLE_LEN, clean_handle

log = logging.getLogger(__name__)


def _guild_config(guild) -> dict:
    """Per-guild gate config for a discord guild object.

    Raises ValueError for a guild the gate doesn't serve (or for no
    guild at all) — the caller must not fall back to Alpenglow.
    """
    if guild is None:
        raise ValueError("gate used outside a guild")
    return gc.get_config(guild.id)


async def _is_gate_admin(interaction, cfg) -> bool:
    """True if the user may run the gate's admin commands in this guild.

    Manage Server passes everywhere; otherwise the user must hold one of
    the guild's board admin roles (Alpenglow: Tournament Admin / Admin /
    Tournament Director; GGA: admin). Deliberately NOT common.require_admin:
    that looks for Alpenglow's "Tournament Admin" role and auto-CREATES it
    when missing — in GGA that would plant a stray role in someone else's
    server, and GGA's "admin" role wouldn't count.
    """
    member = interaction.user
    # A User (DM context) has no guild_permissions; a Member does. Use
    # getattr instead of isinstance so the check stays testable with
    # lightweight fakes.
    perms = getattr(member, "guild_permissions", None)
    if perms is None:
        return False
    if perms.manage_guild:
        return True
    if any(r.name in cfg["gate_status_admin_roles"] for r in member.roles):
        return True
    roles = " / ".join(f"**{r}**" for r in cfg["gate_status_admin_roles"])
    await interaction.response.send_message(
        f"⛔ You need the {roles} role, or the Manage Server permission "
        "to use that command.",
        ephemeral=True,
    )
    return False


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
                    tz_note: str | None = None,
                    config=None, tours=None) -> str:
    """User-facing text for a successful verification. Pure function.

    config is a get_config() dict; None means the Alpenglow config
    (the module's convention — the cog always passes the resolved one).
    tours is the placed tour list recorded on the profile (the handicap
    placement still shows, but no roles are granted — Cayden,
    2026-12-22: admins assign league roles manually).
    """
    cfg = config or gc.ALPENGLOW_CONFIG
    placed = ", ".join(
        cfg["tour_label"][t] for t in ("protour", "ggaccessible")
        if t in (tours or [])
    ) or "—"
    lines = [
        f"✅ Verified as **{username}** "
        f"(Golf+ Pro handicap {golfplus.display_handicap(handicap)}) — "
        f"your handicap places you in: {placed}.",
        "An admin will assign your league roles.",
    ]
    if tz_note:
        lines.append(tz_note)
    lines.append(f"Welcome to {cfg['guild_name']}! ⛳")
    return "\n".join(lines)


def manual_verify_message(member_label: str, username: str,
                          handicap: float | None, config=None,
                          tours=None, updated: bool = False,
                          card_minted: bool = False) -> str:
    """Admin-facing confirmation for a manual verification. Pure.

    config/tours follow success_message's convention. The card note is
    honest about the bypass: the card mints with handicap-only stats
    because the full Golf+ stats/avatar pull needs the lookup this
    command exists to skip.
    """
    cfg = config or gc.ALPENGLOW_CONFIG
    placed = ", ".join(
        cfg["tour_label"][t] for t in ("protour", "ggaccessible")
        if t in (tours or [])
    ) or "—"
    lines = [
        f"✅ Manually verified {member_label} as **{username}** "
        f"(Golf+ Pro handicap {golfplus.display_handicap(handicap)}) — "
        f"placement: {placed}.",
    ]
    if updated:
        lines.append("Their existing gate profile was updated.")
    if card_minted:
        lines.append(
            "Card minted with handicap-only stats — the full Golf+ "
            "stats and avatar pull were skipped (no Golf+ lookup); "
            "the app fills the stats in on a later card refresh.")
    else:
        lines.append(
            "Card mint didn't run — he can mint his card from the app.")
    lines.append("League roles are manual — assign them yourself.")
    return "\n".join(lines)


# ------------------------- gate-status board -------------------------------
# Pure rendering for the live #gate-status board (Cayden, 2026-12-02):
# new signups (first verified within the guild's "new" window) sit in
# their own section, newest first; everyone past that joins the
# alphabetical list. A re-verify never moves a member back to "new" — the
# split uses first_verified_at, not verified_at.

_BOARD_TZ = ZoneInfo("America/Denver")
_BOARD_LIMIT = 1900  # stay under Discord's 2000-char message cap


def _parse_gate_time(raw) -> datetime | None:
    try:
        dt = datetime.fromisoformat(raw)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _first_verified(profile: dict) -> datetime | None:
    return (_parse_gate_time(profile.get("first_verified_at"))
            or _parse_gate_time(profile.get("verified_at")))


def split_gate_profiles(profiles, now: datetime, config=None):
    """(new, old) verified profiles for the board.

    new: first verified within the guild's "new" window, newest first.
    old: everyone else, alphabetical by Golf+ username.
    Profiles with an unparseable date land in old (they never sit in
    "new" forever). config is a get_config() dict; None means Alpenglow.
    """
    cfg = config or gc.ALPENGLOW_CONFIG
    new, old = [], []
    cutoff = now - timedelta(days=cfg["gate_status_new_days"])
    for p in profiles:
        first = _first_verified(p)
        if first is not None and first > cutoff:
            new.append(p)
        else:
            old.append(p)
    new.sort(key=lambda p: _first_verified(p) or now, reverse=True)
    old.sort(key=lambda p: (p.get("golf_username") or "").casefold())
    return new, old


def _board_row(profile: dict, config=None) -> str:
    cfg = config or gc.ALPENGLOW_CONFIG
    tours = ", ".join(cfg["tour_label"].get(t, t) for t in profile["tours"])
    first = _first_verified(profile)
    when = ""
    if first is not None:
        local = first.astimezone(_BOARD_TZ)
        when = f" — {local.strftime('%b')} {local.day}"
    # First name rides along in parens when the member gave one (form
    # v3); profiles saved before it existed just show the Golf+ name.
    first_name = (profile.get("first_name") or "").strip()
    name = f"**{profile['golf_username']}**"
    if first_name:
        name += f" ({first_name})"
    return (
        f"• {name} "
        f"(Pro {golfplus.display_handicap(profile.get('pro_handicap'))})"
        f" — {tours}{when}"
    )


def _append_board_rows(lines, profiles, cfg, more: str) -> None:
    """Append board rows until _BOARD_LIMIT, then one overflow line.

    `more` is a format string taking {n} for the profiles left off.
    Space for that line is reserved while rows are added, so the
    finished board never crosses the limit — the new-signups section
    needs this too, not just the old-members list: a burst of signups
    inside the new window would otherwise push the whole board past
    Discord's 2000-char cap and every refresh would fail.
    """
    for i, p in enumerate(profiles):
        row = _board_row(p, cfg)
        remaining = len(profiles) - i - 1
        tail = len(more.format(n=remaining)) + 1 if remaining else 0
        if sum(len(x) + 1 for x in lines) + len(row) + tail > _BOARD_LIMIT:
            lines.append(more.format(n=len(profiles) - i))
            return
        lines.append(row)


def render_gate_status(profiles, now: datetime, config=None) -> str:
    """Board text for the live #gate-status message. Pure function.

    config is a get_config() dict; None means the Alpenglow config.
    """
    cfg = config or gc.ALPENGLOW_CONFIG
    if not profiles:
        return (
            "**Gate status — verified members (0)**\n\n"
            "Nobody has verified through the gate yet."
        )
    new, old = split_gate_profiles(profiles, now, cfg)
    lines = [f"**Gate status — verified members ({len(profiles)})**"]
    if new:
        lines.append("")
        lines.append(
            f"🆕 **New signups (last {cfg['gate_status_new_days']} days)**")
        _append_board_rows(lines, new, cfg, "…and {n} more new signups")
    if old:
        # Only open the section if its header plus an overflow line
        # still fit; a board already full of new signups keeps the
        # total in its title and /gate_status lists everyone.
        header = ["", "**All members**"]
        overflow = f"…and {len(old)} more verified members"
        if (sum(len(x) + 1 for x in lines)
                + sum(len(x) + 1 for x in header)
                + len(overflow) <= _BOARD_LIMIT):
            lines.extend(header)
            _append_board_rows(
                lines, old, cfg, "…and {n} more verified members")
    return "\n".join(lines)


def gate_status_overwrites(guild, config=None):
    """Channel overwrites for #gate-status: admins only.

    @everyone denied; each admin-ish role present in the guild allowed to
    view; the bot itself allowed to view and send. Returns a dict keyed by
    role/member (discord objects), ready for create_text_channel / edit.
    config is a get_config() dict; None means the Alpenglow config.
    """
    cfg = config or gc.ALPENGLOW_CONFIG
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
    }
    for name in cfg["gate_status_admin_roles"]:
        role = discord.utils.get(guild.roles, name=name)
        if role is not None:
            overwrites[role] = discord.PermissionOverwrite(view_channel=True)
    me = getattr(guild, "me", None)
    if me is not None:
        overwrites[me] = discord.PermissionOverwrite(
            view_channel=True, send_messages=True)
    return overwrites


async def ensure_gate_status_channel(guild, config=None):
    """Find or create the admin-only #gate-status channel.

    Creates it in the Welcome category when it exists, top-level when it
    doesn't. When the channel already exists, merges the board's locks
    into its current overwrites (only the managed entries change).
    config is a get_config() dict; None means the Alpenglow config.
    """
    cfg = config or gc.ALPENGLOW_CONFIG
    channel = discord.utils.get(guild.text_channels,
                                name=cfg["gate_status_channel_name"])
    want = gate_status_overwrites(guild, cfg)
    if channel is not None:
        current = dict(channel.overwrites)
        changed = False
        for target, overwrite in want.items():
            cur = current.get(target)
            if (cur is None
                    or cur.view_channel != overwrite.view_channel
                    or (overwrite.send_messages is not None
                        and cur.send_messages != overwrite.send_messages)):
                current[target] = overwrite
                changed = True
        if changed:
            await channel.edit(overwrites=current,
                               reason="Gate-status board locks")
        return channel
    category = discord.utils.get(guild.categories,
                                 name=cfg["gate_status_category_name"])
    return await guild.create_text_channel(
        cfg["gate_status_channel_name"],
        category=category,
        overwrites=want,
        topic="Live gate-status board — admins only.",
        reason="Gate-status board (admin-only)",
    )


async def refresh_gate_board(bot, guild) -> str:
    """Re-render the board in guild, posting it when it isn't posted yet.

    Returns a short status line for the caller (command reply / log).
    Never raises for a missing channel/message: a deleted message is
    re-posted, a deleted channel clears the stored location so
    /post-gate-status can post it again. Raises ValueError for a guild
    the gate doesn't serve — the board only exists in served guilds.
    """
    cfg = _guild_config(guild)
    db_path = bot.db_path
    row = await db.get_gate_board(db_path, guild.id)
    if row is None:
        return "no board posted yet"
    profiles = await db.list_gate_profiles(db_path, guild.id)
    text = render_gate_status(profiles, datetime.now(timezone.utc), cfg)
    channel = guild.get_channel(int(row["channel_id"]))
    if channel is None:
        try:
            channel = await guild.fetch_channel(int(row["channel_id"]))
        except (discord.NotFound, discord.Forbidden):
            await db.clear_gate_board(db_path, guild.id)
            return "board channel is gone — run /post-gate-status again"
    try:
        message = await channel.fetch_message(int(row["message_id"]))
    except (discord.NotFound, discord.Forbidden):
        message = await channel.send(text)
        await db.set_gate_board(db_path, guild.id, channel.id, message.id)
        return f"board re-posted in {channel.mention}"
    await message.edit(content=text)
    return f"board updated in {channel.mention}"


async def refresh_all_gate_boards(bot) -> None:
    """Refresh the board in every guild that has one posted.

    One guild's failure (unknown guild, deleted channel) is logged and
    skipped — it must never stop the other guilds' boards refreshing.
    """
    for guild in bot.guilds:
        try:
            if await db.get_gate_board(bot.db_path, guild.id) is None:
                continue
            await refresh_gate_board(bot, guild)
        except Exception:
            log.exception("gate-status refresh failed for guild %s",
                          getattr(guild, "id", "?"))


def parse_age(raw) -> int | None:
    """Age from the form (a whole number, 13–100), or None. Pure."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text.isdigit():
        return None
    age = int(text)
    return age if 13 <= age <= 100 else None


async def _store_golfplus_likeness(db_path, guild_id, discord_id: str,
                                   username: str) -> bool:
    """Best-effort: store the player's Golf+ avatar as their card
    likeness (source 'golfplus') -- the automatic first generation
    (Cayden, 2026-12-09). Never raises. Returns True when a
    likeness was stored. Skips when a likeness is already on file
    (a photo they uploaded wins), when the player has a placed
    portrait, or when crew blocked their Golf+ avatar. The portrait
    itself is generated by the API, not here: the likeness is
    marked pending and the API auto-runs it on the next card read
    or mint (Cayden, 2026-12-10 — no crew review step).
    """
    try:
        if await db.has_card_photo(db_path, guild_id, discord_id):
            return False
        if cards.avatar_asset_path(discord_id) is not None:
            return False
        if await db.is_golfplus_portrait_blocked(
                db_path, guild_id, discord_id):
            return False
        async with aiohttp.ClientSession() as session:
            url = await golfplus.fetch_profile_image_url(session, username)
            if not url:
                return False
            downloaded = await golfplus.download_profile_image(
                session, url)
            if downloaded is None:
                return False
        data, content_type = downloaded
        await db.save_card_photo(db_path, guild_id, discord_id, data,
                                 content_type, source="golfplus")
        await db.mark_portrait_pending(db_path, guild_id, discord_id)
        return True
    except Exception:
        return False



async def handle_verification(interaction: discord.Interaction,
                              username: str, first_name: str,
                              heard_from: str, age: str,
                              tz_text: str) -> None:
    """Verify one member's Golf+ username and save their gate profile.

    No roles are granted (Cayden, 2026-12-22): admins assign league
    roles manually. The handicap placement is still recorded on the
    profile (tours), which is what app registration reads.

    Called by the gate modal; kept separate from the modal so tests can
    drive it with fake interactions. The form fields are validated first
    (cheap, before the Golf+ call): first name, heard-from and age are
    required, and the typed timezone must resolve through
    gc.resolve_timezone. Form v3 (Cayden, 2027-01-01) merged the
    timezone dropdown + typed-other pair into the one typed box, so the
    box is the only timezone source: an empty or unresolvable entry is
    refused up front and nothing is saved (in v2 a typed miss only
    warned, because the dropdown was the guaranteed fallback).

    The guild's config is resolved first (raises ValueError for a guild
    the gate doesn't serve) — tour labels and the welcome text
    all come from it, so the same button serves Alpenglow and GGA.
    """
    cfg = _guild_config(interaction.guild)
    clean = clean_handle(username)
    if clean is None:
        await interaction.response.send_message(
            f"❌ That doesn't look like a Golf+ username — "
            f"keep it to 1–{MAX_HANDLE_LEN} characters.",
            ephemeral=True,
        )
        return
    first = (first_name or "").strip()
    if not first:
        await interaction.response.send_message(
            "❌ Tell us your first name — it's what the crew will call you.",
            ephemeral=True,
        )
        return
    heard = (heard_from or "").strip()
    if not heard:
        await interaction.response.send_message(
            "❌ Tell us where you heard about us — one line is enough.",
            ephemeral=True,
        )
        return
    age_years = parse_age(age)
    if age_years is None:
        await interaction.response.send_message(
            "❌ Age needs to be a whole number between 13 and 100.",
            ephemeral=True,
        )
        return
    typed = (tz_text or "").strip()
    if not typed:
        await interaction.response.send_message(
            "❌ Type your timezone — an IANA name like America/Denver, "
            "a city like Denver, or an abbreviation like MST all work.",
            ephemeral=True,
        )
        return
    timezone_name = gc.resolve_timezone(typed)
    if timezone_name is None:
        await interaction.response.send_message(
            f"❌ I couldn't work out the timezone \"{typed}\" — try an "
            "IANA name like America/Denver, a city like Denver, or an "
            "abbreviation like MST.",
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
    # Tours are placed by handicap (Cayden, 2026-12-03): 5 or better
    # gets both, anything else (or no handicap on file) gets Accessible.
    # The placement is recorded on the profile only — no Discord roles
    # are granted anymore (Cayden, 2026-12-22; admins assign manually).
    picked = gc.tours_for_handicap(result.handicap)
    await db.save_gate_profile(
        db_path, interaction.guild.id, str(member.id),
        result.user["username"],
        int(result.user["userId"]), result.handicap, picked,
        heard_from=heard, age=age_years, timezone=timezone_name,
        first_name=first)
    await db.set_timezone(db_path, str(member.id), timezone_name)
    await interaction.followup.send(
        success_message(result.user["username"], result.handicap,
                        config=cfg, tours=picked),
        ephemeral=True,
    )
    # Trading card (Cayden, 2026-12-09): mint on verification,
    # best-effort — a mint failure must never break a verification.
    # Full Golf+ stats are pulled here at mint time, so the card is
    # complete from the start (HASKE23's card minted partial — only
    # the handicap — because the first version skipped this call).
    # Partial (handicap only) is the fallback when Golf+ is
    # unreachable; the API fills it in on the first later mint call.
    try:
        stats = cards.partial_stats(result.handicap)
        try:
            async with aiohttp.ClientSession() as session:
                full = await golfplus.fetch_pro_stats(
                    session, result.user["userId"])
            if full is not None:
                stats = full
        except Exception:
            pass
        await db.mint_player_card(
            db_path, interaction.guild.id, str(member.id),
            result.user["username"], stats=stats)
        # Automatic first generation (Cayden, 2026-12-09): the
        # player's Golf+ avatar becomes their likeness at
        # verification. Best-effort -- a failure here never breaks
        # the verification (the helper never raises).
        await _store_golfplus_likeness(
            db_path, interaction.guild.id, str(member.id),
            result.user["username"])
    except Exception:
        log.warning("card mint failed for %s", member.id, exc_info=True)
    # Live board: a new signup appears on #gate-status right away.
    # Best-effort — a board failure must never break a verification.
    try:
        bot = getattr(interaction, "client", None)
        guild = getattr(interaction, "guild", None)
        if bot is not None and guild is not None:
            await refresh_gate_board(bot, guild)
    except Exception:
        pass
    # GGA inviters leaderboard (Cayden, 2026-12-14): verification is the
    # moment an invite credit starts counting, so the live board edits
    # in place right away. Local import — invites.py imports this module
    # for the admin check. Best-effort, same as above.
    try:
        bot = getattr(interaction, "client", None)
        guild = getattr(interaction, "guild", None)
        if (bot is not None and guild is not None
                and str(guild.id) == gc.GGA_GUILD_ID):
            from src.cogs import invites as invites_mod

            await invites_mod.refresh_invite_board(bot, guild)
    except Exception:
        pass


async def handle_manual_verification(interaction: discord.Interaction,
                                     member, username: str,
                                     handicap: float) -> None:
    """Admin manual verification (Cayden, 2026-12-23): verify a member
    by hand when the Golf+ lookup can never succeed for them — e.g.
    DSG_TBONE, whose Golf+ profile exists but is missing from Golf+'s
    username-search index, so the gate form rejects him forever.

    Mirrors handle_verification's save path exactly, minus the Golf+
    lookup: the admin supplies the Golf+ username and the Pro handicap
    (stored convention — a float, negative for a plus handicap, the
    same value the fetch would have returned), placement comes from
    the same gc.tours_for_handicap rule, and no roles are granted.

    Differences the bypass forces:
    - No Golf+ user id exists. An id already on file (from an earlier
      normal verification) is kept; otherwise 0 is stored — the column
      is NOT NULL and has no "unknown" sentinel.
    - The form answers (first name / heard-from / age / timezone) are
      the member's own and are never the admin's to invent: a fresh
      profile leaves them unset, an existing profile keeps its saved
      answers.
    - The card mints with handicap-only stats (the same partial
      fallback an unreachable Golf+ gets in the normal flow). The
      full-stats fetch and the Golf+ avatar likeness both run off the
      Golf+ search this command bypasses, so they are skipped and the
      confirmation says so.
    - No provenance field exists on gate_profiles, so nothing marks
      the row as admin-entered (no schema change for this).

    The confirmation is ephemeral to the admin; nothing is posted
    publicly, matching the gate's privacy norms.
    """
    cfg = _guild_config(interaction.guild)
    if not await _is_gate_admin(interaction, cfg):
        return
    clean = clean_handle(username)
    if clean is None:
        await interaction.response.send_message(
            f"❌ That doesn't look like a Golf+ username — "
            f"keep it to 1–{MAX_HANDLE_LEN} characters.",
            ephemeral=True,
        )
        return
    handicap = float(handicap)
    await interaction.response.defer(ephemeral=True)
    db_path = interaction.client.db_path
    guild_id = interaction.guild.id
    existing = await db.get_gate_profile(db_path, guild_id, str(member.id))
    await db.upsert_player(db_path, str(member.id),
                           member.display_name[:80])
    await db.set_golfplus_handle(db_path, str(member.id), clean)
    # Same placement rule as a fetched verification: 5 or better gets
    # both tours, anything else Accessible only.
    picked = gc.tours_for_handicap(handicap)
    golf_user_id = 0
    if existing is not None and existing.get("golf_user_id"):
        golf_user_id = int(existing["golf_user_id"])
    await db.save_gate_profile(
        db_path, guild_id, str(member.id), clean, golf_user_id,
        handicap, picked,
        heard_from=existing["heard_from"] if existing else None,
        age=existing["age"] if existing else None,
        timezone=existing["timezone"] if existing else None,
        first_name=existing.get("first_name") if existing else None)
    # Trading card, best-effort — a mint failure must never fail the
    # verification (same rule as the normal flow). Partial stats only:
    # the full fetch needs the Golf+ user id this bypass doesn't have.
    card_minted = False
    try:
        await db.mint_player_card(
            db_path, guild_id, str(member.id), clean,
            stats=cards.partial_stats(handicap))
        card_minted = True
    except Exception:
        log.warning("manual-verify card mint failed for %s", member.id,
                    exc_info=True)
    await interaction.followup.send(
        manual_verify_message(
            f"<@{member.id}>", clean, handicap, config=cfg, tours=picked,
            updated=existing is not None, card_minted=card_minted),
        ephemeral=True,
    )
    # Live board: the member appears on #gate-status right away.
    # Best-effort — a board failure must never break a verification.
    try:
        bot = getattr(interaction, "client", None)
        guild = getattr(interaction, "guild", None)
        if bot is not None and guild is not None:
            await refresh_gate_board(bot, guild)
    except Exception:
        pass
    # GGA inviters leaderboard: verification is the moment an invite
    # credit starts counting, so refresh it too (same as the normal
    # flow — the credit itself joins on the gate_profiles row saved
    # above). Best-effort, same as above.
    try:
        bot = getattr(interaction, "client", None)
        guild = getattr(interaction, "guild", None)
        if (bot is not None and guild is not None
                and str(guild.id) == gc.GGA_GUILD_ID):
            from src.cogs import invites as invites_mod

            await invites_mod.refresh_invite_board(bot, guild)
    except Exception:
        pass


class GateModal(discord.ui.Modal, title="Verify your Golf+ account"):
    """One form: Golf+ username + first name + where they heard about
    us + age + one typed timezone box.

    Form v3 (Cayden, 2027-01-01): the timezone dropdown and the
    "other timezone" box merged into a single typed box (resolved by
    gc.resolve_timezone), freeing the fifth field for First Name —
    new members are asked what the crew should call them.

    All five fields sit inside discord.ui.Label — Discord's current
    modal rules require selects AND text inputs in a modal to be
    Label-wrapped, not bare ActionRows. (The first version sent them in
    ActionRows and Discord rejected the modal, so the button timed out
    with "The application didn't respond in time" — Cayden, 2026-12-02.)
    Five is Discord's per-modal cap, so there's no room for a sixth
    question without reworking the form.

    `profile` is the member's saved gate profile when they're
    re-running setup (or None): first name and timezone come prefilled
    with what's on file, so re-setup edits them instead of retyping.
    """

    def __init__(self, profile: dict | None = None):
        super().__init__()
        saved = profile or {}
        self.username = discord.ui.TextInput(
            placeholder="Exactly as it appears in-game",
            max_length=MAX_HANDLE_LEN,
        )
        self.first_name = discord.ui.TextInput(
            placeholder="e.g. Alex",
            max_length=32,
            default=(saved.get("first_name") or None),
        )
        self.heard_from = discord.ui.TextInput(
            # Example answers Cayden settled on (2027-01-01) — free text,
            # these are prompts, not a fixed list.
            placeholder="a friend(name), Golf+ discord, Socials…",
            max_length=100,
        )
        self.age = discord.ui.TextInput(
            placeholder="e.g. 34",
            max_length=3,
        )
        self.timezone = discord.ui.TextInput(
            placeholder="e.g. America/Denver, Denver, or MST",
            max_length=64,
            default=(saved.get("timezone") or None),
        )
        self.add_item(discord.ui.Label(text="Golf+ username",
                                       component=self.username))
        self.add_item(discord.ui.Label(
            text="First name",
            description="What the crew should call you",
            component=self.first_name))
        self.add_item(discord.ui.Label(
            text="Where did you hear about us",
            component=self.heard_from))
        self.add_item(discord.ui.Label(text="What's your age",
                                       component=self.age))
        self.add_item(discord.ui.Label(
            text="Timezone",
            description="Type yours — IANA name, city, or abbreviation",
            component=self.timezone))

    async def on_submit(self, interaction: discord.Interaction):
        await handle_verification(
            interaction, self.username.value, self.first_name.value,
            self.heard_from.value, self.age.value, self.timezone.value)


class GateButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label=gc.GATE_BUTTON_LABEL,
            style=discord.ButtonStyle.primary,
            custom_id=gc.GATE_BUTTON_CUSTOM_ID,
        )

    async def callback(self, interaction: discord.Interaction):
        # Re-running setup prefills first name + timezone from the
        # saved profile (form v3) so the member edits what's on file
        # instead of retyping it. Best-effort: a lookup failure opens
        # the blank form, never blocks setup.
        profile = None
        try:
            profile = await db.get_gate_profile(
                interaction.client.db_path, interaction.guild.id,
                str(interaction.user.id))
        except Exception:
            log.exception("Gate modal prefill lookup failed")
        try:
            await interaction.response.send_modal(GateModal(profile))
        except Exception:
            # Log the real error — Discord's rejection reason (e.g. an
            # invalid modal field) only shows up here; without this the
            # button just times out with nothing in the logs.
            log.exception("Gate modal failed to open")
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


def _chunk_lines(lines, limit=1900):
    """Join lines into messages of at most `limit` chars, breaking only
    on line boundaries (a profile line is never split). A single line
    longer than the limit goes out on its own — it can't be helped
    without mangling it, and profile lines never get near that."""
    chunks = []
    current = []
    size = 0
    for line in lines:
        extra = len(line) + (1 if current else 0)
        if current and size + extra > limit:
            chunks.append("\n".join(current))
            current, size, extra = [], 0, len(line)
        current.append(line)
        size += extra
    if current:
        chunks.append("\n".join(current))
    return chunks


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
        if not self.gate_status_loop.is_running():
            self.gate_status_loop.start()

    async def cog_unload(self):
        self.gate_status_loop.cancel()

    @tasks.loop(minutes=15)
    async def gate_status_loop(self):
        """Keep every posted gate-status board current."""
        await refresh_all_gate_boards(self.bot)

    @gate_status_loop.before_loop
    async def _gate_status_wait(self):
        await self.bot.wait_until_ready()

    @app_commands.command(
        name="post-gate-status",
        description="Post the live gate-status board (admins only)",
    )
    async def post_gate_status(self, interaction: discord.Interaction):
        cfg = _guild_config(interaction.guild)
        if not await _is_gate_admin(interaction, cfg):
            return
        await interaction.response.defer(ephemeral=True)
        try:
            channel = await ensure_gate_status_channel(
                interaction.guild, cfg)
        except discord.Forbidden:
            await interaction.followup.send(
                "❌ I can't create the channel — I need Manage Channels.",
                ephemeral=True)
            return
        profiles = await db.list_gate_profiles(
            self.bot.db_path, interaction.guild.id)
        text = render_gate_status(
            profiles, datetime.now(timezone.utc), cfg)
        row = await db.get_gate_board(self.bot.db_path, interaction.guild.id)
        if row is not None:
            status = await refresh_gate_board(self.bot, interaction.guild)
            await interaction.followup.send(
                f"✅ Gate-status board is live — {status}.",
                ephemeral=True)
            return
        message = await channel.send(text)
        await db.set_gate_board(self.bot.db_path, interaction.guild.id,
                                channel.id, message.id)
        await interaction.followup.send(
            f"✅ Gate-status board posted in {channel.mention}.",
            ephemeral=True)

    @app_commands.command(
        name="gate_status",
        description="Show who's verified through the new-member gate",
    )
    async def gate_status(self, interaction: discord.Interaction):
        cfg = _guild_config(interaction.guild)
        if not await _is_gate_admin(interaction, cfg):
            return
        profiles = await db.list_gate_profiles(
            self.bot.db_path, interaction.guild.id)
        if not profiles:
            await interaction.response.send_message(
                "Nobody has verified through the gate yet.", ephemeral=True)
            return
        # Newest first (Cayden, 2026-12-29), like the board's new
        # signups. list_gate_profiles stays verified_at ASC — the
        # board render relies on that — so sort only here.
        profiles = sorted(
            profiles, key=lambda p: p.get("verified_at") or "",
            reverse=True)
        lines = [f"**Verified members ({len(profiles)}):**"]
        for p in profiles:
            tours = ", ".join(
                cfg["tour_label"].get(t, t) for t in p["tours"])
            details = []
            if p.get("heard_from"):
                details.append(f"via {p['heard_from']}")
            if p.get("age") is not None:
                details.append(f"age {p['age']}")
            if p.get("timezone"):
                details.append(p["timezone"])
            tail = f" — {' · '.join(details)}" if details else ""
            # First name in parens next to the Golf+ name when the
            # member gave one (form v3); older profiles just omit it.
            first_name = (p.get("first_name") or "").strip()
            name = f"**{p['golf_username']}**"
            if first_name:
                name += f" ({first_name})"
            lines.append(
                f"• <@{p['discord_id']}> — {name} "
                f"(Pro {golfplus.display_handicap(p['pro_handicap'])}) — {tours}"
                f"{tail}"
            )
        # The full list outgrows Discord's 2000-char message limit once
        # a guild has ~18 profiles (GGA hit this 2026-12-29: 21 profiles
        # = 2416 chars, the response POST was rejected and the command
        # showed "The application did not respond"). Defer, then send
        # the list in line-boundary chunks via followups.
        await interaction.response.defer(ephemeral=True)
        for chunk in _chunk_lines(lines):
            await interaction.followup.send(chunk, ephemeral=True)

    @app_commands.command(
        name="verify-member",
        description="Manually verify a member the Golf+ lookup can't find (admins only)",
    )
    @app_commands.describe(
        member="The member to verify",
        golfplus_username="Their Golf+ username, exactly as it appears in-game",
        handicap="Pro handicap as stored by Golf+ — negative for plus (e.g. -2.5 = +2.5)",
    )
    async def verify_member(self, interaction: discord.Interaction,
                            member: discord.Member,
                            golfplus_username: str,
                            handicap: float):
        await handle_manual_verification(
            interaction, member, golfplus_username, handicap)


async def setup(bot: commands.Bot):
    await bot.add_cog(Gate(bot))
