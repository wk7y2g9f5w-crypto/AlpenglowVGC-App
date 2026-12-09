"""Resequence trading-card serials so Alumec is first (Cayden, 2026-12-09).

Serials are FIRST-COME-FIRST-SERVED: a card's serial is the order it
was minted, not verification order. HASKE23 happened to mint first
and took GGA-S1-0001; Cayden ruled Alumec is 0001 and HASKE23 is
0002. This script performs exactly that correction — nothing else.

Usage — run in the Render shell, where the LIVE database lives
(DB_PATH=/data/tournament_bot.db there). Do NOT run this against a
local dev DB and expect live serials to change:
    python3 resequence_alumec_first.py                # dry run
    python3 resequence_alumec_first.py --apply        # do it for real
    python3 resequence_alumec_first.py --db /data/tournament_bot.db --apply

What it does, in order:
1. Resolves HASKE23's Discord id from gate_profiles by Golf+ username
   (Alumec's id is fixed: 636300639814549513).
2. If Alumec has no card yet, mints his (best-effort Golf+ stats,
   featured round Cliffs 58 / -13 Nov 14 2026 — same as the backfill).
   A fresh mint takes the next serial (max + 1), so this alone never
   makes him 0001.
3. If the end state is Alumec 0001 + HASKE23 0002, swaps the two
   serials in one transaction via a temporary serial
   (GGA-S1-9999) so the UNIQUE constraint never collides.
4. Anything else — someone else holds 0002, Alumec holds a serial
   other than 0002, HASKE23 has no card — prints the state and
   REFUSES to touch anything. Serials are never silently renumbered
   for a third player.

Dry run is the default: it prints the current serials and exactly
what it WOULD do, and changes nothing (including not minting).
"""

import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import aiohttp  # noqa: E402
import aiosqlite  # noqa: E402

from src import cards, db, gate_config as gc, golfplus  # noqa: E402
from src import config  # noqa: E402

ALUMEC_DISCORD_ID = "636300639814549513"
ALUMEC_USERNAME = "Alumec"
HASKE_USERNAME = "Haske23"
TEMP_SERIAL = "GGA-S1-9999"


def _serial_n(serial: str) -> int | None:
    try:
        return int(str(serial).rsplit("-", 1)[1])
    except (ValueError, IndexError):
        return None


async def _discord_id_for_username(db_path, guild_id,
                                   username: str) -> str | None:
    profiles = await db.list_gate_profiles(db_path, guild_id)
    for p in profiles:
        if str(p.get("golf_username", "")).lower() == username.lower():
            return str(p["discord_id"])
    return None


async def _set_serial(db_path, guild_id, discord_id: str,
                      serial: str) -> None:
    async with aiosqlite.connect(db_path) as con:
        await con.execute("BEGIN IMMEDIATE")
        try:
            await con.execute(
                "UPDATE player_cards SET serial = ?, updated_at = ? "
                "WHERE guild_id = ? AND discord_id = ? "
                "AND card_season = ?",
                (serial, db.utcnow_iso(), str(guild_id), discord_id,
                 cards.CARD_SEASON),
            )
            await con.commit()
        except Exception:
            await con.rollback()
            raise


async def main() -> int:
    parser = argparse.ArgumentParser(
        description="Put Alumec first (0001) and HASKE23 second (0002).")
    parser.add_argument("--guild", choices=("alpenglow", "gga"),
                        default="alpenglow")
    parser.add_argument("--apply", action="store_true",
                        help="do it for real (default is a dry run)")
    parser.add_argument("--db", default=None,
                        help="database path (default: config.DB_PATH)")
    parser.add_argument("--haske-username", default=HASKE_USERNAME,
                        help="Golf+ username to treat as second")
    args = parser.parse_args()

    guild_id = (gc.ALPENGLOW_GUILD_ID if args.guild == "alpenglow"
                else gc.GGA_GUILD_ID)
    db_path = args.db or config.DB_PATH
    if not os.path.isabs(db_path):
        db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               db_path)
    await db.init_db(db_path)

    haske_id = await _discord_id_for_username(
        db_path, guild_id, args.haske_username)
    if haske_id is None:
        print(f"REFUSE: no gate profile for {args.haske_username!r} in "
              f"guild {args.guild} — cannot find HASKE23's Discord id.")
        return 2

    alumec = await db.get_player_card(db_path, guild_id, ALUMEC_DISCORD_ID)
    haske = await db.get_player_card(db_path, guild_id, haske_id)
    print(f"Guild {args.guild} ({guild_id}): "
          f"{'APPLYING' if args.apply else 'DRY RUN'}")
    print(f"  Alumec ({ALUMEC_DISCORD_ID}): "
          f"{alumec['serial'] if alumec else 'no card'}")
    print(f"  {args.haske_username} ({haske_id}): "
          f"{haske['serial'] if haske else 'no card'}")

    if haske is None:
        print("REFUSE: HASKE23 has no card — nothing to resequence.")
        return 2
    if (alumec is not None
            and alumec["serial"] == cards.format_serial(cards.CARD_SEASON, 1)
            and haske["serial"] == cards.format_serial(cards.CARD_SEASON, 2)):
        print("Already correct: Alumec 0001, HASKE23 0002. Nothing to do.")
        return 0

    # Step 1: Alumec needs a card before any swap can happen.
    if alumec is None:
        print("  Alumec has no card — would mint him first "
              "(next serial, then swap).")
        if args.apply:
            profiles = await db.list_gate_profiles(db_path, guild_id)
            prof = next((p for p in profiles
                         if str(p["discord_id"]) == ALUMEC_DISCORD_ID), None)
            if prof is None:
                print("REFUSE: Alumec has no gate profile — cannot mint.")
                return 2
            async with aiohttp.ClientSession() as session:
                stats = await golfplus.fetch_pro_stats(
                    session, prof["golf_user_id"])
            if stats is None:
                stats = cards.partial_stats(prof.get("pro_handicap"))
            alumec, _ = await db.mint_player_card(
                db_path, guild_id, ALUMEC_DISCORD_ID,
                prof["golf_username"], stats=stats,
                featured={"course": "The Cliffs", "score": 58,
                          "to_par": -13, "date": "2026-11-14",
                          "label": "Tournament Win"})
            print(f"  Minted Alumec as {alumec['serial']}.")
        else:
            print("  (dry run: not minting)")
            return 0

    # Step 2: the swap only works in the expected state — Alumec 0002,
    # HASKE23 0001. Anything else means a third card is involved.
    first = cards.format_serial(cards.CARD_SEASON, 1)
    second = cards.format_serial(cards.CARD_SEASON, 2)
    if alumec["serial"] != second or haske["serial"] != first:
        print(f"REFUSE: expected Alumec {second} + HASKE23 {first}, "
              f"found Alumec {alumec['serial']} + HASKE23 "
              f"{haske['serial']} — a third card holds one of the "
              f"serials. Sort it out by hand, do not force this.")
        return 2
    holder = await db.get_card_by_serial(db_path, TEMP_SERIAL)
    if holder is not None:
        print(f"REFUSE: temp serial {TEMP_SERIAL} is already held by "
              f"{holder.get('discord_id')} — aborting.")
        return 2

    print(f"  Would swap: HASKE23 {first} -> {TEMP_SERIAL} -> {second}, "
          f"Alumec {second} -> {first}.")
    if not args.apply:
        return 0
    await _set_serial(db_path, guild_id, haske_id, TEMP_SERIAL)
    await _set_serial(db_path, guild_id, ALUMEC_DISCORD_ID, first)
    await _set_serial(db_path, guild_id, haske_id, second)
    alumec = await db.get_player_card(db_path, guild_id, ALUMEC_DISCORD_ID)
    haske = await db.get_player_card(db_path, guild_id, haske_id)
    print(f"  Done: Alumec {alumec['serial']}, "
          f"{args.haske_username} {haske['serial']}.")
    if (alumec["serial"] != first or haske["serial"] != second):
        print("ERROR: verification failed — serials are not as expected.")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
