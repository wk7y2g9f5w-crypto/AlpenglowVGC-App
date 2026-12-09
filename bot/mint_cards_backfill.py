"""Backfill GGA trading cards for members already verified (Cayden,
2026-12-09).

Usage — run in the Render shell, where the LIVE database lives
(DB_PATH=/data/tournament_bot.db there). Do NOT run this against a
local dev DB and expect live cards:
    python3 mint_cards_backfill.py                 # dry run, AlpenglowVGC
    python3 mint_cards_backfill.py --apply         # mint for real
    python3 mint_cards_backfill.py --guild gga    # dry run for GGA instead
    python3 mint_cards_backfill.py --guild gga --apply
    python3 mint_cards_backfill.py --db /data/tournament_bot.db --apply

Dry run is the default: it prints, in mint order, every card that
WOULD be minted (serial, Discord id, Golf+ username, rarity, stats
source) and changes nothing.

Mint order is gate_profiles.first_verified_at ascending (falling back
to verified_at) — serials follow the order members actually verified.
Alumec is expected to be GGA-S1-0001 as the first verifier; if the
dry run shows anyone ahead of him, do NOT force it — the serials
follow the real verification order, and the discrepancy should be
reported to Cayden instead.

What it does per profile:
- Skips anyone who already has a card for the card-season (idempotent:
  rerunning only mints the missing ones).
- Fetches a full Golf+ stats snapshot (best-effort; on failure the
  card mints with the stored Pro handicap only, marked partial).
- Rarity comes from season_points at mint time (see src/cards.py).
- Seeds Alumec's featured round only (Cliffs, Nov 14 2026, 58 / -13,
  Tournament Win — user-stated, not verifiable in Golf+'s API).
  No other player gets a featured round from this script.

SAFETY: refuses to touch any guild other than the one named by
--guild (AlpenglowVGC 1552784688576466994 or GGA 1494041887022121023).
"""
import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import aiohttp  # noqa: E402

from src import cards, db, gate_config as gc, golfplus  # noqa: E402
from src import config  # noqa: E402

ALUMEC_DISCORD_ID = "636300639814549513"
ALUMEC_FEATURED = {
    "course": "The Cliffs",
    "score": 58,
    "to_par": -13,
    "date": "2026-11-14",
    "label": "Tournament Win",
}

GUILDS = {
    "alpenglow": gc.ALPENGLOW_GUILD_ID,
    "gga": gc.GGA_GUILD_ID,
}


async def _plan(db_path, guild_id):
    """(profiles, existing) — profiles in mint order."""
    profiles = await db.list_gate_profiles(db_path, guild_id)
    profiles.sort(key=lambda p: (
        p.get("first_verified_at") or p.get("verified_at") or ""))
    return profiles


async def main() -> int:
    parser = argparse.ArgumentParser(
        description="Backfill trading cards for verified members.")
    parser.add_argument("--guild", choices=sorted(GUILDS),
                        default="alpenglow")
    parser.add_argument("--apply", action="store_true",
                        help="mint for real (default is a dry run)")
    parser.add_argument("--db", default=None,
                        help="database path (default: config.DB_PATH)")
    args = parser.parse_args()

    guild_id = GUILDS[args.guild]
    db_path = args.db or config.DB_PATH
    if not os.path.isabs(db_path):
        db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               db_path)
    await db.init_db(db_path)

    profiles = await _plan(db_path, guild_id)
    print(f"Guild {args.guild} ({guild_id}): {len(profiles)} verified "
          f"profile(s); {'APPLYING' if args.apply else 'DRY RUN'}")
    # Next serial follows the cards that already exist, not the
    # profile index — skipped profiles must not consume a serial.
    next_n = await db.count_player_cards(db_path) + 1
    minted = skipped = 0
    async with aiohttp.ClientSession() as session:
        for p in profiles:
            discord_id = str(p["discord_id"])
            existing = await db.get_player_card(db_path, guild_id,
                                                discord_id)
            if existing is not None:
                print(f"  skip {discord_id} ({p['golf_username']}): "
                      f"already has {existing['serial']}")
                skipped += 1
                continue
            serial = cards.format_serial(cards.CARD_SEASON, next_n)
            next_n += 1
            rarity = await db.compute_card_rarity(db_path, guild_id,
                                                  discord_id)
            featured = (dict(ALUMEC_FEATURED)
                        if discord_id == ALUMEC_DISCORD_ID else None)
            stats = await golfplus.fetch_pro_stats(
                session, p["golf_user_id"])
            source = "golfplus" if stats is not None else (
                "partial (handicap only — Golf+ unreachable)")
            if stats is None:
                stats = cards.partial_stats(p.get("pro_handicap"))
            print(f"  {serial} {discord_id} ({p['golf_username']}): "
                  f"rarity={rarity} stats={source}"
                  + (" featured=Cliffs -13" if featured else ""))
            if args.apply:
                card, created = await db.mint_player_card(
                    db_path, guild_id, discord_id, p["golf_username"],
                    stats=stats, featured=featured)
                if card["serial"] != serial:
                    print(f"    NOTE: minted as {card['serial']} "
                          f"(predicted {serial} — a card was minted "
                          f"concurrently or the order shifted)")
                minted += 1 if created else 0
    print(f"Done: {minted} minted, {skipped} already had cards"
          + (" (dry run — nothing was written)"
             if not args.apply else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
