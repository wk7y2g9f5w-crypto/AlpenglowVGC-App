"""GGA Teams league backend (Cayden 2026-12-10): admin-managed rosters.

- Registration is automatic: only real GGA Teams roster members are
  in Teams events; manual endpoints cannot bypass eligibility.
- Teams hold roster slots by name (placeholders) until the player sets
  their Golf+ handle; the claim hook then promotes the placeholder
  into a real member + registration.
- Waitlist: any player not already on a GGA team may join; crew/admins
  list it, anyone may leave it, admins may remove anyone.
- Tee times branch on the ROUND's format: scramble rounds are shared
  team sheets (any real member may book), strokeplay rounds are
  individual cards (one per player, gated on the team's R1 card).
- unittest only; run with: python -m pytest api/tests/ -q
"""
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

from test_api import ApiTestCase, run, GUILD, main  # noqa: E402

from src import db  # noqa: E402

PARS_18 = "4,4,3,4,5,4,3,4,4,4,4,3,4,5,4,3,4,4"


class GgaTeamsApiTestCase(ApiTestCase):
    """GGA Teams admin rosters, placeholders, waitlist, tee times."""

    # -- helpers ------------------------------------------------------
    def setUp(self):
        super().setUp()
        self.tid = None
        for uid, handle in [("1", "Alpha"), ("2", "Bravo"), ("3", "Charlie"),
                            ("4", "Delta"), ("5", "Echo"), ("6", "Foxtrot"),
                            ("7", "Golf")]:
            self.with_tz(uid)
            run(db.set_golfplus_handle(self.db_path, uid, handle))

    def _ensure_gga(self):
        if self.tid is None:
            self.tid = run(
                db.create_tournament(
                    self.db_path, GUILD, "GGA Teams W1", "mixed", 18,
                    "Pebble Beach Golf Links", PARS_18, "gga", "1",
                    league="gga_teams", team_scoring="cumulative",
                    rounds=[{"format": "scramble"},
                            {"format": "strokeplay"}],
                )
            )
            for uid in ["1", "2", "3", "4", "5", "6"]:
                run(db.register_player(self.db_path, self.tid, uid))
        return self.tid

    def _admin_only(self, uid):
        async def fake(discord_id):
            return discord_id == uid
        main.fetch_admin_status = fake

    def _mk_team(self, uid, partner_uid):
        self._ensure_gga()
        r = self.client.post(f"/api/tournaments/{self.tid}/teams",
                             headers=self.h(uid),
                             json={"partner_discord_id": partner_uid})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def _add_member(self, team_id, creator_uid, member_uid):
        self._ensure_gga()
        return self.client.post(
            f"/api/tournaments/{self.tid}/teams/{team_id}/members",
            headers=self.h(creator_uid),
            json={"player_discord_id": member_uid})

    def _mk_squad(self, uid, p2, p3):
        """A 3-player squad (mixed scorecards require exactly 3)."""
        team = self._mk_team(uid, p2)
        r = self._add_member(team["id"], uid, p3)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _add_placeholder(self, team_id, name, uid="7"):
        self._ensure_gga()
        return self.client.post(
            f"/api/tournaments/{self.tid}/teams/{team_id}/placeholders",
            headers=self.h(uid), json={"placeholder_name": name})

    def _tt(self, uid, team_id=None, round_number=1, **kw):
        self._ensure_gga()
        body = {"label": "Sheet", "date": "2026-10-03", "time": "09:30",
                "max_players": 4, "round_number": round_number}
        if team_id is not None:
            body["team_id"] = team_id
        body.update(kw)
        return self.client.post(
            f"/api/tournaments/{self.tid}/tee-times",
            headers=self.h(uid), json=body)

    def _submit_r1_card(self, team_id, uid="1"):
        """Book the R1 scramble sheet and submit the shared team card."""
        r = self._tt(uid, team_id)
        self.assertEqual(r.status_code, 200, r.text)
        tt = r.json()
        run(db.start_tournament_tee_time(self.db_path, tt["id"], uid))
        r = self.client.put(
            f"/api/tee-times/{tt['id']}/scorecard", headers=self.h(uid),
            json={"team_id": team_id, "scores": [4] * 18,
                  "round_number": 1, "complete": True})
        self.assertEqual(r.status_code, 200, r.text)
        return tt

    def _get_team(self, team_id):
        r = self.client.get(f"/api/tournaments/{self.tid}/teams",
                            headers=self.h("1"))
        self.assertEqual(r.status_code, 200, r.text)
        return next(t for t in r.json()["teams"] if t["id"] == team_id)

    # -- registration -------------------------------------------------
    def test_self_register_refused_for_gga_teams(self):
        self._ensure_gga()
        r = self.client.post(f"/api/tournaments/{self.tid}/register",
                             headers=self.h("7"))
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "not_eligible")
        # A Golf+ name without ProTour placement is not ProTour either.
        r = self.client.post(f"/api/tournaments/{self.t_open}/register",
                             headers=self.h("7"))
        self.assertEqual(r.status_code, 403, r.text)

    def test_admin_register_endpoint(self):
        self._ensure_gga()
        self._admin_only("7")
        team = run(db.create_team(self.db_path, self.tid, "Raiders", "7"))
        run(db.add_team_member(self.db_path, team, "1"))
        run(db.unregister_player(self.db_path, self.tid, "1"))
        r = self.client.post(
            f"/api/tournaments/{self.tid}/register/1",
            headers=self.h("7"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"registered": True, "already": False})
        # An admin still cannot manually add a non-roster player.
        r = self.client.post(
            f"/api/tournaments/{self.tid}/register/8",
            headers=self.h("7"))
        self.assertEqual(r.status_code, 403)
        r = self.client.post(
            f"/api/tournaments/{self.tid}/register/9",
            headers=self.h("1"))
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "admin_only")
        r = self.client.post("/api/tournaments/9999/register/8",
                             headers=self.h("7"))
        self.assertEqual(r.status_code, 404)

    def test_admin_register_refused_when_closed(self):
        self._ensure_gga()
        run(db.set_tournament_status(self.db_path, self.tid, "completed"))
        self._admin_only("7")
        r = self.client.post(
            f"/api/tournaments/{self.tid}/register/8",
            headers=self.h("7"))
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "registration_closed")

    # -- placeholders -------------------------------------------------
    def test_placeholder_add_lists_as_member(self):
        team = self._mk_team("1", "2")
        self._admin_only("7")
        r = self._add_placeholder(team["id"], "GhostPlayer")
        self.assertEqual(r.status_code, 200, r.text)
        members = r.json()["members"]
        ph = [m for m in members if m.get("is_placeholder")]
        self.assertEqual(len(ph), 1)
        self.assertIsNone(ph[0]["discord_id"])
        self.assertEqual(ph[0]["display_name"], "GhostPlayer")
        self.assertEqual(ph[0]["golfplus_handle"], "GhostPlayer")
        # Real members are flagged too.
        real = [m for m in members if not m.get("is_placeholder")]
        self.assertEqual({m["discord_id"] for m in real}, {"1", "2"})

    def test_placeholder_add_admin_only(self):
        team = self._mk_team("1", "2")
        r = self._add_placeholder(team["id"], "GhostPlayer", uid="1")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "admin_only")

    def test_placeholder_add_rejects_empty_name(self):
        team = self._mk_team("1", "2")
        self._admin_only("7")
        r = self._add_placeholder(team["id"], "   ")
        self.assertEqual(r.status_code, 422)

    def test_placeholder_duplicate_rejected(self):
        # A 1-real-member team (typed partner) has room, so the
        # duplicate hits placeholder_exists rather than team_full.
        self._ensure_gga()
        r = self.client.post(f"/api/tournaments/{self.tid}/teams",
                             headers=self.h("1"),
                             json={"partner_name": "TypedGhost"})
        self.assertEqual(r.status_code, 201, r.text)
        team = r.json()
        self.assertEqual(len(team["members"]), 1)
        self._admin_only("7")
        r = self._add_placeholder(team["id"], "GhostPlayer")
        self.assertEqual(r.status_code, 200, r.text)
        r = self._add_placeholder(team["id"], "ghostplayer")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "placeholder_exists")

    def test_placeholder_rejects_real_member_handle(self):
        team = self._mk_team("1", "2")
        self._admin_only("7")
        # Alpha is player 1's Golf+ handle.
        r = self._add_placeholder(team["id"], "alpha")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "already_on_team")

    def test_placeholder_for_existing_player_places_real_member(self):
        team = self._mk_team("1", "2")
        self._admin_only("7")
        # Charlie is player 3's existing Golf+ handle.
        r = self._add_placeholder(team["id"], "charlie")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            [m for m in r.json()["members"] if m.get("is_placeholder")], [])
        self.assertEqual(
            {m["discord_id"] for m in r.json()["members"]},
            {"1", "2", "3"})

    def test_placeholder_team_full_counts_placeholders(self):
        team = self._mk_squad("1", "2", "3")  # 3 real members = full
        self._admin_only("7")
        r = self._add_placeholder(team["id"], "GhostPlayer")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "team_full")
        # A 2-player team has one slot left: one placeholder fills it,
        # and a real add then hits the same cap.
        team2 = self._mk_team("4", "5")
        r = self._add_placeholder(team2["id"], "GhostPlayer")
        self.assertEqual(r.status_code, 200, r.text)
        r = self._add_member(team2["id"], "4", "6")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "team_full")

    def test_placeholder_remove(self):
        team = self._mk_team("1", "2")
        self._admin_only("7")
        r = self._add_placeholder(team["id"], "GhostPlayer")
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.delete(
            f"/api/tournaments/{self.tid}/teams/{team['id']}"
            f"/placeholders/GhostPlayer",
            headers=self.h("7"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            [m for m in r.json()["members"] if m.get("is_placeholder")], [])
        # Removing again -> 404.
        r = self.client.delete(
            f"/api/tournaments/{self.tid}/teams/{team['id']}"
            f"/placeholders/GhostPlayer",
            headers=self.h("7"))
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["code"], "placeholder_not_found")

    def test_placeholder_remove_admin_only(self):
        team = self._mk_team("1", "2")
        self._admin_only("7")
        self._add_placeholder(team["id"], "GhostPlayer")
        r = self.client.delete(
            f"/api/tournaments/{self.tid}/teams/{team['id']}"
            f"/placeholders/GhostPlayer",
            headers=self.h("1"))
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "admin_only")

    def test_placeholder_blocked_after_cards_submitted(self):
        # A 2-player team: hold a slot, release it, add the 3rd member,
        # submit the R1 card — the roster is frozen from then on.
        team2 = self._mk_team("4", "5")
        self._admin_only("7")
        r = self._add_placeholder(team2["id"], "GhostPlayer")
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.delete(
            f"/api/tournaments/{self.tid}/teams/{team2['id']}"
            f"/placeholders/GhostPlayer",
            headers=self.h("7"))
        self.assertEqual(r.status_code, 200, r.text)
        r = self._add_member(team2["id"], "4", "6")
        self.assertEqual(r.status_code, 200, r.text)
        self._submit_r1_card(team2["id"], uid="4")
        # Adding a placeholder is refused once cards exist.
        r = self._add_placeholder(team2["id"], "LateGhost")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "team_has_cards")
        # Removing a placeholder that was never added is still a 404.
        r = self.client.delete(
            f"/api/tournaments/{self.tid}/teams/{team2['id']}"
            f"/placeholders/LateGhost",
            headers=self.h("7"))
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["code"], "placeholder_not_found")

    # -- member removal ------------------------------------------------
    def test_remove_member(self):
        team = self._mk_squad("1", "2", "3")
        r = self.client.delete(
            f"/api/tournaments/{self.tid}/teams/{team['id']}/members/3",
            headers=self.h("1"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            {m["discord_id"] for m in r.json()["members"]}, {"1", "2"})

    def test_remove_member_requires_creator_or_admin(self):
        team = self._mk_squad("1", "2", "3")
        r = self.client.delete(
            f"/api/tournaments/{self.tid}/teams/{team['id']}/members/3",
            headers=self.h("4"))
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "not_team_creator")
        # Admin may remove.
        self._admin_only("7")
        r = self.client.delete(
            f"/api/tournaments/{self.tid}/teams/{team['id']}/members/3",
            headers=self.h("7"))
        self.assertEqual(r.status_code, 200, r.text)

    def test_remove_member_missing_404(self):
        team = self._mk_squad("1", "2", "3")
        r = self.client.delete(
            f"/api/tournaments/{self.tid}/teams/{team['id']}/members/9",
            headers=self.h("1"))
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["code"], "member_not_found")

    def test_remove_member_blocked_after_cards_submitted(self):
        team = self._mk_squad("1", "2", "3")
        self._submit_r1_card(team["id"])
        r = self.client.delete(
            f"/api/tournaments/{self.tid}/teams/{team['id']}/members/3",
            headers=self.h("1"))
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "team_has_cards")

    # -- claim hook ----------------------------------------------------
    def test_claim_hook_via_profile_update(self):
        team = self._mk_team("1", "2")
        self._admin_only("7")
        r = self._add_placeholder(team["id"], "NewPlayer")
        self.assertEqual(r.status_code, 200, r.text)
        # A new player sets the matching Golf+ handle in their profile.
        self.with_tz("9")
        r = self.client.patch("/api/players/me", headers=self.h("9"),
                              json={"golfplus_handle": "newplayer"})
        self.assertEqual(r.status_code, 200, r.text)
        # The placeholder became a real member; the player is registered.
        got = self._get_team(team["id"])
        real = [m for m in got["members"] if not m.get("is_placeholder")]
        self.assertEqual({m["discord_id"] for m in real}, {"1", "2", "9"})
        self.assertEqual(
            [m for m in got["members"] if m.get("is_placeholder")], [])
        self.assertTrue(run(db.is_registered(self.db_path, self.tid, "9")))

    def test_claim_hook_ignores_non_matching_handle(self):
        team = self._mk_team("1", "2")
        self._admin_only("7")
        r = self._add_placeholder(team["id"], "NewPlayer")
        self.assertEqual(r.status_code, 200, r.text)
        self.with_tz("9")
        r = self.client.patch("/api/players/me", headers=self.h("9"),
                              json={"golfplus_handle": "SomeoneElse"})
        self.assertEqual(r.status_code, 200, r.text)
        got = self._get_team(team["id"])
        self.assertEqual(
            len([m for m in got["members"] if m.get("is_placeholder")]), 1)
        self.assertFalse(run(db.is_registered(self.db_path, self.tid, "9")))

    # -- waitlist -------------------------------------------------------
    def test_waitlist_join_list_remove(self):
        # Player 8 is not on any team: joins fine.
        self.with_tz("8")
        r = self.client.post("/api/teams/waitlist", headers=self.h("8"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["discord_id"], "8")
        self.assertTrue(r.json()["created_at"])
        # Duplicate join -> 409.
        r = self.client.post("/api/teams/waitlist", headers=self.h("8"))
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "already_waitlisted")
        # Crew can list it; regular players cannot.
        self._crew(True)
        r = self.client.get("/api/teams/waitlist", headers=self.h("7"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(r.json()["entries"]), 1)
        self.assertEqual(r.json()["entries"][0]["discord_id"], "8")
        self._crew(False)
        self._admin(False)
        r = self.client.get("/api/teams/waitlist", headers=self.h("8"))
        self.assertEqual(r.status_code, 403)
        # Leave it, then re-join works.
        r = self.client.delete("/api/teams/waitlist/me", headers=self.h("8"))
        self.assertEqual(r.json(), {"removed": True})
        r = self.client.delete("/api/teams/waitlist/me", headers=self.h("8"))
        self.assertEqual(r.json(), {"removed": False})
        r = self.client.post("/api/teams/waitlist", headers=self.h("8"))
        self.assertEqual(r.status_code, 200, r.text)

    def test_waitlist_already_on_team_409(self):
        self._mk_team("1", "2")
        r = self.client.post("/api/teams/waitlist", headers=self.h("1"))
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "already_on_team")

    def test_waitlist_admin_remove(self):
        self.with_tz("8")
        r = self.client.post("/api/teams/waitlist", headers=self.h("8"))
        self.assertEqual(r.status_code, 200, r.text)
        # Non-admin can't remove someone else.
        r = self.client.delete("/api/teams/waitlist/8", headers=self.h("1"))
        self.assertEqual(r.status_code, 403)
        self._admin_only("7")
        r = self.client.delete("/api/teams/waitlist/8", headers=self.h("7"))
        self.assertEqual(r.json(), {"removed": True})
        r = self.client.delete("/api/teams/waitlist/8", headers=self.h("7"))
        self.assertEqual(r.json(), {"removed": False})

    def test_waitlist_join_uses_current_handle(self):
        self.with_tz("8")
        run(db.set_golfplus_handle(self.db_path, "8", "WaitHandle"))
        r = self.client.post("/api/teams/waitlist", headers=self.h("8"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["golfplus_handle"], "WaitHandle")
        self._crew(True)
        r = self.client.get("/api/teams/waitlist", headers=self.h("7"))
        self.assertEqual(
            r.json()["entries"][0]["golfplus_handle"], "WaitHandle")

    # -- tee times ------------------------------------------------------
    def test_scramble_tee_time_member_can_create(self):
        team = self._mk_squad("1", "2", "3")
        # Any real member may book the team's scramble sheet — not
        # just the creator (unlike alt-shot).
        r = self._tt("2", team["id"])
        self.assertEqual(r.status_code, 200, r.text)
        players = r.json()["players"]
        self.assertEqual([p["discord_id"] for p in players], ["2"])

    def test_scramble_tee_time_requires_team(self):
        self._mk_squad("1", "2", "3")
        r = self._tt("1", None)
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["code"], "team_required")

    def test_scramble_tee_time_non_member_403(self):
        team = self._mk_squad("1", "2", "3")
        # Outsider (no team at all) cannot book the scramble sheet.
        self.with_tz("8")
        r = self._tt("8", team["id"])
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "not_team_member")
        # A member of a DIFFERENT team cannot book this team's sheet.
        self._mk_squad("4", "5", "6")
        r = self._tt("4", team["id"])
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "not_team_member")

    def test_scramble_tee_time_admin_books_for_team(self):
        team = self._mk_squad("1", "2", "3")
        self._admin_only("7")
        r = self._tt("7", team["id"])
        self.assertEqual(r.status_code, 200, r.text)
        # The admin doesn't rep it — the team's creator does.
        players = r.json()["players"]
        self.assertEqual([p["discord_id"] for p in players], ["1"])

    def test_singles_tee_time_member_can_create(self):
        team = self._mk_squad("1", "2", "3")
        self._submit_r1_card(team["id"])
        # No team_id needed (and ignored when provided).
        r = self._tt("2", team_id=team["id"], round_number=2)
        self.assertEqual(r.status_code, 200, r.text)
        players = r.json()["players"]
        self.assertEqual([p["discord_id"] for p in players], ["2"])

    def test_singles_tee_time_non_member_403(self):
        team = self._mk_squad("1", "2", "3")
        self._submit_r1_card(team["id"])
        self.with_tz("8")
        r = self._tt("8", None, round_number=2)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "not_team_member")

    def test_singles_play_in_order_uses_team_r1_card(self):
        team = self._mk_squad("1", "2", "3")
        # R2 singles before the team's R1 scramble card -> 403.
        r = self._tt("1", None, round_number=2)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "previous_round_incomplete")
        # After the R1 team card, the same member books R2.
        self._submit_r1_card(team["id"])
        r = self._tt("1", None, round_number=2)
        self.assertEqual(r.status_code, 200, r.text)

    def test_singles_tee_time_one_per_player_per_round(self):
        team = self._mk_squad("1", "2", "3")
        self._submit_r1_card(team["id"])
        r = self._tt("1", None, round_number=2)
        self.assertEqual(r.status_code, 200, r.text)
        r = self._tt("1", None, round_number=2,
                     label="Second", time="10:30")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "round_conflict")

    def _four_teams_with_r1_cards(self):
        """Players 1-5 each on a different team, R1 cards submitted."""
        self._ensure_gga()
        teams = {}
        for uid in ("1", "2", "3", "4", "5"):
            team_id = run(db.create_team(
                self.db_path, self.tid, f"Team {uid}", uid))
            run(db.add_team_member(self.db_path, team_id, uid))
            run(db._execute(
                self.db_path,
                "INSERT INTO scorecards (tournament_id, round_number, team_id,"
                " holes_json, total, status, submitted_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (self.tid, 1, team_id, "[4]", 4, "verified",
                 db.utcnow_iso())))
            teams[uid] = team_id
        return teams

    def test_singles_always_four_mixed_teams_and_fifth_refused(self):
        self._four_teams_with_r1_cards()
        r = self._tt("1", None, round_number=2, max_players=1)
        self.assertEqual(r.status_code, 200, r.text)
        tt = r.json()
        self.assertEqual(tt["max_players"], 4)
        # Direct joins from three other teams; no same-team restriction.
        for uid in ("2", "3"):
            r = self.client.post(f"/api/tee-times/{tt['id']}/join",
                                 headers=self.h(uid))
            self.assertEqual(r.status_code, 200, r.text)
        # Fourth player, also another team, through request/approve.
        r = self.client.post(f"/api/tee-times/{tt['id']}/request",
                             headers=self.h("4"))
        self.assertEqual(r.status_code, 200, r.text)
        req = run(db.get_pending_request(self.db_path, tt["id"], "4"))
        r = self.client.post(
            f"/api/tee-times/{tt['id']}/requests/{req['id']}/approve",
            headers=self.h("1"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["status"], "accepted")
        self.assertEqual(
            {p["discord_id"] for p in run(
                db.get_tee_time_players(self.db_path, tt["id"]))},
            {"1", "2", "3", "4"})
        r = self.client.post(f"/api/tee-times/{tt['id']}/join",
                             headers=self.h("5"))
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "tee_time_full")
        # Unrostered/waitlist player remains ineligible.
        r = self.client.post(f"/api/tee-times/{tt['id']}/join",
                             headers=self.h("8"))
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "not_team_member")
        # 2+ actual players cover the witness rule.
        r = self.client.post(f"/api/tee-times/{tt['id']}/start",
                             headers=self.h("1"))
        self.assertEqual(r.status_code, 200, r.text)

    def test_scramble_one_team_direct_request_and_admin_refused(self):
        team = self._mk_squad("1", "2", "3")
        other = self._mk_squad("4", "5", "6")
        r = self._tt("1", team["id"], max_players=4)
        self.assertEqual(r.status_code, 200, r.text)
        tt = r.json()
        self.assertEqual(tt["max_players"], 1)
        for uid, path, body in (
                ("4", "join", {"team_id": other["id"]}),
                ("4", "request", {"team_id": other["id"]}),
                ("2", "join", {"team_id": team["id"]})):
            r = self.client.post(f"/api/tee-times/{tt['id']}/{path}",
                                 headers=self.h(uid), json=body)
            self.assertEqual(r.status_code, 409, r.text)
            self.assertEqual(r.json()["code"], "one_team_only")
        self._admin_only("7")
        r = self.client.post(f"/api/tee-times/{tt['id']}/join",
                             headers=self.h("7"),
                             json={"team_id": other["id"]})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "one_team_only")

    def test_scramble_teammates_cover_start_and_submit(self):
        team = self._mk_squad("1", "2", "3")
        r = self._tt("1", team["id"])
        self.assertEqual(r.status_code, 200, r.text)
        tt = r.json()
        self.assertEqual(len(tt["players"]), 1)  # one rep row, 3 players
        self.assertEqual(tt["witnesses"], [])
        # Viewer is for genuinely solo sheets only.
        self._crew(True)
        r = self.client.post(
            f"/api/tee-times/{tt['id']}/witnesses/viewer",
            headers=self.h("7"))
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "viewer_solo_only")
        self._crew(False)
        r = self.client.post(f"/api/tee-times/{tt['id']}/start",
                             headers=self.h("1"))
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.put(
            f"/api/tee-times/{tt['id']}/scorecard", headers=self.h("1"),
            json={"team_id": team["id"], "scores": [4] * 18,
                  "round_number": 1, "complete": True})
        self.assertEqual(r.status_code, 200, r.text)
        card = r.json()["card"]
        self.assertEqual(card["status"], "verified")
        self.assertFalse(card["awaiting_witness"])

    def test_singles_solo_still_needs_witness(self):
        team = self._mk_squad("1", "2", "3")
        self._submit_r1_card(team["id"])
        r = self._tt("1", None, round_number=2)
        self.assertEqual(r.status_code, 200, r.text)
        tt = r.json()
        r = self.client.post(f"/api/tee-times/{tt['id']}/start",
                             headers=self.h("1"))
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"], "witness_required")
        r = self.client.post(f"/api/tee-times/{tt['id']}/witness",
                             headers=self.h("7"))
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.post(f"/api/tee-times/{tt['id']}/start",
                             headers=self.h("1"))
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.put(
            f"/api/tee-times/{tt['id']}/scorecard", headers=self.h("1"),
            json={"player_discord_id": "1", "scores": [4] * 18,
                  "round_number": 2, "complete": True})
        self.assertEqual(r.status_code, 200, r.text)
        card = r.json()["card"]
        self.assertEqual(card["status"], "pending")
        self.assertTrue(card["awaiting_witness"])

    # -- admin season roster management --------------------------------
    def _season_teams(self, count=3, missing_last=False):
        season_id = run(db.create_season(
            self.db_path, GUILD, "GGA Teams Season 1", "7",
            league="gga_teams"))
        events = []
        for i in range(count):
            tid = run(db.create_tournament(
                self.db_path, GUILD, f"Teams {i + 1}", "mixed", 18,
                "Pebble Beach Golf Links", PARS_18, "gga", "7",
                league="gga_teams", team_scoring="cumulative",
                rounds=[{"format": "scramble"}, {"format": "strokeplay"}]))
            run(db.add_tournament_to_season(self.db_path, season_id, tid))
            raiders = cowboys = None
            if not (missing_last and i == count - 1):
                raiders = run(db.create_team(
                    self.db_path, tid, "Raiders", "7"))
                run(db.add_team_member(self.db_path, raiders, "1"))
            cowboys = run(db.create_team(self.db_path, tid, "Cowboys", "7"))
            run(db.add_team_member(self.db_path, cowboys, "2"))
            events.append((tid, raiders, cowboys))
        return season_id, events

    def _roster_change(self, tid, team_id, body, uid="7"):
        return self.client.post(
            f"/api/tournaments/{tid}/teams/{team_id}/roster-admin",
            headers=self.h(uid), json=body)

    def test_admin_roster_changes_apply_to_remaining_season_only(self):
        self._admin_only("7")
        _, events = self._season_teams(count=5)
        # Two played, three remaining. Opening Manage roster from a
        # completed card still edits only the remainder.
        for done_tid, _, _ in events[:2]:
            run(db.set_tournament_status(
                self.db_path, done_tid, "completed"))
            run(db.register_player(self.db_path, done_tid, "1"))
        tid, raiders, cowboys = events[0]
        current_tid, current_raiders, _ = events[2]
        # Another season's Raiders must never be touched.
        other_season = run(db.create_season(
            self.db_path, GUILD, "Later", "7", league="gga_teams"))
        other_tid = run(db.create_tournament(
            self.db_path, GUILD, "Later Teams", "mixed", 18,
            "Pebble Beach Golf Links", PARS_18, "gga", "7",
            league="gga_teams", team_scoring="cumulative",
            rounds=[{"format": "scramble"}, {"format": "strokeplay"}]))
        run(db.add_tournament_to_season(
            self.db_path, other_season, other_tid))
        other_team = run(db.create_team(
            self.db_path, other_tid, "Raiders", "7"))
        run(db._execute(
            self.db_path,
            "INSERT INTO team_placeholders"
            " (team_id, placeholder_name, created_at) VALUES (?,?,?)",
            (other_team, "Ghost", db.utcnow_iso())))
        # A submitted card stays with the team through every correction.
        run(db._execute(
            self.db_path,
            "INSERT INTO scorecards (tournament_id, round_number, team_id,"
            " holes_json, total, status, submitted_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (current_tid, 1, current_raiders, "[4]", 4, "verified",
             db.utcnow_iso())))
        run(db.add_to_teams_waitlist(self.db_path, GUILD, "3", "Charlie"))

        r = self.client.get(
            f"/api/tournaments/{tid}/teams/{raiders}/roster-admin",
            headers=self.h("7"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["scope"]["tournament_count"], 3)
        self.assertEqual(r.json()["scope"]["submitted_cards"], 1)
        self.assertIn("3", {p["discord_id"] for p in r.json()["players"]})
        self.assertEqual(self._roster_change(
            tid, raiders, {"action": "add_player", "discord_id": "3"},
            uid="1").status_code, 403)

        # Any app player, auto-registered everywhere and off the waitlist.
        r = self._roster_change(
            tid, raiders, {"action": "add_player", "discord_id": "3"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(r.json()["result"]["changed_tournament_ids"]), 3)
        self.assertFalse(run(db.is_on_teams_waitlist(
            self.db_path, GUILD, "3")))
        for event_tid, event_raiders, _ in events[2:]:
            self.assertTrue(run(db.is_registered(
                self.db_path, event_tid, "3")))
            self.assertTrue(run(db.is_real_team_member(
                self.db_path, event_tid, "3")))
        for event_tid, event_raiders, _ in events[:2]:
            self.assertFalse(run(db.is_real_team_member(
                self.db_path, event_tid, "3")))
            self.assertFalse(run(db.is_registered(
                self.db_path, event_tid, "3")))

        r = self._roster_change(tid, raiders, {
            "action": "add_placeholder", "placeholder_name": "Ghost"})
        self.assertEqual(r.status_code, 200, r.text)
        # Exactly 3 slots.
        r = self._roster_change(
            tid, raiders, {"action": "add_player", "discord_id": "5"})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "team_full")
        r = self._roster_change(tid, raiders, {
            "action": "rename_placeholder", "placeholder_name": "Ghost",
            "new_placeholder_name": "Specter"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self._roster_change(tid, raiders, {
            "action": "replace_placeholder",
            "placeholder_name": "Specter", "discord_id": "4"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self._roster_change(tid, raiders, {
            "action": "move_player", "discord_id": "4",
            "destination_team_id": cowboys})
        self.assertEqual(r.status_code, 200, r.text)
        for event_tid, event_raiders, event_cowboys in events[2:]:
            self.assertNotIn("4", {m["discord_id"] for m in run(
                db.get_team_members(self.db_path, event_raiders))})
            self.assertIn("4", {m["discord_id"] for m in run(
                db.get_team_members(self.db_path, event_cowboys))})
        # One team per player in the season.
        r = self._roster_change(
            tid, raiders, {"action": "add_player", "discord_id": "4"})
        self.assertEqual(r.json()["code"], "player_on_other_team")

        r = self._roster_change(
            tid, raiders, {"action": "remove_player", "discord_id": "3"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self._roster_change(tid, raiders, {
            "action": "add_placeholder", "placeholder_name": "Late"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self._roster_change(tid, raiders, {
            "action": "remove_placeholder", "placeholder_name": "Late"})
        self.assertEqual(r.status_code, 200, r.text)
        for event_tid, event_raiders, _ in events[2:]:
            self.assertEqual(
                {m["discord_id"] for m in run(db.get_team_members(
                    self.db_path, event_raiders))}, {"1"})
            self.assertEqual(run(db.get_team_placeholders(
                self.db_path, event_raiders)), [])
            # Remove syncs registration; rostered Cowboys stay in.
            self.assertFalse(run(db.is_registered(
                self.db_path, event_tid, "3")))
            self.assertTrue(run(db.is_registered(
                self.db_path, event_tid, "4")))
        for event_tid, event_raiders, event_cowboys in events[:2]:
            self.assertEqual(
                {m["discord_id"] for m in run(db.get_team_members(
                    self.db_path, event_raiders))}, {"1"})
            self.assertEqual(
                {m["discord_id"] for m in run(db.get_team_members(
                    self.db_path, event_cowboys))}, {"2"})
            self.assertTrue(run(db.is_registered(
                self.db_path, event_tid, "1")))
        self.assertTrue(run(db.team_has_submitted_cards(
            self.db_path, current_raiders)))
        self.assertEqual(
            [p["placeholder_name"] for p in run(db.get_team_placeholders(
                self.db_path, other_team))], ["Ghost"])

    def test_admin_roster_missing_team_and_no_season_are_safe(self):
        self._admin_only("7")
        _, events = self._season_teams(missing_last=True)
        tid, raiders, _ = events[0]
        r = self.client.get(
            f"/api/tournaments/{tid}/teams/{raiders}/roster-admin",
            headers=self.h("7"))
        self.assertEqual(
            r.json()["scope"]["missing_tournament_ids"], [events[-1][0]])
        r = self._roster_change(tid, raiders, {
            "action": "add_placeholder", "placeholder_name": "Ghost"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(r.json()["result"]["changed_tournament_ids"]), 2)

        solo_tid = run(db.create_tournament(
            self.db_path, GUILD, "Solo Teams", "mixed", 18,
            "Pebble Beach Golf Links", PARS_18, "gga", "7",
            league="gga_teams", team_scoring="cumulative",
            rounds=[{"format": "scramble"}, {"format": "strokeplay"}]))
        solo_team = run(db.create_team(
            self.db_path, solo_tid, "Raiders", "7"))
        r = self._roster_change(
            solo_tid, solo_team,
            {"action": "add_player", "discord_id": "5"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(r.json()["result"]["season_id"])
        self.assertEqual(r.json()["result"]["tournament_count"], 1)


del ApiTestCase
