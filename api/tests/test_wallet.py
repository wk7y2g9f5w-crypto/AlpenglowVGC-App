"""Wallet + purse/earnings (Cayden 2026-12-09): in-app credits.

- Every player gets a one-time 1,000-credit starting balance (granted
  on player creation, backfilled for existing players, never twice).
- A tournament's purse splits by finishing position (PGA percentages,
  top 20, normalized to the paid finishers; ties split the combined
  purse for the tied positions equally; rounding remainder to the
  winner) when the tournament completes. Idempotent — a second
  finalization never double-pays.
- A wrong purse is correctable on a completed tournament: the old
  payout is removed and the new purse is paid (or nothing, when the
  purse is cleared).
- GET /api/wallet/me: balance + ledger entries.
  GET /api/wallet/me/earnings: per-tournament earnings summary.
"""
from test_api import ApiTestCase, run, GUILD, main  # noqa: F401

from src import db

PARS_18 = ",".join(["4"] * 18)


class WalletApiTestCase(ApiTestCase):
    def _mk_tournament(self, purse=None, name="Purse Open"):
        return run(db.create_tournament(
            self.db_path, GUILD, name, "stroke", 18,
            "Pebble Beach Golf Links", PARS_18, "d", "1",
            start_date="2026-10-03", end_date="2026-10-10",
            purse=purse,
        ))

    def _finish_with_scores(self, tid, scores):
        """scores: {discord_id: [18 scores]} — seeds verified R1 cards
        and completes the tournament via the API (crew). Each player is
        upserted first (as a login would), so they hold the 1,000-credit
        starting balance before any purse is paid."""
        for pid in scores:
            run(db.upsert_player(self.db_path, pid, f"User{pid}"))
        tt_id = self._past_tee_time(
            tid, creator="123",
            extra_players=[p for p in scores if p != "123"])
        for pid, s in scores.items():
            run(db.upsert_scorecard(self.db_path, tid, pid, None, tt_id,
                                    s, "verified", round_number=1))
        self._crew(True)
        r = self.client.post(f"/api/tournaments/{tid}/complete",
                             headers=self.h("1"))
        self.assertEqual(r.status_code, 200, r.text)

    def _balance(self, pid):
        return run(db.get_wallet_balance(self.db_path, pid))

    def _purse_entries(self, tid, pid=None):
        rows = run(db.get_wallet_entries(self.db_path, pid or "123",
                                         limit=100))
        return [e for e in rows
                if e["type"] == "purse_earning"
                and e["tournament_id"] == tid]

    # -- starting balance -------------------------------------------------
    def test_starting_balance_once(self):
        r = self.client.get("/api/wallet/me", headers=self.h("123"))
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["balance"], 1000)
        starts = [e for e in body["entries"]
                  if e["type"] == "starting_balance"]
        self.assertEqual(len(starts), 1)
        self.assertEqual(starts[0]["amount"], 1000)
        # A second read grants nothing twice.
        r = self.client.get("/api/wallet/me", headers=self.h("123"))
        self.assertEqual(r.json()["balance"], 1000)
        self.assertEqual(len([e for e in r.json()["entries"]
                              if e["type"] == "starting_balance"]), 1)

    def test_starting_balance_on_player_creation(self):
        run(db.upsert_player(self.db_path, "777", "New"))
        self.assertEqual(self._balance("777"), 1000)
        # Re-upsert (every login) grants nothing twice.
        run(db.upsert_player(self.db_path, "777", "New"))
        self.assertEqual(self._balance("777"), 1000)

    def test_starting_balance_backfill(self):
        # A player row created without the grant (e.g. pre-wallet) is
        # backfilled by init_db's migration — simulate by deleting the
        # entry and re-running init_db.
        run(db.upsert_player(self.db_path, "888", "Old"))
        run(db._execute(
            self.db_path,
            "DELETE FROM wallet_ledger WHERE player_discord_id = ?"
            " AND type = 'starting_balance'", ("888",)))
        self.assertEqual(self._balance("888"), 0)
        run(db.init_db(self.db_path))
        self.assertEqual(self._balance("888"), 1000)

    def test_wallet_requires_auth(self):
        r = self.client.get("/api/wallet/me")
        self.assertEqual(r.status_code, 401, r.text)
        r = self.client.get("/api/wallet/me/earnings")
        self.assertEqual(r.status_code, 401, r.text)

    # -- purse payout ------------------------------------------------------
    def test_old_schema_migrates_wallet_type_check(self):
        # Cayden, 2026-12-10 12:07 MST: the wallet_ledger type CHECK
        # gains 'card_regen' (Cayden-only card regeneration charge).
        # A live DB predates the type — init_db must rebuild the
        # table (SQLite can't ALTER a CHECK), preserving every row.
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
                        ('starting_balance','purse_earning',
                         'bet_stake','bet_payout','adjustment')),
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
                    " 'Welcome bonus', '2026-12-01')"
                )
                await con.commit()
            return legacy

        legacy = run(build_legacy())
        self.addCleanup(os.remove, legacy)
        run(db.init_db(legacy))  # must migrate, not lose the row
        self.assertEqual(run(db.get_wallet_balance(legacy, "123")),
                         1000)
        # The widened check now accepts card_regen.
        run(db.add_wallet_entry(legacy, "123", 0, "card_regen",
                                description="Card regeneration — X"))
        entries = run(db.get_wallet_entries(legacy, "123"))
        charges = [e for e in entries if e["type"] == "card_regen"]
        self.assertEqual(len(charges), 1)
        self.assertEqual(charges[0]["amount"], 0)

    def test_purse_payout_on_complete(self):
        tid = self._mk_tournament(purse=10000)
        # 123 wins (72), 456 second (76). PGA: 18.0 / 10.9 normalized
        # over 28.9 -> winner 6228, second 3772.
        self._finish_with_scores(tid, {"123": [4] * 18,
                                       "456": [4] * 17 + [8]})
        self.assertEqual(self._balance("123"), 1000 + 6228)
        self.assertEqual(self._balance("456"), 1000 + 3772)
        entries = self._purse_entries(tid, "123")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["amount"], 6228)
        self.assertEqual(entries[0]["tournament_id"], tid)

    def test_purse_payout_ties(self):
        tid = self._mk_tournament(purse=7160)
        # 123 and 456 tie for 1st (72 each), 789 third (76).
        # Tied P1: positions 1+2 combined (18.0+10.9=28.9) split equally;
        # P3: 6.9. Normalized over 35.8 -> 2890 each, 1380.
        self._finish_with_scores(tid, {"123": [4] * 18,
                                       "456": [4] * 18,
                                       "789": [4] * 17 + [8]})
        self.assertEqual(self._balance("123"), 1000 + 2890)
        self.assertEqual(self._balance("456"), 1000 + 2890)
        self.assertEqual(self._balance("789"), 1000 + 1380)

    def test_purse_payout_normalizes_few_finishers(self):
        tid = self._mk_tournament(purse=1000)
        # Only two finishers: the full purse is distributed between
        # them (winner 623, second 377), not just the top-2 PGA share.
        self._finish_with_scores(tid, {"123": [4] * 18,
                                       "456": [4] * 17 + [8]})
        self.assertEqual(self._balance("123"), 1000 + 623)
        self.assertEqual(self._balance("456"), 1000 + 377)

    def test_no_purse_no_payout(self):
        tid = self._mk_tournament(purse=None)
        self._finish_with_scores(tid, {"123": [4] * 18,
                                       "456": [4] * 17 + [8]})
        self.assertEqual(self._balance("123"), 1000)
        self.assertEqual(self._balance("456"), 1000)
        self.assertEqual(self._purse_entries(tid, "123"), [])
        self.assertEqual(self._purse_entries(tid, "456"), [])

    def test_purse_payout_idempotent(self):
        tid = self._mk_tournament(purse=10000)
        self._finish_with_scores(tid, {"123": [4] * 18,
                                       "456": [4] * 17 + [8]})
        # Finalization again (via the award helper, as a re-award path
        # would) pays nothing twice.
        result = run(main.award_purse(self.db_path, tid))
        self.assertEqual(result["paid"], 0)
        self.assertEqual(result["reason"], "already_paid")
        self.assertEqual(self._balance("123"), 1000 + 6228)
        self.assertEqual(self._balance("456"), 1000 + 3772)
        self.assertEqual(len(self._purse_entries(tid, "123")), 1)

    def test_purse_edit_repay_on_completed(self):
        tid = self._mk_tournament(purse=10000)
        self._finish_with_scores(tid, {"123": [4] * 18,
                                       "456": [4] * 17 + [8]})
        self.assertEqual(self._balance("123"), 1000 + 6228)
        # Correct the purse: the old payout is removed and the new
        # purse is paid (20000 -> winner 12457, second 7543).
        self._crew(True)
        r = self.client.patch(f"/api/tournaments/{tid}",
                              headers=self.h("1"), json={"purse": 20000})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["purse"], 20000)
        self.assertEqual(self._balance("123"), 1000 + 12457)
        self.assertEqual(self._balance("456"), 1000 + 7543)
        self.assertEqual(len(self._purse_entries(tid, "123")), 1)
        # Clear the purse: the payout goes away entirely.
        r = self.client.patch(f"/api/tournaments/{tid}",
                              headers=self.h("1"), json={"purse": None})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(r.json()["purse"])
        self.assertEqual(self._balance("123"), 1000)
        self.assertEqual(self._balance("456"), 1000)
        self.assertEqual(self._purse_entries(tid, "123"), [])

    def test_purse_set_on_create(self):
        self._crew(True)
        r = self.client.post(
            "/api/tournaments", headers=self.h("123"),
            json={
                "name": "Purse Event", "format": "stroke",
                "league": "protour", "holes": 18,
                "course": "Pebble Beach Golf Links",
                "start_date": "2026-10-03", "end_date": "2026-10-10",
                "purse": 5000,
            })
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["purse"], 5000)

    def test_purse_negative_422(self):
        self._crew(True)
        r = self.client.post(
            "/api/tournaments", headers=self.h("123"),
            json={
                "name": "Bad Purse", "format": "stroke",
                "league": "protour", "holes": 18,
                "course": "Pebble Beach Golf Links",
                "start_date": "2026-10-03", "end_date": "2026-10-10",
                "purse": -100,
            })
        self.assertEqual(r.status_code, 422, r.text)

    # -- earnings endpoint ---------------------------------------------------
    def test_earnings_endpoint(self):
        tid = self._mk_tournament(purse=10000, name="Purse Event")
        self._finish_with_scores(tid, {"123": [4] * 18,
                                       "456": [4] * 17 + [8]})
        r = self.client.get("/api/wallet/me/earnings", headers=self.h("123"))
        self.assertEqual(r.status_code, 200, r.text)
        earnings = r.json()["earnings"]
        self.assertEqual(len(earnings), 1)
        self.assertEqual(earnings[0]["tournament_id"], tid)
        self.assertEqual(earnings[0]["tournament_name"], "Purse Event")
        self.assertEqual(earnings[0]["position"], 1)
        self.assertEqual(earnings[0]["amount"], 6228)
        # The loser sees their own earnings, not the winner's.
        r = self.client.get("/api/wallet/me/earnings", headers=self.h("456"))
        self.assertEqual(len(r.json()["earnings"]), 1)
        self.assertEqual(r.json()["earnings"][0]["position"], 2)
        self.assertEqual(r.json()["earnings"][0]["amount"], 3772)

    def test_earnings_empty(self):
        r = self.client.get("/api/wallet/me/earnings", headers=self.h("123"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["earnings"], [])

    # -- split_purse unit checks -------------------------------------------
    def test_split_purse_top20_cap(self):
        # 25 finishers: only the top 20 are paid, and the full purse is
        # distributed among them.
        rows = [{"player_discord_id": str(i), "position": i}
                for i in range(1, 26)]
        splits = main.split_purse(10000, rows)
        self.assertEqual(len(splits), 20)
        self.assertEqual(sum(s["amount"] for s in splits), 10000)
        self.assertEqual(splits[0]["position"], 1)

    def test_split_purse_remainder_to_winner(self):
        # A tiny purse with many finishers: the rounding remainder goes
        # to the winner, and the total still equals the purse.
        rows = [{"player_discord_id": str(i), "position": i}
                for i in range(1, 6)]
        splits = main.split_purse(7, rows)
        self.assertEqual(sum(s["amount"] for s in splits), 7)
        self.assertEqual(splits[0]["amount"],
                         max(s["amount"] for s in splits))


# Prevent pytest from re-collecting the whole inherited ApiTestCase suite
# under this module (see AGENTS.md).
del ApiTestCase
