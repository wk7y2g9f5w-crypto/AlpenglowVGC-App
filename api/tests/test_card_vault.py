"""API tests for the trading-card Vault (Cayden, 2026-12-11).

118 combinations (first base x foil x assigned artwork, unlimited
manual pins; pre-Vault current + history imported; stats locked),
manual save, use-on-profile
with the live card underneath, frozen portraits, hide-stats on the
displayed card. Fresh temp DB per test, Discord/Golf+ faked.
"""
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

from test_api import ApiTestCase, run, GUILD  # noqa: E402
from test_cards import RANKS_PAYLOAD  # noqa: E402

import main  # noqa: E402
from src import db  # noqa: E402

OWNER = "636300639814549513"  # cards.CARD_REGEN_OWNER_ID
EXTRA = ("is_vault_card", "vault_entry_id", "vault_source",
         "vault_pack_tier", "vault_saved_at", "displayed_vault_id",
         "live_portrait_status")


class CardVaultApiTestCase(ApiTestCase):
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

    def _seed(self, uid="123", username="Alumec", golf_id=1341525):
        run(db.save_gate_profile(self.db_path, GUILD, uid, username,
                                 golf_id, -5.9, ["protour"]))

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

    def _vault(self, uid="123"):
        r = self.client.get("/api/players/me/card/vault",
                            headers=self.h(uid))
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _display(self, vault_id, uid="123"):
        return self.client.post("/api/players/me/card/vault/display",
                                headers=self.h(uid),
                                json={"vault_id": vault_id})

    def _entry(self, body, state):
        return next(e for e in body["entries"]
                    if e["card"]["state_version"] == state)

    def _sql(self, sql, params=()):
        con = sqlite3.connect(self.db_path)
        con.execute(sql, params)
        con.commit()
        con.close()

    # -- auto-copy ---------------------------------------------------
    def test_foil_mint_auto_and_contract_shape(self):
        self._seed()
        card = self._mint(foil=3)
        for key in EXTRA:
            self.assertIn(key, card)
        self.assertFalse(card["is_vault_card"])
        body = self._vault()
        self.assertIsNone(body["displayed_vault_id"])
        self.assertFalse(body["current_card"]["is_vault_card"])
        self.assertEqual(len(body["entries"]), 1)
        e = body["entries"][0]
        self.assertEqual((e["source"], e["pack_tier"], e["is_displayed"]),
                         ("mint", "bunker", False))
        self.assertTrue(e["saved_at"])
        self.assertTrue(e["pulled_at"])
        self.assertEqual(e["retention_reasons"], ["collection"])
        self.assertFalse(e["is_manual"])
        self.assertEqual(e["pull_art_kind"], "full_art")
        self.assertEqual(e["artwork_kind"], "full_art")
        self.assertIn(e["artwork_scene"], main.cards.FULL_ART_SCENES)
        self.assertTrue(e["combination_key"].startswith(
            "common:t3:full_art:"))
        self.assertEqual((body["collection_count"],
                          body["collection_total"]), (1, 118))
        self.assertEqual(body["current_vault_entry_id"], e["id"])
        self.assertFalse(body["current_manual_saved"])
        c = e["card"]
        self.assertTrue(c["is_vault_card"])
        self.assertEqual(c["vault_entry_id"], e["id"])
        self.assertEqual(c["vault_source"], "mint")
        self.assertEqual(c["vault_pack_tier"], "bunker")
        self.assertEqual(c["vault_saved_at"], e["saved_at"])
        self.assertEqual((c["base_rarity"], c["rarity"], c["foil_tier"]),
                         ("common", "epic", 3))
        self.assertEqual(c["portrait_status"], "none")
        self.assertTrue(c["avatar_asset"].endswith("stash-01.webp"))
        self.assertEqual(c["vault_retention_reasons"], ["collection"])
        self.assertFalse(c["vault_is_manual"])
        self.assertEqual(c["vault_pull_art_kind"], "full_art")
        self.assertEqual(c["vault_artwork_kind"], e["artwork_kind"])
        self.assertEqual(c["vault_artwork_scene"], e["artwork_scene"])
        self.assertEqual(c["vault_combination_key"],
                         e["combination_key"])
        self.assertEqual(body["current_card"]["combination_key"],
                         e["combination_key"])
        self.assertEqual(c["vault_pulled_at"], e["pulled_at"])

    def test_nonfoil_first_manual_save_dedupes(self):
        self._seed()
        self._mint(foil=0)
        # A lone non-foil is its combination first; pinning adds the
        # manual reason to the same entry, never a duplicate.
        self.assertEqual(len(self._vault()["entries"]), 1)
        r = self.client.post("/api/players/me/card/vault/save-current",
                             headers=self.h("123"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["created"])
        e = r.json()["entry"]
        self.assertEqual((e["source"], e["pack_tier"]),
                         ("mint", "bunker"))
        self.assertEqual(e["retention_reasons"],
                         ["collection", "manual"])
        self.assertTrue(e["is_manual"])
        self.assertTrue(e["card"]["vault_is_manual"])
        r2 = self.client.post("/api/players/me/card/vault/save-current",
                              headers=self.h("123"))
        self.assertFalse(r2.json()["created"])
        self.assertEqual(r2.json()["entry"]["id"], e["id"])
        body = self._vault()
        self.assertEqual(body["current_vault_entry_id"], e["id"])
        self.assertTrue(body["current_manual_saved"])
        self._repull(foil=0, birdies=4000)  # repeat + locked stats
        body = self._vault()
        self.assertEqual(len(body["entries"]), 1)
        self.assertIsNone(body["current_vault_entry_id"])
        self.assertEqual(body["current_card"]["stats"]["birdies"], 3496)

    def test_hidden_current_manual_pin_and_unreachable(self):
        self._seed()
        self._mint(foil=4)
        self._repull(foil=3, birdies=4000)
        self._repull(foil=2, birdies=4100)
        self._repull(foil=0, birdies=4200)
        self._repull(foil=0, birdies=4300)  # repeat current, hidden
        body = self._vault()
        self.assertEqual(len(body["entries"]), 4)
        self.assertIsNone(body["current_vault_entry_id"])
        self.assertFalse(body["current_manual_saved"])
        con = sqlite3.connect(self.db_path)
        hidden = con.execute(
            "SELECT id FROM player_card_vault WHERE state_version=5"
        ).fetchone()[0]
        con.close()
        # Hidden rows cannot be displayed or fetched, even by owner.
        self.assertEqual(self._display(hidden).status_code, 404)
        self.assertEqual(self.client.get(
            f"/api/players/123/card/vault/{hidden}/portrait",
            headers=self.h("123")).status_code, 404)
        r = self.client.post("/api/players/me/card/vault/save-current",
                             headers=self.h("123"))
        self.assertTrue(r.json()["created"])
        self.assertEqual(r.json()["entry"]["id"], hidden)
        self.assertEqual(r.json()["entry"]["retention_reasons"],
                         ["manual"])
        body = self._vault()
        self.assertEqual(body["current_vault_entry_id"], hidden)
        self.assertTrue(body["current_manual_saved"])
        self.assertEqual(len(body["entries"]), 5)
        self.assertEqual(body["collection_count"], 4)

    def test_repull_and_regen_foil_sources_each_pull_own(self):
        self._seed()
        self._mint(foil=2)
        self._repull(foil=1)
        self._repull(foil=1)          # repeat: archive only
        body = self._vault()
        self.assertEqual([e["source"] for e in body["entries"]],
                         ["repull", "mint"])
        self.assertTrue(all(e["pack_tier"] == "bunker"
                            for e in body["entries"]))
        self._stats(dict(RANKS_PAYLOAD, numBirdies=5000))
        with self._foil(4):
            r = self.client.post("/api/players/123/card/regenerate",
                                 headers=self.h(OWNER))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["card"]["is_vault_card"])
        e = self._vault()["entries"][0]
        self.assertEqual((e["source"], e["pack_tier"]), ("regen", None))
        self.assertEqual(e["card"]["stats"]["birdies"], 3496)  # locked

    def test_repull_records_effective_pack_tier(self):
        # Cayden may really open any tier on his own card; the Vault
        # records the tier actually opened, not the request default.
        self._seed(uid=OWNER)
        self._mint(uid=OWNER, foil=0)
        body = self._repull(uid=OWNER, foil=4, pack="ace")
        self.assertEqual(body["pack_tier"], "ace")
        e = self._vault(uid=OWNER)["entries"][0]
        self.assertEqual((e["source"], e["pack_tier"]), ("repull", "ace"))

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
        # Cayden, 2026-12-11: Ace is 20.25x with NO guarantee -- an
        # all-miss real roll is no foil and no bonus.
        self._seed(uid=OWNER)
        self._mint(uid=OWNER, foil=0)
        body, scheduled = self._all_miss_repull(OWNER, "ace")
        self.assertEqual((body["pack_tier"], body["foil_tier"]),
                         ("ace", 0))
        self.assertFalse(body["portrait_bonus"])
        self.assertEqual(scheduled, [])
        entries = self._vault(uid=OWNER)["entries"]
        self.assertEqual(len(entries), 1)  # T0 repeat
        self.assertEqual(entries[0]["retention_reasons"], ["collection"])

    def test_requested_ace_forced_bunker_for_normal_player(self):
        self._seed()
        self._mint(foil=0)
        body, scheduled = self._all_miss_repull("123", "ace")
        self.assertEqual((body["pack_tier"], body["foil_tier"]),
                         ("bunker", 0))
        self.assertFalse(body["portrait_bonus"])
        self.assertEqual(scheduled, [])
        self.assertEqual(len(self._vault()["entries"]), 1)

    def test_partial_stats_completion_syncs_same_pull(self):
        self._seed()
        self._mint(foil=2, payload=None)  # Golf+ down: partial
        self.assertTrue(
            self._vault()["entries"][0]["card"]["stats"]["partial"])
        self._stats(RANKS_PAYLOAD)
        r = self.client.post("/api/players/me/card/mint",
                             headers=self.h("123"))
        self.assertEqual(r.status_code, 200, r.text)
        body = self._vault()
        self.assertEqual(len(body["entries"]), 1)
        self.assertEqual(body["entries"][0]["card"]["stats"]["birdies"],
                         3496)

    def test_backfill_current_and_foil_history_with_archive(self):
        self._seed()
        self._mint(foil=0)
        # Simulate a pre-Vault card: no frozen rows, foil live card,
        # foil + non-foil history, no state versions on history.
        self._sql("DELETE FROM player_card_vault")
        self._sql("UPDATE player_cards SET foil_tier = 2")
        version = "2026-12-10T10:00:00+00:00"
        for foil, birdies, pv, saved in (
                (1, 50, version, "2026-12-10T11:00:00+00:00"),
                (0, 60, None, "2026-12-10T12:00:00+00:00"),
                (3, 70, "2026-12-09T09:00:00+00:00",
                 "2026-12-10T13:00:00+00:00")):
            self._sql(
                "INSERT INTO player_card_versions (guild_id, discord_id,"
                " card_season, serial, stats_json, rarity, foil_tier,"
                " portrait_version, avatar_asset, reason, saved_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (GUILD, "123", "S1", "GGA-S1-0001",
                 json.dumps({"birdies": birdies}), "common", foil, pv,
                 None, "card_repull", saved))
        # The exact archive for the first row's portrait: generation
        # recorded a second after the portrait save stamped it.
        fd, path = tempfile.mkstemp(suffix=".png")
        os.write(fd, b"archived-face")
        os.close(fd)
        self.addCleanup(os.remove, path)
        gen = run(db.record_portrait_generation(
            self.db_path, GUILD, "123", "upload",
            generated_at="2026-12-10T10:00:01+00:00"))
        run(db.set_portrait_generation_archive_path(
            self.db_path, gen, path))
        body = self._vault()
        self.assertEqual([e["source"] for e in body["entries"]],
                         ["existing", "history", "history"])
        # T2/T1/T0 normal firsts; unknown legacy T3 is not guessed.
        # Differing history stats normalize to the locked live ones.
        by_foil = {e["card"]["foil_tier"]: e for e in body["entries"]}
        self.assertEqual(set(by_foil), {0, 1, 2})
        self.assertTrue(all(e["card"]["stats"]["birdies"] == 3496
                            for e in body["entries"]))
        recovered = by_foil[1]
        self.assertEqual(recovered["card"]["portrait_status"], "ready")
        r = self.client.get(recovered["card"]["avatar_url"],
                            headers=self.h("123"))
        self.assertEqual(r.content, b"archived-face")
        # No reliable match: asset fallback, never a guessed face.
        lost = by_foil[0]["card"]
        self.assertEqual(lost["portrait_status"], "none")
        self.assertTrue(lost["avatar_asset"].endswith("stash-01.webp"))
        self.assertEqual(len(self._vault()["entries"]), 3)  # idempotent

    # -- display -------------------------------------------------------
    def test_selection_own_public_live_underneath_and_hide(self):
        self._seed()
        self._mint(foil=3)
        entry = self._vault()["entries"][0]
        r = self._display(entry["id"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["displayed_vault_id"], entry["id"])
        self.assertTrue(r.json()["card"]["is_vault_card"])
        # The re-pull reveal is the newly pulled LIVE card...
        reveal = self._repull(foil=0, birdies=9000)["card"]
        self.assertFalse(reveal["is_vault_card"])
        self.assertEqual(reveal["stats"]["birdies"], 3496)  # locked
        self.assertEqual(reveal["displayed_vault_id"], entry["id"])
        # ...and the profile (own + public) shows the frozen card
        # again, selection preserved, live card underneath.
        for url, uid in (("/api/players/me/card", "123"),
                         ("/api/players/123/card", "456"),
                         ("/api/players/123/card", "123")):
            c = self.client.get(url, headers=self.h(uid)).json()["card"]
            self.assertTrue(c["is_vault_card"], url)
            self.assertEqual(c["stats"]["birdies"], 3496)
            self.assertEqual(c["foil_tier"], 3)
            for key in EXTRA:
                self.assertIn(key, c)
        body = self._vault()
        self.assertEqual(body["current_card"]["foil_tier"], 0)
        self.assertTrue(self._entry(body, 1)["is_displayed"])
        # Serial names the live card, never the profile selection.
        c = self.client.get("/api/cards/GGA-S1-0001",
                            headers=self.h("456")).json()["card"]
        self.assertFalse(c["is_vault_card"])
        # Hide-stats is live: it hides the displayed frozen back,
        # and the privacy response stays on the displayed card.
        r = self.client.post("/api/players/me/card/privacy",
                             headers=self.h("123"),
                             json={"hide_stats": True})
        self.assertTrue(r.json()["card"]["is_vault_card"])
        self.assertTrue(r.json()["card"]["hide_stats"])
        c = self.client.get("/api/players/123/card",
                            headers=self.h("456")).json()["card"]
        self.assertTrue(c["stats_hidden"])
        self.assertIsNone(c["stats"]["birdies"])
        self.assertEqual(c["foil_tier"], 3)  # front always visible
        # Switch back to current.
        r = self._display(None)
        self.assertIsNone(r.json()["displayed_vault_id"])
        self.assertFalse(r.json()["card"]["is_vault_card"])
        self.assertEqual(r.json()["card"]["foil_tier"], 0)

    def test_display_ownership_and_no_card_404s(self):
        self._seed()
        self._mint(foil=2)
        entry = self._vault()["entries"][0]
        self._seed(uid="456", username="Plain", golf_id=999998)
        self._mint(uid="456", foil=0)
        self.assertEqual(self._display(entry["id"], uid="456")
                         .status_code, 404)
        self.assertEqual(self._display(999999).status_code, 404)
        for method, url in (("get", "/api/players/me/card/vault"),
                            ("post",
                             "/api/players/me/card/vault/save-current")):
            r = getattr(self.client, method)(url, headers=self.h("789"))
            self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(self._display(None, uid="789").status_code, 404)

    def test_live_controls_on_displayed_card(self):
        self._seed()
        self._mint(foil=2)
        entry = self._vault()["entries"][0]
        run(db.register_player(self.db_path, self.t_open, "123"))
        run(db.save_card_photo(self.db_path, GUILD, "123", b"photo",
                               "image/png"))
        self._display(entry["id"])
        c = self.client.get("/api/players/123/card",
                            headers=self.h("123")).json()["card"]
        self.assertTrue(c["is_vault_card"])
        self.assertTrue(c["has_card_photo"])
        self.assertEqual(c["avatar_source"], "upload")
        self.assertEqual(c["free_repulls_available"], 1)
        self.assertIn("regen_cost_credits", c)
        self.assertIn("repull_cost_credits", c)
        self.assertIn("next_portrait_eligible_at", c)
        self.assertIn("portrait_lock_reason", c)

    # -- portraits -----------------------------------------------------
    def test_portrait_timing_freeze_and_privacy(self):
        self._seed()
        self._mint(foil=2)
        old = self._vault()["entries"][0]
        self.assertEqual(old["card"]["portrait_status"], "none")
        # The portrait finishes after the pull: current copy picks it
        # up, stash suppressed so the widget shows the frozen bytes.
        run(db.save_generated_portrait(self.db_path, GUILD, "123",
                                       b"face-a", "image/png"))
        old = self._vault()["entries"][0]
        self.assertEqual(old["card"]["portrait_status"], "ready")
        self.assertIsNone(old["card"]["avatar_asset"])
        self.assertEqual(
            old["card"]["avatar_url"],
            f"/api/players/123/card/vault/{old['id']}/portrait")
        # New pull, then a new (bonus-style) portrait: only the new
        # state syncs; the old entry keeps face-a forever.
        self._repull(foil=1, birdies=4000, bonus="Augusta National")
        self._special("championship", b"face-b")
        body = self._vault()
        new = body["entries"][0]
        url_old = old["card"]["avatar_url"]
        self.assertEqual(self.client.get(
            url_old, headers=self.h("123")).content, b"face-a")
        self.assertEqual(self.client.get(
            new["card"]["avatar_url"],
            headers=self.h("123")).content, b"face-b")
        # Non-owners (crew included) get only the selected entry.
        self._crew(True)
        self.assertEqual(self.client.get(
            url_old, headers=self.h("456")).status_code, 404)
        self._display(old["id"])
        r = self.client.get(url_old, headers=self.h("456"))
        self.assertEqual((r.status_code, r.content), (200, b"face-a"))
        self.assertEqual(self.client.get(
            new["card"]["avatar_url"],
            headers=self.h("456")).status_code, 404)
        # Displayed JSON: frozen portrait ready, live status separate.
        c = self.client.get("/api/players/123/card",
                            headers=self.h("456")).json()["card"]
        self.assertEqual(c["portrait_status"], "ready")
        self.assertEqual(c["live_portrait_status"], "ready")
        # A crew void rejects the current special only: the base
        # returns live and in the current copy.
        r = self.client.post("/api/players/123/card/portrait/void",
                             headers=self.h("456"))
        self.assertEqual(r.status_code, 200, r.text)
        body = self._vault()
        self.assertEqual(body["entries"][0]["card"]["portrait_status"],
                         "ready")
        self.assertEqual(self.client.get(
            body["entries"][0]["card"]["avatar_url"],
            headers=self.h("123")).content, b"face-a")
        self.assertEqual(self.client.get(
            url_old, headers=self.h("123")).content, b"face-a")
        c = self.client.get("/api/players/me/card",
                            headers=self.h("123")).json()["card"]
        self.assertEqual(c["portrait_status"], "ready")       # frozen
        self.assertEqual(c["live_portrait_status"], "ready")  # base


    # -- pull-specific special portraits (Cayden, 2026-12-11) -------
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


    def test_bonus_never_carries_to_next_pull(self):
        self._seed(); self._mint(foil=0)
        run(db.save_generated_portrait(self.db_path, GUILD, "123",
                                       b"base", "image/png"))
        body = self._repull(foil=1, bonus="Augusta National")
        self.assertTrue(body["portrait_bonus"])
        self.assertEqual(body["card"]["combination_key"],
                         "common:t1:championship:augusta-national")
        self._special("championship", b"augusta")
        self.assertEqual(self._live_portrait(), b"augusta")
        self._repull(foil=0)
        self.assertEqual(self._live_portrait(), b"base")
        e = self._entry(self._vault(), 2)
        self.assertEqual(e["artwork_scene"], "Augusta National")
        self.assertEqual(self.client.get(
            e["card"]["avatar_url"], headers=self.h("123")).content,
            b"augusta")
        self._repull(foil=2)  # foil, no bonus: normal/base
        self.assertEqual(self._live_portrait(), b"base")
        self._repull(foil=2, bonus="Pebble Beach")
        self._special("championship", b"pebble")
        self.assertEqual(self._live_portrait(), b"pebble")


    def test_late_bonus_updates_only_its_vault_entry(self):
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
        self.assertEqual(self._live_portrait(), b"base")
        e = self._entry(self._vault(), 2)
        self.assertEqual(e["retention_reasons"], ["collection"])
        self.assertEqual(self.client.get(
            e["card"]["avatar_url"], headers=self.h("123")).content,
            b"late-augusta")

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
        e = self._entry(self._vault(), 1)
        self.assertEqual(e["pull_art_kind"], "full_art")
        self.assertEqual(self.client.get(
            e["card"]["avatar_url"], headers=self.h("123")).content,
            b"full-art")

    def test_legacy_bonus_heal(self):
        self._seed(); self._mint(foil=1)
        gen = run(db.save_generated_portrait(
            self.db_path, GUILD, "123", b"base", "image/png"))
        fd, path = tempfile.mkstemp(suffix=".png")
        os.write(fd, b"base"); os.close(fd)
        self.addCleanup(os.remove, path)
        run(db.set_portrait_generation_archive_path(
            self.db_path, gen, path))
        # Legacy bonus: overwrote the base row, no generation row.
        self._sql("UPDATE generated_portraits SET image = ?,"
                  " updated_at = '2026-12-12T10:00:00+00:00'",
                  (b"augusta",))
        self._repull(foil=0, birdies=4000)  # snapshot carries version
        body = self._vault()  # heal runs on the read
        self.assertEqual(self._live_portrait(), b"base")
        self.assertEqual(self.client.get(
            self._entry(body, 1)["card"]["avatar_url"],
            headers=self.h("123")).content, b"augusta")
        self._vault()  # idempotent
        self.assertEqual(self._live_portrait(), b"base")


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
            # Normal photo = base headshot, combo untouched.
            self.assertIn("head-and-shoulders", prompts[0])
            self.assertEqual(self._vault()["entries"][0]
                             ["combination_key"],
                             "common:t3:full_art:forest-trees")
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
        # Legacy unknown T3: a normal photo creates no combination.
        self._seed(uid="456", username="Plain", golf_id=999998)
        self._mint(uid="456", foil=3)
        self._sql("UPDATE player_cards SET artwork_kind=NULL,"
                  " artwork_scene=NULL WHERE discord_id='456'")
        self._sql("UPDATE player_card_vault SET artwork_kind=NULL,"
                  " artwork_scene=NULL WHERE discord_id='456'")
        self._sql("DELETE FROM player_card_special_portraits"
                  " WHERE discord_id='456'")
        run(db.save_card_photo(self.db_path, GUILD, "456", b"p",
                               "image/png"))
        with mock.patch.object(main, "generate_portrait_image", fake):
            run(main._generate_portrait_for_player(GUILD, "456"))
        self.assertEqual(self._vault(uid="456")["entries"], [])
        r = self.client.post("/api/players/me/card/vault/save-current",
                             headers=self.h("456"))
        self.assertIsNone(r.json()["entry"]["artwork_kind"])
        self.assertIsNone(r.json()["entry"]["combination_key"])

    def test_pending_failed_no_likeness_combo_kept(self):
        self._seed(); card = self._mint(foil=4)
        body = self._vault()  # pending, stash fallback, first held
        self.assertEqual(body["collection_count"], 1)
        self.assertTrue(body["entries"][0]["card"]["avatar_asset"]
                        .endswith("stash-01.webp"))
        old = os.environ.pop("OPENAI_API_KEY", None)
        if old:
            self.addCleanup(os.environ.__setitem__, "OPENAI_API_KEY", old)
        self.assertEqual(run(main._generate_portrait_for_player(
            GUILD, "123", bonus=True)), "failed_no_key")
        self.assertEqual(self._vault()["collection_count"], 1)
        self.assertEqual(card["artwork_kind"], "full_art")


    def test_selected_automatic_falls_out_to_live(self):
        self._seed(); self._mint(foil=1)
        entry = self._vault()["entries"][0]
        self.assertEqual(self._display(entry["id"]).status_code, 200)
        # Earlier history first makes the selected state a repeat.
        self._sql(
            "INSERT INTO player_card_versions (guild_id, discord_id,"
            " card_season, serial, stats_json, rarity, foil_tier,"
            " reason, saved_at) VALUES (?,?, 'S1', 'GGA-S1-0001', ?,"
            " 'common', 1, 'card_repull', '2026-12-01T00:00:00+00:00')",
            (GUILD, "123", json.dumps({"birdies": 1})))
        c = self.client.get("/api/players/me/card",
                            headers=self.h("123")).json()["card"]
        self.assertFalse(c["is_vault_card"])
        self.assertEqual(self._display(entry["id"]).status_code, 404)


# Unbind the imported base class so pytest does not collect
# ApiTestCase's whole suite a second time under this module.
del ApiTestCase
