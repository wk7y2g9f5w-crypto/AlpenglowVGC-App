"""Link Squabbit's Hulk31 placeholder to app player Hulk0331.

Run in the Render shell BY PATH after deploy:

    python3 /opt/render/project/src/tools/link_hulk31.py

Cayden ruled on 2026-12-13: "Hulk31 is close enough to be linked."
The pair scores below the 0.90 auto-match bar and the global bar
stays where it is -- this is one Cayden-confirmed link, done through
the existing claim function so imported scores and official points
transfer without double-counting and the Hulk31 alias sticks for
every future sync. Cayden can unlink it again from Squabbit &
placeholders (his option alone).

Only Hulk31 identities that already exist are touched; no identity,
player, or roster slot is invented. GGAccessible is the primary
league (the Fazio Canyon sync left Hulk31 active there): if the
real Hulk0331 player is not in the app, or GGAccessible cannot be
linked safely, the script says so in one short line and changes
nothing. A conflict in another league (a separate identity already
claimed by him, Hulk31 claimed by someone else, an inactive row)
is reported and skipped, never merged or overwritten.

Idempotent: a rerun re-claims the same identities for the same
player and prints the same short lines. No network: claiming
updates imported scores in place, and future polls read the alias.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import setup_squabbit_placeholders as setup  # noqa: E402
from src import db  # noqa: E402

SQUABBIT_NAME = "Hulk31"
GOLFPLUS_HANDLE = "Hulk0331"
LEAGUES = ("ggaccessible", "protour", "gga_teams")


async def _identity(league, name):
    norm = db.normalize_placeholder_name(name)
    return (await db._fetchone(
        setup.DB_PATH,
        "SELECT p.* FROM placeholder_aliases a"
        " JOIN league_placeholders p ON p.id = a.placeholder_id"
        " WHERE a.guild_id = ? AND a.league = ? AND a.normalized_name = ?",
        (setup.GUILD_ID, league, norm))
        or await db._fetchone(
            setup.DB_PATH,
            "SELECT * FROM league_placeholders WHERE guild_id = ?"
            " AND league = ? AND normalized_name = ?",
            (setup.GUILD_ID, league, norm)))


async def find_player():
    """(discord_id or None, stop reason or None) for Hulk0331.

    Exact Golf+ handle first (a gate-verified identity breaks a
    duplicate typed handle), then a gate profile, then the player a
    Hulk0331 league identity is already claimed by. Display names
    are never consulted. More than one distinct player is a stop.
    """
    rows = await db._matching_placeholder_players(
        setup.DB_PATH, GOLFPLUS_HANDLE, guild_id=setup.GUILD_ID)
    if len(rows) > 1:
        rows = [r for r in rows if r["verified"]] or rows
    found = {r["discord_id"] for r in rows}
    if not found:
        found = {r["discord_id"] for r in await db._fetchall(
            setup.DB_PATH,
            "SELECT p.discord_id FROM gate_profiles gp"
            " JOIN players p ON p.discord_id = gp.discord_id"
            " WHERE gp.guild_id = ?"
            " AND TRIM(gp.golf_username) = ? COLLATE NOCASE",
            (setup.GUILD_ID, GOLFPLUS_HANDLE))}
    if not found:
        for league in LEAGUES:
            ident = await _identity(league, GOLFPLUS_HANDLE)
            if ident is not None and ident.get("claimed_by") \
                    and await db.get_player(setup.DB_PATH,
                                            ident["claimed_by"]):
                found.add(ident["claimed_by"])
    if len(found) > 1:
        return None, "multiple_Hulk0331_players"
    if not found:
        return None, "no_Hulk0331_player"
    return next(iter(found)), None


async def _league_plan(league, discord_id):
    """(identity or None, state) -- every conflict found up front."""
    ident = await _identity(league, SQUABBIT_NAME)
    if ident is None:
        return None, "none"
    if ident["status"] == "inactive":
        return ident, "conflict_inactive"
    if ident["status"] == "claimed" \
            and ident.get("claimed_by") not in (None, discord_id):
        return ident, "conflict_claimed_by_other"
    claimed = await db._fetchone(
        setup.DB_PATH,
        "SELECT id FROM league_placeholders WHERE guild_id = ?"
        " AND league = ? AND status = 'claimed' AND claimed_by = ?"
        " AND id != ?",
        (setup.GUILD_ID, league, discord_id, ident["id"]))
    if claimed is not None:
        return ident, "conflict_separate_identity"
    return ident, "claim"


async def _scores(placeholder_id):
    row = await db._fetchone(
        setup.DB_PATH,
        "SELECT COUNT(*) AS c FROM imported_scores"
        " WHERE placeholder_id = ? AND to_par IS NOT NULL",
        (placeholder_id,))
    return row["c"]


async def link():
    """Link existing Hulk31 identities; return the short lines."""
    await db.init_db(setup.DB_PATH)
    discord_id, stop = await find_player()
    if discord_id is None:
        return [f"HULK player=none stop={stop} changed=false"]

    plans = {league: await _league_plan(league, discord_id)
             for league in LEAGUES}
    primary, primary_state = plans["ggaccessible"]
    if primary is None:
        return ["HULK player=found stop=no_ggaccessible_Hulk31"
                " changed=false"]
    if primary_state != "claim":
        return [f"HULK player=found stop=ggaccessible_{primary_state}"
                " changed=false"]

    lines = [f"HULK player=found handle={GOLFPLUS_HANDLE}"]
    for league in LEAGUES:
        ident, state = plans[league]
        if state == "claim":
            # The existing claim path: imported scores get the real
            # player, placeholder season points physically transfer
            # with the undo receipt, any Teams roster placeholder
            # under this name becomes his membership, and automatic
            # registrations re-sync. Re-claiming is a no-op in effect.
            ident = await db.claim_league_placeholder(
                setup.DB_PATH, ident["id"], discord_id,
                method="admin_confirmed", confidence=1.0)
            state = "claimed"
        scores = await _scores(ident["id"]) if ident is not None else 0
        lines.append(f"LEAGUE {league}={state} scores={scores}")
    return lines


async def main():
    for line in await link():
        print(line)


if __name__ == "__main__":
    asyncio.run(main())
