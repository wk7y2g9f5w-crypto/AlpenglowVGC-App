"""Central DB tests for the trading-card Vault (Cayden, 2026-12-11).

The auto-copy lives in db.py so the API and the bot gate mint behave
identically; these prove the central paths (mint, ladder, regen,
portrait timing, migration) without the API. Fresh temp DB per test.
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src import cards, db  # noqa: E402

GUILD = "test-guild-999"
STATS = {"pro_handicap": -4.7, "birdies": 100, "partial": False}
FEATURED = {"course": "The Cliffs", "score": 58, "to_par": -13,
            "date": "2026-11-14", "label": "Tournament Win"}


class TestCardVaultDb(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        await db.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def _mint(self, uid="111", foil=2, stats=None):
        with mock.patch.object(cards, "roll_foil_tier",
                               return_value=foil):
            card, created = await db.mint_player_card(
                self.db_path, GUILD, uid, "Alice",
                stats=dict(STATS) if stats is None else stats)
        self.assertTrue(created)
        return card

    async def test_foil_mint_auto_copies_nonfoil_does_not(self):
        card = await self._mint(foil=3)
        entries = await db.list_card_vault(self.db_path, GUILD, "111")
        self.assertEqual(len(entries), 1)
        e = entries[0]
        self.assertEqual((e["source"], e["pack_tier"], e["foil_tier"]),
                         ("mint", "bunker", 3))
        self.assertEqual(e["stats"], STATS)
        self.assertEqual(e["serial"], card["serial"])
        self.assertEqual(e["avatar_asset"],
                         "assets/avatars/stash/stash-01.webp")
        self.assertFalse(e["has_portrait"])
        await self._mint(uid="222", foil=0)
        self.assertEqual(
            await db.list_card_vault(self.db_path, GUILD, "222"), [])
        # A read backfill never invents a non-foil copy either.
        await db.ensure_card_vault(self.db_path, GUILD, "222")
        self.assertEqual(
            await db.list_card_vault(self.db_path, GUILD, "222"), [])

    async def test_ladder_upgrade_bumps_state_and_copies_foil(self):
        await self._mint(foil=1)
        with mock.patch.object(db, "compute_card_rarity",
                               mock.AsyncMock(return_value="rare")), \
                mock.patch.object(cards, "roll_foil_tier",
                                  return_value=2):
            card = await db.refresh_card_rarity(
                self.db_path, GUILD, "111")
        self.assertEqual(card["state_version"], 2)
        self.assertEqual(card["base_rarity"], "rare")
        entries = await db.list_card_vault(self.db_path, GUILD, "111")
        # The pre-change history snapshot keys to state 1, so the
        # backfill cannot duplicate the mint copy.
        await db.ensure_card_vault(self.db_path, GUILD, "111")
        entries = await db.list_card_vault(self.db_path, GUILD, "111")
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["source"], "rarity_upgrade")
        self.assertIsNone(entries[0]["pack_tier"])
        self.assertEqual(entries[0]["base_rarity"], "rare")
        self.assertEqual(entries[1]["source"], "mint")
        # No ladder change: no bump, no copy.
        with mock.patch.object(db, "compute_card_rarity",
                               mock.AsyncMock(return_value="rare")):
            card = await db.refresh_card_rarity(
                self.db_path, GUILD, "111")
        self.assertEqual(card["state_version"], 2)
        self.assertEqual(len(await db.list_card_vault(
            self.db_path, GUILD, "111")), 2)

    async def test_each_regen_own_copy_and_featured_syncs_current(self):
        await self._mint(foil=2)
        await db.set_card_featured(self.db_path, GUILD, "111", FEATURED)
        entries = await db.list_card_vault(self.db_path, GUILD, "111")
        self.assertEqual(len(entries), 1)  # correction, not a pull
        self.assertEqual(entries[0]["featured"], FEATURED)
        for _ in range(2):  # identical stats still get their own copy
            await db.snapshot_card_version(
                self.db_path, GUILD, "111", "card_regen")
            with mock.patch.object(cards, "roll_foil_tier",
                                   return_value=2):
                await db.regenerate_card_stats(
                    self.db_path, GUILD, "111", dict(STATS))
        await db.ensure_card_vault(self.db_path, GUILD, "111")
        entries = await db.list_card_vault(self.db_path, GUILD, "111")
        self.assertEqual(len(entries), 3)
        self.assertEqual([e["source"] for e in entries],
                         ["regen", "regen", "mint"])
        self.assertTrue(all(e["pack_tier"] is None
                            for e in entries[:2]))

    async def test_portrait_finishes_into_current_then_freezes(self):
        await self._mint(foil=2)
        await db.save_generated_portrait(
            self.db_path, GUILD, "111", b"portrait-a", "image/png")
        old = (await db.list_card_vault(
            self.db_path, GUILD, "111"))[0]
        self.assertTrue(old["has_portrait"])
        # A new pull copies the portrait it has; a later portrait
        # syncs only the new state, never the old entry.
        with mock.patch.object(cards, "roll_foil_tier", return_value=1):
            await db.regenerate_card_stats(
                self.db_path, GUILD, "111", dict(STATS, birdies=200),
                vault_source="repull", vault_pack_tier="ace")
        await db.save_generated_portrait(
            self.db_path, GUILD, "111", b"portrait-b", "image/png",
            record_history=False)
        entries = await db.list_card_vault(self.db_path, GUILD, "111")
        self.assertEqual(entries[0]["pack_tier"], "ace")
        self.assertEqual((await db.get_card_vault_portrait(
            self.db_path, GUILD, "111", entries[0]["id"]))["portrait"],
            b"portrait-b")
        self.assertEqual((await db.get_card_vault_portrait(
            self.db_path, GUILD, "111", old["id"]))["portrait"],
            b"portrait-a")
        # Pending/failed never clears frozen bytes; a crew void of
        # the live portrait clears exactly the current copy.
        self.assertTrue(await db.void_generated_portrait(
            self.db_path, GUILD, "111"))
        entries = await db.list_card_vault(self.db_path, GUILD, "111")
        self.assertFalse(entries[0]["has_portrait"])
        self.assertTrue(entries[1]["has_portrait"])

    async def test_ensure_heals_missing_asset_and_stale_selection(self):
        await self._mint(foil=2)
        con = sqlite3.connect(self.db_path)
        con.execute("UPDATE player_card_vault SET avatar_asset = NULL")
        con.execute("UPDATE player_cards SET display_vault_id = 999999")
        con.commit(); con.close()
        card = await db.ensure_card_vault(self.db_path, GUILD, "111")
        self.assertIsNone(card["displayed_vault_id"])
        entries = await db.list_card_vault(self.db_path, GUILD, "111")
        self.assertEqual(entries[0]["avatar_asset"],
                         "assets/avatars/stash/stash-01.webp")

    async def test_migration_adds_vault_to_legacy_db(self):
        legacy = os.path.join(self.tmp.name, "legacy.db")
        con = sqlite3.connect(legacy)
        con.executescript("""
          CREATE TABLE player_cards(
            id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id TEXT NOT NULL,
            discord_id TEXT NOT NULL, golfplus_username TEXT NOT NULL,
            card_season TEXT NOT NULL DEFAULT 'S1',
            serial TEXT NOT NULL UNIQUE, rarity TEXT NOT NULL DEFAULT 'common',
            foil_tier INTEGER NOT NULL DEFAULT 0,
            edition TEXT NOT NULL DEFAULT '1/1', minted_at TEXT NOT NULL,
            stats_json TEXT, featured_json TEXT,
            avatar_traits_json TEXT NOT NULL DEFAULT '{}',
            avatar_features_json TEXT NOT NULL DEFAULT '{}',
            hide_stats INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,
            UNIQUE(guild_id, discord_id, card_season));
          CREATE TABLE player_card_versions(
            id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id TEXT NOT NULL,
            discord_id TEXT NOT NULL, card_season TEXT NOT NULL,
            serial TEXT NOT NULL, stats_json TEXT, rarity TEXT NOT NULL,
            foil_tier INTEGER NOT NULL DEFAULT 0, featured_json TEXT,
            portrait_version TEXT, avatar_asset TEXT, reason TEXT NOT NULL,
            saved_at TEXT NOT NULL);
        """)
        con.execute(
            "INSERT INTO player_cards (guild_id, discord_id,"
            " golfplus_username, serial, foil_tier, minted_at, stats_json,"
            " updated_at) VALUES (?,?,?,?,2,?,?,?)",
            (GUILD, "111", "Alice", "GGA-S1-0001",
             "2026-12-09T08:20:00+00:00", json.dumps(STATS),
             "2026-12-10T08:20:00+00:00"))
        con.execute(
            "INSERT INTO player_card_versions (guild_id, discord_id,"
            " card_season, serial, stats_json, rarity, foil_tier, reason,"
            " saved_at) VALUES (?,?,'S1',?,?,'common',1,'card_repull',?)",
            (GUILD, "111", "GGA-S1-0001",
             json.dumps(dict(STATS, birdies=50)),
             "2026-12-10T07:00:00+00:00"))
        con.commit()
        con.close()
        await db.init_db(legacy)
        card = await db.ensure_card_vault(legacy, GUILD, "111")
        self.assertEqual(card["state_version"], 1)
        self.assertIsNone(card["displayed_vault_id"])
        entries = await db.list_card_vault(legacy, GUILD, "111")
        self.assertEqual([e["source"] for e in entries],
                         ["existing", "history"])
        self.assertEqual(entries[1]["stats"]["birdies"], 50)
        await db.ensure_card_vault(legacy, GUILD, "111")  # idempotent
        self.assertEqual(len(await db.list_card_vault(
            legacy, GUILD, "111")), 2)


    async def test_ladder_special_compatibility(self):
        # Championship carries to any foil ladder tier; full art
        # only to T3/T4. Automatic change, not a new pull.
        await self._mint(foil=1)
        await db.save_special_portrait(
            self.db_path, GUILD, "111", "S1", 1, "championship",
            b"augusta", "image/png", "Augusta National")
        with mock.patch.object(db, "compute_card_rarity",
                               mock.AsyncMock(return_value="rare")), \
                mock.patch.object(cards, "roll_foil_tier",
                                  return_value=2):
            card = await db.refresh_card_rarity(
                self.db_path, GUILD, "111")
        self.assertEqual((await db.get_live_card_portrait(
            self.db_path, GUILD, "111"))["image"], b"augusta")
        await db.save_special_portrait(
            self.db_path, GUILD, "111", "S1", card["state_version"],
            "full_art", b"full", "image/png")
        with mock.patch.object(db, "compute_card_rarity",
                               mock.AsyncMock(return_value="epic")), \
                mock.patch.object(cards, "roll_foil_tier",
                                  return_value=1):
            await db.refresh_card_rarity(self.db_path, GUILD, "111")
        self.assertIsNone(await db.get_live_card_portrait(
            self.db_path, GUILD, "111"))


if __name__ == "__main__":
    unittest.main()
