"""API tests after the Card Vault rollback (Cayden, 2026-12-11).

"I take back the vault idea. It's really slowed down the app. Let's
rollback" -- the live card is the only card, Vault routes are gone,
old Vault rows/display selections are unused data, and mini cards
read one batched avatar-head endpoint. The non-Vault coverage that
lived in test_card_vault.py is preserved here: pack multipliers,
season stats lock / partial repair, assigned special artwork and
revert, history snapshots, hide-stats, Cayden regen. Fresh temp DB
per test, Discord/Golf+ faked.
"""
import json
import os
import sqlite3
import sys
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

from test_api import ApiTestCase, run, GUILD  # noqa: E402
from test_cards import RANKS_PAYLOAD  # noqa: E402

import main  # noqa: E402
from src import db  # noqa: E402

OWNER = "636300639814549513"  # cards.CARD_REGEN_OWNER_ID
VAULT_FIELDS = ("is_vault_card", "vault_entry_id", "vault_source",
                "vault_pack_tier", "vault_saved_at", "displayed_vault_id",
                "display_vault_id", "vault_retention_reasons",
                "vault_is_manual", "vault_pull_art_kind",
                "vault_pulled_at", "vault_artwork_kind",
                "vault_artwork_scene", "vault_combination_key",
                "combination_key")


class CardLiveApiTestCase(ApiTestCase):
    def setUp(self):
        super().setUp()
        # Capture background generation; tests drive workers directly.
        self.scheduled = []
        orig = main._schedule_portrait_generation
        main._schedule_portrait_generation = (
            lambda did, **kw: self.scheduled.append((str(did), kw))
            or True)
        self.addCleanup(setattr, main, "_schedule_portrait_generation",
                        orig)

    def _seed(self, uid="123", username=None, golf_id=None):
        run(db.save_gate_profile(
            self.db_path, GUILD, uid, username or f"Player{uid}",
            golf_id or (1000000 + int(uid) % 100000), -5.9, ["protour"]))

    def _stats(self, payload):
        orig = main.fetch_golfplus_pro_stats

        async def fake(user_id):
            return payload

        main.fetch_golfplus_pro_stats = fake
        self.addCleanup(setattr, main, "fetch_golfplus_pro_stats", orig)

    def _foil(self, value):
        return mock.patch.object(db.cards, "roll_foil_tier",
                                 return_value=value)

    def _mint(self, uid="123", foil=2, payload=RANKS_PAYLOAD):
        self._stats(payload)
        with self._foil(foil):
            r = self.client.post("/api/players/me/card/mint",
                                 headers=self.h(uid))
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["card"]

    def _repull(self, uid="123", foil=1, birdies=None, pack=None,
                bonus=None):
        payload = dict(RANKS_PAYLOAD)
        if birdies is not None:
            payload["numBirdies"] = birdies
        self._stats(payload)
        kwargs = {"headers": self.h(uid)}
        if pack is not None:
            kwargs["json"] = {"pack_tier": pack}
        with self._foil(foil), mock.patch.object(
                main.cards, "roll_foil_portrait_bonus",
                return_value=bonus is not None), mock.patch.object(
                main.cards, "pick_championship_scene",
                return_value=bonus or "Augusta National"):
            r = self.client.post("/api/players/me/card/repull", **kwargs)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _sql(self, sql, params=()):
        con = sqlite3.connect(self.db_path)
        rows = con.execute(sql, params).fetchall()
        con.commit()
        con.close()
        return rows

    def _vault_rows(self):
        return self._sql("SELECT * FROM player_card_vault ORDER BY id")

    def _live_portrait(self, uid="123"):
        r = self.client.get(f"/api/players/{uid}/card/portrait",
                            headers=self.h(uid))
        return r.content if r.status_code == 200 else None

    def _special(self, kind, data, state=None, uid="123"):
        card = run(db.get_player_card(self.db_path, GUILD, uid))
        run(db.save_special_portrait(
            self.db_path, GUILD, uid, "S1",
            state or card["state_version"], kind, data, "image/png",
            card.get("artwork_scene")))

    def _avatars(self, ids, uid="123"):
        r = self.client.post("/api/cards/avatars", headers=self.h(uid),
                             json={"discord_ids": ids})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["avatars"]

    # -- rollback ------------------------------------------------------
    def test_vault_routes_gone_and_no_vault_fields(self):
        self._seed()
        card = self._mint(foil=3)
        for key in VAULT_FIELDS:
            self.assertNotIn(key, card)
        self.assertEqual(card["artwork_kind"], "full_art")
        self.assertIn(card["artwork_scene"], main.cards.FULL_ART_SCENES)
        for method, url in (
                ("get", "/api/players/me/card/vault"),
                ("post", "/api/players/me/card/vault/save-current"),
                ("post", "/api/players/me/card/vault/display"),
                ("get", "/api/players/123/card/vault/1/portrait")):
            r = getattr(self.client, method)(url, headers=self.h("123"))
            # 404, or 405 where the SPA GET catch-all owns the path.
            self.assertIn(r.status_code, (404, 405),
                          (method, url, r.text))
        self.assertEqual(self._vault_rows(), [])

    def test_old_display_selection_ignored_row_untouched(self):
        self._seed()
        self._mint(foil=3)
        # A legacy Vault row + selection pointing at a different card.
        self._sql(
            "INSERT INTO player_card_vault (guild_id, discord_id,"
            " card_season, serial, golfplus_username, minted_at,"
            " stats_json, rarity, foil_tier, source, source_key,"
            " saved_at) VALUES (?,?, 'S1', 'GGA-S1-0001', 'Old',"
            " '2026-12-10', ?, 'rare', 4, 'manual', 'state:S1:99',"
            " '2026-12-11')",
            (GUILD, "123", json.dumps({"birdies": 1})))
        vault_id = self._sql("SELECT id FROM player_card_vault")[0][0]
        self._sql("UPDATE player_cards SET display_vault_id = ?",
                  (vault_id,))
        before = self._vault_rows()
        reveal = self._repull(foil=0, birdies=9000)["card"]
        self.assertEqual(reveal["foil_tier"], 0)
        run(db.save_generated_portrait(self.db_path, GUILD, "123",
                                       b"face", "image/png"))
        for url, uid in (("/api/players/me/card", "123"),
                         ("/api/players/123/card", "456"),
                         ("/api/cards/GGA-S1-0001", "456")):
            c = self.client.get(url, headers=self.h(uid)).json()["card"]
            self.assertEqual(c["foil_tier"], 0, url)  # live, not T4
            self.assertEqual(c["stats"]["birdies"], 3496)  # locked
            for key in VAULT_FIELDS:
                self.assertNotIn(key, c)
        self.assertEqual(self._avatars(["123"])["123"]["artwork_kind"],
                         "normal")
        self.assertEqual(self._vault_rows(), before)  # never touched

    def test_no_vault_writes_mint_repull_regen_portrait_reads(self):
        self._seed()
        self._mint(foil=2)
        self._repull(foil=1, bonus="Augusta National")
        self._special("championship", b"augusta")
        self._stats(dict(RANKS_PAYLOAD, numBirdies=5000))
        with self._foil(4):
            r = self.client.post("/api/players/123/card/regenerate",
                                 headers=self.h(OWNER))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["card"]["stats"]["birdies"], 3496)
        run(db.save_generated_portrait(self.db_path, GUILD, "123",
                                       b"base", "image/png"))
        self.client.get("/api/players/me/card", headers=self.h("123"))
        self.client.get("/api/cards/GGA-S1-0001", headers=self.h("123"))
        self._avatars(["123"])
        self.assertEqual(self._vault_rows(), [])
        # History snapshots still record every pre-change state.
        self.assertEqual(
            [v["reason"] for v in run(db.list_card_versions(
                self.db_path, GUILD, "123"))],
            ["card_repull", "card_regen"])

    def test_hide_stats_live_card(self):
        self._seed()
        self._mint(foil=3)
        r = self.client.post("/api/players/me/card/privacy",
                             headers=self.h("123"),
                             json={"hide_stats": True})
        self.assertTrue(r.json()["card"]["hide_stats"])
        c = self.client.get("/api/players/123/card",
                            headers=self.h("456")).json()["card"]
        self.assertTrue(c["stats_hidden"])
        self.assertIsNone(c["stats"]["birdies"])
        self.assertEqual(c["foil_tier"], 3)  # front always visible

    # -- packs / stats lock (preserved coverage) ------------------------
    def test_owner_opens_real_ace(self):
        self._seed(uid=OWNER)
        self._mint(uid=OWNER, foil=0)
        self.assertEqual(
            self._repull(uid=OWNER, foil=4, pack="ace")["pack_tier"],
            "ace")

    def _all_miss_repull(self, uid, pack):
        """A re-pull with the REAL foil roll, RNG forced to miss
        every tier, bonus roll forced to hit, scheduling captured."""
        class AllMiss:
            def random(self):
                return 0.99

            def choice(self, seq):
                return seq[0]

        self._stats(RANKS_PAYLOAD)
        scheduled = []
        with mock.patch.object(db.cards, "random", AllMiss()), \
                mock.patch.object(main.cards, "roll_foil_portrait_bonus",
                                  return_value=True), \
                mock.patch.object(
                    main, "_schedule_portrait_generation",
                    side_effect=lambda did, **kw: scheduled.append(did)
                    or True):
            r = self.client.post("/api/players/me/card/repull",
                                 headers=self.h(uid),
                                 json={"pack_tier": pack})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json(), scheduled

    def test_ace_can_miss_entirely(self):
        # Cayden, 2026-12-11: Ace is 20.25x with NO guarantee.
        self._seed(uid=OWNER)
        self._mint(uid=OWNER, foil=0)
        body, scheduled = self._all_miss_repull(OWNER, "ace")
        self.assertEqual((body["pack_tier"], body["foil_tier"]),
                         ("ace", 0))
        self.assertFalse(body["portrait_bonus"])
        self.assertEqual(scheduled, [])

    def test_requested_ace_forced_bunker_for_normal_player(self):
        self._seed()
        self._mint(foil=0)
        body, scheduled = self._all_miss_repull("123", "ace")
        self.assertEqual((body["pack_tier"], body["foil_tier"]),
                         ("bunker", 0))
        self.assertFalse(body["portrait_bonus"])
        self.assertEqual(scheduled, [])

    def test_partial_stats_repair_then_locked(self):
        self._seed()
        card = self._mint(foil=2, payload=None)  # Golf+ down: partial
        self.assertTrue(card["stats"]["partial"])
        self._stats(RANKS_PAYLOAD)
        r = self.client.post("/api/players/me/card/mint",
                             headers=self.h("123"))
        self.assertEqual(r.json()["card"]["stats"]["birdies"], 3496)
        reveal = self._repull(foil=0, birdies=9000)["card"]
        self.assertEqual(reveal["stats"]["birdies"], 3496)  # locked
        self.assertEqual(self._vault_rows(), [])

    # -- special portraits (preserved coverage) -------------------------
    def test_bonus_never_carries_to_next_pull(self):
        self._seed(); self._mint(foil=0)
        run(db.save_generated_portrait(self.db_path, GUILD, "123",
                                       b"base", "image/png"))
        body = self._repull(foil=1, bonus="Augusta National")
        self.assertTrue(body["portrait_bonus"])
        self.assertEqual(
            (body["card"]["artwork_kind"], body["card"]["artwork_scene"]),
            ("championship", "Augusta National"))
        self._special("championship", b"augusta")
        self.assertEqual(self._live_portrait(), b"augusta")
        self._repull(foil=0)
        self.assertEqual(self._live_portrait(), b"base")
        self._repull(foil=2)  # foil, no bonus: normal/base
        self.assertEqual(self._live_portrait(), b"base")
        self._repull(foil=2, bonus="Pebble Beach")
        self._special("championship", b"pebble")
        self.assertEqual(self._live_portrait(), b"pebble")

    def test_late_bonus_updates_only_its_exact_state(self):
        self._seed(); self._mint(foil=0)
        run(db.save_generated_portrait(self.db_path, GUILD, "123",
                                       b"base", "image/png"))
        self._repull(foil=1, bonus="Augusta National")
        card = run(db.get_player_card(self.db_path, GUILD, "123"))
        state = {"card_season": "S1", "state_version": 2,
                 "foil_tier": 1, "artwork_kind": card["artwork_kind"],
                 "artwork_scene": card["artwork_scene"]}
        self._repull(foil=0)  # state changes first
        async def fake(prompt, *, api_key, model=None):
            return (b"late-augusta", "image/png")
        os.environ["OPENAI_API_KEY"] = "sk-test-fake"
        self.addCleanup(os.environ.pop, "OPENAI_API_KEY", None)
        with mock.patch.object(main, "generate_portrait_image_from_prompt",
                               fake):
            out = run(main._generate_portrait_for_player(
                GUILD, "123", bonus=True, captured_state=state))
        self.assertEqual(out, "ready")
        self.assertEqual(self._live_portrait(), b"base")  # live untouched
        special = run(db.get_special_portrait(
            self.db_path, GUILD, "123", "S1", 2))
        self.assertEqual(special["image"], b"late-augusta")
        self.assertEqual(self._vault_rows(), [])

    def test_full_art_reverts_and_stash_without_base(self):
        self._seed(); self._mint(foil=3)
        self._special("full_art", b"full-art")
        self.assertEqual(self._live_portrait(), b"full-art")
        self._repull(foil=0, birdies=4000)
        self.assertIsNone(self._live_portrait())
        c = self.client.get("/api/players/me/card",
                            headers=self.h("123")).json()["card"]
        self.assertEqual(c["portrait_status"], "none")
        self.assertTrue(c["avatar_asset"].endswith("stash-01.webp"))

    def test_crew_void_special_restores_base(self):
        self._seed(); self._mint(foil=0)
        run(db.save_generated_portrait(self.db_path, GUILD, "123",
                                       b"base", "image/png"))
        self._repull(foil=1, bonus="Augusta National")
        self._special("championship", b"augusta")
        self._crew(True)
        r = self.client.post("/api/players/123/card/portrait/void",
                             headers=self.h("456"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._live_portrait(), b"base")
        self.assertEqual(self._vault_rows(), [])

    def test_normal_photo_base_then_assigned_pull_art_exact(self):
        self._seed()
        with mock.patch.object(main.cards, "pick_full_art_scene",
                               return_value="forest trees"):
            card = self._mint(foil=3)
        self.assertEqual(card["artwork_scene"], "forest trees")
        self.assertTrue(any(kw.get("bonus") for _, kw in self.scheduled))
        run(db.save_card_photo(self.db_path, GUILD, "123", b"photo",
                               "image/png"))
        prompts = []
        async def fake(likeness, ctype, prompt, *, api_key, model=None):
            prompts.append(prompt)
            return (b"base" if len(prompts) == 1 else b"forest",
                    "image/png")
        os.environ["OPENAI_API_KEY"] = "sk-test-fake"
        self.addCleanup(os.environ.pop, "OPENAI_API_KEY", None)
        with mock.patch.object(main, "generate_portrait_image", fake):
            self.assertEqual(run(main._generate_portrait_for_player(
                GUILD, "123")), "ready")
            # Normal photo = base headshot, assignment untouched.
            self.assertIn("head-and-shoulders", prompts[0])
            live = run(db.get_player_card(self.db_path, GUILD, "123"))
            self.assertEqual(
                (live["artwork_kind"], live["artwork_scene"]),
                ("full_art", "forest trees"))
            self.assertEqual(run(main._generate_portrait_for_player(
                GUILD, "123", bonus=True)), "ready")
        self.assertIn("forest trees", prompts[1])
        self.assertNotIn("mountain ranges", prompts[1])
        special = run(db.get_special_portrait(
            self.db_path, GUILD, "123", "S1", 1))
        self.assertEqual((special["origin"], special["scene"]),
                         ("pull_full_art", "forest trees"))
        # Pull art consumed no portrait history/budget.
        self.assertEqual(len(run(db.list_portrait_generations(
            self.db_path, GUILD, "123"))), 1)
        # Legacy unknown T3: a normal photo guesses no assignment.
        self._seed(uid="456")
        self._mint(uid="456", foil=3)
        self._sql("UPDATE player_cards SET artwork_kind=NULL,"
                  " artwork_scene=NULL WHERE discord_id='456'")
        self._sql("DELETE FROM player_card_special_portraits"
                  " WHERE discord_id='456'")
        run(db.save_card_photo(self.db_path, GUILD, "456", b"p",
                               "image/png"))
        with mock.patch.object(main, "generate_portrait_image", fake):
            run(main._generate_portrait_for_player(GUILD, "456"))
        live = run(db.get_player_card(self.db_path, GUILD, "456"))
        self.assertIsNone(live["artwork_kind"])

    def test_pending_failed_assignment_kept(self):
        self._seed(); card = self._mint(foil=4)
        self.assertEqual(card["artwork_kind"], "full_art")
        self.assertTrue(self._avatars(["123"])["123"]["avatar_asset"]
                        .endswith("stash-01.webp"))
        old = os.environ.pop("OPENAI_API_KEY", None)
        if old:
            self.addCleanup(os.environ.__setitem__, "OPENAI_API_KEY", old)
        self.assertEqual(run(main._generate_portrait_for_player(
            GUILD, "123", bonus=True)), "failed_no_key")
        live = run(db.get_player_card(self.db_path, GUILD, "123"))
        self.assertEqual(live["artwork_kind"], "full_art")
        self.assertEqual(live["artwork_scene"], card["artwork_scene"])

    # -- batched avatar heads -------------------------------------------
    def test_avatars_auth_cap_and_empty(self):
        r = self.client.post("/api/cards/avatars",
                             json={"discord_ids": ["123"]})
        self.assertEqual(r.status_code, 401)
        self.assertEqual(self._avatars([]), {})
        self.assertEqual(self._avatars(["", "  "]), {})
        r = self.client.post(
            "/api/cards/avatars", headers=self.h("123"),
            json={"discord_ids": [str(i) for i in range(201)]})
        self.assertEqual(r.status_code, 422)
        # 200 distinct is fine, duplicates/blanks do not count.
        ids = [str(i) for i in range(200)] + ["0", "", " 1 "]
        self.assertEqual(len(self._avatars(ids)), 200)

    def test_avatars_precedence_hidden_no_card_no_stats(self):
        for uid, foil in (("123", 0), ("456", 0), ("789", 3),
                          ("111", 3), ("222", 0), ("333", 0)):
            self._seed(uid=uid)
            self._mint(uid=uid, foil=foil)
        # 123 stash only; 456 ready base; 789 ready special over base;
        # 111 pending special (mint pull art) over a ready base;
        # 222 hidden stats with a base; 333 placed (patched registry).
        for uid in ("456", "789", "111", "222", "333"):
            run(db.save_generated_portrait(
                self.db_path, GUILD, uid, f"base-{uid}".encode(),
                "image/png"))
        self._special("full_art", b"special-789", uid="789")
        self._sql("UPDATE player_cards SET hide_stats=1"
                  " WHERE discord_id='222'")
        self.assertEqual(run(db.get_special_portrait(
            self.db_path, GUILD, "111", "S1", 1))["status"], "pending")
        with mock.patch.object(db.cards, "AVATAR_PORTRAITS",
                               frozenset({"333"})):
            avatars = self._avatars(
                ["123", "456", "789", "111", "222", "333", "999",
                 "123", "", " 456 "], uid="456")
        self.assertEqual(set(avatars),
                         {"123", "456", "789", "111", "222", "333", "999"})
        for entry in avatars.values():
            self.assertEqual(
                set(entry),
                {"discord_id", "has_card", "avatar_url", "avatar_asset",
                 "portrait_version", "artwork_kind"})
        self.assertTrue(avatars["123"]["avatar_asset"]
                        .startswith("assets/avatars/stash/"))
        self.assertIsNone(avatars["123"]["avatar_url"])
        self.assertEqual(avatars["123"]["artwork_kind"], "normal")
        self.assertEqual(avatars["456"]["avatar_url"],
                         "/api/players/456/card/portrait")
        self.assertIsNone(avatars["456"]["avatar_asset"])
        self.assertTrue(avatars["456"]["portrait_version"])
        # Ready special wins, with ITS version; route serves it.
        special = run(db.get_special_portrait(
            self.db_path, GUILD, "789", "S1", 1))
        self.assertEqual(avatars["789"]["portrait_version"],
                         special["updated_at"])
        self.assertEqual(avatars["789"]["artwork_kind"], "full_art")
        self.assertEqual(self._live_portrait("789"), b"special-789")
        # Pending special never hides the usable base head.
        base = run(db.get_generated_portrait(self.db_path, GUILD, "111"))
        self.assertEqual(avatars["111"]["avatar_url"],
                         "/api/players/111/card/portrait")
        self.assertEqual(avatars["111"]["portrait_version"],
                         base["updated_at"])
        self.assertEqual(self._live_portrait("111"), b"base-111")
        # Hidden stats: head still public, no stats anywhere.
        self.assertEqual(avatars["222"]["avatar_url"],
                         "/api/players/222/card/portrait")
        # Placed wins over a generated portrait, like the live card.
        self.assertEqual(avatars["333"]["avatar_asset"],
                         "assets/avatars/333.webp")
        self.assertIsNone(avatars["333"]["avatar_url"])
        self.assertEqual(avatars["999"], {
            "discord_id": "999", "has_card": False, "avatar_url": None,
            "avatar_asset": None, "portrait_version": None,
            "artwork_kind": None})
        self.assertEqual(self._vault_rows(), [])


# Unbind the imported base class so pytest does not collect
# ApiTestCase's whole suite a second time under this module.
del ApiTestCase
