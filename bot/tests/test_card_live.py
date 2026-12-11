"""Central DB tests after the Card Vault rollback (Cayden,
2026-12-11): the live card is the only card and no runtime path
reads or writes the unused legacy Vault table, while state
versions, assigned artwork, ladder carry, the season stats lock,
history snapshots, schema compatibility, and the one-query batched
avatar lookup keep working. The non-Vault coverage that lived in
test_card_vault.py is preserved here. Fresh temp DB per test.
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


class TestCardLiveDb(unittest.IsolatedAsyncioTestCase):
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

    def _sql(self, sql, params=()):
        con = sqlite3.connect(self.db_path)
        rows = con.execute(sql, params).fetchall()
        con.commit(); con.close()
        return rows

    def _vault_rows(self):
        return self._sql("SELECT * FROM player_card_vault ORDER BY id")

    async def test_mint_live_assignment_no_vault(self):
        card = await self._mint(foil=3)
        self.assertEqual(card["artwork_kind"], "full_art")
        self.assertIn(card["artwork_scene"], cards.FULL_ART_SCENES)
        self.assertEqual(card["state_version"], 1)
        self.assertNotIn("display_vault_id", card)
        self.assertNotIn("combination_key", card)
        await self._mint(uid="222", foil=0)
        # Re-mint is idempotent and also writes no Vault row.
        again, created = await db.mint_player_card(
            self.db_path, GUILD, "111", "Alice", stats=dict(STATS))
        self.assertFalse(created)
        self.assertEqual(again["serial"], card["serial"])
        self.assertEqual(self._vault_rows(), [])

    async def test_ladder_bumps_state_history_no_vault(self):
        await self._mint(foil=1)
        with mock.patch.object(db, "compute_card_rarity",
                               mock.AsyncMock(return_value="rare")), \
                mock.patch.object(cards, "roll_foil_tier",
                                  return_value=2):
            card = await db.refresh_card_rarity(
                self.db_path, GUILD, "111")
        self.assertEqual(card["state_version"], 2)
        self.assertEqual(card["base_rarity"], "rare")
        history = await db.list_card_versions(self.db_path, GUILD, "111")
        self.assertEqual([h["reason"] for h in history],
                         ["rarity_upgrade"])
        self.assertEqual(history[0]["state_version"], 1)
        # No ladder change: no bump, no snapshot.
        with mock.patch.object(db, "compute_card_rarity",
                               mock.AsyncMock(return_value="rare")):
            card = await db.refresh_card_rarity(
                self.db_path, GUILD, "111")
        self.assertEqual(card["state_version"], 2)
        self.assertEqual(len(await db.list_card_versions(
            self.db_path, GUILD, "111")), 1)
        self.assertEqual(self._vault_rows(), [])

    async def test_regen_featured_portraits_no_vault(self):
        await self._mint(foil=2)
        card = await db.set_card_featured(
            self.db_path, GUILD, "111", FEATURED)
        self.assertEqual(card["featured"], FEATURED)
        self.assertEqual(card["state_version"], 1)  # correction only
        await db.save_generated_portrait(
            self.db_path, GUILD, "111", b"portrait-a", "image/png")
        for _ in range(2):
            await db.snapshot_card_version(
                self.db_path, GUILD, "111", "card_regen")
            with mock.patch.object(cards, "roll_foil_tier",
                                   return_value=2):
                await db.regenerate_card_stats(
                    self.db_path, GUILD, "111", dict(STATS))
        card = await db.get_player_card(self.db_path, GUILD, "111")
        self.assertEqual(card["state_version"], 3)
        self.assertEqual(card["featured"], FEATURED)
        self.assertEqual((await db.get_live_card_portrait(
            self.db_path, GUILD, "111"))["image"], b"portrait-a")
        self.assertTrue(await db.void_generated_portrait(
            self.db_path, GUILD, "111"))
        self.assertIsNone(await db.get_live_card_portrait(
            self.db_path, GUILD, "111"))
        self.assertEqual(self._vault_rows(), [])

    async def test_old_vault_row_and_selection_never_touched(self):
        await self._mint(foil=1)
        self._sql(
            "INSERT INTO player_card_vault (guild_id, discord_id,"
            " card_season, serial, golfplus_username, minted_at,"
            " rarity, foil_tier, source, source_key, saved_at)"
            " VALUES (?,?, 'S1', 'GGA-S1-0001', 'Old', '2026-12-10',"
            " 'rare', 4, 'manual', 'state:S1:99', '2026-12-11')",
            (GUILD, "111"))
        vault_id = self._sql("SELECT id FROM player_card_vault")[0][0]
        self._sql("UPDATE player_cards SET display_vault_id = ?",
                  (vault_id,))
        before = self._vault_rows()
        with mock.patch.object(cards, "roll_foil_tier", return_value=0):
            card = await db.regenerate_card_stats(
                self.db_path, GUILD, "111", dict(STATS),
                reroll_source="repull")
        self.assertEqual(card["foil_tier"], 0)  # live, not the T4 row
        await db.save_special_portrait(
            self.db_path, GUILD, "111", "S1", 1, "championship",
            b"late", "image/png", "Augusta National")
        await db.get_player_card(self.db_path, GUILD, "111")
        await db.get_card_avatars(self.db_path, GUILD, ["111"])
        self.assertEqual(self._vault_rows(), before)

    async def test_migration_legacy_db_live_only(self):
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
        card = await db.get_player_card(legacy, GUILD, "111")
        self.assertEqual(card["state_version"], 1)
        self.assertEqual(card["artwork_kind"], "normal")  # T2 legacy
        # No import: the legacy table stays empty, history unrewritten.
        con = sqlite3.connect(legacy)
        self.assertEqual(con.execute(
            "SELECT COUNT(*) FROM player_card_vault").fetchone()[0], 0)
        self.assertEqual(json.loads(con.execute(
            "SELECT stats_json FROM player_card_versions").fetchone()[0]
            )["birdies"], 50)
        con.close()

    async def test_ladder_carry_exact_or_fresh_assignment(self):
        await self._mint(foil=1)
        self._sql("UPDATE player_cards SET artwork_kind='championship',"
                  " artwork_scene='Augusta National'")
        await db.save_special_portrait(
            self.db_path, GUILD, "111", "S1", 1, "championship",
            b"augusta", "image/png", "Augusta National")
        with mock.patch.object(db, "compute_card_rarity",
                               mock.AsyncMock(return_value="rare")), \
                mock.patch.object(cards, "roll_foil_tier",
                                  return_value=4):
            card = await db.refresh_card_rarity(
                self.db_path, GUILD, "111")
        # Exact venue + graphic carry to Rare T4.
        self.assertEqual(
            (card["base_rarity"], card["foil_tier"],
             card["artwork_kind"], card["artwork_scene"]),
            ("rare", 4, "championship", "Augusta National"))
        self.assertEqual((await db.get_live_card_portrait(
            self.db_path, GUILD, "111"))["image"], b"augusta")
        # Championship cannot wear no-foil: fresh normal assignment.
        with mock.patch.object(db, "compute_card_rarity",
                               mock.AsyncMock(return_value="common")), \
                mock.patch.object(cards, "roll_foil_tier",
                                  return_value=0):
            card = await db.refresh_card_rarity(
                self.db_path, GUILD, "111")
        self.assertEqual(card["artwork_kind"], "normal")
        self.assertIsNone(await db.get_live_card_portrait(
            self.db_path, GUILD, "111"))
        # Normal -> T3 gets a fresh recorded scene; T3 -> T4 carries
        # that exact scene rather than re-rolling.
        with mock.patch.object(db, "compute_card_rarity",
                               mock.AsyncMock(return_value="rare")), \
                mock.patch.object(cards, "roll_foil_tier",
                                  return_value=3), \
                mock.patch.object(cards, "pick_full_art_scene",
                                  return_value="forest trees"):
            card = await db.refresh_card_rarity(
                self.db_path, GUILD, "111")
        self.assertEqual(card["artwork_scene"], "forest trees")
        with mock.patch.object(db, "compute_card_rarity",
                               mock.AsyncMock(return_value="epic")), \
                mock.patch.object(cards, "roll_foil_tier",
                                  return_value=4), \
                mock.patch.object(cards, "pick_full_art_scene",
                                  return_value="flat horizons"):
            card = await db.refresh_card_rarity(
                self.db_path, GUILD, "111")
        self.assertEqual(
            (card["artwork_kind"], card["artwork_scene"]),
            ("full_art", "forest trees"))
        self.assertEqual(card["stats"], STATS)  # ladder never stats
        self.assertEqual(self._vault_rows(), [])

    async def test_artwork_assignment_validation(self):
        for base, foil, kind, scene in (
                ("epic", 0, "normal", None),
                ("legendary", 0, "normal", None),
                ("legendary", 1, "normal", None),
                ("common", 0, "championship", "Augusta National"),
                ("common", 2, "full_art", "forest trees"),
                ("common", 3, "normal", None),
                ("common", 3, "full_art", None),
                ("mythic", 4, "full_art", "forest trees")):
            self.assertFalse(cards.is_valid_artwork_assignment(
                base, foil, kind, scene), (base, foil, kind))
        self.assertTrue(cards.is_valid_artwork_assignment(
            "rare", 3, "full_art", "forest trees"))
        # Championship overrides T3/T4; no bonus on no-foil.
        self.assertEqual(cards.assign_artwork(4, "St Andrews"),
                         ("championship", "St Andrews"))
        self.assertEqual(cards.assign_artwork(0, "St Andrews"),
                         ("normal", None))

    async def test_stats_lock_and_partial_repair(self):
        await self._mint(foil=1)
        with mock.patch.object(cards, "roll_foil_tier", return_value=2):
            card = await db.regenerate_card_stats(
                self.db_path, GUILD, "111", dict(STATS, birdies=999),
                reroll_source="repull",
                championship_scene="St Andrews")
        self.assertEqual(card["stats"], STATS)  # caller cannot unlock
        self.assertEqual(
            (card["artwork_kind"], card["artwork_scene"]),
            ("championship", "St Andrews"))
        # A regen can never take the re-pull championship bonus.
        with mock.patch.object(cards, "roll_foil_tier", return_value=2):
            card = await db.regenerate_card_stats(
                self.db_path, GUILD, "111", dict(STATS),
                reroll_source="regen", championship_scene="St Andrews")
        self.assertEqual(card["artwork_kind"], "normal")
        # Partial: the one complete repair locks.
        await self._mint(uid="222", foil=1,
                         stats=cards.partial_stats(-1))
        with mock.patch.object(cards, "roll_foil_tier", return_value=2):
            await db.regenerate_card_stats(
                self.db_path, GUILD, "222", None, reroll_source="regen")
        card, filled = await db.fill_card_stats(
            self.db_path, GUILD, "222", dict(STATS, birdies=7))
        self.assertTrue(filled)
        self.assertEqual(card["stats"]["birdies"], 7)
        _, filled = await db.fill_card_stats(
            self.db_path, GUILD, "222", dict(STATS, birdies=8))
        self.assertFalse(filled)
        self.assertEqual(self._vault_rows(), [])

    async def test_legacy_columns_migrate_compatibility(self):
        legacy = os.path.join(self.tmp.name, "compat.db")
        con = sqlite3.connect(legacy)
        con.executescript("""
          CREATE TABLE player_card_vault(
            id INTEGER PRIMARY KEY, guild_id TEXT, discord_id TEXT,
            card_season TEXT, source TEXT, card_updated_at TEXT,
            saved_at TEXT);
          CREATE TABLE player_card_special_portraits(
            guild_id TEXT, discord_id TEXT, card_season TEXT,
            state_version INTEGER, kind TEXT);
          INSERT INTO player_card_vault VALUES
            (1, 'g', '111', 'S1', 'manual', '2026-12-10', '2026-12-11');
        """)
        con.commit(); con.close()
        await db.init_db(legacy)
        con = sqlite3.connect(legacy)
        # Columns arrive for compatibility; the unused row itself is
        # neither backfilled nor deleted.
        cols = [r[1] for r in con.execute(
            "PRAGMA table_info(player_card_vault)")]
        self.assertTrue({"is_manual", "pulled_at", "pull_artwork_kind"}
                        <= set(cols))
        self.assertEqual(con.execute(
            "SELECT source, pulled_at FROM player_card_vault"
        ).fetchone(), ("manual", None))
        cols = [r[1] for r in con.execute(
            "PRAGMA table_info(player_card_special_portraits)")]
        self.assertIn("origin", cols)
        for table in ("player_cards", "player_card_versions",
                      "player_card_vault"):
            cols = [r[1] for r in con.execute(
                f"PRAGMA table_info({table})")]
            self.assertTrue({"artwork_kind", "artwork_scene"} <= set(cols))
        con.close()

    async def test_card_avatars_one_query_batch(self):
        await self._mint(uid="111", foil=0)
        await self._mint(uid="222", foil=3)
        await db.save_generated_portrait(
            self.db_path, GUILD, "222", b"base", "image/png")
        await db.mark_special_portrait_pending(
            self.db_path, GUILD, "222", "S1", 1, "full_art",
            "forest trees", origin="pull_full_art")
        calls = []
        real = db._fetchall

        async def counting(db_path, sql, params=()):
            calls.append(sql)
            return await real(db_path, sql, params)

        with mock.patch.object(db, "_fetchall", counting):
            avatars = await db.get_card_avatars(
                self.db_path, GUILD, ["111", "222", "999", "111"])
        self.assertEqual(len(calls), 1)  # one query for the batch
        self.assertNotIn("player_card_vault", calls[0])
        self.assertNotIn("stats", calls[0])
        self.assertTrue(avatars["111"]["avatar_asset"])
        # Pending special does not hide the ready base.
        self.assertEqual(avatars["222"]["avatar_url"],
                         "/api/players/222/card/portrait")
        self.assertFalse(avatars["999"]["has_card"])
        self.assertEqual(await db.get_card_avatars(
            self.db_path, GUILD, []), {})


if __name__ == "__main__":
    unittest.main()
