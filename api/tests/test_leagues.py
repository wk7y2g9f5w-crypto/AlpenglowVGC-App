"""Leagues (Cayden 2026-12-01): ProTour / GGAccessible / GGA Teams.

Tournaments and seasons each carry a league (protour, ggaccessible,
gga_teams), picked at creation. A tournament only counts toward a
season in its own league — creation and every move path enforce it.
League is editable afterwards wherever the tournament/season can
already be edited; moving a tournament to another league unlinks it
from seasons in its old league (its points there are removed), while
moving a season is refused while it still has tournaments in another
league.
"""
from test_api import ApiTestCase, run, GUILD, main  # noqa: F401

from src import db


class LeagueApiTestCase(ApiTestCase):
    def _season(self, name, league="protour"):
        return run(db.create_season(self.db_path, GUILD, name, "123",
                                    league=league))

    def _create_tournament(self, **over):
        self._crew(True)
        return self.client.post(
            "/api/tournaments", headers=self.h("123"),
            json=self._create_body(**over))

    def _create_season(self, **over):
        self._admin(True)
        body = {"name": "League Season", "league": "protour"}
        body.update(over)
        return self.client.post(
            "/api/seasons", headers=self.h("1"), json=body)

    # -- league required + validated on create ------------------------

    def test_create_tournament_league_required(self):
        self._crew(True)
        body = self._create_body()
        del body["league"]
        r = self.client.post("/api/tournaments", headers=self.h("123"),
                             json=body)
        self.assertEqual(r.status_code, 422, r.text)

    def test_create_tournament_league_invalid(self):
        r = self._create_tournament(league="nfl")
        self.assertEqual(r.status_code, 422, r.text)

    def test_create_tournament_league_accepted(self):
        r = self._create_tournament(league="gga_teams")
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["league"], "gga_teams")
        row = run(db.get_tournament(self.db_path, r.json()["id"]))
        self.assertEqual(row["league"], "gga_teams")

    def test_create_season_league_required(self):
        self._admin(True)
        r = self.client.post("/api/seasons", headers=self.h("1"),
                             json={"name": "No League"})
        self.assertEqual(r.status_code, 422, r.text)

    def test_create_season_league_invalid(self):
        r = self._create_season(league="nfl")
        self.assertEqual(r.status_code, 422, r.text)

    def test_create_season_league_accepted(self):
        r = self._create_season(name="Teams 2027", league="gga_teams")
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["league"], "gga_teams")
        row = run(db.get_season(self.db_path, r.json()["id"]))
        self.assertEqual(row["league"], "gga_teams")

    # -- list filters --------------------------------------------------

    def test_list_tournaments_league_filter(self):
        teams = self._create_tournament(league="gga_teams").json()
        r = self.client.get("/api/tournaments?league=gga_teams",
                            headers=self.h("123"))
        self.assertEqual(r.status_code, 200, r.text)
        ids = [t["id"] for t in r.json()]
        self.assertEqual(ids, [teams["id"]])
        r = self.client.get("/api/tournaments?league=protour",
                            headers=self.h("123"))
        ids = [t["id"] for t in r.json()]
        self.assertIn(self.t_open, ids)
        self.assertNotIn(teams["id"], ids)

    def test_list_tournaments_league_filter_invalid(self):
        r = self.client.get("/api/tournaments?league=nfl",
                            headers=self.h("123"))
        self.assertEqual(r.status_code, 422, r.text)

    def test_list_seasons_league_filter(self):
        a = self._season("Pro Season", "protour")
        b = self._season("Teams Season", "gga_teams")
        r = self.client.get("/api/seasons?league=gga_teams",
                            headers=self.h("123"))
        self.assertEqual(r.status_code, 200, r.text)
        ids = [s["id"] for s in r.json()["seasons"]]
        self.assertEqual(ids, [b])
        r = self.client.get("/api/seasons?league=protour",
                            headers=self.h("123"))
        ids = [s["id"] for s in r.json()["seasons"]]
        self.assertIn(a, ids)
        self.assertNotIn(b, ids)

    # -- same-league season assignment ---------------------------------

    def test_create_cross_league_season_422(self):
        sid = self._season("Teams Season", "gga_teams")
        r = self._create_tournament(league="protour", season_id=sid)
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"], "season_wrong_league")

    def test_create_same_league_season_ok(self):
        sid = self._season("Teams Season", "gga_teams")
        r = self._create_tournament(league="gga_teams", season_id=sid)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual([s["id"] for s in r.json()["seasons"]], [sid])

    def test_move_season_cross_league_422(self):
        sid = self._season("Teams Season", "gga_teams")
        tid = self._create_tournament(league="protour").json()["id"]
        self._crew(True)
        r = self.client.put(f"/api/tournaments/{tid}/season",
                            headers=self.h("123"),
                            json={"season_id": sid})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"], "season_wrong_league")

    def test_move_season_same_league_ok(self):
        sid = self._season("Teams Season", "gga_teams")
        tid = self._create_tournament(league="gga_teams").json()["id"]
        self._crew(True)
        r = self.client.put(f"/api/tournaments/{tid}/season",
                            headers=self.h("123"),
                            json={"season_id": sid})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["season"]["id"], sid)
        self.assertEqual(r.json()["season"]["league"], "gga_teams")

    # -- league edit paths ---------------------------------------------

    def test_edit_tournament_league(self):
        tid = self._create_tournament(league="protour").json()["id"]
        self._crew(True)
        r = self.client.patch(f"/api/tournaments/{tid}",
                              headers=self.h("123"),
                              json={"league": "ggaccessible"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["league"], "ggaccessible")

    def test_edit_tournament_league_invalid(self):
        tid = self._create_tournament(league="protour").json()["id"]
        self._crew(True)
        r = self.client.patch(f"/api/tournaments/{tid}",
                              headers=self.h("123"),
                              json={"league": "nfl"})
        self.assertEqual(r.status_code, 422, r.text)

    def test_edit_tournament_league_unlinks_other_league_season(self):
        sid = self._season("Pro Season", "protour")
        tid = self._create_tournament(league="protour",
                                      season_id=sid).json()["id"]
        self.assertEqual(
            [s["id"] for s in run(db.get_seasons_for_tournament(
                self.db_path, tid, status=None))], [sid])
        self._crew(True)
        r = self.client.patch(f"/api/tournaments/{tid}",
                              headers=self.h("123"),
                              json={"league": "gga_teams"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["seasons"], [])
        self.assertEqual(
            run(db.get_seasons_for_tournament(self.db_path, tid,
                                              status=None)), [])

    def test_edit_season_league_blocked_by_linked_tournament(self):
        sid = self._season("Pro Season", "protour")
        self._create_tournament(league="protour", season_id=sid)
        self._admin(True)
        r = self.client.patch(f"/api/seasons/{sid}", headers=self.h("1"),
                              json={"league": "gga_teams"})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"], "league_season_mismatch")

    def test_edit_season_league_ok_when_empty(self):
        sid = self._season("Pro Season", "protour")
        self._admin(True)
        r = self.client.patch(f"/api/seasons/{sid}", headers=self.h("1"),
                              json={"league": "gga_teams"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["league"], "gga_teams")

    def test_edit_season_league_ok_after_tournament_moves(self):
        sid = self._season("Pro Season", "protour")
        tid = self._create_tournament(league="protour",
                                      season_id=sid).json()["id"]
        # Moving the tournament unlinks it, so the season is free to move.
        self._crew(True)
        r = self.client.patch(f"/api/tournaments/{tid}",
                              headers=self.h("123"),
                              json={"league": "gga_teams"})
        self.assertEqual(r.status_code, 200, r.text)
        self._admin(True)
        r = self.client.patch(f"/api/seasons/{sid}", headers=self.h("1"),
                              json={"league": "gga_teams"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["league"], "gga_teams")


# Prevent pytest from re-collecting the whole inherited ApiTestCase suite
# under this module (see AGENTS.md).
del ApiTestCase
