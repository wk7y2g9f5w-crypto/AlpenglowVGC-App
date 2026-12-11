"""Central DB tests for the trading-card Vault (Cayden, 2026-12-11,
118 combinations same day: first copy of each base x foil x
assigned artwork, plus unlimited manual pins; season stats locked).

The archive/retention lives in db.py so the API and the bot gate
mint behave identically; these prove the central paths (mint,
ladder, regen, portrait timing, migration, retention) without the
API. Fresh temp DB per test.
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

    def _add_state(self, uid, state, base="common", foil=0,
                   source="repull", manual=0, kind="auto", scene=None):
        """One more frozen archive state, cloned from the mint row."""
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        row = dict(con.execute(
            "SELECT * FROM player_card_vault WHERE discord_id = ?"
            " ORDER BY id LIMIT 1", (uid,)).fetchone())
        row.pop("id")
        if kind == "auto":
            kind, scene = (("full_art", "mountain ranges")
                           if foil >= 3 else ("normal", None))
        row.update(state_version=state, rarity=base, foil_tier=foil,
                   source=source, is_manual=manual,
                   source_key=f"state:S1:{state}",
                   pull_artwork_kind=None, pull_artwork_at=None,
                   artwork_kind=kind, artwork_scene=scene,
                   portrait=None, portrait_content_type=None,
                   portrait_version=None,
                   stats_json=json.dumps(dict(STATS, birdies=state)),
                   pulled_at=f"2026-12-{state:02d}T00:00:00+00:00",
                   saved_at=f"2026-12-{state:02d}T00:00:00+00:00")
        cols = list(row)
        con.execute(
            f"INSERT INTO player_card_vault ({','.join(cols)})"
            f" VALUES ({','.join('?' * len(cols))})",
            [row[c] for c in cols])
        con.commit(); con.close()

    def _sql(self, sql, params=()):
        con = sqlite3.connect(self.db_path)
        rows = con.execute(sql, params).fetchall()
        con.commit(); con.close()
        return rows

    async def _states(self, uid="111"):
        entries = await db.list_card_vault(self.db_path, GUILD, uid)
        return {e["state_version"]: e for e in entries}

    async def test_every_mint_frozen_as_combination_first(self):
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
        self.assertEqual(e["artwork_kind"], "full_art")
        self.assertIn(e["artwork_scene"], cards.FULL_ART_SCENES)
        self.assertEqual(e["combination_key"],
                         card["combination_key"])
        # A lone non-foil mint is its combination first.
        await self._mint(uid="222", foil=0)
        await db.ensure_card_vault(self.db_path, GUILD, "222")
        entries = await db.list_card_vault(self.db_path, GUILD, "222")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["retention_reasons"], ["collection"])
        self.assertFalse(entries[0]["is_manual"])
        self.assertIsNone(entries[0]["pull_art_kind"])
        self.assertTrue(entries[0]["pulled_at"])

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
        # Same Common T2 normal three times: first only automatic,
        # all three exact states stay in the archive.
        self.assertEqual([e["source"] for e in entries], ["mint"])
        self.assertEqual(self._sql(
            "SELECT COUNT(*) FROM player_card_vault")[0][0], 3)
        self.assertEqual(self._sql(
            "SELECT pack_tier FROM player_card_vault"
            " WHERE source='regen'"), [(None,), (None,)])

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
        # Complete live stats lock/normalize the differing history
        # copy; the history row itself is never rewritten.
        self.assertEqual(entries[1]["stats"]["birdies"], 100)
        con = sqlite3.connect(legacy)
        self.assertEqual(json.loads(con.execute(
            "SELECT stats_json FROM player_card_versions").fetchone()[0]
            )["birdies"], 50)
        con.close()
        await db.ensure_card_vault(legacy, GUILD, "111")  # idempotent
        self.assertEqual(len(await db.list_card_vault(
            legacy, GUILD, "111")), 2)



    async def test_ladder_carry_exact_or_fresh_assignment(self):
        await self._mint(foil=1)
        self._sql("UPDATE player_cards SET artwork_kind='championship',"
                  " artwork_scene='Augusta National'")
        self._sql("UPDATE player_card_vault"
                  " SET artwork_kind='championship',"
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
        # Exact venue + graphic carry to Rare T4 (its own combo).
        self.assertEqual(card["combination_key"],
                         "rare:t4:championship:augusta-national")
        self.assertEqual((await db.get_live_card_portrait(
            self.db_path, GUILD, "111"))["image"], b"augusta")
        # Championship cannot wear no-foil: fresh normal assignment.
        with mock.patch.object(db, "compute_card_rarity",
                               mock.AsyncMock(return_value="common")), \
                mock.patch.object(cards, "roll_foil_tier",
                                  return_value=0):
            card = await db.refresh_card_rarity(
                self.db_path, GUILD, "111")
        self.assertEqual(card["combination_key"], "common:t0:normal")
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
        self.assertEqual(card["combination_key"],
                         "epic:t4:full_art:forest-trees")
        self.assertEqual(card["stats"], STATS)  # ladder never stats


    async def test_enumeration_118_and_impossible(self):
        combos = cards.all_card_combinations()
        self.assertEqual(len(combos), 118)
        self.assertEqual(len({c["combination_key"] for c in combos}), 118)
        self.assertEqual(len([c for c in combos
                              if c["foil_tier"] == 0]), 3)
        self.assertEqual(len([c for c in combos
                              if c["foil_tier"] in (1, 2)]), 45)
        self.assertEqual(len([c for c in combos
                              if c["foil_tier"] >= 3]), 70)
        self.assertEqual(
            {c["artwork_scene"] for c in combos
             if c["artwork_kind"] == "championship"},
            set(cards.CHAMPIONSHIP_VENUE_SCENES))
        self.assertEqual(
            {c["artwork_scene"] for c in combos
             if c["artwork_kind"] == "full_art"},
            set(cards.FULL_ART_SCENES))
        for base, foil, kind, scene in (
                ("epic", 0, "normal", None),
                ("legendary", 0, "normal", None),
                ("legendary", 1, "normal", None),
                ("common", 0, "championship", "Augusta National"),
                ("common", 2, "full_art", "forest trees"),
                ("common", 3, "normal", None),
                ("common", 3, "full_art", None),
                ("mythic", 4, "full_art", "forest trees")):
            self.assertIsNone(cards.combination_key(
                base, foil, kind, scene), (base, foil, kind))
        # Championship overrides T3/T4; no bonus on no-foil.
        self.assertEqual(cards.assign_artwork(4, "St Andrews"),
                         ("championship", "St Andrews"))
        self.assertEqual(cards.assign_artwork(0, "St Andrews"),
                         ("normal", None))


    async def test_first_repeat_scenes_venues_and_legacy(self):
        await self._mint(foil=0)
        # Every scene/venue is distinct; pack/stats/graphic repeats
        # of a key are not.
        state = 2
        for scene in cards.FULL_ART_SCENES:
            self._add_state("111", state, foil=3, kind="full_art",
                            scene=scene); state += 1
        for scene in cards.CHAMPIONSHIP_VENUE_SCENES:
            self._add_state("111", state, foil=3, kind="championship",
                            scene=scene); state += 1
        self._add_state("111", state, foil=3, kind="full_art",
                        scene="forest trees")  # repeat, hidden
        states = await self._states()
        self.assertEqual(set(states), set(range(1, 9)))
        self.assertTrue(all(e["stats"] == STATS
                            for e in states.values()))
        # Manual extra exact repeat, different graphic.
        self._sql("UPDATE player_card_vault SET is_manual=1,"
                  " portrait=?, portrait_content_type='image/png'"
                  " WHERE state_version=9", (b"repeat-face",))
        states = await self._states()
        self.assertEqual(states[9]["retention_reasons"], ["manual"])
        self.assertEqual(states[9]["combination_key"],
                         states[3]["combination_key"])
        # Legacy: exact championship counts (even failed), normal/
        # unknown T3 and impossible Legendary T0 do not; pins stay.
        await self._mint(uid="222", foil=0)
        self._add_state("222", 2, foil=1, kind=None)
        self._add_state("222", 3, foil=3, kind=None)
        self._add_state("222", 4, foil=4, kind=None)
        self._add_state("222", 5, "legendary", 0, kind=None)
        self._add_state("222", 6, foil=2, kind=None)
        await db.mark_special_portrait_failed(
            self.db_path, GUILD, "222", "S1", 2, "championship",
            "boom", "Pebble Beach", origin="pull_bonus")
        await db.save_special_portrait(
            self.db_path, GUILD, "222", "S1", 4, "full_art",
            b"normal", "image/png", "forest trees", origin="normal")
        states = await self._states("222")
        self.assertEqual(set(states), {1, 2, 6})
        self.assertEqual(states[2]["artwork_scene"], "Pebble Beach")
        self._sql("UPDATE player_card_vault SET is_manual=1"
                  " WHERE discord_id='222' AND state_version IN (3,5)")
        states = await self._states("222")
        self.assertIsNone(states[3]["artwork_kind"])
        self.assertIsNone(states[3]["combination_key"])
        self.assertIsNone(states[5]["combination_key"])


    async def test_manual_unlimited_and_manualized_automatic(self):
        await self._mint(foil=0)
        for state in range(2, 16):
            self._add_state("111", state)
        self._sql("UPDATE player_card_vault SET is_manual=1"
                  " WHERE discord_id='111' AND state_version <= 12")
        states = await self._states()
        self.assertEqual(len(states), 12)  # unlimited pins, 1 first
        self.assertEqual(states[1]["retention_reasons"],
                         ["collection", "manual"])
        await self._mint(uid="222", foil=1)
        entry, created = await db.save_current_card_to_vault(
            self.db_path, GUILD, "222", "manual")
        self.assertFalse(created)
        again, created = await db.save_current_card_to_vault(
            self.db_path, GUILD, "222", "manual")
        self.assertEqual((again["id"], created), (entry["id"], False))
        self.assertEqual(entry["retention_reasons"],
                         ["collection", "manual"])


    async def test_existing_cleanup_idempotent_nothing_deleted(self):
        await self._mint(foil=4)
        for state, foil in ((2, 3), (3, 2), (4, 1), (5, 1), (6, 1)):
            self._add_state("111", state, foil=foil)
        self._add_state("111", 7, source="manual")  # pre-flag pin
        self._sql(
            "INSERT INTO player_card_versions (guild_id, discord_id,"
            " card_season, serial, stats_json, rarity, foil_tier,"
            " reason, saved_at) VALUES (?,?, 'S1', 'GGA-S1-0001', ?,"
            " 'rare', 0, 'card_repull', '2026-12-01T00:00:00+00:00')",
            (GUILD, "111", json.dumps(dict(STATS, birdies=9))))
        await db.ensure_card_vault(self.db_path, GUILD, "111")
        entries = await db.list_card_vault(self.db_path, GUILD, "111")
        # History first + 4 state firsts + manual; T1 repeats hide.
        self.assertEqual(len(entries), 6)
        self.assertTrue(any(e["source"] == "history"
                            and e["combination_key"] == "rare:t0:normal"
                            and e["stats"] == STATS for e in entries))
        ids = [e["id"] for e in entries]
        await db.ensure_card_vault(self.db_path, GUILD, "111")
        self.assertEqual([e["id"] for e in await db.list_card_vault(
            self.db_path, GUILD, "111")], ids)
        self.assertEqual(self._sql(
            "SELECT COUNT(*) FROM player_card_vault")[0][0], 8)
        self.assertEqual(self._sql(
            "SELECT COUNT(*) FROM player_card_versions")[0][0], 1)
        hidden = self._sql(
            "SELECT id FROM player_card_vault WHERE state_version=6"
        )[0][0]
        self.assertIsNone(await db.get_card_vault_entry(
            self.db_path, GUILD, "111", hidden))
        self.assertIsNone(await db.get_card_vault_portrait(
            self.db_path, GUILD, "111", hidden))


    async def test_selected_falls_out_manual_selection_stays(self):
        # An earlier history first imported later makes the selected
        # current state a repeat: selection falls back to live.
        for uid, manual in (("111", False), ("222", True)):
            await self._mint(uid=uid, foil=1)
            if manual:
                entry, _ = await db.save_current_card_to_vault(
                    self.db_path, GUILD, uid, "manual")
            else:
                entry = (await db.list_card_vault(
                    self.db_path, GUILD, uid))[0]
            await db.set_displayed_vault_card(
                self.db_path, GUILD, uid, entry["id"])
            self._sql(
                "INSERT INTO player_card_versions (guild_id, discord_id,"
                " card_season, serial, stats_json, rarity, foil_tier,"
                " reason, saved_at) VALUES (?,?, 'S1', ?, ?, 'common',"
                " 1, 'card_repull', '2026-12-01T00:00:00+00:00')",
                (GUILD, uid, entry["serial"], json.dumps(STATS)))
            card = await db.ensure_card_vault(self.db_path, GUILD, uid)
            self.assertEqual(card["displayed_vault_id"],
                             entry["id"] if manual else None)

    async def test_real_paths_mint_regen_repull_ladder_collection(self):
        await self._mint(foil=4)
        for source in ("regen", "repull"):
            await db.snapshot_card_version(
                self.db_path, GUILD, "111", "card_" + source)
            with mock.patch.object(cards, "roll_foil_tier",
                                   return_value=0):
                await db.regenerate_card_stats(
                    self.db_path, GUILD, "111", dict(STATS),
                    vault_source=source,
                    vault_pack_tier="bunker" if source == "repull"
                    else None)
        with mock.patch.object(db, "compute_card_rarity",
                               mock.AsyncMock(return_value="rare")), \
                mock.patch.object(cards, "roll_foil_tier",
                                  return_value=0):
            await db.refresh_card_rarity(self.db_path, GUILD, "111")
        states = await self._states()
        # Mint T4, first Common T0 (regen), ladder Rare T0; the
        # re-pull repeat hides (its row/history stay).
        self.assertEqual(set(states), {1, 2, 4})
        self.assertEqual(states[4]["source"], "rarity_upgrade")
        self.assertEqual(self._sql(
            "SELECT pack_tier FROM player_card_vault"
            " WHERE state_version=3")[0][0], "bunker")
        self.assertEqual(self._sql(
            "SELECT COUNT(*) FROM player_card_vault")[0][0], 4)


    async def test_stats_lock_and_partial_repair(self):
        await self._mint(foil=1)
        with mock.patch.object(cards, "roll_foil_tier", return_value=2):
            card = await db.regenerate_card_stats(
                self.db_path, GUILD, "111", dict(STATS, birdies=999),
                vault_source="repull", vault_pack_tier="ace",
                championship_scene="St Andrews")
        self.assertEqual(card["stats"], STATS)  # caller cannot unlock
        self.assertEqual(card["combination_key"],
                         "common:t2:championship:st-andrews")
        self.assertTrue(all(e["stats"] == STATS for e in
                            await db.list_card_vault(
                                self.db_path, GUILD, "111")))
        # Partial: complete repair locks and normalizes all copies.
        await self._mint(uid="222", foil=1,
                         stats=cards.partial_stats(-1))
        with mock.patch.object(cards, "roll_foil_tier", return_value=2):
            await db.regenerate_card_stats(
                self.db_path, GUILD, "222", None, vault_source="regen")
        card, filled = await db.fill_card_stats(
            self.db_path, GUILD, "222", dict(STATS, birdies=7))
        self.assertTrue(filled)
        self.assertTrue(all(e["stats"]["birdies"] == 7 for e in
                            await db.list_card_vault(
                                self.db_path, GUILD, "222")))
        _, filled = await db.fill_card_stats(
            self.db_path, GUILD, "222", dict(STATS, birdies=8))
        self.assertFalse(filled)

    async def test_vault_columns_migrate_legacy_vault(self):
        legacy = os.path.join(self.tmp.name, "retention.db")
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
        self.assertEqual(con.execute(
            "SELECT is_manual, pulled_at FROM player_card_vault"
        ).fetchone(), (1, "2026-12-10"))
        cols = [r[1] for r in con.execute(
            "PRAGMA table_info(player_card_special_portraits)")]
        self.assertIn("origin", cols)
        for table in ("player_cards", "player_card_versions",
                      "player_card_vault"):
            cols = [r[1] for r in con.execute(
                f"PRAGMA table_info({table})")]
            self.assertTrue({"artwork_kind", "artwork_scene"} <= set(cols))
        con.close()


if __name__ == "__main__":
    unittest.main()
