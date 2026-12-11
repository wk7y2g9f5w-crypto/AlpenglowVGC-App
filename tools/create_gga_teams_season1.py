"""Create the 14 GGA Teams Season 1 tournaments + 12 teams each + placeholders.

Run in the Render shell (service alpenglow-vgc). The script lives in the
repo at tools/create_gga_teams_season1.py (committed) so it can be run BY
PATH after the deploy — the Render shell drops/truncates pasted input, so
do NOT paste it. Run:

    python3 /opt/render/project/src/tools/create_gga_teams_season1.py

(A copy is also kept at ~/workspace/create_gga_teams_season1.py.)

The script:
  1. Finds the GGA Teams season (league='gga_teams'). If none exists it
     creates one named "GGA Teams Season 1" (2026-11-30 to 2027-03-04)
     and links all 14 tournaments to it. If one already exists, links to it.
  2. Creates the 14 tournaments (league='gga_teams', format='mixed',
     team_scoring='cumulative', 18 holes, 2 rounds, registration open,
     admin-managed — no self-registration) with the Teams settings
     (Cayden, from the #teams-settings screenshot):
       R1 Scramble: back tees, medium (white) pins, Pro greens, moderate wind
       R2 Singles:  middle tees, easy (red) pins, Pro greens, moderate wind
     Tournament-level tee/pin/wind = R1 values; green speed Pro.
     Each window splits R1 first 3 days, R2 last 3 days (Ozarks National
     is a 5-day window: R1 first 3 days, R2 last 2 days).
  3. Creates the 12 known teams in EACH tournament (49ers, Bears, Bills,
     Browns, Colts, Cowboys, Dolphins, Packers, Raiders, Rams, Ravens,
     Vikings) with the Week 2 GGA Team League rosters as PLACEHOLDERS
     (3 names each). When a player joins the app and verifies a Golf+
     username matching a placeholder, the placeholder is automatically
     claimed (see db.claim_placeholders).
  4. Prints a full verification listing (tournament ids, names, courses,
     dates, rounds, team + placeholder counts).

Pars are read from bot/src/golfplus_courses.py COURSE_PARS (Golf+
published pars) — NEVER hand-typed here. The script stops if any of
the 14 courses is missing from COURSE_PARS.

Idempotent: a tournament with the same name AND league='gga_teams'
already in this guild is skipped; a team with the same name in a
tournament is skipped; a placeholder already on a team is skipped
(INSERT OR IGNORE). Re-running cannot duplicate anything.
"""
import asyncio
import os
import sys

# Resolve the bot source dir: Render shell uses /opt/render/project/src/bot;
# local runs use the repo checkout. (The Render shell drops pasted input,
# so this script is committed to tools/ and run by path — see AGENTS.md.)
for _p in ("/opt/render/project/src/bot",
           os.path.expanduser("~/workspace/golf-companion-app/bot")):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from src import db  # noqa: E402
from src.golfplus_courses import COURSE_PARS  # noqa: E402

DB_PATH = os.environ.get("TEAMS_DB_PATH", "/data/tournament_bot.db")
GUILD_ID = "1552784688576466994"
CREATED_BY = "636300639814549513"  # Cayden / Alumec (admin)
SEASON_NAME = "GGA Teams Season 1"

# (tournament name, course, start, end, r1_start, r1_end, r2_start, r2_end)
# Tournament name == canonical Alpenglow course name.
TOURNAMENTS = [
    ("Ozarks National", "Ozarks National",
     "2026-11-30", "2026-12-04", "2026-11-30", "2026-12-02",
     "2026-12-03", "2026-12-04"),
    ("Cliffs", "Cliffs",
     "2026-12-05", "2026-12-10", "2026-12-05", "2026-12-07",
     "2026-12-08", "2026-12-10"),
    ("Te Arai North", "Te Arai North",
     "2026-12-12", "2026-12-17", "2026-12-12", "2026-12-14",
     "2026-12-15", "2026-12-17"),
    ("Tobacco Road", "Tobacco Road",
     "2026-12-19", "2026-12-24", "2026-12-19", "2026-12-21",
     "2026-12-22", "2026-12-24"),
    ("Alpine", "Alpine",
     "2026-12-26", "2026-12-31", "2026-12-26", "2026-12-28",
     "2026-12-29", "2026-12-31"),
    ("Fazio Canyon", "Fazio Canyon",
     "2027-01-02", "2027-01-07", "2027-01-02", "2027-01-04",
     "2027-01-05", "2027-01-07"),
    ("TPC Scottsdale", "TPC Scottsdale",
     "2027-01-09", "2027-01-14", "2027-01-09", "2027-01-11",
     "2027-01-12", "2027-01-14"),
    ("The Riviera Country Club", "The Riviera Country Club",
     "2027-01-16", "2027-01-21", "2027-01-16", "2027-01-18",
     "2027-01-19", "2027-01-21"),
    ("The Old Course at St Andrews", "The Old Course at St Andrews",
     "2027-01-23", "2027-01-28", "2027-01-23", "2027-01-25",
     "2027-01-26", "2027-01-28"),
    ("Pebble Beach Golf Links", "Pebble Beach Golf Links",
     "2027-01-30", "2027-02-04", "2027-01-30", "2027-02-01",
     "2027-02-02", "2027-02-04"),
    ("Valhalla Golf Club", "Valhalla Golf Club",
     "2027-02-06", "2027-02-11", "2027-02-06", "2027-02-08",
     "2027-02-09", "2027-02-11"),
    ("TPC Southwind", "TPC Southwind",
     "2027-02-13", "2027-02-18", "2027-02-13", "2027-02-15",
     "2027-02-16", "2027-02-18"),
    ("TPC River Highlands", "TPC River Highlands",
     "2027-02-20", "2027-02-25", "2027-02-20", "2027-02-22",
     "2027-02-23", "2027-02-25"),
    ("Bethpage Black", "Bethpage Black",
     "2027-02-27", "2027-03-04", "2027-02-27", "2027-03-01",
     "2027-03-02", "2027-03-04"),
]

# Week 2 GGA Team League rosters (3 players each, A/B/C pots, exactly 3,
# no alternates). Squabbit/Golf+ usernames. "Banana Man" (Colts) and
# "Mike Roberts" (Packers) are the correct Squabbit names — NOT the
# graphic names HwSvEnY10 / BigDawgMike. Hulk0331 is the Cowboys'
# third player (Cayden, 2026-12-11) — not Hulk31, a different account.
# Existing app players are placed as real members by
# db.add_team_placeholder instead of being left as placeholders.
TEAMS = {
    "49ers": ["Eggsiethered", "Bill Whitacre", "Fullerbigjay"],
    "Bears": ["Dislord", "Mkey44", "Tom Hiensch"],
    "Bills": ["Almost Neo", "Deetz", "Ephraim Israel"],
    "Browns": ["GoofyNr1", "therick1313", "Phenominon Skies"],
    "Colts": ["Big O NC", "Banana Man", "MayorNX"],
    "Cowboys": ["Storey", "Bdog420.2022", "Hulk0331"],
    "Dolphins": ["theTank1027", "P_Lottery", "Rappinrabai89"],
    "Packers": ["Bushido", "gazpotts1035", "Mike Roberts"],
    "Raiders": ["Alumec", "Azmonsoon", "Gtimes2"],
    "Rams": ["Baron Von Chippy", "WaterBoy", "BillyB"],
    "Ravens": ["Desparaux", "G00dkn1ght", "Ozzy"],
    "Vikings": ["Stoogetime", "Haske", "Super.Dew"],
}


async def existing_gga_teams_tournament(name: str) -> dict | None:
    """A tournament with this name in league='gga_teams' (names are NOT
    unique across leagues — Cliffs/Valhalla/Fazio Canyon already exist
    as ProTour/Accessible tournaments, so the league scope matters)."""
    rows = await db._fetchall(
        DB_PATH,
        "SELECT * FROM tournaments WHERE guild_id = ? AND name = ?"
        " AND league = 'gga_teams'",
        (GUILD_ID, name),
    )
    return rows[0] if rows else None


async def main() -> None:
    # Ensure the schema exists (idempotent — CREATE TABLE IF NOT EXISTS).
    # This also creates the new team_placeholders + teams_waitlist tables
    # on a database that predates them.
    await db.init_db(DB_PATH)

    # --- pars check: every course must be in COURSE_PARS (Golf+ pars) ---
    for (name, course, *_rest) in TOURNAMENTS:
        pars = COURSE_PARS.get(course)
        if not pars or len(pars) != 18:
            print(f"STOP: course {course!r} (tournament {name!r}) is missing"
                  " from COURSE_PARS or is not 18 holes.")
            return
    print("All 14 courses found in COURSE_PARS (Golf+ pars).")

    # --- season: reuse an existing active GGA Teams season, else create ---
    seasons = await db.list_seasons(DB_PATH, GUILD_ID, league="gga_teams")
    print("GGA Teams seasons in production DB:")
    for s in seasons:
        print(f"  id={s['id']} name={s['name']!r} status={s['status']}")
    active = [s for s in seasons if s["status"] == "active"]
    if active:
        season = active[0]
        print(f"Using existing season id={season['id']} name={season['name']!r}")
    else:
        season_id = await db.create_season(
            DB_PATH, GUILD_ID, SEASON_NAME, CREATED_BY,
            start_date="2026-11-30", end_date="2027-03-04",
            league="gga_teams",
        )
        season = {"id": season_id, "name": SEASON_NAME}
        print(f"Created season id={season_id} name={SEASON_NAME!r}")
    season_id = season["id"]

    created, skipped = [], []
    for (name, course, start, end,
         r1s, r1e, r2s, r2e) in TOURNAMENTS:
        pars = COURSE_PARS[course]
        pars_csv = ",".join(str(p) for p in pars)
        existing = await existing_gga_teams_tournament(name)
        if existing:
            tid = existing["id"]
            skipped.append((tid, name))
            print(f"SKIP tournament {name!r} already exists as id={tid}")
        else:
            tid = await db.create_tournament(
                DB_PATH, GUILD_ID, name, "mixed", 18, course, pars_csv,
                "", CREATED_BY,
                start_date=start, end_date=end,
                tee_position="back", pin_position="white",
                wind_strength="moderate", green_speed="pro",
                league="gga_teams", team_scoring="cumulative",
                rounds=[
                    {"format": "scramble",
                     "tee_position": "back", "pin_position": "white",
                     "wind_strength": "moderate",
                     "start_date": r1s, "end_date": r1e,
                     "course": course, "pars": pars_csv},
                    {"format": "strokeplay",
                     "tee_position": "middle", "pin_position": "red",
                     "wind_strength": "moderate",
                     "start_date": r2s, "end_date": r2e,
                     "course": course, "pars": pars_csv},
                ],
            )
            created.append((tid, name))
            print(f"Created tournament id={tid} {name!r} ({course},"
                  f" {start} to {end}, par {sum(pars)})")
        await db.add_tournament_to_season(DB_PATH, season_id, tid)

        # --- 12 teams + 3 placeholders each in this tournament ---
        for team_name, roster in TEAMS.items():
            team = await db.get_team_by_name(DB_PATH, tid, team_name)
            if team is None:
                team_id = await db.create_team(
                    DB_PATH, tid, team_name, CREATED_BY)
                print(f"  Created team {team_name!r} id={team_id}"
                      f" in tournament id={tid}")
            else:
                team_id = team["id"]
            for placeholder in roster:
                added = await db.add_team_placeholder(
                    DB_PATH, team_id, placeholder)
                if added:
                    print(f"    + placeholder {placeholder!r}"
                          f" on {team_name!r}")

    print(f"\nCreated {len(created)} tournaments, skipped {len(skipped)}"
          f" (already existed), in season {season_id}.")

    # --- verification listing ---
    print("\n=== VERIFICATION: GGA Teams tournaments in season"
          f" {season_id} ===")
    rows = await db._fetchall(
        DB_PATH,
        "SELECT t.id, t.name, t.course, t.pars, t.start_date, t.end_date,"
        " t.format, t.league, t.team_scoring, t.tee_position,"
        " t.pin_position, t.wind_strength, t.green_speed"
        " FROM tournaments t JOIN season_tournaments st"
        " ON st.tournament_id = t.id WHERE st.season_id = ?"
        " ORDER BY t.start_date ASC, t.id ASC",
        (season_id,),
    )
    print(f"Count: {len(rows)} (expected 14)")
    for r in rows:
        pars = [int(x) for x in (r["pars"] or "").split(",")] if r["pars"] else []
        rounds = await db._fetchall(
            DB_PATH,
            "SELECT round_number, format, tee_position, pin_position,"
            " wind_strength, start_date, end_date, pars FROM rounds"
            " WHERE tournament_id = ? ORDER BY round_number ASC",
            (r["id"],),
        )
        teams = await db.get_teams(DB_PATH, r["id"])
        n_placeholders = 0
        for tm in teams:
            n_placeholders += len(
                await db.get_team_placeholders(DB_PATH, tm["id"]))
        print(f"T id={r['id']} name={r['name']!r} course={r['course']!r}"
              f" {r['start_date']} to {r['end_date']} par={sum(pars)}"
              f" fmt={r['format']} league={r['league']}"
              f" scoring={r['team_scoring']} tee={r['tee_position']}"
              f" pin={r['pin_position']} wind={r['wind_strength']}"
              f" green={r['green_speed']} teams={len(teams)}"
              f" placeholders={n_placeholders}")
        for rd in rounds:
            rpars = ([int(x) for x in (rd["pars"] or "").split(",")]
                     if rd["pars"] else [])
            print(f"    R{rd['round_number']} {rd['format']}"
                  f" tee={rd['tee_position']} pin={rd['pin_position']}"
                  f" wind={rd['wind_strength']}"
                  f" {rd['start_date']} to {rd['end_date']}"
                  f" par={sum(rpars)}")
    print("DONE")


if __name__ == "__main__":
    asyncio.run(main())
