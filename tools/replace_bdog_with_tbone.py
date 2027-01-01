"""Replace Bdog420.2022 with TBONE on the GGA Teams Cowboys, Week 5 onward.

Run in the Render shell (service alpenglow-vgc) BY PATH after deploy:

    python3 /opt/render/project/src/tools/replace_bdog_with_tbone.py
    python3 /opt/render/project/src/tools/replace_bdog_with_tbone.py --apply

DRY-RUN BY DEFAULT: without --apply nothing is written; the planned
before/after Cowboys composition is printed for every tournament.

Cayden ruled on 2026-12-31 that Bdog420.2022 is replaced by Tbone on
the Cowboys from this point forward. Unlike Storey (a placeholder),
Bdog is a REAL app member, so the swap deletes his team_members row;
unlike SKOL, Tbone has no verified app/gate profile yet (his Golf+
name DSG_TBONE is missing from Golf+'s username-search index, so
/verify-member is still pending), so he enters as a team_placeholder
named "TBONE" -- his exact Squabbit display name, verified on the
live Week 5 page 2026-12-31 -- the same way SKOL entered.

Scope: GGA Teams tournaments in season 8 that start on or after
2026-12-26 and are not completed -- Alpine (id 59) through Bethpage
Black (id 68). Weeks 1-4 (ids 55-58, completed) are NOT touched:
Bdog actually played those, his scores and history stay, and admin
roster changes apply only to the remainder of the season. The
affected set is verified by guild + league + season link + dates and
must be exactly ids 59-68 or the whole run aborts before anything
changes.

Week 5 (id 59) is IN PROGRESS and included on purpose: Bdog has not
posted his Week 5 single, while SKOL and Hulk0331 have. The Cowboys'
Week 5 scramble is a TEAM scorecard (keyed by team, not by player),
so it survives the membership swap untouched; the script verifies
that and never deletes any scorecard or imported score.

Per tournament the plan is gated hard, mirroring
replace_storey_with_skol.py's caution: the Cowboys must be exactly
one team whose roster is Bdog (sole real member) plus the SKOL and
Hulk0331 placeholders, and Bdog must have no scorecards and no
score-carrying imported rows in that tournament. ANY tournament that
does not match -- unexpected composition, Bdog scored, TBONE already
present alongside Bdog, anything unlisted -- aborts the ENTIRE run
before any write, with the found composition printed. Idempotent:
once TBONE holds the slot and Bdog is gone, a re-run reports
already_done for every tournament and changes nothing.
"""
import asyncio
import os
import sys

for _p in ("/opt/render/project/src/bot",
           os.path.expanduser("~/workspace/golf-companion-app/bot")):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from src import db  # noqa: E402

DB_PATH = os.environ.get("SQUABBIT_DB_PATH", "/data/tournament_bot.db")
GUILD_ID = "1552784688576466994"
LEAGUE = "gga_teams"
SEASON_ID = 8
CUTOVER_START = "2026-12-26"
EXPECTED_IDS = list(range(59, 69))
TEAM_NAME = "Cowboys"
OLD_HANDLE = "Bdog420.2022"
NEW_NAME = "TBONE"
NEW_HANDLE_ALIASES = {"TBONE", "DSG_TBONE"}
EXPECTED_PLACEHOLDERS = {"skol", "hulk0331"}


def _slug(text):
    return "_".join(str(text).split()) or "none"


def _names(names):
    return ",".join(_slug(n) for n in names) or "none"


def _same(name, target):
    return (name or "").strip().lower() == target.lower()


async def _affected_tournaments():
    return await db._fetchall(
        DB_PATH,
        "SELECT t.* FROM tournaments t"
        " JOIN season_tournaments st ON st.tournament_id = t.id"
        " WHERE st.season_id = ? AND t.guild_id = ? AND t.league = ?"
        " AND t.start_date >= ? AND t.status != 'completed'"
        " ORDER BY t.id ASC",
        (SEASON_ID, GUILD_ID, LEAGUE, CUTOVER_START))


async def _bdog_player_rows():
    return await db._fetchall(
        DB_PATH,
        "SELECT discord_id, golfplus_handle FROM players"
        " WHERE golfplus_handle = ? COLLATE NOCASE",
        (OLD_HANDLE,))


async def _composition(team_id):
    """(member_labels, member_ids, placeholder_names) for one team.

    Member labels prefer the Golf+ handle (the roster identity the
    league runs on) and fall back to display name / discord id."""
    members = await db.get_team_members(DB_PATH, team_id)
    labels, ids = [], []
    for m in members:
        player = await db.get_player(DB_PATH, m["discord_id"])
        handle = (player or {}).get("golfplus_handle") or ""
        labels.append(handle or m.get("display_name")
                      or m["discord_id"])
        ids.append(m["discord_id"])
    placeholders = [p["placeholder_name"] for p in
                    await db.get_team_placeholders(DB_PATH, team_id)]
    return labels, ids, placeholders


def _comp_str(member_labels, placeholder_names):
    return (f"members:{_names(member_labels)}"
            f"|placeholders:{_names(placeholder_names)}")


async def _bdog_scorecards(tournament_id, bdog_id):
    row = await db._fetchone(
        DB_PATH,
        "SELECT COUNT(*) AS c FROM scorecards"
        " WHERE tournament_id = ? AND player_discord_id = ?",
        (tournament_id, bdog_id))
    return int(row["c"]) if row else 0


async def _bdog_imported_scores(tournament_id, bdog_id):
    """Imported rows in this tournament that carry a Bdog score."""
    row = await db._fetchone(
        DB_PATH,
        "SELECT COUNT(*) AS c FROM imported_scores"
        " WHERE tournament_id = ? AND player_discord_id = ?"
        " AND (to_par IS NOT NULL OR missing != 0 OR locked != 0"
        "      OR admin_override != 0)",
        (tournament_id, bdog_id))
    return int(row["c"]) if row else 0


async def _plan(tournament, bdog_id):
    """Classify one tournament; returns (team, comp, action, note).

    action is "ready", "already_done", or a stop string. comp is the
    (member_labels, placeholder_names) pair for reporting."""
    tid = tournament["id"]
    teams = [t for t in await db.get_teams(DB_PATH, tid)
             if _same(t["name"], TEAM_NAME)]
    if len(teams) != 1:
        return None, ([], []), f"cowboys_team_count_{len(teams)}", ""
    team = teams[0]
    labels, ids, placeholders = await _composition(team["id"])
    comp = (labels, placeholders)
    ph_lower = {(p or "").strip().lower() for p in placeholders}

    bdog_member = bdog_id in ids
    bdog_ph = any(_same(p, OLD_HANDLE) for p in placeholders)
    tbone_ph = any(_same(p, NEW_NAME) for p in placeholders)
    tbone_member = any(
        (lbl or "").strip().upper() in NEW_HANDLE_ALIASES
        for lbl in labels)

    if bdog_ph:
        return team, comp, "bdog_is_placeholder_not_member", ""
    if bdog_member:
        if tbone_ph or tbone_member:
            return team, comp, "both_bdog_and_tbone_present", ""
        if len(ids) != 1:
            return team, comp, "bdog_not_sole_member", ""
        if ph_lower != EXPECTED_PLACEHOLDERS:
            return team, comp, "unexpected_placeholders", ""
        cards = await _bdog_scorecards(tid, bdog_id)
        if cards:
            return team, comp, f"bdog_has_scorecards_{cards}", ""
        imported = await _bdog_imported_scores(tid, bdog_id)
        if imported:
            return team, comp, f"bdog_has_imported_scores_{imported}", ""
        return team, comp, "ready", ""
    if tbone_ph and not ids and ph_lower == EXPECTED_PLACEHOLDERS | {"tbone"}:
        return team, comp, "already_done", ""
    if (tbone_member and len(ids) == 1
            and ph_lower == EXPECTED_PLACEHOLDERS):
        return team, comp, "already_done", "tbone_real_member"
    return team, comp, "bdog_not_a_cowboys_member", ""


async def _apply_swap(team_id, bdog_id):
    """Remove Bdog's membership, seat the TBONE placeholder, and
    return the verified after-composition. Raw SQL on purpose:
    db.add_team_placeholder would seat a real member instead if any
    player's handle happened to match the name."""
    await db._execute(
        DB_PATH,
        "DELETE FROM team_members WHERE team_id = ?"
        " AND player_discord_id = ?",
        (team_id, bdog_id))
    await db._execute(
        DB_PATH,
        "INSERT INTO team_placeholders"
        " (team_id, placeholder_name, created_at) VALUES (?,?,?)",
        (team_id, NEW_NAME, db.utcnow_iso()))
    labels, ids, placeholders = await _composition(team_id)
    ph_lower = {(p or "").strip().lower() for p in placeholders}
    ok = (bdog_id not in ids and not ids
          and ph_lower == EXPECTED_PLACEHOLDERS | {"tbone"})
    return (labels, placeholders), ok


async def replace(apply=False):
    await db.init_db(DB_PATH)
    tournaments = await _affected_tournaments()
    ids = [t["id"] for t in tournaments]
    if ids != EXPECTED_IDS:
        return [f"REPLACE stop=affected_set_mismatch"
                f" expected={EXPECTED_IDS} found={ids} changed=false"]
    mode = "apply" if apply else "dry_run"
    lines = [f"REPLACE ruling=bdog_to_tbone season={SEASON_ID}"
             f" league={LEAGUE} cutover_start={CUTOVER_START}"
             f" mode={mode}"
             f" affected={len(tournaments)} ids={ids[0]}..{ids[-1]}"]

    rows = await _bdog_player_rows()
    if len(rows) != 1:
        lines.append(f"REPLACE stop=bdog_player_lookup"
                     f" handle={OLD_HANDLE} rows={len(rows)}"
                     f" changed=false")
        lines.append(f"TOTAL affected={len(tournaments)} changed=0"
                     f" already_done=0 stopped={len(tournaments)}"
                     f" mode={mode}")
        return lines
    bdog_id = rows[0]["discord_id"]

    # Plan every tournament before changing any of them.
    plans = []
    for tournament in tournaments:
        team, comp, action, note = await _plan(tournament, bdog_id)
        plans.append((tournament, team, comp, action, note))

    blocked = any(action not in ("ready", "already_done")
                  for _, _, _, action, _ in plans)
    changed = already = stopped = 0
    for tournament, team, comp, action, note in plans:
        tid = tournament["id"]
        head = (f"TOURNAMENT id={tid} name={_slug(tournament['name'])}"
                f" dates={tournament['start_date']}.."
                f"{tournament['end_date']} status={tournament['status']}"
                f" cowboys_before={_comp_str(*comp)}")
        if action == "ready" and apply and not blocked:
            after, ok = await _apply_swap(team["id"], bdog_id)
            if ok:
                changed += 1
                lines.append(head + f" cowboys_after={_comp_str(*after)}"
                                    " changed=true")
            else:
                stopped += 1
                lines.append(head + f" cowboys_after={_comp_str(*after)}"
                                    " changed=false"
                                    " stop=post_write_mismatch")
        elif action == "ready":
            planned = ([], sorted(comp[1] + [NEW_NAME],
                                  key=lambda n: n.lower()))
            changed_note = "note=dry_run" if not apply else "note=blocked"
            lines.append(head + f" cowboys_after={_comp_str(*planned)}"
                                f" changed=false {changed_note}")
            if blocked:
                stopped += 1
        elif action == "already_done":
            already += 1
            suffix = f" note={note}" if note else " note=already_tbone"
            lines.append(head + f" cowboys_after={_comp_str(*comp)}"
                                " changed=false" + suffix)
        else:
            stopped += 1
            lines.append(head + f" cowboys_after={_comp_str(*comp)}"
                                f" changed=false stop={action}")

    if blocked:
        lines.append("ABORT no_changes reason=unexpected_composition"
                     " (every tournament was left exactly as found)")
    identity_line = "IDENTITY tbone=not_created"
    if apply and not blocked and changed:
        # Create/match the TBONE league placeholder identity now (the
        # same ensure the Teams sync runs first), so the next poll
        # matches TBONE's Squabbit rows to the Cowboys slots at once.
        await db.ensure_team_placeholder_identities(DB_PATH)
        row = await db._fetchone(
            DB_PATH,
            "SELECT id, status FROM league_placeholders"
            " WHERE guild_id = ? AND league = ? AND normalized_name = ?",
            (GUILD_ID, LEAGUE, db.normalize_placeholder_name(NEW_NAME)))
        if row:
            identity_line = (f"IDENTITY tbone_id={row['id']}"
                             f" tbone_status={row['status']}")
    lines.append(identity_line)
    lines.append(f"TOTAL affected={len(tournaments)} changed={changed}"
                 f" already_done={already} stopped={stopped}"
                 f" mode={mode}")
    return lines


async def main(argv):
    unknown = [a for a in argv if a != "--apply"]
    if unknown:
        print(f"usage: replace_bdog_with_tbone.py [--apply]"
              f" (unknown args: {unknown})")
        return 2
    for line in await replace(apply="--apply" in argv):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
