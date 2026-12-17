"""Pure scoring logic for the Golf+ tournament bot.

Stdlib only — no discord.py, no database. Safe to unit-test standalone
without a Discord connection.
"""

import math
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional
from zoneinfo import ZoneInfo


# Golf+ round settings stored on each tournament.
TEE_LABELS = {"front": "Front", "middle": "Middle", "back": "Back"}
PIN_LABELS = {"black": "Black", "white": "White", "red": "Red"}
WIND_LABELS = {"low": "Low", "moderate": "Moderate", "severe": "Severe"}
GREEN_LABELS = {"veryfast": "Very Fast", "pro": "Pro"}

# Alpenglow course-adjusted handicaps (Cayden, 2026-12-13). Adjusted
# par is Golf+'s expected scratch score for the exact course/setup.
# Everyone gets the course strokes (adjusted par - par); the player's
# handicap then scales 1.5% for every stroke the setup is over par
# (the gentler strength Cayden picked), so a harder setup helps a
# higher handicap a little more and a setup under par shrinks
# handicaps a little. Handicap uses Golf+'s stored sign: negative is
# a plus handicap.
HANDICAP_SCALING_PER_STROKE = 0.015


def course_handicap_strokes(handicap: float, par: int,
                            adjusted_par: float) -> int:
    """Whole strokes a player gets for one round (may be negative).

    (adjusted_par - par) + handicap * (1 + 0.015*(adjusted_par-par)),
    rounded to whole strokes with .5 up. "Up" means toward positive
    infinity, including negatives: 6.5 -> 7 and -1.5 -> -1, so a plus
    handicap never gives back an extra stroke on an exact half.
    """
    diff = float(adjusted_par) - int(par)
    raw = diff + float(handicap) * (1 + HANDICAP_SCALING_PER_STROKE * diff)
    # 1e-9 absorbs binary float dust on exact halves (77.5-71 etc).
    return math.floor(raw + 0.5 + 1e-9)


# League handicap shadow trial (Cayden, 2026-12-16). A player is
# seeded once from Golf+, then only verified app rounds in that
# league's season move the number. Like Golf+/WHS this counts the
# better rounds, never a plain average (an average would drift
# everyone up from a best-of seed, volatile players most). The seed
# counts like four good rounds and fades as league rounds arrive.
LEAGUE_HANDICAP_SEED_WEIGHT = 4
LEAGUE_HANDICAP_BEST_FRACTION = 0.40
LEAGUE_HANDICAP_UPWARD_CAP = 4.0
LEAGUE_HANDICAP_HOLE_CAP_OVER_PAR = 3


def handicap_differential(holes, pars, adjusted_par: float) -> float:
    """One round as a handicap number, inverse of the strokes formula.

    D = (gross - adjusted par) / (1 + 0.015*(adjusted par - par)),
    so a round on a hard setup is not overstated next to an easy
    one. For handicap purposes only each hole caps at par+3 (there
    is no stroke index for true net double bogey); the official
    gross score is never touched.
    """
    capped = sum(min(int(s), int(p) + LEAGUE_HANDICAP_HOLE_CAP_OVER_PAR)
                 for s, p in zip(holes, pars))
    diff = float(adjusted_par) - sum(int(p) for p in pars)
    return (capped - float(adjusted_par)) / (
        1 + HANDICAP_SCALING_PER_STROKE * diff)


def league_handicap(seed: float, differentials) -> float:
    """Season league handicap from the seed + eligible differentials.

    k = the best 40% of rounds (rounded to the nearest round,
    minimum 1: 2 rounds count 1, 10 count 4, 30 count 12), then
    H = (4*seed + sum(best k)) / (4 + k). No cap downward -- good
    golf counts at once; upward it stops at seed+4 for the season.
    No eligible rounds yet is just the seed.
    """
    diffs = sorted(float(d) for d in differentials)
    if not diffs:
        return float(seed)
    k = max(1, math.floor(LEAGUE_HANDICAP_BEST_FRACTION * len(diffs)
                          + 0.5 + 1e-9))
    raw = (LEAGUE_HANDICAP_SEED_WEIGHT * float(seed) + sum(diffs[:k])) / (
        LEAGUE_HANDICAP_SEED_WEIGHT + k)
    return min(raw, float(seed) + LEAGUE_HANDICAP_UPWARD_CAP)


def format_settings(t) -> str:
    """One-line summary of a tournament's round settings.

    Takes a tournament row (dict-like); unknown values pass through raw
    so older or hand-edited rows never crash rendering.
    """
    tee = TEE_LABELS.get(t.get("tee_position"), t.get("tee_position"))
    pin = PIN_LABELS.get(t.get("pin_position"), t.get("pin_position"))
    wind = WIND_LABELS.get(t.get("wind_strength"), t.get("wind_strength"))
    green = GREEN_LABELS.get(t.get("green_speed"), t.get("green_speed"))
    return f"{tee} tees • {pin} pins • {wind} wind • {green} greens"


def tee_time_unix(starts_at: str) -> int | None:
    """Unix timestamp for a tee time's ``starts_at`` ISO datetime.

    Handles a trailing 'Z' and assumes UTC when the value is naive.
    Returns None when the value can't be parsed.
    """
    try:
        s = (starts_at or "").strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except (ValueError, TypeError, AttributeError):
        return None


def tee_time_passed(starts_at: str) -> bool:
    """True when now (UTC) is at or past the tee time start.

    Fails OPEN (returns True) on unparseable values so a data glitch
    can never brick score entry.
    """
    unix = tee_time_unix(starts_at)
    if unix is None:
        return True
    return time.time() >= unix


def score_button_scores(par: int) -> list[int]:
    """Score-button labels for tap-to-enter: par-2 … par+3.

    Clamped to the 1-15 valid score range so the buttons always submit
    legal scores.
    """
    return [s for s in range(par - 2, par + 4) if 1 <= s <= 15]


def parse_hole_scores(text: str, holes: int) -> list[int]:
    """Parse comma-separated hole scores.

    Returns a list of ints of length ``holes``.
    Raises ValueError with a user-friendly message on any problem.
    """
    parts = [p.strip() for p in text.replace(";", ",").split(",")]
    parts = [p for p in parts if p]
    scores: list[int] = []
    for p in parts:
        if not p.isdigit():
            raise ValueError(
                f"'{p}' is not a whole number. Enter {holes} hole scores "
                f"separated by commas, e.g. {', '.join(['4'] * min(holes, 9))}."
            )
        v = int(p)
        if not 1 <= v <= 15:
            raise ValueError(f"Score {v} is out of range — holes are scored 1-15.")
        scores.append(v)
    if len(scores) != holes:
        raise ValueError(
            f"Expected {holes} hole scores but got {len(scores)}. "
            "Double-check you entered one number per hole."
        )
    return scores


def parse_pars(text: str, holes: int) -> list[int]:
    """Parse comma-separated pars; same shape rules as scores, range 3-6."""
    parts = [p.strip() for p in text.replace(";", ",").split(",")]
    parts = [p for p in parts if p]
    pars: list[int] = []
    for p in parts:
        if not p.isdigit():
            raise ValueError(f"'{p}' is not a whole number.")
        v = int(p)
        if not 3 <= v <= 6:
            raise ValueError(f"Par {v} is out of range — pars are 3-6.")
        pars.append(v)
    if len(pars) != holes:
        raise ValueError(f"Expected {holes} pars but got {len(pars)}.")
    return pars


def total(scores: Iterable[int]) -> int:
    return sum(scores)


def to_par(score_total: int, pars: Optional[Iterable[int]]) -> Optional[int]:
    """Strokes relative to par, or None when pars are unknown."""
    if not pars:
        return None
    return score_total - sum(pars)


def format_to_par(tp: Optional[int]) -> str:
    """'+3' / 'E' / '-2' style formatting ('' when unknown)."""
    if tp is None:
        return ""
    if tp == 0:
        return "E"
    return f"{tp:+d}"


def best_ball_holes(cards: list[list[int]]) -> list[int]:
    """Per-hole best (minimum) across team member cards.

    All cards must cover the same number of holes.
    Raises ValueError on empty input or mismatched lengths.
    """
    if not cards:
        raise ValueError("No scorecards to aggregate.")
    n = len(cards[0])
    for c in cards:
        if len(c) != n:
            raise ValueError("Scorecards cover different numbers of holes.")
    return [min(hole_scores) for hole_scores in zip(*cards)]


def best_ball_total(cards: list[list[int]]) -> int:
    return total(best_ball_holes(cards))


def match_records(matches: Iterable[dict]) -> dict[str, dict[str, int]]:
    """Build W-L-T records from confirmed matches.

    Each match dict needs: player1, player2, winner in
    {'player1', 'player2', 'tie'}.
    Returns {player_id: {'w': int, 'l': int, 't': int}}.
    """
    records: dict[str, dict[str, int]] = {}

    def ensure(pid: str) -> dict[str, int]:
        return records.setdefault(pid, {"w": 0, "l": 0, "t": 0})

    for m in matches:
        p1, p2, winner = m["player1"], m["player2"], m.get("winner")
        if winner == "tie":
            ensure(p1)["t"] += 1
            ensure(p2)["t"] += 1
        elif winner == "player1":
            ensure(p1)["w"] += 1
            ensure(p2)["l"] += 1
        elif winner == "player2":
            ensure(p2)["w"] += 1
            ensure(p1)["l"] += 1
        # unknown/None winner: not a decided match, skip
    return records


def rank_stroke(entries: list[dict]) -> list[dict]:
    """Sort stroke-play entries ascending by total. Entries need 'total'."""
    return sorted(entries, key=lambda e: e["total"])


def rank_scramble(entries: list[dict]) -> list[dict]:
    """Sort scramble team entries ascending by total.

    Each team submits one combined scorecard, so ranking is by team total
    (like stroke play); ties break alphabetically by team name for a stable
    order. Entries need 'total' and may have 'name'.
    """
    return sorted(entries, key=lambda e: (e["total"], str(e.get("name", ""))))


def rank_match_records(records: dict[str, dict[str, int]]) -> list[tuple[str, dict[str, int]]]:
    """Sort match-play records: most wins, then fewest losses, then most ties."""
    return sorted(
        records.items(),
        key=lambda kv: (-kv[1]["w"], kv[1]["l"], -kv[1]["t"]),
    )


# ------------------------------------------------- season points & career stats
_POINTS_TABLE = {1: 100, 2: 90, 3: 80, 4: 70, 5: 60,
                 6: 50, 7: 40, 8: 30, 9: 20, 10: 10}


def points_for_position(pos: int) -> int:
    """Season points for a 1-indexed finishing position.

    Top 10 scale down from 100; everyone else earns 5 participation points.
    """
    try:
        pos = int(pos)
    except (TypeError, ValueError):
        pos = 1
    if pos < 1:
        pos = 1
    return _POINTS_TABLE.get(pos, 5)


def career_stats(rounds: list[dict]) -> dict:
    """Aggregate career stats from verified rounds.

    Each round is ``{"holes": [scores...], "pars": [pars...] | None}``.
    Scoring categories (birdies etc.) and the par streak only count rounds
    with known pars; rounds without pars still count toward totals.
    """
    totals = [sum(r["holes"]) for r in rounds if r.get("holes")]
    stats = {
        "rounds_played": len(rounds),
        "best_total": min(totals) if totals else None,
        "best_to_par": None,
        "avg_total": (sum(totals) / len(totals)) if totals else None,
        "birdies_or_better": 0,
        "pars_made": 0,
        "bogeys": 0,
        "doubles_or_worse": 0,
        "best_par_streak": None,
    }
    best_tp: Optional[int] = None
    best_streak = 0
    pars_known = False
    for r in rounds:
        holes = r.get("holes") or []
        pars = r.get("pars")
        if not pars or len(pars) != len(holes):
            continue
        pars_known = True
        tp = sum(holes) - sum(pars)
        if best_tp is None or tp < best_tp:
            best_tp = tp
        streak = 0
        for score, par in zip(holes, pars):
            diff = score - par
            if diff <= -1:
                stats["birdies_or_better"] += 1
            elif diff == 0:
                stats["pars_made"] += 1
            elif diff == 1:
                stats["bogeys"] += 1
            else:  # diff >= 2
                stats["doubles_or_worse"] += 1
            if score <= par:
                streak += 1
                if streak > best_streak:
                    best_streak = streak
            else:
                streak = 0
    stats["best_to_par"] = best_tp
    stats["best_par_streak"] = best_streak if pars_known else None
    return stats


# ------------------------------------------------- date helpers (scheduling)
def parse_date(text: str):
    """Parse a YYYY-MM-DD string into a ``datetime.date``.

    Raises ValueError with a user-friendly message when the text isn't a
    real calendar date.
    """
    try:
        return datetime.strptime((text or "").strip(), "%Y-%m-%d").date()
    except (ValueError, AttributeError, TypeError):
        raise ValueError(
            f"'{text}' isn't a real calendar date — use YYYY-MM-DD, "
            "e.g. 2026-10-03."
        )


def validate_date_range(start_s: str, end_s: str):
    """Validate a tournament date range.

    Returns ``(start_date, end_date)`` as ``datetime.date`` objects.
    Raises ValueError when either date is invalid or the end predates
    the start.
    """
    start = parse_date(start_s)
    end = parse_date(end_s)
    if end < start:
        raise ValueError("The end date can't be before the start date.")
    return start, end


def round_has_started(start_date_iso: str | None) -> bool:
    """Has a round's play window opened? A round with no start date (or an
    unparseable one) counts as started — it predates per-round dates."""
    if not start_date_iso:
        return True
    try:
        start = parse_date(start_date_iso)
    except ValueError:
        return True
    return datetime.now(timezone.utc).date() >= start


# Round END dates are Pacific dates (Cayden 2026-10-21): a round stays
# open through the end of its end date in America/Los_Angeles, so the
# cutoff lands at Pacific midnight instead of 5pm Pacific (midnight UTC).
# Round starts are unchanged — round_has_started keeps the UTC-date rule.
ROUND_END_TIMEZONE = ZoneInfo("America/Los_Angeles")


def pacific_today():
    """Today's date in America/Los_Angeles, the round-end timezone."""
    return datetime.now(ROUND_END_TIMEZONE).date()


def round_has_ended(end_date_iso: str | None, today=None) -> bool:
    """Has a round's play window closed? A round with no end date (or an
    unparseable one) never closes. The end day itself counts as open
    through midnight Pacific. ``today`` (a Pacific date) is injectable
    so boundary tests never depend on the wall clock."""
    if not end_date_iso:
        return False
    try:
        end = parse_date(end_date_iso)
    except ValueError:
        return False
    if isinstance(today, str):
        today = parse_date(today)
    elif isinstance(today, datetime):
        today = today.date()
    return (today or pacific_today()) > end


def tournament_position(t, today=None) -> str:
    """Date-driven display position: NOT OPEN / OPEN / LIVE / PAST.

    Mirrors the app (Cayden 2026-12-12): dates drive what players
    see because the stored status can lag, and registration is
    automatic so "registration open" is never shown. The stored DB
    status itself is unchanged; ``completed`` is always PAST. A
    tournament unlocks the day before its start date (OPEN), is LIVE
    through its end date Pacific, then PAST. Legacy dateless rows:
    one already in progress stays LIVE, any other with no usable
    start date is NOT OPEN. ``today`` is injectable for tests.
    """
    if t.get("status") == "completed":
        return "PAST"
    if isinstance(today, str):
        today = parse_date(today)
    elif isinstance(today, datetime):
        today = today.date()
    today = today or pacific_today()

    def _date(value):
        try:
            return parse_date(value) if value else None
        except ValueError:
            return None

    start, end = _date(t.get("start_date")), _date(t.get("end_date"))
    if end is not None and today > end:
        return "PAST"
    if start is None:
        return "LIVE" if t.get("status") == "in_progress" else "NOT OPEN"
    if today < start - timedelta(days=1):
        return "NOT OPEN"
    if today < start:
        return "OPEN"
    return "LIVE"


def validate_round_dates(start_s: str | None, end_s: str | None,
                         tour_start_s: str | None,
                         tour_end_s: str | None):
    """Validate a round's date window inside its tournament's window.

    Either side may be None (falls back to the tournament default). Returns
    ``(start_iso, end_iso)`` with Nones preserved. Raises ValueError on a
    bad range or a window outside the tournament's overall dates.
    """
    if start_s is None and end_s is None:
        return None, None
    start = parse_date(start_s) if start_s else None
    end = parse_date(end_s) if end_s else None
    if start and end and end < start:
        raise ValueError("The round's end date can't be before its start date.")
    tour_start = parse_date(tour_start_s) if tour_start_s else None
    tour_end = parse_date(tour_end_s) if tour_end_s else None
    if tour_start and start and start < tour_start:
        raise ValueError("The round can't start before the tournament starts.")
    if tour_end and end and end > tour_end:
        raise ValueError("The round can't end after the tournament ends.")
    return (start.isoformat() if start else None,
            end.isoformat() if end else None)


_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def format_date(iso_or_none: str | None) -> str:
    """'2026-10-03' -> 'Oct 3'. Returns 'TBD' for missing/invalid input."""
    if not iso_or_none:
        return "TBD"
    try:
        d = parse_date(iso_or_none)
    except ValueError:
        return "TBD"
    return f"{_MONTHS[d.month - 1]} {d.day}"


def format_date_range(start_iso: str | None, end_iso: str | None) -> str:
    """'2026-10-03','2026-10-10' -> 'Oct 3 – Oct 10'.

    A single-day range renders as just 'Oct 3'; missing dates render 'TBD'.
    """
    if not start_iso or not end_iso:
        return "TBD"
    try:
        start, end = validate_date_range(start_iso, end_iso)
    except ValueError:
        return "TBD"
    start_s = f"{_MONTHS[start.month - 1]} {start.day}"
    if start == end:
        return start_s
    return f"{start_s} – {_MONTHS[end.month - 1]} {end.day}"


# ------------------------------------------------------- player-list parsing
def parse_names_list(text: str, max_names: int = 8) -> list[str]:
    """Split a buddies/players input into display names.

    Accepts comma-, semicolon-, or newline-separated names (display names may
    contain spaces, so bare spaces are NOT treated as separators). Discord
    mentions like ``<@123>`` / ``<@!123>`` are kept as-is for later
    resolution. Raises ValueError when no names are found or the cap is
    exceeded.
    """
    parts = re.split(r"[,\n;]+", text or "")
    names = [p.strip() for p in parts if p.strip()]
    if not names:
        raise ValueError("List at least one player, e.g. `Alice, Bob`.")
    if len(names) > max_names:
        raise ValueError(f"Too many players — max {max_names} per round.")
    return names


def split_score_cards(text: str) -> list[str]:
    """Split a scores input into individual scorecard strings on ';'.

    Used by side-quest logging: one card per player for stroke play (in
    player order), a single team card for alt_shot/scramble.
    """
    cards = [(c or "").strip() for c in (text or "").split(";")]
    cards = [c for c in cards if c]
    if not cards:
        raise ValueError("Enter at least one scorecard of hole scores.")
    return cards
