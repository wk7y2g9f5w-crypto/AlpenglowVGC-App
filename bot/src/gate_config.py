"""Pure gate map for the AlpenglowVGC new-member gate (Cayden, 2026-12-02).

His decisions (read-back answers, 2026-12-02 19:11 MST):
- Newcomers see #start-here, #server-rules, #gga-profile-setup only.
- Verified members also see their tour's category, the GGA Teams category,
  and the general categories (Text, Voice, Announcements, Qualifier Tour).
- #clubhouse is NOT opened to verified members (admins only until he says
  who it's for).
- #moderator-only stays mods-only (admins only until a moderator role is
  named).
- #new-members is verified-only (not one of the 3 open channels).
- Placement by handicap (2026-12-03: 5 or better places both tours,
  anything else places Accessible) is recorded on the gate profile.
  The bot used to also grant the matching Discord roles (Teams for
  everyone) at verification; since 2026-12-22 it grants NONE — admins
  assign league roles manually (Cayden). The role names below still
  drive this channel map for when an admin grants them.

Decisions are one of:
- "open"   — no overwrite; everyone can see it.
- a role name — deny View Channel for @everyone, allow it for that role.
- None     — deny View Channel for @everyone, allow nobody (admins still
             see it via the Administrator bypass).
- "skip"   — leave the channel/category exactly as it is (unknown names,
             and the 12 team channels, which keep their own overwrites).

The bot's own roles always get an explicit View Channel allow wherever an
overwrite is written, so the bot never locks itself out.
"""

import difflib


# League roles (already in the server, made by Cayden — verified live
# 2026-12-02: ProTour, Accessible, Teams at position 1). Admins assign
# them manually since 2026-12-22; the names still drive the channel map.
GATE_ROLE_NAMES = ("ProTour", "Accessible", "Teams")

# Tour values from the setup form -> role name and display label.
TOUR_ROLE = {"protour": "ProTour", "ggaccessible": "Accessible"}
TOUR_LABEL = {"protour": "ProTour", "ggaccessible": "GGAccessible"}

# Handicap bar for ProTour (Cayden, 2026-12-03): a 5 handicap or
# better gets both tours. Handicaps here are the Golf+ API's stored
# values — plus-handicaps come back negative (Alumec's +5.9 is -5.9),
# so "5 or better" is simply stored <= 5: -5.9, 0, +5 all qualify,
# +6 and up get Accessible only. No handicap on file also gets
# Accessible only (the better tour can't be proven).
PROTOUR_MAX_HANDICAP = 5


def tours_for_handicap(handicap) -> list[str]:
    """Tours a verified member is placed in from their Pro handicap."""
    if handicap is not None and handicap <= PROTOUR_MAX_HANDICAP:
        return ["protour", "ggaccessible"]
    return ["ggaccessible"]


# Timezones for the gate form (Cayden, 2026-12-03). Form v2 showed
# the common ones in a dropdown, with an optional "other timezone"
# box resolved against the full candidate list below (same list as
# the companion app's commonTimezones, plus UTC). Form v3 (Cayden,
# 2027-01-01) merged the pair into one typed box — the dropdown is
# gone, so this list now just documents the common zones; the typed
# box resolves against TIMEZONE_CANDIDATES.
GATE_TIMEZONE_OPTIONS = [
    ("America/Denver", "Mountain Time (Denver)"),
    ("America/Phoenix", "Arizona (Phoenix, no DST)"),
    ("America/Chicago", "Central Time (Chicago)"),
    ("America/New_York", "Eastern Time (New York)"),
    ("America/Los_Angeles", "Pacific Time (Los Angeles)"),
    ("America/Anchorage", "Alaska Time (Anchorage)"),
    ("Pacific/Honolulu", "Hawaii Time (Honolulu)"),
    ("America/Toronto", "Eastern Time (Toronto)"),
    ("America/Vancouver", "Pacific Time (Vancouver)"),
    ("America/Mexico_City", "Central Time (Mexico City)"),
    ("Europe/London", "London (GMT/BST)"),
    ("Europe/Paris", "Paris (CET)"),
    ("Europe/Berlin", "Berlin (CET)"),
    ("Asia/Tokyo", "Tokyo (JST)"),
    ("Australia/Sydney", "Sydney (AEST)"),
    ("Pacific/Auckland", "Auckland (NZST)"),
    ("UTC", "UTC"),
]
TIMEZONE_CANDIDATES = [
    "America/Denver", "America/Phoenix", "America/Chicago",
    "America/New_York", "America/Los_Angeles", "America/Anchorage",
    "Pacific/Honolulu", "America/Toronto", "America/Vancouver",
    "America/Mexico_City", "America/Sao_Paulo", "Europe/London",
    "Europe/Paris", "Europe/Berlin", "Europe/Amsterdam",
    "Europe/Madrid", "Europe/Rome", "Europe/Stockholm",
    "Europe/Athens", "Europe/Moscow", "Africa/Cairo", "Asia/Dubai",
    "Asia/Karachi", "Asia/Kolkata", "Asia/Bangkok", "Asia/Singapore",
    "Asia/Tokyo", "Asia/Seoul", "Asia/Shanghai", "Australia/Sydney",
    "Australia/Melbourne", "Pacific/Auckland", "UTC",
]
TIMEZONE_ALIASES = {
    "est": "America/New_York", "edt": "America/New_York",
    "cst": "America/Chicago", "cdt": "America/Chicago",
    "mst": "America/Denver", "mdt": "America/Denver",
    "pst": "America/Los_Angeles", "pdt": "America/Los_Angeles",
    "akst": "America/Anchorage", "akdt": "America/Anchorage",
    "hst": "Pacific/Honolulu",
    "gmt": "UTC", "utc": "UTC",
    "bst": "Europe/London",
    "cet": "Europe/Paris", "cest": "Europe/Paris",
    "jst": "Asia/Tokyo",
    "aest": "Australia/Sydney",
    "ist": "Asia/Kolkata",
    "nzst": "Pacific/Auckland",
    "uk": "Europe/London", "england": "Europe/London",
    "nyc": "America/New_York", "ny": "America/New_York",
    "la": "America/Los_Angeles",
}


def _norm_zone(text: str) -> str:
    return " ".join(
        text.strip().lower()
        .replace("_", " ").replace("-", " ").replace("/", " ").split())


def resolve_timezone(text) -> str | None:
    """Best-guess IANA timezone for free text, or None.

    Exact IANA names, common abbreviations, city names, then a
    typo-tolerant close match against the known zones. Pure function.
    """
    if not text or not text.strip():
        return None
    raw = text.strip()
    for zone in TIMEZONE_CANDIDATES:
        if raw.lower() == zone.lower():
            return zone
    norm = _norm_zone(raw)
    if norm in TIMEZONE_ALIASES:
        return TIMEZONE_ALIASES[norm]
    by_name = {}
    for zone in TIMEZONE_CANDIDATES:
        by_name.setdefault(_norm_zone(zone.split("/")[-1]), zone)
        by_name.setdefault(_norm_zone(zone), zone)
    if norm in by_name:
        return by_name[norm]
    matches = difflib.get_close_matches(norm, list(by_name), n=1, cutoff=0.8)
    if matches:
        return by_name[matches[0]]
    return None

# Channels a brand-new member can see before verifying.
OPEN_CHANNEL_NAMES = frozenset({"start-here", "server-rules", "gga-profile-setup"})

# The 12 team channels keep their own role locks (see make_team_roles.py);
# the gate never touches them.
TEAM_CHANNEL_NAMES = frozenset({
    "packers", "cowboys", "bears", "vikings", "49ers", "rams",
    "colts", "ravens", "dolphins", "bills", "browns", "raiders",
})

# Category name (as laid out by remap_server.py) -> gate decision.
CATEGORY_DECISIONS = {
    "🏢 Clubhouse": None,          # closed to all verified members
    "⛳ Welcome": "open",          # start-here / server-rules / setup stay open
    "🏌️ ProTour": "ProTour",
    "📝 Text channels": "Teams",
    "🎙️ Voice Channels": "Teams",
    "📣 Announcements": "Teams",
    "🏌️ GGAccessible": "Accessible",
    "⛳ GGA Teams": "Teams",
    "GGA Qualifier Tour": "Teams",
}

# Channel-level exceptions to the category decision.
CHANNEL_EXCEPTIONS = {
    "new-members": "Teams",        # in open Welcome, but verified-only
    "moderator-only": None,        # in Teams-gated Announcements, mods-only
    "gate-status": "skip",         # the gate cog manages its own admin locks
}

# The live gate-status board: a #gate-status channel the bot posts and
# keeps updated (Cayden, 2026-12-02). Admins only — the cog writes its own
# locks (see gate.py); setup_gate.py leaves the channel alone ("skip").
GATE_STATUS_CHANNEL_NAME = "gate-status"
GATE_STATUS_CATEGORY_NAME = "⛳ Welcome"
# A signup counts as "new" for this many days after first verifying.
GATE_STATUS_NEW_DAYS = 3
# Roles that can see the board channel (when the role exists in the guild).
GATE_STATUS_ADMIN_ROLES = ("Tournament Admin", "Admin", "Tournament Director")

GATE_BUTTON_CUSTOM_ID = "gate:verify"
GATE_BUTTON_LABEL = "Complete your profile"

GATE_MESSAGE_TEXT = (
    "**Welcome to Alpenglow VGC!** ⛳\n\n"
    "To see the rest of the server, verify your Golf+ account:\n"
    "1. Tap **Complete your profile** below.\n"
    "2. Enter your Golf+ username exactly as it appears in-game.\n"
    "3. Tell us your first name, where you heard about us, your age, "
    "and your timezone.\n\n"
    "The bot checks the name against Golf+ — your handicap decides "
    "your tours: 5 or better gets ProTour and Accessible, anything "
    "else gets Accessible. An admin will assign your league roles. "
    "No password needed, nothing is posted publicly."
)


# Guilds the gate serves (Cayden, 2026-12-04: GGA dry run). The module-level
# names above are the Alpenglow config — the cog and the existing tests
# keep using them unchanged. A guild's config is one dict (see
# _alpenglow_config); setup_gate.py picks it with --guild, and the cog
# will pick it by interaction.guild.id before the GGA button goes live.
ALPENGLOW_GUILD_ID = "1552784688576466994"
GGA_GUILD_ID = "1494041887022121023"


def _alpenglow_config():
    """The Alpenglow values above, as one dict — the shape get_config
    returns for every guild."""
    return {
        "guild_id": ALPENGLOW_GUILD_ID,
        "guild_name": "AlpenglowVGC",
        "gate_role_names": GATE_ROLE_NAMES,
        "tour_role": TOUR_ROLE,
        "tour_label": TOUR_LABEL,
        "category_decisions": CATEGORY_DECISIONS,
        "channel_exceptions": CHANNEL_EXCEPTIONS,
        "open_channel_names": OPEN_CHANNEL_NAMES,
        "team_channel_names": TEAM_CHANNEL_NAMES,
        "gate_button_label": GATE_BUTTON_LABEL,
        "gate_button_custom_id": GATE_BUTTON_CUSTOM_ID,
        "gate_message_text": GATE_MESSAGE_TEXT,
        "gate_status_channel_name": GATE_STATUS_CHANNEL_NAME,
        "gate_status_category_name": GATE_STATUS_CATEGORY_NAME,
        "gate_status_new_days": GATE_STATUS_NEW_DAYS,
        "gate_status_admin_roles": GATE_STATUS_ADMIN_ROLES,
    }


ALPENGLOW_CONFIG = _alpenglow_config()

# GGA's gate map (Cayden, 2026-12-04 — same map as Alpenglow, but the
# ProTour role is named "Pro" here, and the board's admin role is "admin"
# (lowercase — GGA has no Tournament Admin / Tournament Director roles).
# Category names are the API listing's exact strings (2026-12-03); the dry
# run validates them — a name that doesn't match shows as "skip" in the
# plan. The locked channels (clubhouse, moderator-only, the 12 team
# channels) are "skip": the bot can't see them, so the setup never
# touches them.
GGA_CONFIG = {
    "guild_id": GGA_GUILD_ID,
    "guild_name": "Golf Geeks Association",
    "gate_role_names": ("Pro", "Accessible", "Teams"),
    "tour_role": {"protour": "Pro", "ggaccessible": "Accessible"},
    "tour_label": {"protour": "Pro", "ggaccessible": "GGAccessible"},
    "category_decisions": {
        "🏢 Clubhouse": None,
        "⛳ Welcome": "open",
        "🏌️ProTour": "Pro",
        "📝 Text channels": "Teams",
        "🎙️Voice Channels": "Teams",
        # Exact bytes from the API (2026-12-04 repr): Announcements is the
        # LOUDSPEAKER U+1F4E2, not the megaphone U+1F4E3; GGAccessible's
        # golfer is the ZWJ sequence U+1F3CC U+FE0F U+200D U+2642 U+FE0F.
        # Both look identical to the wrong ones — don't "fix" by eye.
        "📢 Announcements": "Teams",
        "🏌️‍♂️ GGAccessible": "Accessible",
        "⛳ GGA Teams": "Teams",
        "GGA Qualifier Tour": "Teams",
    },
    "channel_exceptions": {
        "new-members": "Teams",
        "moderator-only": None,
        "gate-status": "skip",
        # Cayden 2026-12-04: protour-hall-of-fame stays open to everyone.
        # Discord refuses to hide it (onboarding channel, code 350003),
        # so the gate leaves it alone instead of failing on it.
        "protour-hall-of-fame": "open",
        # Cayden 2026-12-04 (reversing the remove-from-onboarding call):
        # these three are onboarding channels too — leave them open.
        "protour-settings": "open",
        "protour-schedule": "open",
        "protour-trophy-case": "open",
    },
    "open_channel_names": OPEN_CHANNEL_NAMES,
    "team_channel_names": TEAM_CHANNEL_NAMES,
    "gate_button_label": GATE_BUTTON_LABEL,
    "gate_button_custom_id": GATE_BUTTON_CUSTOM_ID,
    "gate_message_text": (
        "**Welcome to GGA!** ⛳\n\n"
        "To see the rest of the server, verify your Golf+ account:\n"
        "1. Tap **Complete your profile** below.\n"
        "2. Enter your Golf+ username exactly as it appears in-game.\n"
        "3. Tell us your first name, where you heard about us, your age, "
        "and your timezone.\n\n"
        "The bot checks the name against Golf+ — your handicap decides "
        "your tours: 5 or better gets Pro and Accessible, anything "
        "else gets Accessible. An admin will assign your league roles. "
        "No password needed, nothing is posted publicly."
    ),
    "gate_status_channel_name": GATE_STATUS_CHANNEL_NAME,
    "gate_status_category_name": GATE_STATUS_CATEGORY_NAME,
    "gate_status_new_days": GATE_STATUS_NEW_DAYS,
    "gate_status_admin_roles": ("admin",),
}

GATE_CONFIGS = {ALPENGLOW_GUILD_ID: ALPENGLOW_CONFIG,
                GGA_GUILD_ID: GGA_CONFIG}


def get_config(guild_id):
    """The gate config for a guild id (str or int). Raises ValueError for
    a guild the gate doesn't serve — the cog must not run the gate there."""
    try:
        return GATE_CONFIGS[str(guild_id)]
    except KeyError:
        raise ValueError(f"no gate config for guild {guild_id}")


def role_for_category(category_name: str, config=None):
    """Gate decision for a category: "open", a role name, None, or "skip".
    config is a get_config() dict; None means the Alpenglow config."""
    cfg = config or ALPENGLOW_CONFIG
    return cfg["category_decisions"].get(category_name, "skip")


def role_for_channel(channel_name: str, category_decision, config=None):
    """Gate decision for a channel, given its category's decision.
    config is a get_config() dict; None means the Alpenglow config."""
    cfg = config or ALPENGLOW_CONFIG
    if channel_name in cfg["team_channel_names"]:
        return "skip"
    if channel_name in cfg["channel_exceptions"]:
        return cfg["channel_exceptions"][channel_name]
    return category_decision


def roles_for_tours(tours, config=None):
    """Roles a verified member gets for the tour(s) they're placed in.

    Always includes Teams (every verified member gets it); Pro and/or
    Accessible for the placed tours, in GATE_ROLE_NAMES order.
    config is a get_config() dict; None means the Alpenglow config.
    """
    cfg = config or ALPENGLOW_CONFIG
    picked = {cfg["tour_role"][t] for t in (tours or []) if t in cfg["tour_role"]}
    picked.add("Teams")
    return [r for r in cfg["gate_role_names"] if r in picked]
