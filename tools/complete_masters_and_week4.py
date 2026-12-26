"""Formally complete the Masters @ Muirfield AND Teams Week 4
Tobacco Road.

Run in the Render shell BY PATH after deploy:

    python3 /opt/render/project/src/tools/complete_masters_and_week4.py

Cayden approved this on 2026-12-26 ("Yes -- complete the Masters
and Week 4 now"). Both tournaments finished on Squabbit on
2026-12-24 and their scores are in, but neither was run through
the app's Complete action -- and completion is the only moment
season points are written, so ProTour Season 2 (season 6) and
GGA Teams Season 1 (season 8) standings/purses are still missing
these two events:

  * Masters @ Muirfield -- id 26, protour, season 6, 2026-12-16
    to 2026-12-24. Closed in a tie at -6 (TruRob / G00dkn1ght).
    Week 4's no-show penalties were settled 2026-12-25, so
    nothing else is pending on it.
  * Teams Week 4 Tobacco Road -- id 58, gga_teams, season 8,
    2026-12-19 to 2026-12-24. Raiders beat the 49ers -19 to -5.
    The C-pot +7 no-show penalties (Almost Neo / Bills, WaterBoy
    / Rams) were configured and deployed 2026-12-25 (bot b583f35,
    app 7b3595f), so its finals are settled too.

This script performs both completions through the REAL completion
path: it imports the API module and calls the exact
``_finish_tournament(t, award_points=True)`` that
``POST /api/tournaments/{id}/complete`` calls, then enqueues the
same ``tournament_completed`` outbox event per tournament (the
bot's outbox drain posts the final standings in Discord). Nothing
about points, purse splits, or card rarities is reimplemented
here.

Validate-both-first: BOTH tournaments' guards are checked before
anything is completed. If either guard fails, the whole run
aborts having changed nothing and reports which guard failed.

Hard guards per tournament -- abort unless:
  * the resolved DB file exists and holds the tournament,
  * identity matches (id, league, name token),
  * its status is 'registration_open' or 'in_progress',
  * the expected season is among its ACTIVE linked seasons,
  * no season_points / placeholder_season_points rows exist yet
    for that season/tournament, and no purse has been paid.

Idempotent per tournament: if a tournament is already 'completed',
the script prints ALREADY with its current points/purse totals and
treats it as a no-op success -- it does not abort the other one.

Failure is loud: ``_finish_tournament`` swallows award errors into
its returned season_msg ("season points could not be awarded"),
so the script checks that message AND re-reads the database after
each call -- zero points rows, a missing purse payout (when the
tournament has a purse and a real player earned points), or a
status that is not 'completed' all print FAIL and exit nonzero.
"""
import asyncio
import os
import sqlite3
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(_HERE)
API_DIR = os.path.join(REPO_ROOT, "api")

# Render shell fallback: the web service carries BOT_DIR / DB_PATH
# as env vars and a shell should inherit them, but if it does not,
# point at the deployed layout so api/main.py resolves the exact
# production DB the service uses. Locally neither path exists and
# nothing changes (the API tests override main.DB_PATH themselves).
if not os.environ.get("BOT_DIR") and os.path.isdir("/opt/render/project/src/bot"):
    os.environ["BOT_DIR"] = "/opt/render/project/src/bot"
if not os.environ.get("DB_PATH") and os.path.isfile("/data/tournament_bot.db"):
    os.environ["DB_PATH"] = "/data/tournament_bot.db"
if API_DIR not in sys.path:
    sys.path.insert(0, API_DIR)

import main as api  # noqa: E402 -- the API module: the real completion path

db = api.db
lr = api.lr

OPEN_STATUSES = ("registration_open", "in_progress")

TARGETS = [
    {
        "tag": "MASTERS",
        "tournament_id": 26,
        "season_id": 6,
        "league": "protour",
        "name_token": "Muirfield",
    },
    {
        "tag": "WEEK4",
        "tournament_id": 58,
        "season_id": 8,
        "league": "gga_teams",
        "name_token": "Tobacco Road",
    },
]


def _totals(db_path, target):
    """(real points rows, real points, placeholder rows,
    placeholder points, purse entries, purse total) for one
    target tournament/season. Read-only verification reads."""
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error:
        con = sqlite3.connect(db_path)
    try:
        real = con.execute(
            "SELECT COUNT(*), COALESCE(SUM(points), 0) FROM season_points"
            " WHERE season_id = ? AND tournament_id = ?",
            (target["season_id"], target["tournament_id"])).fetchone()
        ph = con.execute(
            "SELECT COUNT(*), COALESCE(SUM(points), 0)"
            " FROM placeholder_season_points"
            " WHERE season_id = ? AND tournament_id = ?",
            (target["season_id"], target["tournament_id"])).fetchone()
        purse = con.execute(
            "SELECT COUNT(*), COALESCE(SUM(amount), 0) FROM wallet_ledger"
            " WHERE tournament_id = ? AND type = 'purse_earning'",
            (target["tournament_id"],)).fetchone()
    finally:
        con.close()
    return real, ph, purse


async def _label(row):
    if row.get("player_discord_id"):
        player = await db.get_player(api.DB_PATH, row["player_discord_id"])
        return db.display_name_of(player, row["player_discord_id"])
    return f"placeholder #{row.get('placeholder_id')}"


async def _validate(db_path, target):
    """Load and guard-check one tournament. Returns (state, t)
    where state is 'ready', 'already', or 'abort:<reason>'.
    Changes nothing."""
    tag = target["tag"]
    tid = target["tournament_id"]
    t = await db.get_tournament(db_path, tid)
    if t is None:
        print(f"ABORT {tag} tournament_not_found id={tid} changed=false")
        return "abort:tournament_not_found", None
    head = (f"{tag} id={t['id']} name={t['name']}"
            f" league={t['league']} status={t['status']}"
            f" purse={t.get('purse')}")
    print(f"BEFORE {head}")
    if (t["id"] != tid or t["league"] != target["league"]
            or target["name_token"] not in (t["name"] or "")):
        print(f"ABORT {tag} identity_mismatch changed=false")
        return "abort:identity_mismatch", None

    real, ph, purse = _totals(db_path, target)
    if t["status"] == "completed":
        print(f"ALREADY {tag} points_real={real[0]} ({real[1]} pts)"
              f" points_placeholder={ph[0]} ({ph[1]} pts)"
              f" purse_entries={purse[0]} purse_total={purse[1]}"
              f" changed=false")
        return "already", t
    if t["status"] not in OPEN_STATUSES:
        print(f"ABORT {tag} unexpected_status status={t['status']}"
              f" changed=false")
        return "abort:unexpected_status", None
    seasons = await db.get_seasons_for_tournament(db_path, tid, "active")
    season_ids = [s["id"] for s in seasons]
    if target["season_id"] not in season_ids:
        print(f"ABORT {tag} season_not_linked"
              f" active_seasons={season_ids} changed=false")
        return "abort:season_not_linked", None
    if real[0] or ph[0]:
        print(f"ABORT {tag} points_already_present real={real[0]}"
              f" placeholder={ph[0]} changed=false")
        return "abort:points_already_present", None
    if purse[0]:
        print(f"ABORT {tag} purse_already_paid entries={purse[0]}"
              f" changed=false")
        return "abort:purse_already_paid", None
    return "ready", t


async def _finish_one(db_path, target, t):
    """Preview, complete, and verify one validated tournament.
    Returns True on verified success."""
    tag = target["tag"]
    tid = target["tournament_id"]

    # Read-only preview from the same function the completion path
    # ranks with -- what is about to be awarded, before it moves.
    preview = await lr.final_standings_points(db_path, tid)
    print(f"PREVIEW {tag} finishers={len(preview)}"
          f" points_total={sum(r['points'] for r in preview)}")
    for row in preview[:5]:
        print(f"TOP {tag} P{row['position']} {await _label(row)}"
              f" points={row['points']}")

    # Reload fresh, exactly as the endpoint's _tournament_or_404
    # hands _finish_tournament a current row.
    t = await db.get_tournament(db_path, tid)
    try:
        result = await api._finish_tournament(t, award_points=True)
    except Exception as exc:  # e.g. the 409 if it raced to completed
        print(f"FAIL {tag} finish_raised {type(exc).__name__}: {exc}")
        return False
    season_msg = (result.get("season_msg") or "").strip()
    print(f"FINISH {tag} season_msg={season_msg or 'none'}")
    award_failed = "could not be awarded" in season_msg

    t_after = await db.get_tournament(db_path, tid)
    real2, ph2, purse2 = _totals(db_path, target)
    print(f"AFTER {tag} status={t_after['status']}"
          f" points_real={real2[0]} ({real2[1]} pts)"
          f" points_placeholder={ph2[0]} ({ph2[1]} pts)"
          f" purse_entries={purse2[0]} purse_total={purse2[1]}")

    problems = []
    if t_after["status"] != "completed":
        problems.append("status_not_completed")
    if award_failed:
        problems.append("season_points_award_failed")
    if real2[0] + ph2[0] == 0:
        problems.append("no_points_rows_written")
    # Placeholders have no wallet, so a purse can only be missing
    # when a real player earned points and still got no entry.
    if t.get("purse") and real2[0] > 0 and purse2[0] == 0:
        problems.append("purse_not_paid")

    if not award_failed and real2[0] + ph2[0] > 0:
        # The endpoint's other half: the bot's outbox drain posts
        # the final standings in Discord off this event.
        await db.enqueue_outbox(
            db_path, "tournament_completed",
            {"tournament_id": tid, "guild_id": api.GUILD_ID})
        print(f"OUTBOX {tag} tournament_completed queued=true")
    else:
        print(f"OUTBOX {tag} tournament_completed queued=false")

    if problems:
        print(f"FAIL {tag} " + " ".join(problems))
        return False
    print(f"DONE {tag} completed=true")
    return True


async def run() -> int:
    db_path = api.DB_PATH
    print(f"DB path={db_path}")
    if not os.path.isfile(db_path):
        print("ABORT db_missing changed=false")
        return 1

    # Phase 1: validate BOTH before anything changes.
    states = {}
    for target in TARGETS:
        state, _t = await _validate(db_path, target)
        states[target["tag"]] = state
    aborts = {tag: s for tag, s in states.items()
              if s.startswith("abort")}
    if aborts:
        for tag, s in aborts.items():
            print(f"ABORT_ALL {tag} guard={s.split(':', 1)[1]}"
                  f" changed=false")
        print("ABORT_ALL no_tournament_completed changed=false")
        return 1

    # Phase 2: finish each ready tournament; 'already' ones are
    # no-op successes.
    ok = True
    for target in TARGETS:
        if states[target["tag"]] == "already":
            continue
        t = await db.get_tournament(db_path, target["tournament_id"])
        if not await _finish_one(db_path, target, t):
            ok = False
    if not ok:
        print("FAIL one_or_more_tournaments_failed")
        return 1
    print("DONE completed=true")
    return 0


def main():
    sys.exit(asyncio.run(run()))


if __name__ == "__main__":
    main()
