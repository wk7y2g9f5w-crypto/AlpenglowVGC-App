"""Extend the Spyglass Open end date from 2027-01-03 to 2027-01-04.

Run in the Render shell BY PATH after deploy:

    python3 /opt/render/project/src/tools/extend_spyglass_end.py
    python3 /opt/render/project/src/tools/extend_spyglass_end.py --apply

DRY-RUN BY DEFAULT: without --apply nothing is written; the planned
before/after dates are printed.

Cayden ruled on 2027-01-01 that the Spyglass Open (ProTour Season 2,
app tournament id 27, Squabbit "S2 T5 Spyglass Open") now ends
2027-01-04 instead of 2027-01-03, so everyone can get their rounds
in over the holidays.

What an end date drives here: tournaments.end_date is the overall
window -- db.tournament_is_historical closes the event once that
date has fully passed in Pacific time (the end day itself stays
open through Pacific midnight). Each round also carries its own
end_date, and score entry locks once a round's end has passed, so
the LAST round's end must move with the tournament's: tournament
27's rounds were split evenly over 2026-12-26..2027-01-03, which
leaves Round 3 at 2027-01-01..2027-01-03. Extending only the
tournament would still lock Round 3 entry after Jan 3 -- the exact
play the extension exists to allow.

So --apply moves exactly two fields:
  * tournaments.end_date  2027-01-03 -> 2027-01-04
  * rounds[3].end_date    2027-01-03 -> 2027-01-04 (only when it
    currently equals the old tournament end; a missing round-3 end
    date never closes by date, so there is nothing to move)
Start dates and the Round 1/2 windows never move. The Squabbit
source config stores no dates (URL + enabled only), and season 6's
own window is separate -- neither is touched.

The tournament is selected by its production id (27) and then
verified hard -- name token, league protour, season [6], start
2026-12-26, rounds exactly {1, 2, 3}, not completed, current ends
in {2027-01-03, 2027-01-04}. ANY mismatch stops the run before
anything is written. Idempotent: once both ends sit at 2027-01-04
a re-run reports already_done and changes nothing.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import link_fazio_squabbit as fazio  # noqa: E402
import setup_squabbit_placeholders as setup  # noqa: E402
from src import db  # noqa: E402

TARGET_ID = 27
EXPECTED_NAME_TOKEN = "Spyglass"
EXPECTED_LEAGUE = "protour"
EXPECTED_SEASON = 6
EXPECTED_START = "2026-12-26"
OLD_END = "2027-01-03"
NEW_END = "2027-01-04"
LAST_ROUND = 3
EXPECTED_ROUNDS = {1, 2, 3}


def _round_span(rnd):
    if rnd is None:
        return "none"
    return f"{rnd['start_date']}..{rnd['end_date']}"


async def extend(apply=False):
    """Plan (dry-run) or apply the Spyglass end-date extension."""
    await db.init_db(setup.DB_PATH)
    tournament = await db.get_tournament(setup.DB_PATH, TARGET_ID)
    if tournament is None:
        return [f"SPYGLASS_EXTEND stop=not_found id={TARGET_ID}"
                f" changed=false"]
    seasons = await fazio._season_ids(TARGET_ID)
    rounds = await db.list_rounds(setup.DB_PATH, TARGET_ID)
    by_num = {r["round_number"]: r for r in rounds}
    source = await db.get_squabbit_source(setup.DB_PATH, TARGET_ID)
    head = (f"SPYGLASS_EXTEND id={TARGET_ID}"
            f" name={fazio._slug(tournament['name'])}"
            f" dates={tournament['start_date']}..{tournament['end_date']}"
            f" season={','.join(map(str, seasons)) or 'none'}"
            f" status={tournament['status']}"
            f" rounds=R1:{_round_span(by_num.get(1))}"
            f",R2:{_round_span(by_num.get(2))}"
            f",R3:{_round_span(by_num.get(3))}"
            f" source={source['url'] if source else 'none'}")
    if EXPECTED_NAME_TOKEN.lower() not in (tournament["name"] or "").lower():
        return [head + " stop=unexpected_name changed=false"]
    if tournament["league"] != EXPECTED_LEAGUE:
        return [head + " stop=unexpected_league changed=false"]
    if seasons != [EXPECTED_SEASON]:
        return [head + " stop=unexpected_season changed=false"]
    if tournament["start_date"] != EXPECTED_START:
        return [head + " stop=unexpected_start changed=false"]
    if tournament["status"] == "completed":
        return [head + " stop=completed changed=false"]
    if set(by_num) != EXPECTED_ROUNDS:
        return [head + " stop=unexpected_rounds changed=false"]

    t_end = tournament["end_date"]
    r3_end = by_num[LAST_ROUND]["end_date"]
    if t_end == NEW_END and r3_end in (NEW_END, None):
        return [head + " state=already_done changed=false"]
    if t_end not in (OLD_END, NEW_END):
        return [head + f" stop=unexpected_end end={t_end} changed=false"]
    if r3_end not in (OLD_END, NEW_END, None):
        return [head + f" stop=unexpected_round3_end end={r3_end}"
                       f" changed=false"]

    move_tournament = t_end != NEW_END
    move_round3 = r3_end not in (NEW_END, None)
    plan = (f"PLAN tournament_end {t_end}->{NEW_END if move_tournament else t_end}"
            f" round3_end {r3_end}->{NEW_END if move_round3 else r3_end}"
            f" round1_unchanged={_round_span(by_num[1])}"
            f" round2_unchanged={_round_span(by_num[2])}"
            f" start_unchanged={tournament['start_date']}")
    if not apply:
        return [head, plan + " state=would_extend changed=false"
                             " mode=dry_run"]

    if move_tournament:
        await db.update_tournament(setup.DB_PATH, TARGET_ID,
                                   end_date=NEW_END)
    if move_round3:
        await db.update_round(setup.DB_PATH, TARGET_ID, LAST_ROUND,
                              end_date=NEW_END)

    after = await db.get_tournament(setup.DB_PATH, TARGET_ID)
    after_rounds = {r["round_number"]: r
                    for r in await db.list_rounds(setup.DB_PATH, TARGET_ID)}
    verified = (
        after["end_date"] == NEW_END
        and after["start_date"] == tournament["start_date"]
        and after_rounds[LAST_ROUND]["end_date"] in (NEW_END, None)
        and after_rounds[LAST_ROUND]["start_date"]
            == by_num[LAST_ROUND]["start_date"]
        and _round_span(after_rounds[1]) == _round_span(by_num[1])
        and _round_span(after_rounds[2]) == _round_span(by_num[2]))
    return [
        head,
        plan,
        f"APPLIED tournament_end={after['end_date']}"
        f" round3_end={after_rounds[LAST_ROUND]['end_date']}"
        f" verified={str(verified).lower()}"
        f" changed=true mode=apply",
    ]


async def main(argv):
    unknown = [a for a in argv if a != "--apply"]
    if unknown:
        print(f"usage: extend_spyglass_end.py [--apply]"
              f" (unknown args: {' '.join(unknown)})")
        return 2
    for line in await extend(apply="--apply" in argv):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
