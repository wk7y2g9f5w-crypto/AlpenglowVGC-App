"""Replace Storey with SKOL on the GGA Teams Cowboys, Week 3 onward.

Run in the Render shell (service alpenglow-vgc) BY PATH after deploy:

    python3 /opt/render/project/src/tools/replace_storey_with_skol.py

Cayden ruled on 2026-12-18 that SKOL permanently replaces Storey on
the Cowboys. The GGA bot roster was corrected the same day (SKOL's
Week 3 singles -2 counts there), but the app's Teams placeholders
were seeded from the Week 2 rosters and still say Storey, so SKOL's
Squabbit scores report UNMATCHED and cannot import (first seen on the
Tobacco Road attach, 2026-12-18).

Scope: GGA Teams tournaments in season 8 that start on or after
2026-12-12 and are not completed -- Te Arai North (id 57) through
Bethpage Black (id 68). Weeks 1-2 (Ozarks, Cliffs) are NOT touched:
Storey actually played those, and admin roster changes apply only
to the remainder of the season. The affected set is verified by
guild + league + season link + dates and must be exactly ids 57-68
or the whole run aborts before anything changes.

Per tournament the Cowboys' Storey team_placeholder row is renamed
to SKOL in place (same row, same team -- the slot is preserved; the
sync creates/matches the SKOL league placeholder identity from the
team placeholder, exactly as it did for Storey). A tournament is
skipped and reported, never guessed at, when SKOL already holds the
slot as a real member or a second placeholder, when Storey is a real
team member rather than a placeholder, or when Storey has imported
scores or app cards in that tournament (submitted scores are always
preserved). Idempotent: once SKOL holds the slot and Storey is gone,
a re-run reports changed=false.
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
CUTOVER_START = "2026-12-12"
EXPECTED_IDS = list(range(57, 69))
TEAM_NAME = "Cowboys"
OLD_NAME = "Storey"
NEW_NAME = "SKOL"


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


async def _storey_identity_id():
    row = await db._fetchone(
        DB_PATH,
        "SELECT id FROM league_placeholders WHERE guild_id = ?"
        " AND league = ? AND normalized_name = ?",
        (GUILD_ID, LEAGUE, db.normalize_placeholder_name(OLD_NAME)))
    return row["id"] if row else None


async def _storey_imported_scores(tournament_id, identity_id):
    """Imported rows in this tournament that carry a Storey score."""
    if identity_id is None:
        return 0
    row = await db._fetchone(
        DB_PATH,
        "SELECT COUNT(*) AS c FROM imported_scores"
        " WHERE tournament_id = ? AND placeholder_id = ?"
        " AND (to_par IS NOT NULL OR missing != 0 OR locked != 0"
        "      OR admin_override != 0)",
        (tournament_id, identity_id))
    return int(row["c"]) if row else 0


async def _plan(tournament):
    """Classify one tournament; returns (team, before_names, action)."""
    tid = tournament["id"]
    teams = [t for t in await db.get_teams(DB_PATH, tid)
             if _same(t["name"], TEAM_NAME)]
    if len(teams) != 1:
        return None, [], f"cowboys_team_count_{len(teams)}"
    team = teams[0]
    placeholders = await db.get_team_placeholders(DB_PATH, team["id"])
    before = [p["placeholder_name"] for p in placeholders]
    storey_ph = next((p for p in placeholders
                      if _same(p["placeholder_name"], OLD_NAME)), None)
    skol_ph = next((p for p in placeholders
                    if _same(p["placeholder_name"], NEW_NAME)), None)

    member_handles = {}
    for m in await db.get_team_members(DB_PATH, team["id"]):
        player = await db.get_player(DB_PATH, m["discord_id"])
        handle = (player or {}).get("golfplus_handle") or ""
        member_handles[m["discord_id"]] = handle
    skol_member = any(_same(h, NEW_NAME) for h in member_handles.values())
    storey_member = next((d for d, h in member_handles.items()
                          if _same(h, OLD_NAME)), None)

    if storey_ph is not None:
        if skol_ph is not None:
            return team, before, "both_storey_and_skol_placeholders"
        if skol_member:
            return team, before, "skol_already_real_member"
        scored = await _storey_imported_scores(
            tid, await _storey_identity_id())
        if scored:
            return team, before, f"storey_has_imported_scores_{scored}"
        return team, before, "ready"
    if skol_ph is not None or skol_member:
        return team, before, "already_done"
    if storey_member is not None:
        cards = await db._fetchone(
            DB_PATH,
            "SELECT COUNT(*) AS c FROM scorecards"
            " WHERE tournament_id = ? AND player_discord_id = ?",
            (tid, storey_member))
        n = int(cards["c"]) if cards else 0
        if n:
            return team, before, f"storey_real_member_with_cards_{n}"
        return team, before, "storey_is_real_member_not_placeholder"
    return team, before, "no_storey_placeholder_found"


async def replace():
    await db.init_db(DB_PATH)
    tournaments = await _affected_tournaments()
    ids = [t["id"] for t in tournaments]
    if ids != EXPECTED_IDS:
        return [f"REPLACE stop=affected_set_mismatch"
                f" expected={EXPECTED_IDS} found={ids} changed=false"]
    lines = [f"REPLACE ruling=storey_to_skol season={SEASON_ID}"
             f" league={LEAGUE} cutover_start={CUTOVER_START}"
             f" affected={len(tournaments)} ids={ids[0]}..{ids[-1]}"]

    # Plan every tournament before changing any of them.
    plans = []
    for tournament in tournaments:
        team, before, action = await _plan(tournament)
        plans.append((tournament, team, before, action))

    changed = already = stopped = 0
    for tournament, team, before, action in plans:
        tid = tournament["id"]
        head = (f"TOURNAMENT id={tid} name={_slug(tournament['name'])}"
                f" dates={tournament['start_date']}.."
                f"{tournament['end_date']} status={tournament['status']}"
                f" cowboys_before={_names(before)}")
        if action == "ready":
            storey_ph = await db._fetchone(
                DB_PATH,
                "SELECT id FROM team_placeholders WHERE team_id = ?"
                " AND placeholder_name = ? COLLATE NOCASE",
                (team["id"], OLD_NAME))
            await db._execute(
                DB_PATH,
                "UPDATE team_placeholders SET placeholder_name = ?"
                " WHERE id = ?",
                (NEW_NAME, storey_ph["id"]))
            after = [p["placeholder_name"] for p in
                     await db.get_team_placeholders(DB_PATH, team["id"])]
            changed += 1
            lines.append(head + f" cowboys_after={_names(after)}"
                                " changed=true")
        elif action == "already_done":
            already += 1
            lines.append(head + f" cowboys_after={_names(before)}"
                                " changed=false note=already_skol")
        else:
            stopped += 1
            lines.append(head + f" cowboys_after={_names(before)}"
                                f" changed=false stop={action}")

    identity_line = "IDENTITY skol=not_created"
    if changed:
        # Create/match the SKOL league placeholder identity now (the
        # same ensure the Teams sync runs first), so the next poll
        # matches SKOL's Squabbit rows to the Cowboys slots at once.
        await db.ensure_team_placeholder_identities(DB_PATH)
        row = await db._fetchone(
            DB_PATH,
            "SELECT id, status FROM league_placeholders"
            " WHERE guild_id = ? AND league = ? AND normalized_name = ?",
            (GUILD_ID, LEAGUE, db.normalize_placeholder_name(NEW_NAME)))
        if row:
            identity_line = (f"IDENTITY skol_id={row['id']}"
                             f" skol_status={row['status']}")
    lines.append(identity_line)
    lines.append(f"TOTAL affected={len(tournaments)} changed={changed}"
                 f" already_done={already} stopped={stopped}")
    return lines


async def main():
    for line in await replace():
        print(line)


if __name__ == "__main__":
    asyncio.run(main())
