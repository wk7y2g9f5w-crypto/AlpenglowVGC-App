"""Tests for my_tee_times on GET /api/tournaments.

Profile's "My events" tap-through (Cayden 2026-12-30): each
tournament in the list carries the requesting player's OWN live tee
times (id, round number, starts_at) so the app can offer jumping
straight to one. Another player's tee times never appear, and
archived tee times are excluded (they open in the admin Archive,
not the tee-time detail screen).
"""

from test_api import ApiTestCase as _ApiTestCase, run, GUILD
from src import db

PARS_18 = ",".join(["4"] * 18)

ROUNDS = [
    {"start_date": "2026-01-01", "end_date": "2026-01-02"},
    {"start_date": "2026-01-03", "end_date": "2026-12-31"},
]


class MyTeeTimesApiTestCase(_ApiTestCase):
    def _tourney(self):
        for uid in ("123", "456", "999"):
            self.with_tz(uid)
        return run(db.create_tournament(
            self.db_path, GUILD, "My Tee Times", "stroke", 18,
            "Pebble Beach Golf Links", PARS_18, None, "1",
            rounds=ROUNDS))

    def _mine(self, tid, uid):
        r = self.client.get("/api/tournaments", headers=self.h(uid))
        self.assertEqual(r.status_code, 200, r.text)
        for t in r.json():
            if t["id"] == tid:
                return t["my_tee_times"]
        self.fail(f"tournament {tid} missing from list")

    def _tee_time(self, tid, players, *, rnd=1,
                  starts="2026-01-02T15:30:00+00:00"):
        tt_id = run(db.create_tee_time(
            self.db_path, tid, f"r{rnd}-{starts}", starts, 4,
            players[0], None, round_number=rnd))
        for pid in players:
            self.assertEqual(
                run(db.join_tee_time(self.db_path, tt_id, pid)), "ok")
        return tt_id

    def test_no_tee_times_empty(self):
        tid = self._tourney()
        self.assertEqual(self._mine(tid, "123"), [])

    def test_own_tee_time_listed(self):
        tid = self._tourney()
        tt_id = self._tee_time(tid, ["123"], rnd=2,
                               starts="2026-01-03T17:00:00+00:00")
        mine = self._mine(tid, "123")
        self.assertEqual(mine, [{
            "id": tt_id,
            "round_number": 2,
            "starts_at": "2026-01-03T17:00:00+00:00",
        }])

    def test_multiple_ordered_by_start(self):
        tid = self._tourney()
        later = self._tee_time(tid, ["123"], rnd=1,
                               starts="2026-01-02T18:00:00+00:00")
        earlier = self._tee_time(tid, ["123"], rnd=2,
                                 starts="2026-01-02T09:00:00+00:00")
        mine = self._mine(tid, "123")
        self.assertEqual([m["id"] for m in mine], [earlier, later])

    def test_other_players_tee_times_never_listed(self):
        tid = self._tourney()
        self._tee_time(tid, ["456"])
        # 456's tee time is not 123's: 123 sees nothing, 456 sees it.
        self.assertEqual(self._mine(tid, "123"), [])
        self.assertEqual(len(self._mine(tid, "456")), 1)
        # A bystander sees nothing either.
        self.assertEqual(self._mine(tid, "999"), [])

    def test_shared_tee_time_listed_for_each_player_on_it(self):
        tid = self._tourney()
        self._tee_time(tid, ["123", "456"])
        self.assertEqual(len(self._mine(tid, "123")), 1)
        self.assertEqual(len(self._mine(tid, "456")), 1)

    def test_archived_tee_time_excluded(self):
        tid = self._tourney()
        tt_id = self._tee_time(tid, ["123"])
        run(db._execute(
            self.db_path,
            "UPDATE tee_times SET archived_at = ? WHERE id = ?",
            ("2026-01-04T00:00:00+00:00", tt_id)))
        self.assertEqual(self._mine(tid, "123"), [])


# Prevent pytest from re-collecting the whole inherited ApiTestCase suite
# under this module (see AGENTS.md).
del _ApiTestCase
