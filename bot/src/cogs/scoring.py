"""Scoring: /submit_score (tap-to-enter view), /my_score, /scorecard, /team,
admin tools.

Verification rule: a scorecard auto-verifies when the player's tee time has
>= 2 players (playing partners present). Solo rounds stay PENDING until an
admin verifies them with /verify_score.
"""
import json
import time
from typing import Literal, Optional

import discord
from discord import app_commands
from discord.ext import commands

from src import db
from src import leaderboard_render
from src import score_events
from src import scoring_logic as sl
from src.cogs.common import (
    active_tournament_autocomplete,
    admin_role_mention,
    inprogress_tournament_autocomplete,
    is_admin,
    is_crew,
    not_eligible_message,
    sync_and_is_registered,
    require_admin,
    resolve_tournament,
    viewer_tee_time_when,
)

TEAM_FORMATS = ("best_ball", "alt_shot", "scramble", "mixed")
# Formats where the team submits ONE shared scorecard (vs. best ball, which
# aggregates each member's individual card). A Mixed tournament's scramble
# rounds share a card; its strokeplay rounds score one card per member.
SHARED_CARD_FORMATS = ("alt_shot", "scramble")


async def _tee_time_choices(interaction: discord.Interaction, current: str):
    rows = await db.search_tee_times(
        interaction.client.db_path, str(interaction.guild_id), current or ""
    )
    choices = []
    for tt in rows:
        when = await viewer_tee_time_when(
            interaction.client.db_path, str(interaction.user.id),
            tt.get("starts_at"))
        name = f"{tt['tournament_name'][:30]} — {tt['label'][:40]}{when}"[:100]
        choices.append(app_commands.Choice(name=name, value=tt["id"]))
    return choices


async def _locked_message(tt: dict) -> str:
    """Score-entry gate message with a relative Discord timestamp."""
    unix = sl.tee_time_unix(tt.get("starts_at") or "")
    when = f"<t:{unix}:R>" if unix else "your tee time"
    return f"⏳ Your tee time is {when} — score entry unlocks after your round."


class CustomScoreModal(discord.ui.Modal):
    """One-off numeric entry for the current hole (hole-in-one on a par 4/5,
    blowups beyond par+3)."""

    def __init__(self, view: "ScoreEntryView"):
        super().__init__(title=f"Hole {view.idx + 1} — custom score")
        self._view = view
        self.score_input = discord.ui.TextInput(
            label="Score (1-15)",
            style=discord.TextStyle.short,
            placeholder="e.g. 8",
            required=True,
            max_length=2,
        )
        self.add_item(self.score_input)

    async def on_submit(self, interaction: discord.Interaction):
        raw = self.score_input.value.strip()
        if not raw.isdigit() or not 1 <= int(raw) <= 15:
            await interaction.response.send_message(
                "❌ Score must be a whole number from 1-15.", ephemeral=True
            )
            return
        await interaction.response.defer()
        try:
            await self._view.record_score(int(raw))
            await self._view.refresh_message()
        except Exception:
            await interaction.followup.send(
                "❌ Couldn't record that score — try again.", ephemeral=True
            )


class WitnessModal(discord.ui.Modal):
    """Optional witness name for the scorecard."""

    def __init__(self, view: "ScoreEntryView"):
        super().__init__(title="Scorecard witness")
        self._view = view
        self.witness_input = discord.ui.TextInput(
            label="Witness name (optional)",
            style=discord.TextStyle.short,
            placeholder="Who watched you play this round?",
            required=False,
            max_length=80,
            default=(view.witness_name or ""),
        )
        self.add_item(self.witness_input)

    async def on_submit(self, interaction: discord.Interaction):
        self._view.witness_name = self.witness_input.value.strip() or None
        await interaction.response.defer()
        try:
            await self._view.refresh_message()
            await interaction.followup.send(
                f"✅ Witness set to **{self._view.witness_name}**."
                if self._view.witness_name
                else "Witness cleared.",
                ephemeral=True,
            )
        except Exception:
            await interaction.followup.send(
                "❌ Couldn't save the witness — try again.", ephemeral=True
            )


class ScoreEntryView(discord.ui.View):
    """Tap-to-enter scorecard.

    Anyone in the tee time can enter any one player's card (their own or a
    playing partner's) via the player picker at the top. Score buttons show
    real numbers (par-2 … par+3); Prev/Next move between holes; the custom
    button covers anything outside the button range.
    """

    def __init__(self, bot: commands.Bot, t: dict, tt: dict,
                 players: list[dict], teams: list[dict], submitter_id: str,
                 rounds: list[dict] | None = None,
                 is_crew: bool = False):
        super().__init__(timeout=1800)  # 30 minutes to finish the card
        self.bot = bot
        self.db_path = bot.db_path
        self.t = t
        self.tt = tt
        self.players = players
        self.rounds = rounds or []
        self.round_number = 1
        self.round_select: discord.ui.Select | None = None
        self.holes = t["holes"]
        try:
            pars = [int(x) for x in t["pars"].split(",")] if t.get("pars") else None
            self.pars = pars if pars and len(pars) == self.holes else None
        except (ValueError, AttributeError):
            self.pars = None
        self.team_required = t["format"] in TEAM_FORMATS
        self.submit_id = submitter_id
        self.card_owner_id = submitter_id  # player picker defaults to submitter
        self.teams = teams  # selected player's teams in this tournament
        self.team_id: str | None = None
        self.is_crew = is_crew
        self.read_only = False  # complete card viewed by non-crew
        self._last_board_refresh = 0.0
        self.scores: list[int | None] = [None] * self.holes
        self.idx = 0
        self.witness_name: str | None = None
        self.player_select: discord.ui.Select | None = None
        self.team_select: discord.ui.Select | None = None
        self._build_items()

    # ------------------------------ live entry ------------------------------
    def _round_format(self) -> str:
        """Effective format for the round being scored.

        A Mixed tournament plays each round as scramble (shared team
        card) or strokeplay (one card per member) — the round decides,
        not the tournament.
        """
        rnd = next((r for r in self.rounds
                    if r.get("round_number") == self.round_number), None)
        if rnd is None:
            return self.t["format"]
        return db.effective_round_format(self.t, rnd)

    def _card_ids(self) -> tuple[str | None, str | None]:
        """(player_id, team_id) identifying the card being entered.

        Mirrors _save_scorecard: shared rounds (alt_shot/scramble, and a
        Mixed tournament's scramble rounds) file the card under the team;
        best_ball and a Mixed tournament's strokeplay rounds file one card
        per member (player + team); stroke files under the player.
        """
        pid = (None if self._round_format() in SHARED_CARD_FORMATS
               else self.card_owner_id)
        return pid, self.team_id

    async def load_existing(self):
        """Load the persisted card (if any) for the current player/round.

        Resumes in-progress cards; a complete card loads read-only for
        non-crew (crew can still correct it). Auto-picks the team when the
        player has exactly one, so best_ball cards resolve without an
        extra tap.
        """
        if self.team_required and self.team_id is None and len(self.teams) == 1:
            self.team_id = str(self.teams[0]["id"])
        self.read_only = False
        pid, team_id = self._card_ids()
        try:
            card = await db.find_scorecard(
                self.db_path, self.t["id"], player_discord_id=pid,
                team_id=team_id, tee_time_id=self.tt["id"],
                round_number=self.round_number,
            )
        except Exception:
            card = None
        if card is None:
            self.scores = [None] * self.holes
            self.witness_name = None
        else:
            try:
                scores = json.loads(card["holes_json"])
            except (ValueError, TypeError):
                scores = []
            if len(scores) == self.holes:
                self.scores = scores
            else:
                self.scores = [None] * self.holes
            self.witness_name = card.get("witness_name")
            if card["status"] != "in_progress" and not self.is_crew:
                self.read_only = True
        self.idx = next((i for i, s in enumerate(self.scores)
                         if s is None), 0)

    async def _live_save(self):
        """Persist the current entry state and nudge the leaderboard.

        Merge-on-write: non-null holes overlay the stored card, so partners
        entering the same shared card can't clobber each other's holes.
        The Discord board refresh is debounced (15s) to stay clear of rate
        limits; Submit always refreshes immediately.
        """
        if self.team_required and self.team_id is None:
            return  # can't identify the card until the team is picked
        pid, team_id = self._card_ids()
        try:
            existing = await db.find_scorecard(
                self.db_path, self.t["id"], player_discord_id=pid,
                team_id=team_id, tee_time_id=self.tt["id"],
                round_number=self.round_number,
            )
            if (existing is not None
                    and existing["status"] != "in_progress"
                    and not self.is_crew):
                return
            await db.save_partial_scorecard(
                self.db_path, self.t["id"], pid, team_id, self.tt["id"],
                list(self.scores), submitted_by=self.submit_id,
                round_number=self.round_number,
            )
            # Notable scoring events (ace / albatross / top-3 movement)
            # queue pushes; never allowed to break the tap flow.
            try:
                new_card = await db.find_scorecard(
                    self.db_path, self.t["id"], player_discord_id=pid,
                    team_id=team_id, tee_time_id=self.tt["id"],
                    round_number=self.round_number,
                )
                if new_card is not None:
                    team_name = next(
                        (tm["name"] for tm in self.teams
                         if str(tm["id"]) == str(self.team_id)),
                        None,
                    )
                    await score_events.detect_score_events(
                        self.db_path, self.t["id"], pid, existing, new_card,
                        display_name=team_name
                        if pid is None else None,
                    )
            except Exception:
                pass
        except Exception:
            return
        now = time.monotonic()
        if now - self._last_board_refresh < 15:
            return
        self._last_board_refresh = now
        try:
            await leaderboard_render.refresh_leaderboard(
                self.bot, self.db_path, self.t["id"])
        except Exception:
            pass

    # ------------------------------ rendering ------------------------------
    def _name(self, discord_id: str) -> str:
        for p in self.players:
            if p["discord_id"] == str(discord_id):
                return p["display_name"]
        return str(discord_id)

    def _par(self) -> int:
        return self.pars[self.idx] if self.pars else 4

    def render(self) -> discord.Embed:
        par = self._par()
        cur = self.scores[self.idx]
        embed = discord.Embed(
            title=f"⛳ {self.t['name'][:40]} — Submit score",
            color=0x1B6CA8,
        )
        if len(self.rounds) > 1:
            rnd = next((r for r in self.rounds
                        if r["round_number"] == self.round_number), None)
            rlabel = (f"**Round {self.round_number}**"
                      + (f" ({self._round_label(rnd).split(' — ', 1)[1]})"
                         if rnd else ""))
            embed.add_field(name="Round", value=rlabel, inline=True)
        embed.add_field(name="Card for",
                        value=f"**{self._name(self.card_owner_id)}**", inline=True)
        embed.add_field(name="Hole",
                        value=f"**{self.idx + 1}** of {self.holes} • Par {par}",
                        inline=True)
        embed.add_field(name="This hole",
                        value=f"**{cur}**" if cur else "–", inline=True)
        entered = [(i, s) for i, s in enumerate(self.scores) if s]
        if entered:
            total = sum(s for _, s in entered)
            val = f"**{total}**"
            if self.pars:
                diff = total - sum(self.pars[i] for i, _ in entered)
                to_par = "E" if diff == 0 else f"{diff:+d}"
                val += f" ({to_par})"
            embed.add_field(
                name=f"Running total ({len(entered)}/{self.holes})",
                value=val, inline=False,
            )
        prog = " ".join(
            f"[{i + 1}:{s or '–'}]" if i == self.idx else f"{i + 1}:{s or '–'}"
            for i, s in enumerate(self.scores)
        )
        embed.add_field(name="Progress", value=prog, inline=False)
        if self.read_only:
            embed.add_field(
                name="🔒 Submitted",
                value="This scorecard is already submitted — only crew "
                      "(admins, mods, tournament directors) can change it.",
                inline=False,
            )
        elif any(s is not None for s in self.scores):
            embed.add_field(
                name="⛳ Live",
                value="Scores save to the leaderboard as you enter them — "
                      "no need to finish the card first.",
                inline=False,
            )
        if self.team_required:
            team_name = next(
                (tm["name"] for tm in self.teams
                 if str(tm["id"]) == str(self.team_id)),
                None,
            )
            embed.add_field(
                name="Team",
                value=f"**{team_name}**" if team_name else "— pick a team above —",
                inline=False,
            )
        return embed

    async def refresh_message(self):
        """Re-render the view's message (used after modal-driven edits)."""
        if self.message:
            self._build_items()
            await self.message.edit(embed=self.render(), view=self)

    async def _fail(self, interaction: discord.Interaction, msg: str):
        try:
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except discord.HTTPException:
            pass

    # ------------------------------ item building ------------------------------
    def _round_label(self, r: dict) -> str:
        tee = sl.TEE_LABELS.get(r["tee_position"], r["tee_position"])
        pin = sl.PIN_LABELS.get(r["pin_position"], r["pin_position"])
        wind = sl.WIND_LABELS.get(r["wind_strength"], r["wind_strength"])
        dates = sl.format_date_range(r.get("start_date"), r.get("end_date"))
        label = f"Round {r['round_number']} ({dates}) — {tee} tees, {pin} pins, {wind} wind"
        if not sl.round_has_started(r.get("start_date")):
            label += " — not started"
        elif sl.round_has_ended(r.get("end_date")):
            label += " — ended"
        return label

    def _build_items(self):
        self.clear_items()
        row = 0
        if len(self.rounds) > 1:
            ropts = [
                discord.SelectOption(
                    label=self._round_label(r)[:100],
                    value=str(r["round_number"]),
                    default=(r["round_number"] == self.round_number),
                )
                for r in self.rounds
            ]
            rsel = discord.ui.Select(
                placeholder="Which round is this card for?",
                options=ropts, min_values=1, max_values=1, row=0,
            )
            rsel.callback = self._on_pick_round
            self.add_item(rsel)
            self.round_select = rsel
            row = 1
        opts = [
            discord.SelectOption(
                label=p["display_name"][:100],
                value=p["discord_id"],
                default=(p["discord_id"] == self.card_owner_id),
            )
            for p in self.players
        ]
        sel = discord.ui.Select(
            placeholder="Whose score are you entering?",
            options=opts, min_values=1, max_values=1, row=row,
        )
        sel.callback = self._on_pick_player
        self.add_item(sel)
        self.player_select = sel

        btn_row = row + 1
        if self.team_required:
            topts = [
                discord.SelectOption(
                    label=tm["name"][:100],
                    value=str(tm["id"]),
                    default=(str(tm["id"]) == str(self.team_id)),
                )
                for tm in self.teams
            ]
            tsel = discord.ui.Select(
                placeholder="Choose the team…",
                options=topts, min_values=1, max_values=1, row=row + 1,
            )
            tsel.callback = self._on_pick_team
            self.add_item(tsel)
            self.team_select = tsel
            btn_row = row + 2

        if self.read_only:
            # Complete card viewed by non-crew: browse, don't touch.
            nav_row = btn_row + 1
            prev = discord.ui.Button(label="◀ Prev",
                                     style=discord.ButtonStyle.secondary,
                                     row=nav_row)
            prev.callback = self._on_prev
            nxt = discord.ui.Button(label="Next ▶",
                                    style=discord.ButtonStyle.secondary,
                                    row=nav_row)
            nxt.callback = self._on_next
            locked = discord.ui.Button(
                label="🔒 Submitted — only crew can change scores",
                style=discord.ButtonStyle.secondary,
                disabled=True, row=nav_row)
            for b in (prev, nxt, locked):
                self.add_item(b)
            return

        par = self._par()
        cur = self.scores[self.idx]
        for n, s in enumerate(sl.score_button_scores(par)):
            b = discord.ui.Button(
                label=str(s),
                style=(discord.ButtonStyle.success
                       if cur == s else discord.ButtonStyle.secondary),
                row=btn_row if n < 5 else btn_row + 1,
            )
            b.callback = self._make_score_cb(s)
            self.add_item(b)

        nav_row = btn_row + 1
        prev = discord.ui.Button(label="◀ Prev",
                                 style=discord.ButtonStyle.secondary, row=nav_row)
        prev.callback = self._on_prev
        nxt = discord.ui.Button(label="Next ▶",
                                style=discord.ButtonStyle.secondary, row=nav_row)
        nxt.callback = self._on_next
        custom = discord.ui.Button(label="🔢 Custom",
                                   style=discord.ButtonStyle.secondary, row=nav_row)
        custom.callback = self._on_custom
        witness_label = (f"🧾 Witness: {self.witness_name[:12]}"
                         if self.witness_name else "🧾 Witness")
        witness = discord.ui.Button(label=witness_label,
                                    style=discord.ButtonStyle.secondary,
                                    row=nav_row)
        witness.callback = self._on_witness
        complete = all(self.scores) and (not self.team_required or self.team_id)
        submit = discord.ui.Button(
            label="✅ Submit",
            style=discord.ButtonStyle.success,
            disabled=not complete,
            row=nav_row,
        )
        submit.callback = self._on_submit
        for b in (prev, nxt, custom, witness, submit):
            self.add_item(b)

    # ------------------------------ interactions ------------------------------
    def _make_score_cb(self, score: int):
        async def _cb(interaction: discord.Interaction):
            try:
                await self.record_score(score)
                self._build_items()
                await interaction.response.edit_message(
                    embed=self.render(), view=self
                )
            except Exception:
                await self._fail(interaction,
                                 "❌ Couldn't record that score — try again.")
        return _cb

    async def record_score(self, score: int):
        """Record a score for the current hole, persist it live, auto-advance."""
        self.scores[self.idx] = score
        nxt = next((i for i in range(self.holes) if self.scores[i] is None), None)
        self.idx = nxt if nxt is not None else (self.idx + 1) % self.holes
        await self._live_save()

    async def _on_prev(self, interaction: discord.Interaction):
        try:
            self.idx = (self.idx - 1) % self.holes
            self._build_items()
            await interaction.response.edit_message(embed=self.render(), view=self)
        except Exception:
            await self._fail(interaction, "❌ Couldn't move — try again.")

    async def _on_next(self, interaction: discord.Interaction):
        try:
            self.idx = (self.idx + 1) % self.holes
            self._build_items()
            await interaction.response.edit_message(embed=self.render(), view=self)
        except Exception:
            await self._fail(interaction, "❌ Couldn't move — try again.")

    async def _on_custom(self, interaction: discord.Interaction):
        try:
            await interaction.response.send_modal(CustomScoreModal(self))
        except Exception:
            await self._fail(interaction, "❌ Couldn't open custom entry — try again.")

    async def _on_witness(self, interaction: discord.Interaction):
        try:
            await interaction.response.send_modal(WitnessModal(self))
        except Exception:
            await self._fail(interaction, "❌ Couldn't open the witness box — try again.")

    async def _on_pick_round(self, interaction: discord.Interaction):
        try:
            new_round = int(self.round_select.values[0])
            if new_round == self.round_number:
                await interaction.response.defer()
                return
            # A different round is a different card: load its persisted state.
            self.round_number = new_round
            await self.load_existing()
            self._build_items()
            await interaction.response.edit_message(embed=self.render(), view=self)
        except Exception:
            await self._fail(interaction, "❌ Couldn't switch rounds — try again.")

    async def _on_pick_player(self, interaction: discord.Interaction):
        try:
            new_owner = self.player_select.values[0]
            if new_owner == self.card_owner_id:
                await interaction.response.defer()
                return
            teams = await db.get_player_teams(
                self.db_path, self.t["id"], new_owner
            )
            if self.team_required and not teams:
                await interaction.response.send_message(
                    f"❌ **{self._name(new_owner)}** isn't on a team in "
                    f"**{self.t['name']}** — create one with `/team create` first.",
                    ephemeral=True,
                )
                return
            # New card: load its persisted state for the newly selected player.
            self.card_owner_id = new_owner
            self.teams = teams
            self.team_id = None
            await self.load_existing()
            self._build_items()
            await interaction.response.edit_message(embed=self.render(), view=self)
        except Exception:
            await self._fail(interaction, "❌ Couldn't switch players — try again.")

    async def _on_pick_team(self, interaction: discord.Interaction):
        try:
            self.team_id = self.team_select.values[0]
            # The team identifies the card: reload its persisted state.
            await self.load_existing()
            self._build_items()
            await interaction.response.edit_message(embed=self.render(), view=self)
        except Exception:
            await self._fail(interaction, "❌ Couldn't pick that team — try again.")

    async def _on_submit(self, interaction: discord.Interaction):
        try:
            # Crew-only edit rule, checked up front so a re-submit attempt
            # gets the refusal instead of a confirm dialog. Mirrors the
            # player/team resolution in _save_scorecard below.
            owner_id = (None if self._round_format() in SHARED_CARD_FORMATS
                        else self.card_owner_id)
            existing = await db.find_scorecard(
                self.db_path, self.t["id"],
                player_discord_id=owner_id,
                team_id=self.team_id,
                tee_time_id=self.tt["id"],
                round_number=self.round_number,
            )
            if (existing is not None
                    and existing["status"] != "in_progress"
                    and not await is_admin(interaction)):
                await interaction.response.send_message(
                    "❌ That scorecard is already submitted — only crew "
                    "(admins, mods, tournament directors) can change it. "
                    "Ask a crew member to fix it.",
                    ephemeral=True,
                )
                return
            total = sum(s for s in self.scores if s is not None)
            to_par = ""
            if self.pars:
                diff = total - sum(self.pars)
                to_par = f" ({diff:+d} vs par)" if diff else " (even par)"
            witness_line = (f"\nWitness: **{self.witness_name}**"
                            if self.witness_name else "")
            await interaction.response.send_message(
                f"⚠️ **Submit this scorecard?**\n"
                f"Total: **{total}**{to_par}{witness_line}\n\n"
                "All scores entered are **final** — after submitting, only "
                "crew (admins, mods, tournament directors) can change them.",
                view=_ConfirmSubmitView(self),
                ephemeral=True,
            )
        except Exception:
            await self._fail(interaction,
                             "❌ Couldn't submit the score — try again.")


class _ConfirmSubmitView(discord.ui.View):
    """Are-you-sure step before a scorecard is locked in."""

    def __init__(self, entry: "ScoreEntryView"):
        super().__init__(timeout=120)
        self.entry = entry

    @discord.ui.button(label="✅ Confirm submit",
                       style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction,
                      button: discord.ui.Button):
        try:
            await interaction.response.defer(ephemeral=True)
            e = self.entry
            await _save_scorecard(
                e.bot, interaction, e.t["id"], e.tt["id"],
                e.card_owner_id, e.submit_id, e.team_id,
                [s for s in e.scores if s is not None],
                round_number=e.round_number,
                witness_name=e.witness_name,
            )
        except Exception:
            await interaction.followup.send(
                "❌ Couldn't submit the score — try again.", ephemeral=True)
        finally:
            self.stop()

    @discord.ui.button(label="Keep editing",
                       style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction,
                     button: discord.ui.Button):
        await interaction.response.edit_message(
            content="Submission cancelled — your scores are still editable. "
                    "Hit **✅ Submit** when they're final.",
            view=None,
        )
        self.stop()


async def _save_scorecard(bot: commands.Bot, interaction: discord.Interaction,
                          t_id: int, tt_id: int, card_owner_id: str,
                          submitter_id: str, team_id: str | None,
                          scores: list[int], round_number: int = 1,
                          witness_name: str | None = None):
    """Shared save path for score entry.

    The SUBMITTER must be in the tee time; the card is saved under the
    SELECTED player, who must be registered and in the tee time.
    """
    db_path = bot.db_path
    t = await db.get_tournament(db_path, t_id)
    tt = await db.get_tee_time(db_path, tt_id)
    if not t or not tt or t["status"] != "in_progress":
        await interaction.followup.send(
            "❌ This tournament/tee time is no longer accepting scores.",
            ephemeral=True,
        )
        return
    # Defense in depth: the tee-time gate is also enforced on /submit_score.
    # Crew bypass (Cayden 2026-12-30): crew can enter scores at any time.
    if not sl.tee_time_passed(tt.get("starts_at") or "") and not await is_crew(
        interaction
    ):
        await interaction.followup.send(await _locked_message(tt), ephemeral=True)
        return
    rnd = await db.get_round(db_path, t["id"], round_number)
    if not rnd:
        await interaction.followup.send(
            f"❌ Round {round_number} doesn't exist in **{t['name']}**.",
            ephemeral=True,
        )
        return
    # Rounds can't be played before their window opens — crew bypass
    # (Cayden 2026-12-30): crew can enter scores at any time.
    if not sl.round_has_started(rnd.get("start_date")) and not await is_crew(
        interaction
    ):
        await interaction.followup.send(
            f"❌ Round {round_number} hasn't started yet — it opens "
            f"{sl.format_date(rnd.get('start_date'))}.",
            ephemeral=True,
        )
        return
    # Hard cutoff at the round's end date — crew can still submit.
    if sl.round_has_ended(rnd.get("end_date")) and not await is_crew(
        interaction
    ):
        await interaction.followup.send(
            f"❌ Round {round_number} closed "
            f"{sl.format_date(rnd.get('end_date'))} — scores are locked. "
            "Ask a crew member if a card still needs to go in.",
            ephemeral=True,
        )
        return
    if not await db.is_player_in_tee_time(db_path, tt["id"], submitter_id):
        await interaction.followup.send(
            f"❌ You're not in the **{tt['label']}** tee time.", ephemeral=True
        )
        return
    if not await sync_and_is_registered(db_path, t, card_owner_id):
        await interaction.followup.send(
            not_eligible_message(t, subject="The selected player is"),
            ephemeral=True,
        )
        return
    if not await db.is_player_in_tee_time(db_path, tt["id"], card_owner_id):
        await interaction.followup.send(
            "❌ The selected player isn't in this tee time.", ephemeral=True
        )
        return

    team_name = ""
    card_player_id: str | None = card_owner_id
    if t["format"] in TEAM_FORMATS:
        teams = await db.get_player_teams(db_path, t["id"], card_owner_id)
        team = next((tm for tm in teams if str(tm["id"]) == str(team_id)), None)
        if not team:
            await interaction.followup.send(
                "❌ The selected player isn't on that team anymore — "
                "pick again.", ephemeral=True
            )
            return
        members = await db.get_team_members(db_path, team["id"])
        member_ids = [m["discord_id"] for m in members]
        if card_owner_id not in member_ids:
            await interaction.followup.send(
                f"❌ The selected player isn't on team **{team['name']}**.",
                ephemeral=True,
            )
            return
        if t["format"] == "alt_shot" and len(members) != 2:
            await interaction.followup.send(
                f"❌ Alternate shot teams need exactly 2 players "
                f"({team['name']} has {len(members)}).",
                ephemeral=True,
            )
            return
        if t["format"] == "best_ball" and not 2 <= len(members) <= 4:
            await interaction.followup.send(
                f"❌ Best ball teams need 2-4 players "
                f"({team['name']} has {len(members)}).",
                ephemeral=True,
            )
            return
        if t["format"] == "scramble" and not 2 <= len(members) <= 4:
            await interaction.followup.send(
                f"❌ Scramble teams need 2-4 players "
                f"({team['name']} has {len(members)}).",
                ephemeral=True,
            )
            return
        if t["format"] == "mixed" and len(members) != 3:
            await interaction.followup.send(
                f"❌ GGA Teams squads need exactly 3 players "
                f"({team['name']} has {len(members)}).",
                ephemeral=True,
            )
            return
        team_id = team["id"]
        team_name = team["name"]
        # Shared vs per-member is decided by the ROUND's effective format:
        # a Mixed tournament's scramble rounds share one team card, its
        # strokeplay rounds score one card per member.
        if db.effective_round_format(t, rnd) in SHARED_CARD_FORMATS:
            card_player_id = None  # one shared team card

    # Verification: 2+ players in the tee time = partners present.
    # A GGA Teams scramble rep row is a 3-player team whose teammates
    # cover each other, so it is covered too (Cayden 2026-12-11).
    player_count = await db.tee_time_player_count(db_path, tt["id"])
    covered = player_count >= 2 or await db.tee_time_teammates_cover(
        db_path, tt, round_number=round_number)
    status = "verified" if covered else "pending"
    # Cayden 2026-10-13 (alt-shot only): a tee time with a single team
    # has nobody to cross-check the card, so a named witness stands in
    # for the missing team — a witnessed submit verifies like a
    # two-team round. Without a witness, a regular member's submit is
    # refused; crew can still file it pending (the standing rescue
    # path, e.g. an admin verifies it afterwards).
    if t["format"] == "alt_shot" and not covered:
        if (witness_name or "").strip():
            status = "verified"
        elif not await is_crew(interaction):
            await interaction.followup.send(
                "❌ This team is playing solo (no second team on the "
                "tee time), so the card needs a witness — set one with "
                "the **Witness** button, then submit again.",
                ephemeral=True,
            )
            return
    # Play-in-order: the card owner's previous round must be submitted
    # (pending or verified). Crew submitting on someone's behalf bypass
    # this (admin override after the fact).
    if round_number > 1:
        owner_for_gate = card_player_id or submitter_id
        prev_ok = await db.has_completed_round_card(
            db_path, t["id"], owner_for_gate, round_number - 1
        )
        if not prev_ok and team_id is not None:
            # A shared card for the previous round covers every team
            # member — a Mixed tournament's scramble round, or a
            # shared-format round. Without this, nobody could submit
            # the strokeplay round that follows a scramble round.
            prev_rnd = await db.get_round(db_path, t["id"], round_number - 1)
            prev_fmt = (db.effective_round_format(t, prev_rnd)
                        if prev_rnd else t["format"])
            if prev_fmt in SHARED_CARD_FORMATS:
                prev_ok = await db.has_completed_round_team_card(
                    db_path, t["id"], team_id, round_number - 1)
        if not prev_ok:
            if not await is_crew(interaction):
                await interaction.followup.send(
                    f"❌ Round {round_number - 1} must be submitted before "
                    f"playing Round {round_number} — tournament rounds are "
                    "played in order.",
                    ephemeral=True,
                )
                return
    # One scorecard per round per member: a card already submitted for this
    # round (in any tee time — own card or a team card covering the player)
    # blocks a second one.
    owner_name = card_owner_id
    for p in await db.get_tee_time_players(db_path, tt["id"]):
        if p["discord_id"] == card_owner_id:
            owner_name = p["display_name"]
            break
    who_name = f"**{owner_name}**" + (f" (team **{team_name}**)" if team_id else "")
    round_card = await db.find_round_card(
        db_path, t["id"], card_owner_id, round_number
    )
    if round_card is not None and round_card["tee_time_id"] != tt["id"]:
        await interaction.followup.send(
            f"❌ {who_name} already has a submitted card for Round "
            f"{round_number} (in **{round_card['tee_time_label']}**). One "
            "scorecard per round per player — nobody plays a round twice.",
            ephemeral=True,
        )
        return
    # Crew-only edit rule: a COMPLETED card can only be changed by crew
    # (admins, mods, tournament directors). Finalizing your own in-progress
    # card, or a first submission, stays open to tee-time members.
    existing = await db.find_scorecard(
        db_path, t["id"],
        player_discord_id=card_player_id, team_id=team_id,
        tee_time_id=tt["id"], round_number=round_number,
    )
    if (existing is not None and existing["status"] != "in_progress"
            and not await is_admin(interaction)):
        await interaction.followup.send(
            "❌ That scorecard is already submitted — only crew (admins, mods,"
            " tournament directors) can change it. Ask a crew member to fix it.",
            ephemeral=True,
        )
        return
    card_id = await db.upsert_scorecard(
        db_path, t["id"], card_player_id, team_id, tt["id"], scores, status,
        submitted_by=submitter_id, round_number=round_number,
        witness_name=witness_name,
    )
    # Notable scoring events (ace / albatross / top-3 movement) queue
    # pushes; never allowed to break the submit flow.
    new_card = await db.get_scorecard(db_path, card_id)
    if new_card is not None:
        await score_events.detect_score_events(
            db_path, t["id"], card_player_id, existing, new_card,
            display_name=(team_name or None)
            if card_player_id is None else None,
        )
    await leaderboard_render.refresh_leaderboard(bot, db_path, t["id"])

    own_card = card_owner_id == submitter_id
    submitter_name = "you"
    if interaction.guild and not own_card:
        member = interaction.guild.get_member(int(submitter_id))
        if member:
            submitter_name = member.display_name
    who = "your card" if own_card else f"**{owner_name}**"
    entered_by = "Entered by you." if own_card else f"Entered by **{submitter_name}**."
    if team_id:
        who += f" (team **{team_name}**)"
    msg = (f"✅ Score submitted for {who}: **{sum(scores)}** "
           f"(card #{card_id}). {entered_by}")
    if len(await db.list_rounds(db_path, t["id"])) > 1:
        msg += f" — Round {round_number}."
    if status == "verified":
        msg += " Auto-verified — playing partners present. 🤝"
    else:
        msg += ("\n⏳ **Solo round** — this score is PENDING until "
                f"{admin_role_mention(interaction.guild)} verifies it "
                "with `/verify_score`.")
    await interaction.followup.send(msg, ephemeral=True)

    if status == "pending":
        try:
            await interaction.channel.send(
                f"⏳ <@{submitter_id}> submitted a **solo-round** score for "
                f"**{owner_name}** (card #{card_id}) in **{t['name']}** — "
                f"{admin_role_mention(interaction.guild)}, please review "
                "with `/verify_score`."
            )
        except discord.HTTPException:
            pass
def _card_embed(t: dict, card: dict, title_name: str, pars,
                show_round: bool = False) -> discord.Embed:
    scores = json.loads(card["holes_json"])
    n = len(scores)
    half = n // 2
    front = [s for s in scores[:half] if s is not None]
    back = [s for s in scores[half:] if s is not None]
    thru = len(front) + len(back)
    title = f"🃏 {title_name} — {t['name']}"
    if show_round:
        title += f" (Round {card.get('round_number', 1)})"
    embed = discord.Embed(title=title, color=0x1B6CA8)
    embed.description = " ".join(
        f"**{i + 1}**:{s if s is not None else '–'}"
        for i, s in enumerate(scores)
    )
    embed.add_field(name="Front", value=str(sum(front)), inline=True)
    embed.add_field(name="Back", value=str(sum(back)), inline=True)
    embed.add_field(name="Total", value=f"**{card['total']}**", inline=True)
    if pars and len(pars) == n:
        played_pars = [p for p, s in zip(pars, scores) if s is not None]
        tp = sl.format_to_par(sl.to_par(card["total"], played_pars))
        embed.add_field(name="To par", value=tp or "—", inline=True)
    if card["status"] == "verified":
        status = "✅ Verified"
    elif card["status"] == "in_progress":
        status = f"⛳ In progress (thru {thru})"
    else:
        status = "⏳ Pending verification"
    embed.add_field(name="Status", value=status, inline=True)
    if card.get("witness_name"):
        embed.add_field(name="🧾 Witness", value=card["witness_name"], inline=True)
    embed.set_footer(text=f"Card #{card['id']}")
    return embed


class Scoring(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="submit_score", description="Submit your hole-by-hole score")
    @app_commands.autocomplete(tournament=inprogress_tournament_autocomplete,
                               tee_time=_tee_time_choices)
    @app_commands.describe(
        tournament="Defaults to the single in-progress tournament",
        tee_time="Defaults to your tee time (if you only have one)",
    )
    async def submit_score(
        self,
        interaction: discord.Interaction,
        tournament: Optional[int] = None,
        tee_time: Optional[int] = None,
    ):
        db_path = self.bot.db_path
        player_id = str(interaction.user.id)
        # Resolve tee time first (it implies the tournament).
        if tee_time:
            tt = await db.get_tee_time(db_path, tee_time)
            if not tt:
                await interaction.response.send_message(
                    "❌ That tee time wasn't found.", ephemeral=True
                )
                return
            t = await db.get_tournament(db_path, tt["tournament_id"])
            if not t or t["guild_id"] != str(interaction.guild_id):
                await interaction.response.send_message(
                    "❌ That tee time isn't in this server.", ephemeral=True
                )
                return
            if t["status"] != "in_progress":
                await interaction.response.send_message(
                    f"❌ **{t['name']}** hasn't started yet (or is complete).",
                    ephemeral=True,
                )
                return
            if not await db.is_player_in_tee_time(db_path, tt["id"], player_id):
                await interaction.response.send_message(
                    f"❌ You're not in the **{tt['label']}** tee time. "
                    "Join it from `/tee_times` first.",
                    ephemeral=True,
                )
                return
        else:
            t, err = await resolve_tournament(interaction, tournament, ["in_progress"])
            if err:
                await interaction.response.send_message(err, ephemeral=True)
                return
            tt = await db.get_player_tee_time(db_path, t["id"], player_id)
            if not tt:
                await interaction.response.send_message(
                    f"❌ You're not in any tee time for **{t['name']}**. "
                    "Join or create one from `/tee_times` first.",
                    ephemeral=True,
                )
                return
        # Score entry unlocks only after the tee time has passed — crew
        # bypass (Cayden 2026-12-30): crew can open entry at any time.
        if not sl.tee_time_passed(
            tt.get("starts_at") or ""
        ) and not await is_crew(interaction):
            await interaction.response.send_message(
                await _locked_message(tt), ephemeral=True
            )
            return
        players = await db.get_tee_time_players(db_path, tt["id"])
        if not any(p["discord_id"] == player_id for p in players):
            await interaction.response.send_message(
                f"❌ You're not in the **{tt['label']}** tee time. "
                "Join it from `/tee_times` first.",
                ephemeral=True,
            )
            return
        teams: list[dict] = []
        if t["format"] in TEAM_FORMATS:
            teams = await db.get_player_teams(db_path, t["id"], player_id)
            if not teams:
                await interaction.response.send_message(
                    f"❌ You're not on a team in **{t['name']}**. "
                    "Create it first with `/team create`.",
                    ephemeral=True,
                )
                return
        rounds = await db.list_rounds(db_path, t["id"])
        view = ScoreEntryView(self.bot, t, tt, players, teams, player_id,
                              rounds=rounds,
                              is_crew=await is_admin(interaction))
        await view.load_existing()
        view._build_items()
        await interaction.response.send_message(
            embed=view.render(), view=view, ephemeral=True
        )
        view.message = await interaction.original_response()

    @app_commands.command(name="my_score", description="Show your submitted scorecard")
    @app_commands.autocomplete(tournament=active_tournament_autocomplete)
    @app_commands.describe(round_number="Which round to show (defaults to all rounds)")
    async def my_score(self, interaction: discord.Interaction,
                       tournament: Optional[int] = None,
                       round_number: Optional[Literal[1, 2, 3, 4, 5]] = None):
        t, err = await resolve_tournament(
            interaction, tournament, ["in_progress", "completed"]
        )
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        player_id = str(interaction.user.id)
        cards = await self._find_cards(t, player_id, round_number)
        if not cards:
            await interaction.response.send_message(
                f"You haven't submitted a score for **{t['name']}** yet.", ephemeral=True
            )
            return
        pars = [int(x) for x in t["pars"].split(",")] if t.get("pars") else None
        name = interaction.user.display_name
        multi = len(await db.list_rounds(self.bot.db_path, t["id"])) > 1
        await interaction.response.send_message(
            embeds=[_card_embed(t, c, name, pars, show_round=multi) for c in cards],
            ephemeral=True,
        )

    async def _find_cards(self, t: dict, target_id: str,
                          round_number: Optional[int]) -> list[dict]:
        """Latest card(s) for a player (or their team): one per round asked."""
        rounds = await db.list_rounds(self.bot.db_path, t["id"])
        want = [round_number] if round_number else [r["round_number"] for r in rounds]
        cards = []
        for rn in want:
            card = await db.get_latest_player_card(
                self.bot.db_path, t["id"], target_id, round_number=rn)
            if card is None and t["format"] in TEAM_FORMATS:
                for team in await db.get_player_teams(
                        self.bot.db_path, t["id"], target_id):
                    card = await db.get_latest_team_card(
                        self.bot.db_path, t["id"], team["id"], round_number=rn)
                    if card:
                        break
            if card:
                cards.append(card)
        return cards

    @app_commands.command(name="scorecard", description="Show someone's scorecard")
    @app_commands.autocomplete(tournament=active_tournament_autocomplete)
    @app_commands.describe(target="Whose scorecard to view",
                           round_number="Which round to show (defaults to all rounds)")
    async def scorecard(self, interaction: discord.Interaction,
                        target: discord.Member,
                        tournament: Optional[int] = None,
                        round_number: Optional[Literal[1, 2, 3, 4, 5]] = None):
        t, err = await resolve_tournament(
            interaction, tournament, ["in_progress", "completed"]
        )
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        tid = str(target.id)
        cards = await self._find_cards(t, tid, round_number)
        if not cards:
            await interaction.response.send_message(
                f"**{target.display_name}** hasn't submitted a score for "
                f"**{t['name']}** yet.",
                ephemeral=True,
            )
            return
        pars = [int(x) for x in t["pars"].split(",")] if t.get("pars") else None
        multi = len(await db.list_rounds(self.bot.db_path, t["id"])) > 1
        await interaction.response.send_message(
            embeds=[_card_embed(t, c, target.display_name, pars, show_round=multi)
                    for c in cards],
            ephemeral=True,
        )

    # ------------------------------ admin tools -----------------------------
    @app_commands.command(name="verify_score", description="Verify a pending scorecard (admin)")
    @app_commands.describe(card_id="The card # shown on the pending score")
    async def verify_score(self, interaction: discord.Interaction, card_id: int):
        if not await require_admin(interaction):
            return
        card = await db.get_scorecard(self.bot.db_path, card_id)
        if not card:
            await interaction.response.send_message(
                f"❌ No scorecard with ID {card_id}.", ephemeral=True
            )
            return
        if card["status"] == "verified":
            await interaction.response.send_message(
                f"Card #{card_id} is already verified.", ephemeral=True
            )
            return
        if card["status"] == "in_progress":
            await interaction.response.send_message(
                f"❌ Card #{card_id} is still being entered (live) — it can't "
                "be verified until the player submits the full card.",
                ephemeral=True,
            )
            return
        await db.verify_scorecard(self.bot.db_path, card_id, str(interaction.user.id))
        await leaderboard_render.refresh_leaderboard(
            self.bot, self.bot.db_path, card["tournament_id"]
        )
        t = await db.get_tournament(self.bot.db_path, card["tournament_id"])
        await interaction.response.send_message(
            f"✅ Card #{card_id} verified — it's now on the **{t['name']}** leaderboard.",
            ephemeral=True,
        )

    @app_commands.command(name="correct_score", description="Fix a hole score on someone's card (admin)")
    @app_commands.autocomplete(tournament=active_tournament_autocomplete)
    @app_commands.describe(target="Player whose card to fix", hole="Hole number (1-based)",
                           score="Corrected score for that hole",
                           round_number="Which round's card to fix (defaults to latest)")
    async def correct_score(self, interaction: discord.Interaction,
                            target: discord.Member, hole: int, score: int,
                            tournament: Optional[int] = None,
                            round_number: Optional[Literal[1, 2, 3, 4, 5]] = None):
        if not await require_admin(interaction):
            return
        if not 1 <= score <= 15:
            await interaction.response.send_message(
                "❌ Score must be 1-15.", ephemeral=True
            )
            return
        t, err = await resolve_tournament(
            interaction, tournament, ["in_progress", "completed"]
        )
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        if not 1 <= hole <= t["holes"]:
            await interaction.response.send_message(
                f"❌ Hole must be 1-{t['holes']}.", ephemeral=True
            )
            return
        tid = str(target.id)
        if round_number is None:
            # Legacy behavior: the most recently submitted card, any round.
            card = await db.get_latest_player_card(self.bot.db_path, t["id"], tid)
            if card is None and t["format"] in TEAM_FORMATS:
                for team in await db.get_player_teams(
                        self.bot.db_path, t["id"], tid):
                    card = await db.get_latest_team_card(
                        self.bot.db_path, t["id"], team["id"])
                    if card:
                        break
        else:
            cards = await self._find_cards(t, tid, round_number)
            card = cards[0] if cards else None
        if card is None:
            await interaction.response.send_message(
                f"❌ No scorecard found for **{target.display_name}** in **{t['name']}**.",
                ephemeral=True,
            )
            return
        updated = await db.correct_scorecard_hole(
            self.bot.db_path, card["id"], hole - 1, score
        )
        await score_events.detect_score_events(
            self.bot.db_path, t["id"], tid, card, updated,
        )
        await leaderboard_render.refresh_leaderboard(self.bot, self.bot.db_path, t["id"])
        await interaction.response.send_message(
            f"✅ Card #{card['id']}: hole {hole} → **{score}**. "
            f"New total: **{updated['total']}**.",
            ephemeral=True,
        )

    @app_commands.command(name="dq", description="Disqualify a player: remove their scores (admin)")
    @app_commands.autocomplete(tournament=active_tournament_autocomplete)
    async def dq(self, interaction: discord.Interaction, target: discord.Member,
                 tournament: Optional[int] = None):
        if not await require_admin(interaction):
            return
        t, err = await resolve_tournament(
            interaction, tournament, ["registration_open", "in_progress"]
        )
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        tid = str(target.id)
        removed = await db.delete_player_cards(self.bot.db_path, t["id"], tid)
        team_note = ""
        if t["format"] in SHARED_CARD_FORMATS or t["format"] == "mixed":
            # The shared team card can't survive a DQ'd member — remove
            # it for every shared round (all rounds for alt_shot/
            # scramble; only the scramble rounds of a Mixed tournament).
            # A Mixed tournament's strokeplay rounds score per member,
            # so those cards are untouched.
            teams = await db.get_player_teams(self.bot.db_path, t["id"], tid)
            for rnd in await db.list_rounds(self.bot.db_path, t["id"]):
                if (db.effective_round_format(t, rnd)
                        not in SHARED_CARD_FORMATS):
                    continue
                for team in teams:
                    card = await db.get_latest_team_card(
                        self.bot.db_path, t["id"], team["id"],
                        round_number=rnd["round_number"], shared_only=True)
                    if card:
                        await db.delete_scorecard(self.bot.db_path, card["id"])
                        team_note = (f" Team **{team['name']}**'s card was"
                                     " also removed.")
        # No manual unregister: registration is automatic by league /
        # roster, so a DQ removes scores and the tee time only.
        tt = await db.get_player_tee_time(self.bot.db_path, t["id"], tid)
        if tt:
            await db.leave_tee_time(self.bot.db_path, tt["id"], tid)
        await leaderboard_render.refresh_leaderboard(self.bot, self.bot.db_path, t["id"])
        await interaction.channel.send(
            f"🚫 **{target.display_name}** has been disqualified from **{t['name']}** "
            f"({removed} scorecard(s) removed).{team_note}"
        )
        await interaction.response.send_message("✅ DQ processed.", ephemeral=True)

    # -------------------------------- teams ---------------------------------
    team = app_commands.Group(name="team", description="Manage teams (best ball / alternate shot / scramble)")

    @team.command(name="create", description="Create a team")
    @app_commands.autocomplete(tournament=active_tournament_autocomplete)
    async def team_create(self, interaction: discord.Interaction, name: str,
                          tournament: Optional[int] = None):
        t, err = await resolve_tournament(
            interaction, tournament, ["registration_open", "in_progress"]
        )
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        if t["format"] not in TEAM_FORMATS:
            await interaction.response.send_message(
                f"❌ **{t['name']}** is {t['format']} — teams only apply to "
                "best ball / alternate shot / scramble / mixed.",
                ephemeral=True,
            )
            return
        name = name.strip()[:50]
        if not name:
            await interaction.response.send_message("❌ Give the team a name.",
                                                    ephemeral=True)
            return
        if await db.get_team_by_name(self.bot.db_path, t["id"], name):
            await interaction.response.send_message(
                f"❌ A team named **{name}** already exists.", ephemeral=True
            )
            return
        team_id = await db.create_team(self.bot.db_path, t["id"], name,
                                       str(interaction.user.id))
        await db.add_team_member(self.bot.db_path, team_id, str(interaction.user.id))
        if t["format"] == "alt_shot":
            need = "exactly 2"
        elif t["format"] == "mixed":
            need = "exactly 3"
        else:
            need = "2-4"
        await interaction.response.send_message(
            f"✅ Team **{name}** created (you're in). Add teammates with "
            f"`/team add` — {t['format']} needs {need} players.",
            ephemeral=True,
        )

    @team.command(name="add", description="Add a player to your team")
    @app_commands.autocomplete(tournament=active_tournament_autocomplete)
    async def team_add(self, interaction: discord.Interaction, member: discord.Member,
                       tournament: Optional[int] = None):
        t, err = await resolve_tournament(
            interaction, tournament, ["registration_open", "in_progress"]
        )
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        teams = await db.get_player_teams(self.bot.db_path, t["id"],
                                          str(interaction.user.id))
        if not teams:
            await interaction.response.send_message(
                "❌ You're not on a team — create one with `/team create` first.",
                ephemeral=True,
            )
            return
        team = teams[0]
        is_creator = team["created_by"] == str(interaction.user.id)
        if not is_creator and not await require_admin(interaction):
            return
        if not await sync_and_is_registered(
                self.bot.db_path, t, str(member.id)):
            await interaction.response.send_message(
                not_eligible_message(t, subject=f"{member.display_name} is"),
                ephemeral=True,
            )
            return
        members = await db.get_team_members(self.bot.db_path, team["id"])
        # GGA Teams squads are exactly 3; alt-shot pairs exactly 2.
        cap = 3 if t["format"] == "mixed" else 2 if t["format"] == "alt_shot" else 4
        if len(members) >= cap:
            await interaction.response.send_message(
                f"❌ Team **{team['name']}** is full ({cap}).", ephemeral=True
            )
            return
        new = await db.add_team_member(self.bot.db_path, team["id"], str(member.id))
        if new:
            # Cayden's rule: the same two players can't form a second team.
            # If this add recreated an existing pairing, roll it back.
            members = await db.get_team_members(self.bot.db_path, team["id"])
            dup = await db.find_team_by_pair(
                self.bot.db_path, t["id"],
                [m["discord_id"] for m in members],
                exclude_team_id=team["id"])
            if dup is not None:
                await db.remove_team_member(self.bot.db_path, team["id"],
                                            str(member.id))
                await interaction.response.send_message(
                    f"❌ You're already teamed with {member.display_name} as "
                    f"**{dup['name']}** — same pair, one team.", ephemeral=True
                )
                return
        await interaction.response.send_message(
            f"✅ {member.display_name} {'joined' if new else 'is already on'} "
            f"team **{team['name']}** ({len(members) + (1 if new else 0)}/{cap}).",
            ephemeral=True,
        )

    @team.command(name="remove", description="Remove a player from your team")
    @app_commands.autocomplete(tournament=active_tournament_autocomplete)
    async def team_remove(self, interaction: discord.Interaction, member: discord.Member,
                          tournament: Optional[int] = None):
        t, err = await resolve_tournament(
            interaction, tournament, ["registration_open", "in_progress"]
        )
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        teams = await db.get_player_teams(self.bot.db_path, t["id"],
                                          str(interaction.user.id))
        if not teams:
            await interaction.response.send_message("❌ You're not on a team.",
                                                    ephemeral=True)
            return
        team = teams[0]
        if team["created_by"] != str(interaction.user.id) and not await require_admin(interaction):
            return
        removed = await db.remove_team_member(self.bot.db_path, team["id"],
                                              str(member.id))
        await interaction.response.send_message(
            f"✅ {member.display_name} {'removed from' if removed else 'was not on'} "
            f"team **{team['name']}**.",
            ephemeral=True,
        )

    @team.command(name="leave", description="Leave your team")
    @app_commands.autocomplete(tournament=active_tournament_autocomplete)
    async def team_leave(self, interaction: discord.Interaction,
                         tournament: Optional[int] = None):
        t, err = await resolve_tournament(
            interaction, tournament, ["registration_open", "in_progress"]
        )
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        teams = await db.get_player_teams(self.bot.db_path, t["id"],
                                          str(interaction.user.id))
        if not teams:
            await interaction.response.send_message("❌ You're not on a team.",
                                                    ephemeral=True)
            return
        await db.remove_team_member(self.bot.db_path, teams[0]["id"],
                                    str(interaction.user.id))
        await interaction.response.send_message(
            f"✅ You left team **{teams[0]['name']}**.", ephemeral=True
        )

    @team.command(name="list", description="List teams and members")
    @app_commands.autocomplete(tournament=active_tournament_autocomplete)
    async def team_list(self, interaction: discord.Interaction,
                        tournament: Optional[int] = None):
        t, err = await resolve_tournament(
            interaction, tournament,
            ["registration_open", "in_progress", "completed"],
        )
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        teams = await db.get_teams(self.bot.db_path, t["id"])
        embed = discord.Embed(title=f"👥 {t['name']} — Teams ({len(teams)})",
                              color=0x1B6CA8)
        if not teams:
            embed.description = "No teams yet."
        for team in teams[:25]:
            members = await db.get_team_members(self.bot.db_path, team["id"])
            names = ", ".join(m["display_name"] for m in members) or "—"
            embed.add_field(name=f"{team['name']} ({len(members)})",
                            value=names, inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Scoring(bot))
