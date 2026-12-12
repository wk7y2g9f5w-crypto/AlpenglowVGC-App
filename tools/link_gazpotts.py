"""Link Squabbit's gazpotts1035 to app player GazPotts65.

Run in the Render shell BY PATH after deploy:

    python3 /opt/render/project/src/tools/link_gazpotts.py

Cayden confirmed on 2026-12-11 that they are the same person. The
names score 0.818 against each other, below the 0.90 auto-match bar,
and the global bar stays where it is -- this is one admin-confirmed
link, done through the existing claim functions so imported scores
and official points transfer without double-counting and the
gazpotts1035 alias sticks for every future sync.

All three leagues are linked: the ProTour and GGAccessible
placeholder identities are claimed for the real player, and a claimed
GGA Teams identity carrying the gazpotts1035 alias is ensured, which
is what the Teams sync reads for a real member's slot (player handle
and display name, plus the claimed identity's display name and
aliases). If Te Arai still holds him as a roster placeholder instead
of a real member, the same claim converts that slot; if he is on
neither, the script stops before changing anything rather than
inventing a roster slot.

Idempotent: a rerun claims the same identities for the same player,
re-runs the three Squabbit syncs, and prints the same short lines.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import setup_squabbit_placeholders as setup  # noqa: E402
import verify_squabbit_setup as verify_mod  # noqa: E402
from src import db  # noqa: E402

SQUABBIT_NAME = "gazpotts1035"
GOLFPLUS_HANDLE = "GazPotts65"


async def find_player():
    """The one app player whose Golf+ handle is GazPotts65.

    A gate-verified identity breaks a duplicate typed handle; a gate
    profile also finds him if the handle never landed on the player
    row. Anything other than exactly one player is a hard stop.
    """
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
        raise RuntimeError(
            f"expected exactly one app player for {GOLFPLUS_HANDLE},"
            f" found {len(rows)}")
    return rows[0]["discord_id"]


async def _identity(league):
    norm = db.normalize_placeholder_name(SQUABBIT_NAME)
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


async def _link_league(league, discord_id, anchor_tournament_id):
    """Claim this league's gazpotts1035 identity for the player."""
    ident = await _identity(league)
    claimed = await db._fetchone(
        setup.DB_PATH,
        "SELECT * FROM league_placeholders WHERE guild_id = ?"
        " AND league = ? AND status = 'claimed' AND claimed_by = ?",
        (setup.GUILD_ID, league, discord_id))
    if ident is None and claimed is not None:
        # He already owns this league's identity under another
        # spelling; the Squabbit name aliases onto it.
        return await db.add_placeholder_alias(
            setup.DB_PATH, claimed, SQUABBIT_NAME)
    if ident is not None and claimed is not None \
            and ident["id"] != claimed["id"]:
        raise RuntimeError(
            f"{league}: {SQUABBIT_NAME} and the identity already claimed"
            f" by {GOLFPLUS_HANDLE} are separate rows; not merging")
    if ident is None:
        ident = await db.ensure_league_placeholder(
            setup.DB_PATH, setup.GUILD_ID, league, SQUABBIT_NAME,
            anchor_tournament_id, auto_match=False)
    if ident["status"] == "claimed" \
            and ident.get("claimed_by") not in (None, discord_id):
        raise RuntimeError(
            f"{league}: {SQUABBIT_NAME} is claimed by another player")
    # The existing claim path: imported scores get the real player,
    # placeholder season points physically transfer (receipt kept
    # for undo), Teams roster placeholders become real memberships,
    # and automatic registrations re-sync. Re-claiming the same
    # identity for the same player is a no-op in effect.
    return await db.claim_league_placeholder(
        setup.DB_PATH, ident["id"], discord_id,
        method="admin_confirmed", confidence=1.0)


async def _teams_slot(tournament_id, discord_id):
    """(real team or None, placeholder team names) for him in Te Arai."""
    team = await db.get_player_team(setup.DB_PATH, tournament_id, discord_id)
    norm = db.normalize_placeholder_name(SQUABBIT_NAME)
    placeholders = []
    for t in await db.get_teams(setup.DB_PATH, tournament_id):
        for ph in await db.get_team_placeholders(setup.DB_PATH, t["id"]):
            if db.normalize_placeholder_name(ph["placeholder_name"]) == norm:
                placeholders.append(t["name"])
    return team, placeholders


async def link(fetch=None):
    """Link all three leagues, re-sync, and return the short lines."""
    await db.init_db(setup.DB_PATH)
    discord_id = await find_player()
    tournaments = {spec["key"]: await setup.find_tournament(spec)
                   for spec in setup.SOURCES}
    te_arai = tournaments["gga_teams_te_arai"]
    team, placeholders = await _teams_slot(te_arai["id"], discord_id)
    if team is None and not placeholders:
        raise RuntimeError(
            f"{GOLFPLUS_HANDLE} is neither a real Te Arai member nor a"
            f" {SQUABBIT_NAME} roster placeholder; nothing changed")

    states = {}
    for spec in setup.SOURCES:
        ident = await _link_league(
            spec["league"], discord_id, tournaments[spec["key"]]["id"])
        states[spec["league"]] = ident["status"]

    team = await db.get_player_team(setup.DB_PATH, te_arai["id"], discord_id)
    if team is None:
        raise RuntimeError(
            f"{GOLFPLUS_HANDLE} is still not a real Te Arai member"
            " after the Teams claim")
    gaz = (f"GAZ player={GOLFPLUS_HANDLE}"
           f" protour={states['protour']}"
           f" ggaccessible={states['ggaccessible']}"
           f" gga_teams={states['gga_teams']}"
           f" team={team['name'].replace(' ', '_')}")
    return [gaz] + await verify_mod.verify(fetch=fetch)


async def main():
    for line in await link():
        print(line)


if __name__ == "__main__":
    asyncio.run(main())
