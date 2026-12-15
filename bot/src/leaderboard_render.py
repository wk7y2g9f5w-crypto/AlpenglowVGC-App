"""Live leaderboard rendering.

``build_leaderboard_embed`` is the single source of truth used by both the
``/leaderboard`` command and the auto-refresh that edits the pinned board
message after every scoring event.
"""
import json
from datetime import datetime, timezone

import discord

from src import db
from src import scoring_logic as sl

# Lead-change alerts ("🔄 Lead change! ...") are paused as of 2026-10-11
# per Cayden. Flip back to True to re-enable. This is separate from the
# top-3 shake-up highlights, which still post to #tournament-notifications.
LEAD_CHANGE_ALERTS_ENABLED = False


def _pars_list(tournament: dict) -> list[int] | None:
    if tournament.get("pars"):
        try:
            return [int(x) for x in tournament["pars"].split(",")]
        except ValueError:
            return None
    return None


def _round_pars(t: dict, rnd: dict) -> list[int] | None:
    """Effective pars for one round: the round's own pars when set
    (per-round course selection), else the tournament's."""
    if rnd.get("pars"):
        try:
            return [int(x) for x in str(rnd["pars"]).split(",")]
        except ValueError:
            pass
    return _pars_list(t)


def _pars_by_round(t: dict, rounds: list[dict]) -> dict[int, list[int] | None]:
    """{round_number: effective pars} for every round of a tournament."""
    return {r["round_number"]: _round_pars(t, r) for r in rounds}


def _format_label(fmt: str) -> str:
    return {
        "stroke": "Stroke play",
        "match": "Match play",
        "best_ball": "Best ball",
        "alt_shot": "Alternate shot",
        "scramble": "Scramble",
        "mixed": "Mixed (per-round)",
    }.get(fmt, fmt)


def _total_suffix(total: int, pars: list[int] | None) -> str:
    tp = sl.format_to_par(sl.to_par(total, pars))
    return f" ({tp})" if tp else ""


def _round_settings_line(r: dict) -> str:
    """'Middle tees • White pins • Moderate wind' for a rounds row."""
    tee = sl.TEE_LABELS.get(r.get("tee_position"), r.get("tee_position"))
    pin = sl.PIN_LABELS.get(r.get("pin_position"), r.get("pin_position"))
    wind = sl.WIND_LABELS.get(r.get("wind_strength"), r.get("wind_strength"))
    return f"{tee} tees • {pin} pins • {wind} wind"


async def _rounds_block(db_path: str, t: dict) -> tuple[int, str]:
    """(num_rounds, settings text) for embeds/announcements."""
    rounds = await db.list_rounds(db_path, t["id"])
    n = len(rounds)
    if n <= 1:
        return n, ""
    lines = [f"🔁 {n} rounds × {t['holes']} holes"]
    for r in rounds:
        lines.append(f"R{r['round_number']}: {_round_settings_line(r)}")
    return n, "\n".join(lines)


async def build_leaderboard_embed(db_path: str, tournament_id: int,
                                  final: bool = False) -> discord.Embed | None:
    """Build the leaderboard embed for a tournament. Returns None if not found."""
    t = await db.get_tournament(db_path, tournament_id)
    if t is None:
        return None
    fmt = t["format"]
    pars = _pars_list(t)
    num_rounds, rounds_text = await _rounds_block(db_path, t)
    if num_rounds > 1:
        header = f"{_format_label(fmt)} • {t['course']}"
        settings_text = rounds_text
    else:
        header = f"{_format_label(fmt)} • {t['holes']} holes • {t['course']}"
        settings_text = f"⛳ {sl.format_settings(t)}"
    title = f"🏆 {t['name']} — {'Final Standings' if final else 'Live Leaderboard'}"
    embed = discord.Embed(
        title=title,
        description=f"{header}\n{settings_text}",
        color=0x2E7D32 if final else 0x1B6CA8,
    )
    if fmt == "stroke":
        await _render_stroke(embed, t, pars, db_path,
                             include_in_progress=not final)
    elif fmt in ("best_ball", "alt_shot", "scramble", "mixed"):
        await _render_teams(embed, t, pars, db_path,
                            include_in_progress=not final)
    elif fmt == "match":
        await _render_match(embed, t, db_path)

    now = int(datetime.now(timezone.utc).timestamp())
    # Discord renders <t:..:R> relative timestamps in footers.
    embed.set_footer(text=f"Updated <t:{now}:R>")
    return embed


def _holes_played(card: dict) -> int:
    """How many holes have an entered score on this card."""
    try:
        return sum(1 for s in json.loads(card["holes_json"]) if s is not None)
    except (ValueError, TypeError):
        return 0


def _partial_round_score(scores: list, pars: list[int] | None
                         ) -> tuple[int, int | None, int]:
    """(total of entered holes, to-par vs pars of entered holes, thru)."""
    thru = sum(1 for s in scores if s is not None)
    total = sum(s for s in scores if s is not None)
    to_par = None
    if pars and len(pars) == len(scores):
        to_par = total - sum(par for par, s in zip(pars, scores)
                             if s is not None)
    return total, to_par, thru


async def _handicap_mode(db_path: str, t: dict) -> bool:
    return (t.get("league") == "ggaccessible"
            and await db.tournament_scoring_mode(db_path, t["id"])
            == "alpenglow_handicap")


async def round_adjusted_par(db_path: str, t: dict, r: dict):
    """(adjusted_par or None, is_override) for a round's exact setup:
    the round's course/tees/pins/wind, the tournament's green speed."""
    return await db.get_adjusted_par(
        db_path, r.get("course") or t["course"], r["tee_position"],
        r["pin_position"], r["wind_strength"], t["green_speed"])


async def dnf_rows(db_path: str, t: dict) -> list[dict]:
    """Real players and active placeholders who missed a closed round.

    A submitted app card or an unsuppressed Squabbit final score counts
    as finishing the round. Placeholder rows carry placeholder_id and
    no Discord id.
    """
    rounds = await db.list_rounds(db_path, t["id"])
    if not rounds:
        return []
    completed: set[tuple[str, int]] = set()
    card_holders: set[str] = set()
    for c in await db.get_scorecards(db_path, t["id"]):
        pid = c["player_discord_id"]
        rn = c.get("round_number") or 1
        if pid is None:
            tid = c.get("team_id")
            if tid is None:
                continue
            for m in await db.get_team_members(db_path, tid):
                card_holders.add(m["discord_id"])
                if c["status"] in ("pending", "verified"):
                    completed.add((m["discord_id"], rn))
            continue
        card_holders.add(pid)
        if c["status"] in ("pending", "verified"):
            completed.add((pid, rn))
    # Alpenglow handicap mode: Squabbit net imports are not official
    # scores, so they don't finish a round either.
    imported = [] if await _handicap_mode(db_path, t) else [
        r for r in await db.list_imported_scores(db_path, t["id"])
        if r["to_par"] is not None and not r["suppressed"]]
    placeholder_done = set()
    for r in imported:
        if r.get("player_discord_id"):
            completed.add((r["player_discord_id"], r["round_number"]))
            card_holders.add(r["player_discord_id"])
        if r.get("placeholder_id"):
            placeholder_done.add((r["placeholder_id"], r["round_number"]))
        if r["kind"] == "team" and r.get("team_id"):
            for m in await db.get_team_members(db_path, r["team_id"]):
                completed.add((m["discord_id"], r["round_number"]))
    pids = set(card_holders)
    for r in await db.get_roster(db_path, t["id"]):
        pids.add(r["discord_id"])
    rows = []
    for pid in sorted(pids):
        missed = next((r["round_number"] for r in rounds
                       if (pid, r["round_number"]) not in completed
                       and sl.round_has_ended(r.get("end_date"))), None)
        if missed is not None:
            player = await db.get_player(db_path, pid)
            rows.append({"player_discord_id": pid, "placeholder_id": None,
                         "is_placeholder": False,
                         "name": db.display_name_of(player, pid),
                         "missed_round": missed})
    if t.get("format") == "stroke":
        for p in await db.list_tournament_placeholders(db_path, t["id"]):
            missed = next(
                (r["round_number"] for r in rounds
                 if (p["id"], r["round_number"]) not in placeholder_done
                 and sl.round_has_ended(r.get("end_date"))), None)
            if missed is not None:
                rows.append({"player_discord_id": None,
                             "placeholder_id": p["id"],
                             "is_placeholder": True,
                             "name": p["display_name"],
                             "missed_round": missed})
    return rows


async def _stroke_ranked(db_path: str, t: dict,
                         include_in_progress: bool = False,
                         include_pending: bool = True,
                         include_dnf: bool = False,
                         ) -> tuple[list[dict], list[dict]]:
    """Stroke leaderboard merging app cards and Squabbit final scores.

    Priority per round is a submitted app card, then Squabbit, then a
    live app card. Pending app cards count only when include_pending;
    they still block Squabbit because the app card owns the slot.

    The exception is an event where Squabbit's net score is official
    (GGAccessible with a Squabbit source or leftover net scores —
    Squabbit applies the handicaps, Cayden 2026-12-11): only imported
    net scores count here. App cards stay stored and score entry stays
    open, but a straight-stroke card is never ranked against net
    scores, live or submitted, so it cannot earn official points or
    purse either (both read this ranking, as do the Discord board and
    the top-three snapshot). A round played only in the app shows as
    awaiting its Squabbit score; it still counts as played for
    play-in-order and DNF, because the player did play it.

    DNF players are left out entirely unless include_dnf — the app
    asks for them so a DNF row can still show (and open) the rounds
    that player did play, resolved by exactly these rules, then
    partitions them back out of the standings itself. Every other
    caller (Discord board, points, purse, leader) keeps the default
    and sees no change.
    """
    net_official = await db.squabbit_net_official(db_path, t)
    handicap_mode = await _handicap_mode(db_path, t)
    rounds = await db.list_rounds(db_path, t["id"])
    # Alpenglow handicap mode (Cayden, 2026-12-13): submitted app
    # gross cards become official net scores via the locked handicap
    # and the round's adjusted par. Squabbit imports never rank (a
    # different formula, no gross under them), live partial cards
    # don't rank (whole-round strokes can't apply to part of a round),
    # and a player with no locked handicap -- or a round with no
    # adjusted par -- is simply unranked until an admin fixes it.
    locks = (await db.list_tournament_handicaps(db_path, t["id"])
             if handicap_mode else {})
    adjusted = {}
    if handicap_mode:
        for r in rounds:
            adjusted[r["round_number"]] = (
                await round_adjusted_par(db_path, t, r))[0]
    cards = await db.get_scorecards(db_path, t["id"])
    pars_by_round = _pars_by_round(t, rounds)
    par_sum = {rn: (sum(p) if p else None)
               for rn, p in pars_by_round.items()}
    latest: dict[tuple[str, int], dict] = {}
    for c in sorted(cards, key=lambda c: c["submitted_at"]):
        if c["player_discord_id"] is not None:
            latest[(c["player_discord_id"], c.get("round_number") or 1)] = c
    participants: dict[tuple, dict] = {}
    for (pid, rn), c in latest.items():
        participants.setdefault(("player", pid),
                                {"cards": {}, "imported": {}})["cards"][rn] = c
    placeholders = {p["id"]: p for p in
                    await db.list_tournament_placeholders(db_path, t["id"])}
    for r in ([] if handicap_mode
              else await db.list_imported_scores(db_path, t["id"])):
        if r["kind"] != "solo" or r["to_par"] is None or r["suppressed"]:
            continue
        if r.get("player_discord_id"):
            key = ("player", r["player_discord_id"])
        elif r.get("placeholder_id") in placeholders:
            key = ("placeholder", r["placeholder_id"])
        else:
            continue
        participants.setdefault(key, {"cards": {}, "imported": {}})[
            "imported"][r["round_number"]] = r

    dnf = await dnf_rows(db_path, t)
    dnf_players = {d["player_discord_id"] for d in dnf
                   if d.get("player_discord_id")}
    dnf_placeholders = {d["placeholder_id"] for d in dnf
                        if d.get("placeholder_id")}
    ranked, pending = [], []
    for (kind, ident), data in participants.items():
        if not include_dnf and (
                (kind == "player" and ident in dnf_players) or
                (kind == "placeholder" and ident in dnf_placeholders)):
            continue
        if kind == "player":
            player = await db.get_player(db_path, ident)
            name = db.display_name_of(player, ident)
        else:
            name = placeholders[ident]["display_name"]
        detail, total, pars_entered, counted = [], 0, 0, 0
        pars_complete, on_course, pend_rounds = True, False, 0
        for r in rounds:
            rn = r["round_number"]
            c = data["cards"].get(rn)
            imp = data["imported"].get(rn)
            entry = None
            if handicap_mode:
                lock = locks.get(ident) if kind == "player" else None
                adj = adjusted.get(rn)
                if c is not None and c["status"] == "pending":
                    pend_rounds += 1
                if (c is not None and lock is not None and adj is not None
                        and par_sum.get(rn) is not None
                        and (c["status"] == "verified"
                             or (c["status"] == "pending"
                                 and include_pending))):
                    strokes = sl.course_handicap_strokes(
                        lock["handicap"], par_sum[rn], adj)
                    net = c["total"] - strokes
                    entry = {"round_number": rn, "total": net,
                             "to_par": net - par_sum[rn],
                             "gross_total": c["total"],
                             "handicap_strokes": strokes,
                             "handicap": lock["handicap"],
                             "adjusted_par": adj,
                             "status": c["status"], "thru": t["holes"],
                             "source": "Alpenglow"}
            elif not net_official and c is not None \
                    and c["status"] == "verified":
                entry = {"round_number": rn, "total": c["total"],
                         "to_par": (c["total"] - par_sum[rn]
                                    if par_sum.get(rn) is not None else None),
                         "status": "verified", "thru": t["holes"],
                         "source": "Alpenglow"}
            elif not net_official and c is not None \
                    and c["status"] == "pending":
                pend_rounds += 1
                if include_pending:
                    entry = {"round_number": rn, "total": c["total"],
                             "to_par": (c["total"] - par_sum[rn]
                                        if par_sum.get(rn) is not None else None),
                             "status": "pending", "thru": t["holes"],
                             "source": "Alpenglow"}
            elif imp is not None:
                par = par_sum.get(rn)
                entry = {"round_number": rn,
                         "total": (par or 0) + imp["to_par"],
                         "to_par": imp["to_par"], "status": "squabbit",
                         "thru": t["holes"], "source": "Squabbit",
                         "imported_score_id": imp["id"]}
            elif not net_official and c is not None \
                    and c["status"] == "in_progress" \
                    and include_in_progress and _holes_played(c) > 0:
                subtotal, sub_to_par, thru = _partial_round_score(
                    json.loads(c["holes_json"]), pars_by_round.get(rn))
                entry = {"round_number": rn, "total": subtotal,
                         "to_par": sub_to_par, "status": "in_progress",
                         "thru": thru, "source": "Alpenglow"}
                on_course = True
            if entry is None:
                detail.append({"round_number": rn, "total": None,
                               "to_par": None,
                               "status": ("missing_adjusted_par"
                                          if handicap_mode and c
                                          and adjusted.get(rn) is None
                                          else "missing_handicap"
                                          if handicap_mode and c
                                          and locks.get(ident) is None
                                          else "awaiting_squabbit"
                                          if net_official and c
                                          else c["status"] if c
                                          else "not_started"),
                               "thru": 0})
                continue
            detail.append(entry)
            total += entry["total"]; counted += 1
            if entry["to_par"] is None:
                pars_complete = False
            else:
                pars_entered += entry["total"] - entry["to_par"]
        if not counted:
            # Net-official: a gross-only player is not on the board at
            # all — the app appends the pending list after the
            # standings, where a straight-stroke total would read as
            # a ranking.
            if data["cards"] and not net_official and not handicap_mode:
                pending.append(max(data["cards"].values(),
                                   key=lambda c: c["submitted_at"]))
            continue
        to_par = total - pars_entered if pars_complete else None
        ranked.append({
            "player_discord_id": ident if kind == "player" else None,
            "placeholder_id": ident if kind == "placeholder" else None,
            "is_placeholder": kind == "placeholder",
            "name": name, "total": total, "to_par": to_par,
            "rounds_played": counted, "pending_rounds": pend_rounds,
            "on_course": on_course, "rounds": detail,
            "gross_total": (sum(d["gross_total"] for d in detail
                                if d.get("gross_total") is not None)
                            if handicap_mode else None),
            "handicap": (locks[ident]["handicap"]
                         if handicap_mode and ident in locks else None),
            "_sort": (to_par if to_par is not None else total, total, name),
        })
    ranked.sort(key=lambda r: r.pop("_sort"))
    pending.sort(key=lambda c: c["total"])
    return ranked, pending


def _agg_suffix(total: int, pars: list[int] | None,
                rounds_played: int) -> str:
    """'(+6)' style suffix for an aggregate total across N rounds."""
    tp = sl.format_to_par(sl.to_par(total, (pars or []) * rounds_played))
    return f" ({tp})" if tp else ""


async def _render_stroke(embed: discord.Embed, t: dict,
                         pars: list[int] | None, db_path: str,
                         include_in_progress: bool = False) -> None:
    ranked, pending = await _stroke_ranked(db_path, t,
                                           include_in_progress=include_in_progress)
    dnf = await dnf_rows(db_path, t)

    if not ranked and not pending and not dnf:
        embed.add_field(name="No scores yet",
                        value="Scores will appear here as players enter them.",
                        inline=False)
        return

    multi = any(len(r["rounds"]) > 1 for r in ranked)
    lines = []
    for i, r in enumerate(ranked, start=1):
        mark = " ⏳" if r["pending_rounds"] else ""
        if r.get("on_course"):
            mark += " ⛳"
        prog = (f" ({r['rounds_played']}/{len(r['rounds'])} rounds)"
                if multi and r["rounds_played"] < len(r["rounds"]) else "")
        tp = sl.format_to_par(r["to_par"])
        suffix = f" ({tp})" if tp else ""
        thru = ""
        if r.get("on_course") and not multi:
            live_rounds = [d for d in r["rounds"]
                           if d["status"] == "in_progress"]
            if live_rounds:
                thru = f" (thru {live_rounds[0]['thru']})"
        placeholder = " · Placeholder" if r.get("is_placeholder") else ""
        gross = (f" (gross {r['gross_total']})"
                 if r.get("gross_total") is not None else "")
        lines.append(f"**{i}.** {r['name']}{placeholder} — **{r['total']}**"
                     f"{suffix}{gross}{thru}"
                     f"{prog}{mark}")
        if multi:
            bits = []
            for d in r["rounds"]:
                if d["status"] == "verified":
                    bits.append(f"R{d['round_number']} {d['total']}"
                                f"{_total_suffix(d['total'], pars)}")
                elif d["status"] == "in_progress":
                    bits.append(f"R{d['round_number']} {d['total']} "
                                f"(thru {d['thru']}) ⛳")
                elif d["status"] == "squabbit":
                    bits.append(f"R{d['round_number']} {d['total']} (Squabbit)")
                elif d["status"] == "pending":
                    bits.append(f"R{d['round_number']} ⏳")
            if bits:
                lines.append("  ↳ " + " · ".join(bits))
    if lines:
        embed.add_field(name="Standings", value="\n".join(lines[:25]), inline=False)
    if pending:
        plines = []
        for c in pending:
            player = await db.get_player(db_path, c["player_discord_id"])
            name = db.display_name_of(player, c["player_discord_id"])
            plines.append(f"• ⏳ {name} — **{c['total']}**{_total_suffix(c['total'], pars)}")
        embed.add_field(
            name="Awaiting verification (not ranked)",
            value="\n".join(plines[:10]),
            inline=False,
        )
    if dnf:
        dlines = [
            f"• {d['name']} — **DNF** (missed Round {d['missed_round']})"
            for d in dnf
        ]
        embed.add_field(
            name="Did not finish",
            value="\n".join(dlines[:10]),
            inline=False,
        )


def _best_ball_live(all_scores: list[list[int | None]], pars: list[int] | None
                   ) -> tuple[int, int | None, int]:
    """Per-hole best across member cards using entered holes only.

    Returns (total, to-par vs pars of holes with an entry, thru). Raises
    ValueError on card-length mismatch (caller treats as a card mismatch).
    """
    if not all_scores:
        raise ValueError("no cards")
    n = len(all_scores[0])
    if any(len(s) != n for s in all_scores):
        raise ValueError("card length mismatch")
    par_ok = bool(pars) and len(pars) == n
    bests: list[int] = []
    pars_entered = 0
    for i in range(n):
        entered = [s[i] for s in all_scores if s[i] is not None]
        if not entered:
            continue
        bests.append(min(entered))
        if par_ok:
            pars_entered += pars[i]
    total = sum(bests)
    return total, (total - pars_entered) if par_ok else None, len(bests)


def _strokeplay_round_sum(pairs, rpars, include_in_progress: bool
                          ) -> tuple[int, int | None, int, list[dict], bool]:
    """One strokeplay round's team score: the sum of the members' own
    card totals (GGA Teams, Cayden 2026-12-01).

    ``pairs`` is [(member, latest card or None)] in team order.
    Returns (total, to_par, thru, member_rows, partial). member_rows
    carry each member's total/to_par/thru/status (a member with no
    counted card has total None). ``partial`` is True when fewer than
    all members contributed — the round shows as a partial sum, never
    a crash. Pending (submitted, awaiting verification) cards and
    missing cards contribute nothing; in-progress cards count only
    with include_in_progress, like the shared-card path.
    """
    total = 0
    pars_entered = 0
    pars_complete = True
    thru = 0
    counted = 0
    member_rows: list[dict] = []
    for m, card in pairs:
        row = {"discord_id": m.get("discord_id"),
               "placeholder_id": m.get("placeholder_id"),
               "is_placeholder": bool(m.get("placeholder_id")),
               "display_name": m["display_name"],
               "total": None, "to_par": None, "thru": 0,
               "status": "not_started"}
        if card is not None and card["status"] in ("verified", "pending"):
            if card["status"] == "verified":
                try:
                    scores = json.loads(card["holes_json"])
                except (ValueError, TypeError):
                    scores = None
                if scores is not None:
                    mt, mt_par, mthru = _partial_round_score(scores, rpars)
                    total += mt
                    if mt_par is not None:
                        pars_entered += mt - mt_par
                    else:
                        pars_complete = False
                    thru = max(thru, mthru)
                    counted += 1
                    row.update({"total": mt, "to_par": mt_par,
                                "thru": mthru, "status": "verified"})
            else:  # pending app card owns the slot, Squabbit cannot replace it
                row["status"] = "pending"
        elif m.get("_imported") is not None:
            imp = m["_imported"]
            mt = (sum(rpars) if rpars else 0) + imp["to_par"]
            total += mt; pars_entered += mt - imp["to_par"]
            thru = max(thru, len(rpars or [])); counted += 1
            row.update({"total": mt, "to_par": imp["to_par"],
                        "thru": len(rpars or []), "status": "squabbit",
                        "source": "Squabbit", "imported_score_id": imp["id"]})
        elif card is not None:
            if card["status"] == "in_progress":
                try:
                    scores = json.loads(card["holes_json"])
                except (ValueError, TypeError):
                    scores = None
                if scores is not None and any(s is not None for s in scores):
                    if include_in_progress:
                        mt, mt_par, mthru = _partial_round_score(
                            scores, rpars)
                        total += mt
                        if mt_par is not None:
                            pars_entered += mt - mt_par
                        else:
                            pars_complete = False
                        thru = max(thru, mthru)
                        counted += 1
                        row.update({"total": mt, "to_par": mt_par,
                                    "thru": mthru, "status": "in_progress"})
                    else:
                        row["status"] = "in_progress"
                else:
                    row["status"] = "in_progress"
        member_rows.append(row)
    partial = counted < len(pairs)
    to_par = (total - pars_entered) if pars_complete else None
    return total, to_par, thru, member_rows, partial


async def _team_rows(db_path: str, t: dict,
                     include_in_progress: bool = False
                     ) -> tuple[list[dict], list[str]]:
    """Ranked team rows (each includes team_id) plus scoreless team names.

    Round-aware: best_ball takes the per-hole best within each round, then
    sums round totals; alt_shot/scramble sum each round's shared team card;
    strokeplay (GGA Teams 'mixed' tournaments) sums each member's own card
    total for the round. Rows carry total (aggregate), to_par, rounds_played,
    pending, and a per-round "rounds" breakdown. A round's breakdown entry
    carries its effective format and, for strokeplay rounds, a per-member
    breakdown plus a partial flag when fewer than all members posted.

    With include_in_progress=True, in-progress (live hole-by-hole) cards
    join the board with partial totals and a "thru" count; rows carry
    on_course=True while any counted round is live. With the flag off,
    behavior is exactly as before.
    """
    teams = await db.get_teams(db_path, t["id"])
    rounds = await db.list_rounds(db_path, t["id"])
    pars_by_round = _pars_by_round(t, rounds)
    await db.ensure_team_placeholder_identities(db_path)
    imported = [r for r in await db.list_imported_scores(db_path, t["id"])
                if r["to_par"] is not None and not r["suppressed"]]
    rows: list[dict] = []
    scoreless: list[str] = []
    for team in teams:
        members = await db.get_team_members(db_path, team["id"])
        placeholder_slots = []
        for ph in await db.get_team_placeholders(db_path, team["id"]):
            ident = await db.ensure_league_placeholder(
                db_path, t["guild_id"], t["league"], ph["placeholder_name"],
                t["id"], auto_match=False)
            placeholder_slots.append({
                "discord_id": None, "placeholder_id": ident["id"],
                "display_name": ph["placeholder_name"]})
        slots = members + placeholder_slots
        round_totals: dict[int, int] = {}
        has_pending = False
        on_course = False
        mismatch = False
        detail: list[dict] = []
        pars_entered = 0
        pars_complete = True
        for r in rounds:
            rn = r["round_number"]
            rfmt = db.effective_round_format(t, r)
            rpars = pars_by_round.get(rn)
            if rfmt == "strokeplay":
                pairs = []
                for m in slots:
                    imp = next((x for x in imported
                                if x["kind"] == "team_player"
                                and x["team_id"] == team["id"]
                                and x["round_number"] == rn
                                and ((m.get("discord_id")
                                      and x.get("player_discord_id") == m["discord_id"])
                                     or (m.get("placeholder_id")
                                         and x.get("placeholder_id") == m["placeholder_id"]))),
                               None)
                    card = (await db.get_latest_player_card(
                        db_path, t["id"], m["discord_id"], rn)
                        if m.get("discord_id") else None)
                    pairs.append(({**m, "_imported": imp}, card))
                try:
                    rt, rt_par, thru, member_rows, partial = (
                        _strokeplay_round_sum(pairs, rpars,
                                              include_in_progress))
                except ValueError:
                    mismatch = True
                    break
                counted = sum(1 for mr in member_rows
                              if mr["total"] is not None)
                if counted == 0:
                    any_pending = any(
                        mr["status"] in ("pending", "in_progress")
                        for mr in member_rows)
                    detail.append({
                        "round_number": rn, "total": None,
                        "to_par": None, "thru": 0,
                        "status": "pending" if any_pending
                        else "not_started",
                        "format": rfmt, "member_scores": member_rows,
                        "posted": 0, "roster_size": len(member_rows),
                    })
                    continue
                if partial:
                    has_pending = True
                live_here = any(
                    mr["status"] == "in_progress"
                    and mr["total"] is not None for mr in member_rows)
                if live_here:
                    on_course = True
                round_totals[rn] = rt
                if rt_par is not None:
                    pars_entered += rt - rt_par
                else:
                    pars_complete = False
                detail.append({
                    "round_number": rn, "total": rt, "to_par": rt_par,
                    "thru": thru,
                    "status": "in_progress" if live_here else "verified",
                    "format": rfmt, "member_scores": member_rows,
                    "partial": partial, "posted": counted,
                    "roster_size": len(member_rows),
                    "source": ("Squabbit" if any(
                        x["status"] == "squabbit" for x in member_rows) else None),
                })
                continue
            round_pending = False
            if rfmt in ("alt_shot", "scramble"):
                # One shared team card per round (submitted under the team
                # name). shared_only: a Mixed tournament's strokeplay
                # rounds file per-member cards under the same team_id.
                cards = [await db.get_latest_team_card(
                    db_path, t["id"], team["id"], rn, shared_only=True)]
            else:
                cards = [await db.get_latest_player_card(
                    db_path, t["id"], m["discord_id"], rn) for m in members]
            imp = next((x for x in imported if x["kind"] == "team"
                        and x["team_id"] == team["id"]
                        and x["round_number"] == rn), None) \
                if rfmt == "scramble" else None
            submitted = any(c and c["status"] in ("pending", "verified")
                            for c in cards)
            if imp is not None and not submitted:
                rt = (sum(rpars) if rpars else 0) + imp["to_par"]
                round_totals[rn] = rt
                pars_entered += rt - imp["to_par"]
                detail.append({
                    "round_number": rn, "total": rt, "to_par": imp["to_par"],
                    "thru": len(rpars or []), "status": "squabbit",
                    "format": rfmt, "source": "Squabbit",
                    "imported_score_id": imp["id"]})
                continue
            verified_scores: list[list[int]] = []
            live_scores: list[list[int | None]] = []
            for card in cards:
                if card is None:
                    continue
                if card["status"] == "verified":
                    try:
                        verified_scores.append(json.loads(card["holes_json"]))
                    except (ValueError, TypeError):
                        continue
                elif (card["status"] == "in_progress"
                      and include_in_progress):
                    has_pending = True
                    round_pending = True
                    try:
                        scores = json.loads(card["holes_json"])
                    except (ValueError, TypeError):
                        continue
                    if any(s is not None for s in scores):
                        live_scores.append(scores)
                else:
                    has_pending = True
                    round_pending = True
            counted_live = bool(live_scores)
            if not verified_scores and not live_scores:
                detail.append({"round_number": rn, "total": None,
                               "to_par": None, "thru": 0,
                               "status": "pending" if round_pending
                               else "not_started",
                               "format": rfmt})
                continue
            try:
                if rfmt == "best_ball":
                    rt, rt_par, thru = _best_ball_live(
                        verified_scores + live_scores, rpars)
                else:  # alt_shot / scramble: one shared team card
                    scores = (verified_scores[0] if verified_scores
                              else live_scores[0])
                    rt, rt_par, thru = _partial_round_score(scores, rpars)
            except ValueError:
                mismatch = True
                break
            if counted_live:
                on_course = True
            round_totals[rn] = rt
            if rt_par is not None:
                pars_entered += rt - rt_par
            else:
                pars_complete = False
            detail.append({
                "round_number": rn, "total": rt, "to_par": rt_par,
                "thru": thru,
                "status": "in_progress" if counted_live else "verified",
                "format": rfmt,
            })
        if mismatch:
            scoreless.append(f"{team['name']} (card mismatch)")
            continue
        if not round_totals:
            scoreless.append(team["name"])
            continue
        total = sum(round_totals.values())
        to_par = (total - pars_entered) if pars_complete else None
        sort_key = to_par if to_par is not None else total
        rows.append({"team_id": team["id"], "name": team["name"],
                     "total": total, "to_par": to_par,
                     "members": len(slots), "pending": has_pending,
                     "on_course": on_course,
                     "rounds_played": len(round_totals),
                     "rounds": detail, "_sort": (sort_key, total,
                                                 team["name"])})
    for r in rows:
        r.pop("_sort", None)
    rows.sort(key=lambda r: (r["to_par"] if r["to_par"] is not None
                             else r["total"], r["total"], r["name"]))
    return rows, scoreless


async def _render_teams(embed: discord.Embed, t: dict,
                        pars: list[int] | None, db_path: str,
                        include_in_progress: bool = False) -> None:
    teams = await db.get_teams(db_path, t["id"])
    if not teams:
        embed.add_field(name="No teams yet",
                        value="Create a team with `/team create` first.",
                        inline=False)
        return
    rows, scoreless = await _team_rows(db_path, t,
                                       include_in_progress=include_in_progress)

    multi = any(len(r["rounds"]) > 1 for r in rows)
    if rows:
        lines = []
        for i, r in enumerate(rows, start=1):
            mark = " ⏳" if r["pending"] else ""
            if r.get("on_course"):
                mark += " ⛳"
            prog = (f" ({r['rounds_played']}/{len(r['rounds'])} rounds)"
                    if multi and r["rounds_played"] < len(r["rounds"]) else "")
            thru = ""
            if r.get("on_course") and not multi:
                live_rounds = [d for d in r["rounds"]
                               if d["status"] == "in_progress"]
                if live_rounds:
                    thru = f" (thru {live_rounds[0]['thru']})"
            tp = sl.format_to_par(r["to_par"])
            suffix = f" ({tp})" if tp else ""
            lines.append(
                f"**{i}.** {r['name']} — **{r['total']}**"
                f"{suffix}"
                f" ({r['members']} players){thru}{prog}{mark}"
            )
            if multi:
                bits = []
                for d in r["rounds"]:
                    # The round's own to-par is authoritative: a strokeplay
                    # round's total is the sum of three players' cards, so
                    # recomputing it against one round's pars would be wrong.
                    suffix = ""
                    if d.get("to_par") is not None:
                        tp = sl.format_to_par(d["to_par"])
                        suffix = f" ({tp})" if tp else ""
                    elif d.get("total") is not None:
                        suffix = _total_suffix(d["total"], pars)
                    if d["status"] in ("verified", "squabbit"):
                        posted = (f" {d['posted']}/{d['roster_size']}"
                                  if d.get("roster_size") else "")
                        source = " Squabbit" if d.get("source") == "Squabbit" else ""
                        bits.append(f"R{d['round_number']} {d['total']}"
                                    f"{suffix}{posted}{source}")
                    elif d["status"] == "in_progress":
                        bits.append(f"R{d['round_number']} {d['total']} "
                                    f"(thru {d['thru']}) ⛳")
                    elif d["status"] == "pending":
                        bits.append(f"R{d['round_number']} ⏳")
                if bits:
                    lines.append("  ↳ " + " · ".join(bits))
        embed.add_field(name="Team standings", value="\n".join(lines[:25]), inline=False)
    if scoreless:
        embed.add_field(name="No verified scores yet",
                        value=", ".join(scoreless[:10]), inline=False)


async def _render_match(embed: discord.Embed, t: dict, db_path: str) -> None:
    matches = await db.list_matches(db_path, t["id"], status="confirmed")
    records = sl.match_records(matches)
    if not records:
        embed.add_field(name="No confirmed matches yet",
                        value="Report results with `/report_match`.", inline=False)
    else:
        lines = []
        for i, (pid, rec) in enumerate(sl.rank_match_records(records), start=1):
            player = await db.get_player(db_path, pid)
            name = db.display_name_of(player, pid)
            lines.append(f"**{i}.** {name} — **{rec['w']}W {rec['l']}L {rec['t']}T**")
        embed.add_field(name="Standings", value="\n".join(lines[:25]), inline=False)
    pending = await db.list_matches(db_path, t["id"], status="pending")
    if pending:
        plines = []
        for m in pending[:10]:
            p1 = await db.get_player(db_path, m["player1"])
            p2 = await db.get_player(db_path, m["player2"])
            n1 = db.display_name_of(p1, m["player1"])
            n2 = db.display_name_of(p2, m["player2"])
            note = f" ({m['score_note']})" if m.get("score_note") else ""
            plines.append(f"• {n1} vs {n2}{note} — awaiting confirmation")
        embed.add_field(name="Pending results", value="\n".join(plines), inline=False)


def _leader_sort_str(fmt: str, sort_value) -> str:
    """Canonical comparable string for a leader.

    Stroke/team formats: zero-padded total (lower is better). Match:
    "w-l-t" with each part zero-padded (compared as (w, -l, t)).
    """
    if fmt == "match":
        w, nl, ties = sort_value
        return f"{w:04d}-{-nl:04d}-{ties:04d}"
    return f"{int(sort_value):05d}"


def _is_better_leader(fmt: str, old_sort: str, new_sort: str) -> bool:
    """True when the new leader's sort value strictly beats the stored one."""
    try:
        if fmt == "match":
            ow, ol, ot = (int(x) for x in old_sort.split("-"))
            nw, nl, nt = (int(x) for x in new_sort.split("-"))
            return (nw, -nl, nt) > (ow, -ol, ot)
        return int(new_sort) < int(old_sort)
    except (ValueError, TypeError, AttributeError):
        return False


async def get_leader(db_path: str, tournament_id: int) -> dict | None:
    """Current leader: {"key", "name", "scoreline", "sort_value"}.

    key = player discord_id (stroke/match) or team name (team formats);
    sort_value is the canonical comparable string from _leader_sort_str.
    Returns None when nothing is ranked yet.
    """
    t = await db.get_tournament(db_path, tournament_id)
    if t is None:
        return None
    pars = _pars_list(t)
    fmt = t["format"]
    if fmt == "stroke":
        ranked, _ = await _stroke_ranked(db_path, t)
        if not ranked:
            return None
        c = ranked[0]
        return {
            "key": (c["player_discord_id"]
                        or f"placeholder:{c['placeholder_id']}"),
            "name": c["name"],
            "scoreline": f"{c['total']}"
                         f"{_agg_suffix(c['total'], pars, c['rounds_played'])}",
            "sort_value": _leader_sort_str(fmt, c["total"]),
        }
    if fmt in ("best_ball", "alt_shot", "scramble", "mixed"):
        rows, _ = await _team_rows(db_path, t)
        if not rows:
            return None
        r = rows[0]
        # The row's own cumulative to-par is authoritative: a strokeplay
        # round's total sums three players' cards, so recomputing it
        # against one round's pars would be wrong.
        if r["to_par"] is not None:
            tp = sl.format_to_par(r["to_par"])
            suffix = f" ({tp})" if tp else ""
        else:
            suffix = _agg_suffix(r["total"], pars, r["rounds_played"])
        return {
            "key": r["name"],
            "name": r["name"],
            "scoreline": f"{r['total']}{suffix}",
            "sort_value": _leader_sort_str(fmt, r["total"]),
        }
    if fmt == "match":
        matches = await db.list_matches(db_path, t["id"], status="confirmed")
        ranked = sl.rank_match_records(sl.match_records(matches))
        if not ranked:
            return None
        pid, rec = ranked[0]
        player = await db.get_player(db_path, pid)
        return {
            "key": pid,
            "name": db.display_name_of(player, pid),
            "scoreline": f"{rec['w']}W {rec['l']}L {rec['t']}T",
            "sort_value": _leader_sort_str(fmt, (rec["w"], -rec["l"], rec["t"])),
        }
    return None


async def final_standings_points(db_path: str, tournament_id: int) -> list[dict]:
    """Per-player season-points rows for a tournament.

    Returns real-player and/or placeholder identity rows. Only complete
    finishes earn official points. Ties share the position's points.
    Team formats keep the existing half-points rule for every real or
    placeholder roster slot; a typed partner_name still earns nothing.
    """
    t = await db.get_tournament(db_path, tournament_id)
    if t is None:
        return []
    fmt = t["format"]
    rows: list[dict] = []

    def _rank_key(r: dict):
        """Ranking key shared with display order (to-par when known)."""
        return r["to_par"] if r.get("to_par") is not None else r["total"]

    def award(ranked: list[tuple[int, list[str]]]) -> None:
        """ranked = [(total_or_key, [player_ids...])] in standing order."""
        prev = None
        pos = 0
        for i, (key, pids) in enumerate(ranked):
            if key != prev:
                pos = i + 1
                prev = key
            pts = sl.points_for_position(pos)
            for pid in pids:
                identity = pid if isinstance(pid, dict) else {
                    "player_discord_id": pid, "placeholder_id": None}
                rows.append({**identity, "position": pos, "points": pts})

    if fmt == "stroke":
        ranked, _ = await _stroke_ranked(db_path, t, include_pending=False)
        num_rounds = len(await db.list_rounds(db_path, t["id"]))
        ranked = [c for c in ranked if c["rounds_played"] == num_rounds]
        award([(_rank_key(c), [{"player_discord_id": c["player_discord_id"],
                                "placeholder_id": c.get("placeholder_id")}])
               for c in ranked])
    elif fmt in ("best_ball", "alt_shot", "scramble", "mixed"):
        team_rows, _ = await _team_rows(db_path, t)
        num_rounds = len(await db.list_rounds(db_path, t["id"]))
        team_rows = [r for r in team_rows
                     if r["rounds_played"] == num_rounds
                     and all(d.get("total") is not None and not d.get("partial")
                             for d in r["rounds"])]
        best: dict[tuple, tuple[int, int]] = {}
        prev = None
        pos = 0
        for i, r in enumerate(team_rows):
            key = _rank_key(r)
            if key != prev:
                pos = i + 1
                prev = key
            pts = sl.points_for_position(pos) // 2
            identities = [("player", m["discord_id"]) for m in
                          await db.get_team_members(db_path, r["team_id"])]
            for ph in await db.get_team_placeholders(db_path, r["team_id"]):
                ident = await db.ensure_league_placeholder(
                    db_path, t["guild_id"], t["league"],
                    ph["placeholder_name"], t["id"], auto_match=False)
                identities.append(("placeholder", ident["id"]))
            for identity in identities:
                if identity not in best or pos < best[identity][0]:
                    best[identity] = (pos, pts)
        for (kind, ident), (pos, pts) in best.items():
            rows.append({
                "player_discord_id": ident if kind == "player" else None,
                "placeholder_id": ident if kind == "placeholder" else None,
                "position": pos, "points": pts})
    elif fmt == "match":
        matches = await db.list_matches(db_path, t["id"], status="confirmed")
        ranked_records = sl.rank_match_records(sl.match_records(matches))
        award([((rec["w"], rec["l"], rec["t"]), [pid])
               for pid, rec in ranked_records])
    return rows


async def _check_lead_change(bot, db_path: str, t: dict, channel) -> None:
    """Post a lead-change notice when the leader is overtaken. Never raises."""
    try:
        leader = await get_leader(db_path, t["id"])
        if leader is None:
            return
        stored = await db.get_leader(db_path, t["id"])
        if stored is None:
            # First ranked board — establish the baseline silently.
            await db.set_leader(db_path, t["id"],
                                leader["key"], leader["sort_value"])
            return
        if stored["leader_key"] == leader["key"]:
            # Same leader; keep the stored sort value current.
            if stored["leader_sort"] != leader["sort_value"]:
                await db.set_leader(db_path, t["id"],
                                    leader["key"], leader["sort_value"])
            return
        # Different leader: update the baseline, notify only on strict improvement.
        await db.set_leader(db_path, t["id"],
                            leader["key"], leader["sort_value"])
        if t.get("status") == "completed":
            return
        if _is_better_leader(t["format"], stored["leader_sort"],
                             leader["sort_value"]):
            try:
                await channel.send(
                    f"🔄 **Lead change!** {leader['name']} takes the lead in "
                    f"**{t['name']}** ({leader['scoreline']})."
                )
            except Exception:
                pass  # notification is best-effort
    except Exception:
        pass  # lead tracking must never break a refresh


async def refresh_leaderboard(bot, db_path: str, tournament_id: int) -> bool:
    """Re-render and EDIT the pinned leaderboard message. Never raises."""
    try:
        t = await db.get_tournament(db_path, tournament_id)
        if not t or not t.get("leaderboard_channel_id") or not t.get("leaderboard_message_id"):
            return False
        channel = bot.get_channel(int(t["leaderboard_channel_id"]))
        if channel is None:
            try:
                channel = await bot.fetch_channel(int(t["leaderboard_channel_id"]))
            except Exception:
                return False
        try:
            message = await channel.fetch_message(int(t["leaderboard_message_id"]))
        except Exception:
            return False
        embed = await build_leaderboard_embed(db_path, tournament_id)
        if embed is None:
            return False
        await message.edit(embed=embed)
        if LEAD_CHANGE_ALERTS_ENABLED:
            await _check_lead_change(bot, db_path, t, channel)
        return True
    except Exception:
        return False


async def post_leaderboard(bot, db_path: str, guild_id: str,
                           tournament_id: int,
                           channel=None) -> tuple[bool, str]:
    """Post (and pin) the live leaderboard board for a tournament.

    Finds #🏁leaderboard (emoji-first, plain fallback) when no channel is
    given. Stores the channel/message IDs on the tournament row so the
    auto-refresh can edit it in place. Returns (ok, reason).
    """
    from src.cogs.common import find_leaderboard_channel
    t = await db.get_tournament(db_path, tournament_id)
    if t is None:
        return False, "tournament not found"
    if t.get("status") == "completed":
        return False, "tournament is already complete"
    if channel is None:
        channel = find_leaderboard_channel(bot, guild_id)
        if channel is None:
            return False, "no #🏁leaderboard channel"
    embed = await build_leaderboard_embed(db_path, tournament_id)
    if embed is None:
        return False, "could not build leaderboard"
    try:
        msg = await channel.send(
            content=f"📊 **{t['name']}** — live leaderboard:",
            embed=embed,
        )
    except Exception as e:  # noqa: BLE001 - send failure is reported
        return False, f"could not post: {e}"
    try:
        await msg.pin()
    except Exception:
        pass  # board still works unpinned
    await db.set_leaderboard_message(db_path, tournament_id,
                                     channel.id, msg.id)
    return True, ""


async def finalize_leaderboard(bot, db_path: str, tournament_id: int) -> bool:
    """Flip the pinned board to Final Standings. Never raises."""
    try:
        t = await db.get_tournament(db_path, tournament_id)
        if not t or not t.get("leaderboard_channel_id") or not t.get("leaderboard_message_id"):
            return False
        channel = bot.get_channel(int(t["leaderboard_channel_id"]))
        if channel is None:
            try:
                channel = await bot.fetch_channel(int(t["leaderboard_channel_id"]))
            except Exception:
                return False
        try:
            message = await channel.fetch_message(int(t["leaderboard_message_id"]))
        except Exception:
            return False
        embed = await build_leaderboard_embed(db_path, tournament_id, final=True)
        if embed is None:
            return False
        await message.edit(embed=embed)
        return True
    except Exception:
        return False
