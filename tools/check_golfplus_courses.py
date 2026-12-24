"""Daily check for new Golf+ courses; auto-add them to Alpenglow.

Source of truth: Golf+'s own website Courses page data
(golfplusvr.com Courses JS chunk), which publishes every course's
hole-by-hole pars. Pars must match Golf+ (ruling 2026-12-10, Cayden)
because scores are entered from Golf+ rounds.

Detection chain (hashes change on every Golf+ deploy, so resolve
dynamically):
  1. GET https://golfplusvr.com/ -> main bundle /code/index.<hash>.js
  2. GET main bundle -> Courses chunk Courses.<hash>.js
  3. GET Courses chunk -> parse the course array (name, pars). Since
     2026-12-17 the array lives in a separate chunk the Courses chunk
     imports (courses.<hash>.js, then shownGuides.<hash>.js from
     2026-12-24), so follow that import when the chunk itself carries
     no course data.

Actions:
  - New 18-hole course in Golf+ but not in Alpenglow: add it to
    bot/src/golfplus_courses.py (COURSES + COURSE_PARS, using the
    Golf+ name and Golf+ pars), commit + push. 9-hole courses are
    reported but NOT auto-added (they can't host 18-hole tournaments).
  - Pars mismatch on a course already in Alpenglow: update
    COURSE_PARS to Golf+ pars, commit + push, and report it so the
    production DB rows can be fixed too (this script only fixes code).
  - Cover art is NOT generated here (needs the image tool); a new
    course is reported as needing art.

Exit 0 always on a completed check (even when it finds nothing);
non-zero only when the fetch/parse itself fails. Prints a report.
"""
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bot"))
from src.golfplus_courses import COURSES, COURSE_PARS  # noqa: E402

HOME = "https://golfplusvr.com/"

# Alpenglow uses longer formal names for some courses; Golf+ uses short
# names. Map Alpenglow -> Golf+ so comparisons are in Golf+ name space.
ALIAS = {
    "Bay Hill Club & Lodge": "Bay Hill",
    "Bellerive Country Club": "Bellerive",
    "Castle Pines Golf Club": "Castle Pines",
    "Fazio Canyon": "Fazio Canyons",
    "Harbour Town Golf Links": "Harbour Town",
    "Kapalua Plantation Course": "Kapalua",
    "Medinah Country Club": "Medinah No. 3",
    "Olympia Fields Country Club": "Olympia Fields",
    "Payne's Valley": "Payne\u2019s Valley",
    "Pebble Beach Golf Links": "Pebble Beach",
    "The Ocean Course at Kiawah Island": "Kiawah",
    "The Old Course at St Andrews": "St Andrews Old Course",
    "The Riviera Country Club": "Riviera",
    "Torrey Pines North Course": "Torrey Pines North",
    "Torrey Pines South Course": "Torrey Pines South",
    "Valhalla Golf Club": "Valhalla",
    "Wolf Creek Golf Club": "Wolf Creek",
    "Yale Golf Course": "Yale",
}


def golfplus_name(alpenglow_name: str) -> str:
    """Alpenglow course name -> the name Golf+ uses for it."""
    return ALIAS.get(alpenglow_name, alpenglow_name)
COURSE_RE = re.compile(
    r"name:`([^`]+)`,category:`([^`]+)`,location:`([^`]+)`,"
    r"elevation:`([^`]+)`,par:(\d+),yards:\[([0-9,]+)\],pars:\[([0-9,]+)\]"
)


def fetch(url: str) -> str:
    """Fetch a URL, decompressing Brotli/gzip (Golf+ serves JS as br).

    Uses curl --compressed: urllib can't decode Brotli, and Golf+
    serves its JS chunks with Content-Encoding: br.
    """
    r = subprocess.run(
        ["curl", "-sL", "--compressed", "-A", "AlpenglowVGC-course-watch/1.0",
         "--max-time", "30", url],
        capture_output=True, text=True, timeout=60,
    )
    if r.returncode != 0:
        raise RuntimeError(f"curl {url} failed: {r.stderr.strip()}")
    return r.stdout


def parse_courses(text: str) -> dict[str, list[int]]:
    """Course entries in a JS chunk; {} when the chunk carries no data.

    Refuses a partial parse: if the chunk holds course entries the
    entry regex did not match, the data format changed and silently
    using the subset that matched could miss a new course or a pars
    change. Entries are counted by their name/category opening, not
    by pars arrays: since 2026-12-24 the data chunk (shownGuides)
    also carries a slug -> {version, pars} map for courses with
    guides, whose extra pars arrays are not course entries.
    """
    out: dict[str, list[int]] = {}
    for mm in COURSE_RE.finditer(text):
        name, _cat, _loc, _elev, par, _yards, pars = mm.groups()
        plist = [int(x) for x in pars.split(",")]
        if sum(plist) != int(par):
            raise RuntimeError(f"Golf+ data inconsistent for {name}: par field {par} != sum {sum(plist)}")
        if name in out:
            raise RuntimeError(f"Golf+ data has duplicate course entry: {name}")
        out[name] = plist
    entries = len(re.findall(r"name:`[^`]+`,category:`", text))
    if entries != len(out):
        raise RuntimeError(
            f"Golf+ course data format changed: {entries} course "
            f"entries but only {len(out)} parsed")
    return out


def golfplus_courses() -> dict[str, list[int]]:
    """name -> hole-by-hole pars, from Golf+'s own website data."""
    home = fetch(HOME)
    m = re.search(r'/code/index\.([A-Za-z0-9_-]+)\.js', home)
    if not m:
        raise RuntimeError("main bundle not found on golfplusvr.com homepage")
    main = fetch(f"https://golfplusvr.com/code/index.{m.group(1)}.js")
    m = re.search(r'Courses\.([A-Za-z0-9_-]+)\.js', main)
    if not m:
        raise RuntimeError("Courses chunk not found in main bundle")
    chunk = fetch(f"https://golfplusvr.com/code/Courses.{m.group(1)}.js")
    out = parse_courses(chunk)
    if not out:
        # The course array moved to its own chunk the Courses chunk
        # imports: ./courses.<hash>.js (seen 2026-12-17), then
        # ./shownGuides.<hash>.js (seen 2026-12-24). The leading ./
        # and exact names keep this off course-pictures.<hash>.js.
        m = re.search(
            r'"\./(courses|shownGuides)\.([A-Za-z0-9_-]+)\.js"', chunk)
        if not m:
            raise RuntimeError(
                "no courses parsed from Golf+ Courses chunk and no "
                "course data chunk import found in it")
        out = parse_courses(fetch(
            f"https://golfplusvr.com/code/{m.group(1)}.{m.group(2)}.js"))
    if not out:
        raise RuntimeError("no courses parsed from Golf+ course data")
    return out


def run(cmd: list[str]) -> str:
    r = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed: {r.stderr.strip()}")
    return r.stdout.strip()


def load_baseline() -> set[str]:
    """Golf+ course names known as of the baseline date.

    A course is only "new" (auto-added) if it is in Golf+ but NOT in
    this baseline. Courses in the baseline but not in Alpenglow are
    known gaps (the 24 missing as of 2026-12-10) — reported, not
    auto-added; backfilling them is a separate decision.
    """
    p = Path(__file__).resolve().parent / "golfplus_courses_baseline.json"
    import json

    return set(json.loads(p.read_text())["courses"])


def main() -> int:
    try:
        gp = golfplus_courses()
    except Exception as e:  # noqa: BLE001 - report fetch failure plainly
        print(f"GOLF+ FETCH FAILED: {e}")
        return 1

    baseline = load_baseline()
    have_gp = {golfplus_name(n) for n in COURSES}
    print(f"Golf+ website courses: {len(gp)}; Alpenglow courses: {len(COURSES)}; baseline: {len(baseline)}")

    # --- truly new courses: in Golf+ but NOT in the baseline ---
    new_18 = {n: p for n, p in gp.items() if n not in baseline and n not in have_gp and len(p) == 18}
    new_9 = {n: p for n, p in gp.items() if n not in baseline and n not in have_gp and len(p) != 18}
    for n in sorted(new_9):
        print(f"SKIP (9-hole new course, not auto-added): {n} par {sum(new_9[n])}")

    # --- known gaps: in baseline + Golf+, but never added to Alpenglow ---
    gaps = [n for n in sorted(gp) if n in baseline and n not in have_gp]
    if gaps:
        print(f"KNOWN GAPS (in Golf+ baseline, not in Alpenglow, NOT auto-added): {', '.join(gaps)}")

    # --- pars mismatches on existing courses ---
    mismatches = []
    for name in COURSES:
        ap = COURSE_PARS.get(name)
        gp_pars = gp.get(golfplus_name(name))
        if ap is None or gp_pars is None:
            continue
        if ap != gp_pars:
            mismatches.append(name)
            diffs = [f"H{i+1}:{a}->{g}" for i, (a, g) in enumerate(zip(ap, gp_pars)) if a != g]
            print(f"PARS MISMATCH {name}: sum {sum(ap)}->{sum(gp_pars)} diffs {', '.join(diffs)}")

    if not new_18 and not mismatches:
        print("No new courses, no pars mismatches. Up to date.")
        return 0

    # --- apply changes to golfplus_courses.py ---
    path = REPO / "bot" / "src" / "golfplus_courses.py"
    text = path.read_text()

    for name, pars in sorted(new_18.items()):
        if not (18 == len(pars) and all(3 <= p <= 6 for p in pars)):
            print(f"SKIP (bad pars, not added): {name} {pars}")
            continue
        print(f"ADDING {name} par {sum(pars)} pars={pars}")
        # Append to COURSES list (before the closing bracket).
        m = re.search(r'(COURSES = \[.*?)(\n\])', text, re.DOTALL)
        if not m:
            raise RuntimeError("COURSES list not found in golfplus_courses.py")
        text = text[: m.start(2)] + f'    "{name}",' + text[m.start(2):]
        # Append to COURSE_PARS dict (before its closing brace).
        pars_str = ", ".join(str(p) for p in pars)
        m = re.search(r'(COURSE_PARS = \{.*?)(\n\})', text, re.DOTALL)
        if not m:
            raise RuntimeError("COURSE_PARS dict not found in golfplus_courses.py")
        entry = (
            f'\n    # Source: Golf+ website Courses data (golfplusvr.com) — Golf+ pars.'
            f'\n    # Auto-added by check_golfplus_courses.py.'
            f'\n    "{name}": [{pars_str}],'
        )
        text = text[: m.start(2)] + entry + text[m.start(2):]

    for name in mismatches:
        gp_pars = gp[golfplus_name(name)]
        pars_str = ", ".join(str(p) for p in gp_pars)
        m = re.search(rf'"{re.escape(name)}": \[[0-9, ]+\],', text)
        if not m:
            print(f"WARN: could not find COURSE_PARS entry to fix for {name}")
            continue
        text = text[: m.start()] + f'"{name}": [{pars_str}],' + text[m.end():]
        print(f"FIXED pars for {name} -> {gp_pars}")

    path.write_text(text)

    # Validate the edited file imports + parses.
    compile(path.read_text(), str(path), "exec")
    sys.path.insert(0, str(REPO / "bot"))
    import importlib
    import src.golfplus_courses as gc
    importlib.reload(gc)
    for name in list(new_18) + mismatches:
        want = gp[name] if name in new_18 else gp[golfplus_name(name)]
        if gc.COURSE_PARS.get(name) != want:
            raise RuntimeError(f"post-edit validation failed for {name}")

    # Commit + push just this file.
    run(["git", "add", "bot/src/golfplus_courses.py"])
    parts = []
    if new_18:
        parts.append("add " + ", ".join(sorted(new_18)))
    if mismatches:
        parts.append("correct pars to Golf+ for " + ", ".join(mismatches))
    msg = "Courses: auto-update from Golf+ website (" + "; ".join(parts) + ")"
    # Path-limited: a plain commit would sweep any unrelated staged work.
    run(["git", "commit", "-m", msg, "--", "bot/src/golfplus_courses.py"])
    run(["git", "push", "origin", "pwa"])
    head = run(["git", "ls-remote", "origin", "pwa"]).split()[0]
    print(f"Pushed. Remote pwa HEAD: {head}")
    if new_18:
        print("ART NEEDED (generate painterly golden-hour cover art): " + ", ".join(sorted(new_18)))
    if mismatches:
        print("NOTE: production DB tournament/round pars for these courses still need the fix_pars script.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
