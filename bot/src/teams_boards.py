"""Native GGA Teams boards for the app (Cayden, 2026-12-18).

The same three boards the GGA Discord bot posts — the weekly
Scoreboard (matchups), the Singles board (Round 2, teammates
together), and the season Standings — computed here from the app's
OWN data so the Flutter app can draw them natively instead of
showing the Discord images. The rules are a straight port of the
bot's (~/workspace/gga-profile-bot: src/standings_graphic.py,
src/leaderboard_graphic.py, src/cogs/leaderboard.py,
src/cogs/singles.py); change them there and here together, or the
two sets of boards will drift:

- A team's R2 is the sum of its POSTED players only (partial sums
  show as scores come in); a round's team total is R1 + R2.
- A matchup is FINAL only when both scrambles are in and both
  teams are fully posted in R2; a missing-player penalty closes
  a round (Week 1: Bills +8, Ephraim Israel). Season records move
  only when a team's own matchup goes final; the lower total wins,
  an equal total ties (0-0-1, streak T1).
- Standings order inside a division: wins, then ties, then the
  season total over FINAL matchups only, low first; a team with no
  final total sits last.
- Singles groups order by the team subtotal (posted only), ties on
  team name, scoreless teams last; players order by score with
  unposted last and roster order breaking ties. THRU is "F" once a
  player's R2 has posted, "—" until then — Squabbit publishes no
  mid-round hole progress, so F/— is the only honest thru.

Scores come from leaderboard_render._team_rows — the very helper
the app leaderboard ranks from — so app cards win over Squabbit
imports exactly the way they do on the leaderboard, and these
boards can never disagree with it. (The Discord boards read
Squabbit only; where an app card and Squabbit disagree, the app
board follows the app card, per league rules.)

Week mapping: a Teams season's tournaments in date order are
Weeks 1..N. Matchups come from Cayden's saved 12-week schedule
(2026-12-11; the schedule's "Steelers" are the Ravens). Weeks
13-14 have no saved matchups, so their scoreboard/standings stay
unavailable rather than guessed.

Week 1 (Ozarks National) has NO Squabbit source in the app —
Cayden ruled "leave Ozarks blank" — so the app holds no Week 1
scores, while the Discord records include Week 1. WEEK1_HISTORICAL
_FINALS below seeds the week's final team totals (the Bills total
includes the +8 penalty) for RECORD purposes only: it feeds W-L-T
records, streaks, and standings ordering, and is used only while
the app still holds no counted Week 1 score at all. It is never
shown as a Week 1 scoreboard. If Week 1 scores ever arrive in the
app, the computed boards take over on their own.

Correction path: matchups, historical finals, and penalties are
admin-editable per season/week through the teams-board-config API
endpoint (rows in teams_board_config override the defaults here);
the defaults in this module are the fallback, not a second truth.
"""
from __future__ import annotations

import copy

from src import db
from src import leaderboard_render as lr

# (division, [teams]) — the Discord standings graphic's four
# three-team divisions, GNC left / GAC right.
DIVISIONS: list[tuple[str, list[str]]] = [
    ("GNC NORTH", ["Bears", "Vikings", "Packers"]),
    ("GAC NORTH", ["Browns", "Ravens", "Colts"]),
    ("GNC WEST", ["Cowboys", "49ers", "Rams"]),
    ("GAC EAST", ["Bills", "Dolphins", "Raiders"]),
]

TEAM_DIVISION: dict[str, str] = {
    team: division for division, teams in DIVISIONS for team in teams
}
TEAMS: list[str] = [team for _, teams in DIVISIONS for team in teams]

# Cayden's complete 12-week schedule (2026-12-11), Ravens for the
# schedule's Steelers. Each week: six (home, away) pairings.
DEFAULT_MATCHUPS: dict[int, list[tuple[str, str]]] = {
    1: [("Bears", "Browns"), ("Vikings", "Cowboys"),
        ("Packers", "Bills"), ("49ers", "Dolphins"),
        ("Rams", "Ravens"), ("Raiders", "Colts")],
    2: [("Bears", "Raiders"), ("Vikings", "Browns"),
        ("Packers", "49ers"), ("Rams", "Colts"),
        ("Cowboys", "Dolphins"), ("Bills", "Ravens")],
    3: [("Bears", "Rams"), ("Vikings", "Raiders"),
        ("Packers", "Ravens"), ("49ers", "Browns"),
        ("Cowboys", "Bills"), ("Dolphins", "Colts")],
    4: [("Bears", "Ravens"), ("Vikings", "Colts"),
        ("Packers", "Dolphins"), ("49ers", "Raiders"),
        ("Rams", "Bills"), ("Cowboys", "Browns")],
    5: [("Bears", "Colts"), ("Vikings", "Packers"),
        ("49ers", "Cowboys"), ("Rams", "Dolphins"),
        ("Bills", "Raiders"), ("Ravens", "Browns")],
    6: [("Bears", "Packers"), ("Vikings", "Ravens"),
        ("49ers", "Bills"), ("Rams", "Cowboys"),
        ("Dolphins", "Raiders"), ("Browns", "Colts")],
    7: [("Bears", "49ers"), ("Vikings", "Rams"),
        ("Packers", "Colts"), ("Cowboys", "Raiders"),
        ("Bills", "Browns"), ("Dolphins", "Ravens")],
    8: [("Bears", "Dolphins"), ("Vikings", "49ers"),
        ("Packers", "Browns"), ("Rams", "Raiders"),
        ("Cowboys", "Ravens"), ("Bills", "Colts")],
    9: [("Bears", "Cowboys"), ("Vikings", "Packers"),
        ("49ers", "Rams"), ("Bills", "Raiders"),
        ("Dolphins", "Browns"), ("Ravens", "Colts")],
    10: [("Bears", "Vikings"), ("Packers", "Rams"),
         ("49ers", "Cowboys"), ("Bills", "Dolphins"),
         ("Raiders", "Ravens"), ("Browns", "Colts")],
    11: [("Bears", "Packers"), ("Vikings", "Bills"),
         ("49ers", "Colts"), ("Rams", "Cowboys"),
         ("Dolphins", "Raiders"), ("Ravens", "Browns")],
    12: [("Bears", "Vikings"), ("Packers", "Cowboys"),
         ("49ers", "Rams"), ("Bills", "Dolphins"),
         ("Raiders", "Browns"), ("Ravens", "Colts")],
}

# Missing-player penalties: week -> team -> player -> strokes added
# to the team's R2. The penalty counts as the penalized player's
# entered score (the posted count reads full) and fires only while
# he is his team's ONLY unposted player — before that he just hasn't
# played yet. If he posts later, his real score replaces it.
# Cayden's scale by pot (settled 2026-12-25): A +3 / B +5 / C +7.
# Week 1's Ephraim Israel +8 was a one-off correction above the
# B-pot standard, not the scale. Week 4: Almost Neo (Bills) and
# WaterBoy (Rams), both C pot, were each their team's sole
# unposted R2 player, so +7 each (Cayden 2026-12-25).
DEFAULT_PENALTIES: dict[int, dict[str, dict[str, int]]] = {
    1: {"Bills": {"Ephraim Israel": 8}},
    4: {"Bills": {"Almost Neo": 7}, "Rams": {"WaterBoy": 7}},
}

# Week 1 final team totals (to par), seeded for record purposes
# only — see the module docstring. The Bills' +6 already includes
# Ephraim Israel's +8 no-show penalty.
WEEK1_HISTORICAL_FINALS: dict[str, int] = {
    "Cowboys": -16, "Bears": -14, "Colts": -12, "49ers": -6,
    "Ravens": -6, "Packers": -5, "Browns": -3, "Dolphins": -1,
    "Vikings": 0, "Bills": 6, "Rams": 6, "Raiders": 12,
}
DEFAULT_HISTORICAL_FINALS: dict[int, dict[str, int]] = {
    1: dict(WEEK1_HISTORICAL_FINALS),
}


def format_to_par(value: int | None) -> str | None:
    """To-par display text: -3 / E / +2, None when not posted."""
    if value is None:
        return None
    if value == 0:
        return "E"
    return f"+{value}" if value > 0 else str(value)


# ---------------------------------------------------------------------------
# Pure board logic — ports of the Discord bot's standings/scoreboard rules.
# A "week row" is one team's week as a plain dict:
#   {team, r1_to_par, r2_to_par, total_to_par, posted, penalty}
# with to-par values as ints or None (not posted) and posted either
# (entered, roster_size) or None when the roster is unknown.
# ---------------------------------------------------------------------------

def _team_final(row: dict) -> bool:
    """One team's round is final: its scramble is in and R2 is fully
    entered — every rostered player posted, or a missing-player
    penalty closed the round (the bot's _is_final + the FINAL gate's
    both-scrambles-in rule)."""
    if row.get("r1_to_par") is None:
        return False
    if row.get("penalty"):
        return True
    posted = row.get("posted")
    return bool(posted) and posted[1] > 0 and posted[0] == posted[1]


def matchup_status(home: dict, away: dict) -> str:
    """FINAL / 2ND HALF / HALFTIME / 1ST HALF, the bot's labels."""
    if _team_final(home) and _team_final(away):
        return "FINAL"
    if home.get("r2_to_par") is not None or away.get("r2_to_par") is not None:
        return "2ND HALF"
    if (home.get("r1_to_par") is not None
            and away.get("r1_to_par") is not None):
        return "HALFTIME"
    return "1ST HALF"


def final_matchup_totals(rows_by_name: dict[str, dict],
                         matchups: list[tuple[str, str]]) -> dict[str, int]:
    """{team: total_to_par} for FINAL matchups only — the one gate
    between live scores and season records."""
    totals: dict[str, int] = {}
    for home_name, away_name in matchups:
        home = rows_by_name.get(home_name)
        away = rows_by_name.get(away_name)
        if home is None or away is None:
            continue
        if matchup_status(home, away) == "FINAL":
            totals[home_name] = home["total_to_par"]
            totals[away_name] = away["total_to_par"]
    return totals


def records_from_matchups(totals: dict[str, int],
                          matchups: list[tuple[str, str]]
                          ) -> tuple[dict[str, str], dict[str, str]]:
    """(records, streaks) for one week from FINAL matchup totals:
    the lower total wins, an equal total ties both teams."""
    records: dict[str, str] = {}
    streaks: dict[str, str] = {}
    for home, away in matchups:
        home_total = totals.get(home)
        away_total = totals.get(away)
        if home_total is None or away_total is None:
            continue
        if home_total == away_total:
            records[home] = records[away] = "0-0-1"
            streaks[home] = streaks[away] = "T1"
        else:
            winner, loser = ((home, away) if home_total < away_total
                             else (away, home))
            records[winner], streaks[winner] = "1-0-0", "W1"
            records[loser], streaks[loser] = "0-1-0", "L1"
    return records, streaks


def season_records(weeks) -> tuple[dict[str, str], dict[str, str]]:
    """Cumulative (records, streaks) from finalized weeks in order.

    ``weeks`` is an iterable of (final_totals, matchups), oldest
    first. An undecided matchup adds no result and does not break a
    team's streak; only finalized games count."""
    counts = {team: {"W": 0, "L": 0, "T": 0} for team in TEAMS}
    current: dict[str, tuple[str, int]] = {}
    for totals, matchups in weeks:
        _, weekly_streaks = records_from_matchups(totals, matchups)
        for team, streak in weekly_streaks.items():
            result = streak[0]
            counts.setdefault(team, {"W": 0, "L": 0, "T": 0})[result] += 1
            previous, length = current.get(team, ("", 0))
            current[team] = (result, length + 1 if previous == result else 1)
    records = {
        team: f"{count['W']}-{count['L']}-{count['T']}"
        for team, count in counts.items()
    }
    streaks = {
        team: f"{result}{length}"
        for team, (result, length) in current.items()
    }
    return records, streaks


def _record_parts(record: str) -> tuple[int, int]:
    """(wins, ties) from a "W-L-T" record, (0, 0) when unreadable."""
    try:
        parts = record.split("-")
        return int(parts[0]), (int(parts[2]) if len(parts) > 2 else 0)
    except (ValueError, AttributeError):
        return 0, 0


def sort_division(teams: list[str], records: dict[str, str],
                  season_totals: dict[str, int | None]) -> list[str]:
    """Division order: wins, then ties, then season total (final
    matchups only), low first; a team with no final total sits last."""
    def key(team: str):
        wins, ties = _record_parts(records.get(team, "0-0-0"))
        total = season_totals.get(team)
        return (-wins, -ties, total is None,
                total if total is not None else 0)
    return sorted(teams, key=key)


def order_singles_groups(groups: list[dict]) -> list[dict]:
    """Singles board order, the bot's order_groups: teams by their
    singles subtotal (posted only), low first, scoreless teams last,
    ties on team name; players by score, unposted last, roster order
    breaking ties. Groups are dicts with team/subtotal/players."""
    def player_key(item):
        index, player = item
        value = player.get("to_par")
        return (value is None, value if value is not None else 0, index)

    def team_key(group):
        value = group.get("subtotal_to_par")
        return (value is None, value if value is not None else 0,
                group["team"])

    ordered = []
    for group in groups:
        players = [player for _, player in
                   sorted(enumerate(group["players"]), key=player_key)]
        ordered.append({**group, "players": players})
    return sorted(ordered, key=team_key)


# ---------------------------------------------------------------------------
# Config: defaults above, corrected per season by admin rows in
# teams_board_config (the teams-board-config API endpoints).
# ---------------------------------------------------------------------------

def _valid_matchups(value) -> list[tuple[str, str]] | None:
    """Normalize an admin matchup payload: six pairings covering
    each of the twelve teams exactly once, else None."""
    if not isinstance(value, list) or len(value) != 6:
        return None
    pairs: list[tuple[str, str]] = []
    seen: list[str] = []
    for pair in value:
        if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                or pair[0] not in TEAM_DIVISION
                or pair[1] not in TEAM_DIVISION or pair[0] == pair[1]):
            return None
        pairs.append((str(pair[0]), str(pair[1])))
        seen += [pair[0], pair[1]]
    if sorted(seen) != sorted(TEAMS):
        return None
    return pairs


def _valid_totals(value) -> dict[str, int] | None:
    """Normalize a {team: to-par int} payload (historical finals)."""
    if not isinstance(value, dict) or not value:
        return None
    out: dict[str, int] = {}
    for team, total in value.items():
        if team not in TEAM_DIVISION or not isinstance(total, int):
            return None
        out[str(team)] = total
    return out


def _valid_penalties(value) -> dict[str, dict[str, int]] | None:
    """Normalize a {team: {player: strokes}} payload."""
    if not isinstance(value, dict):
        return None
    out: dict[str, dict[str, int]] = {}
    for team, players in value.items():
        if team not in TEAM_DIVISION or not isinstance(players, dict):
            return None
        inner: dict[str, int] = {}
        for player, strokes in players.items():
            if (not isinstance(player, str) or not player.strip()
                    or not isinstance(strokes, int) or strokes <= 0):
                return None
            inner[player] = strokes
        out[str(team)] = inner
    return out


async def resolve_config(db_path: str, guild_id, season_id: int) -> dict:
    """The effective board config for a season: built-in defaults
    with any admin correction rows overlaid. Returns
    {matchups: {week: [(home, away)]}, penalties: {week: {...}},
     historical_finals: {week: {team: total}}}."""
    config = {
        "matchups": copy.deepcopy(DEFAULT_MATCHUPS),
        "penalties": copy.deepcopy(DEFAULT_PENALTIES),
        "historical_finals": copy.deepcopy(DEFAULT_HISTORICAL_FINALS),
    }
    validators = {"matchups": _valid_matchups,
                  "historical_finals": _valid_totals,
                  "penalties": _valid_penalties}
    for row in await db.get_teams_board_config(db_path, guild_id, season_id):
        week, kind, data = row.get("week"), row.get("kind"), row.get("data")
        if kind not in validators or not isinstance(week, int):
            continue
        if data is None:
            # A stored null clears the default for that week.
            config[kind].pop(week, None)
            continue
        parsed = validators[kind](data)
        if parsed is not None:
            config[kind][week] = parsed
    return config


# ---------------------------------------------------------------------------
# Board computation from the app's own scores.
# ---------------------------------------------------------------------------

def _member_public(member: dict, penalty_strokes: int = 0) -> dict:
    """One singles player row for the API payload. ``penalty_strokes``
    marks a missing-player penalty standing in as this player's
    entered score (his thru reads F, like the Discord boards)."""
    to_par = member.get("to_par")
    if penalty_strokes:
        to_par = penalty_strokes
    return {
        "display_name": member["display_name"],
        "discord_id": member.get("discord_id"),
        "placeholder_id": member.get("placeholder_id"),
        "is_placeholder": bool(member.get("is_placeholder")),
        "to_par": to_par,
        "to_par_display": format_to_par(to_par),
        "thru": "F" if to_par is not None else "—",
        "status": member.get("status"),
        "penalty": penalty_strokes or None,
    }


async def week_team_rows(db_path: str, t: dict,
                         penalties: dict[str, dict[str, int]] | None
                         ) -> list[dict]:
    """Every team's week as a board row, from the app's scores.

    Built on lr._team_rows (the leaderboard's own helper, completed
    cards/imports only — a live in-progress card never moves a
    board), merged over db.get_teams so a scoreless team still
    appears. Missing-player penalties for the week are applied on
    top, mirroring the bot: a penalized player who is his team's
    only unposted player has the penalty as his entered score."""
    penalties = penalties or {}
    rows, _scoreless = await lr._team_rows(db_path, t)
    by_id = {row["team_id"]: row for row in rows}
    rounds = await db.list_rounds(db_path, t["id"])
    out: list[dict] = []
    for team in await db.get_teams(db_path, t["id"]):
        row = by_id.get(team["id"])
        members: list[dict] = []
        r1_to_par = r2_to_par = total_to_par = None
        posted: tuple[int, int] | None = None
        if row is not None:
            total_to_par = row.get("to_par")
            for detail in row.get("rounds", []):
                rn = detail["round_number"]
                fmt = detail.get("format") or db.effective_round_format(
                    t, next((r for r in rounds
                             if r["round_number"] == rn), {}))
                if fmt == "strokeplay":
                    # The singles round: per-player rows ride along
                    # even when nothing has posted yet (all totals
                    # None), so they are read unconditionally.
                    r2_to_par = detail.get("to_par")
                    members = detail.get("member_scores", [])
                    if detail.get("roster_size"):
                        posted = (detail.get("posted", 0),
                                  detail["roster_size"])
                elif detail.get("to_par") is not None:
                    # The shared-card round (R1 scramble).
                    if r1_to_par is None:
                        r1_to_par = detail.get("to_par")
        if not members:
            # No counted strokeplay round: the roster still lists,
            # everyone unposted.
            slots = []
            for m in await db.get_team_members(db_path, team["id"]):
                slots.append({"discord_id": m["discord_id"],
                              "placeholder_id": None,
                              "is_placeholder": False,
                              "display_name": m["display_name"],
                              "to_par": None, "status": "not_started"})
            for ph in await db.get_team_placeholders(db_path, team["id"]):
                ident = await db.ensure_league_placeholder(
                    db_path, t["guild_id"], t["league"],
                    ph["placeholder_name"], t["id"], auto_match=False)
                slots.append({"discord_id": None,
                              "placeholder_id": ident["id"],
                              "is_placeholder": True,
                              "display_name": ph["placeholder_name"],
                              "to_par": None, "status": "not_started"})
            members = slots
            if slots:
                posted = (0, len(slots))
        # Missing-player penalty: fires only for the team's sole
        # unposted player, once every teammate has a counted score.
        penalty = 0
        member_penalties: dict[int, int] = {}
        team_penalties = penalties.get(team["name"], {})
        if team_penalties and members:
            unposted = [i for i, m in enumerate(members)
                        if m.get("to_par") is None]
            if len(unposted) == 1:
                idx = unposted[0]
                pen = team_penalties.get(members[idx]["display_name"])
                if pen:
                    penalty = pen
                    member_penalties[idx] = pen
                    entered = (posted[0] + 1) if posted else 1
                    size = posted[1] if posted else len(members)
                    posted = (entered, size)
                    if r2_to_par is None:
                        r2_to_par = 0
                    r2_to_par += pen
                    total_to_par = (
                        (r1_to_par or 0) + r2_to_par
                        if r1_to_par is not None or r2_to_par is not None
                        else None)
        out.append({
            "team_id": team["id"],
            "team": team["name"],
            "division": TEAM_DIVISION.get(team["name"]),
            "r1_to_par": r1_to_par,
            "r2_to_par": r2_to_par,
            "total_to_par": total_to_par,
            "posted": posted,
            "penalty": penalty,
            "members_r2": [
                _member_public(m, member_penalties.get(i, 0))
                for i, m in enumerate(members)
            ],
        })
    return out


def _team_line(row: dict, record: str | None) -> dict:
    """One team's scoreboard line (also the standings' team base)."""
    return {
        "team": row["team"],
        "team_id": row["team_id"],
        "division": row["division"],
        "record": record,
        "r1_to_par": row["r1_to_par"],
        "r1_display": format_to_par(row["r1_to_par"]),
        "r2_to_par": row["r2_to_par"],
        "r2_display": format_to_par(row["r2_to_par"]),
        "total_to_par": row["total_to_par"],
        "total_display": format_to_par(row["total_to_par"]),
        "posted": ({"entered": row["posted"][0], "size": row["posted"][1]}
                   if row["posted"] else None),
        "penalty": row["penalty"] or None,
        "final": _team_final(row),
    }


async def compute_boards(db_path: str, t: dict) -> dict:
    """The three native boards for one Teams tournament.

    Returns {"available": False, "reason": ...} when the tournament
    is not in a Teams season or its week has no saved matchups;
    otherwise the scoreboard (this week's matchups), the singles
    board (this week's R2, teammates together), and the season
    standings, all from the same pass so they cannot disagree."""
    seasons = await db.get_seasons_for_tournament(
        db_path, t["id"], status=None)
    season = next((s for s in seasons if s.get("league") == "gga_teams"),
                  None)
    if season is None:
        return {"available": False, "reason": "no_teams_season"}
    season_tournaments = await db.get_season_tournaments(
        db_path, season["id"])
    season_tournaments.sort(
        key=lambda x: (x.get("start_date") or "", x["id"]))
    week = next((i + 1 for i, x in enumerate(season_tournaments)
                 if x["id"] == t["id"]), None)
    if week is None:
        return {"available": False, "reason": "not_in_season"}
    config = await resolve_config(db_path, t["guild_id"], season["id"])
    matchups = config["matchups"].get(week)
    if not matchups:
        return {"available": False, "reason": "no_matchups_for_week",
                "week": week, "season_id": season["id"]}

    # Every week up to this one, oldest first: the week's rows, its
    # FINAL totals, and its pairings — the one pass behind records,
    # the scoreboard's record lines, and the standings.
    weeks_data: list[tuple[dict[str, dict], dict[str, int],
                           list[tuple[str, str]]]] = []
    current_rows: list[dict] = []
    for wk, wk_tournament in enumerate(season_tournaments[:week], 1):
        wk_matchups = config["matchups"].get(wk)
        if not wk_matchups:
            continue
        rows = await week_team_rows(
            db_path, wk_tournament, config["penalties"].get(wk))
        rows_by_name = {row["team"]: row for row in rows}
        historical = config["historical_finals"].get(wk)
        any_score = any(
            row["r1_to_par"] is not None or row["r2_to_par"] is not None
            for row in rows)
        if historical is not None and not any_score:
            # Record-purposes seed (Week 1 Ozarks): the app holds no
            # scores for the week, so the seeded finals stand in for
            # its records — never for its scoreboard, which is built
            # from the real (blank) rows below.
            finals = dict(historical)
        else:
            finals = final_matchup_totals(rows_by_name, wk_matchups)
        weeks_data.append((rows_by_name, finals, wk_matchups))
        if wk == week:
            current_rows = rows
    records, streaks = season_records(
        [(finals, wk_matchups) for _, finals, wk_matchups in weeks_data])
    season_totals: dict[str, int | None] = {}
    for team in TEAMS:
        values = [finals[team] for _, finals, _ in weeks_data
                  if team in finals]
        season_totals[team] = sum(values) if values else None

    rows_by_name = {row["team"]: row for row in current_rows}
    scoreboard = []
    for home_name, away_name in matchups:
        home = rows_by_name.get(home_name)
        away = rows_by_name.get(away_name)
        if home is None or away is None:
            continue
        scoreboard.append({
            "status": matchup_status(home, away),
            "home": _team_line(home, records.get(home_name)),
            "away": _team_line(away, records.get(away_name)),
        })
    latest_final = bool(scoreboard) and all(
        m["status"] == "FINAL" for m in scoreboard)

    singles = order_singles_groups([
        {
            "team": row["team"],
            "team_id": row["team_id"],
            "division": row["division"],
            "subtotal_to_par": row["r2_to_par"],
            "subtotal_display": format_to_par(row["r2_to_par"]),
            "posted": ({"entered": row["posted"][0],
                        "size": row["posted"][1]}
                       if row["posted"] else None),
            "penalty": row["penalty"] or None,
            "players": row["members_r2"],
        }
        for row in current_rows
    ])

    standings = []
    for division, teams in DIVISIONS:
        standings.append({
            "division": division,
            "teams": [
                {
                    "team": team,
                    "record": records.get(team, "0-0-0"),
                    "streak": streaks.get(team),
                    "season_total_to_par": season_totals.get(team),
                    "season_total_display": format_to_par(
                        season_totals.get(team)),
                }
                for team in sort_division(teams, records, season_totals)
            ],
        })

    return {
        "available": True,
        "season_id": season["id"],
        "season_name": season.get("name"),
        "week": week,
        "tournament_id": t["id"],
        "tournament_name": t.get("name"),
        "course": t.get("course"),
        "scoreboard": {
            "week": week,
            "status": "FINAL" if latest_final else "IN PROGRESS",
            "matchups": scoreboard,
        },
        "singles": {"week": week, "groups": singles},
        "standings": {
            "through_week": week,
            "latest_week_final": latest_final,
            "divisions": standings,
        },
    }
