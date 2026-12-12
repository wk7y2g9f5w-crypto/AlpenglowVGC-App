"""Link Squabbit's BigDawgMike to Mike Roberts.

Run in the Render shell BY PATH after deploy:

    python3 /opt/render/project/src/tools/link_bigdawgmike.py

Cayden confirmed on 2026-12-12: "BigdawgMike is Mike Robert's from
discord", and his Sawgrass DNF is not a DNF (Squabbit has all three
rounds posted). Sawgrass and the GGA Teams Packers roster call him
"Mike Roberts"; Southwind calls him "BigDawgMike". The names are
nowhere near the 0.90 auto-match bar against each other, and the bar
stays where it is -- this is one admin-confirmed link. Harley, a
separate Squabbit row in both solo events, is not touched.

The script does not assume whether he is in the app yet:

- Exactly one real player (exact case-insensitive Golf+ handle,
  Discord display name, or gate profile for either name, or the one
  player an identity is already claimed by): each league's identity
  is claimed for him through the existing claim functions, so imported
  scores and official points transfer once and the Teams Packers slot
  becomes his real membership. A real registered player sitting beside
  the scored Sawgrass placeholder is exactly how a man with all three
  rounds posted showed as DNF -- dnf_rows counts claimed imported
  scores for the real player, so the claim clears it without weakening
  DNF for anyone who truly missed a closed round.
- No real player: the placeholders stay, both names alias onto each
  league identity, and the OTHER name is the mapped Golf+ handle.
  Signup auto-claim reads the display name and the mapped handle (not
  aliases), so display + mapped cover joining under either name.
- Anything ambiguous (two players, two identities in one league, a
  claim by someone else) stops with one short line before any change.

Idempotent: a rerun re-claims/re-aliases the same identities, re-runs
the three Squabbit syncs, and prints the same short lines.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import setup_squabbit_placeholders as setup  # noqa: E402
import verify_squabbit_setup as verify_mod  # noqa: E402
from src import db  # noqa: E402
from src import leaderboard_render as lr  # noqa: E402

NAMES = ("Mike Roberts", "BigDawgMike")
# The spelling each league's Squabbit page / roster actually uses.
PRIMARY = {"protour": "Mike Roberts",
           "ggaccessible": "BigDawgMike",
           "gga_teams": "Mike Roberts"}


class Stop(RuntimeError):
    """One short line for the Render shell; nothing was changed."""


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


async def _named_players():
    """App players exactly matching either name (case-insensitive)."""
    found = {}
    for name in NAMES:
        for row in await db._fetchall(
                setup.DB_PATH,
                "SELECT discord_id, display_name, golfplus_handle"
                " FROM players"
                " WHERE TRIM(display_name) = ? COLLATE NOCASE"
                " OR TRIM(COALESCE(golfplus_handle,'')) = ? COLLATE NOCASE",
                (name, name)):
            found[row["discord_id"]] = row
        for row in await db._fetchall(
                setup.DB_PATH,
                "SELECT p.discord_id, p.display_name, p.golfplus_handle"
                " FROM gate_profiles gp"
                " JOIN players p ON p.discord_id = gp.discord_id"
                " WHERE gp.guild_id = ?"
                " AND TRIM(gp.golf_username) = ? COLLATE NOCASE",
                (setup.GUILD_ID, name)):
            found[row["discord_id"]] = row
    return found


def _slug(player):
    name = (player.get("golfplus_handle")
            or player.get("display_name") or player["discord_id"])
    return str(name).replace(" ", "_")


async def _preflight(tournaments):
    """(player row or None, {league: identity or None}, team name).

    Every conflict is found here, before anything changes.
    """
    identities = {}
    for league in PRIMARY:
        rows = {}
        for name in NAMES:
            row = await _identity(league, name)
            if row is not None:
                rows[row["id"]] = row
        if len(rows) > 1:
            raise Stop(f"MIKE stop=separate_identities league={league}"
                       " names=Mike_Roberts|BigDawgMike")
        ident = next(iter(rows.values()), None)
        if ident is not None and ident["status"] == "inactive":
            raise Stop(f"MIKE stop=inactive_identity league={league}")
        identities[league] = ident

    players = await _named_players()
    for ident in identities.values():
        claimed_by = ident.get("claimed_by") if ident else None
        if claimed_by and claimed_by not in players:
            row = await db.get_player(setup.DB_PATH, claimed_by)
            if row is not None:
                players[claimed_by] = row
    if len(players) > 1:
        who = "|".join(sorted(_slug(p) for p in players.values()))
        raise Stop(f"MIKE stop=multiple_players players={who}")
    player = next(iter(players.values()), None)

    if player is not None:
        for league, ident in identities.items():
            claimed = await db._fetchone(
                setup.DB_PATH,
                "SELECT * FROM league_placeholders WHERE guild_id = ?"
                " AND league = ? AND status = 'claimed'"
                " AND claimed_by = ?",
                (setup.GUILD_ID, league, player["discord_id"]))
            if claimed is not None and ident is not None \
                    and claimed["id"] != ident["id"]:
                raise Stop(f"MIKE stop=separate_identities league={league}"
                           " names=Mike_Roberts|BigDawgMike")
            if ident is None:
                # He already owns this league's identity under another
                # spelling; both names alias onto it.
                identities[league] = claimed

    # His Te Arai slot: a real membership, or the roster placeholder.
    te_arai = tournaments["gga_teams_te_arai"]["id"]
    team = (await db.get_player_team(setup.DB_PATH, te_arai,
                                     player["discord_id"])
            if player else None)
    norms = {db.normalize_placeholder_name(n) for n in NAMES}
    slots = [t for t in await db.get_teams(setup.DB_PATH, te_arai)
             if any(db.normalize_placeholder_name(ph["placeholder_name"])
                    in norms
                    for ph in await db.get_team_placeholders(
                        setup.DB_PATH, t["id"]))]
    if len(slots) > 1:
        raise Stop("MIKE stop=multiple_teams_slots"
                   f" teams={'|'.join(t['name'].replace(' ', '_') for t in slots)}")
    if team is None and not slots:
        raise Stop("MIKE stop=no_teams_slot tournament=Te_Arai")
    return player, identities, (team or slots[0])["name"]


async def _link_league(league, ident, player, anchor_tournament_id):
    if ident is None:
        ident = await db.ensure_league_placeholder(
            setup.DB_PATH, setup.GUILD_ID, league, PRIMARY[league],
            anchor_tournament_id, auto_match=False)
    for name in NAMES:
        row = await db.add_placeholder_alias(setup.DB_PATH, ident, name)
        if row["id"] != ident["id"]:  # preflight makes this unreachable
            raise Stop(f"MIKE stop=alias_conflict league={league}")
    if player is not None:
        # The existing claim path: imported scores get the real player
        # (which is also what clears the false Sawgrass DNF), placeholder
        # season points physically transfer with the undo receipt, Teams
        # roster placeholders become real memberships, and automatic
        # registrations re-sync. Re-claiming is a no-op in effect.
        ident = await db.claim_league_placeholder(
            setup.DB_PATH, ident["id"], player["discord_id"],
            method="admin_confirmed", confidence=1.0)
        return ident, "claimed"
    # No player yet: display name covers one joining name, the mapped
    # handle the other (signup auto-claim never reads aliases).
    other = next(n for n in NAMES
                 if db.normalize_placeholder_name(n)
                 != db.normalize_placeholder_name(ident["display_name"]))
    ident = await db.update_league_placeholder(
        setup.DB_PATH, ident["id"], mapped_golfplus_handle=other)
    return ident, "aliased"


async def link(fetch=None):
    """Link all three leagues, re-sync, and return the short lines."""
    await db.init_db(setup.DB_PATH)
    tournaments = {spec["key"]: await setup.find_tournament(spec)
                   for spec in setup.SOURCES}
    player, identities, team_name = await _preflight(tournaments)

    states = {}
    for spec in setup.SOURCES:
        league = spec["league"]
        identities[league], states[league] = await _link_league(
            league, identities[league], player,
            tournaments[spec["key"]]["id"])

    lines = await verify_mod.verify(fetch=fetch)
    if player is not None:
        team = await db.get_player_team(
            setup.DB_PATH, tournaments["gga_teams_te_arai"]["id"],
            player["discord_id"])
        if team is not None:
            team_name = team["name"]
    saw = tournaments["protour_sawgrass"]
    dnf = await lr.dnf_rows(setup.DB_PATH, saw)
    saw_dnf = any(
        (player is not None
         and d.get("player_discord_id") == player["discord_id"])
        or d.get("placeholder_id") == identities["protour"]["id"]
        for d in dnf)
    mike = (f"MIKE player={'found' if player else 'none'}"
            f" protour={states['protour']}"
            f" ggaccessible={states['ggaccessible']}"
            f" gga_teams={states['gga_teams']}"
            f" team={team_name.replace(' ', '_')}"
            f" saw_dnf={str(saw_dnf).lower()}")
    return [mike] + lines


async def main():
    try:
        lines = await link()
    except Stop as exc:
        print(exc)
        sys.exit(1)
    for line in lines:
        print(line)


if __name__ == "__main__":
    asyncio.run(main())
