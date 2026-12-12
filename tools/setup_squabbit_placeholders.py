"""Attach the first Squabbit sources and seed placeholders/scores.

Run in the Render shell BY PATH after deploy:

    python3 /opt/render/project/src/tools/setup_squabbit_placeholders.py

Idempotent. Tournaments are found by guild + league + exact dates +
name token, never blind IDs. The live public pages are the member and
score source: ProTour Sawgrass (50 rows expected on 2026-12-11),
GGAccessible Southwind (55), and GGA Teams Te Arai North (12 teams,
37 Strokeplay rows including the unrostered stray). Very close unique
Golf+ usernames claim automatically; ambiguous/unmatched names remain
admin-review placeholders. No earlier solo event is backfilled.
Southwind's scores already have handicaps applied by Squabbit and are
official for GGAccessible — app cards do not override them (Cayden,
2026-12-11; see db.squabbit_net_official).
"""
import asyncio
import json
import os
import sys

for _p in ("/opt/render/project/src/bot",
           os.path.expanduser("~/workspace/golf-companion-app/bot")):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from src import db, squabbit  # noqa: E402

DB_PATH = os.environ.get("SQUABBIT_DB_PATH", "/data/tournament_bot.db")
GUILD_ID = "1552784688576466994"
SOURCES = [
    {"key": "protour_sawgrass", "league": "protour", "token": "Sawgrass",
     "start": "2026-12-06", "end": "2026-12-14", "expected_rows": 50,
     "url": "https://app.squabbitgolf.com/w/tournament/r6XRwFlw9qJ"},
    {"key": "ggaccessible_southwind", "league": "ggaccessible",
     "token": "Southwind", "start": "2026-12-07", "end": "2026-12-12",
     "expected_rows": 55,
     "url": "https://app.squabbitgolf.com/w/tournament/l47KkFq84WU"},
    {"key": "gga_teams_te_arai", "league": "gga_teams", "token": "Te Arai",
     "start": "2026-12-12", "end": "2026-12-17", "expected_rows": 49,
     "url": "https://app.squabbitgolf.com/w/tournament/pX2uYMyE0Ia"},
]


async def find_tournament(spec):
    rows = await db._fetchall(
        DB_PATH,
        "SELECT * FROM tournaments WHERE guild_id = ? AND league = ?"
        " AND start_date = ? AND end_date = ?"
        " AND name LIKE ? COLLATE NOCASE",
        (GUILD_ID, spec["league"], spec["start"], spec["end"],
         f"%{spec['token']}%"))
    if len(rows) != 1:
        raise RuntimeError(
            f"{spec['key']}: expected one tournament, found "
            f"{[(r['id'], r['name']) for r in rows]}")
    return rows[0]


async def main():
    await db.init_db(DB_PATH)
    out = {}
    for spec in SOURCES:
        tournament = await find_tournament(spec)
        await db.set_squabbit_source(DB_PATH, tournament["id"], spec["url"], True)
        result = await squabbit.sync_squabbit_source(DB_PATH, tournament["id"])
        identities = await db._fetchall(
            DB_PATH,
            "SELECT status, COUNT(*) AS c FROM league_placeholders"
            " WHERE guild_id = ? AND league = ? GROUP BY status",
            (GUILD_ID, spec["league"]))
        entries = await db._fetchone(
            DB_PATH,
            "SELECT COUNT(*) AS entries,"
            " COUNT(DISTINCT e.tournament_id) AS tournaments"
            " FROM placeholder_entries e"
            " JOIN league_placeholders p ON p.id = e.placeholder_id"
            " WHERE p.guild_id = ? AND p.league = ? AND p.status = 'active'",
            (GUILD_ID, spec["league"]))
        scores = await db._fetchone(
            DB_PATH,
            "SELECT COUNT(*) AS c FROM imported_scores"
            " WHERE tournament_id = ? AND to_par IS NOT NULL"
            " AND suppressed = 0", (tournament["id"],))
        out[spec["key"]] = {
            "tournament_id": tournament["id"], "name": tournament["name"],
            "dates": [tournament["start_date"], tournament["end_date"]],
            "expected_rows_2026_12_11": spec["expected_rows"],
            "sync": result,
            "identity_status": {r["status"]: r["c"] for r in identities},
            "active_placeholder_entries": entries,
            "imported_scores": scores["c"],
        }
    print(json.dumps(out, indent=2, sort_keys=True))


if __name__ == "__main__":
    asyncio.run(main())
