"""Compact production check for the Squabbit placeholder setup.

Run in the Render shell BY PATH:

    python3 /opt/render/project/src/tools/verify_squabbit_setup.py

The setup script's long JSON is easy to misread off a shell screen, so
this re-runs each source's sync (idempotent) and prints one short line
per tournament plus one source line. No name lists except the Teams
unmatched names, which are the ones an admin may need to act on.

Tournaments are found exactly as setup finds them (guild + league +
exact dates + name token, never blind IDs) by reusing its specs.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import setup_squabbit_placeholders as setup  # noqa: E402
from src import db, squabbit  # noqa: E402

LABELS = {"protour_sawgrass": "SAW",
          "ggaccessible_southwind": "SOUTH",
          "gga_teams_te_arai": "TEAMS"}


def _v(result, key):
    value = result.get(key)
    return "?" if value is None else value


async def _scores_db(tournament_id):
    row = await db._fetchone(
        setup.DB_PATH,
        "SELECT COUNT(*) AS c FROM imported_scores"
        " WHERE tournament_id = ? AND to_par IS NOT NULL"
        " AND suppressed = 0", (tournament_id,))
    return row["c"]


async def _solo_line(label, spec, tournament, result):
    identities = {r["status"]: r["c"] for r in await db._fetchall(
        setup.DB_PATH,
        "SELECT status, COUNT(*) AS c FROM league_placeholders"
        " WHERE guild_id = ? AND league = ? GROUP BY status",
        (setup.GUILD_ID, spec["league"]))}
    entries = await db._fetchone(
        setup.DB_PATH,
        "SELECT COUNT(*) AS entries,"
        " COUNT(DISTINCT e.tournament_id) AS tournaments"
        " FROM placeholder_entries e"
        " JOIN league_placeholders p ON p.id = e.placeholder_id"
        " WHERE p.guild_id = ? AND p.league = ? AND p.status = 'active'",
        (setup.GUILD_ID, spec["league"]))
    return (
        f"{label} id={tournament['id']} rows={_v(result, 'rows')}"
        f" matched={_v(result, 'matched')}"
        f" placeholders={_v(result, 'placeholders')}"
        f" scores_db={await _scores_db(tournament['id'])}"
        f" entries={entries['entries']} events={entries['tournaments']}"
        f" active={identities.get('active', 0)}"
        f" claimed={identities.get('claimed', 0)}")


async def _teams_line(label, tournament, result):
    unmatched = result.get("unmatched")
    names = ("?" if unmatched is None else
             "|".join(str(n).replace("|", "/").replace("\n", " ")
                      for n in unmatched) or "none")
    return (
        f"{label} id={tournament['id']} rows={_v(result, 'rows')}"
        f" teams={_v(result, 'teams')} players={_v(result, 'players')}"
        f" matched_players={_v(result, 'matched_players')}"
        f" scores_db={await _scores_db(tournament['id'])}"
        f" unmatched={names}")


async def verify(fetch=None):
    """Sync each source once; return the short lines to print."""
    await db.init_db(setup.DB_PATH)
    lines, found = [], {}
    for spec in setup.SOURCES:
        label = LABELS[spec["key"]]
        try:
            tournament = await setup.find_tournament(spec)
        except Exception as exc:
            lines.append(f"{label} error={type(exc).__name__}")
            continue
        found[spec["key"]] = tournament
        result, error = {}, None
        try:
            result = await squabbit.sync_squabbit_source(
                setup.DB_PATH, tournament["id"],
                **({"fetch": fetch} if fetch else {}))
        except Exception as exc:  # DB counts below are still the truth
            error = type(exc).__name__
        if spec["league"] == "gga_teams":
            line = await _teams_line(label, tournament, result)
        else:
            line = await _solo_line(label, spec, tournament, result)
        lines.append(line + (f" sync_error={error}" if error else ""))

    sources = [await db.get_squabbit_source(setup.DB_PATH, t["id"])
               for t in found.values()]
    attached = [s for s in sources if s is not None]
    south = found.get("ggaccessible_southwind")
    net = (await db.squabbit_net_official(setup.DB_PATH, south)
           if south else False)
    lines.append(
        f"SOURCES attached={len(attached)}/{len(setup.SOURCES)}"
        f" paused={sum(1 for s in attached if not s['enabled'])}"
        f" last_errors={sum(1 for s in attached if s['last_error'])}"
        f" south_net_official={str(net).lower()}")
    return lines


async def main():
    for line in await verify():
        print(line)


if __name__ == "__main__":
    asyncio.run(main())
