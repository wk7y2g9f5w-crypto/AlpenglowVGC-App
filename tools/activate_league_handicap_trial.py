"""Activate the GGAccessible league handicap shadow trial.

Run in the Render shell BY PATH after deploy:

    python3 /opt/render/project/src/tools/activate_league_handicap_trial.py

Cayden, 2026-12-16: keep the app's course handicap, seed each
player once from Golf+, then adjust only from rounds in that
league -- as a shadow trial, Squabbit net stays official, starting
now mid-season. counts_from is the approval date, so the current
Fazio Canyon event (ending 2026-12-19) is the first that can feed
the handicap and events that had already ended never do, whenever
this script is run. Idempotent: an existing trial keeps its
boundary. Seeds and locks are lazy (first leaderboard/admin read of
a started event), so this script pulls no Golf+ numbers and touches
no scores, modes, points, or purse.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import setup_squabbit_placeholders as setup  # noqa: E402
from src import db  # noqa: E402

COUNTS_FROM = "2026-12-16"
SEASON_START, SEASON_END = "2026-11-09", "2027-02-20"


def _slug(text):
    return "_".join(str(text).split()) or "none"


async def activate():
    await db.init_db(setup.DB_PATH)
    rows = [s for s in await db.list_seasons(
                setup.DB_PATH, setup.GUILD_ID, "ggaccessible")
            if s["status"] == "active"
            and s.get("start_date") == SEASON_START
            and s.get("end_date") == SEASON_END]
    if len(rows) != 1:
        return [f"TRIAL stop=season_not_unique found={len(rows)}"
                " changed=false"]
    season = rows[0]
    before = await db.season_handicap_trial(setup.DB_PATH, season["id"])
    tournaments = await db.get_season_tournaments(
        setup.DB_PATH, season["id"])
    counted = [t for t in tournaments
               if t.get("end_date")
               and str(t["end_date"])[:10] >= COUNTS_FROM]
    counted.sort(key=lambda t: (str(t["end_date"]), t["id"]))
    modes = {t["id"]: await db.tournament_scoring_mode(setup.DB_PATH, t["id"])
             for t in tournaments}
    trial = await db.activate_season_handicap_trial(
        setup.DB_PATH, season["id"], counts_from=COUNTS_FROM)
    modes_after = {t["id"]: await db.tournament_scoring_mode(
                       setup.DB_PATH, t["id"]) for t in tournaments}
    first = counted[0] if counted else None
    return [
        f"TRIAL season={season['id']} name={_slug(season['name'])}"
        f" state={'already_active' if before else 'activated'}"
        f" counts_from={trial['counts_from']}",
        f"EVENTS season={len(tournaments)} counted={len(counted)}"
        f" first={first['id'] if first else 'none'}"
        f" first_name={_slug(first['name']) if first else 'none'}"
        f" first_end={first['end_date'] if first else 'none'}"
        f" modes_unchanged={str(modes == modes_after).lower()}",
    ]


async def main():
    for line in await activate():
        print(line)


if __name__ == "__main__":
    asyncio.run(main())
