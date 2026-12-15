"""Backfill the Cliffs Teams leaderboard from its Squabbit page.

Run in the Render shell BY PATH after deploy:

    python3 /opt/render/project/src/tools/backfill_cliffs_squabbit.py

Cayden, 2026-12-15: the past Cliffs leaderboard showed "No scores
posted yet" and he wanted to eyeball the scores and dates. It was
missing data, not a display bug: Week 2 (Dec 5-10) was never linked
to Squabbit. This attaches that page, syncs it once, and leaves the
source paused — a past event has no business in the 15-minute poll.

Cliffs only. Ozarks is untouched. The tournament is found by guild +
league + exact dates + name token, never a blind ID. Sync alone
awards no season points and pays no purse (those happen only on
Complete), and this script does not complete anything. Teams sync
matches existing rosters/placeholders only — unmatched names are
reported, never guessed — and app cards win their slots.

Safe to re-run: the same page re-syncs into the same slots with no
duplicates, locked admin corrections are kept by the existing
machinery, and the source stays paused. An unexpected source already
attached, or a page that does not parse as a two-round Teams event,
stops the script before anything changes — the page is fetched and
checked first, and that same copy is what gets synced.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import link_fazio_squabbit as fazio  # noqa: E402
import setup_squabbit_placeholders as setup  # noqa: E402
from src import db, squabbit  # noqa: E402

URL = "https://app.squabbitgolf.com/w/tournament/WWlPjwu6vRF"
SPEC = {"key": "gga_teams_cliffs", "league": "gga_teams",
        "token": "Cliffs", "start": "2026-12-05", "end": "2026-12-10"}


async def _counts(tournament_id):
    """(app cards, season+placeholder points rows, purse entries)."""
    counts = []
    for sql in (
            "SELECT COUNT(*) AS c FROM scorecards WHERE tournament_id = ?",
            "SELECT (SELECT COUNT(*) FROM season_points"
            "        WHERE tournament_id = ?)"
            " + (SELECT COUNT(*) FROM placeholder_season_points"
            "        WHERE tournament_id = ?) AS c",
            "SELECT COUNT(*) AS c FROM wallet_ledger"
            " WHERE tournament_id = ? AND type = 'purse_earning'"):
        args = (tournament_id,) * sql.count("?")
        counts.append((await db._fetchone(setup.DB_PATH, sql, args))["c"])
    return tuple(counts)


def _scored(rows, round_number):
    return sum(1 for r in rows if r["round_number"] == round_number
               and r["to_par"] is not None and not r["suppressed"])


async def backfill(fetch=None):
    """Attach (or confirm) the source, sync once paused, return lines."""
    await db.init_db(setup.DB_PATH)
    tournament = await setup.find_tournament(SPEC)
    tid = tournament["id"]
    seasons = await fazio._season_ids(tid)
    existing = await db.get_squabbit_source(setup.DB_PATH, tid)
    before = await db.list_imported_scores(setup.DB_PATH, tid)
    cards, points, purse = await _counts(tid)
    head = (f"CLIFFS id={tid} name={fazio._slug(tournament['name'])}"
            f" dates={tournament['start_date']}..{tournament['end_date']}"
            f" season={','.join(map(str, seasons)) or 'none'}"
            f" status={tournament['status']}"
            f" source_before={existing['url'] if existing else 'none'}"
            f" enabled={existing['enabled'] if existing else 'none'}"
            f" imported_rows={len(before)} app_cards={cards}"
            f" points_rows={points} purse_rows={purse}")
    if existing is not None and existing["url"] != URL:
        return [head + " stop=unexpected_source changed=false"]

    rounds = await db.list_rounds(setup.DB_PATH, tid)
    shape = {r["round_number"]: db.effective_round_format(tournament, r)
             for r in rounds}
    if shape != {1: "scramble", 2: "strokeplay"}:
        return [head + f" stop=unexpected_rounds"
                       f" shape={fazio._slug(shape)} changed=false"]

    # Fetch and check the page before changing anything, then sync
    # that same copy: a dead or wrong link can never half-attach.
    try:
        html = await (fetch or squabbit.fetch_squabbit)(URL)
        page = squabbit.parse_teams(html)
        for table in ("scramble", "strokeplay"):
            if set(page[table][0]["rounds"]) != {1, 2}:
                raise ValueError(
                    f"Squabbit {table} rounds"
                    f" {sorted(page[table][0]['rounds'])} are not [1, 2]")
    except Exception as exc:
        return [head + f" stop=page_unusable changed=false"
                       f" error={type(exc).__name__}:{fazio._slug(exc)}"]

    others_before = await fazio._other_source_configs(tid)
    state = "attached_paused" if existing is None else "already_attached"
    # Paused from the start and paused at the end: syncing by hand
    # does not need the poll, and a past event must not join it.
    await db.set_squabbit_source(setup.DB_PATH, tid, URL, False)

    async def cached(url):
        return html

    try:
        result = await squabbit.sync_squabbit_source(
            setup.DB_PATH, tid, fetch=cached)
    finally:
        await db.set_squabbit_source(setup.DB_PATH, tid, URL, False)

    source = await db.get_squabbit_source(setup.DB_PATH, tid)
    after = await db.list_imported_scores(setup.DB_PATH, tid)
    cards, points, purse = await _counts(tid)
    others_after = await fazio._other_source_configs(tid)
    status = (await db.get_tournament(setup.DB_PATH, tid))["status"]

    lines = [
        head,
        f"BACKFILL state={state} url={source['url']}"
        f" enabled={source['enabled']} status={status}",
        f"SYNC teams={result['teams']} players={result['players']}"
        f" matched_players={result['matched_players']}"
        f" r1_scores={_scored(after, 1)} r2_scores={_scored(after, 2)}"
        f" imported_rows={len(after)} app_cards={cards}"
        f" points_rows={points} purse_rows={purse}"
        f" error={source['last_error'] or 'none'}"
        f" other_sources={len(others_after)}"
        f" other_configs_unchanged="
        f"{str(others_after == others_before).lower()}",
    ]
    unmatched = [fazio._slug(n) for n in result.get("unmatched", [])]
    if not unmatched:
        lines.append("UNMATCHED none")
    else:
        # Short chunks: long shell lines are easy to misread/truncate.
        for i in range(0, len(unmatched), 6):
            lines.append(f"UNMATCHED{i // 6 + 1} "
                         + "|".join(unmatched[i:i + 6]))
    return lines


async def main():
    for line in await backfill():
        print(line)


if __name__ == "__main__":
    asyncio.run(main())
