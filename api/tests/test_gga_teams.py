"""GGA Teams league backend (Cayden 2026-12-10): admin-managed rosters.

- Self-registration is refused for gga_teams tournaments (403
  teams_admin_only); admins register players via the admin endpoint.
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
        self.assertEqual(r.json()["code"], "teams_admin_only")
        # The same player CAN self-register for a ProTour tournament.
        r = self.client.post(f"/api/tournaments/{self.t_open}/register",
                             headers=self.h("7"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["registered"])

    def test_admin_register_endpoint(self):
        self._ensure_gga()
        self._admin_only("7")
        r = self.client.post(
            f"/api/tournaments/{self.tid}/register/8",
            headers=self.h("7"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"registered": True, "already": False})
        r = self.client.post(
            f"/api/tournaments/{self.tid}/register/8",
            headers=self.h("7"))
        self.assertEqual(r.json(), {"registered": True, "already": True})
        # Non-admins can't register others.
        r = self.client.post(
            f"/api/tournaments/{self.tid}/register/9",
            headers=self.h("1"))
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "admin_only")
        # Missing tournament -> 404.
        r = self.client.post("/api/tournaments/9999/register/8",
                             headers=self.h("7"))
        self.assertEqual(r.status_code, 404)

    def test_admin_register_refused_when_closed(self):
        self._ensure_gga()
        run(db.set_tournament_status(self.db_path, self.tid, "in_progress"))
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

    def test_join_singles_tee_time_blocked(self):
        team = self._mk_squad("1", "2", "3")
        self._submit_r1_card(team["id"])
        r = self._tt("1", None, round_number=2)
        self.assertEqual(r.status_code, 200, r.text)
        tt = r.json()
        # Another player (even a teammate) cannot join an individual card.
        r = self.client.post(f"/api/tee-times/{tt['id']}/join",
                             headers=self.h("2"))
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "singles_tee_time")
        # An outsider is blocked the same way.
        r = self.client.post(f"/api/tee-times/{tt['id']}/join",
                             headers=self.h("8"))
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "singles_tee_time")

    def test_join_scramble_tee_time_blocks_non_members(self):
        team = self._mk_squad("1", "2", "3")
        r = self._tt("1", team["id"])
        self.assertEqual(r.status_code, 200, r.text)
        tt = r.json()
        # A non-member cannot join the scramble sheet at all.
        r = self.client.post(f"/api/tee-times/{tt['id']}/join",
                             headers=self.h("4"),
                             json={"team_id": team["id"]})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "not_on_team")


del ApiTestCase
