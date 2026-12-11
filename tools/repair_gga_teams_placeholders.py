"""Repair GGA Teams placeholders for players already in the app.

Run in the Render shell (service alpenglow-vgc) BY PATH after deploy:

    python3 /opt/render/project/src/tools/repair_gga_teams_placeholders.py

The Season 1 rosters were seeded as placeholders even for players who
already had app accounts and Golf+ handles (Alumec on the Raiders was
the reported case, Cayden 2026-12-11). Startup now sweeps those slots
automatically; this script is the explicit production correction and
verification, and is safe whether or not that startup sweep already ran.

It first renames the seeded Cowboys Hulk31 placeholder to Hulk0331
(removing the stale row when Hulk0331 already holds the slot), then
claims every GGA Teams placeholder whose name exactly matches an
existing player's Golf+ handle, case-insensitive, gate-verified
identity first on duplicates, then syncs automatic league
registrations for remaining events. Idempotent.
"""
import asyncio
import os
import sys

for _p in ("/opt/render/project/src/bot",
           os.path.expanduser("~/workspace/golf-companion-app/bot")):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from src import db  # noqa: E402

DB_PATH = os.environ.get("TEAMS_DB_PATH", "/data/tournament_bot.db")
GUILD_ID = "1552784688576466994"


async def _count(db_path, sql, params=()):
    row = await db._fetchone(db_path, sql, params)
    return int(row["c"]) if row else 0


async def _placeholder_count(db_path, guild_id, name=None, team=None):
    sql = ("SELECT COUNT(*) AS c FROM team_placeholders tp"
           " JOIN teams t ON t.id = tp.team_id"
           " JOIN tournaments tour ON tour.id = t.tournament_id"
           " WHERE tour.league = 'gga_teams' AND tour.guild_id = ?")
    params = [guild_id]
    if name is not None:
        sql += " AND tp.placeholder_name = ? COLLATE NOCASE"
        params.append(name)
    if team is not None:
        sql += " AND t.name = ? COLLATE NOCASE"
        params.append(team)
    return await _count(db_path, sql, tuple(params))


async def _member_count(db_path, guild_id, handle, team):
    return await _count(
        db_path,
        "SELECT COUNT(*) AS c FROM team_members tm"
        " JOIN teams t ON t.id = tm.team_id"
        " JOIN tournaments tour ON tour.id = t.tournament_id"
        " JOIN players p ON p.discord_id = tm.player_discord_id"
        " WHERE tour.league = 'gga_teams' AND tour.guild_id = ?"
        " AND t.name = ? COLLATE NOCASE"
        " AND TRIM(p.golfplus_handle) = ? COLLATE NOCASE",
        (guild_id, team, handle))


async def verification(db_path, guild_id=GUILD_ID) -> dict:
    alumec = await db._fetchall(
        db_path,
        "SELECT discord_id FROM players"
        " WHERE TRIM(golfplus_handle) = 'Alumec' COLLATE NOCASE"
        " ORDER BY discord_id ASC")
    return {
        "alumec_player_ids": [r["discord_id"] for r in alumec],
        "alumec_raiders_memberships": await _member_count(
            db_path, guild_id, "Alumec", "Raiders"),
        "alumec_placeholders_remaining": await _placeholder_count(
            db_path, guild_id, name="Alumec"),
        "hulk31_cowboys_placeholders": await _placeholder_count(
            db_path, guild_id, name="Hulk31", team="Cowboys"),
        "hulk0331_cowboys_placeholders": await _placeholder_count(
            db_path, guild_id, name="Hulk0331", team="Cowboys"),
        "hulk0331_cowboys_memberships": await _member_count(
            db_path, guild_id, "Hulk0331", "Cowboys"),
        "placeholders_remaining": await _placeholder_count(
            db_path, guild_id),
        "remaining_events": {
            league: await _count(
                db_path,
                "SELECT COUNT(*) AS c FROM tournaments"
                " WHERE guild_id = ? AND league = ?"
                " AND status != 'completed'", (guild_id, league))
            for league in ("protour", "ggaccessible", "gga_teams")},
        "remaining_registrations": {
            league: await _count(
                db_path,
                "SELECT COUNT(*) AS c FROM registrations r"
                " JOIN tournaments t ON t.id = r.tournament_id"
                " WHERE t.guild_id = ? AND t.league = ?"
                " AND t.status != 'completed'", (guild_id, league))
            for league in ("protour", "ggaccessible", "gga_teams")},
        "alumec_remaining_registrations": {
            league: await _count(
                db_path,
                "SELECT COUNT(*) AS c FROM registrations r"
                " JOIN tournaments t ON t.id = r.tournament_id"
                " JOIN players p ON p.discord_id = r.player_discord_id"
                " WHERE t.guild_id = ? AND t.league = ?"
                " AND t.status != 'completed'"
                " AND TRIM(p.golfplus_handle) = 'Alumec' COLLATE NOCASE",
                (guild_id, league))
            for league in ("protour", "ggaccessible", "gga_teams")},
    }


async def repair(db_path, guild_id=GUILD_ID) -> dict:
    correction = await db.correct_gga_teams_hulk_placeholder(db_path)
    claimed = await db.claim_placeholders_for_existing_players(db_path)
    sync = await db.sync_automatic_registrations(db_path)
    result = await verification(db_path, guild_id)
    result.update({
        "hulk_renamed": correction["renamed"],
        "hulk_duplicates_removed": correction["duplicates_removed"],
        "claimed_this_run": len(claimed),
        "registrations_added": sync["added"],
        "registrations_removed": sync["removed"],
        "claimed_players": sorted({
            c["golfplus_handle"] for c in claimed
            if c.get("golfplus_handle")}),
    })
    return result


async def main() -> None:
    r = await repair(DB_PATH)
    print("=== GGA Teams placeholder repair ===")
    print(f"HULK_RENAMED={r['hulk_renamed']} "
          f"HULK_DUPLICATES_REMOVED={r['hulk_duplicates_removed']} "
          f"CLAIMED_THIS_RUN={r['claimed_this_run']} "
          f"PLACEHOLDERS_REMAINING={r['placeholders_remaining']}")
    print("CLAIMED_PLAYERS=" + ",".join(r["claimed_players"]))
    print(f"ALUMEC_PLAYER_IDS={','.join(r['alumec_player_ids'])} "
          f"ALUMEC_RAIDERS_MEMBERSHIPS={r['alumec_raiders_memberships']} "
          f"ALUMEC_PLACEHOLDERS_REMAINING="
          f"{r['alumec_placeholders_remaining']}")
    print(f"HULK31_COWBOYS_PLACEHOLDERS={r['hulk31_cowboys_placeholders']} "
          f"HULK0331_COWBOYS_PLACEHOLDERS="
          f"{r['hulk0331_cowboys_placeholders']} "
          f"HULK0331_COWBOYS_MEMBERSHIPS="
          f"{r['hulk0331_cowboys_memberships']}")
    print(f"REGISTRATIONS_ADDED={r['registrations_added']} "
          f"REGISTRATIONS_REMOVED={r['registrations_removed']}")
    for league in ("protour", "ggaccessible", "gga_teams"):
        print(f"{league.upper()}_REMAINING_EVENTS="
              f"{r['remaining_events'][league]} "
              f"{league.upper()}_REGISTRATIONS="
              f"{r['remaining_registrations'][league]} "
              f"ALUMEC_{league.upper()}="
              f"{r['alumec_remaining_registrations'][league]}")
    print("DONE")


if __name__ == "__main__":
    asyncio.run(main())
