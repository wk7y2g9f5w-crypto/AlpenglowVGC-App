"""Attach the Masters Squabbit source and run its first sync.

Run in the Render shell BY PATH after deploy:

    python3 /opt/render/project/src/tools/link_masters_squabbit.py

Cayden supplied the link on 2026-12-16 for the live ProTour
"Muirfield The Masters" (Squabbit: "S2 T4 Muirfield The Masters",
R1/R2/R3, no scores yet). The tournament is found by guild + league
+ exact dates + name token, never a blind ID, and its season,
rounds and status are checked before anything changes. The page is
fetched and parsed first, and that same copy is what gets synced,
so a dead or wrong link can never half-attach.

This is a live event, so the source is attached ENABLED and joins
the 15-minute poll. Idempotent: the same source can be re-synced
(a paused copy is re-enabled), but a different source already
attached stops the script without overwriting it.

Identity and scoring are entirely the existing Squabbit sync's:
confirmed aliases and the very-close auto-claim rule apply,
everything else stays an admin-review placeholder. ProTour is
gross -- Squabbit's net is never official here -- and a submitted
app card wins its slot over the import. Squabbit's DNF label sits
in the position column, which the parser never imports; empty
round cells (the seven DNF-marked rows on 2026-12-16 included)
import no score rows, while rounds a DNF player actually posted
still import as themselves.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import link_fazio_squabbit as fazio  # noqa: E402
import setup_squabbit_placeholders as setup  # noqa: E402
from src import db, squabbit  # noqa: E402

URL = "https://app.squabbitgolf.com/w/tournament/flpdxCSmYek"
SPEC = {"key": "protour_masters", "league": "protour",
        "token": "Muirfield", "start": "2026-12-16", "end": "2026-12-24"}
EXPECTED_SEASON = 6
EXPECTED_ROUNDS = {1, 2, 3}


async def link(fetch=None):
    """Attach (or confirm) the source enabled, sync once, return lines."""
    await db.init_db(setup.DB_PATH)
    tournament = await setup.find_tournament(SPEC)
    tid = tournament["id"]
    seasons = await fazio._season_ids(tid)
    rounds = {r["round_number"]
              for r in await db.list_rounds(setup.DB_PATH, tid)}
    existing = await db.get_squabbit_source(setup.DB_PATH, tid)
    head = (f"MASTERS id={tid} name={fazio._slug(tournament['name'])}"
            f" dates={tournament['start_date']}..{tournament['end_date']}"
            f" season={','.join(map(str, seasons)) or 'none'}"
            f" status={tournament['status']}"
            f" rounds={','.join(map(str, sorted(rounds))) or 'none'}"
            f" source_before={existing['url'] if existing else 'none'}")
    if seasons != [EXPECTED_SEASON]:
        return [head + " stop=unexpected_season changed=false"]
    if rounds != EXPECTED_ROUNDS:
        return [head + " stop=unexpected_rounds changed=false"]
    if tournament["status"] == "completed":
        return [head + " stop=completed changed=false"]
    if existing is not None and existing["url"] != URL:
        return [head + f" stop=unexpected_source"
                       f" enabled={existing['enabled']} changed=false"]

    # Fetch and check the page before changing anything, then sync
    # that same copy: a dead or wrong link can never half-attach.
    try:
        html = await (fetch or squabbit.fetch_squabbit)(URL)
        page = squabbit.parse_solo(html)
        if set(page[0]["rounds"]) != EXPECTED_ROUNDS:
            raise ValueError(
                f"Squabbit rounds {sorted(page[0]['rounds'])}"
                f" are not {sorted(EXPECTED_ROUNDS)}")
    except Exception as exc:
        return [head + f" stop=page_unusable changed=false"
                       f" error={type(exc).__name__}:{fazio._slug(exc)}"]
    page_scores = sum(1 for row in page
                      for score in row["rounds"].values()
                      if score is not None)
    dnf_rows = sum(1 for row in page
                   if row["position"].upper() == "DNF")

    others_before = await fazio._other_source_configs(tid)
    state = "attached" if existing is None else "already_attached"
    if existing is not None and not existing["enabled"]:
        state = "already_attached_paused_enabled"
    # Enabled from the start: this event is live and belongs in the
    # 15-minute poll, unlike the paused past-event backfills.
    await db.set_squabbit_source(setup.DB_PATH, tid, URL, True)

    async def cached(url):
        return html

    result = await squabbit.sync_squabbit_source(
        setup.DB_PATH, tid, fetch=cached)

    source = await db.get_squabbit_source(setup.DB_PATH, tid)
    imported = await db.list_imported_scores(setup.DB_PATH, tid)
    scored = sum(1 for r in imported
                 if r["to_par"] is not None and not r["suppressed"])
    mode = await db.tournament_scoring_mode(setup.DB_PATH, tid)
    net = await db.squabbit_net_official(setup.DB_PATH, tournament)
    in_poll = tid in [s["tournament_id"]
                      for s in await db.list_squabbit_sources(setup.DB_PATH)]
    others_after = await fazio._other_source_configs(tid)

    lines = [
        head,
        f"LINK state={state} url={source['url']}"
        f" enabled={source['enabled']}"
        f" in_poll={str(in_poll).lower()}"
        f" net_official={str(net).lower()} mode={mode}",
        f"SYNC rows={result['rows']} matched={result['matched']}"
        f" placeholders={result['placeholders']}"
        f" page_scores={page_scores} dnf_rows={dnf_rows}"
        f" scores_db={scored} imported_rows={len(imported)}"
        f" app_card_slots={result['scores'].get('app_card', 0)}"
        f" error={source['last_error'] or 'none'}"
        f" other_sources={len(others_after)}"
        f" other_configs_unchanged="
        f"{str(others_after == others_before).lower()}",
    ]
    review = [fazio._slug(n) for n in result.get("unmatched", [])]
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
