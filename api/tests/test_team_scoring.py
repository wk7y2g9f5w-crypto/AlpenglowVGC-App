"""GGA Teams team scoring (Cayden 2026-12-01): Mixed tournaments.

- A 'mixed' tournament plays each round as scramble (the team shares
  ONE card) or strokeplay (each of the 3 members plays their OWN card;
  that round's team score is the sum of the members' totals).
- team_scoring is 'cumulative' for now (team total = sum of the round
  team scores), stored as a real field so later modes need no migration.
- The leaderboard ranks TEAMS (total strokes + to par + per-round
  breakdown with format, member_scores and a partial flag).
- Squads are exactly 3 players; a strokeplay round with a missing
  member card is partial, never a crash.
- Changing a round's format or the team-scoring choice re-computes the
  board; season points still follow the team ranking (half each).
- unittest only; run with: python -m pytest api/tests/ -q
"""
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

from test_api import ApiTestCase, run, GUILD, main  # noqa: E402

from src import db  # noqa: E402

PARS_18 = "4,4,3,4,5,4,3,4,4,4,4,3,4,5,4,3,4,4"
# Par 70 (35 + 35). All-4s = 72 (+2); all-5s = 90 (+20).


class TeamScoringApiTestCase(ApiTestCase):
    """Mixed-format GGA Teams tournaments via the companion API."""

    # -- helpers ------------------------------------------------------
    def setUp(self):
        super().setUp()
        self.tid = None
        for uid, handle in [("1", "Alpha"), ("2", "Bravo"), ("3", "Charlie"),
                            ("4", "Delta"), ("5", "Echo"), ("6", "Foxtrot"),
                            ("7", "Golf")]:
            self.with_tz(uid)
            run(db.set_golfplus_handle(self.db_path, uid, handle))

    def _mixed_body(self, **over):
        body = {
            "name": "GGA Teams Week",
            "format": "mixed",
            "league": "gga_teams",
            "holes": 18,
            "course": "Pebble Beach Golf Links",
            # Explicit pars (par 70) so the test's arithmetic doesn't
            # depend on the course database's official pars (72).
            "pars": PARS_18,
            "start_date": "2026-10-03",
            "end_date": "2026-10-10",
            "team_scoring": "cumulative",
            "rounds": [
                {"format": "scramble"},
                {"format": "strokeplay"},
            ],
        }
        body.update(over)
        return body

    def _create_mixed(self, **over):
        self._crew(True)
        return self.client.post("/api/tournaments", headers=self.h("123"),
                                json=self._mixed_body(**over))

    def _ensure_mixed(self):
        if self.tid is None:
            r = self._create_mixed()
            self.assertEqual(r.status_code, 201, r.text)
            self.tid = r.json()["id"]
            # GGA Teams rosters are admin-managed: self-register is
            # refused (403 teams_admin_only), so the admin endpoint
            # registers the squad members instead.
            for uid in ["1", "2", "3", "4", "5", "6"]:
                run(db.register_player(self.db_path, self.tid, uid))
        return self.tid

    def _mk_team(self, uid, partner_uid):
        r = self.client.post(f"/api/tournaments/{self.tid}/teams",
                             headers=self.h(uid),
                             json={"partner_discord_id": partner_uid})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def _add_member(self, team_id, creator_uid, member_uid):
        return self.client.post(
            f"/api/tournaments/{self.tid}/teams/{team_id}/members",
            headers=self.h(creator_uid),
            json={"player_discord_id": member_uid})

    def _mk_squad(self, uid, p2, p3):
        team = self._mk_team(uid, p2)
        r = self._add_member(team["id"], uid, p3)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _tt(self, uid, team_id, **kw):
        body = {"label": "Sheet", "date": "2026-10-03", "time": "09:30",
                "max_players": 4, "team_id": team_id}
        body.update(kw)
        return self.client.post(
            f"/api/tournaments/{self.tid}/tee-times",
            headers=self.h(uid), json=body)

    def _card(self, tt_id, uid, team_id, scores, round_number,
              player_id=None):
        body = {"team_id": team_id, "scores": scores,
                "round_number": round_number, "complete": True}
        if player_id is not None:
            body["player_discord_id"] = player_id
        return self.client.put(f"/api/tee-times/{tt_id}/scorecard",
                               headers=self.h(uid), json=body)

    def _leaderboard(self):
        r = self.client.get(f"/api/tournaments/{self.tid}/leaderboard",
                            headers=self.h("123"))
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _finish_two_squads(self, vikings_r2=None, bears_r2=None):
        """Two 3-player squads, separate scramble sheets, both rounds carded.

        Vikings (1,2,3) shoot all 4s; Bears (4,5,6) all 5s. R1 is the
        shared scramble card; R2 is three solo cards per team. Pass
        vikings_r2 / bears_r2 as {player_uid: scores} to override the
        R2 cards (e.g. a partial team). Returns (vikings, bears, tt).
        """
        self._ensure_mixed()
        vikings = self._mk_squad("1", "2", "3")
        bears = self._mk_squad("4", "5", "6")
        run(db.set_tournament_status(self.db_path, self.tid, "in_progress"))
        tt = self._tt("1", vikings["id"]).json()
        bears_tt = self._tt("4", bears["id"], label="Bears").json()
        run(db.start_tournament_tee_time(self.db_path, tt["id"], "1"))
        run(db.start_tournament_tee_time(self.db_path, bears_tt["id"], "4"))
        # A one-team scramble sheet is a solo tee time under the
        # existing witness rule, so its card stays pending until crew
        # verification (the normal verify pile) — verify it here, as
        # crew would, before checking the board.
        for sheet, uid, team, scores in (
                (tt, "1", vikings, [4] * 18),
                (bears_tt, "4", bears, [5] * 18)):
            r = self._card(sheet["id"], uid, team["id"], scores, 1)
            self.assertEqual(r.status_code, 200, r.text)
            run(db.verify_scorecard(
                self.db_path, r.json()["card"]["id"], "123"))
        # R2: individual sheets/cards (mixed teams are allowed; one
        # sheet per player keeps this scoring fixture simple).
        for team, cards in (
                (vikings, vikings_r2 or {"1": [4] * 18, "2": [4] * 18,
                                         "3": [4] * 18}),
                (bears, bears_r2 or {"4": [5] * 18, "5": [5] * 18,
                                     "6": [5] * 18})):
            for uid, scores in cards.items():
                r = self._tt(uid, None, round_number=2, max_players=1,
                             label=f"R2 {uid}")
                self.assertEqual(r.status_code, 200, r.text)
                sheet = r.json()
                self.assertEqual(sheet["max_players"], 4)
                run(db.start_tournament_tee_time(
                    self.db_path, sheet["id"], uid))
                r = self._card(sheet["id"], uid, team["id"], scores, 2,
                               player_id=uid)
                self.assertEqual(r.status_code, 200, r.text)
                # Solo sheet: pending until crew verification.
                run(db.verify_scorecard(
                    self.db_path, r.json()["card"]["id"], "123"))
        return vikings, bears, tt

    # -- creation + validation ----------------------------------------
    def test_create_mixed_tournament(self):
        r = self._create_mixed()
        self.assertEqual(r.status_code, 201, r.text)
        body = r.json()
        self.assertEqual(body["format"], "mixed")
        self.assertEqual(body["league"], "gga_teams")
        self.assertEqual(body["team_scoring"], "cumulative")
        self.assertEqual([rd["format"] for rd in body["rounds"]],
                         ["scramble", "strokeplay"])
        row = run(db.get_tournament(self.db_path, body["id"]))
        self.assertEqual(row["team_scoring"], "cumulative")
        rounds = run(db.list_rounds(self.db_path, body["id"]))
        self.assertEqual([x["format"] for x in rounds],
                         ["scramble", "strokeplay"])

    def test_create_mixed_requires_team_scoring(self):
        body = self._mixed_body()
        del body["team_scoring"]
        self._crew(True)
        r = self.client.post("/api/tournaments", headers=self.h("123"),
                             json=body)
        self.assertEqual(r.status_code, 422, r.text)

    def test_create_mixed_requires_round_formats(self):
        r = self._create_mixed(rounds=[{}, {}])
        self.assertEqual(r.status_code, 422, r.text)
        r = self._create_mixed(rounds=[{"format": "scramble"}, {}])
        self.assertEqual(r.status_code, 422, r.text)

    def test_create_single_round_mixed(self):
        # One round is fine for Mixed, as long as it has a format.
        r = self._create_mixed(rounds=[{"format": "strokeplay"}])
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual([rd["format"] for rd in r.json()["rounds"]],
                         ["strokeplay"])

    def test_create_mixed_rejects_bad_round_format(self):
        r = self._create_mixed(
            rounds=[{"format": "scramble"}, {"format": "best_ball"}])
        self.assertEqual(r.status_code, 422, r.text)

    def test_round_format_on_non_mixed_rejected(self):
        self._crew(True)
        body = self._create_body(format="scramble", league="gga_teams",
                                 rounds=[{"format": "scramble"}])
        r = self.client.post("/api/tournaments", headers=self.h("123"),
                             json=body)
        self.assertEqual(r.status_code, 422, r.text)

    def test_mixed_rejected_outside_gga_teams(self):
        r = self._create_mixed(league="protour")
        self.assertEqual(r.status_code, 422, r.text)

    def test_team_scoring_unknown_value_rejected(self):
        r = self._create_mixed(team_scoring="best_ball")
        self.assertEqual(r.status_code, 422, r.text)

    def test_team_scoring_rejected_on_protour(self):
        self._crew(True)
        body = self._create_body(format="scramble", league="protour",
                                 team_scoring="cumulative")
        r = self.client.post("/api/tournaments", headers=self.h("123"),
                             json=body)
        self.assertEqual(r.status_code, 422, r.text)

    def test_single_round_scramble_gga_teams_no_team_scoring(self):
        # Single-round scramble in the teams league needs no choice.
        self._crew(True)
        body = self._create_body(format="scramble", league="gga_teams")
        r = self.client.post("/api/tournaments", headers=self.h("123"),
                             json=body)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertIsNone(r.json()["team_scoring"])

    def test_multi_round_gga_teams_requires_team_scoring(self):
        self._crew(True)
        body = self._create_body(
            format="scramble", league="gga_teams",
            rounds=[{}, {}])
        r = self.client.post("/api/tournaments", headers=self.h("123"),
                             json=body)
        self.assertEqual(r.status_code, 422, r.text)
        body["team_scoring"] = "cumulative"
        r = self.client.post("/api/tournaments", headers=self.h("123"),
                             json=body)
        self.assertEqual(r.status_code, 201, r.text)

    # -- the board ----------------------------------------------------
    def test_two_round_mixed_cumulative_totals(self):
        self._finish_two_squads()
        board = self._leaderboard()
        self.assertEqual(board["format"], "mixed")
        standings = board["standings"]
        self.assertEqual(len(standings), 2)
        vikings, bears = standings
        # Vikings: R1 72 (+2) + R2 216 (+6) = 288 (+8).
        self.assertEqual(vikings["team_name"], "Alpha & Bravo")
        self.assertEqual(vikings["total"], 288)
        self.assertEqual(vikings["to_par"], 8)
        self.assertEqual(vikings["to_par_display"], "+8")
        self.assertEqual(vikings["rounds_played"], 2)
        # Bears: R1 90 (+20) + R2 270 (+60) = 360 (+80).
        self.assertEqual(bears["total"], 360)
        self.assertEqual(bears["to_par"], 80)
        # Per-round breakdown: format labels + member scores on R2.
        r1, r2 = vikings["rounds"]
        self.assertEqual(r1["format"], "scramble")
        self.assertEqual(r1["total"], 72)
        self.assertEqual(r1["to_par"], 2)
        self.assertEqual(r2["format"], "strokeplay")
        self.assertEqual(r2["total"], 216)
        self.assertEqual(r2["to_par"], 6)
        self.assertFalse(r2.get("partial", False))
        members = sorted(m["total"] for m in r2["member_scores"])
        self.assertEqual(members, [72, 72, 72])
        self.assertEqual(sorted(m["discord_id"]
                                for m in r2["member_scores"]),
                         ["1", "2", "3"])

    def test_partial_strokeplay_round(self):
        # Only 2 of the 3 Vikings post R2 — the round is a partial sum
        # (144), flagged, and the board still ranks the team.
        self._finish_two_squads(vikings_r2={"1": [4] * 18, "2": [4] * 18})
        board = self._leaderboard()
        standings = board["standings"]
        self.assertEqual(len(standings), 2)
        vikings = standings[0]
        # R1 72 + partial R2 144 = 216; to_par +2 +4 = +6.
        self.assertEqual(vikings["total"], 216)
        self.assertEqual(vikings["to_par"], 6)
        r2 = vikings["rounds"][1]
        self.assertEqual(r2["format"], "strokeplay")
        self.assertEqual(r2["total"], 144)
        self.assertTrue(r2["partial"])
        missing = [m for m in r2["member_scores"]
                   if m["total"] is None]
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["discord_id"], "3")

    def test_strokeplay_card_needs_player(self):
        self._ensure_mixed()
        vikings = self._mk_squad("1", "2", "3")
        tt = self._tt("1", vikings["id"]).json()
        run(db.start_tournament_tee_time(self.db_path, tt["id"], "1"))
        r = self._card(tt["id"], "1", vikings["id"], [4] * 18, 1)
        self.assertEqual(r.status_code, 200, r.text)
        # R2 is strokeplay — a card with no player is refused.
        r = self.client.put(f"/api/tee-times/{tt['id']}/scorecard",
                            headers=self.h("1"),
                            json={"team_id": vikings["id"],
                                  "scores": [4] * 18, "round_number": 2,
                                  "complete": True})
        self.assertEqual(r.status_code, 422, r.text)

    def test_mixed_squad_must_be_exactly_three(self):
        self._ensure_mixed()
        team = self._mk_team("1", "2")
        # A 2-player squad can't card a mixed round.
        tt = self._tt("1", team["id"]).json()
        run(db.start_tournament_tee_time(self.db_path, tt["id"], "1"))
        r = self._card(tt["id"], "1", team["id"], [4] * 18, 1)
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"], "team_size")

    # -- add-member endpoint ------------------------------------------
    def test_add_team_member(self):
        self._ensure_mixed()
        team = self._mk_team("1", "2")
        r = self._add_member(team["id"], "1", "3")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            sorted(m["discord_id"] for m in r.json()["members"]),
            ["1", "2", "3"])
        # 4th member refused: GGA Teams squads are exactly 3.
        r = self._add_member(team["id"], "1", "4")
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "team_full")
        # Duplicate refused.
        r = self._add_member(team["id"], "1", "3")
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "already_on_team")
        # Only the creator (or an admin) may add.
        r = self._add_member(team["id"], "2", "5")
        self.assertEqual(r.status_code, 403, r.text)
        # The player must be registered.
        r = self._add_member(team["id"], "1", "7")
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"], "player_not_registered")

    # -- editing re-computes ------------------------------------------
    def test_patch_round_format_recomputes(self):
        self._finish_two_squads()
        self._crew(True)
        # R2 becomes a scramble round: the three solo cards no longer
        # count (no shared card exists), so each team drops to R1 only.
        r = self.client.patch(
            f"/api/tournaments/{self.tid}/rounds/2",
            headers=self.h("123"), json={"format": "scramble"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["rounds"][1]["format"], "scramble")
        board = self._leaderboard()
        vikings, bears = board["standings"]
        self.assertEqual(vikings["total"], 72)
        self.assertEqual(vikings["to_par"], 2)
        self.assertEqual(bears["total"], 90)
        self.assertEqual(bears["to_par"], 20)

    def test_patch_round_format_rejected_on_non_mixed(self):
        self._crew(True)
        body = self._create_body(format="scramble", league="gga_teams")
        r = self.client.post("/api/tournaments", headers=self.h("123"),
                             json=body)
        self.assertEqual(r.status_code, 201, r.text)
        tid = r.json()["id"]
        r = self.client.patch(f"/api/tournaments/{tid}/rounds/1",
                              headers=self.h("123"),
                              json={"format": "strokeplay"})
        self.assertEqual(r.status_code, 422, r.text)

    def test_edit_team_scoring(self):
        self._ensure_mixed()
        self._crew(True)
        r = self.client.patch(f"/api/tournaments/{self.tid}",
                              headers=self.h("123"),
                              json={"team_scoring": "best_ball"})
        self.assertEqual(r.status_code, 422, r.text)
        r = self.client.patch(f"/api/tournaments/{self.tid}",
                              headers=self.h("123"),
                              json={"name": "GGA Teams Week 2"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["team_scoring"], "cumulative")

    # -- season points --------------------------------------------------
    def test_season_points_follow_team_ranking(self):
        from src import leaderboard_render
        self._finish_two_squads()
        rows = run(leaderboard_render.final_standings_points(
            self.db_path, self.tid))
        by_pid = {r["player_discord_id"]: r for r in rows}
        # 1st = 100 -> 50 each; 2nd = 90 -> 45 each.
        for pid in ("1", "2", "3"):
            self.assertEqual(by_pid[pid]["points"], 50)
            self.assertEqual(by_pid[pid]["position"], 1)
        for pid in ("4", "5", "6"):
            self.assertEqual(by_pid[pid]["points"], 45)
            self.assertEqual(by_pid[pid]["position"], 2)


del ApiTestCase
