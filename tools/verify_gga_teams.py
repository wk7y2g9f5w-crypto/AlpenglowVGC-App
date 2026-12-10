"""Read-only verification of the GGA Teams Season 1 tournaments in production.

Run in the Render shell (service alpenglow-vgc) BY PATH after deploy:
    python3 /opt/render/project/src/tools/verify_gga_teams.py

The Render shell drops/truncates pasted input and its screen reads can
garble names, so this script prints a compact, unambiguous result: the
full row list AND a single-number checksum (how many of the 14 expected
tournament names are present, and the total gga_teams count). If the
checksum is 14/14, the data is correct even if a name renders oddly.
Read-only: it never writes to the database.
"""
import sqlite3

DB_PATH = "/data/tournament_bot.db"

EXPECTED = [
    "Ozarks National", "Cliffs", "Te Arai North", "Tobacco Road",
    "Alpine", "Fazio Canyon", "TPC Scottsdale",
    "The Riviera Country Club", "The Old Course at St Andrews",
    "Pebble Beach Golf Links", "Valhalla Golf Club", "TPC Southwind",
    "TPC River Highlands", "Bethpage Black",
]

con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
rows = con.execute(
    "SELECT id, name, course, start_date, end_date "
    "FROM tournaments WHERE league='gga_teams' ORDER BY id"
).fetchall()
print("=== gga_teams tournaments ===")
for r in rows:
    print(f"{r[0]}|{r[1]}|{r[2]}|{r[3]}|{r[4]}")
names = {r[1] for r in rows}
match = sum(1 for n in EXPECTED if n in names)
print(f"MATCH={match}/14  TOTAL={len(rows)}")
print("MISSING=" + ",".join(n for n in EXPECTED if n not in names))
print("EXTRA=" + ",".join(sorted(names - set(EXPECTED))))
teams = con.execute(
    "SELECT COUNT(*) FROM teams WHERE tournament_id IN "
    "(SELECT id FROM tournaments WHERE league='gga_teams')"
).fetchone()[0]
holders = con.execute(
    "SELECT COUNT(*) FROM team_placeholders WHERE team_id IN "
    "(SELECT id FROM teams WHERE tournament_id IN "
    "(SELECT id FROM tournaments WHERE league='gga_teams'))"
).fetchone()[0]
print(f"TEAMS={teams}  PLACEHOLDERS={holders}")
print("DONE")
