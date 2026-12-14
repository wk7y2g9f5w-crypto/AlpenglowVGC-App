"""Switch Fazio Canyon to Cayden's replacement Squabbit tournament.

Run in the Render shell BY PATH after deploy:

    python3 /opt/render/project/src/tools/switch_fazio_squabbit.py

Cayden, 2026-12-14: the first Fazio Squabbit round came up locked, he
supplied a replacement tournament link, and ruled "Only the new
tournament counts." Four Round 1 scores had already posted on the old
page (Bushido -2, Tom Hiensch +3, gazpotts1035 +3, Mike Roberts +7);
none of them may rank or earn points in Alpenglow.

A plain URL swap is not enough: the sync deliberately never erases a
known score on a dash/disappearance, so the old scores would sit in
the board until each player happened to re-post. Nor is the admin
"clear" right here — admin_update_imported_score(clear=True) locks
the slot, which would block that player's new-tournament score from
ever importing. So on the one-way transition from the known old URL
this script deletes the tournament's imported-score rows outright
(plus any season-points / purse rows, though the event had only just
started), then syncs the new page into the empty slots. League
placeholders and aliases are untouched, so identities carry over
(BigDawgMike on the new page is the already-linked Mike Roberts).
App scorecards stay stored; Squabbit net is official in GGAccessible,
so they never ranked anyway.

Safe to re-run: once the source is the new URL, a re-run only re-syncs
and clears nothing, so new scores and admin corrections survive. An
unexpected source, a completed tournament, or a new page that cannot
be fetched/parsed stops the script before anything changes — the new
page is fetched and checked first, and that same copy is what gets
synced.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import link_fazio_squabbit as fazio  # noqa: E402
import setup_squabbit_placeholders as setup  # noqa: E402
from src import db, squabbit  # noqa: E402

OLD_URL = fazio.URL
NEW_URL = "https://app.squabbitgolf.com/w/tournament/bbSSeAPqrNi"


def _score_lines(label, rows):
    scored = [r for r in rows
              if r["to_par"] is not None and not r["suppressed"]]
    if not scored:
        return [f"{label} none"]
    cells = [f"{fazio._slug(r['source_name'])}:R{r['round_number']}:"
             f"{r['to_par']:+d}".replace("+0", "E") for r in scored]
    # Short chunks: long shell lines are easy to misread/truncate.
    return [f"{label}{i // 6 + 1} " + "|".join(cells[i:i + 6])
            for i in range(0, len(cells), 6)]


async def _consequences(tournament_id):
    """(season points rows, placeholder points rows, purse entries)."""
    counts = []
    for table, where in (("season_points", ""),
                         ("placeholder_season_points", ""),
                         ("wallet_ledger", " AND type = 'purse_earning'")):
        row = await db._fetchone(
            setup.DB_PATH,
            f"SELECT COUNT(*) AS c FROM {table}"
            f" WHERE tournament_id = ?{where}", (tournament_id,))
        counts.append(row["c"])
    return tuple(counts)


async def _clear_old_tournament(tournament_id):
    """Delete every imported score and any points/purse they fed."""
    _, scores = await db._execute(
        setup.DB_PATH,
        "DELETE FROM imported_scores WHERE tournament_id = ?",
        (tournament_id,))
    seasons = await db._fetchall(
        setup.DB_PATH,
        "SELECT DISTINCT season_id FROM ("
        " SELECT season_id FROM season_points WHERE tournament_id = ?"
        " UNION SELECT season_id FROM placeholder_season_points"
        " WHERE tournament_id = ?)", (tournament_id, tournament_id))
    points = 0
    for r in seasons:
        points += await db.delete_season_points(
            setup.DB_PATH, r["season_id"], tournament_id)
    purse = await db.delete_purse_payout(setup.DB_PATH, tournament_id)
    return scores, points, purse


async def switch(fetch=None):
    """Switch (or confirm) the source, sync once, return short lines."""
    await db.init_db(setup.DB_PATH)
    tournament = await setup.find_tournament(fazio.SPEC)
    tid = tournament["id"]
    seasons = await fazio._season_ids(tid)
    head = (f"FAZIO id={tid} name={fazio._slug(tournament['name'])}"
            f" dates={tournament['start_date']}..{tournament['end_date']}"
            f" season={','.join(map(str, seasons)) or 'none'}"
            f" status={tournament['status']}")
    if seasons != [fazio.EXPECTED_SEASON]:
        return [head + " stop=unexpected_season changed=false"]
    if tournament["status"] == "completed":
        return [head + " stop=completed changed=false"]

    existing = await db.get_squabbit_source(setup.DB_PATH, tid)
    if existing is None:
        return [head + " stop=no_source changed=false"]
    if existing["url"] not in (OLD_URL, NEW_URL):
        return [head + f" stop=unexpected_source url={existing['url']}"
                       f" enabled={existing['enabled']} changed=false"]

    before = await db.list_imported_scores(setup.DB_PATH, tid)
    points_before = await _consequences(tid)
    lines = [head + f" source_before="
                    f"{'old' if existing['url'] == OLD_URL else 'new'}"
                    f" enabled={existing['enabled']}"
                    f" imported_rows={len(before)}"
                    f" points_rows={points_before[0] + points_before[1]}"
                    f" purse_rows={points_before[2]}"]
    lines += _score_lines("BEFORE_SCORES", before)

    # Fetch and check the new page before changing anything, then sync
    # that same copy: a dead link can never leave the board emptied.
    try:
        html = await (fetch or squabbit.fetch_squabbit)(NEW_URL)
        rows = squabbit.parse_solo(html)
        expected = {r["round_number"]
                    for r in await db.list_rounds(setup.DB_PATH, tid)}
        if set(rows[0]["rounds"]) != expected:
            raise ValueError(
                f"Squabbit rounds {sorted(rows[0]['rounds'])} do not"
                f" match Alpenglow rounds {sorted(expected)}")
    except Exception as exc:
        return lines + [f"stop=new_page_unusable changed=false"
                        f" error={type(exc).__name__}:{fazio._slug(exc)}"]

    others_before = await fazio._other_source_configs(tid)
    if existing["url"] == OLD_URL:
        state = "switched"
        # Point at the new page, paused, before clearing: a poll that
        # starts from here on can only ever read the new tournament.
        await db.set_squabbit_source(setup.DB_PATH, tid, NEW_URL, False)
        cleared = await _clear_old_tournament(tid)
    else:
        state = "already_switched"
        cleared = (0, 0, 0)

    async def cached(url):
        return html

    try:
        result = await squabbit.sync_squabbit_source(
            setup.DB_PATH, tid, fetch=cached)
    finally:
        # Even if the sync itself fails, leave the new source enabled
        # so the regular poll keeps retrying the new tournament.
        await db.set_squabbit_source(setup.DB_PATH, tid, NEW_URL, True)

    source = await db.get_squabbit_source(setup.DB_PATH, tid)
    after = await db.list_imported_scores(setup.DB_PATH, tid)
    points_after = await _consequences(tid)
    mode = await db.tournament_scoring_mode(setup.DB_PATH, tid)
    net = await db.squabbit_net_official(setup.DB_PATH, tournament)
    others_after = await fazio._other_source_configs(tid)

    lines.append(
        f"SWITCH state={state} cleared_scores={cleared[0]}"
        f" cleared_points={cleared[1]} cleared_purse={cleared[2]}"
        f" url={source['url']} enabled={source['enabled']}"
        f" net_official={str(net).lower()} mode={mode}")
    lines.append(
        f"SYNC rows={result['rows']} matched={result['matched']}"
        f" placeholders={result['placeholders']}"
        f" scores_db={sum(1 for r in after if r['to_par'] is not None and not r['suppressed'])}"
        f" imported_rows={len(after)}"
        f" points_rows={points_after[0] + points_after[1]}"
        f" purse_rows={points_after[2]}"
        f" error={source['last_error'] or 'none'}"
        f" other_sources={len(others_after)}"
        f" other_configs_unchanged="
        f"{str(others_after == others_before).lower()}")
    lines += _score_lines("AFTER_SCORES", after)
    lines.append("NAMES " + " ".join([
        f"{fazio._slug(name)}={await fazio._identity_state(name)}"
        for name in ("gazpotts1035", "BigDawgMike", "Hulk31", "SandTrap")]))
    return lines


async def main():
    for line in await switch():
        print(line)


if __name__ == "__main__":
    asyncio.run(main())
