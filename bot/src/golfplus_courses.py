"""Golf+ course list for the tournament-creation course picker.

Verified September 2026 from Golf+ sources; extended December 2026 with
the GGA ProTour Regular Season 2 courses (Muirfield Village, Spyglass
Hill, Buffalo Ridge, Fields Ranch West, Omni La Costa North, Te Arai
South, Royal Portrush Valley Links, and the Golf+ original Cliffs) and
with the GGAccessible Season 2 courses (Pinehurst No. 10, Fazio Canyon,
Tobacco Road, TPC River Highlands, Bellerive Country Club, Royal Dornoch).
Golf+ adds courses regularly, so extend COURSES freely — the
autocomplete picks up new entries automatically. Free-text course names
are still accepted everywhere; this list only powers the suggestions.
"""
COURSES = [
    "Valhalla Golf Club",
    "Wolf Creek Golf Club",
    "The Old Course at St Andrews",
    "Pebble Beach Golf Links",
    "Pinehurst No. 2",
    "The Ocean Course at Kiawah Island",
    "TPC Sawgrass",
    "TPC Scottsdale",
    "TPC Southwind",
    "The Riviera Country Club",
    "Kapalua Plantation Course",
    "East Lake Golf Club",
    "Olympia Fields Country Club",
    "Yale Golf Course",
    "Harbour Town Golf Links",
    "Bay Hill Club & Lodge",
    "Castle Pines Golf Club",
    "Lofoten Links",
    "Medinah Country Club",
    "Payne's Valley",
    "Torrey Pines North Course",
    "Torrey Pines South Course",
    # Added 2026-12-08 for the GGA ProTour Regular Season 2 schedule.
    "Muirfield Village",
    "Spyglass Hill",
    "Buffalo Ridge",
    "Fields Ranch West",
    "Omni La Costa North",
    "Te Arai South",
    "Royal Portrush Valley Links",
    # Golf+ fictional original "Cliffs" — Cayden lifted the licensed-only
    # ruling 2026-12-08 so it could join the schedule. Pars from Cayden's
    # in-game scorecard (see COURSE_PARS below).
    "Cliffs",
    # Added 2026-12-10 for the GGAccessible Season 2 schedule.
    "Pinehurst No. 10",
    "Fazio Canyon",
    "Tobacco Road",
    "TPC River Highlands",
    "Bellerive Country Club",
    "Royal Dornoch",
    # Added 2026-12-10: the 5 newest Golf+ course releases (Cayden).
    # Names + pars straight from Golf+ (golfplusvr.com Courses data).
    "Cliffhangers",
    "Ozarks National",
    "Royal Birkdale",
    "Dynasty",
    "Grass Clippings",
    # Added 2026-12-10 for the GGA Teams schedule (Cayden).
    # Names + pars straight from Golf+ (golfplusvr.com Courses data).
    "Te Arai North",
    "Alpine",
    "Bethpage Black",
    # Added 2026-12-17 (Cayden): Golf+'s new 9-hole short course.
    # 9-HOLE ONLY — see NINE_HOLE_ONLY below; it must never host an
    # 18-hole round or tournament.
    "Top of the Rock",
    # Added 2026-12-29 (Cayden): the GGAccessible Season 2 schedule
    # plays Atolls (Tour 7), so the course joins the catalog with
    # Golf+'s own pars. A regular 18-hole course.
    "Atolls",
]


def course_choices(current: str, limit: int = 25) -> list[tuple[str, str]]:
    """Filter COURSES by case-insensitive substring match.

    Empty input returns the first ``limit`` courses; no match returns [].
    Returns (name, value) tuples — discord-free so it's unit-testable; the
    cogs wrap these in ``app_commands.Choice``.
    """
    needle = (current or "").strip().lower()
    if needle:
        matches = [c for c in COURSES if needle in c.lower()]
    else:
        matches = list(COURSES)
    return [(c, c) for c in matches[:limit]]


# Hole-by-hole pars. AUTHORITATIVE SOURCE (ruling 2026-12-10, Cayden):
# Golf+ itself — the pars Golf+ publishes on its own website Courses page
# (golfplusvr.com Courses chunk). Pars must match Golf+ because scores are
# entered from Golf+ rounds; the real course's official card is NOT the
# source when Golf+ differs (e.g. Medinah, TPC Southwind, East Lake,
# Lofoten Links were all corrected to Golf+ pars 2026-12-10).
# Each entry was verified: 18 holes, pars 3-6, sum == Golf+ total par —
# except NINE_HOLE_ONLY courses, whose entries hold exactly their 9 pars.
# Keys must match COURSES entries exactly. Courses without an entry
# simply don't auto-fill — pars stay manual.
COURSE_PARS = {
    # Source: https://en.wikipedia.org/wiki/Valhalla_Golf_Club (total par 72, standard course card; Gold tees = championship)
    # Note: the 2024 PGA Championship tournament setup played hole 2 as par 4 (total 71); standard card used here.
    "Valhalla Golf Club": [4, 5, 3, 4, 4, 4, 5, 3, 4, 5, 3, 4, 4, 3, 4, 4, 4, 5],

    # Source: https://www.golfify.io/courses/wolf-creek-golf-course-mesquite (total par 72, Challenger/championship tees)
    # Note: this is the Mesquite, Nevada desert course (the one in Golf+); "Wolf Creek" alone is ambiguous.
    "Wolf Creek Golf Club": [5, 4, 3, 4, 5, 4, 4, 3, 4, 4, 3, 5, 4, 4, 3, 4, 5, 4],

    # Source: https://golfsherpa.co.uk/courses/scotland/st-andrews-golf-links-old (total par 72, Blue/championship tees, men's card)
    # Note: the ladies' card plays holes 2, 4, 13, 17 as par 5 (total 76) — not used.
    "The Old Course at St Andrews": [4, 4, 4, 4, 5, 4, 4, 3, 4, 4, 3, 4, 4, 5, 4, 4, 4, 4],

    # Source: https://thegolfnewsnet.com/golfnewsnetteam/2026/02/09/pebble-beach-golf-links-spyglass-hill-golf-course-scorecard-and-course-breakdown-for-2026-att-pebble-beach-pro-am-hosts-140575/ (total par 72, 2026 AT&T Pebble Beach Pro-Am scorecard; par row identical on all tee sets)
    "Pebble Beach Golf Links": [4, 5, 4, 4, 3, 5, 3, 4, 4, 4, 4, 3, 4, 5, 4, 4, 3, 5],

    # Source: https://www.golfify.io/courses/pinehurst-resort-country-club-2 (total par 72, Blue tees, standard regular-play card)
    # Note: U.S. Open championship setup is par 70 (excluded). Holes 4/5 swapped par designations before 2014; current card has 4 = par 4, 5 = par 5.
    "Pinehurst No. 2": [4, 4, 4, 4, 5, 3, 4, 5, 3, 5, 4, 4, 4, 4, 3, 5, 3, 4],

    # Source: https://www.hole19golf.com/courses/kiawah-island-golf-resort-ocean (total par 72, Black/championship tees)
    "The Ocean Course at Kiawah Island": [4, 5, 4, 4, 3, 4, 5, 3, 4, 4, 5, 4, 4, 3, 4, 5, 3, 4],

    # Source: https://thegolfnewsnet.com/golfnewsnetteam/2026/03/10/tpc-sawgrass-players-stadium-course-scorecard-and-course-breakdown-for-2026-the-players-championship-host-141168/ (total par 72, THE PLAYERS Stadium Course championship tees; identical par row on all tee sets; corroborated by Wikipedia)
    "TPC Sawgrass": [4, 5, 3, 4, 4, 4, 4, 3, 5, 4, 5, 4, 3, 4, 4, 5, 3, 4],

    # Source: https://en.wikipedia.org/wiki/TPC_Scottsdale (total par 71, Stadium Course championship/Black tees; identical par row on all tee sets)
    "TPC Scottsdale": [4, 4, 5, 3, 4, 4, 3, 4, 4, 4, 4, 3, 5, 4, 5, 3, 4, 4],

    # Source: Golf+ website Courses data (golfplusvr.com, Courses chunk, 2026-12-10) — Golf+ pars, total par 71.
    # Corrected 2026-12-10: Golf+ plays hole 5 as par 5 (par 71). The PGA Tour championship card is par 70 (hole 5 par 4) — NOT what Golf+ uses.
    "TPC Southwind": [4, 4, 5, 3, 5, 4, 4, 3, 4, 4, 3, 4, 4, 3, 4, 5, 4, 4],

    # Source: https://en.wikipedia.org/wiki/Riviera_Country_Club (total par 71, men's par row covering championship/back tees; corroborated by USGA 2026 U.S. Women's Open fact sheet)
    "The Riviera Country Club": [5, 4, 4, 3, 4, 3, 4, 4, 4, 4, 5, 4, 4, 3, 4, 3, 5, 4],

    # Source: https://www.pgatour.com/tournaments/2025/the-sentry/R2025016/course-stats (total par 73, championship/Tour setup, The Sentry)
    # Note: hole 7 is par 4 on the men's championship row (some sites list it as par 5 for forward/ladies' tees, total 74).
    "Kapalua Plantation Course": [4, 3, 4, 4, 5, 4, 4, 3, 5, 4, 3, 4, 4, 4, 5, 4, 4, 5],

    # Source: Golf+ website Courses data (golfplusvr.com, Courses chunk, 2026-12-10) — Golf+ pars, total par 71.
    # Corrected 2026-12-10: Golf+ plays hole 14 as par 5 (par 71). The 2025 TOUR Championship setup is par 70 (hole 14 par 4) — NOT what Golf+ uses.
    "East Lake Golf Club": [4, 3, 4, 4, 4, 5, 4, 4, 3, 4, 3, 4, 4, 5, 3, 4, 4, 5],

    # Source: https://www.pgatour.com/article/news/needtoknow/2023/08/11/five-things-to-know-about-olympia-fields-north-course-bmw-championship-fedexcup-playoffs-chicago (total par 70, North Course championship/BMW Championship tees)
    # Note: some member tee rows list hole 18 as par 4/5 (total 70/71); championship row used here.
    "Olympia Fields Country Club": [5, 4, 4, 4, 4, 3, 4, 3, 4, 4, 4, 4, 3, 4, 5, 3, 4, 4],

    # Source: https://en.wikipedia.org/wiki/Yale_Golf_Course (total par 70; single par row applies to all tee sets, championship tees 6,825 yds)
    "Yale Golf Course": [4, 4, 4, 4, 3, 4, 4, 4, 3, 4, 4, 4, 3, 4, 3, 5, 4, 5],

    # Source: https://thegolfnewsnet.com/golfnewsnetteam/2026/04/14/harbour-town-golf-links-scorecard-and-course-breakdown-for-2026-rbc-heritage-host-142198/ (total par 71, RBC Heritage tournament tees; corroborated by allsquaregolf, offcourse.co, mscorecard.com)
    "Harbour Town Golf Links": [4, 5, 4, 3, 5, 4, 3, 4, 4, 4, 4, 4, 4, 3, 5, 4, 3, 4],

    # Source: https://www.pgatour.com/tournaments/2026/arnold-palmer-invitational-presented-by-mastercard/R2026009/course-stats (total par 72, 2026 Arnold Palmer Invitational tournament tees; same par row on all member tees)
    "Bay Hill Club & Lodge": [4, 3, 4, 5, 4, 5, 3, 4, 4, 4, 4, 5, 4, 3, 4, 5, 3, 4],

    # Source: https://www.pgatour.com/tournaments/2024/bmw-championship/R2024028/course-stats (total par 72, 2024 BMW Championship tournament tees; same par row on all tee rows)
    # Note: verified this is Castle Pines Golf Club itself, NOT "The Country Club at Castle Pines" (a different course with different pars).
    "Castle Pines Golf Club": [5, 4, 4, 3, 4, 4, 3, 5, 4, 4, 3, 4, 4, 5, 4, 3, 5, 4],

    # Source: Golf+ website Courses data (golfplusvr.com, Courses chunk, 2026-12-10) — Golf+ pars, total par 71.
    # Corrected 2026-12-10: Golf+ holes 5/6/7 are 5/4/3. Third-party scorecard databases had 4/3/5 — wrong for Golf+.
    "Lofoten Links": [4, 3, 4, 4, 5, 4, 3, 5, 4, 4, 4, 3, 5, 4, 4, 4, 3, 4],

    # Source: Golf+ website Courses data (golfplusvr.com, Courses chunk, 2026-12-10) — Golf+ pars, total par 72.
    # Corrected 2026-12-10: Golf+'s Medinah No. 3 pars differ from the real course card on 13 holes (e.g. H1 par 5, H3 par 5, H7 par 3). The real-course card was wrong for Golf+.
    "Medinah Country Club": [5, 4, 5, 4, 4, 5, 3, 4, 3, 4, 4, 4, 3, 5, 4, 3, 4, 4],

    # Source: Golf+ in-game GPS screenshots (total par 72), verified hole-by-hole 2026-10-17 — matches the real-world Hole19 card (Blue tees).
    # Note: the bonus 19th hole ("The Big Rock", par 3) doesn't count toward the course par.
    "Payne's Valley": [4, 3, 4, 5, 3, 4, 4, 5, 4, 3, 4, 4, 5, 4, 4, 3, 4, 5],

    # Source: https://www.espn.ph/golf/player/scorecards/_/id/4699329/tournamentId/401811930 (total par 72, 2026 Farmers Insurance Open North Course card; corroborated by Hole19 and Gallus Golf scorecards)
    # Note: the North's par 5s are holes 5, 9, 10 and 17 — hole 10 opens the back nine as a par 5.
    "Torrey Pines North Course": [4, 4, 3, 4, 5, 4, 4, 3, 5, 5, 4, 3, 4, 4, 3, 4, 5, 4],

    # Source: https://www.espn.ph/golf/player/scorecards/_/id/4425906/tournamentId/401811930 (total par 72, 2026 Farmers Insurance Open South Course card; corroborated by Gallus Golf scorecards)
    "Torrey Pines South Course": [4, 4, 3, 4, 4, 5, 4, 3, 5, 4, 3, 4, 5, 4, 4, 3, 4, 5],

    # Added 2026-12-08 for the GGA ProTour Regular Season 2 schedule.
    # Source: https://www.pgatour.com/tournaments/2026/the-memorial-tournament-presented-by-workday/R2026023/course-stats (total par 72, Memorial Tournament championship tees; corroborated by Shark Club, GolfCore, AllSquare)
    "Muirfield Village": [4, 4, 4, 3, 5, 4, 5, 3, 4, 4, 5, 3, 4, 4, 5, 3, 4, 4],

    # Source: https://en.wikipedia.org/wiki/Spyglass_Hill_Golf_Course (total par 72; corroborated by GolfPass)
    "Spyglass Hill": [5, 4, 3, 4, 3, 4, 5, 4, 4, 4, 5, 3, 4, 5, 3, 4, 4, 4],

    # Source: https://www.parthecourse.com/golf-courses/big-cedar-golf-buffalo-ridge-course-hollister-missouri/scorecard (total par 71; corroborated by Mulliganist and TheGrint)
    # Note: do not confuse with Golf+'s separate "Buffalo Ridge • Putting Course" (all par 2s, total 36).
    "Buffalo Ridge": [5, 4, 4, 3, 4, 4, 3, 5, 3, 4, 3, 4, 4, 5, 4, 4, 3, 5],

    # Source: https://www.golfcore.org/courses/fields-ranch-west-course/ (total par 72; corroborated by TheGrint, Mulliganist, Golf Course Geek, Tee18)
    # Note: one outlier (thecaddiereport.com) lists hole 10 as par 4 (total 73); five agreeing sources say par 3, total 72.
    "Fields Ranch West": [5, 4, 3, 4, 3, 5, 4, 4, 5, 3, 4, 3, 4, 4, 4, 3, 5, 5],

    # Source: https://mulliganist.com/courses/la-costa-north/ (total par 72, Omni's Gil Hanse Design 2024 scorecard; corroborated by TheGrint and Golf+'s in-game front-9 PAR row)
    # Note: Golf+ calls this "Omni La Costa North", not "Champions Course" — the North Course was called Champions until the 2024 Gil Hanse redesign. NCAA setups re-route holes; standard card used here.
    "Omni La Costa North": [4, 5, 3, 4, 4, 5, 4, 3, 4, 5, 4, 3, 4, 4, 4, 3, 4, 5],

    # Source: https://sharkclub.golf/courses/te_arai_links_south_course.html (total par 72; corroborated by TheGrint, PARennial, and Golf+'s in-game PAR row)
    # Note: the Asia-Pacific Amateur setup plays it as par 71 (hole 1 as par 4); standard/in-game card is par 72.
    "Te Arai South": [5, 4, 4, 4, 3, 4, 5, 3, 4, 4, 4, 3, 5, 4, 4, 4, 3, 5],

    # Source: https://thegrint.com/golf-courses/uk-ireland/northern-ireland/royal-portrush-golf-club/valley-links (total par 72; Golf+'s in-game front-9 PAR row agrees)
    # Note: the ladies' card plays holes 3 and 13 as par 5 (total 73); men's standard is 72.
    "Royal Portrush Valley Links": [5, 3, 4, 5, 4, 3, 4, 5, 3, 4, 4, 5, 4, 5, 3, 4, 3, 4],

    # Source: Golf+ in-game scorecard (golfplusvr.com "Scramble Round at
    # Cliffs", Cayden 2026-12-08): front 9 [4, 5, 4, 3, 4, 4, 4, 3, 4] =
    # 35, back 9 [4, 4, 4, 3, 5, 3, 4, 5, 4] = 36, total par 71.
    # Front 9 corroborated by Golf+ Tour pages; the back 9 was unpublished
    # anywhere until Cayden sent the in-game scorecard.
    "Cliffs": [4, 5, 4, 3, 4, 4, 4, 3, 4, 4, 4, 4, 3, 5, 3, 4, 5, 4],

    # Added 2026-12-10 for the GGAccessible Season 2 schedule.
    # Source: https://www.pinehurst.com/golf/courses/no-10/ (total par 70,
    # Blue tees; corroborated by golfcore.org, mulliganist.com, tfd.golf)
    # Note: No. 10 is the Tom Doak course opened 2024 — not Pinehurst No. 2.
    "Pinehurst No. 10": [4, 3, 5, 4, 4, 4, 3, 4, 4, 5, 3, 5, 4, 3, 4, 4, 3, 4],

    # Source: Golf+ in-game scorecard (golfplusvr.com "Fazio Canyons Daily
    # Tournament": front 9 [4, 4, 3, 4, 5, 4, 5, 3, 4] = 36, total par 72;
    # full row corroborated by the Barton Creek scorecard at
    # bestapproach.com/scorecards/BARY_faziocanyon — par 3s on 3/8/11/17,
    # par 5s on 5/7/14/18, matching the PGA Tour's published distribution)
    # Note: the course is Fazio Canyons at Omni Barton Creek Resort, Austin
    # (Tom Fazio, 1999); Golf+ lists it as "Fazio Canyons" (plural) — the
    # GGA schedule calls it "Fazio Canyon".
    "Fazio Canyon": [4, 4, 3, 4, 5, 4, 5, 3, 4, 4, 3, 4, 4, 5, 4, 4, 3, 5],

    # Source: https://www.golfcore.org/courses/tobacco-road-golf-club/
    # (total par 71; corroborated by mulliganist.com — the club's own
    # published hole guide — zommagolf.com and golfcoursegeek.com)
    "Tobacco Road": [5, 4, 3, 5, 4, 3, 4, 3, 4, 4, 5, 4, 5, 3, 4, 4, 3, 4],

    # Source: https://golftracker.ai/courses/connecticut/cromwell/tpc-river-highlands
    # (total par 70; corroborated by allsquaregolf.com, golfcoursegeek.com,
    # otisgolf.com)
    "TPC River Highlands": [4, 4, 4, 4, 3, 5, 4, 3, 4, 4, 3, 4, 5, 4, 4, 3, 4, 4],

    # Source: Golf+ in-game scorecard (golfplusvr.com "Bellerive Daily
    # Tournament" and VR BMW Championship pages: front 9
    # [4, 4, 3, 5, 4, 3, 4, 5, 4] = 36, total par 72; full row corroborated
    # by the GolfPass scorecard)
    # Note: the PGA Tour championship setup plays holes 4 and 10 as par 4
    # (total par 70) — Golf+ and the standard member card are par 72,
    # which is used here (same reasoning as Valhalla / Pinehurst No. 2).
    "Bellerive Country Club": [4, 4, 3, 5, 4, 3, 4, 5, 4, 5, 4, 4, 3, 4, 4, 3, 5, 4],

    # Source: https://royaldornoch.com/championship-course-2/ (total par 70,
    # Championship Course; corroborated by golfpass.com, thegrint.com,
    # hiddenscotland.com)
    # Note: the ladies' card is par 76 — not used.
    "Royal Dornoch": [4, 3, 4, 4, 4, 3, 4, 4, 5, 3, 4, 5, 3, 4, 4, 4, 4, 4],

    # Added 2026-12-10: the 5 newest Golf+ course releases.
    # Source for all five: Golf+ website Courses data (golfplusvr.com) — Golf+ pars.
    # Cliffhangers is Golf+'s first 18-hole par-3 course (all par 3s, total par 54), Big Cedar Lodge.
    "Cliffhangers": [3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3],
    # Ozarks National (Coore & Crenshaw, Big Cedar Lodge), total par 71.
    "Ozarks National": [5, 3, 4, 4, 4, 3, 5, 3, 5, 4, 5, 3, 4, 4, 4, 4, 3, 4],
    # Royal Birkdale (The Open 2026), total par 70.
    "Royal Birkdale": [4, 4, 4, 3, 4, 4, 3, 4, 4, 4, 4, 3, 4, 5, 3, 4, 5, 4],
    # Dynasty (Golf+ Original, China), total par 72.
    "Dynasty": [4, 4, 3, 4, 5, 4, 3, 5, 4, 4, 4, 4, 3, 5, 4, 4, 3, 5],
    # Grass Clippings (night golf, Tempe AZ), total par 60.
    "Grass Clippings": [4, 3, 3, 3, 3, 3, 3, 3, 3, 4, 4, 4, 3, 3, 4, 3, 3, 4],

    # Added 2026-12-10 for the GGA Teams schedule.
    # Source for all three: Golf+ website Courses data (golfplusvr.com) — Golf+ pars.
    # Te Arai North (New Zealand), total par 71.
    "Te Arai North": [4, 3, 4, 4, 4, 4, 4, 5, 3, 4, 5, 3, 4, 5, 3, 4, 3, 5],
    # Alpine (Golf+ Original, Switzerland), total par 71.
    "Alpine": [4, 3, 4, 5, 3, 4, 4, 4, 4, 5, 4, 3, 4, 3, 4, 5, 4, 4],
    # Bethpage Black (Farmingdale NY), total par 70.
    "Bethpage Black": [4, 4, 3, 5, 4, 4, 4, 3, 4, 4, 4, 4, 5, 3, 4, 4, 3, 4],

    # Added 2026-12-17 (Cayden: add as 9-hole only).
    # Source: Golf+ website Courses data (golfplusvr.com) — Golf+ pars.
    # Top of the Rock (Big Cedar Lodge short course): 9 holes, all
    # par 3, total par 27. This entry intentionally has 9 pars, not 18.
    "Top of the Rock": [3, 3, 3, 3, 3, 3, 3, 3, 3],

    # Added 2026-12-29 (Cayden).
    # Source: Golf+ website Courses data (golfplusvr.com) — Golf+ pars,
    # re-pulled and verified with the course-watch fetch machinery.
    # Atolls (Golf+ tropical island original): 18 holes, total par 71.
    # NOTE: these are Golf+'s pars; the finished Tour 7 tournament's
    # stored pars in production differ (Tobacco Road's card) and were
    # deliberately left as-is by Cayden's 2026-12-29 ruling.
    "Atolls": [4, 3, 4, 5, 4, 3, 5, 4, 4, 4, 3, 4, 5, 4, 3, 4, 4, 4],
}


# Courses that exist in Golf+ as 9-hole courses only (Cayden 2026-12-17:
# Top of the Rock is added as 9-hole only). A course is 9-hole-only when
# its COURSE_PARS entry holds 9 pars; such a course may only be used for
# 9-hole rounds/tournaments, and every creation/edit path must refuse it
# for 18 holes (course_pars below returns None for holes > 9, and the
# API/bot guards turn that into a clear refusal).
NINE_HOLE_ONLY = frozenset(
    name for name, pars in COURSE_PARS.items() if len(pars) == 9
)


def _lookup(course_name: str) -> tuple[str, list[int]] | None:
    """(canonical name, full pars) for a known course, or None.

    Exact match first, then an unambiguous case-insensitive substring
    match (so "pebble" finds Pebble Beach Golf Links).
    """
    key = (course_name or "").strip()
    if key in COURSE_PARS:
        return key, COURSE_PARS[key]
    needle = key.lower()
    matches = [(name, pars) for name, pars in COURSE_PARS.items()
               if needle and needle in name.lower()]
    if len(matches) == 1:
        return matches[0]
    return None


def course_holes(course_name: str) -> int | None:
    """How many holes a known course has (9 or 18), or None if unknown."""
    found = _lookup(course_name)
    return len(found[1]) if found else None


def is_nine_hole_only(course_name: str) -> bool:
    """True when the course is a 9-hole-only course (see NINE_HOLE_ONLY)."""
    found = _lookup(course_name)
    return bool(found) and found[0] in NINE_HOLE_ONLY


def nine_hole_only_message(course_name: str) -> str:
    """Clear refusal text for using a 9-hole-only course over 18 holes."""
    found = _lookup(course_name)
    name = found[0] if found else (course_name or "").strip()
    return (f"{name} is a 9-hole course — it can only be used for "
            f"9-hole rounds.")


def course_pars(course_name: str, holes: int) -> list[int] | None:
    """Official pars for a known course, or None if unknown.

    Exact match first, then an unambiguous case-insensitive substring
    match (so "pebble" finds Pebble Beach Golf Links). Returns the front
    9 for 9-hole events. A 9-hole-only course returns None when more
    than 9 holes are asked for — it has no back 9 to slice from, and
    callers must refuse rather than pad or repeat its pars. Pure
    function, unit-testable.
    """
    found = _lookup(course_name)
    if not found:
        return None
    full = found[1]
    if holes > len(full):
        return None
    return list(full[:holes])
