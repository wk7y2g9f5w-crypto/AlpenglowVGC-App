"""Attach Cayden's Fazio Canyon Squabbit source and run its first sync.

Run in the Render shell BY PATH after deploy:

    python3 /opt/render/project/src/tools/link_fazio_squabbit.py

Cayden supplied the link and said "Link it for me" on 2026-12-13.
The tournament is found by guild + league + exact dates + name token,
never a blind ID, and its season is checked before anything changes.
Idempotent: the same source can be re-synced, but a different source
already attached to Fazio stops the script without overwriting it.

Identity handling is entirely the existing Squabbit sync's: confirmed
aliases and the very-close auto-claim rule apply, everything else
stays an admin-review placeholder. In particular this script invents
no Hulk31/Hulk0331 link. Empty Squabbit round cells (including rows
oddly labelled DNF before the start) import no score rows.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import setup_squabbit_placeholders as setup  # noqa: E402
from src import db, squabbit  # noqa: E402

URL = "https://app.squabbitgolf.com/w/tournament/wbXu4Kv1JLu"
SPEC = {"key": "ggaccessible_fazio", "league": "ggaccessible",
        "token": "Fazio", "start": "2026-12-14", "end": "2026-12-19"}
EXPECTED_SEASON = 7
CHECK_NAMES = ("gazpotts1035", "Mike Roberts", "Hulk31", "SandTrap")


def _slug(value):
    return str(value).replace(" ", "_").replace("\n", " ")


async def _season_ids(tournament_id):
    rows = await db._fetchall(
        setup.DB_PATH,
        "SELECT season_id FROM season_tournaments"
        " WHERE tournament_id = ? ORDER BY season_id", (tournament_id,))
    return [r["season_id"] for r in rows]


async def _other_source_configs(tournament_id):
    rows = await db._fetchall(
        setup.DB_PATH,
        "SELECT tournament_id, url, enabled FROM squabbit_sources"
        " WHERE tournament_id != ? ORDER BY tournament_id",
        (tournament_id,))
    return [(r["tournament_id"], r["url"], r["enabled"]) for r in rows]


async def _identity_state(name):
    row = await db._fetchone(
        setup.DB_PATH,
        "SELECT p.* FROM placeholder_aliases a"
        " JOIN league_placeholders p ON p.id = a.placeholder_id"
        " WHERE a.guild_id = ? AND a.league = 'ggaccessible'"
        " AND a.normalized_name = ?",
        (setup.GUILD_ID, db.normalize_placeholder_name(name)))
    if row is None:
        return "missing"
    if row["status"] == "claimed" and row.get("claimed_by"):
        player = await db.get_player(setup.DB_PATH, row["claimed_by"])
        who = ((player or {}).get("golfplus_handle")
               or (player or {}).get("display_name") or row["claimed_by"])
        return f"claimed:{_slug(who)}"
    return f"{row['status']}:{_slug(row['display_name'])}"


async def link(fetch=None):
    """Attach (or confirm) the source, sync once, return short lines."""
    await db.init_db(setup.DB_PATH)
    tournament = await setup.find_tournament(SPEC)
    seasons = await _season_ids(tournament["id"])
    head = (f"FAZIO id={tournament['id']}"
            f" name={_slug(tournament['name'])}"
            f" dates={tournament['start_date']}..{tournament['end_date']}"
            f" season={','.join(map(str, seasons)) or 'none'}")
    if seasons != [EXPECTED_SEASON]:
        return [head + " stop=unexpected_season changed=false"]

    existing = await db.get_squabbit_source(setup.DB_PATH, tournament["id"])
    if existing is not None and existing["url"] != URL:
        return [head + f" stop=existing_source url={existing['url']}"
                       f" enabled={existing['enabled']} changed=false"]
    state = "attached" if existing is None else "already_attached"
    if existing is not None and not existing["enabled"]:
        state = "already_attached_paused_enabled"

    others_before = await _other_source_configs(tournament["id"])
    await db.set_squabbit_source(setup.DB_PATH, tournament["id"], URL, True)
    result = await squabbit.sync_squabbit_source(
        setup.DB_PATH, tournament["id"],
        **({"fetch": fetch} if fetch else {}))

    source = await db.get_squabbit_source(setup.DB_PATH, tournament["id"])
    scores = await db._fetchone(
        setup.DB_PATH,
        "SELECT COUNT(*) AS rows_total,"
        " SUM(CASE WHEN to_par IS NOT NULL AND suppressed = 0"
        "          THEN 1 ELSE 0 END) AS scored"
        " FROM imported_scores WHERE tournament_id = ?",
        (tournament["id"],))
    mode = await db.tournament_scoring_mode(setup.DB_PATH, tournament["id"])
    net = await db.squabbit_net_official(setup.DB_PATH, tournament)
    others_after = await _other_source_configs(tournament["id"])

    lines = [
        head + f" source={state} enabled={source['enabled']}"
               f" net_official={str(net).lower()} mode={mode}",
        f"SYNC rows={result['rows']} matched={result['matched']}"
        f" placeholders={result['placeholders']}"
        f" scores_db={scores['scored'] or 0}"
        f" imported_rows={scores['rows_total']}"
        f" error={source['last_error'] or 'none'}"
        f" other_sources={len(others_after)}"
        f" other_configs_unchanged="
        f"{str(others_after == others_before).lower()}",
        "NAMES " + " ".join([
            f"{_slug(name)}={await _identity_state(name)}"
            for name in CHECK_NAMES]),
    ]
    review = [_slug(n) for n in result.get("unmatched", [])]
    if not review:
        lines.append("REVIEW none")
    else:
        # Short chunks: long shell lines are easy to misread/truncate.
        for i in range(0, len(review), 6):
            lines.append(f"REVIEW{i // 6 + 1} " + "|".join(review[i:i + 6]))
    return lines


async def main():
    for line in await link():
        print(line)


if __name__ == "__main__":
    asyncio.run(main())
