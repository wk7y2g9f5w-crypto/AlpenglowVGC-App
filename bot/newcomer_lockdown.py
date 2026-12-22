"""Inventory-only newcomer lockdown report for GGA (Cayden, 2026-12-22).

Goal: newcomers (@everyone only, no roles) should see ONLY the Welcome
category (start-here, server-rules, gga-profile-setup) and should not be
able to type in ANY channel. Verified members keep access through their
league roles (GGA gate roles: Pro, Accessible, Teams).

This phase is INVENTORY ONLY. The default run performs read-only Discord
REST GETs, prints the current permission state in a compact form, and
prints a PROPOSED change list. It makes ZERO writes. --apply exists only
as a stub and refuses to run: applying the lockdown is a later phase,
after Cayden has seen this inventory.

Usage (from the Render Shell, where DISCORD_TOKEN is an env var), with
this file in bot/ next to setup_gate.py:
    cd /opt/render/project/src/bot
    python3 newcomer_lockdown.py              # inventory + proposed plan
    python3 newcomer_lockdown.py --apply      # refuses (not enabled yet)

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


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(
        description="GGA newcomer-lockdown inventory (read-only).")
    ap.add_argument("--apply", action="store_true",
                    help="NOT ENABLED in this phase — refuses to run")
    args = ap.parse_args()
    if args.apply:
        print("APPLY MODE IS NOT ENABLED YET. This phase is inventory "
              "only: run without --apply, show Cayden the proposed "
              "change list, and apply in a later phase.", file=sys.stderr)
        return 2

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

    print(f"GGA NEWCOMER LOCKDOWN — INVENTORY ONLY (no writes)")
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

    view_deny_proposals = []   # (kind, label, id, reason)
    send_deny_proposals = []   # (kind, label, id, reason)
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
        if not in_welcome and eff_v != "-":
            view_deny_proposals.append(
                ("category", clean(cat["name"]), cat["id"],
                 f"@everyone effective View is '{eff_v}'"))
        if eff_s != "-":
            send_deny_proposals.append(
                ("category", clean(cat["name"]), cat["id"],
                 "@everyone can effectively send via this category"))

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

        # Proposed @everyone View deny (non-Welcome channels only).
        if not in_welcome and eff_v != "-":
            if parent is None:
                view_deny_proposals.append(
                    ("channel", f"#{clean(chan['name'])}", chan["id"],
                     "no category — needs its own View deny"))
            elif not synced:
                view_deny_proposals.append(
                    ("channel", f"#{clean(chan['name'])}", chan["id"],
                     "custom overwrites — a category deny alone would "
                     "not cover this channel"))
            # synced channels are covered by their category's proposal.
        # Proposed @everyone Send deny (any channel @everyone can
        # effectively send in today, Welcome included).
        if chan["type"] in TEXT_CAPABLE_TYPES and eff_s != "-":
            if in_welcome or parent is None or not synced:
                send_deny_proposals.append(
                    ("channel", f"#{clean(chan['name'])}", chan["id"],
                     "@everyone can effectively send here"))
            # synced non-Welcome channels are covered by their
            # category's send-deny proposal above.

    def print_proposals(title, items):
        print(f"\n{title} ({len(items)}):")
        if not items:
            print("  (none)")
        for kind, label, oid, reason in items:
            print(f"  - {kind} {label} [{oid}]: {reason}")

    print("\n================ PROPOSED CHANGES (NO WRITES) ================")
    print_proposals("Set @everyone View = deny", view_deny_proposals)
    print_proposals("Set @everyone Send = deny", send_deny_proposals)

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

    print("\nInventory only — nothing was changed. Show this to Cayden; "
          "the lockdown is applied in a later phase.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
