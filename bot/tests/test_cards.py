"""Tests for GGA trading-card minting (Cayden, 2026-12-09).

Covers the pure logic in src/cards.py, the player_cards DB helpers in
src/db.py, the Golf+ stats fetch in src/golfplus.py, and the gate hook
(mint failure must never break a verification).

Run with:  .venv/bin/python -m unittest discover -s tests
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src import cards, db, golfplus

GUILD = "test-guild-999"

# Real shape, trimmed: round-stats-with-ranks?difficulty=pro for Alumec,
# pulled live 2026-12-09 (handicap -4.687, SG +8.26, best 57 Wolf Creek).
RANKS_PAYLOAD = {
    "userId": 1341525, "difficulty": "pro", "handicap": -4.687,
    "tournamentHandicap": -4.462, "numRoundsPlayed": 945,
    "numBirdies": 3496, "numEagles": 280, "numAlbatrosses": 3,
    "numCondors": 0, "numHoleInOnes": 6, "numFairwaysHit": 4843,
    "numHolesWithFairwaysPlayed": 12824, "numGreensInRegulation": 9994,
    "numHolesPlayed": 17066, "numShotsHit": 70103,
    "longestDriveCourse": "canyons", "longestDriveHole": 17,
    "longestDriveDistance": 465.75048828125,
    "longestHoleOutCourse": "wolf creek", "longestHoleOutHole": 1,
    "longestHoleOutDistance": 206.41037768554696,
    "strokesGainedPutting": 4.891, "strokesGainedAroundTheGreen": 0.287,
    "strokesGainedApproachTheGreen": 2.69,
    "strokesGainedOffTheTee": 0.396, "strokesGained": 8.263,
    "bestRoundScore": 57, "bestRoundCourse": "wolf creek",
    "strokesGainedRanking": "1257th",
}


class TestCardsPure(unittest.TestCase):
    def test_format_serial(self):
        self.assertEqual(cards.format_serial("S1", 1), "GGA-S1-0001")
        self.assertEqual(cards.format_serial("S1", 42), "GGA-S1-0042")

    def test_display_handicap(self):
        self.assertEqual(cards.display_handicap(-4.687), "+4.687")
        self.assertEqual(cards.display_handicap(-5.9), "+5.9")
        self.assertEqual(cards.display_handicap(3.2), "3.2")
        self.assertEqual(cards.display_handicap(None), "—")

    def test_avatar_traits_deterministic(self):
        first = cards.avatar_traits("636300639814549513")
        self.assertEqual(first,
                         cards.avatar_traits("636300639814549513"))
        self.assertNotEqual(first, cards.avatar_traits("123"))
        for key in ("cap_colour", "cap_style", "jersey_colour",
                    "facial_hair", "expression", "background", "pose"):
            self.assertIn(key, first)

    def test_avatar_asset_path(self):
        # Josh un-placed (Cayden, 2026-12-10): Alumec has no placed
        # portrait any more — his card is free to regenerate its
        # image, and everyone else has no portrait yet and gets the
        # placeholder (or a stash claim at mint).
        self.assertIsNone(
            cards.avatar_asset_path("636300639814549513"))
        self.assertIsNone(cards.avatar_asset_path("123"))
        self.assertIsNone(cards.avatar_asset_path(None))
        self.assertIsNone(cards.avatar_asset_path(""))

    def test_random_avatar_features(self):
        # Random at mint (Cayden, 2026-12-09): exact keys, values in
        # their pools, valid per the validator — and NOT the seeded
        # traits (no 'hair' key there, so a traits dict is invalid
        # as a feature set). Every visible feature is randomized
        # (hair style AND colour, eyes, eyebrows, ears, nose) so no
        # two portraits come out looking like the same person.
        features = cards.random_avatar_features()
        self.assertTrue(cards.is_valid_avatar_features(features))
        self.assertEqual(set(features), {
            "hair", "hair_colour", "eyes", "eye_colour", "eyebrows",
            "ears", "nose", "cap_colour", "cap_style", "jersey_colour",
            "facial_hair", "expression", "background", "pose"})
        self.assertFalse(cards.is_valid_avatar_features(
            cards.avatar_traits("636300639814549513")))
        self.assertFalse(cards.is_valid_avatar_features({}))
        self.assertFalse(cards.is_valid_avatar_features(None))
        bad = dict(features, cap_colour="purple")
        self.assertFalse(cards.is_valid_avatar_features(bad))
        # Two independent rolls look like different people.
        other = cards.random_avatar_features()
        differing = sum(
            features[k] != other[k] for k in features)
        self.assertGreaterEqual(differing, 3)

    def test_fill_avatar_features_upgrades_old_sets(self):
        # Cards minted before hair colour / eyes / ears existed carry
        # the old 8-key set: fill keeps their rolled keys (a blue cap
        # stays blue) and randomly fills only the missing ones.
        old = {"hair": "curly", "cap_colour": "red",
               "cap_style": "forwards", "jersey_colour": "teal",
               "facial_hair": "clean shaven", "expression": "grin",
               "background": "golf course", "pose": "arms crossed"}
        filled = cards.fill_avatar_features(old)
        self.assertTrue(cards.is_valid_avatar_features(filled))
        for key, value in old.items():
            self.assertEqual(filled[key], value)
        # An invalid stored value gets re-rolled, not kept.
        bad = dict(old, cap_colour="purple")
        self.assertNotEqual(
            cards.fill_avatar_features(bad)["cap_colour"], "purple")

    def test_rarity_ladder(self):
        f = cards.rarity_for_finishes
        self.assertEqual(f(None, [], False), "common")
        self.assertEqual(f(11, [], False), "common")
        self.assertEqual(f(10, [], False), "uncommon")
        self.assertEqual(f(3, [], False), "uncommon")
        self.assertEqual(f(1, [], False), "rare")
        self.assertEqual(f(5, [2], False), "epic")
        # Two wins in one CARD season is Epic; one win in each of
        # two CARD seasons (S1 + S2) is still just Rare ("2+ wins
        # in a card season"). A split across LEAGUE seasons inside
        # one card season DOES count -- compute_card_rarity adds
        # those up into the single [2] above.
        self.assertEqual(f(1, [1, 1], False), "rare")
        # 5+ top-10s in ONE card season is Rare (Cayden, 2026-12-09);
        # 4 is still Uncommon, and 3 + 2 split across CARD seasons
        # does not add up -- the count is card-season-scoped.
        self.assertEqual(f(5, [], False, [5]), "rare")
        self.assertEqual(f(4, [], False, [4]), "uncommon")
        self.assertEqual(f(5, [], False, [3, 2]), "uncommon")
        # Precedence: 5 top-10s plus 2 wins in a season is Epic.
        self.assertEqual(f(1, [2], False, [5]), "epic")
        self.assertEqual(f(3, [], True), "legendary")

    def test_roll_foil_tier(self):
        # Foil tiers (Cayden, 2026-12-10 14:41 MST): each tier is
        # rolled independently from highest (T4) to lowest (T1);
        # the card gets the highest tier it hits, or 0 for no
        # foil. Epic is guaranteed at least T1, Legendary at least
        # T2. Every rarity can roll — Uncommon takes the old
        # Common odds and Common's odds are halved from that
        # (Cayden, 2026-12-10 23:48 MST; the old "Uncommon never
        # foils" carve-out is gone). The roll is forced with a fake
        # RNG (random() values), never statistics.
        class FixedRandom:
            def __init__(self, values):
                self.values = list(values)
                self.calls = 0

            def random(self):
                self.calls += 1
                return self.values.pop(0)

        # Epic with T4/T3/T2 missing still lands T1 (its T1
        # chance is 1/1 — a random() below 1.0 always hits).
        epic = FixedRandom([0.99, 0.99, 0.99, 0.0])
        self.assertEqual(cards.roll_foil_tier("epic", rng=epic), 1)
        self.assertEqual(epic.calls, 4)
        # Legendary with T4/T3 missing lands T2 (its T2 chance is
        # 1/1) — and it has no T1 roll at all.
        leg = FixedRandom([0.99, 0.99, 0.0])
        self.assertEqual(cards.roll_foil_tier("legendary", rng=leg), 2)
        self.assertEqual(leg.calls, 3)
        # Uncommon rolls with the old Common odds (T1 1/24): T4 /
        # T3 / T2 miss, T1 hits -> 1, all four rolls made.
        unc = FixedRandom([0.99, 0.99, 0.99, 0.0])
        self.assertEqual(cards.roll_foil_tier("uncommon", rng=unc), 1)
        self.assertEqual(unc.calls, 4)
        # Highest tier hit wins: Common, T4 miss, T3 hit -> T3,
        # and the T2/T1 rolls never happen.
        hit3 = FixedRandom([0.99, 0.0])
        self.assertEqual(cards.roll_foil_tier("common", rng=hit3), 3)
        self.assertEqual(hit3.calls, 2)
        # Common T4 hit -> 4, on the first roll.
        hit4 = FixedRandom([0.0])
        self.assertEqual(cards.roll_foil_tier("common", rng=hit4), 4)
        self.assertEqual(hit4.calls, 1)
        # Common, every roll missing -> 0, with all four odds
        # rolled in highest-first order.
        miss = FixedRandom([0.99, 0.99, 0.99, 0.99])
        self.assertEqual(cards.roll_foil_tier("common", rng=miss), 0)
        self.assertEqual(miss.calls, 4)
        # The tables are the ruled odds (Common halved, Uncommon
        # = old Common, Rare / Epic / Legendary unchanged);
        # unknown rarities fall back to Common.
        self.assertEqual(cards.FOIL_TIER_ODDS["common"],
                         {4: 460, 3: 350, 2: 96, 1: 48})
        self.assertEqual(cards.FOIL_TIER_ODDS["uncommon"],
                         {4: 230, 3: 175, 2: 48, 1: 24})
        self.assertEqual(cards.FOIL_TIER_ODDS["rare"],
                         {4: 90, 3: 32, 2: 15, 1: 8})
        self.assertEqual(cards.FOIL_TIER_ODDS["epic"],
                         {4: 75, 3: 25, 2: 5, 1: 1})
        self.assertEqual(cards.FOIL_TIER_ODDS["legendary"],
                         {4: 25, 3: 10, 2: 1})
        self.assertEqual(cards.roll_foil_tier("bogus",
                                              rng=FixedRandom([0.0])),
                         4)
        # The default RNG works (an int tier 0-4).
        self.assertIn(cards.roll_foil_tier("common"), (0, 1, 2, 3, 4))

    def test_blended_rarity(self):
        # Rarity/foil blend (Cayden, 2026-12-10 23:49 MST):
        # displayed rarity = base rarity + foil tier, capped at
        # Mythic. Common + T4 lands on Legendary, Rare + T3 lands
        # on Mythic, Epic (always at least T1) always shows at
        # least Legendary, Legendary (always at least T2) always
        # shows Mythic. No foil shows the base unchanged.
        b = cards.blended_rarity
        for base in ("common", "uncommon", "rare", "epic",
                     "legendary"):
            self.assertEqual(b(base, 0), base)
        self.assertEqual(b("common", 1), "uncommon")
        self.assertEqual(b("common", 2), "rare")
        self.assertEqual(b("common", 3), "epic")
        self.assertEqual(b("common", 4), "legendary")
        self.assertEqual(b("uncommon", 1), "rare")
        self.assertEqual(b("uncommon", 2), "epic")
        self.assertEqual(b("uncommon", 3), "legendary")
        self.assertEqual(b("uncommon", 4), "mythic")
        self.assertEqual(b("rare", 1), "epic")
        self.assertEqual(b("rare", 2), "legendary")
        self.assertEqual(b("rare", 3), "mythic")
        self.assertEqual(b("rare", 4), "mythic")
        self.assertEqual(b("epic", 1), "legendary")
        self.assertEqual(b("epic", 2), "mythic")
        self.assertEqual(b("epic", 4), "mythic")
        self.assertEqual(b("legendary", 1), "mythic")
        self.assertEqual(b("legendary", 2), "mythic")
        self.assertEqual(b("legendary", 4), "mythic")
        # Unknown bases fall back to Common; None foil is no
        # foil; a Mythic value passed back in stays Mythic.
        self.assertEqual(b("bogus", 1), "uncommon")
        self.assertEqual(b("common", None), "common")
        self.assertEqual(b("mythic", 4), "mythic")
        # The ladder itself: Mythic sits above Legendary, and
        # the base ladder has no Mythic.
        self.assertEqual(cards.RARITIES[-1], "mythic")
        self.assertEqual(cards.BASE_RARITIES,
                         ("common", "uncommon", "rare", "epic",
                          "legendary"))
        self.assertEqual(cards.RARITY_LABELS["mythic"], "Mythic")

    def test_roll_foil_tier_pack_multiplier(self):
        # Pack-tier odds multiplier (Cayden, 2026-12-10 23:01
        # MST, retuned 2026-12-11): Bunker 1x, Rough 1.5x,
        # Fairway 2.25x, Green 6.75x (3x Fairway), Ace 20.25x
        # (3x Green); rarity odds unchanged. The multiplier
        # divides each tier's odds denominator: Common T1 1/48 at
        # 1.5x is 1/32, at 20.25x about 1/2.37. A
        # chance that reaches 1 is a guarantee (capped). Forced
        # with a fake RNG, never statistics.
        class FixedRandom:
            def __init__(self, values):
                self.values = list(values)

            def random(self):
                return self.values.pop(0)

        # Common T1 at 1.5x: T4 1.5/460, T3 1.5/350, T2 1.5/96,
        # T1 1.5/48 = 0.03125. Values above each threshold until
        # T1, then below it -> tier 1.
        roll = FixedRandom([0.99, 0.99, 0.99, 0.03])
        self.assertEqual(
            cards.roll_foil_tier("common", pack_multiplier=1.5,
                                 rng=roll),
            1)
        # Same values at 1x: T1 chance is 1/48 ≈ 0.0208, so 0.03
        # misses -> no foil.
        roll = FixedRandom([0.99, 0.99, 0.99, 0.03])
        self.assertEqual(
            cards.roll_foil_tier("common", pack_multiplier=1.0,
                                 rng=roll),
            0)
        # Common at Ace odds (20.25x): T1 chance
        # 20.25/48 ≈ 0.422 — 0.40 hits, 0.43 misses everything.
        roll = FixedRandom([0.99, 0.99, 0.99, 0.40])
        self.assertEqual(
            cards.roll_foil_tier("common", pack_multiplier=20.25,
                                 rng=roll),
            1)
        roll = FixedRandom([0.99, 0.99, 0.99, 0.99])
        self.assertEqual(
            cards.roll_foil_tier("common", pack_multiplier=20.25,
                                 rng=roll),
            0)
        # No Ace guarantee (Cayden, 2026-12-11): an all-miss Ace
        # roll is NO foil for Common / Uncommon. (Rare cannot
        # all-miss at 20.25x by arithmetic alone: its T2 chance
        # 20.25/15 caps at 1 — that is the multiplier, not a
        # guarantee rule.)
        for rarity in ("common", "uncommon"):
            roll = FixedRandom([0.99, 0.99, 0.99, 0.99])
            self.assertEqual(
                cards.roll_foil_tier(rarity, pack_multiplier=20.25,
                                     rng=roll),
                0, rarity)
        roll = FixedRandom([0.99, 0.99, 0.99])
        self.assertEqual(
            cards.roll_foil_tier("rare", pack_multiplier=20.25,
                                 rng=roll),
            2)
        # A higher hit still lands (Common T3 20.25/350 ≈ 0.058),
        # and the table's own floors stand: Legendary T2 1/1,
        # Epic T1 1/1.
        roll = FixedRandom([0.99, 0.05])
        self.assertEqual(
            cards.roll_foil_tier("common", pack_multiplier=20.25,
                                 rng=roll),
            3)
        roll = FixedRandom([0.99, 0.99, 0.99])
        self.assertEqual(
            cards.roll_foil_tier("legendary", pack_multiplier=1.0,
                                 rng=roll),
            2)
        # At Ace, Legendary T3 (20.25/10) caps at 1 by arithmetic.
        roll = FixedRandom([0.99, 0.99])
        self.assertEqual(
            cards.roll_foil_tier("legendary", pack_multiplier=20.25,
                                 rng=roll),
            3)
        roll = FixedRandom([0.99, 0.99, 0.99, 0.99])
        self.assertEqual(
            cards.roll_foil_tier("epic", pack_multiplier=1.0,
                                 rng=roll),
            1)
        # Non-Ace packs keep missing: Green all-miss is no foil.
        roll = FixedRandom([0.99, 0.99, 0.99, 0.99])
        self.assertEqual(
            cards.roll_foil_tier("common", pack_multiplier=6.75,
                                 rng=roll),
            0)
        # A non-positive multiplier falls back to 1x.
        roll = FixedRandom([0.99, 0.99, 0.99, 0.05])
        self.assertEqual(
            cards.roll_foil_tier("common", pack_multiplier=0,
                                 rng=roll),
            0)

    def test_pack_tiers(self):
        # Pack tiers (Cayden, 2026-12-10 23:01 MST): low to high
        # — Bunker, Rough, Fairway, Green, Ace — multipliers
        # retuned 2026-12-11 to 1 / 1.5 / 2.25 / 6.75 / 20.25
        # (Green 3x Fairway, Ace 3x Green, no guarantee). All
        # costs are 0 for now (free,
        # set later).
        self.assertEqual(
            [t["id"] for t in cards.PACK_TIERS],
            ["bunker", "rough", "fairway", "green", "ace"])
        self.assertEqual(
            [t["odds_multiplier"] for t in cards.PACK_TIERS],
            [1.0, 1.5, 2.25, 6.75, 20.25])
        self.assertTrue(all(t["cost_credits"] == 0
                            for t in cards.PACK_TIERS))
        self.assertEqual(cards.FREE_PACK_TIER_ID, "bunker")
        # effective_pack_tier (Cayden, 2026-12-10 23:04 MST): a
        # free opening is always Bunker, and a 0-cost tier is
        # Bunker regardless of what the client asked for — a
        # higher tier is only openable once Cayden has priced it.
        self.assertEqual(
            cards.effective_pack_tier("ace", True)["id"], "bunker")
        self.assertEqual(
            cards.effective_pack_tier("ace", False)["id"], "bunker")
        self.assertEqual(
            cards.effective_pack_tier("bunker", False)["id"], "bunker")
        with self.assertRaises(ValueError):
            cards.effective_pack_tier("nope", False)
        # Cayden-only exception (API derives allow_all_packs from
        # the authenticated ID): every known tier is honoured free
        # or at 0 credits, unknown still raises.
        for tier in cards.PACK_TIERS:
            self.assertEqual(cards.effective_pack_tier(
                tier["id"], True, allow_all_packs=True)["id"], tier["id"])
            self.assertEqual(cards.effective_pack_tier(
                tier["id"], False, allow_all_packs=True)["id"], tier["id"])
        with self.assertRaises(ValueError):
            cards.effective_pack_tier("nope", True, allow_all_packs=True)
        # A priced tier IS honoured when paid — but never when
        # free, even priced.
        priced = [dict(t) for t in cards.PACK_TIERS]
        priced[-1] = dict(priced[-1], cost_credits=500)
        with mock.patch.object(cards, "PACK_TIERS", priced):
            self.assertEqual(
                cards.effective_pack_tier("ace", False)["id"], "ace")
            self.assertEqual(
                cards.effective_pack_tier("ace", True)["id"], "bunker")

    def test_roll_foil_portrait_bonus(self):
        # Foil portrait bonus (Cayden, 2026-12-10 10:19 MST): when
        # a foil is pulled, an additional 1-in-5 chance the
        # portrait regenerates at a championship venue. Forced
        # with a fake RNG, never statistics.
        class FixedRoll:
            def __init__(self, value):
                self.value = value
                self.calls = []

            def randrange(self, n):
                self.calls.append(n)
                return self.value

        self.assertTrue(cards.roll_foil_portrait_bonus(FixedRoll(0)))
        self.assertFalse(cards.roll_foil_portrait_bonus(FixedRoll(1)))
        self.assertFalse(cards.roll_foil_portrait_bonus(FixedRoll(4)))
        self.assertEqual(cards.FOIL_PORTRAIT_BONUS_CHANCE, 5)
        # The default RNG works (a bool).
        self.assertIsInstance(cards.roll_foil_portrait_bonus(), bool)

    def test_pick_championship_scene(self):
        # One of the championship venues, picked at random.
        self.assertIn(cards.pick_championship_scene(),
                      cards.CHAMPIONSHIP_VENUE_SCENES)
        self.assertEqual(len(cards.CHAMPIONSHIP_VENUE_SCENES), 4)

        class FixedPick:
            def choice(self, seq):
                return seq[1]

        self.assertEqual(
            cards.pick_championship_scene(FixedPick()),
            cards.CHAMPIONSHIP_VENUE_SCENES[1])

    def test_championship_scene_prompt(self):
        # The bonus prompt (Cayden, 2026-12-10 10:19 MST): the
        # avatar on a green at a championship venue, crowds
        # cheering in the grandstands — a full-body shot, even at
        # Tier 1 (where the portrait would otherwise be a
        # headshot).
        features = cards.random_avatar_features()
        prompt = cards.portrait_prompt(
            features, False, championship_scene="Augusta National")
        self.assertIn("Augusta National", prompt)
        self.assertIn("crowds cheering in the grandstands", prompt)
        self.assertIn("FULL-BODY", prompt)
        self.assertIn("championship green", prompt)
        # And it overrides the Tier 3+ course scene: no mountain
        # / forest / flat-horizon scene line in a bonus prompt.
        tier2 = cards.portrait_prompt(
            features, False, foil_tier=2,
            championship_scene="Pebble Beach")
        self.assertIn("Pebble Beach", tier2)
        self.assertIn("crowds cheering in the grandstands", tier2)
        # No scene, no grandstands: the ordinary prompt is
        # unchanged.
        plain = cards.portrait_prompt(features, False)
        self.assertNotIn("grandstands", plain)

    def test_repull_cost_constant(self):
        # Player re-pull (Cayden, 2026-12-10 10:19 MST): FREE for
        # now (price 0, set later via this one constant) — and a
        # DIFFERENT constant from the Cayden-only regen cost.
        self.assertEqual(cards.CARD_REPULL_COST_CREDITS, 0)

    def test_parse_pro_stats_matches_stats_page(self):
        stats = cards.parse_pro_stats(RANKS_PAYLOAD)
        self.assertEqual(stats["pro_handicap"], -4.687)
        self.assertEqual(stats["pro_handicap_display"], "+4.687")
        self.assertEqual(stats["strokes_gained"], 8.26)
        self.assertEqual(stats["strokes_gained_tee"], 0.4)
        self.assertEqual(stats["strokes_gained_approach"], 2.69)
        self.assertEqual(stats["strokes_gained_greenside"], 0.29)
        self.assertEqual(stats["strokes_gained_putting"], 4.89)
        self.assertEqual(stats["strokes_gained_rank"], "1257th")
        self.assertEqual(stats["best_round"],
                         {"score": 57, "course": "Wolf Creek"})
        # Golf+ displays 465.75 m as 509.4 YDS (metres rounded first).
        self.assertEqual(stats["longest_drive"],
                         {"yards": 509.4, "course": "Canyons",
                          "hole": 17})
        self.assertEqual(stats["longest_hole_out"],
                         {"yards": 225.7, "course": "Wolf Creek",
                          "hole": 1})
        self.assertEqual(stats["fairways_hit_pct"], 37.8)
        self.assertEqual(stats["greens_in_reg_pct"], 58.6)
        self.assertEqual(stats["birdies"], 3496)
        self.assertEqual(stats["eagles"], 280)
        self.assertEqual(stats["albatrosses"], 3)
        self.assertEqual(stats["condors"], 0)
        self.assertEqual(stats["hole_in_ones"], 6)
        self.assertFalse(stats["partial"])
        # Rounds / holes / shots are deliberately NOT on the card.
        self.assertNotIn("numRoundsPlayed", stats)
        self.assertNotIn("numHolesPlayed", stats)
        self.assertNotIn("numShotsHit", stats)

    def test_parse_pro_stats_rejects_bad_payload(self):
        self.assertIsNone(cards.parse_pro_stats(None))
        self.assertIsNone(cards.parse_pro_stats("nope"))
        self.assertIsNone(cards.parse_pro_stats([]))

    def test_partial_stats(self):
        partial = cards.partial_stats(-5.9)
        self.assertTrue(cards.is_partial(partial))
        self.assertEqual(partial["pro_handicap_display"], "+5.9")
        self.assertFalse(cards.is_partial(
            cards.parse_pro_stats(RANKS_PAYLOAD)))
        self.assertTrue(cards.is_partial(None))

    def test_validate_featured(self):
        good = {"course": "The Cliffs", "score": 58, "to_par": -13,
                "date": "2026-11-14", "label": "Tournament Win"}
        self.assertEqual(cards.validate_featured(good), good)
        for bad in (
            {"course": "", "score": 58, "to_par": -13,
             "date": "2026-11-14", "label": "Win"},
            {"course": "Cliffs", "score": 58, "to_par": -13,
             "date": "14 Nov 2026", "label": "Win"},
            {"course": "Cliffs", "score": 200, "to_par": -13,
             "date": "2026-11-14", "label": "Win"},
            {"course": "Cliffs", "score": 58, "to_par": -13,
             "date": "2026-11-14", "label": ""},
            "not a dict",
        ):
            with self.assertRaises(ValueError, msg=str(bad)):
                cards.validate_featured(bad)


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def json(self):
        return self._payload


class FakeSession:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        for needle, result in self.routes:
            if needle in url:
                if isinstance(result, Exception):
                    raise result
                return FakeResponse(result)
        return FakeResponse({}, status=404)


class TestFetchProStats(unittest.IsolatedAsyncioTestCase):
    async def test_maps_payload(self):
        session = FakeSession([("round-stats-with-ranks", RANKS_PAYLOAD)])
        stats = await golfplus.fetch_pro_stats(session, 1341525)
        self.assertEqual(stats["pro_handicap_display"], "+4.687")
        self.assertEqual(stats["strokes_gained"], 8.26)

    async def test_unreachable_returns_none(self):
        session = FakeSession([("round-stats-with-ranks",
                                golfplus.GolfPlusError("boom"))])
        self.assertIsNone(await golfplus.fetch_pro_stats(session, 1))


class TestCardDb(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        await db.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def _season_with_points(self, season_name="S1"):
        sid = await db.create_season(self.db_path, GUILD, season_name,
                                     "1")
        return sid

    async def test_mint_idempotent_and_sequenced(self):
        card1, created1 = await db.mint_player_card(
            self.db_path, GUILD, "111", "Alice")
        self.assertTrue(created1)
        self.assertEqual(card1["serial"], "GGA-S1-0001")
        self.assertEqual(card1["base_rarity"], "common")
        self.assertEqual(card1["edition"], "1/1")
        self.assertEqual(card1["golfplus_username"], "Alice")
        self.assertEqual(card1["avatar_traits"],
                         cards.avatar_traits("111"))
        card1b, created1b = await db.mint_player_card(
            self.db_path, GUILD, "111", "Alice")
        self.assertFalse(created1b)
        self.assertEqual(card1b["serial"], "GGA-S1-0001")
        self.assertEqual(card1b["id"], card1["id"])
        card2, created2 = await db.mint_player_card(
            self.db_path, GUILD, "222", "Bob")
        self.assertTrue(created2)
        self.assertEqual(card2["serial"], "GGA-S1-0002")
        self.assertEqual(await db.count_player_cards(self.db_path), 2)

    async def test_mint_carries_avatar_asset(self):
        # A placed portrait (patched-in test id; AVATAR_PORTRAITS is
        # empty since Josh was un-placed, 2026-12-10) rides on the
        # card; a plain player gets the next stash avatar.
        patcher = mock.patch.object(
            cards, "AVATAR_PORTRAITS", frozenset({"777"}))
        patcher.start()
        self.addCleanup(patcher.stop)
        card, _ = await db.mint_player_card(
            self.db_path, GUILD, "777", "Placed")
        self.assertEqual(
            card["avatar_asset"],
            "assets/avatars/777.webp")
        plain, _ = await db.mint_player_card(
            self.db_path, GUILD, "111", "Alice")
        # No placed portrait -> the next stash avatar (stash-01:
        # the placed mint took no claim).
        self.assertEqual(
            plain["avatar_asset"],
            "assets/avatars/stash/stash-01.webp")
        fetched = await db.get_player_card(
            self.db_path, GUILD, "777")
        self.assertEqual(
            fetched["avatar_asset"],
            "assets/avatars/777.webp")

    async def test_mint_claims_stash_avatar_in_order(self):
        # Stash auto-assign (Cayden, 2026-12-09): everyone gets a
        # random avatar at mint — lowest-numbered unclaimed id first.
        card1, _ = await db.mint_player_card(
            self.db_path, GUILD, "111", "Alice")
        self.assertEqual(card1["avatar_asset"],
                         "assets/avatars/stash/stash-01.webp")
        card2, _ = await db.mint_player_card(
            self.db_path, GUILD, "222", "Bob")
        self.assertEqual(card2["avatar_asset"],
                         "assets/avatars/stash/stash-02.webp")
        self.assertEqual(await db.get_stash_claim(
            self.db_path, GUILD, "111"), "stash-01")
        self.assertEqual(await db.get_stash_claim(
            self.db_path, GUILD, "222"), "stash-02")
        # Re-minting keeps the same claim — never re-rolled.
        again, created = await db.mint_player_card(
            self.db_path, GUILD, "111", "Alice")
        self.assertFalse(created)
        self.assertEqual(again["avatar_asset"],
                         "assets/avatars/stash/stash-01.webp")

    async def test_placed_portrait_never_gets_stash_claim(self):
        # The placed-portrait mechanism (AVATAR_PORTRAITS is empty
        # since Josh was un-placed, 2026-12-10) still holds: a
        # placed player mints with the bundled asset and never
        # claims a stash avatar. Patch in a test-only placed id.
        patcher = mock.patch.object(
            cards, "AVATAR_PORTRAITS", frozenset({"777"}))
        patcher.start()
        self.addCleanup(patcher.stop)
        card, _ = await db.mint_player_card(
            self.db_path, GUILD, "777", "Placed")
        self.assertEqual(
            card["avatar_asset"],
            "assets/avatars/777.webp")
        self.assertIsNone(await db.get_stash_claim(
            self.db_path, GUILD, "777"))

    async def test_empty_stash_mint_still_succeeds(self):
        # Claim all 45, then mint one more: placeholder, no failure.
        for i in range(45):
            sid = await db.claim_stash_avatar(
                self.db_path, GUILD, f"player-{i}")
            self.assertIsNotNone(sid)
        card, created = await db.mint_player_card(
            self.db_path, GUILD, "999", "Zed")
        self.assertTrue(created)
        self.assertIsNone(card["avatar_asset"])

    async def test_record_stash_claim_refuses_taken_id(self):
        self.assertTrue(await db.record_stash_claim(
            self.db_path, GUILD, "111", "stash-07"))
        # Another player can't take stash-07; the same player can
        # re-record it (idempotent); an unknown id is refused.
        self.assertFalse(await db.record_stash_claim(
            self.db_path, GUILD, "222", "stash-07"))
        self.assertTrue(await db.record_stash_claim(
            self.db_path, GUILD, "111", "stash-07"))
        self.assertFalse(await db.record_stash_claim(
            self.db_path, GUILD, "222", "stash-99"))

    async def test_gate_profile_by_golfplus_username(self):
        await db.save_gate_profile(
            self.db_path, GUILD, "111", "Alice", 1, -5.9, ["protour"])
        got = await db.get_gate_profile_by_golfplus_username(
            self.db_path, GUILD, "alice")
        self.assertIsNotNone(got)
        self.assertEqual(got["discord_id"], "111")
        self.assertIsNone(
            await db.get_gate_profile_by_golfplus_username(
                self.db_path, GUILD, "Bob"))

    async def test_hide_stats_flag_and_public_view(self):
        # Hide-my-stats (Cayden, 2026-12-09): the back hides, the
        # front stays visible, and the stored card is untouched.
        card, _ = await db.mint_player_card(
            self.db_path, GUILD, "111", "Alice",
            stats=cards.parse_pro_stats(RANKS_PAYLOAD))
        self.assertFalse(card["hide_stats"])
        hidden = await db.set_card_hide_stats(
            self.db_path, GUILD, "111", True)
        self.assertTrue(hidden["hide_stats"])
        view = cards.public_card_view(hidden, False)
        self.assertTrue(view["stats_hidden"])
        self.assertEqual(view["stats"]["pro_handicap_display"],
                         "+4.687")
        self.assertEqual(view["stats"]["strokes_gained"], 8.26)
        self.assertIsNone(view["stats"]["best_round"])
        self.assertIsNone(view["stats"]["birdies"])
        self.assertIsNone(view["stats"]["strokes_gained_putting"])
        # The stored card still has the stats (no mutation).
        stored = await db.get_player_card(self.db_path, GUILD, "111")
        self.assertEqual(stored["stats"]["best_round"],
                         {"score": 57, "course": "Wolf Creek"})
        shown = cards.public_card_view(hidden, True)
        self.assertFalse(shown["stats_hidden"])
        self.assertEqual(shown["stats"]["best_round"],
                         {"score": 57, "course": "Wolf Creek"})
        self.assertIsNone(await db.set_card_hide_stats(
            self.db_path, GUILD, "no-such-player", True))

    async def test_mint_stores_random_features_stably(self):
        # Random at mint, stored, never re-rolled on a later mint call.
        card, _ = await db.mint_player_card(
            self.db_path, GUILD, "111", "Alice")
        self.assertTrue(
            cards.is_valid_avatar_features(card["avatar_features"]))
        self.assertFalse(card["has_card_photo"])
        again, created = await db.mint_player_card(
            self.db_path, GUILD, "111", "Alice")
        self.assertFalse(created)
        self.assertEqual(again["avatar_features"],
                         card["avatar_features"])

    async def test_card_photo_save_get_delete(self):
        png = bytes.fromhex(
            "89504e470d0a1a0a0000000d494844520000000100000001080200"
            "0000907753de0000000c4944415478da6360000000020001e221"
            "bc330000000049454e44ae426082")
        await db.save_card_photo(
            self.db_path, GUILD, "111", png, "image/png")
        self.assertTrue(await db.has_card_photo(
            self.db_path, GUILD, "111"))
        got = await db.get_card_photo(self.db_path, GUILD, "111")
        self.assertEqual(got["photo"], png)
        self.assertEqual(got["content_type"], "image/png")
        # Re-uploading replaces; deleting removes; deleting again
        # reports False.
        await db.save_card_photo(
            self.db_path, GUILD, "111", png, "image/png")
        self.assertTrue(await db.delete_card_photo(
            self.db_path, GUILD, "111"))
        self.assertFalse(await db.has_card_photo(
            self.db_path, GUILD, "111"))
        self.assertIsNone(await db.get_card_photo(
            self.db_path, GUILD, "111"))
        self.assertFalse(await db.delete_card_photo(
            self.db_path, GUILD, "111"))

    async def test_card_photo_source_golfplus_replaces_upload(self):
        # One likeness reference per player; latest choice wins, and
        # the card JSON reports which source is on file.
        png = bytes.fromhex(
            "89504e470d0a1a0a0000000d494844520000000100000001080200"
            "0000907753de0000000c4944415478da6360000000020001e221"
            "bc330000000049454e44ae426082")
        card, _ = await db.mint_player_card(
            self.db_path, GUILD, "111", "Alice")
        self.assertIsNone(card["avatar_source"])
        await db.save_card_photo(
            self.db_path, GUILD, "111", png, "image/png")
        self.assertEqual(
            await db.get_card_photo_source(self.db_path, GUILD, "111"),
            "upload")
        got = await db.get_player_card(self.db_path, GUILD, "111")
        self.assertTrue(got["has_card_photo"])
        self.assertEqual(got["avatar_source"], "upload")
        # Choosing the Golf+ avatar replaces the upload.
        await db.save_card_photo(
            self.db_path, GUILD, "111", png, "image/png",
            source="golfplus")
        got = await db.get_card_photo(self.db_path, GUILD, "111")
        self.assertEqual(got["source"], "golfplus")
        fetched = await db.get_player_card(self.db_path, GUILD, "111")
        self.assertTrue(fetched["has_card_photo"])
        self.assertEqual(fetched["avatar_source"], "golfplus")
        # Source-filtered delete only removes a matching source: an
        # upload delete leaves the Golf+ reference alone.
        self.assertFalse(await db.delete_card_photo(
            self.db_path, GUILD, "111", source="upload"))
        self.assertTrue(await db.has_card_photo(
            self.db_path, GUILD, "111"))
        self.assertTrue(await db.delete_card_photo(
            self.db_path, GUILD, "111", source="golfplus"))
        self.assertIsNone(await db.get_card_photo_source(
            self.db_path, GUILD, "111"))
        self.assertIsNone(
            (await db.get_player_card(self.db_path, GUILD, "111"))
            ["avatar_source"])
        # Unknown sources are rejected, never stored.
        with self.assertRaises(ValueError):
            await db.save_card_photo(
                self.db_path, GUILD, "111", png, "image/png",
                source="mystery")

    async def test_mint_stores_stats_and_featured(self):
        stats = cards.parse_pro_stats(RANKS_PAYLOAD)
        featured = {"course": "The Cliffs", "score": 58, "to_par": -13,
                    "date": "2026-11-14", "label": "Tournament Win"}
        card, _ = await db.mint_player_card(
            self.db_path, GUILD, "111", "Alumec", stats=stats,
            featured=featured)
        self.assertEqual(card["stats"]["strokes_gained"], 8.26)
        self.assertEqual(card["featured"], featured)
        self.assertEqual(
            (await db.get_card_by_serial(self.db_path, "GGA-S1-0001"))
            ["discord_id"], "111")

    async def test_rarity_from_season_points(self):
        sid = await self._season_with_points()
        # 10th -> uncommon; 1st -> rare; two wins, same season -> epic.
        await db.record_season_points(
            self.db_path, sid, 1,
            [("10", 10, 5), ("1", 1, 20)])
        await db.record_season_points(
            self.db_path, sid, 2, [("2", 1, 20)])
        await db.record_season_points(
            self.db_path, sid, 3, [("2", 1, 20)])
        self.assertEqual(
            await db.compute_card_rarity(self.db_path, GUILD, "10"),
            "uncommon")
        self.assertEqual(
            await db.compute_card_rarity(self.db_path, GUILD, "1"),
            "rare")
        self.assertEqual(
            await db.compute_card_rarity(self.db_path, GUILD, "2"),
            "epic")
        self.assertEqual(
            await db.compute_card_rarity(self.db_path, GUILD, "9"),
            "common")

    async def test_rarity_five_top_tens_in_one_season_is_rare(self):
        sid = await self._season_with_points()
        # Player "5": five top-10s in this one season -> Rare.
        for tid, pos in enumerate((5, 6, 7, 8, 9), start=1):
            await db.record_season_points(
                self.db_path, sid, tid, [("5", pos, 5)])
        # Player "4": only four top-10s in the season -> Uncommon.
        for tid, pos in enumerate((5, 6, 7, 8), start=1):
            await db.record_season_points(
                self.db_path, sid, tid, [("4", pos, 5)])
        self.assertEqual(
            await db.compute_card_rarity(self.db_path, GUILD, "5"),
            "rare")
        self.assertEqual(
            await db.compute_card_rarity(self.db_path, GUILD, "4"),
            "uncommon")
        # Player "3": five top-10s split 3 + 2 across two league
        # seasons ADD UP now (Cayden, 2026-12-09 -- one card
        # season) -> Rare.
        sid2 = await self._season_with_points("S2")
        for tid, pos in enumerate((5, 6, 7), start=1):
            await db.record_season_points(
                self.db_path, sid, tid, [("3", pos, 5)])
        for tid, pos in enumerate((5, 6), start=1):
            await db.record_season_points(
                self.db_path, sid2, tid, [("3", pos, 5)])
        self.assertEqual(
            await db.compute_card_rarity(self.db_path, GUILD, "3"),
            "rare")

    async def test_season_champion_is_legendary(self):
        sid = await self._season_with_points()
        await db.record_season_points(
            self.db_path, sid, 1,
            [("1", 1, 30), ("2", 2, 20)])
        await db.complete_season(self.db_path, sid)
        self.assertEqual(
            await db.compute_card_rarity(self.db_path, GUILD, "1"),
            "legendary")
        self.assertEqual(
            await db.compute_card_rarity(self.db_path, GUILD, "2"),
            "uncommon")

    async def test_rarity_wins_split_across_league_seasons_is_epic(
            self):
        # One card season (Cayden, 2026-12-09): 1 win in ProTour +
        # 1 win in GGAccessible is 2 wins in the card season -> Epic.
        sid = await self._season_with_points()
        sid2 = await self._season_with_points("S2")
        await db.record_season_points(
            self.db_path, sid, 1, [("2", 1, 20)])
        await db.record_season_points(
            self.db_path, sid2, 1, [("2", 1, 20)])
        self.assertEqual(
            await db.compute_card_rarity(self.db_path, GUILD, "2"),
            "epic")

    async def test_champion_of_one_league_season_is_legendary(self):
        # Champion of ANY completed league season is Legendary --
        # each league crowns its own champion (Cayden, 2026-12-09).
        sid = await self._season_with_points()
        sid2 = await self._season_with_points("S2")
        await db.record_season_points(
            self.db_path, sid, 1,
            [("1", 1, 30), ("2", 2, 20)])
        await db.record_season_points(
            self.db_path, sid2, 1,
            [("2", 1, 30), ("1", 2, 20)])
        await db.complete_season(self.db_path, sid)
        await db.complete_season(self.db_path, sid2)
        self.assertEqual(
            await db.compute_card_rarity(self.db_path, GUILD, "1"),
            "legendary")
        self.assertEqual(
            await db.compute_card_rarity(self.db_path, GUILD, "2"),
            "legendary")

    async def test_refresh_rarity_upgrades_in_place(self):
        sid = await self._season_with_points()
        card, _ = await db.mint_player_card(self.db_path, GUILD, "7",
                                            "Seven")
        self.assertEqual(card["base_rarity"], "common")
        await db.record_season_points(self.db_path, sid, 1,
                                      [("7", 1, 20)])
        refreshed = await db.refresh_card_rarity(self.db_path, GUILD, "7")
        self.assertEqual(refreshed["base_rarity"], "rare")
        self.assertEqual(refreshed["serial"], card["serial"])
        self.assertEqual(refreshed["id"], card["id"])
        self.assertIsNone(await db.refresh_card_rarity(
            self.db_path, GUILD, "nobody"))

    async def test_refresh_rarities_for_players(self):
        sid = await self._season_with_points()
        await db.mint_player_card(self.db_path, GUILD, "7", "Seven")
        await db.mint_player_card(self.db_path, GUILD, "8", "Eight")
        await db.record_season_points(self.db_path, sid, 1,
                                      [("7", 1, 20), ("8", 5, 10)])
        changed = await db.refresh_card_rarities_for_players(
            self.db_path, GUILD, ["7", "8", "nobody"])
        self.assertEqual(changed, 2)
        self.assertEqual((await db.get_player_card(
            self.db_path, GUILD, "7"))["base_rarity"], "rare")
        self.assertEqual((await db.get_player_card(
            self.db_path, GUILD, "8"))["base_rarity"], "uncommon")

    async def test_refresh_rarity_upgrade_snapshots_old_version(self):
        # The version BEFORE the ladder upgrade is saved as its own
        # copy (Cayden, 2026-12-10) — the old card survives for
        # collections while the live card carries the new rarity.
        sid = await self._season_with_points()
        stats = cards.parse_pro_stats(RANKS_PAYLOAD)
        card, _ = await db.mint_player_card(self.db_path, GUILD, "7",
                                            "Seven", stats=stats)
        self.assertEqual(card["base_rarity"], "common")
        await db.save_generated_portrait(self.db_path, GUILD, "7",
                                         b"portrait-bytes", "image/png")
        portrait = await db.get_generated_portrait(self.db_path, GUILD,
                                                   "7")
        await db.record_season_points(self.db_path, sid, 1,
                                      [("7", 1, 20)])
        refreshed = await db.refresh_card_rarity(self.db_path, GUILD,
                                                 "7")
        self.assertEqual(refreshed["base_rarity"], "rare")
        self.assertEqual(refreshed["serial"], card["serial"])
        versions = await db.list_card_versions(self.db_path, GUILD,
                                               "7")
        self.assertEqual(len(versions), 1)
        saved = versions[0]
        self.assertEqual(saved["serial"], card["serial"])
        self.assertEqual(saved["reason"], "rarity_upgrade")
        self.assertEqual(saved["rarity"], "common")
        self.assertEqual(saved["stats"]["strokes_gained"], 8.26)
        self.assertEqual(saved["portrait_version"],
                         portrait["updated_at"])
        self.assertIsNotNone(saved["saved_at"])

    async def test_refresh_rarity_unchanged_snapshots_nothing(self):
        # A refresh that leaves rarity unchanged must snapshot
        # nothing — no history spam from routine refreshes.
        await db.mint_player_card(self.db_path, GUILD, "7", "Seven")
        refreshed = await db.refresh_card_rarity(self.db_path, GUILD,
                                                 "7")
        self.assertEqual(refreshed["base_rarity"], "common")
        self.assertEqual(await db.list_card_versions(self.db_path,
                                                     GUILD, "7"), [])
        # Still nothing after a second no-change refresh.
        await db.refresh_card_rarity(self.db_path, GUILD, "7")
        self.assertEqual(await db.list_card_versions(self.db_path,
                                                     GUILD, "7"), [])

    async def test_refresh_rarities_for_players_snapshots_only_changed(
            self):
        sid = await self._season_with_points()
        await db.mint_player_card(self.db_path, GUILD, "7", "Seven")
        await db.mint_player_card(self.db_path, GUILD, "8", "Eight")
        await db.record_season_points(self.db_path, sid, 1,
                                      [("7", 1, 20)])
        changed = await db.refresh_card_rarities_for_players(
            self.db_path, GUILD, ["7", "8", "nobody"])
        self.assertEqual(changed, 1)
        self.assertEqual((await db.get_player_card(
            self.db_path, GUILD, "7"))["base_rarity"], "rare")
        self.assertEqual((await db.get_player_card(
            self.db_path, GUILD, "8"))["base_rarity"], "common")
        versions7 = await db.list_card_versions(self.db_path, GUILD,
                                                "7")
        self.assertEqual(len(versions7), 1)
        self.assertEqual(versions7[0]["reason"], "rarity_upgrade")
        self.assertEqual(versions7[0]["rarity"], "common")
        self.assertEqual(await db.list_card_versions(self.db_path,
                                                     GUILD, "8"), [])

    async def test_mint_rolls_foil_tier(self):
        # Foil tier (Cayden, 2026-12-10 14:41 MST): the mint roll
        # is stored on the card and rides on the card JSON; a
        # re-mint returns the same card and never re-rolls.
        with mock.patch.object(cards, "roll_foil_tier",
                               return_value=3) as roll:
            card, created = await db.mint_player_card(
                self.db_path, GUILD, "7", "Seven")
            self.assertTrue(created)
            self.assertEqual(card["foil_tier"], 3)
            roll.assert_called_once_with("common")
        with mock.patch.object(cards, "roll_foil_tier",
                               return_value=0):
            plain, _ = await db.mint_player_card(
                self.db_path, GUILD, "8", "Eight")
            self.assertEqual(plain["foil_tier"], 0)
        with mock.patch.object(cards, "roll_foil_tier",
                               return_value=3):
            again, created = await db.mint_player_card(
                self.db_path, GUILD, "8", "Eight")
            self.assertFalse(created)
            self.assertEqual(again["foil_tier"], 0)

    async def test_refresh_rarity_to_epic_sets_foil_tier(self):
        # Ladder upgrade to Epic guarantees at least Tier 1
        # (Cayden, 2026-12-10 14:41 MST) — and the snapshot keeps
        # the OLD foil tier. The real roll is used here (no mock):
        # Epic's T1 chance is 1/1, so the tier is >= 1 whatever
        # the RNG does.
        sid = await self._season_with_points()
        card, _ = await db.mint_player_card(
            self.db_path, GUILD, "7", "Seven")
        self.assertEqual(card["base_rarity"], "common")
        minted_tier = card["foil_tier"]
        # The JSON rarity is the BLEND: base + foil tier.
        self.assertEqual(card["rarity"],
                         cards.blended_rarity("common", minted_tier))
        # Two wins in the season -> Epic.
        await db.record_season_points(self.db_path, sid, 1,
                                      [("7", 1, 20)])
        await db.record_season_points(self.db_path, sid, 2,
                                      [("7", 1, 20)])
        refreshed = await db.refresh_card_rarity(self.db_path, GUILD,
                                                 "7")
        self.assertEqual(refreshed["base_rarity"], "epic")
        # Blend: Epic base + at least Tier 1 shows at least
        # Legendary.
        self.assertEqual(refreshed["rarity"],
                         cards.blended_rarity(
                             "epic", refreshed["foil_tier"]))
        self.assertGreaterEqual(refreshed["foil_tier"], 1)
        versions = await db.list_card_versions(self.db_path, GUILD,
                                               "7")
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0]["reason"], "rarity_upgrade")
        self.assertEqual(versions[0]["rarity"], "common")
        self.assertEqual(versions[0]["foil_tier"], minted_tier)

    async def test_refresh_rarity_rerolls_foil_tier_on_change(self):
        # A non-Epic upgrade re-rolls the tier (Cayden, 2026-12-10
        # 14:41 MST): a card can gain, lose, or change foil tier
        # when its rarity moves.
        sid = await self._season_with_points()
        with mock.patch.object(cards, "roll_foil_tier",
                               return_value=3):
            card, _ = await db.mint_player_card(
                self.db_path, GUILD, "7", "Seven")
        self.assertEqual(card["foil_tier"], 3)
        # One win -> Rare, with the roll forced to 0: the tier is
        # lost.
        await db.record_season_points(self.db_path, sid, 1,
                                      [("7", 1, 20)])
        with mock.patch.object(cards, "roll_foil_tier",
                               return_value=0):
            refreshed = await db.refresh_card_rarity(
                self.db_path, GUILD, "7")
        self.assertEqual(refreshed["base_rarity"], "rare")
        self.assertEqual(refreshed["foil_tier"], 0)
        versions = await db.list_card_versions(self.db_path, GUILD,
                                               "7")
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0]["foil_tier"], 3)
        # A refresh with no rarity change re-rolls nothing and
        # snapshots nothing — the tier stays 0 even with the roll
        # forced to 4.
        with mock.patch.object(cards, "roll_foil_tier",
                               return_value=4):
            again = await db.refresh_card_rarity(
                self.db_path, GUILD, "7")
        self.assertEqual(again["foil_tier"], 0)
        self.assertEqual(len(await db.list_card_versions(
            self.db_path, GUILD, "7")), 1)

    async def test_regenerate_redetermines_foil_tier(self):
        # Regen re-determines the tier with the new rarity
        # (Cayden, 2026-12-10 14:41 MST): the pre-regen version
        # keeps the old tier.
        sid = await self._season_with_points()
        stats = cards.parse_pro_stats(RANKS_PAYLOAD)
        with mock.patch.object(cards, "roll_foil_tier",
                               return_value=0):
            card, _ = await db.mint_player_card(
                self.db_path, GUILD, "7", "Seven", stats=stats)
        self.assertEqual(card["foil_tier"], 0)
        await db.record_season_points(self.db_path, sid, 1,
                                      [("7", 1, 20)])
        await db.record_season_points(self.db_path, sid, 2,
                                      [("7", 1, 20)])
        # The endpoint snapshots first; db-level: snapshot, then regen.
        await db.snapshot_card_version(self.db_path, GUILD, "7",
                                       "card_regen")
        regenerated = await db.regenerate_card_stats(
            self.db_path, GUILD, "7", stats)
        self.assertEqual(regenerated["base_rarity"], "epic")
        # Blend: Epic base + at least Tier 1 shows at least
        # Legendary.
        self.assertEqual(regenerated["rarity"],
                         cards.blended_rarity(
                             "epic", regenerated["foil_tier"]))
        # Epic guarantees at least Tier 1 (real roll, no mock).
        self.assertGreaterEqual(regenerated["foil_tier"], 1)
        versions = await db.list_card_versions(self.db_path, GUILD,
                                               "7")
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0]["reason"], "card_regen")
        self.assertEqual(versions[0]["rarity"], "common")
        self.assertEqual(versions[0]["foil_tier"], 0)

    async def test_featured_set_and_clear(self):
        await db.mint_player_card(self.db_path, GUILD, "111", "Alumec")
        featured = {"course": "The Cliffs", "score": 58, "to_par": -13,
                    "date": "2026-11-14", "label": "Tournament Win"}
        card = await db.set_card_featured(self.db_path, GUILD, "111",
                                          featured)
        self.assertEqual(card["featured"], featured)
        cleared = await db.set_card_featured(self.db_path, GUILD, "111",
                                             None)
        self.assertIsNone(cleared["featured"])
        with self.assertRaises(ValueError):
            await db.set_card_featured(self.db_path, GUILD, "111",
                                       {"course": "X"})
        self.assertIsNone(await db.set_card_featured(
            self.db_path, GUILD, "nobody", featured))

    async def test_fill_card_stats_only_when_partial(self):
        partial = cards.partial_stats(-5.9)
        card, _ = await db.mint_player_card(
            self.db_path, GUILD, "111", "Alumec", stats=partial)
        self.assertTrue(cards.is_partial(card["stats"]))
        full = cards.parse_pro_stats(RANKS_PAYLOAD)
        filled, was_filled = await db.fill_card_stats(
            self.db_path, GUILD, "111", full)
        self.assertTrue(was_filled)
        self.assertEqual(filled["stats"]["strokes_gained"], 8.26)
        # A full snapshot is frozen: a second fill does nothing.
        other = dict(full, strokes_gained=0.0)
        same, was_filled2 = await db.fill_card_stats(
            self.db_path, GUILD, "111", other)
        self.assertFalse(was_filled2)
        self.assertEqual(same["stats"]["strokes_gained"], 8.26)

    async def _open_tournament(self, name="Open"):
        return await db.create_tournament(
            self.db_path, GUILD, name, "stroke", 18,
            "Pebble Beach Golf Links", "4,4,3,4,5,4,3,4,4,"
            "4,3,4,5,4,3,4,5,4", "test", "1")

    async def test_free_repull_grants(self):
        # Free re-roll cap (Cayden, 2026-12-10 10:39 MST): 1 free
        # re-roll per tournament, no stacking. A grant is available
        # for every ACTIVE tournament the player is registered in.
        self.assertEqual(await db.count_free_repulls_available(
            self.db_path, GUILD, "111"), 0)
        t1 = await self._open_tournament("One")
        t2 = await self._open_tournament("Two")
        # Not registered in either: no grants.
        self.assertEqual(await db.count_free_repulls_available(
            self.db_path, GUILD, "111"), 0)
        await db.register_player(self.db_path, t1, "111")
        self.assertEqual(await db.count_free_repulls_available(
            self.db_path, GUILD, "111"), 1)
        await db.register_player(self.db_path, t2, "111")
        self.assertEqual(await db.count_free_repulls_available(
            self.db_path, GUILD, "111"), 2)
        # Consuming one grant spends it — the other tournament's
        # grant is untouched (one free re-roll PER tournament).
        used = await db.consume_free_repull_grant(
            self.db_path, GUILD, "111")
        self.assertEqual(used, t1)
        self.assertEqual(await db.count_free_repulls_available(
            self.db_path, GUILD, "111"), 1)
        used = await db.consume_free_repull_grant(
            self.db_path, GUILD, "111")
        self.assertEqual(used, t2)
        self.assertEqual(await db.count_free_repulls_available(
            self.db_path, GUILD, "111"), 0)
        self.assertIsNone(await db.consume_free_repull_grant(
            self.db_path, GUILD, "111"))

    async def test_free_repull_grant_expires_when_tournament_ends(self):
        # Use it or lose it: an unused grant expires when its
        # tournament ends — nothing banks across tournaments.
        t1 = await self._open_tournament("One")
        await db.register_player(self.db_path, t1, "111")
        self.assertEqual(await db.count_free_repulls_available(
            self.db_path, GUILD, "111"), 1)
        await db.set_tournament_status(self.db_path, t1, "completed")
        self.assertEqual(await db.count_free_repulls_available(
            self.db_path, GUILD, "111"), 0)
        self.assertIsNone(await db.consume_free_repull_grant(
            self.db_path, GUILD, "111"))
        # A tournament in progress still counts (not finalized).
        t2 = await self._open_tournament("Two")
        await db.register_player(self.db_path, t2, "111")
        await db.set_tournament_status(self.db_path, t2, "in_progress")
        self.assertEqual(await db.count_free_repulls_available(
            self.db_path, GUILD, "111"), 1)

    async def test_save_generated_portrait_bonus_skips_history(self):
        # The foil portrait bonus (Cayden, 2026-12-10) must not
        # consume the portrait budget or move the 8-month clock:
        # a bonus save leaves NO row in portrait_generations.
        await db.save_generated_portrait(
            self.db_path, GUILD, "111", b"bonus-bytes", "image/png",
            record_history=False)
        portrait = await db.get_generated_portrait(
            self.db_path, GUILD, "111")
        self.assertEqual(portrait["status"], "ready")
        self.assertEqual(portrait["image"], b"bonus-bytes")
        self.assertEqual(await db.list_portrait_generations(
            self.db_path, GUILD, "111"), [])
        # A normal save records the generation (the budget/clock
        # history) and returns its id.
        gen_id = await db.save_generated_portrait(
            self.db_path, GUILD, "111", b"normal-bytes", "image/png")
        self.assertGreater(gen_id, 0)
        self.assertEqual(len(await db.list_portrait_generations(
            self.db_path, GUILD, "111")), 1)

    async def test_wallet_ledger_accepts_card_repull(self):
        # The 'card_repull' ledger type (Cayden, 2026-12-10) is in
        # WALLET_ENTRY_TYPES and the wallet_ledger CHECK — a
        # 0-credit re-pull row records like the card_regen one.
        entry_id = await db.add_wallet_entry(
            self.db_path, "111", 0, "card_repull",
            description="Card re-pull — GGA-S1-0001")
        self.assertGreater(entry_id, 0)
        entries = await db.get_wallet_entries(self.db_path, "111")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["type"], "card_repull")
        self.assertEqual(entries[0]["amount"], 0)


if __name__ == "__main__":
    unittest.main()
