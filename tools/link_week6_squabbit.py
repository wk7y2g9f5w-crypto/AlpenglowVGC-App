"""Attach the Week 6 Teams Squabbit source and run its first sync.

Run in the Render shell BY PATH after deploy. DRY-RUN by default --
it prints the current source state and the plan, and changes
nothing; pass --apply to attach and sync:

    python3 /opt/render/project/src/tools/link_week6_squabbit.py
    python3 /opt/render/project/src/tools/link_week6_squabbit.py --apply

Cayden supplied the link on 2027-01-01 for the live GGA Teams Week 6
event (Squabbit page verified the same day with the production
parser: 12 scramble teams, 37 Strokeplay rows -- 36 rostered plus
the stray Mike Stp -- rounds {1, 2} in both tables, no scores posted
yet; the event runs 2027-01-02..2027-01-07). The tournament is
found by guild + league + exact dates + name token, never a blind
ID, and the match must be production tournament 60 in season 8 with
rounds {1: scramble, 2: strokeplay} or the script stops before
anything changes. The page is fetched and parsed before any write,
and that same copy is what gets synced, so a dead or wrong link can
never half-attach.

LINK-ONLY: this script never touches the tournament's course. The
Squabbit page names a different course (Buffalo Ridge) than the app
carries (Fazio Canyon); that question is Cayden's to settle
separately. The course is printed in the report so the operator can
confirm it came through unchanged.

This is a live event, so on --apply the source is attached ENABLED
and joins the 15-minute poll. Idempotent: if this link is already
the attached source, the script reports already_done and changes
nothing; a different source already attached stops the script
without overwriting it.

Identity and scoring are entirely the existing Teams sync's:
rosters/placeholders are matched as they are, unmatched names are
reported, never guessed. Teams is gross -- Squabbit's net is never
official here -- and a submitted app card wins its slot over the
import. Sync alone awards no season points and pays no purse.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import link_fazio_squabbit as fazio  # noqa: E402
import setup_squabbit_placeholders as setup  # noqa: E402
from src import db, squabbit  # noqa: E402

URL = "https://app.squabbitgolf.com/w/tournament/dH3CcDXlRPq"
SPEC = {"key": "gga_teams_week6", "league": "gga_teams",
        "token": "Fazio", "start": "2027-01-02",
        "end": "2027-01-07"}
EXPECTED_ID = 60
EXPECTED_SEASON = 8
EXPECTED_SHAPE = {1: "scramble", 2: "strokeplay"}
EXPECTED_TEAMS = 12
EXPECTED_PLAYERS = 37


async def link(apply=False, fetch=None):
    """Verify, then attach + sync once (--apply) or just report the
    plan (dry-run). Returns the report lines."""
    await db.init_db(setup.DB_PATH)
    tournament = await setup.find_tournament(SPEC)
    tid = tournament["id"]
    seasons = await fazio._season_ids(tid)
    rounds = await db.list_rounds(setup.DB_PATH, tid)
    shape = {r["round_number"]: db.effective_round_format(tournament, r)
             for r in rounds}
    existing = await db.get_squabbit_source(setup.DB_PATH, tid)
    head = (f"WEEK6 id={tid} name={fazio._slug(tournament['name'])}"
            f" dates={tournament['start_date']}..{tournament['end_date']}"
            f" season={','.join(map(str, seasons)) or 'none'}"
            f" status={tournament['status']}"
            f" course={fazio._slug(tournament['course'])}"
            f" rounds={fazio._slug(shape)}"
            f" source_before={existing['url'] if existing else 'none'}")
    if tid != EXPECTED_ID:
        return [head + " stop=unexpected_id changed=false"]
    if seasons != [EXPECTED_SEASON]:
        return [head + " stop=unexpected_season changed=false"]
    if shape != EXPECTED_SHAPE:
        return [head + " stop=unexpected_rounds changed=false"]
    if tournament["status"] == "completed":
        return [head + " stop=completed changed=false"]
    if existing is not None and existing["url"] != URL:
        return [head + f" stop=unexpected_source"
                       f" enabled={existing['enabled']} changed=false"]
    if existing is not None:
        return [head,
                f"LINK state=already_done url={existing['url']}"
                f" enabled={existing['enabled']} changed=false"]

    # Fetch and check the page before changing anything, then sync
    # that same copy: a dead or wrong link can never half-attach.
    try:
        html = await (fetch or squabbit.fetch_squabbit)(URL)
        page = squabbit.parse_teams(html)
        if len(page["scramble"]) != EXPECTED_TEAMS:
            raise ValueError(
                f"Squabbit scramble teams {len(page['scramble'])}"
                f" are not {EXPECTED_TEAMS}")
        if len(page["strokeplay"]) != EXPECTED_PLAYERS:
            raise ValueError(
                f"Squabbit strokeplay rows {len(page['strokeplay'])}"
                f" are not {EXPECTED_PLAYERS}")
        for table in ("scramble", "strokeplay"):
            if set(page[table][0]["rounds"]) != set(EXPECTED_SHAPE):
                raise ValueError(
                    f"Squabbit {table} rounds"
                    f" {sorted(page[table][0]['rounds'])}"
                    f" are not {sorted(EXPECTED_SHAPE)}")
    except Exception as exc:
        return [head + f" stop=page_unusable changed=false"
                       f" error={type(exc).__name__}:{fazio._slug(exc)}"]
    page_scores = sum(1 for table in ("scramble", "strokeplay")
                      for row in page[table]
                      for score in row["rounds"].values()
                      if score is not None)

    if not apply:
        return [
            head,
            f"PLAN state=would_attach url={URL} enabled=true"
            f" sync=once page_teams={len(page['scramble'])}"
            f" page_players={len(page['strokeplay'])}"
            f" page_scores={page_scores} changed=false",
        ]

    others_before = await fazio._other_source_configs(tid)
    # Enabled from the start: this event is live and belongs in the
    # 15-minute poll, unlike the paused past-event backfills.
    await db.set_squabbit_source(setup.DB_PATH, tid, URL, True)

    async def cached(url):
        return html

    result = await squabbit.sync_squabbit_source(
        setup.DB_PATH, tid, fetch=cached)

    source = await db.get_squabbit_source(setup.DB_PATH, tid)
    after = await db.get_tournament(setup.DB_PATH, tid)
    imported = await db.list_imported_scores(setup.DB_PATH, tid)
    scored = sum(1 for r in imported
                 if r["to_par"] is not None and not r["suppressed"])
    placeholders = len({r["placeholder_id"] for r in imported
                        if r["placeholder_id"] is not None})
    mode = await db.tournament_scoring_mode(setup.DB_PATH, tid)
    net = await db.squabbit_net_official(setup.DB_PATH, tournament)
    in_poll = tid in [s["tournament_id"]
                      for s in await db.list_squabbit_sources(setup.DB_PATH)]
    others_after = await fazio._other_source_configs(tid)

    lines = [
        head,
        f"LINK state=attached url={source['url']}"
        f" enabled={source['enabled']}"
        f" in_poll={str(in_poll).lower()}"
        f" net_official={str(net).lower()} mode={mode}"
        f" course_unchanged="
        f"{str(after['course'] == tournament['course']).lower()}",
        f"SYNC rows={result['rows']} teams={result['teams']}"
        f" players={result['players']}"
        f" matched={result['matched_players']}"
        f" placeholders={placeholders}"
        f" page_scores={page_scores}"
        f" scores_db={scored} imported_rows={len(imported)}"
        f" app_card_slots={result['scores'].get('app_card', 0)}"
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
    apply = "--apply" in sys.argv[1:]
    for line in await link(apply=apply):
        print(line)


if __name__ == "__main__":
    asyncio.run(main())
