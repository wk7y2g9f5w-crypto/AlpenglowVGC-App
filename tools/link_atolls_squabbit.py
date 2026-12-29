"""Attach the Atolls Squabbit source and run its first sync.

Run in the Render shell BY PATH after deploy:

    python3 /opt/render/project/src/tools/link_atolls_squabbit.py

Cayden confirmed on 2026-12-29 that the GGAccessible slot for
2026-12-21..2026-12-26 should have been Atolls, and supplied this
link for it (Squabbit: "S2 T7 Atolls", R1 Mon 2026-12-21, R2 Thu
2026-12-24, strokeplay, scores posted -- 63 player rows when he
sent it). In Alpenglow the tournament still sits misnamed
"Tobacco Road" (production id 44, season 7). The first production
run matched ZERO tournaments with setup.find_tournament's exact
guild + league + dates + name-LIKE predicates, even though the
tournament exists with those values as relayed from the Render
shell -- one of the stored values differs invisibly from the
relayed ones (a date digit, a non-breaking/double space in the
name, or a suffixed date all reproduce the miss locally, and
relayed shell output has garbled a digit before). So this script
finds it with its own tolerant matcher -- guild + league, the
name compared with whitespace collapsed and case folded, dates
compared by their YYYY-MM-DD part, and a name-only fallback when
the dated tier is empty -- never a blind ID, and the EXPECTED_ID
guard plus the season, rounds, format, mode and status checks
still pin the exact row before anything changes. This script
attaches the source ONLY: the tournament is not renamed and its
course is not changed.

Production was checked on 2026-12-29 before this script was
written: no Squabbit source, no imported scores, no app cards.
Any source found attached at run time -- even this same URL --
stops the script untouched; this is a one-shot first attach.

The page is fetched and parsed first, and that same copy is what
gets synced, so a dead or wrong link can never half-attach.

Scoring configuration mirrors the Fazio Canyon link exactly
(tools/link_fazio_squabbit.py): the source is attached ENABLED
and joins the 15-minute poll, Squabbit's net is official for a
linked GGAccessible event (db.squabbit_net_official), and the
Alpenglow handicap mode stays standard/off
(db.tournament_scoring_mode) -- a tournament whose mode is not
standard stops the script, because its net would not be
official. Both rounds are strokeplay by the tournament's stroke
format (per-round formats exist only on GGA Teams mixed events),
so the rounds guard is the round numbers plus that format.
Sync alone awards no season points and pays no purse; the event
stays open until Cayden or an admin completes it.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import link_fazio_squabbit as fazio  # noqa: E402
import setup_squabbit_placeholders as setup  # noqa: E402
from src import db, squabbit  # noqa: E402

URL = "https://app.squabbitgolf.com/w/tournament/fcS8NRsSuU4"
# The token matches the tournament's current (mis)name in the app;
# the find is pinned further by league + exact dates + the id
# guard below, so the Teams "Tobacco Road" can never match.
SPEC = {"key": "ggaccessible_atolls", "league": "ggaccessible",
        "token": "Tobacco Road", "start": "2026-12-21",
        "end": "2026-12-26"}
EXPECTED_ID = 44
EXPECTED_SEASON = 7
EXPECTED_ROUNDS = {1, 2}
EXPECTED_FORMAT = "stroke"
EXPECTED_MODE = "standard"


def _norm_name(value):
    """Collapse every whitespace run (incl. non-breaking spaces)
    to one space and case-fold, so invisible spacing differences
    in a stored name cannot hide the tournament."""
    return " ".join((value or "").split()).casefold()


def _date_part(value):
    """The YYYY-MM-DD part of a stored date, ignoring any suffix."""
    return (value or "").strip()[:10]


async def _find_atolls():
    """Find the misnamed tournament tolerantly (see module docstring).

    Tier 1: normalized name token + date parts. Tier 2 (only when
    tier 1 is empty): normalized name token alone. Either tier
    must yield exactly one row; the caller's EXPECTED_ID guard
    then pins it. Raises the same RuntimeError shape as
    setup.find_tournament otherwise.
    """
    rows = await db._fetchall(
        setup.DB_PATH,
        "SELECT * FROM tournaments WHERE guild_id = ? AND league = ?",
        (setup.GUILD_ID, SPEC["league"]))
    token = _norm_name(SPEC["token"])
    named = [r for r in rows if token in _norm_name(r["name"])]
    dated = [r for r in named
             if _date_part(r["start_date"]) == SPEC["start"]
             and _date_part(r["end_date"]) == SPEC["end"]]
    matches = dated or named
    if len(matches) != 1:
        raise RuntimeError(
            f"{SPEC['key']}: expected one tournament, found "
            f"{[(r['id'], r['name']) for r in matches]}")
    return matches[0]


async def link(fetch=None):
    """Attach the source enabled, sync once, return short lines."""
    await db.init_db(setup.DB_PATH)
    tournament = await _find_atolls()
    tid = tournament["id"]
    seasons = await fazio._season_ids(tid)
    rounds = {r["round_number"]
              for r in await db.list_rounds(setup.DB_PATH, tid)}
    mode = await db.tournament_scoring_mode(setup.DB_PATH, tid)
    existing = await db.get_squabbit_source(setup.DB_PATH, tid)
    head = (f"ATOLLS id={tid} name={fazio._slug(tournament['name'])}"
            f" dates={tournament['start_date']}..{tournament['end_date']}"
            f" season={','.join(map(str, seasons)) or 'none'}"
            f" status={tournament['status']}"
            f" rounds={','.join(map(str, sorted(rounds))) or 'none'}"
            f" source_before={existing['url'] if existing else 'none'}")
    if tid != EXPECTED_ID:
        return [head + " stop=unexpected_id changed=false"]
    if seasons != [EXPECTED_SEASON]:
        return [head + " stop=unexpected_season changed=false"]
    if rounds != EXPECTED_ROUNDS:
        return [head + " stop=unexpected_rounds changed=false"]
    if tournament["format"] != EXPECTED_FORMAT:
        return [head + " stop=unexpected_format changed=false"]
    if mode != EXPECTED_MODE:
        return [head + " stop=unexpected_mode changed=false"]
    if tournament["status"] == "completed":
        return [head + " stop=completed changed=false"]
    if existing is not None:
        return [head + f" stop=existing_source"
                       f" enabled={existing['enabled']} changed=false"]

    # Fetch and check the page before changing anything, then sync
    # that same copy: a dead or wrong link can never half-attach.
    try:
        html = await (fetch or squabbit.fetch_squabbit)(URL)
        page = squabbit.parse_solo(html)
        if not page:
            raise ValueError("Squabbit page has no player rows")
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
    # Enabled from the start: the source joins the 15-minute poll,
    # exactly as the Fazio source was attached.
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
        f"LINK state=attached url={source['url']}"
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
