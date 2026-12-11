"""GGA trading-card minting — pure logic shared by the bot and the API.

Cayden's rulings (2026-12-09, see the spec in
~/workspace/goals/alpenglow-vgc-mobile-companion-app/files/gga-trading-cards-spec.md):

- One card per player per card-season (card-season "S1" is a trading-card
  season, NOT an Alpenglow season id). Serials are sequential,
  ``GGA-S1-0001``, ``GGA-S1-0002``, ... in verification order. Edition is
  ``1/1``. In-app only — no blockchain, no wallet, no crypto.
- Rarity comes from tournament wins / finishes, never from handicap and
  never random: Common (no top-10) / Uncommon (Top 10) / Rare (tournament
  win, or 5+ top-10 finishes in one season) / Epic (Major win, or 2+ wins
  in a season) / Legendary (Season Champion). Major-win Epic is deferred
  — tournaments carry no major flag yet — so Epic here is 2+ wins in
  one season only. The 5+ top-10s path is season-scoped, parallel to
  Epic's "in a season" (Cayden, 2026-12-09: "5+ top tens become a
  Rare card"); if he later means career-total, the count becomes
  cumulative. That is the BASE rarity. What the card SHOWS is the
  BLEND (Cayden, 2026-12-10 23:49 MST): displayed rarity = base
  rarity + foil tier, capped at Mythic (a new display-only top rung
  above Legendary). The
  base still drives ladder upgrades and the foil-odds lookup; only
  the display blends. See blended_rarity().
- Stats come from Golf+'s round-stats endpoint and are frozen for the
  card season at mint (Cayden, 2026-12-11): re-pulls, Cayden regens and
  ladder moves change base rarity / foil / assigned artwork only, never
  a complete snapshot; only a partial/faulty snapshot may be repaired,
  and it locks once complete. Rounds played / holes / shots are
  deliberately NOT on the card (Cayden, 2026-12-09).
- The Vault collection is 118 combinations per player/card season
  (Cayden, 2026-12-11): obtainable base rarity x foil tier x artwork
  assigned when the state is obtained. Stats, pack, badge alone and
  portrait uniqueness never create a combination. See
  all_card_combinations().
- Foil tiers (Cayden, 2026-12-10 14:41 MST — supersedes the
  single boolean foil): 0 = no foil, 1 = neutral glossy shine
  (no rainbow), 2 = the same glossy foil plus a white
  golf-ball/dimpled border (headshot, no full art), 3 = full art
  with rainbow foil, 4 = full art with full textures, a gold
  dimpled border and purple-and-gold foil (visuals
  Cayden, 2026-12-11). Each tier is rolled independently
  from highest to lowest, the card gets the highest tier it hits
  (Epic is guaranteed at least T1, Legendary at least T2). It
  never changes stats or serial, and it is re-determined whenever
  rarity is (ladder upgrade, regen, re-pull).
- Avatar traits are deterministic data only (no image generation here):
  the same Discord id always yields the same traits.

This module is pure (stdlib only, no DB, no HTTP) so both the bot
(``src/cards.py``) and the API (which imports ``src`` from the bot dir)
can use it. Keep the copy in ~/workspace/golf-tournament-bot/src/cards.py
byte-identical — the API test suite imports ``src`` from there, exactly
like db.py (see ~/AGENTS.md).
"""
import hashlib
import random
import re
from datetime import datetime, timezone

CARD_SEASON = "S1"

RARITIES = ("common", "uncommon", "rare", "epic", "legendary", "mythic")
# The results ladder (no Mythic): the BASE rarity a card is stored
# with. Mythic is display-only — a base can never be Mythic; it is
# reached only when the foil bump carries the display to the cap.
BASE_RARITIES = ("common", "uncommon", "rare", "epic", "legendary")
RARITY_LABELS = {
    "common": "Common",
    "uncommon": "Uncommon",
    "rare": "Rare",
    "epic": "Epic",
    "legendary": "Legendary",
    "mythic": "Mythic",
}


def blended_rarity(base_rarity, foil_tier) -> str:
    """Displayed rarity for a card (Cayden, 2026-12-10 23:49 MST):
    base rarity + foil tier, capped at Mythic.

    The foil tier IS a rarity bump: Tier 1 lifts one rung, Tier 2
    two, Tier 3 three, Tier 4 four. Common + T4 lands on
    Legendary; Rare + T3 lands on Mythic; Epic (always at least
    T1) always shows at least Legendary; Legendary (always at
    least T2) always shows Mythic. No foil (tier 0) shows the base
    unchanged. An unknown base falls back to Common; a Mythic base
    (which the stored base can never be) stays Mythic."""
    base = (base_rarity or "common").lower()
    if base == "mythic":
        return "mythic"
    if base not in BASE_RARITIES:
        base = "common"
    try:
        bump = int(foil_tier or 0)
    except (TypeError, ValueError):
        bump = 0
    if bump <= 0:
        return base
    idx = min(len(RARITIES) - 1, BASE_RARITIES.index(base) + bump)
    return RARITIES[idx]

# Seeded avatar traits (Josh golf-ball-head style). Cap/jersey colours
# start with the GGA team colours; the full combination + serial is what
# makes a card unique — traits alone are not guaranteed unique.
CAP_COLOURS = ("navy", "black", "teal", "green", "red", "white",
               "royal", "gold")
CAP_STYLES = ("backwards", "forwards", "none")
JERSEY_COLOURS = ("black", "navy", "teal", "green", "red", "white",
                  "royal", "grey")
FACIAL_HAIR = ("goatee", "mustache", "full beard", "clean shaven")
EXPRESSIONS = ("smile", "grin", "focused", "wink")
BACKGROUNDS = ("stadium lights", "golf course", "night sky", "sunset",
               "clubhouse")
POSES = ("club over shoulder", "club in hand", "arms crossed",
         "pointing")

YARDS_PER_METRE = 1.09361


def format_serial(card_season: str, n: int) -> str:
    """Serial for the n-th card of a card-season: GGA-S1-0001."""
    return f"GGA-{card_season}-{int(n):04d}"


def display_handicap(api_value) -> str:
    """Golf+ API value -> the number members see: -4.687 -> "+4.687".

    The API negates plus-handicaps; same convention as
    golfplus.display_handicap.
    """
    if api_value is None:
        return "—"
    try:
        value = float(api_value)
    except (TypeError, ValueError):
        return "—"
    shown = -value if value < 0 else value
    text = f"{shown:g}"
    return f"+{text}" if value < 0 else text


def _title(s) -> str | None:
    """Golf+ course slug -> display name: "wolf creek" -> "Wolf Creek"."""
    if not s:
        return None
    return " ".join(w[:1].upper() + w[1:] for w in str(s).split())


def _metres_to_yards(metres) -> float | None:
    """Golf+ stores distances in metres and displays yards.

    Golf+ rounds the metres to one decimal first (465.75 m displays as
    465.8 m / 509.4 YDS), so the conversion does the same — converting
    the raw 465.750488 m directly would give 509.3 YDS, not the 509.4
    the stats page shows.
    """
    if metres is None:
        return None
    try:
        return round(round(float(metres), 1) * YARDS_PER_METRE, 1)
    except (TypeError, ValueError):
        return None


def _num(payload: dict, key):
    try:
        value = payload.get(key)
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _int(payload: dict, key) -> int:
    try:
        return int(payload.get(key) or 0)
    except (TypeError, ValueError):
        return 0


def parse_pro_stats(payload) -> dict | None:
    """Map a round-stats-with-ranks payload to the card stats snapshot.

    Returns None when the payload is not a usable stats dict. Only the
    fields the card shows are kept — rounds played, holes played and
    shots hit are deliberately dropped (Cayden, 2026-12-09).
    """
    if not isinstance(payload, dict):
        return None
    handicap = _num(payload, "handicap")
    fairways_hit = _num(payload, "numFairwaysHit")
    fairways_played = _num(payload, "numHolesWithFairwaysPlayed")
    greens = _num(payload, "numGreensInRegulation")
    holes = _num(payload, "numHolesPlayed")
    stats = {
        "pro_handicap": handicap,
        "pro_handicap_display": display_handicap(handicap),
        "strokes_gained": _round2(_num(payload, "strokesGained")),
        "strokes_gained_tee": _round2(
            _num(payload, "strokesGainedOffTheTee")),
        "strokes_gained_approach": _round2(
            _num(payload, "strokesGainedApproachTheGreen")),
        "strokes_gained_greenside": _round2(
            _num(payload, "strokesGainedAroundTheGreen")),
        "strokes_gained_putting": _round2(
            _num(payload, "strokesGainedPutting")),
        "strokes_gained_rank": payload.get("strokesGainedRanking"),
        "best_round": _best_round(payload),
        "longest_drive": _longest(payload, "Drive"),
        "longest_hole_out": _longest(payload, "HoleOut"),
        "fairways_hit_pct": _pct(fairways_hit, fairways_played),
        "greens_in_reg_pct": _pct(greens, holes),
        "birdies": _int(payload, "numBirdies"),
        "eagles": _int(payload, "numEagles"),
        "albatrosses": _int(payload, "numAlbatrosses"),
        "condors": _int(payload, "numCondors"),
        "hole_in_ones": _int(payload, "numHoleInOnes"),
        "stats_as_of": datetime.now(timezone.utc).date().isoformat(),
        "partial": False,
    }
    return stats


def _round2(value):
    return None if value is None else round(value, 2)


def _pct(num, den):
    if not num or not den:
        return None
    return round(100 * num / den, 1)


def _best_round(payload: dict):
    score = payload.get("bestRoundScore")
    if score is None:
        return None
    try:
        return {"score": int(score),
                "course": _title(payload.get("bestRoundCourse"))}
    except (TypeError, ValueError):
        return None


def _longest(payload: dict, kind: str):
    metres = _num(payload, f"longest{kind}Distance")
    if metres is None:
        return None
    hole = payload.get(f"longest{kind}Hole")
    try:
        hole = int(hole) if hole is not None else None
    except (TypeError, ValueError):
        hole = None
    return {"yards": _metres_to_yards(metres),
            "course": _title(payload.get(f"longest{kind}Course")),
            "hole": hole}


def partial_stats(pro_handicap) -> dict:
    """Stats snapshot when Golf+ is unreachable at mint time.

    The card still mints — verification must never fail because of a
    card — carrying only the handicap already on the gate profile.
    A later full fetch fills it in (db.fill_card_stats only fills
    partial snapshots; a full snapshot never changes).
    """
    return {
        "pro_handicap": (None if pro_handicap is None
                         else float(pro_handicap)),
        "pro_handicap_display": display_handicap(pro_handicap),
        "stats_as_of": None,
        "partial": True,
    }


def is_partial(stats) -> bool:
    """True when a stored stats snapshot still needs a full Golf+ fetch."""
    return not isinstance(stats, dict) or bool(stats.get("partial"))


def avatar_traits(discord_id) -> dict:
    """Deterministic avatar traits, seeded by Discord id.

    LEGACY for faces (Cayden, 2026-12-09): the seeded traits are OUT
    as the source of facial features — avatars are NOT based on real
    player traits, and the face is never derived from the Discord id.
    Kept only for backward compatibility (older minted cards carry
    these in avatar_traits_json, and existing tests assert them).
    The face now comes from random_avatar_features() at mint time,
    or from the player's card photo when they opt in.
    """
    seed = int.from_bytes(
        hashlib.sha256(str(discord_id).encode("utf-8")).digest()[:8],
        "big")
    rng = random.Random(seed)
    return {
        "cap_colour": rng.choice(CAP_COLOURS),
        "cap_style": rng.choice(CAP_STYLES),
        "jersey_colour": rng.choice(JERSEY_COLOURS),
        "facial_hair": rng.choice(FACIAL_HAIR),
        "expression": rng.choice(EXPRESSIONS),
        "background": rng.choice(BACKGROUNDS),
        "pose": rng.choice(POSES),
    }


# Random facial-feature pools for card portraits (Cayden, 2026-12-09).
# When a player opts OUT of a card photo, the portrait's features are
# chosen AT RANDOM at mint time and stored on the card — random, not
# seeded from the Discord id and not from any real trait. The head is
# ALWAYS a dimpled golf-ball head, Josh style, whatever the features
# are (see generate_avatar_portrait.py — that rule is never optional).
# Every visible feature is randomized — hair style AND colour, eyes,
# eyebrows, ears, nose, facial hair — so no two portraits come out
# looking like the same person (Cayden, 2026-12-09: HASKE23's first
# portrait was "way too close to Josh"). Nothing here may default to
# Josh's own face: the prompt must read every feature from the set.
HAIR_STYLES = ("swept up", "side part", "curly", "flat", "spiky",
               "bald", "buzz cut", "afro", "mohawk")
HAIR_COLOURS = ("black", "dark brown", "brown", "blond", "ginger",
                "red", "grey", "white")
EYE_COLOURS = ("brown", "blue", "green", "hazel", "grey")
EYE_SHAPES = ("round", "wide", "narrow")
EYEBROWS = ("thick", "thin", "arched", "straight", "bushy")
EARS = ("small", "sticking out", "covered by hair")
NOSES = ("small", "round", "pointed")


def random_avatar_features() -> dict:
    """Random portrait features for one card, chosen at mint time.

    Uses SystemRandom (OS entropy) — deliberately NOT seeded from
    anything about the player. The returned set is stored on the card
    (avatar_features_json) and never re-rolled on later views.
    """
    rng = random.SystemRandom()
    return {
        "hair": rng.choice(HAIR_STYLES),
        "hair_colour": rng.choice(HAIR_COLOURS),
        "eyes": rng.choice(EYE_SHAPES),
        "eye_colour": rng.choice(EYE_COLOURS),
        "eyebrows": rng.choice(EYEBROWS),
        "ears": rng.choice(EARS),
        "nose": rng.choice(NOSES),
        "cap_colour": rng.choice(CAP_COLOURS),
        "cap_style": rng.choice(CAP_STYLES),
        "jersey_colour": rng.choice(JERSEY_COLOURS),
        "facial_hair": rng.choice(FACIAL_HAIR),
        "expression": rng.choice(EXPRESSIONS),
        "background": rng.choice(BACKGROUNDS),
        "pose": rng.choice(POSES),
    }


def _avatar_feature_pools() -> dict:
    return {
        "hair": HAIR_STYLES,
        "hair_colour": HAIR_COLOURS,
        "eyes": EYE_SHAPES,
        "eye_colour": EYE_COLOURS,
        "eyebrows": EYEBROWS,
        "ears": EARS,
        "nose": NOSES,
        "cap_colour": CAP_COLOURS,
        "cap_style": CAP_STYLES,
        "jersey_colour": JERSEY_COLOURS,
        "facial_hair": FACIAL_HAIR,
        "expression": EXPRESSIONS,
        "background": BACKGROUNDS,
        "pose": POSES,
    }


def fill_avatar_features(features) -> dict:
    """Upgrade a stored feature set to the current keys.

    Cards minted before hair colour / eyes / eyebrows / ears / nose
    existed carry the old 8-key set. Keep every key they already have
    (their portrait must stay consistent with what was rolled at mint
    — e.g. a blue cap stays blue) and randomly fill only the missing
    or invalid keys. The result always passes
    is_valid_avatar_features(). A fresh full roll is only for players
    with no stored set at all.
    """
    pools = _avatar_feature_pools()
    rng = random.SystemRandom()
    stored = features if isinstance(features, dict) else {}
    return {
        k: stored[k] if stored.get(k) in pool else rng.choice(pool)
        for k, pool in pools.items()
    }


def is_valid_avatar_features(features) -> bool:
    """True when a feature set has exactly the known keys, each value
    in its pool. Used by the portrait-generation script to reject a
    hand-edited or stale set before it reaches the prompt."""
    if not isinstance(features, dict):
        return False
    pools = _avatar_feature_pools()
    return set(features) == set(pools) and all(
        features[k] in pools[k] for k in pools)


# Generated portrait registry (Cayden, 2026-12-09): a portrait is a
# Josh-style AI-generated image, bundled with the app as
# app/assets/avatars/<discord_id>.webp (same pattern as the per-course
# art in app/assets/courses/). Generated portraits are the quality bar
# for every avatar in the app; the trait-drawn placeholder is only a
# fallback for players without a portrait yet. When a new portrait is
# made (see bot/generate_avatar_portrait.py), add the Discord id here
# AND drop the .webp into app/assets/avatars/ — the API then advertises
# it on the card JSON and the app shows it instead of the placeholder.
# Josh himself used to be placed here for Alumec
# (636300639814549513, v2 portrait, no jersey number) — Cayden
# un-placed him 2026-12-10: Josh is a GGA mascot, not a personal card
# avatar, so Alumec's card is free to regenerate its image. Josh's
# portrait is saved in the goal files under
# fantasy-players/josh.webp for future use.
AVATAR_PORTRAITS = frozenset({
    # Empty — no placed portraits right now.
})

# Cayden-only full card regeneration (Cayden, 2026-12-10): a minted
# card is LOCKED (stats + rarity frozen), except the portrait (own
# rules) and the faulty-snapshot heal — so the deliberate re-roll,
# a base rarity / foil / artwork re-roll, belongs to Cayden alone.
# First regen each card season is free; additional ones cost
# CARD_REGEN_COST_CREDITS each, no cap (2026-12-10 13:15 MST).
# Only Alumec (636300639814549513) may call
# POST /api/players/{discord_id}/card/regenerate; everyone else,
# crew included, gets 403. No live guild-owner lookup — this is his
# server and the rule names him.
CARD_REGEN_OWNER_ID = "636300639814549513"

# Cost of a Cayden-only full card regeneration, in Wallet credits
# (Cayden, 2026-12-10 12:07 MST; free/paid rule 2026-12-10 13:15
# MST): the FIRST regeneration in a card season is free (included),
# and each ADDITIONAL regeneration in the same season costs this
# amount — 0 for now, updatable later by changing this one
# constant. There is NO cap on how many paid regenerations. The
# cost is server-driven (the card JSON carries
# regen_cost_credits, so the app never hard-codes it). Charged from
# the CALLER's Wallet balance (Cayden's), only on a successful
# regeneration. A 0-credit charge is still recorded in wallet_ledger
# (type 'card_regen') so the cost is visible in history and the path
# is testable. An insufficient balance returns 402
# insufficient_credits (only matters once the cost is raised, and
# only on a paid regen — the free one never needs a balance); the
# partial-repair Golf+ 503 path charges nothing and consumes no
# regeneration (a complete card is never fetched at all).
CARD_REGEN_COST_CREDITS = 0

# Cost of one player card re-pull (Cayden, 2026-12-10 10:19 MST):
# a player re-pulls their OWN card from Profile using Wallet
# earnings — FREE for now (0), set later by changing this one
# constant, exactly like CARD_REGEN_COST_CREDITS. 1 free re-roll
# per tournament, no stacking (2026-12-10 10:39 MST); extra
# re-rolls cost this amount each. Charged on success only; a
# 0-credit row is still recorded in wallet_ledger (type
# 'card_repull') so the cost is visible in history and the path
# is testable. This is a DIFFERENT cost from the Cayden-only
# regen — different endpoint, different constant, different
# ledger type. The card JSON carries repull_cost_credits so the
# app shows the price without hard-coding it.
CARD_REPULL_COST_CREDITS = 0

# Foil portrait bonus (Cayden, 2026-12-10 10:19 MST): when a foil
# is pulled on a re-pull, an additional 1-in-5 chance the portrait
# regenerates with the avatar on a green at a championship venue,
# crowds cheering in the grandstands. The scene is picked at
# random from a few championship settings. This is a BONUS
# regeneration: it does not consume the player's portrait budget
# and is not gated by the 3-week / 8-month portrait eligibility
# rules. Placed portraits never generate — a placed player skips
# the bonus. A player with no likeness or stored features to
# generate from skips silently (never fails the re-pull).
FOIL_PORTRAIT_BONUS_CHANCE = 5

# Championship-venue scenes for the foil portrait bonus — one is
# picked at random per bonus generation (Cayden, 2026-12-10
# 10:19 MST). The avatar stands on the green at the venue, crowds
# cheering in the grandstands.
CHAMPIONSHIP_VENUE_SCENES = (
    "Augusta National",
    "Pebble Beach",
    "St Andrews",
    "Pinehurst No. 2",
)


def roll_foil_portrait_bonus(rng=None) -> bool:
    """The 1-in-5 foil portrait bonus roll (Cayden, 2026-12-10).

    True when a foil pull also wins a bonus portrait regeneration
    — the avatar on a green at a championship venue. ``rng`` is
    injectable (a random.Random, or a fake with randrange) so tests
    can force the roll without statistics; it defaults to the
    ``random`` module, like roll_foil_tier."""
    r = rng if rng is not None else random
    return r.randrange(FOIL_PORTRAIT_BONUS_CHANCE) == 0


def pick_championship_scene(rng=None) -> str:
    """One championship-venue scene at random, for the foil
    portrait bonus. ``rng`` is injectable so tests can force the
    pick; it defaults to the ``random`` module."""
    r = rng if rng is not None else random
    return r.choice(CHAMPIONSHIP_VENUE_SCENES)


def avatar_asset_path(discord_id) -> str | None:
    """Bundled portrait asset for a player, or None when they have
    no generated portrait yet (the app falls back to the placeholder).

    The path is relative to the Flutter app's asset root, matching
    the `assets/avatars/` entry in app/pubspec.yaml.
    """
    did = str(discord_id or "").strip()
    if did in AVATAR_PORTRAITS:
        return f"assets/avatars/{did}.webp"
    return None


# Pre-generated stash avatars (Cayden, 2026-12-09): 45 random male
# golf-ball-head portraits, auto-assigned at mint so every player
# gets a portrait without waiting for generation. The stash pool
# lives in the goal files (avatar-stash/available + registry.json);
# the repo carries copies under app/assets/avatars/stash/, which
# must be re-copied if a stash file is ever regenerated. Claims are
# recorded in db.stash_avatar_claims — the DB is the live source of
# truth for who holds what; registry.json is the generation record.
# Precedence on the card: placed portrait (AVATAR_PORTRAITS) >
# server-generated portrait (db.generated_portraits, served at
# generated_portrait_url) > stash avatar > trait-drawn placeholder.
# A generated portrait never replaces a placed portrait — generation
# is skipped entirely for players who already have one.
STASH_AVATAR_IDS = tuple(f"stash-{i:02d}" for i in range(1, 46))
STASH_AVATAR_DIR = "assets/avatars/stash"


def generated_portrait_url(discord_id) -> str:
    """API route serving one player's server-generated portrait.

    The portrait is stored server-side (db.generated_portraits) and
    served authenticated — same visibility as the card front. Only
    returned on the card JSON when a generated portrait is ready.
    """
    return f"/api/players/{str(discord_id).strip()}/card/portrait"


def vault_portrait_url(discord_id, vault_id) -> str:
    """API route serving one Vault entry's FROZEN portrait bytes
    (Cayden, 2026-12-11). Only returned on a Vault card JSON when
    that entry actually froze portrait bytes; the route itself
    serves the owner any of their entries and everyone else only
    the entry currently selected for display."""
    return (f"/api/players/{str(discord_id).strip()}/card/vault/"
            f"{int(vault_id)}/portrait")


def portrait_prompt(features, has_photo, likeness_kind="photo",
                    foil_tier=0, championship_scene=None,
                    full_art_scene=None):
    """Exact image-generation prompt for one player's portrait.

    Moved here from bot/generate_avatar_portrait.py (2026-12-09, server
    portrait automation) so the bot script and the API's background
    generator use the same prompt builder — one prompt, one place.

    ``features`` is the stored random set (or the photo-derived
    likeness, described the same way); ``has_photo`` says a likeness
    reference is attached. ``likeness_kind`` is 'photo' (an uploaded
    card photo) or 'golfplus' (the player's own Golf+ avatar photo) —
    the prompt names the source so the generator reads the right
    likeness. Defaults to 'photo': existing callers are unchanged.

    ``foil_tier`` is the card's foil tier (0-4, Cayden 2026-12-10
    14:41 MST). Only Tier 3+ is FULL ART (Cayden, 2026-12-11):
    the portrait becomes a full-body image of the avatar standing
    on a course scene (one of mountain ranges / forest trees /
    flat horizons, assigned at pull time and passed in as
    ``full_art_scene`` -- never re-rolled here for an assigned
    state) instead of
    the head-and-shoulders shot. Tier 4 adds FULL TEXTURES
    throughout the image. Tiers 1-2 keep the headshot portrait.

    ``championship_scene`` is the foil portrait bonus (Cayden
    2026-12-10 10:19 MST): when set, the portrait is a full-body
    image of the avatar standing on the green at that championship
    venue, crowds cheering in the grandstands — it overrides the
    Tier 3+ course scene, and applies even at Tier 1 (a Tier 1
    bonus portrait is still a full-body championship scene).

    Rules the prompt enforces (do not soften these): the head is
    ALWAYS a dimpled golf-ball head in its natural ball style — never
    a human head;
    the hair, eyes, eyebrows, ears, nose and facial hair come ONLY
    from the stored random set (or the card photo) — never Josh's own
    swept-up dark hair, goatee or mustache unless the set says so;
    NO number / text / logo on the jersey.

    NO-SKIN RULE (Cayden, 2026-12-09 -- Baron GGA-S1-0003 and
    Goodknight GGA-S1-0004: the first live photo portraits pasted
    the photo's human face -- skin tone, nose, lips, beard -- onto
    the ball): the ENTIRE head, face included, is white dimpled
    golf-ball surface. There is NO skin, NO flesh tone, NO realistic
    human skin anywhere on the head or face. The eyes, nose, lips
    and ears are part of the golf ball itself, formed from the same
    white dimpled material as the rest of the head -- keep the
    person's key identifying features (face shape, eye shape, nose
    shape, smile) but render them entirely in golf-ball white.
    Do NOT overlay the photo's face onto the ball. Do NOT copy the
    photo's skin. Morph the head into a golf ball. Hands are fine --
    no ban on hands, arms or the pose below the head.

    COLOURED-HAIR + CARTOON RULE (Cayden, 2026-12-10 -- BDOG420.2022
    GGA-S1-0005: the no-skin fix overcorrected and made hair/beard
    ball-white, so portraits came out monochrome like a marble
    statue): the HAIR, EYEBROWS, BEARD and MUSTACHE are HAIR, not
    ball -- render them as bold cartoon hair in their feature colour
    (ginger, dark brown, blond, grey, black, red -- exactly the
    colour the features say), clearly coloured and clearly distinct
    from the white ball. NEVER render hair, eyebrows, beard or
    mustache as white dimpled ball material, and never wash the hair
    out to white. Style is bold chunky 3D cartoon like the reference
    mascot -- big expressive cartoon eyes, simplified rounded shapes,
    clean bright colours, smooth cartoon shading. NOT a realistic
    render, NOT a marble statue, NOT photorealistic.

    HEAD-SHAPE RULE (Cayden, 2026-12-10 12:05 MST — correction of
    the 12:00 "slim" ruling, do NOT make heads slim/skinny/oval):
    the head is a dimpled golf-ball head in its natural ball style,
    and its shape follows the likeness photo's head shape relatively
    closely — face shape, proportions, jawline — rendered as that
    dimpled ball. NOT too slim, NOT the chunky round Josh-style ball
    either. Feature-only generations (no photo) use the natural ball
    shape too.
    """
    hair_desc = (
        "bald head, no hair"
        if features["hair"] == "bald"
        else f"{features['hair_colour']} {features['hair']} hair"
    )
    # A bald head drops the hair colour from the feature line, but a
    # beard/mustache still carries that colour (e.g. stash-10: bald,
    # dark brown goatee) -- name it with the facial hair so the
    # generator colours the beard instead of guessing.
    facial_hair_desc = features["facial_hair"]
    if features["hair"] == "bald" and facial_hair_desc != "clean shaven":
        facial_hair_desc = f"{features['hair_colour']} {facial_hair_desc}"
    if has_photo and likeness_kind == "golfplus":
        likeness = (
            "Likeness: the attached Golf+ avatar image — use the "
            "avatar's hair, facial hair and expression from the "
            "image as the likeness. (This is the player's own Golf+ "
            "avatar, pulled from their verified Golf+ account.) "
            "Morph the head into a golf ball: the face is white "
            "dimpled golf-ball surface, no skin tone. The head/face "
            "SHAPE follows the avatar's head shape — face shape, "
            "proportions, jawline — rendered as that dimpled "
            "ball. "
        )
    elif has_photo:
        likeness = (
            "Likeness: the attached card photo — use the person's "
            "hair, facial hair and expression from the photo as the "
            "likeness. Morph the head into a golf ball: the face is "
            "white dimpled golf-ball surface, no skin tone. The "
            "head/face SHAPE follows the photo's head shape — face "
            "shape, proportions, jawline — rendered as that dimpled "
            "ball. "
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
            f"{facial_hair_desc}, "
            f"{features['expression']} expression. "
        )
    cap = (
        "No cap — bare head, hair fully visible. "
        if features["cap_style"] == "none"
        else f"Cap: {features['cap_colour']} baseball cap, worn "
        f"{features['cap_style']}. "
    )
    # Full-art tiers (3+) turn the headshot into a full-body image
    # on a course scene; Tier 4 adds full textures throughout.
    # The foil portrait bonus (championship_scene) overrides the
    # scene: the avatar stands on the green at a championship
    # venue, crowds cheering in the grandstands (Cayden,
    # 2026-12-10 10:19 MST).
    tier = int(foil_tier or 0)
    if championship_scene is not None:
        framing = (
            "square FULL-BODY shot of a MALE golfer standing on a "
            "championship green, full body visible head to toe. "
        )
        scene_line = (
            f"Championship venue: the avatar stands on the green "
            f"at {championship_scene}, crowds cheering in the "
            f"grandstands behind the green. "
        )
    elif tier >= 3:
        # Assigned scene is authoritative. The random fallback is
        # only for a legacy/standalone generation with no recorded
        # assignment; callers must not record it as a pull combo.
        scene = (full_art_scene if full_art_scene in FULL_ART_SCENES
                 else random.choice(FULL_ART_SCENES))
        framing = (
            "square FULL-BODY shot of a MALE golfer standing on a "
            "golf course, full body visible head to toe. "
        )
        scene_line = (
            f"Course scene: {scene} in the background — a golf "
            f"course with {scene}, fairway and green visible. "
        )
    else:
        framing = "square head-and-shoulders shot of a MALE golfer. "
        scene_line = f"Background: {features['background']}. "
    textures_line = (
        "Render with FULL TEXTURES throughout — richly textured "
        "fabric on the jersey, detailed grass and foliage, finely "
        "textured surfaces everywhere, a premium highly-detailed "
        "finish. "
        if tier >= 4 else ""
    )
    return (
        "Bold chunky cartoon Josh-style GGA trading-card portrait, "
        f"{framing}"
        "THE HEAD IS ALWAYS A DIMPLED GOLF-BALL HEAD "
        "in its natural ball style: a dimpled white golf-ball head — "
        "not too slim, NOT the chunky round Josh-style ball — no neck. "
        "When a likeness photo is attached, the head/face SHAPE "
        "follows the photo's head shape relatively closely — face "
        "shape, proportions, jawline — rendered as that dimpled ball. "
        "Never a normal "
        "human head. THE ENTIRE HEAD, FACE INCLUDED, IS WHITE DIMPLED "
        "GOLF-BALL SURFACE: no skin, no flesh tone, no realistic human "
        "skin anywhere on the head or face. The eyes, nose, lips and "
        "ears are part of the golf ball "
        "itself, formed from the same white dimpled material as the "
        "rest of the head — keep the person's key identifying "
        "features (face shape, eye shape, "
        "nose shape, smile) but render them entirely in golf-ball "
        "white. The HAIR, EYEBROWS, BEARD and MUSTACHE are HAIR, not "
        "ball: render them as bold cartoon hair in their feature "
        "colour, clearly coloured and clearly distinct from the white "
        "ball. NEVER render hair, eyebrows, beard or mustache as white "
        "dimpled ball material, and never wash the hair out to white. "
        "Do NOT overlay the photo's face onto the ball. Do "
        "NOT copy the photo's skin. Morph the head into a golf ball. "
        "The hair, eyes, eyebrows, ears, nose and facial "
        "hair come ONLY from the features above (or the photo) — do NOT "
        "copy the reference mascot's swept-up dark hair, goatee or "
        "mustache unless the features say so; this portrait must look "
        "like a visibly different person from the reference. "
        f"{likeness}"
        f"{cap}"
        f"Jersey: plain {features['jersey_colour']} jersey with NO "
        f"number, NO text, NO logo. "
        f"{scene_line}"
        f"Pose: {features['pose']}. "
        "Bold chunky 3D cartoon style like the reference mascot — big "
        "expressive cartoon eyes, simplified rounded shapes, clean "
        "bright colours, smooth cartoon shading. NOT a realistic "
        "render, NOT a marble statue, NOT photorealistic. "
        f"{textures_line}"
        "No text, no "
        "letters, no numbers, no logos anywhere."
    )



def stash_avatar_asset_path(stash_id) -> str | None:
    """Bundled stash asset for a stash id (e.g. "stash-07"), or None
    when the id is not one of the 45."""
    sid = str(stash_id or "").strip()
    if sid in STASH_AVATAR_IDS:
        return f"{STASH_AVATAR_DIR}/{sid}.webp"
    return None


def rarity_for_finishes(best_position, wins_by_season,
                        is_season_champion: bool,
                        top10s_by_season=None) -> str:
    """Best finish -> rarity. Precedence: legendary > epic > rare >
    uncommon > common.

    ``best_position`` is the player's best (lowest) season_points
    position across all seasons, or None when they have no finishes.
    ``wins_by_season`` is the win count per CARD season (position-1
    rows); ``top10s_by_season`` is the top-10 count per CARD season
    (position <= 10 rows): 5+ top-10s in ONE card season is Rare, as
    an alternative path to a tournament win (Cayden, 2026-12-09).

    ONE CARD SEASON (Cayden, 2026-12-09): the 3 overlapping league
    seasons (ProTour, GGAccessible, GGA Teams) count as ONE season
    for the card, so a split across LEAGUE seasons DOES count -- 3
    top-10s in ProTour + 2 in GGAccessible is 5 in the card season
    (Rare), and 1 win + 1 win is 2 (Epic). Split across CARD
    seasons (S1 vs S2) does NOT count -- [1, 1] is still just Rare.
    """
    if is_season_champion:
        return "legendary"
    if any((w or 0) >= 2 for w in (wins_by_season or [])):
        return "epic"
    if best_position is not None and best_position <= 1:
        return "rare"
    if any((t or 0) >= 5 for t in (top10s_by_season or [])):
        return "rare"
    if best_position is not None and best_position <= 10:
        return "uncommon"
    return "common"


# Foil tiers (Cayden, 2026-12-10 14:41 MST — supersedes the
# single boolean foil): 0 = no foil, 1 = neutral glossy shine (no
# rainbow; Cayden, 2026-12-11), 2 = the same glossy foil plus a
# white golf-ball/dimpled border (headshot, no full art), 3 = full
# art with rainbow foil, 4 = full art with full textures, a
# premium gold dimpled border and purple-and-gold foil
# Ordinary portrait prompt: T1/T2 headshot, T3/T4 full-body
# (T4 textures); the 1-in-5 championship bonus overrides at any
# foil tier; existing portraits are never retroactively remade.
# Roll each tier independently from highest (T4) to lowest (T1);
# the card gets the highest tier it hits; if none hit, no foil.
# Per-tier roll chances (1 in N) by card rarity — final tables
# (Cayden, 2026-12-10 23:48 MST): Uncommon takes the OLD Common
# odds, Common's odds are HALVED from that (the old "Uncommon
# never foils" carve-out is gone — every rarity can pull a foil,
# and rolls can still miss). The foil tier is also a RARITY bump
# (Cayden, 2026-12-10 23:49 MST): displayed rarity = base rarity
# + foil tier, capped at Mythic — see blended_rarity().
#   Common:    T1 1/48,  T2 1/96,  T3 1/350, T4 1/460
#   Uncommon:  T1 1/24,  T2 1/48,  T3 1/175, T4 1/230
#   Rare:      T1 1/8,   T2 1/15,  T3 1/32,  T4 1/90
#   Epic:      T1 1/1 (guaranteed at least T1), T2 1/5, T3 1/25,
#              T4 1/75
#   Legendary: T2 1/1 (guaranteed at least T2, no T1), T3 1/10,
#              T4 1/25
FOIL_TIER_ODDS = {
    "common": {4: 460, 3: 350, 2: 96, 1: 48},
    "uncommon": {4: 230, 3: 175, 2: 48, 1: 24},
    "rare": {4: 90, 3: 32, 2: 15, 1: 8},
    "epic": {4: 75, 3: 25, 2: 5, 1: 1},
    "legendary": {4: 25, 3: 10, 2: 1},
}

# Pack tiers (Cayden, 2026-12-10 20:03 + 23:01 + 23:04 MST): the
# pack a card is pulled from. Low to high — Bunker, Rough,
# Fairway, Green, Ace (the top pack, called Ace; "champion" in the
# first pack build was renamed). Multipliers retuned (Cayden,
# 2026-12-11; the rarity foil-odds table above is UNCHANGED):
# Bunker 1x, Rough 1.5x, Fairway 2.25x, Green 6.75x (3x Fairway),
# Ace 20.25x (3x Green) — keep them in THIS table so they stay
# easy to tune. No pack guarantee rule (Cayden, 2026-12-11): an
# Ace Common/Uncommon can miss entirely. The odds table's own
# floors stand (Epic at least T1, Legendary at least T2), and at
# 20.25x some chances cap at 1 by arithmetic (Rare T2 20.25/15).
#
# WHO GETS WHICH PACK (Cayden, 2026-12-10 23:04 MST):
# - New players get the free BUNKER pack only — regular odds, no
#   pack-tier picker at first mint.
# - ANY FREE PACK IS A BUNKER PACK: free re-pulls (1 per
#   tournament) are Bunker only, no picker. The pack-tier picker
#   appears ONLY for PAID packs (extra re-pulls beyond the free
#   one, once prices are set).
# - Costs are all 0 for now, so in practice only Bunker is
#   available until Cayden sets prices — the picker and the charge
#   path are built anyway. The server enforces that a 0-cost /
#   unpaid opening is Bunker regardless of what the client asks
#   for (see effective_pack_tier).
#
# `cost_credits` is the tier's own price, on top of the re-pull
# price (CARD_REPULL_COST_CREDITS) — 0 for now, set later. `colour`
# is the tier's pack colour as a 0xFFRRGGBB int (the app draws the
# pack gradient from it).
PACK_TIERS = (
    {"id": "bunker", "name": "Bunker", "colour": 0xFFF97316,
     "cost_credits": 0, "odds_multiplier": 1.0},
    {"id": "rough", "name": "Rough", "colour": 0xFFCA8A04,
     "cost_credits": 0, "odds_multiplier": 1.5},
    {"id": "fairway", "name": "Fairway", "colour": 0xFF22C55E,
     "cost_credits": 0, "odds_multiplier": 2.25},
    {"id": "green", "name": "Green", "colour": 0xFF0EA5E9,
     "cost_credits": 0, "odds_multiplier": 6.75},
    {"id": "ace", "name": "Ace", "colour": 0xFFA855F7,
     "cost_credits": 0, "odds_multiplier": 20.25},
)

# The free pack (Cayden, 2026-12-10 23:04 MST): any free pack is a
# Bunker pack — new members and free re-pulls always open Bunker.
FREE_PACK_TIER_ID = "bunker"


def pack_tier_by_id(pack_tier_id):
    """One pack tier by id, or None when unknown."""
    for tier in PACK_TIERS:
        if tier["id"] == (pack_tier_id or "").strip().lower():
            return tier
    return None


def effective_pack_tier(pack_tier_id, is_free, allow_all_packs=False):
    """The pack tier an opening actually uses (Cayden, 2026-12-10
    23:04 MST): a free opening is always Bunker, and so is any
    opening whose tier costs 0 — a higher tier is only available
    once Cayden has priced it. The client can ask for Ace all it
    wants; without a payment behind it, it opens Bunker.

    ``allow_all_packs`` is the narrow Cayden-only real-re-pull
    exception (2026-12-11): the API derives it from the authenticated
    Discord ID, never from the client, and it honours any known tier
    even on a free grant or while prices are 0. Raises ValueError on
    an unknown tier id either way."""
    tier = pack_tier_by_id(pack_tier_id)
    if tier is None:
        raise ValueError(f"unknown pack tier '{pack_tier_id}'")
    if allow_all_packs:
        return tier
    if is_free or tier["cost_credits"] <= 0:
        return pack_tier_by_id(FREE_PACK_TIER_ID)
    return tier


def pack_tier_odds_multiplier(pack_tier_id):
    """Odds multiplier for a pack tier id (1.0 for Bunker /
    unknown — unknown ids never reach a roll, they 422 first)."""
    tier = pack_tier_by_id(pack_tier_id)
    return float(tier["odds_multiplier"]) if tier else 1.0


# Course scenes for Tier 3+ full-art portraits — one is assigned at
# random when the card state is obtained and stored with it
# (Cayden, 2026-12-10 14:41 MST; 118 combinations, 2026-12-11).
FULL_ART_SCENES = ("mountain ranges", "forest trees", "flat horizons")


# ----------------------------------------------------------------------
# The 118-combination Vault collection (Cayden, 2026-12-11), per
# player per card season. A combination is exactly obtainable base
# rarity x foil tier x artwork assigned when the state is obtained:
#   * no foil: Common/Uncommon/Rare normal = 3
#     (Epic always foils, Legendary always at least T2);
#   * T1/T2: C1 C2 U1 U2 R1 R2 E1 E2 L2 = 9, each normal plus the
#     four championship venues = 45;
#   * T3/T4: all five bases x 3/4 = 10, each the three full-art
#     scenes plus the four championship venues = 70.
# 3 + 45 + 70 = 118. Stats (locked per season), pack tier, a badge
# alone and portrait uniqueness never create a combination.
# Championship artwork exists only via the re-pull 1-in-5 foil bonus
# (or a ladder state legitimately carrying that exact assignment);
# a T3/T4 state without it is assigned one full-art scene.
COLLECTION_TOTAL = 118
ARTWORK_KINDS = ("normal", "full_art", "championship")


def _foil(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return -1


def obtainable_foil_tiers(base_rarity) -> tuple[int, ...]:
    """Foil tiers the odds table can actually produce for a base."""
    base = (base_rarity or "").lower()
    if base in ("common", "uncommon", "rare"):
        return (0, 1, 2, 3, 4)
    if base == "epic":
        return (1, 2, 3, 4)
    if base == "legendary":
        return (2, 3, 4)
    return ()


def is_valid_combination(base_rarity, foil_tier, artwork_kind,
                         artwork_scene=None) -> bool:
    """True only for one of the 118 obtainable combinations."""
    foil = _foil(foil_tier)
    if foil not in obtainable_foil_tiers(base_rarity):
        return False
    if artwork_kind == "normal":
        return foil <= 2 and artwork_scene is None
    if artwork_kind == "full_art":
        return foil >= 3 and artwork_scene in FULL_ART_SCENES
    if artwork_kind == "championship":
        return foil >= 1 and artwork_scene in CHAMPIONSHIP_VENUE_SCENES
    return False


def combination_key(base_rarity, foil_tier, artwork_kind,
                    artwork_scene=None) -> str | None:
    """Stable collection key, or None for unknown/impossible art.

    E.g. ``common:t0:normal``, ``rare:t3:full_art:forest-trees``,
    ``legendary:t2:championship:pinehurst-no-2``. The scene string
    itself stays on the card JSON; only the key is slugged.
    """
    if not is_valid_combination(base_rarity, foil_tier, artwork_kind,
                                artwork_scene):
        return None
    key = (f"{(base_rarity or '').lower()}:t{_foil(foil_tier)}:"
           f"{artwork_kind}")
    if artwork_scene:
        key += ":" + re.sub(r"[^a-z0-9]+", "-",
                            artwork_scene.lower()).strip("-")
    return key


def all_card_combinations() -> tuple[dict, ...]:
    """Every obtainable combination, in base/foil/artwork order."""
    out = []
    for base in BASE_RARITIES:
        for foil in obtainable_foil_tiers(base):
            artwork = ([("normal", None)] if foil <= 2 else
                       [("full_art", s) for s in FULL_ART_SCENES])
            if foil >= 1:
                artwork += [("championship", s)
                            for s in CHAMPIONSHIP_VENUE_SCENES]
            for kind, scene in artwork:
                out.append({
                    "base_rarity": base, "foil_tier": foil,
                    "artwork_kind": kind, "artwork_scene": scene,
                    "combination_key": combination_key(
                        base, foil, kind, scene)})
    return tuple(out)


def pick_full_art_scene(rng=None) -> str:
    """One full-art scene at random; ``rng`` injectable for tests."""
    return (rng if rng is not None else random).choice(FULL_ART_SCENES)


def assign_artwork(foil_tier, championship_scene=None, rng=None):
    """(kind, scene) assigned to a newly obtained card state.

    A won re-pull championship bonus overrides everything on a foil;
    otherwise T3/T4 gets one random full-art scene and T0/T1/T2 is
    normal. This is called once, at state creation, and stored --
    generation later reads it and never re-rolls it.
    """
    foil = _foil(foil_tier)
    if foil >= 1 and championship_scene in CHAMPIONSHIP_VENUE_SCENES:
        return "championship", championship_scene
    if foil >= 3:
        return "full_art", pick_full_art_scene(rng)
    return "normal", None


def roll_foil_tier(rarity, pack_multiplier=1.0, rng=None) -> int:
    """Foil-tier roll for a card of this rarity (Cayden, 2026-12-10).

    Rolls each tier independently from highest (T4) to lowest
    (T1) and returns the highest tier hit, or 0 for no foil.
    Every rarity can roll — including Uncommon (old Common odds)
    and Common (halved odds) — and a roll can still miss. Epic is
    guaranteed at least T1 (its T1 chance is 1/1) and Legendary
    at least T2 (its T2 chance is 1/1, and it has no T1 roll).
    Foil never changes stats or serial, but it lifts the
    DISPLAYED rarity (base + tier, capped at Mythic — see
    blended_rarity), and it is re-determined whenever rarity is
    (ladder upgrade, regen, re-pull). ``rng`` is injectable (a
    random.Random, or a fake with random()) so tests can force
    the roll without statistics; it defaults to the ``random``
    module. An unknown rarity falls back to the Common table.

    ``pack_multiplier`` (Cayden, 2026-12-10 23:01 MST, retuned
    2026-12-11) is the pack tier's odds multiplier — Bunker 1x,
    Rough 1.5x, Fairway 2.25x, Green 6.75x (3x Fairway), Ace
    20.25x (3x Green); the rarity odds table itself is unchanged.
    It DIVIDES each tier's odds denominator: a 1-in-48 chance at
    1.5x becomes 1-in-32, at 20.25x about 1-in-2.37. A chance
    that reaches 1 is a guarantee (capped, never over 1). Mint,
    ladder upgrades and the Cayden-only regen always roll at 1x
    (Bunker); only re-pulls use a higher multiplier, and only
    when the player paid for that pack tier — a free pack is
    always Bunker (see effective_pack_tier). There is no pack
    guarantee rule: an Ace Common/Uncommon can miss entirely.
    The table's Epic T1 1/1 and Legendary T2 1/1 floors remain,
    and at 20.25x some chances cap at 1 by arithmetic alone
    (e.g. Rare T2 20.25/15) -- that is the multiplier, not a
    guarantee."""
    table = FOIL_TIER_ODDS.get((rarity or "").lower(),
                               FOIL_TIER_ODDS["common"])
    r = rng if rng is not None else random
    mult = float(pack_multiplier or 1.0)
    if mult <= 0:
        mult = 1.0
    for tier in (4, 3, 2, 1):
        odds = table.get(tier)
        if odds is None:
            continue
        if r.random() < min(1.0, mult / odds):
            return tier
    return 0


# Card-back stats (Cayden, 2026-12-09): the fields the card back
# shows — SG breakdown, personal bests, FIR/GIR, scoring totals.
# When a player hides their stats, these are omitted for other
# players; the front (avatar, featured round / wins, handicap,
# strokes-gained total, rarity, serial) is always visible.
BACK_STATS_FIELDS = (
    "strokes_gained_tee", "strokes_gained_approach",
    "strokes_gained_greenside", "strokes_gained_putting",
    "strokes_gained_rank", "best_round", "longest_drive",
    "longest_hole_out", "fairways_hit_pct", "greens_in_reg_pct",
    "birdies", "eagles", "albatrosses", "condors", "hole_in_ones",
)


def public_card_view(card, viewer_sees_stats: bool) -> dict | None:
    """A card as a viewer may see it. When the viewer may not see
    stats (the owner hid them and the viewer is neither the owner
    nor crew), the back-stats fields are None and stats_hidden is
    True; the front is always present. Returns a copy — the stored
    card is never mutated."""
    if card is None:
        return None
    view = dict(card)
    stats = card.get("stats")
    if isinstance(stats, dict):
        stats = dict(stats)
        if not viewer_sees_stats:
            for key in BACK_STATS_FIELDS:
                stats[key] = None
        view["stats"] = stats
    view["stats_hidden"] = not viewer_sees_stats
    return view


def validate_featured(featured) -> dict:
    """Normalize a featured round, or raise ValueError.

    A featured round is user-stated (Alumec's Cliffs win, 2026-11-14,
    is NOT verifiable in Golf+'s API — its handicap list only covers
    the last 20 rounds), so it is an optional manual field, never
    invented by the system.
    """
    if not isinstance(featured, dict):
        raise ValueError("featured round must be an object")
    course = str(featured.get("course") or "").strip()
    label = str(featured.get("label") or "").strip()
    if not course:
        raise ValueError("featured round needs a course")
    if not label:
        raise ValueError("featured round needs a label")
    if len(label) > 80:
        raise ValueError("featured label is too long (max 80 chars)")
    try:
        score = int(featured["score"])
        to_par = int(featured["to_par"])
    except (KeyError, TypeError, ValueError):
        raise ValueError(
            "featured round needs an integer score and to_par") from None
    if not 30 <= score <= 150:
        raise ValueError("featured score looks invalid")
    if not -30 <= to_par <= 30:
        raise ValueError("featured to_par looks invalid")
    date = str(featured.get("date") or "").strip()
    try:
        datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        raise ValueError("featured date must be YYYY-MM-DD") from None
    return {"course": course, "score": score, "to_par": to_par,
            "date": date, "label": label}
