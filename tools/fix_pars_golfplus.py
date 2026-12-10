"""Fix 4 courses' pars in production DB to Golf+ published pars.

Golf+ website Courses data (2026-12-10) is authoritative. Alpenglow's
CODE (COURSE_PARS) is already fixed (commit 8787cc5); this fixes the
pars already stored in production tournament/round rows so live and
upcoming tournaments score against Golf+ pars.

Updates tournaments.pars and rounds.pars for:
- TPC Southwind -> par 71 (H5 par 5)
- Medinah Country Club -> Golf+ Medinah No. 3 pars (par 72)
- East Lake Golf Club -> par 71 (H14 par 5)
- Lofoten Links -> H5/H6/H7 5/4/3 (par 71)

Rounds: update where round.course matches, and where round.course is
NULL (inherits) and its tournament's course matches.
"""
import sqlite3

DB = "/data/tournament_bot.db"

GOLFPLUS_PARS = {
    "TPC Southwind": "4,4,5,3,5,4,4,3,4,4,3,4,4,3,4,5,4,4",
    "Medinah Country Club": "5,4,5,4,4,5,3,4,3,4,4,4,3,5,4,3,4,4",
    "East Lake Golf Club": "4,3,4,4,4,5,4,4,3,4,3,4,4,5,3,4,4,5",
    "Lofoten Links": "4,3,4,4,5,4,3,5,4,4,4,3,5,4,4,4,3,4",
}

con = sqlite3.connect(DB)
cur = con.cursor()

print("=== BEFORE (tournaments) ===")
for (tid, name, course, pars) in cur.execute(
    "SELECT id, name, course, pars FROM tournaments WHERE course IN (?,?,?,?)",
    tuple(GOLFPLUS_PARS.keys()),
):
    print(f"T id={tid} name={name!r} course={course!r} pars={pars!r}")

print("=== BEFORE (rounds with explicit course) ===")
for (rid, tid, course, pars) in cur.execute(
    "SELECT id, tournament_id, course, pars FROM rounds WHERE course IN (?,?,?,?)",
    tuple(GOLFPLUS_PARS.keys()),
):
    print(f"R id={rid} tid={tid} course={course!r} pars={pars!r}")

print("=== BEFORE (rounds inheriting, course NULL) ===")
for (rid, tid, tcourse, pars) in cur.execute(
    """SELECT r.id, r.tournament_id, t.course, r.pars FROM rounds r
       JOIN tournaments t ON t.id = r.tournament_id
       WHERE r.course IS NULL AND t.course IN (?,?,?,?)""",
    tuple(GOLFPLUS_PARS.keys()),
):
    print(f"R-inherit id={rid} tid={tid} tcourse={tcourse!r} pars={pars!r}")

# --- apply updates ---
for course, pars in GOLFPLUS_PARS.items():
    cur.execute(
        "UPDATE tournaments SET pars=? WHERE course=?", (pars, course)
    )
    print(f"tournaments updated for {course}: {cur.rowcount}")
    cur.execute(
        "UPDATE rounds SET pars=? WHERE course=?", (pars, course)
    )
    print(f"rounds (explicit course) updated for {course}: {cur.rowcount}")
    cur.execute(
        """UPDATE rounds SET pars=? WHERE course IS NULL AND tournament_id IN
           (SELECT id FROM tournaments WHERE course=?)""",
        (pars, course),
    )
    print(f"rounds (inherited) updated for {course}: {cur.rowcount}")

con.commit()

print("=== AFTER (tournaments) ===")
for (tid, name, course, pars) in cur.execute(
    "SELECT id, name, course, pars FROM tournaments WHERE course IN (?,?,?,?)",
    tuple(GOLFPLUS_PARS.keys()),
):
    ps = [int(x) for x in pars.split(",")] if pars else []
    print(f"T id={tid} name={name!r} course={course!r} par_sum={sum(ps)} pars={pars!r}")

print("=== AFTER (rounds) ===")
for (rid, tid, course, pars) in cur.execute(
    """SELECT r.id, r.tournament_id, COALESCE(r.course, t.course), r.pars
       FROM rounds r JOIN tournaments t ON t.id = r.tournament_id
       WHERE COALESCE(r.course, t.course) IN (?,?,?,?)""",
    tuple(GOLFPLUS_PARS.keys()),
):
    ps = [int(x) for x in pars.split(",")] if pars else []
    print(f"R id={rid} tid={tid} course={course!r} par_sum={sum(ps)} pars={pars!r}")

con.close()
print("DONE")
