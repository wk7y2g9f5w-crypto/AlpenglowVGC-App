"""Import Golf+ adjusted pars from vrgolfstats.com into seeded JSON.

Source (supplied by Cayden): https://www.vrgolfstats.com/index.php?page=adjustedpars
Each course page (?page=adjustedpars&course=<slug>) carries one table:
Tee (Front/Middle/Back) x Pin (Easy/Medium/Hard) x Wind
(Low/Moderate/High) x Green (Medium/Fast/Very Fast/Pro), with Front 9 /
Back 9 / All 18 adjusted pars. A full 18-hole course therefore has
3 x 3 x 3 x 4 = 108 setups. Only the All 18 number is kept.

Slugs are DISCOVERED from the index page links, never guessed. Site
course names are mapped explicitly to Alpenglow names (SITE_TO_ALPENGLOW
below); app courses with no mapping or no index link are printed as
missing, never invented.

Politeness: exactly one request for the index plus one per course, a
small delay between requests, a custom User-Agent, no retries, and a
hard stop (nothing written) on HTTP 429/403.

Output: bot/src/adjusted_pars.json
    {"source": ..., "imported_at": "<iso date>",
     "courses": {"<Alpenglow course name>":
                 {"<tee>|<pin>|<wind>|<green>": <all18 float>, ...}}}
App codes: tee front/middle/back; pin red=Easy, white=Medium,
black=Hard; wind low/moderate/severe(=High); green
medium/fast/veryfast/pro.

Re-runnable: `python3 tools/import_adjusted_pars.py` regenerates the
JSON from scratch and prints coverage, partial courses, and missing
courses. Note the source's own warning: Golf+ occasionally updates
adjusted pars from player data, so re-imports may legitimately differ.
"""
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bot"))
from src.golfplus_courses import COURSES  # noqa: E402

SOURCE = "https://www.vrgolfstats.com/index.php?page=adjustedpars"
OUTPUT = REPO / "bot" / "src" / "adjusted_pars.json"
USER_AGENT = "AlpenglowAdjustedParImport/1.0 (one-off course data import)"
DELAY_SECONDS = 1.0
EXPECTED_SETUPS = 108  # 3 tees x 3 pins x 3 winds x 4 greens

# vrgolfstats.com index link text -> Alpenglow course name (COURSES in
# bot/src/golfplus_courses.py). Explicit on purpose: the site also lists
# look-alikes that must NOT be used, e.g. "East Lake 2023" (old layout),
# "Royal Portrush" (Dunluce, not the Valley Links), "Fields Ranch East",
# "Canyons" (a Golf+ original, not Fazio Canyons), "Castle Links"
# (not Castle Pines), and putting/par-3 extras.
SITE_TO_ALPENGLOW = {
    "Alpine": "Alpine",
    "Atolls": "Atolls",
    "Bay Hill": "Bay Hill Club & Lodge",
    "Bellerive": "Bellerive Country Club",
    "Bethpage Black": "Bethpage Black",
    "Buffalo Ridge": "Buffalo Ridge",
    "Castle Pines": "Castle Pines Golf Club",
    "Cliffhangers": "Cliffhangers",
    "Cliffs": "Cliffs",
    "Dynasty": "Dynasty",
    "East Lake": "East Lake Golf Club",
    "Fazio Canyons": "Fazio Canyon",
    "Fields Ranch West": "Fields Ranch West",
    "Grass Clippings": "Grass Clippings",
    "Harbour Town": "Harbour Town Golf Links",
    "Kapalua": "Kapalua Plantation Course",
    "Kiawah Island": "The Ocean Course at Kiawah Island",
    "Lofoten Links": "Lofoten Links",
    "Medinah": "Medinah Country Club",
    "Muirfield Village": "Muirfield Village",
    "Olympia Fields": "Olympia Fields Country Club",
    "Omni La Costa North": "Omni La Costa North",
    "Ozarks National": "Ozarks National",
    "Paynes Valley": "Payne's Valley",
    "Pebble Beach": "Pebble Beach Golf Links",
    "Pinehurst No.10": "Pinehurst No. 10",
    "Pinehurst No.2": "Pinehurst No. 2",
    "Riviera": "The Riviera Country Club",
    "Royal Birkdale": "Royal Birkdale",
    "Royal Dornoch": "Royal Dornoch",
    "RP Valley Links": "Royal Portrush Valley Links",
    "Spyglass Hill": "Spyglass Hill",
    "St. Andrews Old": "The Old Course at St Andrews",
    "Te Arai North": "Te Arai North",
    "Te Arai South": "Te Arai South",
    "Tobacco Road": "Tobacco Road",
    "Torrey Pines North": "Torrey Pines North Course",
    "Torrey Pines South": "Torrey Pines South Course",
    "TPC River Highlands": "TPC River Highlands",
    "TPC Sawgrass": "TPC Sawgrass",
    "TPC Scottsdale": "TPC Scottsdale",
    "TPC Southwind": "TPC Southwind",
    "Valhalla": "Valhalla Golf Club",
    "Wolf Creek": "Wolf Creek Golf Club",
    "Yale": "Yale Golf Course",
}

TEE_CODES = {"Front": "front", "Middle": "middle", "Back": "back"}
PIN_CODES = {"Easy": "red", "Medium": "white", "Hard": "black"}
WIND_CODES = {"Low": "low", "Moderate": "moderate", "High": "severe"}
GREEN_CODES = {
    "Medium": "medium",
    "Fast": "fast",
    "Very Fast": "veryfast",
    "Pro": "pro",
}

# Canonical key order in the output, so re-imports diff cleanly.
SETUP_KEYS = [
    f"{tee}|{pin}|{wind}|{green}"
    for tee in TEE_CODES.values()
    for pin in PIN_CODES.values()
    for wind in WIND_CODES.values()
    for green in GREEN_CODES.values()
]


class LinkParser(HTMLParser):
    """Collect (link text, href) for every <a> on a page."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self._href = None
        self._text = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            text = " ".join("".join(self._text).split())
            self.links.append((text, self._href))
            self._href = None
            self._text = []


class TableParser(HTMLParser):
    """Collect every table row as a list of cell texts."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self._row = None
        self._cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None


def fetch(url):
    """One GET with a custom User-Agent. 429/403 is a hard stop."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            charset = response.headers.get_content_charset() or "utf-8"
            return response.read().decode(charset, errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            raise SystemExit(
                f"STOP: HTTP {exc.code} from {url} — rate-limited or "
                "blocked. Nothing written; do not retry in a loop."
            ) from exc
        raise


def discover_course_urls(index_html):
    """Map site link text -> absolute course URL, from the index links.

    Only ?page=adjustedpars&course=<slug> links count, so nav/sort links
    can't sneak in. First link wins if a name somehow appears twice.
    """
    parser = LinkParser()
    parser.feed(index_html)
    urls = {}
    for text, href in parser.links:
        absolute = urllib.parse.urljoin(SOURCE, href)
        # Some slugs carry raw spaces (e.g. "wolf creek"); encode them.
        parts = urllib.parse.urlsplit(absolute)
        absolute = urllib.parse.urlunsplit(parts._replace(
            path=urllib.parse.quote(parts.path),
            query=urllib.parse.quote(parts.query, safe="=&")))
        query = urllib.parse.parse_qs(urllib.parse.urlparse(absolute).query)
        if query.get("page") == ["adjustedpars"] and query.get("course"):
            urls.setdefault(text, absolute)
    return urls


def parse_adjusted_pars(course_html):
    """Parse one course page's table into {setup key: All 18 float}.

    A data row is exactly Tee/Pin/Wind/Green/Front 9/Back 9/All 18 with
    recognised labels; header and layout rows are skipped. Duplicate
    setups with conflicting numbers raise, so bad data can't seed
    silently.
    """
    parser = TableParser()
    parser.feed(course_html)
    setups = {}
    for row in parser.rows:
        if len(row) != 7:
            continue
        tee, pin, wind, green = row[0], row[1], row[2], row[3]
        if (tee not in TEE_CODES or pin not in PIN_CODES
                or wind not in WIND_CODES or green not in GREEN_CODES):
            continue
        key = (f"{TEE_CODES[tee]}|{PIN_CODES[pin]}|"
               f"{WIND_CODES[wind]}|{GREEN_CODES[green]}")
        all18 = float(row[6])
        if key in setups and setups[key] != all18:
            raise ValueError(
                f"conflicting All 18 for {key}: {setups[key]} vs {all18}")
        setups[key] = all18
    return {key: setups[key] for key in SETUP_KEYS if key in setups}


def main():
    unknown = sorted(set(SITE_TO_ALPENGLOW.values()) - set(COURSES))
    if unknown:
        raise SystemExit(f"Mapping targets not in COURSES: {unknown}")

    site_urls = discover_course_urls(fetch(SOURCE))
    print(f"Index: {len(site_urls)} course links discovered")

    # Alpenglow name -> (site name, url), in COURSES order.
    by_app_name = {}
    for site_name, app_name in SITE_TO_ALPENGLOW.items():
        if site_name in site_urls:
            by_app_name[app_name] = (site_name, site_urls[site_name])

    courses = {}
    partial = []
    for app_name in COURSES:
        if app_name not in by_app_name:
            continue
        site_name, url = by_app_name[app_name]
        time.sleep(DELAY_SECONDS)
        setups = parse_adjusted_pars(fetch(url))
        if not setups:
            print(f"  {app_name}: NO table rows parsed from {url}")
            continue
        courses[app_name] = setups
        flag = "" if len(setups) == EXPECTED_SETUPS else "  <-- PARTIAL"
        if flag:
            partial.append(app_name)
        print(f"  {app_name} (site: {site_name}): "
              f"{len(setups)} setups{flag}")

    missing = [c for c in COURSES if c not in courses]

    payload = {
        "source": SOURCE,
        "imported_at": date.today().isoformat(),
        "courses": courses,
    }
    OUTPUT.write_text(json.dumps(payload, indent=2) + "\n")

    print(f"\nWrote {OUTPUT}")
    print(f"Covered: {len(courses)}/{len(COURSES)} app courses")
    print(f"Partial (not {EXPECTED_SETUPS} setups): "
          f"{partial if partial else 'none'}")
    print(f"Missing app courses: {missing if missing else 'none'}")

    # Spot-checks Cayden supplied (2026-12-13). Printed, not enforced:
    # Golf+ does update adjusted pars, so a future mismatch may be real.
    southwind = courses.get("TPC Southwind", {})
    for key, expected in (("back|black|low|pro", 77.5),
                          ("middle|red|moderate|pro", 73.4)):
        got = southwind.get(key)
        status = "OK" if got == expected else "MISMATCH"
        print(f"Check TPC Southwind {key}: {got} "
              f"(expected {expected}) {status}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
