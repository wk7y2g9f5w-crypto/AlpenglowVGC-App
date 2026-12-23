"""Inventory-only newcomer lockdown report for GGA (Cayden, 2026-12-22).

Goal: newcomers (@everyone only, no roles) should see ONLY the Welcome
category (start-here, server-rules, gga-profile-setup) and should not be
able to type in ANY channel. Verified members keep access through their
league roles (GGA gate roles: Pro, Accessible, Teams).

The default run is a dry run: read-only Discord REST GETs, the current
permission state in a compact form, and an APPLY PREVIEW. It makes ZERO
writes. --apply performs the lockdown Cayden approved on 2026-12-22
after seeing the live inventory: VIEW hides only (he explicitly skipped
all Send changes) — a channel-level @everyone View deny on exactly the
6 channels in APPLY_TARGETS below, and nothing else. For each target
the apply re-verifies the live state first (skipping loudly if it has
changed materially since the inventory), changes ONLY the View bit on
the @everyone overwrite (every other allow/deny bit is preserved), and
re-reads the channels afterwards to verify the result. Each channel's
write is isolated: a Discord refusal is recorded as FAILED for that
channel and the rest still run (the first live apply died outright on
a 400/350003). Targets referenced by the guild's onboarding config —
which Discord requires to stay readable by @everyone — are detected
in a pre-check before any writes and skipped as BLOCKED-BY-ONBOARDING.

Usage (from the Render Shell, where DISCORD_TOKEN is an env var), with
this file in bot/ next to setup_gate.py:
    cd /opt/render/project/src/bot
    python3 newcomer_lockdown.py              # inventory + apply preview
    python3 newcomer_lockdown.py --apply      # applies the 6 View denies
    python3 newcomer_lockdown.py --revert     # undo the 2 hides that landed

--revert (Cayden's ruling, 2026-12-23: "Just revert it back to what it
was. We can try later."): of the 6 apply targets, only 2 writes ever
landed — #teams-standings and #server-hub (the 4 ProTour channels were
refused by Discord over onboarding and never changed; onboarding itself
was never modified). --revert restores exactly those two channels'
@everyone overwrites to their pre-lockdown state and nothing else:
#teams-standings back to allow=View / deny=Send, and #server-hub back
to having no @everyone overwrite at all.

Conventions (same as setup_gate.py):
- Pure REST via setup_gate.api() — custom User-Agent + 429 retry; the
  token comes from the DISCORD_TOKEN env var (bot/.env locally is stale).
- "Effective" overwrite for a target = the channel's own entry when it
  has one, else its category's entry (setup_gate.effective_entry).
- A channel is "synced" when its overwrite list matches its category's
  exactly (same ids/allow/deny, order-insensitive); otherwise "custom".

IMPORTANT CAVEAT (learned 2026-12-04): Discord's List Guild Channels
endpoint only returns channels the BOT can view. Locked channels the bot
cannot view (e.g. clubhouse / moderator-only / team channels) will NOT
appear below — a missing channel is NOT proof it is gone. The counts in
this report are counts of what the bot can see, nothing more.
"""
import argparse
import json
import sys

import setup_gate as sg
from src import gate_config as gc

GUILD_ID = gc.GGA_GUILD_ID
CFG = gc.get_config(GUILD_ID)
LEAGUE_ROLE_NAMES = tuple(CFG["gate_role_names"])  # ("Pro", "Accessible", "Teams")

VIEW_CHANNEL = 1 << 10
SEND_MESSAGES = 1 << 11

TYPE_CATEGORY = 4
# Channel types where "can type / send" is meaningful.
TEXT_CAPABLE_TYPES = {0, 2, 5, 13, 15, 16}
TYPE_LABEL = {0: "text", 2: "voice", 4: "category", 5: "news",
              13: "stage", 15: "forum", 16: "media"}


# ---------------------------------------------------------------- bits

def bit_state(entry, bit):
    """Tri-state for one permission bit in an overwrite entry:
    '+' allowed, '-' denied (deny wins if both), '=' neither, '.' no entry."""
    if not entry:
        return "."
    allow = int(entry.get("allow", "0")) & bit
    deny = int(entry.get("deny", "0")) & bit
    if deny:
        return "-"
    if allow:
        return "+"
    return "="


def base_state(role, bit):
    """'+'/'-' for a bit in a role's base (guild-level) permissions."""
    return "+" if int(role.get("permissions", "0")) & bit else "-"


def effective_everyone_state(entry, everyone_role, bit):
    """Effective @everyone state for a bit: base permissions, with the
    effective overwrite applied on top (deny wins, then allow)."""
    if entry:
        if int(entry.get("deny", "0")) & bit:
            return "-"
        if int(entry.get("allow", "0")) & bit:
            return "+"
    return base_state(everyone_role, bit)


def overwrites_key(overwrites):
    return sorted((o.get("id"), int(o.get("type", 0)),
                   str(o.get("allow", "0")), str(o.get("deny", "0")))
                  for o in overwrites or [])


def is_synced(chan, parent):
    if parent is None:
        return None  # no category to sync with
    return overwrites_key(chan.get("permission_overwrites")) == \
        overwrites_key(parent.get("permission_overwrites"))


def clean(name):
    return " ".join(str(name).replace("|", "/").split())


def role_overwrite_summary(overwrites, role_by_id):
    """Compact 'Name:Vx/Sy; ...' for every role overwrite (type 0,
    excluding @everyone). '.' bits mean the entry says nothing about
    that permission."""
    parts = []
    for o in overwrites or []:
        if int(o.get("type", 0)) != 0 or o.get("id") == GUILD_ID:
            continue
        role = role_by_id.get(o.get("id"))
        name = clean(role["name"]) if role else f"role {o.get('id')}"
        parts.append(f"{name}:V{bit_state(o, VIEW_CHANNEL)}"
                     f"/S{bit_state(o, SEND_MESSAGES)}")
    return "; ".join(parts) if parts else "-"


def explicit_view_allows(chan, parent, role_by_id):
    """Names of roles whose EFFECTIVE overwrite explicitly allows View
    Channel (allow set, deny not set) for this channel."""
    out = []
    cat_ow = (parent or {}).get("permission_overwrites")
    for rid, role in role_by_id.items():
        if rid == GUILD_ID:
            continue
        entry = sg.effective_entry(chan.get("permission_overwrites"),
                                   cat_ow, rid)
        if sg.view_allowed(entry):
            out.append(clean(role["name"]))
    return out


def league_view_status(chan, parent, role_by_name):
    """(allowed, missing) league-role names by explicit effective View."""
    cat_ow = (parent or {}).get("permission_overwrites")
    allowed, missing = [], []
    for name in LEAGUE_ROLE_NAMES:
        role = role_by_name.get(name)
        entry = None
        if role:
            entry = sg.effective_entry(chan.get("permission_overwrites"),
                                       cat_ow, role["id"])
        (allowed if sg.view_allowed(entry) else missing).append(name)
    return allowed, missing


# ------------------------------------------------------- apply phase
# Cayden's ruling (2026-12-22): apply VIEW hides only — no Send changes
# anywhere. The live inventory found exactly these 6 channels where
# @everyone can still effectively view outside the Welcome category.
# Each entry: (channel id, label, role names whose explicit View allow
# must still be present at apply time — from the inventory).
APPLY_TARGETS = [
    ("1494897086649336068", "#protour-hall-of-fame", ("Pro", "TourGuide")),
    ("1494896882395119748", "#protour-trophy-case", ("Pro", "TourGuide")),
    ("1494895787124195368", "#protour-schedule", ("Pro", "TourGuide")),
    ("1494895082112028784", "#protour-settings", ("Pro", "TourGuide")),
    ("1576284300385460265", "#teams-standings", ("Teams", "TourGuide")),
    # No category and no league-role View allow: denying @everyone View
    # leaves this channel visible to admins only (noted in the output).
    ("1569501816553738336", "#server-hub", ()),
]


def check_target(chan, parent, role_by_name, everyone_role, expected):
    """Re-verify one apply target against LIVE state. Returns
    (status, detail): 'ready' (safe to apply), 'already' (@everyone
    View already effectively denied — idempotent no-op), or 'skip'
    (state changed materially since the inventory — do NOT apply)."""
    if chan is None:
        return ("skip", "channel is not in the bot-visible channel list "
                        "— its state cannot be verified, NOT touching it")
    cat_ow = (parent or {}).get("permission_overwrites")
    chan_ow = chan.get("permission_overwrites")
    everyone_entry = sg.effective_entry(chan_ow, cat_ow, GUILD_ID)
    if effective_everyone_state(everyone_entry, everyone_role,
                                VIEW_CHANNEL) == "-":
        return ("already", "@everyone View is already effectively denied")
    for name in expected:
        role = role_by_name.get(name)
        entry = None
        if role:
            entry = sg.effective_entry(chan_ow, cat_ow, role["id"])
        if not sg.view_allowed(entry):
            return ("skip", f"expected View allow for role '{name}' is "
                            f"no longer present — state changed since "
                            f"the inventory, NOT applying blind")
    return ("ready", "")


def discord_message(err):
    """Best-effort human-readable message from a Discord ApiError: the
    JSON body's 'message' (with its Discord error code when present),
    falling back to the exception text."""
    try:
        parsed = json.loads(err.body or "")
        if isinstance(parsed, dict) and parsed.get("message"):
            if parsed.get("code") is not None:
                return (f"{parsed['message']} "
                        f"(Discord code {parsed['code']})")
            return parsed["message"]
    except (ValueError, TypeError, AttributeError):
        pass
    return str(err)


def onboarding_channel_ids():
    """Channel IDs referenced by the guild's onboarding config:
    default_channel_ids plus every prompt option's channel_ids.
    Discord requires those channels to stay readable by @everyone
    (a View deny is refused with 400, code 350003). Returns
    (ids, None) on success, or (None, error text) if the GET fails —
    the caller then continues WITHOUT the pre-check."""
    try:
        ob = sg.api("GET", f"/guilds/{GUILD_ID}/onboarding")
    except sg.ApiError as e:
        return None, discord_message(e)
    ids = set(ob.get("default_channel_ids") or [])
    for prompt in ob.get("prompts") or []:
        for opt in prompt.get("options") or []:
            ids.update(opt.get("channel_ids") or [])
    return ids, None


def apply_mode():
    print("GGA NEWCOMER LOCKDOWN — APPLY (View hides only; NO Send "
          "changes anywhere)")
    print(f"Guild: Golf Geeks Association ({GUILD_ID})")
    roles = sg.api("GET", f"/guilds/{GUILD_ID}/roles")
    channels = sg.api("GET", f"/guilds/{GUILD_ID}/channels")
    role_by_id = {r["id"]: r for r in roles}
    role_by_name = {r["name"]: r for r in roles}
    everyone_role = role_by_id.get(GUILD_ID, {"permissions": "0"})
    cat_by_id = {c["id"]: c for c in channels if c["type"] == TYPE_CATEGORY}
    chan_by_id = {c["id"]: c for c in channels}

    # Onboarding pre-check (BEFORE any writes): Discord refuses to
    # hide a channel its onboarding config references (400, code
    # 350003 — the first live apply died on exactly that). Targets on
    # the onboarding list are reported up front and skipped without a
    # PUT. If the GET itself fails, continue WITHOUT the pre-check and
    # rely on the per-channel error isolation below — do not crash.
    ob_ids, ob_err = onboarding_channel_ids()
    if ob_err is not None:
        print(f"  WARNING onboarding pre-check failed ({ob_err}) — "
              f"continuing WITHOUT it; per-channel errors will be "
              f"reported individually")
        ob_ids = set()
    ob_blocked = [label for cid, label, _ in APPLY_TARGETS
                  if cid in ob_ids]
    if ob_blocked:
        print(f"  Onboarding references {len(ob_ids)} channel(s); "
              f"{len(ob_blocked)} apply target(s) are on that list "
              f"and will be SKIPPED (see BLOCKED lines below)")

    outcomes = {}
    for cid, label, expected in APPLY_TARGETS:
        if cid in ob_ids:
            print(f"  BLOCKED {label} [{cid}]: BLOCKED-BY-ONBOARDING "
                  f"— Discord requires onboarding channels to stay "
                  f"readable by @everyone; an admin must remove this "
                  f"channel from Server Settings → Onboarding before "
                  f"it can be hidden. Skipped — no write attempted.")
            outcomes[cid] = "blocked"
            continue
        chan = chan_by_id.get(cid)
        parent = cat_by_id.get((chan or {}).get("parent_id") or "")
        status, detail = check_target(chan, parent, role_by_name,
                                      everyone_role, expected)
        if status != "ready":
            print(f"  {status.upper():7} {label} [{cid}]: {detail}")
            outcomes[cid] = status
            continue
        # Build the new @everyone overwrite from the EFFECTIVE entry so
        # every other allow/deny bit already in force (e.g. the Send
        # denies on #teams-standings / #protour-trophy-case) survives;
        # change ONLY the View bit: clear the allow, set the deny.
        cat_ow = (parent or {}).get("permission_overwrites")
        entry = sg.effective_entry(chan.get("permission_overwrites"),
                                   cat_ow, GUILD_ID)
        allow = int(entry.get("allow", "0")) if entry else 0
        deny = int(entry.get("deny", "0")) if entry else 0
        allow &= ~VIEW_CHANNEL
        deny |= VIEW_CHANNEL
        try:
            sg.api("PUT", f"/channels/{cid}/permissions/{GUILD_ID}",
                   {"allow": str(allow), "deny": str(deny), "type": 0})
        except sg.ApiError as e:
            print(f"  FAILED  {label} [{cid}]: Discord refused the "
                  f"write — {discord_message(e)} — continuing with "
                  f"the remaining channels")
            outcomes[cid] = "failed"
            continue
        note = (" — no league-role View allow, so it is now visible "
                "to admins only" if not expected else "")
        print(f"  APPLIED {label} [{cid}]: @everyone View denied "
              f"(allow={allow} deny={deny}; all other bits preserved)"
              f"{note}")
        outcomes[cid] = "applied"

    # Verify: re-read the channels and confirm the end state.
    print("\nVERIFICATION (re-read after writes):")
    channels = sg.api("GET", f"/guilds/{GUILD_ID}/channels")
    cat_by_id = {c["id"]: c for c in channels if c["type"] == TYPE_CATEGORY}
    chan_by_id = {c["id"]: c for c in channels}
    ok = True
    for cid, label, expected in APPLY_TARGETS:
        chan = chan_by_id.get(cid)
        if chan is None:
            print(f"  FAIL    {label} [{cid}]: channel no longer visible "
                  f"to the bot — cannot verify")
            ok = False
            continue
        parent = cat_by_id.get(chan.get("parent_id") or "")
        cat_ow = (parent or {}).get("permission_overwrites")
        chan_ow = chan.get("permission_overwrites")
        everyone_entry = sg.effective_entry(chan_ow, cat_ow, GUILD_ID)
        eff_v = effective_everyone_state(everyone_entry, everyone_role,
                                         VIEW_CHANNEL)
        role_bits = []
        roles_ok = True
        for name in expected:
            role = role_by_name.get(name)
            entry = None
            if role:
                entry = sg.effective_entry(chan_ow, cat_ow, role["id"])
            good = sg.view_allowed(entry)
            roles_ok = roles_ok and good
            role_bits.append(f"{name}:{'OK' if good else 'MISSING'}")
        roles_txt = (f"role View allows intact ({', '.join(role_bits)})"
                     if expected else
                     "no league-role View allow (admin-only visible)")
        good = eff_v == "-" and roles_ok
        ok = ok and good
        print(f"  {'OK     ' if good else 'FAIL   '} {label} [{cid}]: "
              f"@everyone effective View = '{eff_v}'; {roles_txt}")
    skipped = [label for cid, label, _ in APPLY_TARGETS
               if outcomes.get(cid) == "skip"]
    if skipped:
        print(f"\nSKIPPED (state changed since inventory — resolve "
              f"manually): {', '.join(skipped)}")
    failed = [label for cid, label, _ in APPLY_TARGETS
              if outcomes.get(cid) == "failed"]
    if failed:
        print(f"\nFAILED (Discord refused the write — see FAILED "
              f"lines above): {', '.join(failed)}")
    blocked = [label for cid, label, _ in APPLY_TARGETS
               if outcomes.get(cid) == "blocked"]
    if blocked:
        print(f"\nBLOCKED-BY-ONBOARDING (an admin must remove these "
              f"from Server Settings → Onboarding, then rerun): "
              f"{', '.join(blocked)}")
    # Exit 0 only when ALL 6 targets reached the desired state — any
    # skip, refusal, or onboarding block keeps the exit non-zero.
    ok = ok and not (skipped or failed or blocked)
    print("\nApply run complete." if ok else
          "\nApply run finished WITH PROBLEMS — see FAIL/SKIPPED lines "
          "above.")
    return 0 if ok else 1


# ------------------------------------------------------- revert phase
# Cayden's ruling (2026-12-23): revert the lockdown to what it was; the
# rest can be tried later. Only TWO of the 6 apply writes ever landed
# (the 4 ProTour channels were blocked by onboarding and never
# changed), so the revert restores exactly these two @everyone
# overwrites to their pre-lockdown state (from the 2026-12-22 live
# inventory) and touches nothing else:
#   #teams-standings — its own @everyone entry was allow View (1024) /
#     deny Send (2048) ("Eow:V+/S-"); the lockdown PUT replaced it with
#     a View deny. Revert PUTs the original entry back; the channel's
#     role overwrites (Teams/TourGuide) are not touched.
#   #server-hub — it had NO @everyone overwrite at all ("Eow:V./S.");
#     the lockdown PUT created one. Revert DELETEs that entry.
REVERT_TARGETS = [
    ("1576284300385460265", "#teams-standings", "put",
     VIEW_CHANNEL, SEND_MESSAGES),
    ("1569501816553738336", "#server-hub", "delete", None, None),
]


def own_everyone_entry(chan):
    """The channel's OWN @everyone overwrite entry (not the
    category-effective one) — the entry a channel-level PUT/DELETE
    operates on. None when the channel has no @everyone entry."""
    for o in chan.get("permission_overwrites") or []:
        if o.get("id") == GUILD_ID and int(o.get("type", 0)) == 0:
            return o
    return None


def describe_entry(entry):
    if entry is None:
        return "no @everyone overwrite entry"
    return (f"@everyone overwrite allow={entry.get('allow', '0')} "
            f"deny={entry.get('deny', '0')} "
            f"(V{bit_state(entry, VIEW_CHANNEL)}"
            f"/S{bit_state(entry, SEND_MESSAGES)})")


def revert_target_reached(chan, mode, want_allow, want_deny):
    """True when the channel's own @everyone entry already matches the
    pre-lockdown state the revert restores."""
    entry = own_everyone_entry(chan)
    if mode == "delete":
        return entry is None
    if entry is None:
        return False
    return (int(entry.get("allow", "0")) == want_allow
            and int(entry.get("deny", "0")) == want_deny)


def revert_mode():
    print("GGA NEWCOMER LOCKDOWN — REVERT (restore the 2 @everyone "
          "overwrites the lockdown changed; nothing else)")
    print(f"Guild: Golf Geeks Association ({GUILD_ID})")
    channels = sg.api("GET", f"/guilds/{GUILD_ID}/channels")
    chan_by_id = {c["id"]: c for c in channels}

    outcomes = {}
    for cid, label, mode, want_allow, want_deny in REVERT_TARGETS:
        chan = chan_by_id.get(cid)
        if chan is None:
            print(f"  FAILED  {label} [{cid}]: channel is not in the "
                  f"bot-visible channel list — its state cannot be "
                  f"verified, NOT touching it")
            outcomes[cid] = "failed"
            continue
        print(f"  CURRENT {label} [{cid}]: "
              f"{describe_entry(own_everyone_entry(chan))}")
        if revert_target_reached(chan, mode, want_allow, want_deny):
            print(f"  ALREADY {label} [{cid}]: already in the "
                  f"pre-lockdown state — no write")
            outcomes[cid] = "already"
            continue
        try:
            if mode == "put":
                sg.api("PUT", f"/channels/{cid}/permissions/{GUILD_ID}",
                       {"allow": str(want_allow), "deny": str(want_deny),
                        "type": 0})
                action = (f"@everyone overwrite restored to "
                          f"allow={want_allow} deny={want_deny} "
                          f"(View allow, Send deny)")
            else:
                sg.api("DELETE",
                       f"/channels/{cid}/permissions/{GUILD_ID}")
                action = "@everyone overwrite deleted (back to none)"
        except sg.ApiError as e:
            print(f"  FAILED  {label} [{cid}]: Discord refused the "
                  f"write — {discord_message(e)} — continuing with "
                  f"the remaining channels")
            outcomes[cid] = "failed"
            continue
        print(f"  REVERTED {label} [{cid}]: {action}")
        outcomes[cid] = "reverted"

    # Verify: re-read the channels and confirm the restored state.
    print("\nVERIFICATION (re-read after writes):")
    channels = sg.api("GET", f"/guilds/{GUILD_ID}/channels")
    chan_by_id = {c["id"]: c for c in channels}
    ok = True
    for cid, label, mode, want_allow, want_deny in REVERT_TARGETS:
        chan = chan_by_id.get(cid)
        if chan is None:
            print(f"  FAIL    {label} [{cid}]: channel no longer "
                  f"visible to the bot — cannot verify")
            ok = False
            continue
        entry = own_everyone_entry(chan)
        if mode == "delete":
            good = entry is None
            detail = ("no @everyone overwrite entry"
                      if good else describe_entry(entry))
        else:
            good = (entry is not None
                    and bool(int(entry.get("allow", "0")) & VIEW_CHANNEL)
                    and bool(int(entry.get("deny", "0")) & SEND_MESSAGES)
                    and not int(entry.get("deny", "0")) & VIEW_CHANNEL)
            detail = describe_entry(entry)
        ok = ok and good
        print(f"  {'OK     ' if good else 'FAIL   '} {label} [{cid}]: "
              f"{detail}")
    ok = ok and all(v in ("reverted", "already")
                    for v in outcomes.values())
    print("\nRevert complete — both channels are back to their "
          "pre-lockdown state." if ok else
          "\nRevert finished WITH PROBLEMS — see FAIL lines above.")
    return 0 if ok else 1


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(
        description="GGA newcomer-lockdown inventory (read-only).")
    modes = ap.add_mutually_exclusive_group()
    modes.add_argument("--apply", action="store_true",
                       help="apply the 6 @everyone View denies listed "
                            "in the preview (Cayden's 2026-12-22 ruling)")
    modes.add_argument("--revert", action="store_true",
                       help="restore the 2 @everyone overwrites the "
                            "lockdown actually changed (#teams-standings "
                            "and #server-hub) to their pre-lockdown state "
                            "(Cayden's 2026-12-23 ruling)")
    args = ap.parse_args()
    if args.revert:
        return revert_mode()
    if args.apply:
        return apply_mode()

    guild = sg.api("GET", f"/guilds/{GUILD_ID}")
    roles = sg.api("GET", f"/guilds/{GUILD_ID}/roles")
    channels = sg.api("GET", f"/guilds/{GUILD_ID}/channels")

    role_by_id = {r["id"]: r for r in roles}
    role_by_name = {r["name"]: r for r in roles}
    everyone_role = role_by_id.get(GUILD_ID, {"permissions": "0"})

    categories = sorted((c for c in channels if c["type"] == TYPE_CATEGORY),
                        key=lambda c: (c.get("position", 0), c["name"]))
    cat_by_id = {c["id"]: c for c in categories}
    regular = [c for c in channels if c["type"] != TYPE_CATEGORY]
    regular.sort(key=lambda c: (
        (cat_by_id.get(c.get("parent_id") or "") or {}).get("position", 999),
        c.get("position", 0), c["name"]))

    welcome_cat = next(
        (c for c in categories
         if gc.role_for_category(c["name"], CFG) == "open"
         and "welcome" in c["name"].lower()),
        next((c for c in categories if "welcome" in c["name"].lower()), None))

    print(f"GGA NEWCOMER LOCKDOWN — INVENTORY + APPLY PREVIEW (no writes)")
    print(f"Guild: {clean(guild.get('name', '?'))} ({GUILD_ID})")
    print(f"Bot can see: {len(categories)} categories, {len(regular)} "
          f"channels, {len(roles)} roles.")
    print("CAVEAT: Discord only lists channels the bot can VIEW. Locked "
          "channels the bot cannot view are missing from this report — "
          "missing is not proof a channel is gone.")
    print("Legend: V=View Channel, S=Send Messages; + allow, - deny, "
          "= overwrite silent, . no overwrite entry. Eow = @everyone "
          "overwrite, Eeff = @everyone effective (base + overwrite).")
    print(f"League roles checked: {', '.join(LEAGUE_ROLE_NAMES)}")
    print("Roles (base permissions):")
    for r in sorted(roles, key=lambda r: -int(r.get("position", 0))):
        tag = " (@everyone)" if r["id"] == GUILD_ID else ""
        print(f"  {clean(r['name'])}{tag} [{r['id']}] base "
              f"V{base_state(r, VIEW_CHANNEL)}/S{base_state(r, SEND_MESSAGES)}")

    role_allow_critical = []   # (label, detail)
    segmentation_notes = []    # (label, missing roles)

    def everyone_bits(obj, parent=None):
        entry = sg.effective_entry(obj.get("permission_overwrites"),
                                   (parent or {}).get(
                                       "permission_overwrites"),
                                   GUILD_ID)
        ow = (f"V{bit_state(entry, VIEW_CHANNEL)}"
              f"/S{bit_state(entry, SEND_MESSAGES)}")
        eff_v = effective_everyone_state(entry, everyone_role, VIEW_CHANNEL)
        eff_s = effective_everyone_state(entry, everyone_role, SEND_MESSAGES)
        return ow, eff_v, eff_s

    print("\nINVENTORY (one line per channel; categories as CAT lines):")
    for cat in categories:
        in_welcome = welcome_cat is not None and cat["id"] == welcome_cat["id"]
        ow, eff_v, eff_s = everyone_bits(cat)
        print(f"CAT | {clean(cat['name'])} [{cat['id']}] | "
              f"{'WELCOME' if in_welcome else 'non-Welcome'} | "
              f"Eow:{ow} Eeff:V{eff_v}/S{eff_s} | "
              f"roles[{role_overwrite_summary(cat.get('permission_overwrites'), role_by_id)}]")


    for chan in regular:
        parent = cat_by_id.get(chan.get("parent_id") or "")
        in_welcome = bool(parent and welcome_cat
                          and parent["id"] == welcome_cat["id"])
        synced = is_synced(chan, parent)
        sync_label = ("no-category" if parent is None
                      else "synced" if synced else "custom")
        ow, eff_v, eff_s = everyone_bits(chan, parent)
        allows = explicit_view_allows(chan, parent, role_by_id)
        league_ok, league_missing = league_view_status(
            chan, parent, role_by_name)
        cat_label = clean(parent["name"]) if parent else "(no category)"
        flags = []
        if not in_welcome:
            cat_decision = (gc.role_for_category(parent["name"], CFG)
                            if parent else "skip")
            expected = gc.role_for_channel(chan["name"], cat_decision, CFG)
            if expected is None:
                pass  # closed to all by design (admins only) — no flag
            elif expected != "skip" and expected in league_missing:
                flags.append(f"EXPECTED_ROLE_NO_EXPLICIT_VIEW:{expected}")
                role_allow_critical.append(
                    (f"#{clean(chan['name'])}",
                     f"gate map expects '{expected}' access, but that role "
                     f"has no explicit View allow — it relies on the "
                     f"@everyone default. Add an explicit View allow for "
                     f"'{expected}' BEFORE denying @everyone View here."))
            elif expected == "skip" and not league_ok:
                flags.append("NO_LEAGUE_VIEW_ALLOW")
                role_allow_critical.append(
                    (f"#{clean(chan['name'])}",
                     "no league role has an explicit View allow and the "
                     "gate map has no decision for this channel — an admin "
                     "must choose which league role(s) get an explicit "
                     "View allow BEFORE @everyone View is denied here."))
            if league_missing and league_ok and not flags:
                segmentation_notes.append(
                    (f"#{clean(chan['name'])}", league_missing))
        print(f"{cat_label} | #{clean(chan['name'])} [{chan['id']}] "
              f"{TYPE_LABEL.get(chan['type'], 'type' + str(chan['type']))} "
              f"{sync_label} | Eow:{ow} Eeff:V{eff_v}/S{eff_s} | "
              f"view-allow roles: {', '.join(allows) if allows else '-'} | "
              f"roles[{role_overwrite_summary(chan.get('permission_overwrites'), role_by_id)}]"
              + (f" | FLAGS: {', '.join(flags)}" if flags else ""))

    print("\n================ APPLY PREVIEW (NO WRITES) ================")
    print("Cayden's ruling (2026-12-22): View hides only — NO Send "
          "changes. Running with --apply sets @everyone View = deny on "
          "exactly these channels (channel-level overwrite; only the "
          "View bit changes, every other allow/deny bit preserved):")
    for cid, label, expected in APPLY_TARGETS:
        roles_txt = (f"keeps View allows: {', '.join(expected)}"
                     if expected else
                     "no league-role View allow — admin-only after")
        print(f"  - {label} [{cid}] ({roles_txt})")

    print(f"\nROLE-ALLOW FLAGS — resolve BEFORE any View deny "
          f"({len(role_allow_critical)}):")
    if not role_allow_critical:
        print("  (none — every non-Welcome channel the gate map covers "
              "already has an explicit View allow for its expected role)")
    for label, detail in role_allow_critical:
        print(f"  - {label}: {detail}")
    if segmentation_notes:
        print("\nSegmentation notes (NOT auto-proposed — may be intended "
              "league separation):")
        for label, missing in segmentation_notes:
            print(f"  - {label}: league roles without an explicit View "
                  f"allow: {', '.join(missing)}")

    print("\nDry run — nothing was changed. Rerun with --apply to "
          "apply exactly the 6 View denies in the preview above.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
