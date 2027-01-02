"""Link Squabbit's "ItzPlague 1" to app player Alumec (Cayden).

Run in the Render shell BY PATH after deploy:

    python3 /opt/render/project/src/tools/link_itzplague1.py
    python3 /opt/render/project/src/tools/link_itzplague1.py --apply

DRY-RUN BY DEFAULT: without --apply nothing is written; the
before-state and the plan for every league are printed, including a
ROWS audit line for both identities in each fold league (every
imported score either identity carries, per tournament), so the
plan is fully auditable before anything is applied.

Cayden ruled on 2027-01-01: his entry shows on Squabbit as
"ItzPlague 1" (the page's data-name is "itzplague 1") instead of
"Alumec", the Squabbit admin cannot seem to rename it, and the app
is to "account itzplague1 as Alumec if he shows up instead". The
sync's normalizer strips case, spaces and punctuation, so the page
spelling "ItzPlague 1" and Cayden's typed "itzplague1" are the same
normalized name -- this script keys on the page's actual spelling.

The mechanism is the existing placeholder identity system, the same
one link_gazpotts.py / link_bigdawgmike.py used -- no parallel alias
store:

- Where Cayden holds a claimed identity and no stray exists, the
  fix is one alias row: "ItzPlague 1" is added to the aliases of
  the identity he already claimed in that league
  (db.add_placeholder_alias). The sync resolves a page name through
  placeholder_aliases FIRST, so any future "ItzPlague 1" row lands
  on Cayden, never on a stranger. A league where he holds no
  claimed identity is skipped, never invented; a stray identity
  there with no claim of his is claimed for him through the normal
  claim path instead.

- ProTour (Spyglass) and GGAccessible (River Highlands) are the
  hard cases, and the reason the in-app admin switch "doesn't seem
  to be working": in each league the syncs already created a
  SEPARATE active placeholder identity for "ItzPlague 1" holding
  real scores (Spyglass R1 +6 / R2 +4 / R3 -1; River Highlands
  R1 -1 / R2 +6), while his claimed identity sits under "Alumec".
  claim_league_placeholder refuses a second claimed identity in
  the same league (player_already_claimed_placeholder), and
  add_placeholder_alias cannot move the spelling either --
  placeholder_aliases is keyed by (guild, league, normalized_name)
  and the row already points at the stray identity, so the INSERT
  OR IGNORE helper keeps returning the stray. The fold therefore
  re-points that one alias row at Cayden's claimed identity (the
  only raw SQL in this script, for exactly that reason), re-runs
  the sanctioned tournament's sync so the page's current scores
  re-import under his slot (solo:<claimed id>, attributed to him,
  missing flags cleared), verifies round by round that his rows
  now carry exactly the stray's scores -- once each, never twice
  -- and only then deletes the stray's imported rows, moves its
  tournament entries onto his identity, and retires the stray
  identity to inactive through db.update_league_placeholder -- the
  same end state the claim path produces, reached without a second
  claimed identity.

  River Highlands is the dedupe-sensitive fold: the admin renamed
  Cayden back to "Alumec" in that Squabbit event after the stray
  had synced, so BOTH identities can hold rows for the same rounds
  there (his at solo:<claimed>, the stray's at solo:<stray>). The
  fold does not copy numbers across by hand: the re-sync re-imports
  the page's current "Alumec" row under his slot, the verify
  demands his identity carry exactly the stray's scores (so a page
  that now disagrees with the stray stops the fold instead of
  overwriting anything), and deleting the stray's rows then leaves
  each round counting exactly once, under him.

Guards (all checked before any write; any stop aborts the whole run
with nothing changed): the Golf+ handle "Alumec" must resolve to
exactly Cayden's known discord id; a stray identity must not be
claimed by anyone else and must not hold season points in either
fold league (neither Spyglass nor River Highlands has completed,
so neither stray can legitimately have any); a stray's SCORED
tournaments must be exactly its league's sanctioned tournament
(Spyglass in ProTour, River Highlands in GGAccessible), which must
have its Squabbit source attached so the re-sync can run. An
entries-only presence at another tournament (the name listed on a
page with no scores -- a placeholder_entries row and nothing else)
is not a stop: it is printed in the plan and the entry is moved to
his identity with the rest, since it is his entry and carries no
score. A stray in GGA Teams beside an existing claim of Cayden's
is still a stop -- the fold is only sanctioned where it was
verified.

Both sanctioned tournaments are found by stable identity -- name,
league, start date, season membership and the attached Squabbit
source URL -- never by end date: Cayden extended Spyglass to
2027-01-04 after this script was first written, and an end-date
pin is exactly what a legitimate schedule change must not break.

Idempotent: once the aliases point at his identities and the
strays are retired and empty, a rerun reports already_done for
every league and changes nothing.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import link_fazio_squabbit as fazio  # noqa: E402
import setup_squabbit_placeholders as setup  # noqa: E402
from src import db, squabbit  # noqa: E402

SQUABBIT_NAME = "ItzPlague 1"
GOLFPLUS_HANDLE = "Alumec"
EXPECTED_DISCORD_ID = "636300639814549513"
LEAGUES = ("protour", "ggaccessible", "gga_teams")
# The sanctioned fold tournaments are identified by stable facts
# only -- name, league, start date, season and the attached Squabbit
# source URL. END dates are deliberately not part of the identity:
# the Spyglass extension (2611655) legitimately moved that event
# 2027-01-03 -> 2027-01-04 after this script was written, and the
# first version's spec pinned the old end through
# setup.find_tournament, matched nothing in production, and aborted
# the dry run before anything was planned.
SPYGLASS_URL = "https://app.squabbitgolf.com/w/tournament/PpzpV9eSY9G"
SPYGLASS_NAME_TOKEN = "Spyglass"
SPYGLASS_SEASON = 6
SPYGLASS_START = "2026-12-26"
RIVER_HIGHLANDS_URL = "https://app.squabbitgolf.com/w/tournament/lQedM5e7Ak2"
RIVER_HIGHLANDS_NAME_TOKEN = "River Highlands"
RIVER_HIGHLANDS_SEASON = 7
RIVER_HIGHLANDS_START = "2026-12-28"


def _slug(text):
    return "_".join(str(text).split()) or "none"


async def _find_player():
    """The one app player whose Golf+ handle is Alumec (gazpotts
    pattern), asserted to be Cayden's known discord id."""
    rows = await db._matching_placeholder_players(
        setup.DB_PATH, GOLFPLUS_HANDLE, guild_id=setup.GUILD_ID)
    if len(rows) > 1:
        rows = [r for r in rows if r["verified"]] or rows
    if not rows:
        rows = await db._fetchall(
            setup.DB_PATH,
            "SELECT p.discord_id, p.golfplus_handle FROM gate_profiles gp"
            " JOIN players p ON p.discord_id = gp.discord_id"
            " WHERE gp.guild_id = ?"
            " AND TRIM(gp.golf_username) = ? COLLATE NOCASE",
            (setup.GUILD_ID, GOLFPLUS_HANDLE))
    if len(rows) != 1:
        return None, f"player_lookup_rows_{len(rows)}"
    if rows[0]["discord_id"] != EXPECTED_DISCORD_ID:
        return None, "player_lookup_unexpected_id"
    return rows[0]["discord_id"], None


async def _find_fold_tournament(league, name_token, start, season, url,
                                label):
    """One league's sanctioned fold tournament, by stable identity
    only (see the constants above): name + league + start date
    select the candidate, season membership and the attached
    Squabbit source URL confirm it. The end date is never consulted.
    Raises RuntimeError -- setup.find_tournament's failure style --
    on any mismatch, before anything is planned or written."""
    rows = await db._fetchall(
        setup.DB_PATH,
        "SELECT * FROM tournaments WHERE guild_id = ? AND league = ?"
        " AND start_date = ? AND name LIKE ? COLLATE NOCASE",
        (setup.GUILD_ID, league, start, f"%{name_token}%"))
    if len(rows) != 1:
        raise RuntimeError(
            f"{label}: expected one tournament, found "
            f"{[(r['id'], r['name']) for r in rows]}")
    tournament = rows[0]
    seasons = await fazio._season_ids(tournament["id"])
    if seasons != [season]:
        raise RuntimeError(
            f"{label}: expected season [{season}]"
            f" for tournament {tournament['id']}, found {seasons}")
    source = await db.get_squabbit_source(setup.DB_PATH,
                                           tournament["id"])
    if source is None or source["url"] != url:
        raise RuntimeError(
            f"{label}: expected Squabbit source {url}"
            f" on tournament {tournament['id']}, found"
            f" {source['url'] if source else None}")
    return tournament


async def _by_name(league, name):
    norm = db.normalize_placeholder_name(name)
    return await db._fetchone(
        setup.DB_PATH,
        "SELECT * FROM league_placeholders WHERE guild_id = ?"
        " AND league = ? AND normalized_name = ?",
        (setup.GUILD_ID, league, norm))


async def _by_alias(league, name):
    norm = db.normalize_placeholder_name(name)
    return await db._fetchone(
        setup.DB_PATH,
        "SELECT p.* FROM placeholder_aliases a"
        " JOIN league_placeholders p ON p.id = a.placeholder_id"
        " WHERE a.guild_id = ? AND a.league = ? AND a.normalized_name = ?",
        (setup.GUILD_ID, league, norm))


async def _claimed(league, discord_id):
    return await db._fetchall(
        setup.DB_PATH,
        "SELECT * FROM league_placeholders WHERE guild_id = ?"
        " AND league = ? AND status = 'claimed' AND claimed_by = ?",
        (setup.GUILD_ID, league, discord_id))


async def _identity_rows(identity_id):
    """Every imported_scores row an identity carries, flags and
    all: [(tournament_id, round_number, to_par|None, missing,
    suppressed)] ordered for printing."""
    rows = await db._fetchall(
        setup.DB_PATH,
        "SELECT tournament_id, round_number, to_par, missing,"
        " suppressed FROM imported_scores WHERE placeholder_id = ?"
        " ORDER BY tournament_id, round_number", (identity_id,))
    return [(r["tournament_id"], r["round_number"], r["to_par"],
             bool(r["missing"]), bool(r["suppressed"])) for r in rows]


async def _identity_scores(identity_id):
    """[(tournament_id, round_number, to_par)] with real scores."""
    return [(tid, rn, tp) for tid, rn, tp, _, _
            in await _identity_rows(identity_id) if tp is not None]


async def _identity_entries(identity_id):
    rows = await db._fetchall(
        setup.DB_PATH,
        "SELECT tournament_id FROM placeholder_entries"
        " WHERE placeholder_id = ?", (identity_id,))
    return sorted({r["tournament_id"] for r in rows})


async def _stray_scores(stray_id):
    return await _identity_scores(stray_id)


async def _stray_points(stray_id):
    row = await db._fetchone(
        setup.DB_PATH,
        "SELECT COUNT(*) AS c FROM placeholder_season_points"
        " WHERE placeholder_id = ?", (stray_id,))
    return int(row["c"]) if row else 0


def _scores_str(scores):
    if not scores:
        return "none"
    return ",".join(f"{tid}:R{rn}={tp:+d}" for tid, rn, tp in scores)


def _rows_str(rows):
    if not rows:
        return "none"
    parts = []
    for tid, rn, tp, missing, suppressed in rows:
        s = f"{tid}:R{rn}=" + (f"{tp:+d}" if tp is not None else "--")
        if missing:
            s += "[missing]"
        if suppressed:
            s += "[suppressed]"
        parts.append(s)
    return ",".join(parts)


async def _rows_line(league, who, identity):
    """One ROWS audit line for an identity (or its absence)."""
    if identity is None:
        return f"ROWS league={league} who={who} id=none rows=none"
    rows = await _identity_rows(identity["id"])
    scored = {tid for tid, _, tp, _, _ in rows if tp is not None}
    entries_only = [tid for tid in await _identity_entries(identity["id"])
                    if tid not in scored]
    return (f"ROWS league={league} who={who} id={identity['id']}"
            f" rows={_rows_str(rows)}"
            f" entries_only="
            f"{','.join(map(str, entries_only)) or 'none'}")


async def _plan_league(league, discord_id, sanctioned_id):
    """(plan dict, stop reason or None) for one league. Read-only.

    sanctioned_id is the league's sanctioned fold tournament, or
    None for a league where the fold is not sanctioned (gga_teams).
    """
    plan = {"league": league, "claimed": None, "stray": None,
            "alias_target": None, "scores": [], "tournaments": [],
            "entries_only": [], "sanctioned": sanctioned_id,
            "action": None}
    claimed_rows = await _claimed(league, discord_id)
    if len(claimed_rows) > 1:
        return plan, "multiple_claimed_identities"
    claimed = claimed_rows[0] if claimed_rows else None
    plan["claimed"] = claimed
    by_name = await _by_name(league, SQUABBIT_NAME)
    by_alias = await _by_alias(league, SQUABBIT_NAME)
    plan["alias_target"] = by_alias
    named = {r["id"]: r for r in (by_name, by_alias) if r is not None}
    if claimed is not None:
        named.pop(claimed["id"], None)
    if len(named) > 1:
        return plan, "split_name_identities"
    stray = next(iter(named.values()), None)
    plan["stray"] = stray

    if stray is None:
        if claimed is None:
            plan["action"] = "skip"
        elif by_alias is not None and by_alias["id"] == claimed["id"]:
            plan["action"] = "already_done"
        else:
            plan["action"] = "alias"
        return plan, None

    if stray["status"] == "claimed":
        # _claimed() above keys on Cayden; a claimed stray is another's.
        return plan, "stray_claimed_by_other"
    plan["scores"] = await _stray_scores(stray["id"])
    scored_tids = {tid for tid, _, _ in plan["scores"]}
    entry_tids = await _identity_entries(stray["id"])
    plan["tournaments"] = sorted(scored_tids | set(entry_tids))
    plan["entries_only"] = [tid for tid in plan["tournaments"]
                            if tid not in scored_tids]
    if claimed is None:
        # The plain existing mechanism: claim the stray for him.
        plan["action"] = "claim"
        return plan, None
    if stray["status"] == "inactive" and not plan["scores"] \
            and not plan["tournaments"] \
            and by_alias is not None \
            and by_alias["id"] == claimed["id"]:
        plan["action"] = "already_done"
        return plan, None
    # Both his claimed identity and a separate stray: the fold.
    if sanctioned_id is None:
        return plan, f"stray_fold_unsupported_league_{league}"
    if await _stray_points(stray["id"]):
        return plan, "stray_has_season_points"
    if scored_tids and scored_tids != {sanctioned_id}:
        return plan, "stray_in_unexpected_tournaments"
    if await db.get_squabbit_source(setup.DB_PATH,
                                     sanctioned_id) is None:
        return plan, "stray_tournament_without_source"
    plan["action"] = "fold"
    return plan, None


async def _fold(plan, fetch):
    """Fold one league's stray into Cayden's claimed identity.

    Returns a stop reason if the post-sync verification fails (the
    alias has moved -- which is correct on its own -- but the stray's
    rows are left exactly as found and a rerun can finish the job).
    """
    claimed, stray = plan["claimed"], plan["stray"]
    sanctioned = plan["sanctioned"]
    # The one raw write the helpers cannot express: move the spelling.
    await db._execute(
        setup.DB_PATH,
        "UPDATE placeholder_aliases SET placeholder_id = ?"
        " WHERE placeholder_id = ?",
        (claimed["id"], stray["id"]))
    # Re-import the sanctioned tournament under his slot. Where the
    # page now shows "Alumec" (River Highlands) his identity may
    # already hold rows for these rounds; the sync upserts them from
    # the page, and the verify below -- not the copy -- is what
    # guarantees each round ends up counted exactly once, as his.
    await squabbit.sync_squabbit_source(
        setup.DB_PATH, sanctioned,
        **({"fetch": fetch} if fetch else {}))
    for tid, rn, to_par in plan["scores"]:
        row = await db._fetchone(
            setup.DB_PATH,
            "SELECT * FROM imported_scores WHERE tournament_id = ?"
            " AND round_number = ? AND slot_key = ?",
            (tid, rn, f"solo:{claimed['id']}"))
        if row is None or row["to_par"] != to_par \
                or row["player_discord_id"] != EXPECTED_DISCORD_ID \
                or row["missing"] or row["suppressed"]:
            return f"fold_verify_failed_t{tid}_r{rn}"
        live = [r for r in await db._fetchall(
            setup.DB_PATH,
            "SELECT * FROM imported_scores WHERE tournament_id = ?"
            " AND round_number = ? AND placeholder_id = ?"
            " AND to_par IS NOT NULL AND suppressed = 0",
            (tid, rn, claimed["id"]))]
        if len(live) != 1 or live[0]["to_par"] != to_par \
                or live[0]["missing"]:
            return f"fold_verify_failed_t{tid}_r{rn}"
    await db._execute(
        setup.DB_PATH,
        "DELETE FROM imported_scores WHERE placeholder_id = ?",
        (stray["id"],))
    for tid in plan["tournaments"]:
        await db._execute(
            setup.DB_PATH,
            "INSERT OR IGNORE INTO placeholder_entries"
            " (placeholder_id, tournament_id) VALUES (?,?)",
            (claimed["id"], tid))
    await db._execute(
        setup.DB_PATH,
        "DELETE FROM placeholder_entries WHERE placeholder_id = ?",
        (stray["id"],))
    await db.update_league_placeholder(
        setup.DB_PATH, stray["id"], inactive=True)
    return None


async def _apply_plan(plan, fetch):
    action = plan["action"]
    if action == "alias":
        row = await db.add_placeholder_alias(
            setup.DB_PATH, plan["claimed"], SQUABBIT_NAME)
        if row["id"] != plan["claimed"]["id"]:
            return "alias_conflict"
    elif action == "claim":
        await db.claim_league_placeholder(
            setup.DB_PATH, plan["stray"]["id"], EXPECTED_DISCORD_ID,
            method="admin_confirmed", confidence=1.0)
    elif action == "fold":
        return await _fold(plan, fetch)
    return None


def _league_line(plan, changed, note=""):
    claimed, stray = plan["claimed"], plan["stray"]
    line = (f"LEAGUE {plan['league']}"
            f" claimed={claimed['id'] if claimed else 'none'}"
            f" stray={stray['id'] if stray else 'none'}"
            f" stray_status={stray['status'] if stray else 'none'}"
            f" alias_target="
            f"{plan['alias_target']['id'] if plan['alias_target'] else 'none'}"
            f" stray_scores={_scores_str(plan['scores'])}"
            f" stray_entries_only="
            f"{','.join(map(str, plan['entries_only'])) or 'none'}"
            f" plan={plan['action']}"
            f" changed={str(changed).lower()}")
    return line + (f" {note}" if note else "")


async def link(apply=False, fetch=None):
    await db.init_db(setup.DB_PATH)
    mode = "apply" if apply else "dry_run"
    lines = [f"LINK ruling=itzplague1_is_alumec"
             f" player={GOLFPLUS_HANDLE}"
             f" squabbit_name={_slug(SQUABBIT_NAME)} mode={mode}"]
    discord_id, stop = await _find_player()
    if stop:
        lines.append(f"LINK stop={stop} changed=false")
        lines.append(f"TOTAL leagues=0 changed=0 already_done=0"
                     f" skipped=0 stopped=1 mode={mode}")
        return lines
    spyglass = await _find_fold_tournament(
        "protour", SPYGLASS_NAME_TOKEN, SPYGLASS_START, SPYGLASS_SEASON,
        SPYGLASS_URL, "protour_spyglass")
    river_highlands = await _find_fold_tournament(
        "ggaccessible", RIVER_HIGHLANDS_NAME_TOKEN,
        RIVER_HIGHLANDS_START, RIVER_HIGHLANDS_SEASON,
        RIVER_HIGHLANDS_URL, "ggaccessible_river_highlands")
    sanctioned = {"protour": spyglass["id"],
                  "ggaccessible": river_highlands["id"],
                  "gga_teams": None}

    plans = []
    stop = None
    for league in LEAGUES:
        plan, reason = await _plan_league(league, discord_id,
                                          sanctioned[league])
        plans.append(plan)
        if reason and stop is None:
            stop = reason
            plan["stop"] = reason
    # Audit lines are the before-state, computed once from the plans
    # and printed beside every league line in every outcome, so a
    # stopped run is exactly as auditable as a clean one.
    for plan in plans:
        plan["rows_lines"] = [
            await _rows_line(plan["league"], "claimed", plan["claimed"]),
            await _rows_line(plan["league"], "stray", plan["stray"])]

    changed = already = skipped = 0
    if stop is not None:
        for plan in plans:
            note = (f"stop={plan['stop']}" if "stop" in plan else "")
            lines.append(_league_line(plan, False, note))
            lines.extend(plan["rows_lines"])
        lines.append(f"ABORT no_changes reason={stop}"
                     " (every league was left exactly as found)")
        lines.append(f"TOTAL leagues={len(plans)} changed=0"
                     f" already_done=0 skipped=0 stopped=1 mode={mode}")
        return lines

    for plan in plans:
        action = plan["action"]
        if action in ("already_done", "skip"):
            if action == "already_done":
                already += 1
            else:
                skipped += 1
            note = "note=already_done" if action == "already_done" \
                else "note=no_claimed_identity"
            lines.append(_league_line(plan, False, note))
            lines.extend(plan["rows_lines"])
        elif not apply:
            lines.append(_league_line(plan, False, "note=dry_run"))
            lines.extend(plan["rows_lines"])
        else:
            reason = await _apply_plan(plan, fetch)
            if reason:
                lines.append(_league_line(plan, False,
                                          f"stop={reason}"))
                lines.extend(plan["rows_lines"])
                lines.append(f"TOTAL leagues={len(plans)}"
                             f" changed={changed} already_done={already}"
                             f" skipped={skipped} stopped=1 mode={mode}")
                return lines
            changed += 1
            after_alias = await _by_alias(plan["league"], SQUABBIT_NAME)
            after_stray = (await db.get_league_placeholder(
                setup.DB_PATH, plan["stray"]["id"])
                if plan["stray"] else None)
            note = (f"after_alias="
                    f"{after_alias['id'] if after_alias else 'none'}"
                    f" after_stray="
                    f"{after_stray['status'] if after_stray else 'none'}")
            lines.append(_league_line(plan, True, note))
            lines.extend(plan["rows_lines"])
    lines.append(f"TOTAL leagues={len(plans)} changed={changed}"
                 f" already_done={already} skipped={skipped}"
                 f" stopped=0 mode={mode}")
    return lines


async def main(argv):
    unknown = [a for a in argv if a != "--apply"]
    if unknown:
        print(f"usage: link_itzplague1.py [--apply]"
              f" (unknown args: {unknown})")
        return 2
    for line in await link(apply="--apply" in argv):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
