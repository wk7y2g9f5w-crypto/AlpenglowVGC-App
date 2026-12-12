"""The Tee Sheet: persistent, auto-updating tournament and tee-time boards.

Two bot-managed messages live in the tee-sheet channel (#⛳️tee-times):

- the **tournaments board** (legacy board kind ``register``) lists current
  and upcoming tournaments, informational only — registration is
  automatic by league / Teams roster, so it carries no buttons;
- the **tee sheet** lists upcoming tee times across the active tournaments,
  each with a Request button (the tee-time creator approves, as usual).

Both boards refresh automatically after every event that changes them:
tee time created/joined/left, join request sent/decided, registration
syncs, and tournament created/started/completed.

Tee-time buttons are persistent (timeout=None + custom_id) so the board
survives bot restarts. A legacy view still answers Register buttons on
board messages posted before automatic registration, until refresh
strips them. View instances are cached on the bot and re-registered in
``startup``; refreshes rebuild the buttons on the cached instance rather
than swapping instances, so ``add_view`` mappings never go stale.
"""

import asyncio
import traceback
from datetime import datetime, timedelta, timezone

import discord

from src import db
from src import scoring_logic as sl
from src.cogs.common import automatic_eligibility_text, find_teesheet_channel

REGISTER_KIND = "register"
TEESHEET_KIND = "teesheet"

MAX_TOURNAMENTS_SHOWN = 10
MAX_TEETIME_BUTTONS = 10
# Tee times that started more than this long ago drop off the board.
STALE_AFTER = timedelta(hours=3)

FORMAT_LABELS = {
    "stroke": "Stroke play",
    "match": "Match play",
    "best_ball": "Best ball",
    "alt_shot": "Alternate shot",
    "scramble": "Scramble",
}


# ------------------------------------------------------------- persistent views
class BoardRegisterView(discord.ui.View):
    """LEGACY dispatch only for Register buttons on board messages
    posted before automatic registration. Never attached to a new or
    refreshed board (refresh edits with view=None, stripping them);
    a tap only re-runs the automatic sync and reports eligibility."""

    def __init__(self):
        super().__init__(timeout=None)

    def rebuild(self, tournaments: list[dict]) -> None:
        self.clear_items()
        for t in tournaments[:25]:  # discord.py view item cap
            btn = discord.ui.Button(
                label=f"✅ Register: {t['name'][:50]}",
                style=discord.ButtonStyle.success,
                custom_id=f"board_reg:{t['id']}",
            )
            btn.callback = self._make_register(t["id"])
            self.add_item(btn)

    @staticmethod
    def _make_register(tournament_id: int):
        async def _on_register(interaction: discord.Interaction):
            from src.cogs.registration import handle_legacy_register_button

            await handle_legacy_register_button(interaction, tournament_id)
            await maybe_refresh(interaction.client, str(interaction.guild_id))

        return _on_register


class BoardTeeSheetView(discord.ui.View):
    """Persistent Request/Leave buttons for the tee sheet board."""

    def __init__(self):
        super().__init__(timeout=None)

    def rebuild(self, sections: list[tuple[dict, list[dict]]]) -> None:
        """sections: [(tournament, [tee_time, ...]), ...]."""
        self.clear_items()
        seen: set[str] = set()
        for t, tee_times in sections:
            for tt in tee_times:
                # Started rounds lock joining — no Request button.
                if tt.get("started_at") or tt.get(
                        "gga_round_format") == "scramble":
                    continue
                custom_id = f"board_ttreq:{tt['id']}"
                if custom_id in seen:
                    continue
                seen.add(custom_id)
                btn = discord.ui.Button(
                    label=f"Request: {tt['label'][:40]}",
                    style=discord.ButtonStyle.primary,
                    custom_id=custom_id,
                )
                btn.callback = self._make_request(tt["id"])
                self.add_item(btn)
            custom_id = f"board_ttleave:{t['id']}"
            if custom_id in seen:
                continue
            seen.add(custom_id)
            leave = discord.ui.Button(
                label=f"Leave ({t['name'][:28]})",
                style=discord.ButtonStyle.secondary,
                custom_id=custom_id,
            )
            leave.callback = self._make_leave(t["id"])
            self.add_item(leave)

    @staticmethod
    def _make_request(tee_time_id: int):
        async def _on_request(interaction: discord.Interaction):
            from src.cogs.teetimes import request_join_flow

            await request_join_flow(interaction, tee_time_id)
            await maybe_refresh(interaction.client, str(interaction.guild_id))

        return _on_request

    @staticmethod
    def _make_leave(tournament_id: int):
        async def _on_leave(interaction: discord.Interaction):
            db_path = interaction.client.db_path
            left = await db.leave_all_tee_times(
                db_path, tournament_id, str(interaction.user.id)
            )
            if not left:
                await interaction.response.send_message(
                    "You're not in a tee time for that tournament.",
                    ephemeral=True,
                )
                return
            await interaction.response.send_message(
                f"✅ You left {left} tee time{'s' if left != 1 else ''}.",
                ephemeral=True,
            )
            await maybe_refresh(interaction.client, str(interaction.guild_id))

        return _on_leave


# ------------------------------------------------------------------ builders
def _when_line(starts_at) -> str:
    if not starts_at:
        return ""
    try:
        dt = datetime.fromisoformat(starts_at)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        unix = int(dt.timestamp())
        return f"<t:{unix}:F> (<t:{unix}:R>)\n"
    except (ValueError, TypeError):
        return ""


async def _upcoming_tee_times(db_path, guild_id):
    """[(tournament, tee_time, players, pending), ...], soonest first."""
    out = []
    tournaments = await db.list_tournaments(
        db_path, guild_id, statuses=["registration_open", "in_progress"]
    )
    for t in tournaments:
        for tt in await db.list_tee_times(db_path, t["id"]):
            # Archived tee times live in the admin Archive, not the board.
            if tt.get("archived_at"):
                continue
            starts_at = tt.get("starts_at")
            if starts_at:
                try:
                    dt = datetime.fromisoformat(starts_at)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    if dt < datetime.now(timezone.utc) - STALE_AFTER:
                        continue
                except ValueError:
                    pass
            tt["gga_round_format"] = await db.gga_teams_round_format(
                db_path, t["id"], tt.get("round_number") or 1)
            players = await db.get_tee_time_players(db_path, tt["id"])
            pending = await db.list_pending_join_requests(db_path, tt["id"])
            out.append((t, tt, players, pending))
    out.sort(key=lambda row: row[1].get("starts_at") or "")
    return out


def _tee_time_value(tt: dict, players: list[dict], pending: list[dict]) -> str:
    spots = tt["max_players"] - len(players)
    status = ("1/1 team (3 players)"
              if tt.get("gga_round_format") == "scramble" and players
              else f"{len(players)}/{tt['max_players']} players")
    if spots <= 0:
        status += " — **FULL**"
    if pending:
        status += f" — ⏳ {len(pending)} request(s) awaiting approval"
    value = f"{_when_line(tt.get('starts_at'))}{status}"
    if players:
        # Team formats (alt-shot): show the team name instead of just the
        # rep — one player per team per sheet.
        def _label(p):
            tn = (p.get("team_name") or "").strip()
            if tn:
                return f"{db.display_name_of(p, p['discord_id'])} ({tn})"
            return db.display_name_of(p, p["discord_id"])
        names = ", ".join(_label(p) for p in players[:8])
        if len(players) > 8:
            names += f" (+{len(players) - 8} more)"
        value += f"\n{names}"
    return value


async def _rounds_line(db_path: str, tournament_id: int) -> str:
    """Compact per-round settings line, or '' for single-round events."""
    rounds = await db.list_rounds(db_path, tournament_id)
    if len(rounds) <= 1:
        return ""
    bits = []
    for r in rounds:
        tee = sl.TEE_LABELS.get(r["tee_position"], r["tee_position"])
        pin = sl.PIN_LABELS.get(r["pin_position"], r["pin_position"])
        wind = sl.WIND_LABELS.get(r["wind_strength"], r["wind_strength"])
        dates = sl.format_date_range(r.get("start_date"), r.get("end_date"))
        bits.append(f"R{r['round_number']} ({dates}) {tee}/{pin}/{wind}")
    return f"🔁 {len(rounds)} rounds: " + " · ".join(bits)


async def build_register_board(bot, guild_id):
    """Returns (embed, tournaments) for the informational tournaments
    board. The stored kind stays ``register`` so the existing board
    message is edited in place (and its old buttons stripped)."""
    rows = await db.list_tournaments(
        bot.db_path, guild_id, statuses=["registration_open", "in_progress"]
    )
    tournaments = [t for t in rows if not db.tournament_is_historical(t)]
    embed = discord.Embed(title="📋 Current & Upcoming Tournaments",
                          color=0x1B6CA8)
    if not tournaments:
        embed.description = "No current or upcoming tournaments right now. Check back soon!"
    else:
        embed.description = (
            "Registration is **automatic** — eligible players are in by "
            "league or Teams roster, with no sign-up step. Grab a tee "
            "time with `/tee_time create` or request one from `/tee_times`.")
    for t in tournaments[:MAX_TOURNAMENTS_SHOWN]:
        await db.sync_automatic_registrations(bot.db_path,
                                              tournament_id=t["id"])
        roster = await db.get_roster(bot.db_path, t["id"])
        dates = sl.format_date_range(t.get("start_date"), t.get("end_date"))
        fmt = FORMAT_LABELS.get(t["format"], t["format"])
        rounds_line = await _rounds_line(bot.db_path, t["id"])
        league = db.LEAGUE_LABELS.get(t.get("league"), t.get("league") or "")
        value = (f"{league} • {fmt} • {t['holes']} holes • {t['course']}\n"
                 f"⛳ {sl.format_settings(t)}\n"
                 f"🗓️ {dates}\n👥 {len(roster)} automatically registered "
                 f"({automatic_eligibility_text(t)})")
        if rounds_line:
            value += f"\n{rounds_line}"
        embed.add_field(
            name=f"{t['name']} (ID {t['id']})",
            value=value,
            inline=False,
        )
    return embed, tournaments


async def build_teesheet_board(bot, guild_id):
    """Returns (embed, sections) for the tee sheet board.

    sections is [(tournament, [tee_time, ...]), ...] for the button view.
    """
    rows = await _upcoming_tee_times(bot.db_path, guild_id)
    embed = discord.Embed(title="🕐 Tee Sheet", color=0x2E7D32)
    if not rows:
        embed.description = (
            "No tee times yet. Eligible players are automatically "
            "registered — create one with `/tee_time create`."
        )
        return embed, []
    embed.description = (
        "Every upcoming tee time, all tournaments. Tap **Request** and the "
        "tee-time creator approves you."
    )
    shown = rows[:MAX_TEETIME_BUTTONS]
    if len(rows) > MAX_TEETIME_BUTTONS:
        embed.set_footer(
            text=f"Showing {MAX_TEETIME_BUTTONS} of {len(rows)} tee times — "
                 "see the rest with /tee_times"
        )
    # Group by tournament, in each tournament's earliest-tee-time order.
    # Tee times from different tournaments interleave in the soonest-first
    # list; one section per tournament is what keeps the view's
    # per-tournament Leave button custom_ids unique (Discord rejects a
    # message whose components repeat a custom_id).
    grouped: dict[int, tuple[dict, list]] = {}
    for row in shown:
        grouped.setdefault(row[0]["id"], (row[0], []))[1].append(row)
    sections: list[tuple[dict, list[dict]]] = []
    for t, trows in grouped.values():
        fmt = FORMAT_LABELS.get(t["format"], t["format"])
        dates = sl.format_date_range(t.get("start_date"), t.get("end_date"))
        rounds_line = await _rounds_line(bot.db_path, t["id"])
        value = (f"{fmt} • {t['holes']} holes • {t['course']}\n"
                 f"⛳ {sl.format_settings(t)} • 🗓️ {dates}")
        if rounds_line:
            value += f"\n{rounds_line}"
        embed.add_field(
            name=f"━━ {t['name']} ━━",
            value=value,
            inline=False,
        )
        sections.append((t, [tt for _, tt, _, _ in trows]))
        for _, tt, players, pending in trows:
            round_tag = f" [R{tt.get('round_number') or 1}]"
            embed.add_field(
                name=f"🕐 {tt['label']}{round_tag} (ID {tt['id']})",
                value=_tee_time_value(tt, players, pending),
                inline=False,
            )
    return embed, sections


# ------------------------------------------------------------------ refresh
def _view_cache(bot) -> dict:
    cache = getattr(bot, "_teesheet_views", None)
    if cache is None:
        cache = bot._teesheet_views = {}
    return cache


def get_view(bot, guild_id: str, kind: str) -> discord.ui.View:
    """Cached persistent view instance for a board; registers it once."""
    cache = _view_cache(bot)
    key = (guild_id, kind)
    view = cache.get(key)
    if view is None:
        view = BoardRegisterView() if kind == REGISTER_KIND else BoardTeeSheetView()
        cache[key] = view
        bot.add_view(view)
    return view


def _board_view(bot, guild_id, kind, payload):
    """View to post/edit a board with. The tournaments board gets
    None, which also strips legacy Register buttons from the existing
    message; only the tee sheet carries buttons."""
    if kind == REGISTER_KIND:
        return None
    view = get_view(bot, guild_id, kind)
    view.rebuild(payload)
    return view


async def refresh_boards(bot, guild_id: str) -> dict:
    """Rebuild both board messages in place; re-posts if one was deleted.

    Each board is refreshed independently: a failure on one is logged with
    a full traceback and reported in the result instead of raised, so the
    other board still updates and callers can always tell the user what
    happened. Returns {kind: None} per refreshed board and
    {kind: "error"} per failed board; boards never posted are absent.
    """
    builders = (
        (REGISTER_KIND, build_register_board),
        (TEESHEET_KIND, build_teesheet_board),
    )
    results: dict = {}
    for kind, builder in builders:
        try:
            rec = await db.get_board(bot.db_path, guild_id, kind)
            if not rec:
                continue
            embed, payload = await builder(bot, guild_id)
            view = _board_view(bot, guild_id, kind, payload)
            channel = bot.get_channel(int(rec["channel_id"]))
            if channel is None:
                raise RuntimeError(
                    f"board channel {rec['channel_id']} not found")
            try:
                msg = await channel.fetch_message(int(rec["message_id"]))
                await msg.edit(embed=embed, view=view)
            except (discord.NotFound, discord.HTTPException):
                msg = await channel.send(embed=embed, view=view)
                await db.set_board(bot.db_path, guild_id, kind,
                                   rec["channel_id"], msg.id)
            results[kind] = None
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - one board must not block the other
            print(f"tee-sheet refresh failed for guild {guild_id} "
                  f"board {kind}: {e!r}")
            traceback.print_exc()
            results[kind] = f"{type(e).__name__}: {e}"
    return results


async def post_boards(bot, guild_id: str, channel) -> None:
    """Post fresh board messages in ``channel`` and record their locations."""
    for kind, builder in ((REGISTER_KIND, build_register_board),
                          (TEESHEET_KIND, build_teesheet_board)):
        embed, payload = await builder(bot, guild_id)
        view = _board_view(bot, guild_id, kind, payload)
        msg = await channel.send(embed=embed, view=view)
        try:
            await msg.pin()
        except (discord.Forbidden, discord.HTTPException):
            pass
        await db.set_board(bot.db_path, guild_id, kind, channel.id, msg.id)


async def startup(bot, guild_id: str) -> None:
    """(Re)register persistent board views; refresh existing boards.

    If no board has been posted yet and a tee-sheet channel exists, post
    the boards there automatically.
    """
    # Legacy Register-button dispatch for a pre-automatic board
    # message; the refresh below strips those buttons from it.
    legacy = get_view(bot, guild_id, REGISTER_KIND)
    legacy.rebuild(await db.list_tournaments(
        bot.db_path, guild_id,
        statuses=["registration_open", "in_progress", "completed"]))
    get_view(bot, guild_id, TEESHEET_KIND)
    has_register = await db.get_board(bot.db_path, guild_id, REGISTER_KIND)
    has_teesheet = await db.get_board(bot.db_path, guild_id, TEESHEET_KIND)
    if has_register or has_teesheet:
        await refresh_boards(bot, guild_id)
        return
    channel = find_teesheet_channel(bot, guild_id)
    if channel is not None:
        await post_boards(bot, guild_id, channel)


async def maybe_refresh(bot, guild_id: str) -> None:
    """Best-effort board refresh — never breaks the caller's flow."""
    try:
        await refresh_boards(bot, guild_id)
    except Exception as e:  # noqa: BLE001 - board must not break commands
        print(f"tee-sheet refresh failed for guild {guild_id}: {e}")
