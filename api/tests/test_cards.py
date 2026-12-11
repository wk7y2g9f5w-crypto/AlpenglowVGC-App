"""API tests for GGA trading-card minting (Cayden, 2026-12-09).

- Uses a FRESH temporary SQLite DB (db.init_db) — never the live bot file.
- Monkeypatches Discord helpers (via ApiTestCase) and the Golf+ stats
  fetch: no network, no Discord calls.
- unittest only; run with: python -m pytest tests/ -q
"""
import sys
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

from test_api import ApiTestCase, run, GUILD  # noqa: E402

import main  # noqa: E402
from src import db  # noqa: E402

# Trimmed round-stats payload (real shape, Alumec, live 2026-12-09).
RANKS_PAYLOAD = {
    "userId": 1341525, "difficulty": "pro", "handicap": -4.687,
    "numBirdies": 3496, "numEagles": 280, "numAlbatrosses": 3,
    "numCondors": 0, "numHoleInOnes": 6, "numFairwaysHit": 4843,
    "numHolesWithFairwaysPlayed": 12824, "numGreensInRegulation": 9994,
    "numHolesPlayed": 17066, "strokesGained": 8.263,
    "strokesGainedOffTheTee": 0.396,
    "strokesGainedApproachTheGreen": 2.69,
    "strokesGainedAroundTheGreen": 0.287,
    "strokesGainedPutting": 4.891, "bestRoundScore": 57,
    "bestRoundCourse": "wolf creek", "longestDriveCourse": "canyons",
    "longestDriveHole": 17, "longestDriveDistance": 465.75048828125,
    "longestHoleOutCourse": "wolf creek", "longestHoleOutHole": 1,
    "longestHoleOutDistance": 206.41037768554696,
    "strokesGainedRanking": "1257th",
}

FEATURED = {"course": "The Cliffs", "score": 58, "to_par": -13,
            "date": "2026-11-14", "label": "Tournament Win"}


class CardsApiTestCase(ApiTestCase):
    """Trading-card minting endpoints."""

    def _seed_profile(self, uid="123", username="Alumec",
                      golf_user_id=1341525, handicap=-5.9):
        run(db.save_gate_profile(
            self.db_path, GUILD, uid, username, golf_user_id, handicap,
            ["protour"]))

    def _fake_stats(self, payload):
        orig = main.fetch_golfplus_pro_stats

        async def fake(user_id):
            return payload

        main.fetch_golfplus_pro_stats = fake
        self.addCleanup(setattr, main, "fetch_golfplus_pro_stats", orig)

    def _mint(self, uid="123"):
        return self.client.post("/api/players/me/card/mint",
                                headers=self.h(uid))

    # -- mint ----------------------------------------------------------
    def test_get_my_card_404_when_none(self):
        r = self.client.get("/api/players/me/card",
                            headers=self.h("123"))
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "card_not_found")

    def test_mint_requires_gate_profile(self):
        r = self._mint("123")
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "no_gate_profile")

    def test_mint_creates_card_and_is_idempotent(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        r = self._mint("123")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body["created"])
        card = body["card"]
        self.assertEqual(card["serial"], "GGA-S1-0001")
        self.assertEqual(card["base_rarity"], "common")
        self.assertEqual(card["edition"], "1/1")
        self.assertEqual(card["golfplus_username"], "Alumec")
        self.assertEqual(card["stats"]["pro_handicap_display"], "+4.687")
        self.assertEqual(card["stats"]["strokes_gained"], 8.26)
        # No placed portrait -> the first stash avatar (stash-01),
        # auto-assigned at mint (Cayden, 2026-12-09).
        self.assertEqual(card.get("avatar_asset"),
                         "assets/avatars/stash/stash-01.webp")
        # Random features are stored at mint (never re-rolled) and no
        # card photo is on file yet.
        self.assertEqual(set(card["avatar_features"]), {
            "hair", "hair_colour", "eyes", "eye_colour", "eyebrows",
            "ears", "nose", "cap_colour", "cap_style", "jersey_colour",
            "facial_hair", "expression", "background", "pose"})
        self.assertFalse(card["has_card_photo"])
        self.assertEqual(card["stats"]["best_round"],
                         {"score": 57, "course": "Wolf Creek"})
        self.assertNotIn("numRoundsPlayed", card["stats"])
        # Minting twice returns the same card — never a duplicate.
        r2 = self._mint("123")
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertFalse(r2.json()["created"])
        self.assertEqual(r2.json()["card"]["serial"], "GGA-S1-0001")
        self.assertEqual(r2.json()["card"]["id"], card["id"])

    def test_mint_rolls_foil_tier(self):
        # Foil tier (Cayden, 2026-12-10 14:41 MST): the mint roll
        # lands on the card JSON as an int tier 0-4. Forced here,
        # never statistics.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        with mock.patch.object(db.cards, "roll_foil_tier",
                               return_value=3):
            r = self._mint("123")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["card"]["foil_tier"], 3)
        # A second player rolls a miss.
        self._seed_profile(uid="456", username="Plain",
                           golf_user_id=999998)
        with mock.patch.object(db.cards, "roll_foil_tier",
                               return_value=0):
            r = self._mint("456")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["card"]["foil_tier"], 0)

    def test_mint_card_json_blends_rarity_with_foil(self):
        # Rarity/foil blend (Cayden, 2026-12-10 23:49 MST): the
        # card JSON carries the DISPLAYED (blended) rarity in
        # "rarity" and the results-ladder base in "base_rarity".
        # Common base + forced Tier 3 foil shows as Epic.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        with mock.patch.object(db.cards, "roll_foil_tier",
                               return_value=3):
            r = self._mint("123")
        self.assertEqual(r.status_code, 200, r.text)
        card = r.json()["card"]
        self.assertEqual(card["base_rarity"], "common")
        self.assertEqual(card["foil_tier"], 3)
        self.assertEqual(card["rarity"], "epic")
        # No foil: displayed == base.
        self._seed_profile(uid="456", username="Plain",
                           golf_user_id=999998)
        with mock.patch.object(db.cards, "roll_foil_tier",
                               return_value=0):
            r = self._mint("456")
        self.assertEqual(r.status_code, 200, r.text)
        card = r.json()["card"]
        self.assertEqual(card["base_rarity"], "common")
        self.assertEqual(card["rarity"], "common")

    def test_mint_alumec_card_no_longer_carries_josh_portrait(self):
        # Josh un-placed (Cayden, 2026-12-10): Alumec's minted card
        # no longer advertises the bundled Josh portrait — he gets
        # a stash avatar like everyone else, and his card is free to
        # regenerate its image.
        self._seed_profile("636300639814549513", "Alumec")
        self._fake_stats(RANKS_PAYLOAD)
        r = self._mint("636300639814549513")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            r.json()["card"]["avatar_asset"],
            "assets/avatars/stash/stash-01.webp")
        self.assertFalse(r.json()["card"]["placed"])

    # -- card photo (opt-in likeness reference, never shown) --------
    # 1x1 PNG bytes.
    PHOTO_PNG = bytes.fromhex(
        "89504e470d0a1a0a0000000d494844520000000100000001080200"
        "0000907753de0000000c4944415478da6360000000020001e221"
        "bc330000000049454e44ae426082")

    def _photo(self, uid="123", data=None, filename="photo.png",
               ctype="image/png"):
        return self.client.post(
            "/api/players/me/card/photo", headers=self.h(uid),
            files={"photo": (filename, data if data is not None
                             else self.PHOTO_PNG, ctype)})

    def test_card_photo_upload_and_delete(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")  # card must exist to report has_card_photo
        r = self._photo()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["stored"])
        self.assertTrue(r.json()["has_card_photo"])
        self.assertEqual(r.json()["bytes"], len(self.PHOTO_PNG))
        # The card reports the photo's presence — but the photo bytes
        # are never in the card JSON (it is never shown or served).
        card = self.client.get("/api/players/me/card",
                               headers=self.h("123")).json()["card"]
        self.assertTrue(card["has_card_photo"])
        self.assertNotIn("photo", card)
        d = self.client.delete("/api/players/me/card/photo",
                               headers=self.h("123"))
        self.assertEqual(d.status_code, 200, d.text)
        self.assertTrue(d.json()["deleted"])
        card2 = self.client.get("/api/players/me/card",
                                headers=self.h("123")).json()["card"]
        self.assertFalse(card2["has_card_photo"])
        d2 = self.client.delete("/api/players/me/card/photo",
                                headers=self.h("123"))
        self.assertFalse(d2.json()["deleted"])

    def test_card_photo_requires_gate_profile(self):
        r = self._photo()
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "no_gate_profile")

    def test_card_photo_rejects_non_image(self):
        self._seed_profile()
        r = self._photo(data=b"not an image at all")
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"], "photo_not_image")
        r2 = self._photo(ctype="text/plain")
        self.assertEqual(r2.status_code, 422, r2.text)
        self.assertEqual(r2.json()["code"], "photo_not_image")

    def test_card_photo_rejects_too_large(self):
        self._seed_profile()
        big = b"\x89PNG\r\n\x1a\n" + b"\x00" * (5 * 1024 * 1024)
        r = self._photo(data=big)
        self.assertEqual(r.status_code, 413, r.text)
        self.assertEqual(r.json()["code"], "photo_too_large")

    # -- Golf+ avatar (likeness reference, never shown) --------------
    AVATAR_URL = ("https://scontent-ord5-2.oculuscdn.com/v/t64.5771-25/"
                  "avatar.png")

    def _fake_golfplus_avatar(self, url=None, download=None):
        orig_url = main.fetch_golfplus_profile_image_url
        orig_dl = main.download_golfplus_avatar

        async def fake_url(username):
            return url

        async def fake_dl(u):
            return download

        main.fetch_golfplus_profile_image_url = fake_url
        main.download_golfplus_avatar = fake_dl
        self.addCleanup(setattr, main,
                        "fetch_golfplus_profile_image_url", orig_url)
        self.addCleanup(setattr, main,
                        "download_golfplus_avatar", orig_dl)

    def _golfplus_avatar(self, uid="123"):
        return self.client.post(
            "/api/players/me/card/golfplus-avatar",
            headers=self.h(uid))

    def test_golfplus_avatar_use_success(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self._fake_golfplus_avatar(
            url=self.AVATAR_URL, download=(self.PHOTO_PNG, "image/png"))
        r = self._golfplus_avatar()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["stored"])
        self.assertTrue(r.json()["has_card_photo"])
        self.assertEqual(r.json()["avatar_source"], "golfplus")
        self.assertEqual(r.json()["bytes"], len(self.PHOTO_PNG))
        card = self.client.get("/api/players/me/card",
                               headers=self.h("123")).json()["card"]
        self.assertTrue(card["has_card_photo"])
        self.assertEqual(card["avatar_source"], "golfplus")
        self.assertNotIn("photo", card)

    def test_golfplus_avatar_requires_gate_profile(self):
        self._fake_golfplus_avatar(
            url=self.AVATAR_URL, download=(self.PHOTO_PNG, "image/png"))
        r = self._golfplus_avatar()
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "no_gate_profile")

    def test_golfplus_avatar_missing_when_golfplus_has_none(self):
        self._seed_profile()
        self._fake_golfplus_avatar(url=None)
        r = self._golfplus_avatar()
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "golfplus_avatar_missing")

    def test_golfplus_avatar_download_failure(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self._fake_golfplus_avatar(url=self.AVATAR_URL, download=None)
        r = self._golfplus_avatar()
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"],
                         "golfplus_avatar_download_failed")
        # Nothing stored: the card is still without a reference.
        card = self.client.get("/api/players/me/card",
                               headers=self.h("123")).json()["card"]
        self.assertFalse(card["has_card_photo"])
        self.assertIsNone(card["avatar_source"])

    def test_golfplus_avatar_delete_only_when_golfplus(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self._fake_golfplus_avatar(
            url=self.AVATAR_URL, download=(self.PHOTO_PNG, "image/png"))
        self.assertEqual(self._golfplus_avatar().status_code, 200)
        d = self.client.delete(
            "/api/players/me/card/golfplus-avatar",
            headers=self.h("123"))
        self.assertEqual(d.status_code, 200, d.text)
        self.assertTrue(d.json()["deleted"])
        card = self.client.get("/api/players/me/card",
                               headers=self.h("123")).json()["card"]
        self.assertFalse(card["has_card_photo"])
        self.assertIsNone(card["avatar_source"])
        d2 = self.client.delete(
            "/api/players/me/card/golfplus-avatar",
            headers=self.h("123"))
        self.assertEqual(d2.status_code, 404, d2.text)
        self.assertEqual(d2.json()["code"], "golfplus_avatar_missing")
        # An uploaded photo is NOT removed by the Golf+ delete.
        self.assertEqual(self._photo().status_code, 200)
        d3 = self.client.delete(
            "/api/players/me/card/golfplus-avatar",
            headers=self.h("123"))
        self.assertEqual(d3.status_code, 404, d3.text)
        card2 = self.client.get("/api/players/me/card",
                                headers=self.h("123")).json()["card"]
        self.assertTrue(card2["has_card_photo"])
        self.assertEqual(card2["avatar_source"], "upload")

    def test_golfplus_avatar_replaces_upload_and_vice_versa(self):
        # One likeness reference per player; latest choice wins.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self.assertEqual(self._photo().status_code, 200)
        card = self.client.get("/api/players/me/card",
                               headers=self.h("123")).json()["card"]
        self.assertEqual(card["avatar_source"], "upload")
        self._fake_golfplus_avatar(
            url=self.AVATAR_URL, download=(self.PHOTO_PNG, "image/png"))
        self.assertEqual(self._golfplus_avatar().status_code, 200)
        card2 = self.client.get("/api/players/me/card",
                                headers=self.h("123")).json()["card"]
        self.assertEqual(card2["avatar_source"], "golfplus")
        self.assertEqual(self._photo().status_code, 200)
        card3 = self.client.get("/api/players/me/card",
                                headers=self.h("123")).json()["card"]
        self.assertEqual(card3["avatar_source"], "upload")

    def test_get_my_card_lazily_claims_stash_avatar(self):
        # A card minted before stash auto-assign (no claim on file)
        # picks its stash avatar up the first time the owner opens
        # Profile — the GET assigns idempotently.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        run(db._execute(
            self.db_path,
            "DELETE FROM stash_avatar_claims WHERE discord_id = '123'"))
        card = self.client.get("/api/players/me/card",
                               headers=self.h("123")).json()["card"]
        self.assertEqual(card["avatar_asset"],
                         "assets/avatars/stash/stash-01.webp")
        # Second read keeps the same claim — never re-rolled.
        card2 = self.client.get("/api/players/me/card",
                                headers=self.h("123")).json()["card"]
        self.assertEqual(card2["avatar_asset"],
                         "assets/avatars/stash/stash-01.webp")

    def test_mint_serials_sequence(self):
        self._seed_profile("123", "Alumec")
        self._seed_profile("456", "Bob", golf_user_id=999, handicap=2.0)
        self._fake_stats(RANKS_PAYLOAD)
        self.assertEqual(self._mint("123").json()["card"]["serial"],
                         "GGA-S1-0001")
        self.assertEqual(self._mint("456").json()["card"]["serial"],
                         "GGA-S1-0002")

    def test_mint_partial_then_filled(self):
        self._seed_profile()
        self._fake_stats(None)  # Golf+ unreachable at mint time.
        r = self._mint("123")
        card = r.json()["card"]
        self.assertTrue(card["stats"]["partial"])
        self.assertEqual(card["stats"]["pro_handicap_display"], "+5.9")
        # Next mint call fills in the full snapshot (same serial).
        self._fake_stats(RANKS_PAYLOAD)
        r2 = self._mint("123")
        card2 = r2.json()["card"]
        self.assertFalse(r2.json()["created"])
        self.assertEqual(card2["serial"], "GGA-S1-0001")
        self.assertFalse(card2["stats"]["partial"])
        self.assertEqual(card2["stats"]["strokes_gained"], 8.26)

    def test_mint_rarity_from_points(self):
        sid = run(db.create_season(self.db_path, GUILD, "Fall 2026",
                                   "123"))
        run(db.record_season_points(self.db_path, sid, self.t_open,
                                    [("123", 1, 20)]))
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        card = self._mint("123").json()["card"]
        self.assertEqual(card["base_rarity"], "rare")

    def test_mint_rarity_five_top_tens_one_season_is_rare(self):
        sid = run(db.create_season(self.db_path, GUILD, "Fall 2026",
                                   "123"))
        # Five top-10s in one season -> Rare (Cayden, 2026-12-09).
        for tid, pos in enumerate((5, 6, 7, 8, 9), start=1):
            run(db.record_season_points(self.db_path, sid, tid,
                                        [("123", pos, 5)]))
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        card = self._mint("123").json()["card"]
        self.assertEqual(card["base_rarity"], "rare")

    def test_mint_rarity_four_top_tens_stays_uncommon(self):
        sid = run(db.create_season(self.db_path, GUILD, "Fall 2026",
                                   "123"))
        for tid, pos in enumerate((5, 6, 7, 8), start=1):
            run(db.record_season_points(self.db_path, sid, tid,
                                        [("123", pos, 5)]))
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        card = self._mint("123").json()["card"]
        self.assertEqual(card["base_rarity"], "uncommon")

    def test_mint_rarity_top_tens_split_across_league_seasons_rare(self):
        sid = run(db.create_season(self.db_path, GUILD, "Fall 2026",
                                   "123"))
        sid2 = run(db.create_season(self.db_path, GUILD, "Spring 2027",
                                    "123"))
        # 3 top-10s in Fall + 2 in Spring: ONE card season (Cayden,
        # 2026-12-09) -- the league-season split adds up to 5 -> Rare.
        for tid, pos in enumerate((5, 6, 7), start=1):
            run(db.record_season_points(self.db_path, sid, tid,
                                        [("123", pos, 5)]))
        for tid, pos in enumerate((5, 6), start=1):
            run(db.record_season_points(self.db_path, sid2, tid,
                                        [("123", pos, 5)]))
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        card = self._mint("123").json()["card"]
        self.assertEqual(card["base_rarity"], "rare")

    # -- mint by username (in-app, no Discord verification) --------
    GOLF_USER = {"userId": 1341525, "username": "Alumec",
                 "discriminator": "8204"}

    def _fake_member(self, value=True):
        orig = main.fetch_guild_member

        async def fake(discord_id):
            return value

        main.fetch_guild_member = fake
        self.addCleanup(setattr, main, "fetch_guild_member", orig)

    def _fake_golfplus_user(self, user):
        orig = main.fetch_golfplus_user

        async def fake(username):
            return user

        main.fetch_golfplus_user = fake
        self.addCleanup(setattr, main, "fetch_golfplus_user", orig)

    def _mint_by_username(self, uid="123", username="Alumec"):
        return self.client.post(
            "/api/players/me/card/mint-by-username",
            headers=self.h(uid),
            json={"golfplus_username": username})

    def test_mint_by_username_success(self):
        self._fake_member(True)
        self._fake_golfplus_user(dict(self.GOLF_USER))
        self._fake_stats(RANKS_PAYLOAD)
        r = self._mint_by_username()
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body["created"])
        card = body["card"]
        self.assertEqual(card["serial"], "GGA-S1-0001")
        self.assertFalse(card["stats"]["partial"])
        self.assertEqual(card["stats"]["strokes_gained"], 8.26)
        # The gate profile is saved from the in-app input, so later
        # mint/refresh calls work as if verified in Discord.
        profile = run(db.get_gate_profile(self.db_path, GUILD, "123"))
        self.assertIsNotNone(profile)
        self.assertEqual(profile["golf_username"], "Alumec")
        self.assertEqual(profile["golf_user_id"], 1341525)
        self.assertEqual(profile["tours"], ["protour", "ggaccessible"])
        # Second call returns the same card — never a duplicate.
        r2 = self._mint_by_username()
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertFalse(r2.json()["created"])
        self.assertEqual(r2.json()["card"]["serial"], "GGA-S1-0001")

    def test_mint_by_username_requires_guild_member(self):
        self._fake_member(False)
        r = self._mint_by_username()
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "not_guild_member")

    def test_mint_by_username_guild_check_unavailable(self):
        self._fake_member(None)
        r = self._mint_by_username()
        self.assertEqual(r.status_code, 503, r.text)
        self.assertEqual(r.json()["code"], "guild_check_unavailable")

    def test_mint_by_username_golfplus_not_found(self):
        self._fake_member(True)
        self._fake_golfplus_user(None)
        r = self._mint_by_username(username="Nobody")
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "golfplus_user_not_found")

    def test_mint_by_username_taken_by_another_account(self):
        self._seed_profile("456", "Alumec")
        self._fake_member(True)
        self._fake_golfplus_user(dict(self.GOLF_USER))
        r = self._mint_by_username("123")
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "golfplus_username_taken")

    def test_mint_by_username_blank_is_422(self):
        self._fake_member(True)
        r = self._mint_by_username(username="   ")
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"], "golfplus_username_invalid")

    def test_mint_by_username_partial_when_golfplus_stats_down(self):
        # Full stats at mint, partial only as fallback (same as the
        # Discord path): the card still mints with the handicap.
        self._fake_member(True)
        self._fake_golfplus_user(dict(self.GOLF_USER))
        self._fake_stats(None)
        r = self._mint_by_username()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["card"]["stats"]["partial"])

    # -- reads ---------------------------------------------------------
    def test_get_card_by_serial(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        r = self.client.get("/api/cards/GGA-S1-0001",
                            headers=self.h("123"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["card"]["golfplus_username"], "Alumec")
        r = self.client.get("/api/cards/GGA-S1-9999",
                            headers=self.h("123"))
        self.assertEqual(r.status_code, 404, r.text)

    def test_get_other_players_card_is_public(self):
        # Cards are public to any authenticated member (Cayden,
        # 2026-12-09: long-press a name to see their profile) —
        # no crew gate on the read itself.
        self._seed_profile("123", "Alumec")
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        r = self.client.get("/api/players/123/card",
                            headers=self.h("456"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["card"]["serial"], "GGA-S1-0001")
        self.assertFalse(r.json()["card"]["stats_hidden"])

    # -- hide my stats (card back only; front always visible) -----
    def _set_privacy(self, uid="123", hide=True):
        return self.client.post("/api/players/me/card/privacy",
                                headers=self.h(uid),
                                json={"hide_stats": hide})

    def test_card_privacy_requires_card(self):
        r = self._set_privacy("123", True)
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "card_not_found")

    def test_hidden_stats_omitted_for_others_not_owner_or_crew(self):
        self._seed_profile("123", "Alumec")
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        r = self._set_privacy("123", True)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["card"]["hide_stats"])
        # Another player: front visible, back omitted.
        other = self.client.get("/api/players/123/card",
                                headers=self.h("456")).json()["card"]
        self.assertTrue(other["stats_hidden"])
        self.assertEqual(other["base_rarity"], "common")
        self.assertEqual(other["stats"]["pro_handicap_display"],
                         "+4.687")
        self.assertEqual(other["stats"]["strokes_gained"], 8.26)
        for key in ("strokes_gained_tee", "strokes_gained_approach",
                    "strokes_gained_greenside", "strokes_gained_putting",
                    "strokes_gained_rank", "best_round",
                    "longest_drive", "longest_hole_out",
                    "fairways_hit_pct", "greens_in_reg_pct", "birdies",
                    "eagles", "albatrosses", "condors", "hole_in_ones"):
            self.assertIsNone(other["stats"][key], key)
        # Same serial lookup hides the back the same way.
        by_serial = self.client.get("/api/cards/GGA-S1-0001",
                                    headers=self.h("456")).json()["card"]
        self.assertTrue(by_serial["stats_hidden"])
        self.assertIsNone(by_serial["stats"]["best_round"])
        # Owner still sees everything.
        mine = self.client.get("/api/players/123/card",
                               headers=self.h("123")).json()["card"]
        self.assertFalse(mine["stats_hidden"])
        self.assertEqual(mine["stats"]["best_round"],
                         {"score": 57, "course": "Wolf Creek"})
        # Crew sees everything too.
        self._crew(True)
        crew = self.client.get("/api/players/123/card",
                               headers=self.h("456")).json()["card"]
        self.assertFalse(crew["stats_hidden"])
        self.assertEqual(crew["stats"]["best_round"],
                         {"score": 57, "course": "Wolf Creek"})
        # Unhiding restores the back for everyone.
        self.assertEqual(self._set_privacy("123", False).status_code,
                         200)
        shown = self.client.get("/api/players/123/card",
                                headers=self.h("456")).json()["card"]
        self.assertFalse(shown["stats_hidden"])
        self.assertEqual(shown["stats"]["best_round"],
                         {"score": 57, "course": "Wolf Creek"})

    # -- rarity refresh -------------------------------------------------
    # -- crew refresh ----------------------------------------------------
    def _refresh(self, uid="123", caller="456"):
        return self.client.post(
            f"/api/players/{uid}/card/refresh", headers=self.h(caller))

    def test_crew_refresh_fills_partial_but_never_recomputes_rarity(self):
        self._seed_profile()
        self._fake_stats(None)  # Golf+ unreachable at mint time.
        card = self._mint("123").json()["card"]
        self.assertTrue(card["stats"]["partial"])
        self.assertEqual(card["base_rarity"], "common")
        # A win lands after mint: rarity must NOT recompute on
        # refresh — a minted card is locked (Cayden, 2026-12-10).
        sid = run(db.create_season(self.db_path, GUILD, "Fall 2026",
                                   "123"))
        run(db.record_season_points(self.db_path, sid, self.t_open,
                                    [("123", 1, 20)]))
        self._fake_stats(RANKS_PAYLOAD)
        self._crew(True)
        r = self._refresh("123")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["created"])
        refreshed = r.json()["card"]
        self.assertEqual(refreshed["serial"], "GGA-S1-0001")
        self.assertFalse(refreshed["stats"]["partial"])
        self.assertEqual(refreshed["stats"]["strokes_gained"], 8.26)
        self.assertEqual(refreshed["base_rarity"], "common")

    def test_crew_refresh_is_idempotent(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self._crew(True)
        r1 = self._refresh("123")
        r2 = self._refresh("123")
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(r1.json()["card"]["id"],
                         r2.json()["card"]["id"])
        self.assertEqual(r2.json()["card"]["serial"], "GGA-S1-0001")

    def test_crew_refresh_non_crew_403(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        r = self._refresh("123")
        self.assertEqual(r.status_code, 403, r.text)

    def test_crew_refresh_404_no_card_or_profile(self):
        self._crew(True)
        r = self._refresh("999")
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "no_gate_profile")
        # Gate profile but no card yet: nothing to refresh.
        self._seed_profile(uid="789", username="NoCard",
                           golf_user_id=999999)
        r = self._refresh("789")
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "card_not_found")

    def test_crew_refresh_triggers_pending_portrait(self):
        # A likeness on file + eligible: refresh starts the
        # generation (same auto-queue rules as mint) — the scheduler
        # is captured, not run, so no OpenAI call happens here.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        run(db.save_card_photo(self.db_path, GUILD, "123",
                               b"fake-png-bytes", "image/png",
                               source="upload"))
        scheduled = []
        orig_schedule = main._schedule_portrait_generation

        def fake_schedule(discord_id, *, force=False, **kw):
            if not kw.get("bonus"):
                scheduled.append((str(discord_id), force))
            return True

        main._schedule_portrait_generation = fake_schedule
        self.addCleanup(setattr, main, "_schedule_portrait_generation",
                        orig_schedule)
        self._crew(True)
        r = self._refresh("123")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(scheduled, [("123", False)])

    def test_crew_refresh_portrait_failure_never_fails_refresh(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        orig_trigger = main._trigger_portrait_generation

        async def boom(discord_id):
            raise RuntimeError("portrait exploded")

        main._trigger_portrait_generation = boom
        self.addCleanup(setattr, main, "_trigger_portrait_generation",
                        orig_trigger)
        self._crew(True)
        r = self._refresh("123")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["card"]["serial"], "GGA-S1-0001")

    # -- Cayden-only card regeneration ----------------------------------
    # (Cayden, 2026-12-10: a minted card is LOCKED, so the deliberate
    # re-roll — full stats + rarity, same serial — belongs to Cayden
    # alone. First regen per card season is free; additional ones are
    # charged at CARD_REGEN_COST_CREDITS each, no cap — 2026-12-10
    # 13:15 MST. The portrait is never touched.)
    CAYDEN = "636300639814549513"

    def _regen(self, uid="123", caller=CAYDEN):
        return self.client.post(
            f"/api/players/{uid}/card/regenerate",
            headers=self.h(caller))

    def _patch_regen_cost(self, cost):
        # Cost is server-driven (cards.CARD_REGEN_COST_CREDITS);
        # patch the one constant, restore after the test.
        orig = main.cards.CARD_REGEN_COST_CREDITS
        main.cards.CARD_REGEN_COST_CREDITS = cost
        self.addCleanup(setattr, main.cards, "CARD_REGEN_COST_CREDITS",
                        orig)

    def test_owner_regen_locks_stats_recomputes_rarity_same_serial(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        card = self._mint("123").json()["card"]
        self.assertEqual(card["base_rarity"], "common")
        self.assertEqual(card["stats"]["strokes_gained"], 8.26)
        # Golf+ stats move and a win lands: rarity recomputes, the
        # complete season snapshot stays locked (never fetched).
        changed = {**RANKS_PAYLOAD, "strokesGained": 5.5,
                   "handicap": -2.0}
        self._fake_stats(changed)
        sid = run(db.create_season(self.db_path, GUILD, "Fall 2026",
                                   "123"))
        run(db.record_season_points(self.db_path, sid, self.t_open,
                                    [("123", 1, 20)]))
        r = self._regen("123")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["created"])
        regenerated = r.json()["card"]
        self.assertEqual(regenerated["serial"], "GGA-S1-0001")
        self.assertEqual(regenerated["stats"]["strokes_gained"], 8.26)
        self.assertEqual(
            regenerated["stats"]["pro_handicap_display"], "+4.687")
        self.assertEqual(regenerated["base_rarity"], "rare")

    def test_regen_non_owner_403_including_crew(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        # The card's own owner, not Cayden, not crew.
        r = self._regen("123", caller="123")
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "not_card_regen_owner")
        # Crew is not Cayden either.
        self._crew(True)
        r = self._regen("123", caller="456")
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "not_card_regen_owner")

    def test_regen_second_time_same_season_succeeds_free(self):
        # Cayden, 2026-12-10 13:15 MST: NO limit on regeneration
        # when credits are charged — the first regen per season is
        # free (included), additional ones are charged, no cap. A
        # second regen in the same season now SUCCEEDS (and, while
        # the price is 0, charges 0).
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        r1 = self._regen("123")
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertTrue(r1.json()["free"])
        self.assertEqual(r1.json()["cost_charged"], 0)
        r2 = self._regen("123")
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertFalse(r2.json()["free"])
        self.assertEqual(r2.json()["cost_charged"], 0)
        self.assertEqual(run(db.count_card_regenerations_this_season(
            self.db_path, GUILD, "123")), 2)
        entries = run(db.get_wallet_entries(self.db_path, self.CAYDEN))
        charges = [e for e in entries if e["type"] == "card_regen"]
        self.assertEqual(len(charges), 2)
        self.assertEqual([c["amount"] for c in charges], [0, 0])

    def test_regen_404_no_card_or_profile(self):
        r = self._regen("999")
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "no_gate_profile")
        # Gate profile but no card yet: nothing to regenerate.
        self._seed_profile(uid="789", username="NoCard",
                           golf_user_id=999999)
        r = self._regen("789")
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "card_not_found")

    def test_regen_leaves_portrait_untouched(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        run(db.save_generated_portrait(self.db_path, GUILD, "123",
                                       b"portrait-bytes", "image/png"))
        before = run(db.get_generated_portrait(self.db_path, GUILD,
                                               "123"))
        self.assertEqual(before["status"], "ready")
        with mock.patch.object(db.cards, "roll_foil_tier",
                               return_value=0):
            r = self._regen("123")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["card"]["portrait_status"], "ready")
        after = run(db.get_generated_portrait(self.db_path, GUILD,
                                              "123"))
        self.assertEqual(after["image"], before["image"])
        self.assertEqual(after["status"], "ready")
        self.assertEqual(after["updated_at"], before["updated_at"])
        # The regen itself was recorded.
        self.assertEqual(run(db.count_card_regenerations_this_season(
            self.db_path, GUILD, "123")), 1)

    def test_regen_snapshots_pre_regen_version(self):
        # The version BEFORE the change is saved as its own copy
        # (Cayden, 2026-12-10) — the old card survives for
        # collections while the live card carries the new values.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        card = self._mint("123").json()["card"]
        self.assertEqual(card["stats"]["strokes_gained"], 8.26)
        self.assertEqual(card["base_rarity"], "common")
        run(db.save_generated_portrait(self.db_path, GUILD, "123",
                                       b"portrait-bytes", "image/png"))
        portrait = run(db.get_generated_portrait(self.db_path, GUILD,
                                                 "123"))
        changed = {**RANKS_PAYLOAD, "strokesGained": 5.5}
        self._fake_stats(changed)
        sid = run(db.create_season(self.db_path, GUILD, "Fall 2026",
                                   "123"))
        run(db.record_season_points(self.db_path, sid, self.t_open,
                                    [("123", 1, 20)]))
        r = self._regen("123")
        self.assertEqual(r.status_code, 200, r.text)
        live = r.json()["card"]
        self.assertEqual(live["stats"]["strokes_gained"], 8.26)
        self.assertEqual(live["base_rarity"], "rare")
        versions = run(db.list_card_versions(self.db_path, GUILD,
                                             "123"))
        self.assertEqual(len(versions), 1)
        saved = versions[0]
        self.assertEqual(saved["serial"], "GGA-S1-0001")
        self.assertEqual(saved["reason"], "card_regen")
        self.assertEqual(saved["stats"]["strokes_gained"], 8.26)
        self.assertEqual(saved["rarity"], "common")
        self.assertEqual(saved["portrait_version"],
                         portrait["updated_at"])
        self.assertIsNotNone(saved["saved_at"])
        # A second regen snapshots the first regen's version too —
        # every change saves the version before it.
        r2 = self._regen("123")
        self.assertEqual(r2.status_code, 200, r2.text)
        versions = run(db.list_card_versions(self.db_path, GUILD,
                                             "123"))
        self.assertEqual(len(versions), 2)
        self.assertEqual(versions[1]["stats"]["strokes_gained"], 8.26)
        self.assertEqual(versions[1]["rarity"], "rare")

    def test_regen_redetermines_foil_tier(self):
        # Regen re-determines the foil tier with the new rarity
        # (Cayden, 2026-12-10 14:41 MST): a Common card that
        # becomes Epic on regen is guaranteed at least Tier 1, and
        # the snapshot keeps the old tier. The real roll is used
        # (no mock): Epic's T1 chance is 1/1.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        with mock.patch.object(db.cards, "roll_foil_tier",
                               return_value=0):
            card = self._mint("123").json()["card"]
        self.assertEqual(card["rarity"], "common")
        self.assertEqual(card["foil_tier"], 0)
        sid = run(db.create_season(self.db_path, GUILD, "Fall 2026",
                                   "123"))
        run(db.record_season_points(self.db_path, sid, self.t_open,
                                    [("123", 1, 20)]))
        run(db.record_season_points(self.db_path, sid, self.t_inprog,
                                    [("123", 1, 20)]))
        r = self._regen("123")
        self.assertEqual(r.status_code, 200, r.text)
        live = r.json()["card"]
        self.assertEqual(live["base_rarity"], "epic")
        # Blend: Epic base + at least Tier 1 shows at least
        # Legendary.
        self.assertEqual(live["rarity"],
                         db.cards.blended_rarity(
                             "epic", live["foil_tier"]))
        self.assertGreaterEqual(live["foil_tier"], 1)
        versions = run(db.list_card_versions(self.db_path, GUILD,
                                             "123"))
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0]["reason"], "card_regen")
        self.assertEqual(versions[0]["rarity"], "common")
        self.assertEqual(versions[0]["foil_tier"], 0)

    def test_regen_cost_zero_records_zero_ledger_row(self):
        # Cayden, 2026-12-10 12:07 MST: the regen costs 0 credits
        # for now — free — but the charge is still recorded in the
        # Wallet ledger so the cost is visible in history, and the
        # card JSON carries the server-driven cost for the app.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        card = self._mint("123").json()["card"]
        self.assertEqual(card["regen_cost_credits"], 0)
        r = self._regen("123")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["card"]["regen_cost_credits"], 0)
        entries = run(db.get_wallet_entries(self.db_path, self.CAYDEN))
        charges = [e for e in entries if e["type"] == "card_regen"]
        self.assertEqual(len(charges), 1)
        self.assertEqual(charges[0]["amount"], 0)
        self.assertIn("GGA-S1-0001", charges[0]["description"])

    def test_regen_insufficient_balance_402_and_consumes_nothing(self):
        # Once the cost is raised, a caller who cannot afford a PAID
        # regen gets 402 — and nothing is consumed: no regen
        # recorded, no ledger row, the card untouched. The FIRST
        # regen is always free (Cayden, 2026-12-10 13:15 MST), so
        # the 402 can only fire on the second regen onward.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        # Auth upserts the caller (as a login would), so Cayden
        # holds the 1,000-credit starting balance — price the regen
        # above it to prove the 402 on the paid regen.
        self._patch_regen_cost(1500)
        r1 = self._regen("123")
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertTrue(r1.json()["free"])
        r = self._regen("123")
        self.assertEqual(r.status_code, 402, r.text)
        self.assertEqual(r.json()["code"], "insufficient_credits")
        self.assertEqual(r.json()["cost"], 1500)
        self.assertEqual(r.json()["balance"], 1000)
        self.assertEqual(run(db.count_card_regenerations_this_season(
            self.db_path, GUILD, "123")), 1)
        entries = run(db.get_wallet_entries(self.db_path, self.CAYDEN))
        charges = [e for e in entries if e["type"] == "card_regen"]
        self.assertEqual(len(charges), 1)  # the free regen's 0 row
        self.assertEqual(charges[0]["amount"], 0)
        card = run(db.get_player_card(self.db_path, GUILD, "123"))
        self.assertEqual(card["base_rarity"], "common")
        self.assertEqual(card["stats"]["strokes_gained"], 8.26)
        # And the paid regen is still available once he can pay:
        # lower the price below his 1,000-credit balance and it goes
        # through, charging 500.
        self._patch_regen_cost(500)
        r = self._regen("123")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["free"])
        self.assertEqual(r.json()["cost_charged"], 500)
        self.assertEqual(
            run(db.get_wallet_balance(self.db_path, self.CAYDEN)),
            500)

    def test_regen_nonzero_cost_charges_caller_wallet(self):
        # The charge path with a real price: the FIRST regen is free
        # (included), the second charges the caller's Wallet — the
        # ledger records the negative amount, the balance drops.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        run(db.ensure_starting_balance(self.db_path, self.CAYDEN))
        self.assertEqual(
            run(db.get_wallet_balance(self.db_path, self.CAYDEN)),
            1000)
        self._patch_regen_cost(250)
        r1 = self._regen("123")
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertTrue(r1.json()["free"])
        self.assertEqual(r1.json()["cost_charged"], 0)
        self.assertEqual(r1.json()["card"]["regen_cost_credits"], 250)
        self.assertEqual(
            run(db.get_wallet_balance(self.db_path, self.CAYDEN)),
            1000)
        r = self._regen("123")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["free"])
        self.assertEqual(r.json()["cost_charged"], 250)
        self.assertEqual(r.json()["card"]["regen_cost_credits"], 250)
        entries = run(db.get_wallet_entries(self.db_path, self.CAYDEN))
        charges = [e for e in entries if e["type"] == "card_regen"]
        self.assertEqual(len(charges), 2)
        # Ledger entries come back most-recent-first.
        self.assertEqual(sorted(c["amount"] for c in charges),
                         [-250, 0])
        self.assertEqual(
            run(db.get_wallet_balance(self.db_path, self.CAYDEN)),
            750)

    def test_regen_paid_regens_have_no_cap(self):
        # Cayden, 2026-12-10 13:15 MST: no limit on regeneration
        # when credits are charged — a third, fourth, ... regen in
        # the same season is allowed, each charged the price.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        run(db.ensure_starting_balance(self.db_path, self.CAYDEN))
        self._patch_regen_cost(100)
        r1 = self._regen("123")
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertTrue(r1.json()["free"])
        r2 = self._regen("123")
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(r2.json()["cost_charged"], 100)
        r3 = self._regen("123")
        self.assertEqual(r3.status_code, 200, r3.text)
        self.assertEqual(r3.json()["cost_charged"], 100)
        self.assertEqual(run(db.count_card_regenerations_this_season(
            self.db_path, GUILD, "123")), 3)
        entries = run(db.get_wallet_entries(self.db_path, self.CAYDEN))
        charges = [e for e in entries if e["type"] == "card_regen"]
        # Ledger entries come back most-recent-first.
        self.assertEqual(sorted(c["amount"] for c in charges),
                         [-100, -100, 0])
        self.assertEqual(
            run(db.get_wallet_balance(self.db_path, self.CAYDEN)),
            800)


    def test_regen_complete_no_fetch_partial_503_charges_nothing(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        calls = []
        orig = main.fetch_golfplus_pro_stats
        async def boom(user_id):
            calls.append(user_id)
            return None
        main.fetch_golfplus_pro_stats = boom
        self.addCleanup(setattr, main, "fetch_golfplus_pro_stats", orig)
        r = self._regen("123")  # complete: no fetch, no 503
        self.assertEqual((r.status_code, calls), (200, []), r.text)
        # Partial repair unreachable: 503, nothing consumed/charged.
        self._seed_profile(uid="456", username="Plain",
                           golf_user_id=999998)
        self._fake_stats(None); self._mint("456")
        r = self._regen("456")
        self.assertEqual(r.status_code, 503, r.text)
        self.assertEqual(run(db.count_card_regenerations_this_season(
            self.db_path, GUILD, "456")), 0)
        self._fake_stats(RANKS_PAYLOAD)  # repair, then locks
        r = self._regen("456")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["card"]["stats"]["partial"])


    def test_regen_partial_unreachable_not_consumed(self):
        self._seed_profile()
        self._fake_stats(None)
        self._mint("123")
        r = self._regen("123")
        self.assertEqual(r.status_code, 503, r.text)
        self.assertEqual(run(db.count_card_regenerations_this_season(
            self.db_path, GUILD, "123")), 0)
        self._fake_stats(RANKS_PAYLOAD)
        self.assertEqual(self._regen("123").status_code, 200)

    # -- re-pull (Cayden, 2026-12-10 10:19 / 10:39 MST) ------------
    # A player re-pulls their OWN card: locked season stats, rarity
    # recompute, foil/artwork re-roll, old version snapshotted
    # into history. 1 free re-roll per tournament, no stacking; extra
    # re-pulls cost CARD_REPULL_COST_CREDITS each (0 for now). A foil
    # pull gets a 1-in-5 shot at a bonus championship-venue portrait.

    def _repull(self, uid="123", pack_tier=None):
        kwargs = {"headers": self.h(uid)}
        if pack_tier is not None:
            kwargs["json"] = {"pack_tier": pack_tier}
        return self.client.post("/api/players/me/card/repull",
                                **kwargs)

    def _patch_pack_tiers(self, tiers):
        # Pack tiers are server-driven (cards.PACK_TIERS); swap
        # the table, restore after the test.
        orig = main.cards.PACK_TIERS
        main.cards.PACK_TIERS = tiers
        self.addCleanup(setattr, main.cards, "PACK_TIERS", orig)

    def _priced_ace_tiers(self, ace_cost=500):
        tiers = [dict(t) for t in main.cards.PACK_TIERS]
        tiers[-1] = dict(tiers[-1], cost_credits=ace_cost)
        return tiers

    def _capture_foil_roll(self):
        # Record every roll_foil_tier call (mint + re-pull) and
        # force tier 1, so tests can assert the multiplier the
        # re-pull actually rolled with.
        mock_roll = mock.Mock(return_value=1)
        patcher = mock.patch.object(db.cards, "roll_foil_tier",
                                    mock_roll)
        patcher.start()
        self.addCleanup(patcher.stop)
        return mock_roll

    def _patch_repull_cost(self, cost):
        # Cost is server-driven (cards.CARD_REPULL_COST_CREDITS);
        # patch the one constant, restore after the test.
        orig = main.cards.CARD_REPULL_COST_CREDITS
        main.cards.CARD_REPULL_COST_CREDITS = cost
        self.addCleanup(setattr, main.cards, "CARD_REPULL_COST_CREDITS",
                        orig)

    def _register(self, uid, tournament):
        run(db.register_player(self.db_path, tournament, uid))

    def _fake_bonus_roll(self, value):
        patcher = mock.patch.object(
            main.cards, "roll_foil_portrait_bonus", return_value=value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _fake_foil_roll(self, value):
        patcher = mock.patch.object(
            db.cards, "roll_foil_tier", return_value=value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _capture_bonus_schedule(self):
        # Capture background scheduling (never run it): tests assert
        # scheduling happened, then drive the worker directly so
        # nothing depends on event-loop timing.
        self.scheduled = []
        orig = main._schedule_portrait_generation

        def fake_schedule(discord_id, *, force=False, bonus=False,
                          championship_scene=None, captured_state=None):
            self.scheduled.append(
                (str(discord_id), force, bonus, championship_scene))
            return True

        main._schedule_portrait_generation = fake_schedule
        self.addCleanup(setattr, main, "_schedule_portrait_generation",
                        orig)

    def _fake_generate_from_prompt(self):
        orig = main.generate_portrait_image_from_prompt
        self.generate_from_prompt_calls = []

        async def fake(prompt, *, api_key=None, model=None):
            self.generate_from_prompt_calls.append({
                "prompt": prompt, "api_key": api_key, "model": model})
            return (b"bonus-portrait-bytes", "image/png")

        main.generate_portrait_image_from_prompt = fake
        self.addCleanup(setattr, main,
                        "generate_portrait_image_from_prompt", orig)

    def _set_fake_key(self, value="sk-test-fake"):
        import os
        os.environ["OPENAI_API_KEY"] = value
        self.addCleanup(os.environ.pop, "OPENAI_API_KEY", None)

    def test_repull_404_no_card_or_profile(self):
        r = self._repull("999")
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "no_gate_profile")
        # Gate profile but no card yet: nothing to re-pull.
        self._seed_profile(uid="789", username="NoCard",
                           golf_user_id=999999)
        r = self._repull("789")
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "card_not_found")

    def test_repull_free_with_grant_rewrites_card_same_serial(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        card = self._mint("123").json()["card"]
        self.assertEqual(card["base_rarity"], "common")
        self.assertEqual(card["stats"]["strokes_gained"], 8.26)
        self.assertEqual(card["repull_cost_credits"], 0)
        self.assertEqual(card["free_repulls_available"], 0)
        self._register("123", self.t_open)
        # A win lands: rarity recomputes, complete stats stay locked.
        changed = {**RANKS_PAYLOAD, "strokesGained": 5.5,
                   "handicap": -2.0}
        self._fake_stats(changed)
        sid = run(db.create_season(self.db_path, GUILD, "Fall 2026",
                                   "123"))
        run(db.record_season_points(self.db_path, sid, self.t_open,
                                    [("123", 1, 20)]))
        self._fake_foil_roll(1)
        self._fake_bonus_roll(False)
        r = self._repull("123")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body["free"])
        self.assertEqual(body["cost_charged"], 0)
        self.assertEqual(body["foil_tier"], 1)
        self.assertFalse(body["portrait_bonus"])
        repulled = body["card"]
        self.assertEqual(repulled["serial"], "GGA-S1-0001")
        self.assertEqual(repulled["stats"]["strokes_gained"], 8.26)
        self.assertEqual(
            repulled["stats"]["pro_handicap_display"], "+4.687")
        self.assertEqual(repulled["base_rarity"], "rare")
        # Blend: Rare base + mocked Tier 1 foil shows as Epic.
        self.assertEqual(repulled["rarity"], "epic")
        self.assertEqual(repulled["foil_tier"], 1)
        # The free grant is consumed: none left for this player.
        self.assertEqual(repulled["free_repulls_available"], 0)
        self.assertEqual(run(db.count_free_repulls_available(
            self.db_path, GUILD, "123")), 0)
        # The pre-re-pull version is snapshotted into history.
        versions = run(db.list_card_versions(self.db_path, GUILD,
                                             "123"))
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0]["reason"], "card_repull")
        self.assertEqual(versions[0]["stats"]["strokes_gained"], 8.26)
        self.assertEqual(versions[0]["rarity"], "common")
        # The 0-credit charge is still recorded in the ledger.
        entries = run(db.get_wallet_entries(self.db_path, "123"))
        charges = [e for e in entries if e["type"] == "card_repull"]
        self.assertEqual(len(charges), 1)
        self.assertEqual(charges[0]["amount"], 0)
        self.assertIn("GGA-S1-0001", charges[0]["description"])

    def test_repull_second_in_same_tournament_is_paid(self):
        # 1 free re-roll per tournament, no stacking: the second
        # re-pull for the SAME tournament is a paid one (0 credits
        # while the price is 0; charged once the price is set).
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self._register("123", self.t_open)
        self._fake_bonus_roll(False)
        r1 = self._repull("123")
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertTrue(r1.json()["free"])
        r2 = self._repull("123")
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertFalse(r2.json()["free"])
        self.assertEqual(r2.json()["cost_charged"], 0)
        # With a real price, the paid re-pull charges the wallet.
        run(db.ensure_starting_balance(self.db_path, "123"))
        self._patch_repull_cost(500)
        r3 = self._repull("123")
        self.assertEqual(r3.status_code, 200, r3.text)
        self.assertFalse(r3.json()["free"])
        self.assertEqual(r3.json()["cost_charged"], 500)
        self.assertEqual(
            run(db.get_wallet_balance(self.db_path, "123")), 500)
        entries = run(db.get_wallet_entries(self.db_path, "123"))
        charges = [e for e in entries if e["type"] == "card_repull"]
        self.assertEqual(sorted(c["amount"] for c in charges),
                         [-500, 0, 0])

    def test_repull_grants_are_per_tournament_no_stacking(self):
        # Two active tournaments = two free re-rolls; using one
        # leaves the other. They do not accumulate beyond the
        # tournaments the player is in.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self._register("123", self.t_open)
        self._register("123", self.t_inprog)
        self._fake_bonus_roll(False)
        self.assertEqual(run(db.count_free_repulls_available(
            self.db_path, GUILD, "123")), 2)
        r1 = self._repull("123")
        self.assertTrue(r1.json()["free"])
        self.assertEqual(r1.json()["card"]["free_repulls_available"],
                         1)
        r2 = self._repull("123")
        self.assertTrue(r2.json()["free"])
        self.assertEqual(r2.json()["card"]["free_repulls_available"],
                         0)
        r3 = self._repull("123")
        self.assertFalse(r3.json()["free"])

    def test_repull_grant_expires_when_tournament_ends(self):
        # Use it or lose it: an unused grant expires when its
        # tournament ends — a completed tournament gives no free
        # re-pull, and a second active tournament still does.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self._register("123", self.t_open)
        self._register("123", self.t_inprog)
        run(db.set_tournament_status(self.db_path, self.t_open,
                                     "completed"))
        self.assertEqual(run(db.count_free_repulls_available(
            self.db_path, GUILD, "123")), 1)
        self._fake_bonus_roll(False)
        r = self._repull("123")
        self.assertTrue(r.json()["free"])
        self.assertEqual(run(db.count_free_repulls_available(
            self.db_path, GUILD, "123")), 0)
        # The completed tournament's grant is gone for good.
        run(db.set_tournament_status(self.db_path, self.t_inprog,
                                     "completed"))
        self.assertEqual(run(db.count_free_repulls_available(
            self.db_path, GUILD, "123")), 0)
        r = self._repull("123")
        self.assertFalse(r.json()["free"])

    def test_repull_insufficient_balance_402_consumes_nothing(self):
        # No free grant (not registered anywhere) and a price above
        # the balance: 402 — and nothing is consumed: no snapshot,
        # no ledger row, the card untouched.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self.assertEqual(
            run(db.get_wallet_balance(self.db_path, "123")), 1000)
        self._patch_repull_cost(1500)
        r = self._repull("123")
        self.assertEqual(r.status_code, 402, r.text)
        self.assertEqual(r.json()["code"], "insufficient_credits")
        self.assertEqual(r.json()["cost"], 1500)
        self.assertEqual(r.json()["balance"], 1000)
        self.assertEqual(run(db.list_card_versions(
            self.db_path, GUILD, "123")), [])
        entries = run(db.get_wallet_entries(self.db_path, "123"))
        self.assertEqual(
            [e for e in entries if e["type"] == "card_repull"], [])
        card = run(db.get_player_card(self.db_path, GUILD, "123"))
        self.assertEqual(card["stats"]["strokes_gained"], 8.26)


    def test_repull_complete_no_fetch_partial_503_consumes_nothing(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self._register("123", self.t_open)
        calls = []
        orig = main.fetch_golfplus_pro_stats
        async def boom(user_id):
            calls.append(user_id)
            return None
        main.fetch_golfplus_pro_stats = boom
        self.addCleanup(setattr, main, "fetch_golfplus_pro_stats", orig)
        self._fake_bonus_roll(False)
        r = self._repull("123")
        self.assertEqual((r.status_code, calls), (200, []), r.text)
        self._seed_profile(uid="456", username="Plain",
                           golf_user_id=999998)
        self._fake_stats(None); self._mint("456")
        self._register("456", self.t_open)
        r = self._repull("456")
        self.assertEqual(r.status_code, 503, r.text)
        self.assertEqual(run(db.count_free_repulls_available(
            self.db_path, GUILD, "456")), 1)
        self.assertEqual(run(db.list_card_versions(
            self.db_path, GUILD, "456")), [])
        self._fake_stats(RANKS_PAYLOAD)
        r = self._repull("456")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["free"])

    def test_repull_foil_bonus_triggers_and_ignores_budget(self):
        # Foil portrait bonus (Cayden, 2026-12-10): a foil pull
        # with a won 1-in-5 roll schedules a bonus portrait
        # regeneration at a championship venue — and the bonus does
        # NOT consume the portrait budget: the player here has
        # already used all 3 grace-window regens (locked for a
        # normal generation), yet the bonus still runs, and the
        # generation history count does not move.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self._register("123", self.t_open)
        # 4 successful generations inside the 3-week window = all
        # 3 grace regens used: a normal generation is locked now.
        for i in range(4):
            run(db.save_generated_portrait(
                self.db_path, GUILD, "123", b"old-bytes", "image/png"))
        self.assertEqual(len(run(db.list_portrait_generations(
            self.db_path, GUILD, "123"))), 4)
        elig = run(db.portrait_eligibility(self.db_path, GUILD, "123"))
        self.assertFalse(elig["allowed"])
        self._fake_foil_roll(1)
        self._fake_bonus_roll(True)
        self._capture_bonus_schedule()
        self._fake_generate_from_prompt()
        self._set_fake_key()
        r = self._repull("123")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["foil_tier"], 1)
        self.assertTrue(body["portrait_bonus"])
        # The card JSON already reads 'pending' — marked
        # synchronously by the trigger, so the app's polling picks
        # it up.
        self.assertEqual(body["card"]["portrait_status"], "pending")
        # The bonus was scheduled (not a normal generation).
        self.assertEqual(len(self.scheduled), 1)
        did, force, bonus, scene = self.scheduled[0]
        self.assertEqual(did, "123")
        self.assertFalse(force)
        self.assertTrue(bonus)
        self.assertIn(scene, main.cards.CHAMPIONSHIP_VENUE_SCENES)
        # Drive the worker directly: it runs DESPITE the lock.
        outcome = run(main._generate_portrait_for_player(
            main.GUILD_ID, "123", bonus=True,
            championship_scene=scene))
        self.assertEqual(outcome, "ready")
        # The prompt is the championship-venue scene.
        self.assertEqual(len(self.generate_from_prompt_calls), 1)
        prompt = self.generate_from_prompt_calls[0]["prompt"]
        self.assertIn(scene, prompt)
        self.assertIn("crowds cheering in the grandstands", prompt)
        self.assertIn("FULL-BODY", prompt)
        # Budget untouched: the history count did not move, and the
        # portrait itself is the new bonus image.
        self.assertEqual(len(run(db.list_portrait_generations(
            self.db_path, GUILD, "123"))), 4)
        # Base preserved; the bonus is that state's special and is
        # what the live portrait route serves (Cayden, 2026-12-11).
        self.assertEqual(run(db.get_generated_portrait(
            self.db_path, GUILD, "123"))["image"], b"old-bytes")
        portrait = run(db.get_live_card_portrait(
            self.db_path, GUILD, "123"))
        self.assertEqual(portrait["image"], b"bonus-portrait-bytes")

    def test_repull_foil_bonus_failure_counts_no_strike(self):
        # A failed bonus never counts a strike toward the 3-in-a-row
        # limit: the bonus is free, its failure costs nothing.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self._set_fake_key()
        orig = main.generate_portrait_image_from_prompt

        async def failing(prompt, *, api_key=None, model=None):
            raise RuntimeError("boom")

        main.generate_portrait_image_from_prompt = failing
        self.addCleanup(setattr, main,
                        "generate_portrait_image_from_prompt", orig)
        outcome = run(main._generate_portrait_for_player(
            main.GUILD_ID, "123", bonus=True,
            championship_scene="Augusta National"))
        self.assertEqual(outcome, "failed")
        # The failure lands on the special row only; no base row /
        # strike is created (Cayden, 2026-12-11).
        self.assertIsNone(run(db.get_generated_portrait(
            self.db_path, GUILD, "123")))

    def test_repull_foil_bonus_skipped_for_placed_portrait(self):
        # Placed portraits never generate — a placed player skips
        # the bonus even when the foil + 1-in-5 both hit.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self._register("123", self.t_open)
        self._fake_foil_roll(1)
        self._fake_bonus_roll(True)
        self._capture_bonus_schedule()
        with mock.patch.object(main.cards, "AVATAR_PORTRAITS",
                               frozenset({"123"})):
            r = self._repull("123")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["foil_tier"], 1)
        self.assertFalse(r.json()["portrait_bonus"])
        self.assertEqual(self.scheduled, [])

    def test_repull_no_bonus_without_foil(self):
        # No foil, no bonus roll: a 1-in-5 win means nothing when
        # the re-pull did not land a foil.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self._register("123", self.t_open)
        self._fake_foil_roll(0)
        self._fake_bonus_roll(True)
        self._capture_bonus_schedule()
        r = self._repull("123")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["foil_tier"], 0)
        self.assertFalse(r.json()["portrait_bonus"])
        self.assertEqual(self.scheduled, [])

    def test_repull_bonus_skipped_with_nothing_to_generate_from(self):
        # No likeness on file and no stored features: the bonus
        # skips silently — the re-pull itself still succeeds.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self._register("123", self.t_open)
        run(db._execute(
            self.db_path,
            "UPDATE player_cards SET avatar_features_json = '{}'"
            " WHERE discord_id = '123'"))
        self._fake_foil_roll(1)
        self._fake_bonus_roll(True)
        self._capture_bonus_schedule()
        r = self._repull("123")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["foil_tier"], 1)
        self.assertFalse(r.json()["portrait_bonus"])
        self.assertEqual(self.scheduled, [])

    # -- pack tiers (Cayden, 2026-12-10 23:01 / 23:04 MST) --------
    # The re-pull opens a pack; higher pack tiers have better foil
    # odds (Bunker 1x, Rough 1.5x, Fairway 2.25x, Green 6.75x,
    # Ace 20.25x, no guarantee). A free re-pull is always Bunker (any free pack
    # is a Bunker pack — no picker); a paid re-pull uses the picked
    # tier, but only once Cayden has priced it — a 0-cost tier is
    # Bunker regardless of what the client asks for.

    def test_pack_tiers_endpoint(self):
        r = self.client.get("/api/cards/pack-tiers",
                            headers=self.h("123"))
        self.assertEqual(r.status_code, 200, r.text)
        tiers = r.json()["pack_tiers"]
        self.assertEqual([t["id"] for t in tiers],
                         ["bunker", "rough", "fairway", "green", "ace"])
        self.assertEqual([t["name"] for t in tiers],
                         ["Bunker", "Rough", "Fairway", "Green", "Ace"])
        self.assertEqual([t["odds_multiplier"] for t in tiers],
                         [1.0, 1.5, 2.25, 6.75, 20.25])
        self.assertTrue(all(t["cost_credits"] == 0 for t in tiers))
        self.assertTrue(all(isinstance(t["colour"], int)
                            for t in tiers))

    def test_repull_free_forces_bunker_despite_requested_ace(self):
        # Free re-pull + pack_tier "ace" in the body: the server
        # forces Bunker (1x) — a free pack is a Bunker pack, and
        # Ace costs 0 (unpriced) so it is Bunker anyway. The
        # response says so (pack_tier "bunker").
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self._register("123", self.t_open)
        mock_roll = self._capture_foil_roll()
        self._fake_bonus_roll(False)
        r = self._repull("123", pack_tier="ace")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body["free"])
        self.assertEqual(body["cost_charged"], 0)
        self.assertEqual(body["pack_tier"], "bunker")
        # The re-pull rolled with the Bunker multiplier (1.0) —
        # the last roll_foil_tier call is the re-pull's (the first
        # is the mint's, also 1x by default).
        self.assertEqual(
            mock_roll.call_args.kwargs.get("pack_multiplier"), 1.0)

    def test_repull_cayden_free_ace_is_real_and_consumes_grant(self):
        # Cayden-only exception (2026-12-11): authenticated by his
        # Discord ID server-side, a free grant can open Ace for real
        # at 20.25x. Stats stay locked; it snapshots history,
        # consumes the grant, and records the 0-credit ledger row.
        self._seed_profile(uid=self.CAYDEN)
        self._fake_stats(RANKS_PAYLOAD)
        self._mint(self.CAYDEN)
        self._register(self.CAYDEN, self.t_open)
        self._fake_stats({**RANKS_PAYLOAD, "strokesGained": 5.5})
        mock_roll = self._capture_foil_roll()
        self._fake_bonus_roll(False)
        r = self._repull(self.CAYDEN, pack_tier="ace")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body["free"])
        self.assertEqual(body["cost_charged"], 0)
        self.assertEqual(body["pack_tier"], "ace")
        self.assertEqual(body["card"]["stats"]["strokes_gained"], 8.26)
        self.assertEqual(
            mock_roll.call_args.kwargs.get("pack_multiplier"), 20.25)
        self.assertEqual(body["card"]["free_repulls_available"], 0)
        versions = run(db.list_card_versions(
            self.db_path, GUILD, self.CAYDEN))
        self.assertEqual([v["reason"] for v in versions], ["card_repull"])
        charges = [e for e in run(db.get_wallet_entries(
            self.db_path, self.CAYDEN)) if e["type"] == "card_repull"]
        self.assertEqual([c["amount"] for c in charges], [0])

    def test_repull_cayden_zero_cost_higher_tier_and_unknown_422(self):
        self._seed_profile(uid=self.CAYDEN)
        self._fake_stats(RANKS_PAYLOAD)
        self._mint(self.CAYDEN)
        mock_roll = self._capture_foil_roll()
        self._fake_bonus_roll(False)
        bad = self._repull(self.CAYDEN, pack_tier="nope")
        self.assertEqual(bad.status_code, 422, bad.text)
        r = self._repull(self.CAYDEN, pack_tier="green")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["free"])
        self.assertEqual(r.json()["cost_charged"], 0)
        self.assertEqual(r.json()["pack_tier"], "green")
        self.assertEqual(
            mock_roll.call_args.kwargs.get("pack_multiplier"), 6.75)

    def test_repull_non_cayden_zero_cost_ace_still_bunker(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        mock_roll = self._capture_foil_roll()
        self._fake_bonus_roll(False)
        r = self._repull("123", pack_tier="ace")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["free"])
        self.assertEqual(r.json()["pack_tier"], "bunker")
        self.assertEqual(
            mock_roll.call_args.kwargs.get("pack_multiplier"), 1.0)

    def test_repull_paid_priced_ace_rolls_at_ace_odds_and_charges(self):
        # Paid re-pull, Ace priced at 500: the picker tier is
        # honoured — the roll uses the 20.25x multiplier and the
        # charge is the re-pull price (0) + the tier price (500).
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        run(db.ensure_starting_balance(self.db_path, "123"))
        self._patch_pack_tiers(self._priced_ace_tiers(500))
        mock_roll = self._capture_foil_roll()
        self._fake_bonus_roll(False)
        r = self._repull("123", pack_tier="ace")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertFalse(body["free"])
        self.assertEqual(body["cost_charged"], 500)
        self.assertEqual(body["pack_tier"], "ace")
        self.assertEqual(
            mock_roll.call_args.kwargs.get("pack_multiplier"), 20.25)
        self.assertEqual(
            run(db.get_wallet_balance(self.db_path, "123")), 500)

    def test_repull_unknown_pack_tier_422(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self._fake_bonus_roll(False)
        r = self._repull("123", pack_tier="nope")
        self.assertEqual(r.status_code, 422, r.text)

    def test_repull_paid_ace_insufficient_balance_402(self):
        # A priced Ace the player cannot afford is refused before
        # any work: nothing rewritten, no charge.
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        card = self._mint("123").json()["card"]
        self._patch_pack_tiers(self._priced_ace_tiers(1500))
        self._fake_bonus_roll(False)
        r = self._repull("123", pack_tier="ace")
        self.assertEqual(r.status_code, 402, r.text)
        self.assertEqual(r.json()["code"], "insufficient_credits")
        live = run(db.get_player_card(self.db_path, GUILD, "123"))
        self.assertEqual(live["stats"]["strokes_gained"],
                         card["stats"]["strokes_gained"])

    def test_get_my_card_carries_free_repulls(self):
        # The card JSON carries the server-driven re-pull cost and
        # the free re-pulls remaining, so the Profile dialog can say
        # "free" vs "costs N credits".
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self._register("123", self.t_open)
        r = self.client.get("/api/players/me/card",
                            headers=self.h("123"))
        self.assertEqual(r.status_code, 200, r.text)
        card = r.json()["card"]
        self.assertEqual(card["repull_cost_credits"], 0)
        self.assertEqual(card["free_repulls_available"], 1)
        self._fake_bonus_roll(False)
        self._repull("123")
        r = self.client.get("/api/players/me/card",
                            headers=self.h("123"))
        self.assertEqual(r.json()["card"]["free_repulls_available"],
                         0)

    def test_old_schema_migrates_card_regenerations(self):
        # Cayden, 2026-12-10 13:15 MST: card_regenerations gains an
        # autoincrement id + cost_charged (one row per regen — the
        # once-per-season PK is gone). A live DB predates the shape
        # — init_db must rebuild the table, preserving every row,
        # with the old (free) regens migrating at cost_charged 0.
        import os
        import tempfile

        import aiosqlite

        async def build_legacy():
            fd, legacy = tempfile.mkstemp(suffix=".db")
            os.close(fd)
            async with aiosqlite.connect(legacy) as con:
                await con.execute(
                    """CREATE TABLE card_regenerations(
                      guild_id TEXT NOT NULL,
                      discord_id TEXT NOT NULL,
                      card_season TEXT NOT NULL,
                      regenerated_at TEXT NOT NULL,
                      PRIMARY KEY (guild_id, discord_id, card_season)
                    )"""
                )
                await con.execute(
                    "INSERT INTO card_regenerations (guild_id,"
                    " discord_id, card_season, regenerated_at)"
                    " VALUES ('test-guild-999', '123', 'S1',"
                    " '2026-12-10T10:00:00')"
                )
                await con.commit()
            return legacy

        legacy = run(build_legacy())
        self.addCleanup(os.remove, legacy)
        run(db.init_db(legacy))  # must migrate, not lose the row
        self.assertEqual(run(db.count_card_regenerations_this_season(
            legacy, GUILD, "123")), 1)

        async def legacy_cost():
            async with aiosqlite.connect(legacy) as con:
                cur = await con.execute(
                    "SELECT cost_charged FROM card_regenerations"
                    " WHERE discord_id = '123'")
                row = await cur.fetchone()
                return row[0] if row else None

        self.assertEqual(run(legacy_cost()), 0)
        # And a new regen records on top of the migrated row.
        self.assertTrue(run(db.record_card_regeneration(
            legacy, GUILD, "123", cost_charged=250)))
        self.assertEqual(run(db.count_card_regenerations_this_season(
            legacy, GUILD, "123")), 2)

    def test_old_schema_migrates_wallet_ledger_card_repull(self):
        # The wallet_ledger type CHECK gains 'card_repull'
        # (Cayden, 2026-12-10): a live DB predates the type — the
        # CHECK bit the regen build before, so init_db must rebuild
        # the table, preserving every row, and a 'card_repull'
        # entry must then record.
        import os
        import tempfile

        import aiosqlite

        async def build_legacy():
            fd, legacy = tempfile.mkstemp(suffix=".db")
            os.close(fd)
            async with aiosqlite.connect(legacy) as con:
                await con.execute(
                    """CREATE TABLE wallet_ledger(
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      player_discord_id TEXT NOT NULL,
                      amount INTEGER NOT NULL,
                      type TEXT NOT NULL CHECK(type IN
                        ('starting_balance', 'purse_earning',
                         'bet_stake', 'bet_payout', 'adjustment',
                         'card_regen')),
                      tournament_id INTEGER,
                      round_id INTEGER,
                      description TEXT,
                      created_at TEXT NOT NULL
                    )"""
                )
                await con.execute(
                    "INSERT INTO wallet_ledger (player_discord_id,"
                    " amount, type, description, created_at)"
                    " VALUES ('123', 1000, 'starting_balance',"
                    " 'Welcome bonus', '2026-12-10T10:00:00')")
                await con.execute(
                    "INSERT INTO wallet_ledger (player_discord_id,"
                    " amount, type, description, created_at)"
                    " VALUES ('123', 0, 'card_regen',"
                    " 'Card regeneration — GGA-S1-0001',"
                    " '2026-12-10T11:00:00')")
                await con.commit()
            return legacy

        legacy = run(build_legacy())
        self.addCleanup(os.remove, legacy)
        run(db.init_db(legacy))  # must migrate, not lose rows
        entries = run(db.get_wallet_entries(legacy, "123"))
        self.assertEqual(len(entries), 2)
        self.assertEqual(
            sorted(e["type"] for e in entries),
            ["card_regen", "starting_balance"])
        # And a 'card_repull' entry records on the migrated table.
        entry_id = run(db.add_wallet_entry(
            legacy, "123", 0, "card_repull",
            description="Card re-pull — GGA-S1-0001"))
        self.assertGreater(entry_id, 0)
        entries = run(db.get_wallet_entries(legacy, "123"))
        self.assertEqual(
            [e for e in entries if e["type"] == "card_repull"][0]
            ["amount"], 0)

    def test_old_schema_migrates_foil_tier_columns(self):
        # Foil tiers (Cayden, 2026-12-10 14:41 MST):
        # player_cards.foil_tier and player_card_versions.
        # foil_tier are added by _migrate — a live DB predates
        # them. Existing cards/versions default to tier 0 (NO
        # retroactive roll); rows are preserved, and a new mint on
        # the migrated DB works.
        import os
        import tempfile

        import aiosqlite

        async def build_legacy():
            fd, legacy = tempfile.mkstemp(suffix=".db")
            os.close(fd)
            async with aiosqlite.connect(legacy) as con:
                await con.execute(
                    """CREATE TABLE player_cards(
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      guild_id TEXT NOT NULL,
                      discord_id TEXT NOT NULL,
                      golfplus_username TEXT NOT NULL,
                      card_season TEXT NOT NULL DEFAULT 'S1',
                      serial TEXT NOT NULL UNIQUE,
                      rarity TEXT NOT NULL DEFAULT 'common',
                      edition TEXT NOT NULL DEFAULT '1/1',
                      minted_at TEXT NOT NULL,
                      stats_json TEXT,
                      featured_json TEXT,
                      avatar_traits_json TEXT NOT NULL DEFAULT '{}',
                      avatar_features_json TEXT NOT NULL DEFAULT '{}',
                      hide_stats INTEGER NOT NULL DEFAULT 0,
                      updated_at TEXT NOT NULL,
                      UNIQUE(guild_id, discord_id, card_season)
                    )"""
                )
                await con.execute(
                    "INSERT INTO player_cards (guild_id, discord_id,"
                    " golfplus_username, card_season, serial, rarity,"
                    " edition, minted_at, updated_at)"
                    " VALUES ('test-guild-999', '123', 'Alumec', 'S1',"
                    " 'GGA-S1-0001', 'common', '1/1',"
                    " '2026-12-09T08:20:00', '2026-12-09T08:20:00')"
                )
                await con.execute(
                    """CREATE TABLE player_card_versions(
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      guild_id TEXT NOT NULL,
                      discord_id TEXT NOT NULL,
                      card_season TEXT NOT NULL,
                      serial TEXT NOT NULL,
                      stats_json TEXT,
                      rarity TEXT NOT NULL,
                      featured_json TEXT,
                      portrait_version TEXT,
                      avatar_asset TEXT,
                      reason TEXT NOT NULL,
                      saved_at TEXT NOT NULL
                    )"""
                )
                await con.execute(
                    "INSERT INTO player_card_versions (guild_id,"
                    " discord_id, card_season, serial, rarity, reason,"
                    " saved_at) VALUES ('test-guild-999', '123', 'S1',"
                    " 'GGA-S1-0001', 'common', 'card_regen',"
                    " '2026-12-10T10:00:00')"
                )
                await con.commit()
            return legacy

        legacy = run(build_legacy())
        self.addCleanup(os.remove, legacy)
        run(db.init_db(legacy))  # must migrate, not lose the rows
        card = run(db.get_player_card(legacy, GUILD, "123"))
        self.assertIsNotNone(card)
        self.assertEqual(card["serial"], "GGA-S1-0001")
        self.assertEqual(card["foil_tier"], 0)
        versions = run(db.list_card_versions(legacy, GUILD, "123"))
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0]["foil_tier"], 0)
        # And a new mint on the migrated DB rolls a tier normally.
        with mock.patch.object(db.cards, "roll_foil_tier",
                               return_value=2):
            minted, created = run(db.mint_player_card(
                legacy, GUILD, "456", "Plain"))
        self.assertTrue(created)
        self.assertEqual(minted["serial"], "GGA-S1-0002")
        self.assertEqual(minted["foil_tier"], 2)

    # -- featured round --------------------------------------------------
    def test_featured_set_clear_crew_only(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        r = self.client.post("/api/players/123/card/featured",
                             headers=self.h("456"),
                             json={"featured": FEATURED})
        self.assertEqual(r.status_code, 403, r.text)
        self._crew(True)
        r = self.client.post("/api/players/123/card/featured",
                             headers=self.h("456"),
                             json={"featured": FEATURED})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["card"]["featured"], FEATURED)
        r = self.client.post("/api/players/123/card/featured",
                             headers=self.h("456"),
                             json={"featured": None})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(r.json()["card"]["featured"])

    def test_featured_invalid_is_422(self):
        self._seed_profile()
        self._fake_stats(RANKS_PAYLOAD)
        self._mint("123")
        self._crew(True)
        r = self.client.post("/api/players/123/card/featured",
                             headers=self.h("456"),
                             json={"featured": {"course": "Cliffs"}})
        self.assertEqual(r.status_code, 422, r.text)


# Unbind the imported base class so pytest does not collect ApiTestCase's whole
# suite a second time under this module. Each duplicate suite burns another
# ~50MB of temp DBs in /tmp's 512MB tmpfs and breaks full runs with
# "database or disk is full".
del ApiTestCase
