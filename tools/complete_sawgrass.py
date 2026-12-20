"""Formally complete the ProTour Players Championship @ Sawgrass.

Run in the Render shell BY PATH after deploy:

    python3 /opt/render/project/src/tools/complete_sawgrass.py

Cayden approved this on 2026-12-20 ("Complete Sawgrass now"). The
tournament (id 39, ProTour, 2026-12-06..12-14) finished on Squabbit
and its scores are imported (86 rows, 32 players), but it was never
run through the app's Complete action -- and completion is the only
moment season points are written, so ProTour Season 2's standings
are still empty. Verified in production before this script was
written: status='registration_open', purse=1500000, linked to the
active season 6, zero season_points rows, zero purse paid.

This script performs the completion through the REAL completion
path: it imports the API module and calls the exact
``_finish_tournament(t, award_points=True)`` that
``POST /api/tournaments/{id}/complete`` calls, then enqueues the
same ``tournament_completed`` outbox event the endpoint enqueues
(the bot's outbox drain posts the final standings in Discord).
Nothing about points, purse splits, or card rarities is
reimplemented here.

Hard guards -- the script aborts without changing anything unless:
  * the resolved DB file exists and holds tournament 39,
  * it is the protour tournament whose name contains "Sawgrass",
  * its status is 'registration_open' or 'in_progress',
  * season 6 is among its ACTIVE linked seasons,
  * no season_points / placeholder_season_points rows exist yet
    for season 6 / tournament 39, and no purse has been paid.

Idempotent: if the tournament is already 'completed', the script
prints the current points/purse totals and exits without acting.

Failure is loud: ``_finish_tournament`` swallows award errors into
its returned season_msg ("season points could not be awarded"), so
the script checks that message AND re-reads the database after the
call -- zero points rows, a missing purse payout, or a status that
is not 'completed' all print FAIL and exit nonzero.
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

TOURNAMENT_ID = 39
EXPECTED_SEASON_ID = 6
EXPECTED_LEAGUE = "protour"
EXPECTED_NAME_TOKEN = "Sawgrass"
OPEN_STATUSES = ("registration_open", "in_progress")


def _totals(db_path):
    """(real points rows, real points, placeholder rows,
    placeholder points, purse entries, purse total) for the target
    tournament/season. Read-only verification reads."""
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error:
        con = sqlite3.connect(db_path)
    try:
        real = con.execute(
            "SELECT COUNT(*), COALESCE(SUM(points), 0) FROM season_points"
            " WHERE season_id = ? AND tournament_id = ?",
            (EXPECTED_SEASON_ID, TOURNAMENT_ID)).fetchone()
        ph = con.execute(
            "SELECT COUNT(*), COALESCE(SUM(points), 0)"
            " FROM placeholder_season_points"
            " WHERE season_id = ? AND tournament_id = ?",
            (EXPECTED_SEASON_ID, TOURNAMENT_ID)).fetchone()
        purse = con.execute(
            "SELECT COUNT(*), COALESCE(SUM(amount), 0) FROM wallet_ledger"
            " WHERE tournament_id = ? AND type = 'purse_earning'",
            (TOURNAMENT_ID,)).fetchone()
    finally:
        con.close()
    return real, ph, purse


async def _label(row):
    if row.get("player_discord_id"):
        player = await db.get_player(api.DB_PATH, row["player_discord_id"])
        return db.display_name_of(player, row["player_discord_id"])
    return f"placeholder #{row.get('placeholder_id')}"


async def run() -> int:
    db_path = api.DB_PATH
    print(f"DB path={db_path}")
    if not os.path.isfile(db_path):
        print("ABORT db_missing changed=false")
        return 1
    t = await db.get_tournament(db_path, TOURNAMENT_ID)
    if t is None:
        print(f"ABORT tournament_not_found id={TOURNAMENT_ID} changed=false")
        return 1
    head = (f"SAWGRASS id={t['id']} name={t['name']}"
            f" league={t['league']} status={t['status']}"
            f" purse={t.get('purse')}")
    print(f"BEFORE {head}")
    if (t["id"] != TOURNAMENT_ID or t["league"] != EXPECTED_LEAGUE
            or EXPECTED_NAME_TOKEN not in (t["name"] or "")):
        print("ABORT identity_mismatch changed=false")
        return 1

    real, ph, purse = _totals(db_path)
    if t["status"] == "completed":
        print(f"ALREADY_COMPLETED points_real={real[0]} ({real[1]} pts)"
              f" points_placeholder={ph[0]} ({ph[1]} pts)"
              f" purse_entries={purse[0]} purse_total={purse[1]}"
              f" changed=false")
        return 0
    if t["status"] not in OPEN_STATUSES:
        print(f"ABORT unexpected_status status={t['status']} changed=false")
        return 1
    seasons = await db.get_seasons_for_tournament(
        db_path, TOURNAMENT_ID, "active")
    season_ids = [s["id"] for s in seasons]
    if EXPECTED_SEASON_ID not in season_ids:
        print(f"ABORT season_not_linked active_seasons={season_ids}"
              f" changed=false")
        return 1
    if real[0] or ph[0]:
        print(f"ABORT points_already_present real={real[0]}"
              f" placeholder={ph[0]} changed=false")
        return 1
    if purse[0]:
        print(f"ABORT purse_already_paid entries={purse[0]} changed=false")
        return 1

    # Read-only preview from the same function the completion path
    # ranks with -- what is about to be awarded, before anything moves.
    preview = await lr.final_standings_points(db_path, TOURNAMENT_ID)
    print(f"PREVIEW finishers={len(preview)}"
          f" points_total={sum(r['points'] for r in preview)}")
    for row in preview[:5]:
        print(f"TOP P{row['position']} {await _label(row)}"
              f" points={row['points']}")

    try:
        result = await api._finish_tournament(t, award_points=True)
    except Exception as exc:  # e.g. the 409 if it raced to completed
        print(f"FAIL finish_raised {type(exc).__name__}: {exc}")
        return 1
    season_msg = (result.get("season_msg") or "").strip()
    print(f"FINISH season_msg={season_msg or 'none'}")
    award_failed = "could not be awarded" in season_msg

    t_after = await db.get_tournament(db_path, TOURNAMENT_ID)
    real2, ph2, purse2 = _totals(db_path)
    print(f"AFTER status={t_after['status']}"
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
    if t.get("purse") and purse2[0] == 0:
        problems.append("purse_not_paid")

    if not award_failed and real2[0] + ph2[0] > 0:
        # The endpoint's other half: the bot's outbox drain posts
        # the final standings in #event-signups off this event.
        await db.enqueue_outbox(
            db_path, "tournament_completed",
            {"tournament_id": TOURNAMENT_ID, "guild_id": api.GUILD_ID})
        print("OUTBOX tournament_completed queued=true")
    else:
        print("OUTBOX tournament_completed queued=false")

    if problems:
        print("FAIL " + " ".join(problems))
        return 1
    print("DONE completed=true")
    return 0


def main():
    sys.exit(asyncio.run(run()))


if __name__ == "__main__":
    main()
