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
- Every verified member gets the Teams role, plus Pro and/or Accessible
  for the tour(s) they picked. Once verified, a member keeps their roles.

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
# Roles the gate hands out (already in the server, made by Cayden —
# verified live 2026-12-02: ProTour, Accessible, Teams at position 1).
GATE_ROLE_NAMES = ("ProTour", "Accessible", "Teams")

# Tour values from the setup form -> role name and display label.
TOUR_VALUES = ("protour", "ggaccessible")
TOUR_ROLE = {"protour": "ProTour", "ggaccessible": "Accessible"}
TOUR_LABEL = {"protour": "ProTour", "ggaccessible": "GGAccessible"}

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
    "3. Pick your tour — ProTour, GGAccessible, or both.\n\n"
    "The bot checks the name against Golf+ and hands you your roles. "
    "No password needed, nothing is posted publicly."
)


def role_for_category(category_name: str):
    """Gate decision for a category: "open", a role name, None, or "skip"."""
    return CATEGORY_DECISIONS.get(category_name, "skip")


def role_for_channel(channel_name: str, category_decision):
    """Gate decision for a channel, given its category's decision."""
    if channel_name in TEAM_CHANNEL_NAMES:
        return "skip"
    if channel_name in CHANNEL_EXCEPTIONS:
        return CHANNEL_EXCEPTIONS[channel_name]
    return category_decision


def roles_for_tours(tours) -> list[str]:
    """Roles a verified member gets for the tour(s) they picked.

    Always includes Teams (every verified member gets it); Pro and/or
    Accessible for the picked tours, in GATE_ROLE_NAMES order.
    """
    picked = {TOUR_ROLE[t] for t in (tours or []) if t in TOUR_ROLE}
    picked.add("Teams")
    return [r for r in GATE_ROLE_NAMES if r in picked]


def validate_tours(tours) -> list[str] | None:
    """Cleaned tour list (protour/ggaccessible, at least one), or None."""
    cleaned = [t for t in (tours or []) if t in TOUR_VALUES]
    return cleaned or None
