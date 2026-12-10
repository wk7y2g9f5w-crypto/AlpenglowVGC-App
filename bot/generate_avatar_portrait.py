"""Generate a Josh-style trading-card portrait for one player (Cayden,
2026-12-09).

THE HARD RULE, for every portrait, photo or random: the head is ALWAYS
a dimpled golf-ball head, Josh style (chunky, dimpled, no neck). That
is what makes it a GGA card avatar. No normal human head, ever.
Alumec's v2 portrait already satisfies this and is his avatar — do NOT
regenerate it.

Where the likeness comes from (Cayden, 2026-12-09):
- If the player opted in with a card photo (POST
  /api/players/me/card/photo), the photo is the likeness reference:
  hair, facial hair and expression come from the photo.
- If they opted out, the features are the RANDOM set stored on the
  card at mint time (avatar_features_json) — random, not seeded from
  the Discord id and not from any real trait.
Avatars are NEVER based on the seeded avatar_traits (those are legacy
for faces; the script rejects a traits dict as a feature set).

A portrait is a square head-and-shoulders image bundled with the app
as app/assets/avatars/<discord_id>.webp, and the player's Discord id
is added to AVATAR_PORTRAITS in src/cards.py so the card API
advertises it (the app then shows the portrait instead of the
placeholder).

This script does NOT call an image generator itself — generation
happens in Muse with the reference images. It is a two-step pipeline:

Step 1 — print the exact prompt for a player:
    python3 generate_avatar_portrait.py <discord_id> [--db <path>]

    Reads the player's card from the DB (default: the local bot DB)
    and prints the stored random feature set, or — when a likeness
    reference is on file — exports it in the current directory and
    tells you to attach it as the likeness reference: an uploaded
    photo as <discord_id>-card-photo.<ext>, a Golf+ avatar reference
    (source 'golfplus' — the player's own Golf+ avatar photo,
    pulled from their verified Golf+ account) as
    <discord_id>-golfplus-avatar.<ext>. The prompt to use is printed
    in full, with the two reference images to attach:
      * ~/workspace/goals/gga-team-league-format/files/avatar-head-josh-v2.png
        (the Josh head reference — the head is ALWAYS this)
      * ~/workspace/golf-companion-app/app/assets/avatars/636300639814549513.webp
        (Alumec's v2 portrait — the style/quality anchor)
    With no card in the DB (player not minted yet), it rolls a fresh
    random feature set and prints it — that set must then be stored
    on the card at mint time; do NOT use a fresh roll for a player
    who already has stored features.

Step 2 — place the generated portrait:
    python3 generate_avatar_portrait.py <discord_id> --place <file.webp>

    Validates the file (WebP, square, under 2 MB), copies it to
    app/assets/avatars/<discord_id>.webp, and registers the id in
    AVATAR_PORTRAITS in src/cards.py (mirrored to the
    golf-tournament-bot copy).

Avatar stash (Cayden, 2026-12-09): 45 pre-generated random male
portraits live in
~/workspace/goals/alpenglow-vgc-mobile-companion-app/files/avatar-stash/
(available/ + used/ + registry.json with each avatar's 14-key
feature set; ~half with caps, half without; no long/ponytail hair;
every set differs from every other in 4+ fields). Assign the next
available one to a new member with:
    python3 generate_avatar_portrait.py <discord_id> --assign-stash
    [--db <path>] [--stash-pick stash-07]
That copies the portrait into app/assets/avatars/, registers the
id, moves the stash file to used/, records the player in
registry.json, and — when --db points at a DB holding the card —
writes the stash feature set onto the card's avatar_features_json
so the stored look matches the portrait. With --db it also checks
the stash_avatar_claims table first (refusing an id already claimed
there, e.g. by mint auto-assign) and records the claim, since the
DB — not registry.json — is the live source of truth for who holds
what. With no --db (or no card in it) the assignment still stands;
the portrait is what the app shows. --dry-run prints the pick and
changes nothing.

Rules the prompt enforces (do not soften these):
- Head is ALWAYS a dimpled golf-ball head, Josh style: chunky,
  dimpled, no neck. Never a human head. The hair, eyes, eyebrows,
  ears, nose and facial hair come ONLY from the stored random set
  (or the card photo) — never Josh's own swept-up dark hair, goatee
  or mustache unless the set says so. No two portraits may look like
  the same person (Cayden, 2026-12-09).
- NO number anywhere on the jersey (Cayden, 2026-12-09) — plain
  jersey in the trait colour.
- No text, no letters, no logos anywhere in the image.
- The portrait is for the named player only — never reuse one
  player's portrait for another player.

Test the script without touching the app assets with --assets-dir:
    python3 generate_avatar_portrait.py 636300639814549513 --place \\
        /path/to/portrait.webp --assets-dir /tmp/avatar-test
    (prints the registry edit it WOULD make when --dry-run is also set)
"""
import argparse
import asyncio
import datetime
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src import cards  # noqa: E402  (db is imported lazily in
# _card_source — the --place path never touches the database, so it
# runs with plain python3; step 1 needs the project venv for aiosqlite)

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
APP_ROOT = os.path.join(REPO_ROOT, "..", "app")
DEFAULT_ASSETS_DIR = os.path.normpath(
    os.path.join(APP_ROOT, "assets", "avatars"))
DEFAULT_DB = os.path.join(REPO_ROOT, "tournament_bot.db")
CARDS_PY = os.path.join(REPO_ROOT, "src", "cards.py")
MIRROR_CARDS_PY = os.path.expanduser(
    "~/workspace/golf-tournament-bot/src/cards.py")

JOSH_HEAD_REFERENCE = (
    "~/workspace/goals/gga-team-league-format/files/"
    "avatar-head-josh-v2.png")
STYLE_ANCHOR = (
    "app/assets/avatars/636300639814549513.webp"
    " (Alumec's v2 portrait — Josh, no jersey number)")

MAX_BYTES = 2 * 1024 * 1024
PHOTO_EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
DEFAULT_STASH_DIR = os.path.expanduser(
    "~/workspace/goals/alpenglow-vgc-mobile-companion-app/files/"
    "avatar-stash")


def portrait_prompt(features, has_photo, likeness_kind="photo"):
    """Exact image-generation prompt for one player's portrait.

    ``features`` is the stored random set (or the photo-derived
    likeness, described the same way); ``has_photo`` says a likeness
    reference is attached. ``likeness_kind`` is 'photo' (an uploaded
    card photo) or 'golfplus' (the player's own Golf+ avatar photo) —
    the prompt names the source so the generator reads the right
    likeness. Defaults to 'photo': existing callers are unchanged.
    """
    hair_desc = (
        "bald head, no hair"
        if features["hair"] == "bald"
        else f"{features['hair_colour']} {features['hair']} hair"
    )
    if has_photo and likeness_kind == "golfplus":
        likeness = (
            "Likeness: the attached Golf+ avatar image — use the "
            "avatar's hair, facial hair and expression from the "
            "image as the likeness. (This is the player's own Golf+ "
            "avatar, pulled from their verified Golf+ account.) "
        )
    elif has_photo:
        likeness = (
            "Likeness: the attached card photo — use the person's "
            "hair, facial hair and expression from the photo as the "
            "likeness. "
        )
    else:
        likeness = (
            f"Features (chosen at random at mint time — this is a "
            f"DIFFERENT person from the reference mascot, not a "
            f"copy of him): "
            f"{hair_desc}, "
            f"{features['eyes']} {features['eye_colour']} eyes, "
            f"{features['eyebrows']} eyebrows, {features['ears']} "
            f"ears, {features['nose']} nose, "
            f"{features['facial_hair']}, "
            f"{features['expression']} expression. "
        )
    cap = (
        "No cap — bare head, hair fully visible. "
        if features["cap_style"] == "none"
        else f"Cap: {features['cap_colour']} baseball cap, worn "
        f"{features['cap_style']}. "
    )
    return (
        "Josh-style GGA trading-card portrait, square head-and-shoulders "
        "shot of a MALE golfer. THE HEAD IS ALWAYS A DIMPLED GOLF-BALL HEAD, Josh style: "
        "chunky, dimpled white golf-ball head, no neck. Never a normal "
        "human head. The hair, eyes, eyebrows, ears, nose and facial "
        "hair come ONLY from the features above (or the photo) — do NOT "
        "copy the reference mascot's swept-up dark hair, goatee or "
        "mustache unless the features say so; this portrait must look "
        "like a visibly different person from the reference. "
        f"{likeness}"
        f"{cap}"
        f"Jersey: plain {features['jersey_colour']} jersey with NO "
        f"number, NO text, NO logo. "
        f"Background: {features['background']}. "
        f"Pose: {features['pose']}. "
        "Same painterly stadium-light style and quality as the "
        "reference portrait. No text, no letters, no numbers, no "
        "logos anywhere."
    )


def _registry_edit(path, discord_id):
    """Insert discord_id into the AVATAR_PORTRAITS set in cards.py."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if f'"{discord_id}"' in text:
        return False
    pattern = re.compile(
        r"(AVATAR_PORTRAITS = frozenset\(\{\n(?:.*\n)*?)(\}\)\n)",
        re.MULTILINE)
    match = pattern.search(text)
    if not match:
        raise RuntimeError(f"AVATAR_PORTRAITS set not found in {path}")
    indent = "    "
    insert = f'{indent}"{discord_id}",\n'
    text = text[:match.start(2)] + insert + text[match.start(2):]
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return True


def _validate_portrait(path):
    """A portrait must be a square WebP under 2 MB."""
    from PIL import Image

    size = os.path.getsize(path)
    if size > MAX_BYTES:
        raise ValueError(
            f"{path} is {size} bytes — portraits must be under 2 MB")
    with Image.open(path) as im:
        if im.format != "WEBP":
            raise ValueError(
                f"{path} is {im.format}, not WebP — save it as .webp")
        w, h = im.size
        if abs(w - h) > max(w, h) * 0.05:
            raise ValueError(
                f"{path} is {w}x{h} — portraits must be square")
    return size


async def _card_source(db_path, discord_id):
    """Stored random features + likeness-reference presence for one
    player.

    Returns (features, has_photo, photo_path_or_None, fresh, source).
    ``source`` is 'upload' (a card photo the player took),
    'golfplus' (their Golf+ avatar photo), or None. A missing or
    empty stored set rolls a FRESH random set — callers must not use
    that fresh roll for a player who already has a card (their stored
    set is the truth); it is only for pre-mint players.
    """
    from src import db, gate_config as gc  # lazy: db needs aiosqlite,
    # so step 1 runs under the project venv; --place never imports it

    card = None
    photo = None
    if os.path.exists(db_path):
        try:
            for guild_id in (gc.ALPENGLOW_GUILD_ID, gc.GGA_GUILD_ID):
                card = await db.get_player_card(
                    db_path, guild_id, discord_id)
                if card is not None:
                    photo = await db.get_card_photo(
                        db_path, guild_id, discord_id)
                    break
        except Exception as exc:  # stale dev DB, missing tables, etc.
            print(f"NOTE: could not read card from {db_path} ({exc}) — "
                  f"treating this player as not minted yet.")
            card = None
            photo = None
    features = (card or {}).get("avatar_features") or {}
    fresh = False
    if not features:
        features = cards.random_avatar_features()
        fresh = True
    elif not cards.is_valid_avatar_features(features):
        # Old-version stored set (e.g. the 8-key set from before hair
        # colour / eyes / ears existed): keep the keys it already has
        # and randomly fill only the missing ones — never throw the
        # whole stored look away for a fresh roll.
        features = cards.fill_avatar_features(features)
    photo_path = None
    source = None
    if photo is not None:
        source = photo.get("source") or "upload"
        ext = PHOTO_EXT.get(photo.get("content_type"), "jpg")
        stem = ("golfplus-avatar" if source == "golfplus"
                else "card-photo")
        photo_path = os.path.join(
            os.getcwd(), f"{discord_id}-{stem}.{ext}")
        with open(photo_path, "wb") as f:
            f.write(photo["photo"])
    return features, photo is not None, photo_path, fresh, source


def _load_stash_registry(stash_dir):
    """registry.json: {stash_id: {file, features, status, ...}}."""
    path = os.path.join(stash_dir, "registry.json")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _save_stash_registry(stash_dir, registry):
    path = os.path.join(stash_dir, "registry.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(registry, f, indent=2)


def _pick_stash_avatar(registry, pick=None):
    """First available stash avatar, or the picked one if available."""
    avatars = registry.get("avatars", {})
    if pick:
        entry = avatars.get(pick)
        if entry is None:
            raise ValueError(f"{pick} is not in the stash registry")
        if entry.get("status") != "available":
            raise ValueError(
                f"{pick} is {entry.get('status')}, not available")
        return pick, entry
    for sid in sorted(avatars):
        if avatars[sid].get("status") == "available":
            return sid, avatars[sid]
    raise ValueError("stash is empty — no available avatars left")


async def _write_card_features(db_path, discord_id, features):
    """Write the stash feature set onto the player's card, if it has one.

    Best-effort: returns False (with a printed note) when the DB is
    missing, has no card for this player, or aiosqlite is unavailable.
    The assignment itself never depends on this — the portrait file +
    AVATAR_PORTRAITS registration are what the app shows.
    """
    if not os.path.exists(db_path):
        print(f"NOTE: no DB at {db_path} — card features not updated.")
        return False
    try:
        import aiosqlite
        from src import gate_config as gc
    except Exception as exc:
        print(f"NOTE: could not open DB ({exc}) — card features not "
              f"updated.")
        return False
    try:
        async with aiosqlite.connect(db_path) as conn:
            for guild_id in (gc.ALPENGLOW_GUILD_ID, gc.GGA_GUILD_ID):
                cur = await conn.execute(
                    "UPDATE player_cards SET avatar_features_json = ? "
                    "WHERE guild_id = ? AND discord_id = ?",
                    (json.dumps(features), guild_id, discord_id))
                if cur.rowcount:
                    await conn.commit()
                    print(f"Card features updated to the stash set "
                          f"(guild {guild_id}).")
                    return True
    except Exception as exc:
        print(f"NOTE: could not update card features ({exc}).")
        return False
    print("NOTE: no card for this player in the DB — card features "
          "not updated (portrait assignment still stands).")
    return False


async def _stash_claim_owner(db_path, stash_id):
    """Discord id holding a stash claim in the DB, or None.

    The claims table (db.stash_avatar_claims) is the live source of
    truth — registry.json only knows about manual assignments, so a
    stash id auto-assigned at mint would still read "available"
    there. Returns None when the DB is missing or has no claim.
    """
    if not os.path.exists(db_path):
        return None
    try:
        import aiosqlite
    except Exception as exc:
        print(f"NOTE: could not open DB ({exc}) — stash claim not "
              f"checked.")
        return None
    try:
        async with aiosqlite.connect(db_path) as conn:
            cur = await conn.execute(
                "SELECT discord_id FROM stash_avatar_claims "
                "WHERE stash_id = ?", (stash_id,))
            row = await cur.fetchone()
            return row[0] if row else None
    except Exception as exc:
        print(f"NOTE: could not check stash claim ({exc}).")
        return None


async def _record_stash_claim(db_path, discord_id, stash_id):
    """Record a manual stash assignment in the DB claims table.

    Best-effort (same pattern as _write_card_features): the guild is
    the one holding the player's card, Alpenglow first; with no card
    in either guild the claim is recorded guild-less. Returns True
    when recorded.
    """
    if not os.path.exists(db_path):
        print(f"NOTE: no DB at {db_path} — stash claim not recorded.")
        return False
    try:
        import aiosqlite
        from src import gate_config as gc
    except Exception as exc:
        print(f"NOTE: could not open DB ({exc}) — stash claim not "
              f"recorded.")
        return False
    try:
        async with aiosqlite.connect(db_path) as conn:
            guild_id = None
            for gid in (gc.ALPENGLOW_GUILD_ID, gc.GGA_GUILD_ID):
                cur = await conn.execute(
                    "SELECT 1 FROM player_cards WHERE guild_id = ? "
                    "AND discord_id = ?", (gid, discord_id))
                if await cur.fetchone():
                    guild_id = gid
                    break
            await conn.execute(
                "INSERT INTO stash_avatar_claims"
                " (stash_id, guild_id, discord_id, claimed_at)"
                " VALUES (?,?,?,?)",
                (stash_id, guild_id, discord_id,
                 datetime.datetime.now(datetime.timezone.utc).isoformat()))
            await conn.commit()
            print(f"Stash claim recorded in the DB (guild {guild_id}).")
            return True
    except Exception as exc:
        print(f"NOTE: could not record stash claim ({exc}).")
        return False


async def _pick_first_free_stash(registry, db_path, discord_id):
    """First stash id available in the registry AND unclaimed in the
    DB (auto-assign at mint never touches registry.json, so a
    registry-'available' id may already belong to someone)."""
    avatars = registry.get("avatars", {})
    for sid in sorted(avatars):
        if avatars[sid].get("status") != "available":
            continue
        owner = await _stash_claim_owner(db_path, sid)
        if owner is None or owner == discord_id:
            return sid, avatars[sid]
    raise ValueError("stash is empty — no available avatars left")


def _assign_stash(discord_id, args):
    """Assign the next available stash avatar to a player.

    Copies the portrait into app assets, registers the id, moves the
    stash file to used/, and records the player in registry.json.
    Returns 0 on success, 2 when there is nothing to assign.
    """
    try:
        registry = _load_stash_registry(args.stash_dir)
    except (OSError, ValueError) as exc:
        print(f"Cannot assign a stash avatar: {exc}")
        return 2
    if args.stash_pick:
        try:
            sid, entry = _pick_stash_avatar(registry, args.stash_pick)
        except (OSError, ValueError) as exc:
            print(f"Cannot assign a stash avatar: {exc}")
            return 2
        # The DB claims table is the live source of truth (stash ids
        # are also auto-assigned at mint, which never touches
        # registry.json): refuse an id the DB holds for someone else.
        if os.path.exists(args.db):
            owner = asyncio.run(_stash_claim_owner(args.db, sid))
            if owner is not None and owner != discord_id:
                print(f"Cannot assign a stash avatar: {sid} is already "
                      f"claimed in the DB by {owner} — pick another one.")
                return 2
    else:
        try:
            sid, entry = asyncio.run(_pick_first_free_stash(
                registry, args.db, discord_id))
        except ValueError as exc:
            print(f"Cannot assign a stash avatar: {exc}")
            return 2
    src = os.path.join(args.stash_dir, "available", entry["file"])
    size = _validate_portrait(src)
    dest = os.path.join(args.assets_dir, f"{discord_id}.webp")
    if args.dry_run:
        print(f"DRY RUN: would assign {sid} ({entry['file']}, "
              f"{size} bytes, features {entry['features']}) to "
              f"{discord_id} — copy to {dest}, register in "
              f"AVATAR_PORTRAITS, move to used/.")
        return 0
    os.makedirs(args.assets_dir, exist_ok=True)
    shutil.copyfile(src, dest)
    print(f"\nAssigned {sid} to {discord_id}: {dest} ({size} bytes)")
    changed = _registry_edit(args.cards_py, discord_id)
    print(f"Registered in AVATAR_PORTRAITS: "
          f"{'added' if changed else 'already present'}")
    if os.path.exists(args.mirror_cards_py):
        shutil.copyfile(args.cards_py, args.mirror_cards_py)
        print("Mirrored cards.py to golf-tournament-bot (byte-identical).")
    os.makedirs(os.path.join(args.stash_dir, "used"), exist_ok=True)
    shutil.move(src, os.path.join(args.stash_dir, "used", entry["file"]))
    entry["status"] = "used"
    entry["used_by_discord_id"] = discord_id
    entry["used_at"] = (datetime.datetime.now(datetime.timezone.utc)
                        .isoformat())
    _save_stash_registry(args.stash_dir, registry)
    print(f"Moved {entry['file']} to used/; registry updated.")
    asyncio.run(_write_card_features(
        args.db, discord_id, entry["features"]))
    asyncio.run(_record_stash_claim(args.db, discord_id, sid))
    print("Next: flutter analyze + flutter test, then push.")
    return 0


def main():
    parser = argparse.ArgumentParser(
        description="Print the portrait prompt for a player, or place "
                    "a generated portrait into the app assets.")
    parser.add_argument("discord_id", help="player's Discord id")
    parser.add_argument("--username", default="",
                        help="Golf+ username (for the prompt only)")
    parser.add_argument("--db", default=DEFAULT_DB,
                        help="bot DB to read the card from")
    parser.add_argument("--place", metavar="FILE.webp",
                        help="generated portrait to place + register")
    parser.add_argument("--assign-stash", action="store_true",
                        help="assign the next available stash avatar")
    parser.add_argument("--stash-pick", metavar="STASH-ID",
                        help="assign a specific available stash avatar")
    parser.add_argument("--stash-dir", default=DEFAULT_STASH_DIR,
                        help="stash dir (override for testing)")
    parser.add_argument("--cards-py", default=CARDS_PY,
                        help="cards.py to register in (override for "
                             "testing)")
    parser.add_argument("--mirror-cards-py", default=MIRROR_CARDS_PY,
                        help="golf-tournament-bot cards.py mirror")
    parser.add_argument("--assets-dir", default=DEFAULT_ASSETS_DIR,
                        help="avatars dir (override for testing)")
    parser.add_argument("--dry-run", action="store_true",
                        help="with --place/--assign-stash: validate "
                             "only, change nothing")
    args = parser.parse_args()

    did = str(args.discord_id).strip()
    print(f"Player: {did} {args.username or ''}".rstrip())

    if args.assign_stash:
        return _assign_stash(did, args)

    if not args.place:
        features, has_photo, photo_path, fresh, source = asyncio.run(
            _card_source(args.db, did))
        if has_photo:
            print(f"Likeness reference on file: "
                  f"{'Golf+ avatar' if source == 'golfplus' else 'card photo'}")
        else:
            print("Likeness reference on file: no")
        if photo_path:
            print(f"Likeness reference exported to: {photo_path} "
                  f"(attach it to the generation call)")
        if fresh:
            print("WARNING: no valid stored feature set on the card — "
                  "this is a FRESH random roll. Use it only for a "
                  "player who has not minted yet; a minted player's "
                  "stored set is the truth, never re-roll it.")
        else:
            print(f"Stored random features: {features}")
        print(f"Reference head: {JOSH_HEAD_REFERENCE}")
        print(f"Style anchor: {STYLE_ANCHOR}")
        print()
        ref_note = (" + the Golf+ avatar image" if source == "golfplus"
                    else " + the card photo" if has_photo else "")
        print("Prompt (attach the Josh head reference + style anchor"
              + ref_note + "):")
        print(portrait_prompt(features, has_photo,
                              likeness_kind=source or "photo"))
        print()
        print("Step 2, once the portrait is generated:")
        print(f"  python3 generate_avatar_portrait.py {did} "
              f"--place <file.webp>")
        return 0

    size = _validate_portrait(args.place)
    dest = os.path.join(args.assets_dir, f"{did}.webp")
    if args.dry_run:
        print(f"DRY RUN: {args.place} is a valid portrait "
              f"({size} bytes) — would copy to {dest} and register "
              f"{did} in AVATAR_PORTRAITS.")
        return 0
    os.makedirs(args.assets_dir, exist_ok=True)
    shutil.copyfile(args.place, dest)
    print(f"\nPlaced: {dest} ({size} bytes)")
    changed = _registry_edit(args.cards_py, did)
    print(f"Registered in src/cards.py AVATAR_PORTRAITS: "
          f"{'added' if changed else 'already present'}")
    if os.path.exists(args.mirror_cards_py):
        shutil.copyfile(args.cards_py, args.mirror_cards_py)
        print("Mirrored cards.py to golf-tournament-bot (byte-identical).")
    else:
        print("NOTE: golf-tournament-bot mirror not found — copy "
              "bot/src/cards.py over by hand and cmp it.")
    print("Next: flutter analyze + flutter test, then push.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
