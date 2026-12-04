"""One-time setup for the new-member gate (Cayden, 2026-12-02 AlpenglowVGC;
2026-12-04 GGA).

Usage (from the Render Shell, where DISCORD_TOKEN is an env var):
    python3 setup_gate.py                 # dry run, AlpenglowVGC
    python3 setup_gate.py --apply         # applies the gate for real
    python3 setup_gate.py --guild gga     # dry run for GGA instead
    python3 setup_gate.py --guild gga --apply

Pure REST (no gateway), same style as remap_server.py / make_team_roles.py.
Idempotent: rerunning reuses existing roles, skips locks that already
match, and skips posting the button when it is already there. The token is
read from the environment (or .env for local use) and never printed.

SAFETY: refuses to touch any guild other than the one named by --guild
(AlpenglowVGC 1552784688576466994 or GGA 1494041887022121023).

What it does:
- Reuses the gate roles (creates any that are
  missing, plain roles with no permissions).
- Applies the channel locks from src/gate_config.py, at the CATEGORY level
  (channels inherit), plus channel-level entries only for the exceptions
  (#new-members, #moderator-only) and any channel whose own overwrites
  would defeat its category. Newcomers then see only #start-here,
  #server-rules and #gga-profile-setup; verified members see their tour
  category plus the general categories; #clubhouse and #moderator-only
  stay admin/mod-only. The 12 team channels are NOT touched (their own
  role locks stand).
- Posts the profile-setup button in #gga-profile-setup (skipped when the
  button message is already there).
- Probes whether the bot can hand out the gate roles (adds then removes
  Teams on its own member record) and warns if its role sits too low —
  the bot's role must sit above the gate roles.

The verification flow itself (button -> form -> Golf+ check -> roles) is
handled by the bot's gate cog (src/cogs/gate.py); this script only sets
up the server side.
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from src import gate_config as gc  # noqa: E402

API = "https://discord.com/api/v10"  # api.discord.com is blocked; discord.com/api works
# --guild names the guild this touches; anything else is refused.
GUILD_CHOICES = {"alpenglow": gc.ALPENGLOW_GUILD_ID, "gga": gc.GGA_GUILD_ID}
TARGET_GUILD_ID = gc.ALPENGLOW_GUILD_ID  # default; main() reassigns it

VIEW_CHANNEL = 1 << 10
MANAGE_CHANNELS = 1 << 4
MANAGE_ROLES = 1 << 28
ADMINISTRATOR = 1 << 3

TYPE_CATEGORY = 4


def load_token():
    tok = os.environ.get("DISCORD_TOKEN")
    if tok:
        return tok
    env = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if os.path.exists(env):
        for line in open(env):
            if line.startswith("DISCORD_TOKEN="):
                return line.split("=", 1)[1].strip()
    raise SystemExit("DISCORD_TOKEN not set (env var or bot/.env).")


class ApiError(Exception):
    def __init__(self, method, path, code, body):
        super().__init__(f"Discord API {code} on {method} {path}: {body}")
        self.method, self.path, self.code, self.body = method, path, code, body


def api(method, path, body=None, _retries=2):
    req = urllib.request.Request(
        API + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "Bot " + load_token(),
                 "Content-Type": "application/json",
                 # urllib's default User-Agent ("Python-urllib/...") gets
                 # blocked by Cloudflare (403, error 1010) — the sibling
                 # scripts set a custom one for the same reason.
                 "User-Agent": "AlpenglowVGC-gate-setup/1.0 "
                               "(discord new-member gate setup)"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        body = e.read().decode()[:400]
        if e.code == 429 and _retries > 0:
            try:
                wait = float(json.loads(body).get("retry_after", 1)) + 0.25
            except Exception:
                wait = 2.0
            print(f"  rate-limited, waiting {wait:.1f}s and retrying {method} {path}")
            time.sleep(wait)
            return api(method, path, body, _retries - 1)
        raise ApiError(method, path, e.code, body)


def desired_overwrites(guild_id, allow_role_id, bot_role_ids):
    """The overwrite entries for one gated target: @everyone cannot see it;
    the gate role (when given) and the bot's own roles can."""
    out = [{"id": guild_id, "type": 0,
            "allow": "0", "deny": str(VIEW_CHANNEL)}]
    ids = ([allow_role_id] if allow_role_id else []) + list(bot_role_ids)
    for rid in ids:
        out.append({"id": rid, "type": 0,
                    "allow": str(VIEW_CHANNEL), "deny": "0"})
    return out


def merge_overwrites(current, desired):
    """Replace same-id entries in current with the desired ones, keep every
    unrelated overwrite, append desired entries that are new."""
    by_id = {o["id"]: dict(o) for o in current or []}
    for o in desired:
        by_id[o["id"]] = dict(o)
    merged = [by_id[o["id"]] for o in (current or [])]
    seen = {o["id"] for o in merged}
    return merged + [dict(o) for o in desired if o["id"] not in seen]


def overwrites_satisfy(current, desired):
    """True when every desired entry is already in effect (allow/deny bits
    present) for its id."""
    by_id = {o["id"]: o for o in current or []}
    for o in desired:
        cur = by_id.get(o["id"])
        if not cur:
            return False
        if (int(cur.get("allow", "0")) & int(o["allow"])) != int(o["allow"]):
            return False
        if (int(cur.get("deny", "0")) & int(o["deny"])) != int(o["deny"]):
            return False
    return True


def effective_entry(channel_overwrites, category_overwrites, target_id):
    """The overwrite entry that actually applies for target_id: the
    channel's own entry wins over its category's; None means no entry
    (default allow)."""
    by_id = {o["id"]: o for o in channel_overwrites or []}
    if target_id in by_id:
        return by_id[target_id]
    by_id = {o["id"]: o for o in category_overwrites or []}
    return by_id.get(target_id)


def view_denied(entry):
    """True when an overwrite entry denies View Channel (deny wins)."""
    return bool(entry) and bool(int(entry.get("deny", "0")) & VIEW_CHANNEL)


def view_allowed(entry):
    """True when an overwrite entry allows View Channel and doesn't deny it."""
    return bool(entry) and bool(int(entry.get("allow", "0")) & VIEW_CHANNEL) \
        and not view_denied(entry)


def channel_effectively_gated(chan, cat_overwrites, guild_id, role_id,
                              bot_role_ids):
    """True when the channel's effective state matches the gate: @everyone
    denied, the gate role allowed (when there is one), bot roles allowed."""
    current = chan.get("permission_overwrites", [])
    everyone = effective_entry(current, cat_overwrites, guild_id)
    if not view_denied(everyone):
        return False
    if role_id:
        role = effective_entry(current, cat_overwrites, role_id)
        if not view_allowed(role):
            return False
    for rid in bot_role_ids:
        entry = effective_entry(current, cat_overwrites, rid)
        if not view_allowed(entry):
            return False
    return True


def check_permissions(gid):
    """Preflight (read-only, so it runs in dry-run mode too): the bot needs
    Manage Roles to create roles and Manage Channels to set overwrites."""
    me = api("GET", "/users/@me")
    member = api("GET", f"/guilds/{gid}/members/{me['id']}")
    roles = api("GET", f"/guilds/{gid}/roles")
    by_id = {r["id"]: r for r in roles}
    perms = 0
    for rid in [gid] + member["roles"]:  # @everyone id == guild id
        perms |= int(by_id.get(rid, {}).get("permissions", "0"))
    missing = []
    if not (perms & ADMINISTRATOR):
        if not (perms & MANAGE_ROLES):
            missing.append("Manage Roles")
        if not (perms & MANAGE_CHANNELS):
            missing.append("Manage Channels")
    if missing:
        raise SystemExit(
            f"Bot lacks {' and '.join(missing)} in this guild (and is not "
            f"Administrator). Grant it in Server Settings > Roles, then rerun.")
    print("Preflight: bot has Manage Roles + Manage Channels.")
    return me["id"], member["roles"], roles


def find_gate_message(chan_id, custom_id=gc.GATE_BUTTON_CUSTOM_ID):
    """The already-posted gate button message in a channel, or None."""
    msgs = api("GET", f"/channels/{chan_id}/messages?limit=20")
    for m in msgs:
        for row in m.get("components", []):
            for comp in row.get("components", []):
                if comp.get("custom_id") == custom_id:
                    return m
    return None


def probe_role_assignment(gid, bot_user_id, role_id, role_name):
    """Add then remove a gate role on the bot's own member record.

    Proves the bot's role sits high enough to hand the role out. Returns
    True when both calls succeed; a 403 means the bot's role is too low.
    """
    try:
        api("PUT", f"/guilds/{gid}/members/{bot_user_id}/roles/{role_id}")
        api("DELETE", f"/guilds/{gid}/members/{bot_user_id}/roles/{role_id}")
        print(f"  Probe: bot can hand out '{role_name}' (add + remove OK).")
        return True
    except ApiError as e:
        print(f"  Probe: bot CANNOT hand out '{role_name}': {e}")
        return False


def main():
    global TARGET_GUILD_ID
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true",
                    help="actually make changes (default is dry run)")
    ap.add_argument("--guild", choices=sorted(GUILD_CHOICES),
                    default="alpenglow",
                    help="which server to gate (default alpenglow)")
    args = ap.parse_args()

    cfg = gc.get_config(GUILD_CHOICES[args.guild])
    TARGET_GUILD_ID = cfg["guild_id"]
    role_names = " / ".join(cfg["gate_role_names"])
    print(f"Gate setup: {role_names} roles + channel locks "
          f"+ profile button")
    print(f"Mode: {'APPLY' if args.apply else 'DRY RUN (no changes)'}")

    guilds = api("GET", "/users/@me/guilds")
    guild = next((g for g in guilds if g["id"] == TARGET_GUILD_ID), None)
    if not guild:
        raise SystemExit(
            f"Target guild {TARGET_GUILD_ID} not found. Is the bot still in it?")
    print(f"Guild: {guild['name']} ({guild['id']}) — {cfg['guild_name']} only, "
          f"refusing any other guild by design.")

    bot_user_id, bot_role_ids, roles = check_permissions(TARGET_GUILD_ID)
    if not bot_role_ids:
        raise SystemExit(
            "The bot holds no roles in this guild — locking @everyone out "
            "would lock the bot out too. Give the bot its role, then rerun.")
    by_id = {r["id"]: r for r in roles}
    bot_top = max(int(by_id[r].get("position", 0)) for r in bot_role_ids
                  if r in by_id)
    print(f"Bot roles: {[by_id[r]['name'] for r in bot_role_ids if r in by_id]} "
          f"(top position {bot_top}).")

    role_by_name = {r["name"]: r for r in roles}
    channels = api("GET", f"/guilds/{TARGET_GUILD_ID}/channels")
    categories = [c for c in channels if c["type"] == TYPE_CATEGORY]
    chan_by_id = {c["id"]: c for c in channels}
    cat_by_id = {c["id"]: c for c in categories}
    setup_chan = next((c for c in channels if c["name"] == "gga-profile-setup"
                       and c["type"] != TYPE_CATEGORY), None)
    if setup_chan is None:
        raise SystemExit("#gga-profile-setup not found — was the server remapped?")

    # --- Roles -----------------------------------------------------------
    print("\nRoles:")
    for name in cfg["gate_role_names"]:
        role = role_by_name.get(name)
        if role is None:
            print(f"  CREATE role '{name}' (missing)")
        else:
            pos = int(role.get("position", 0))
            flag = "" if pos < bot_top else \
                "  <-- same position as the bot's role; probe will tell"
            print(f"  KEEP role '{name}' (id {role['id']}, position {pos}){flag}")

    # --- Channel plan ----------------------------------------------------
    plan = []  # (kind, name, id, decision, desired, current, status)
    for cat in categories:
        decision = gc.role_for_category(cat["name"], cfg)
        if decision in ("open", "skip"):
            plan.append(("category", cat["name"], cat["id"], decision,
                         None, cat.get("permission_overwrites", []),
                         "open (no change)" if decision == "open" else "skip"))
            continue
        role = role_by_name.get(decision) if decision else None
        role_id = role["id"] if role else None
        want = desired_overwrites(TARGET_GUILD_ID, role_id, bot_role_ids)
        current = cat.get("permission_overwrites", [])
        status = "already locked" if overwrites_satisfy(current, want) else "set"
        plan.append(("category", cat["name"], cat["id"], decision, want,
                     current, status))
    # What each gated category WILL look like once the plan is applied —
    # channels inherit it unless their own overwrites defeat it.
    cat_want = {}
    for kind, _name, _id, decision, want, _c, _s in plan:
        if kind == "category" and decision not in ("open", "skip"):
            cat_want[_id] = want
    for chan in channels:
        if chan["type"] == TYPE_CATEGORY:
            continue
        parent = cat_by_id.get(chan.get("parent_id") or "")
        cat_decision = gc.role_for_category(parent["name"], cfg) if parent else "skip"
        decision = gc.role_for_channel(chan["name"], cat_decision, cfg)
        if decision in ("open", "skip"):
            continue  # inherits the open category / untouched team channel
        role = role_by_name.get(decision) if decision else None
        role_id = role["id"] if role else None
        want = desired_overwrites(TARGET_GUILD_ID, role_id, bot_role_ids)
        current = chan.get("permission_overwrites", [])
        if chan["name"] in cfg["channel_exceptions"]:
            status = "already locked" if overwrites_satisfy(current, want) else "set"
            plan.append(("channel", chan["name"], chan["id"], decision, want,
                         current, status))
        elif parent and cat_want.get(parent["id"]) is not None and \
                channel_effectively_gated(chan, cat_want[parent["id"]],
                                          TARGET_GUILD_ID, role_id, bot_role_ids):
            plan.append(("channel", chan["name"], chan["id"], decision, None,
                         current, "inherits category"))
        else:
            # The channel's own overwrites defeat its category (or the
            # category is open) — write the lock at channel level too.
            status = "already locked" if overwrites_satisfy(current, want) else "set"
            plan.append(("channel", chan["name"], chan["id"], decision, want,
                         current, status))

    n_set = sum(1 for *_, s in plan if s == "set")
    n_ok = sum(1 for *_, s in plan if s in ("already locked", "inherits category"))
    print(f"\nPlan — {n_set} lock(s) to apply, {n_ok} already right.")
    for kind, name, _id, decision, _w, _c, status in plan:
        label = f"{kind} {name}"
        if decision in ("open", "skip"):
            print(f"  {label}: {status}")
        elif decision is None:
            print(f"  {label}: -> closed to all (admins only) — {status}")
        else:
            print(f"  {label}: -> '{decision}' — {status}")

    gate_msg = find_gate_message(setup_chan["id"],
                                 cfg["gate_button_custom_id"])
    print(f"\nButton: {'already posted in #gga-profile-setup' if gate_msg else 'to post in #gga-profile-setup'}")

    if not args.apply:
        print("\nDry run done — nothing changed. Rerun with --apply to do it.")
        return 0

    errors = []

    def safe(label, fn):
        try:
            out = fn()
            time.sleep(0.4)
            return out
        except ApiError as e:
            print(f"  !! {label} failed: {e}")
            errors.append(f"{label}: {e}")
            return None

    # 1. Create missing roles.
    for name in cfg["gate_role_names"]:
        if name in role_by_name:
            continue
        created = safe(f"create role '{name}'",
                       lambda name=name: api(
                           "POST", f"/guilds/{TARGET_GUILD_ID}/roles",
                           {"name": name, "permissions": "0",
                            "mentionable": False, "hoist": False}))
        if created:
            role_by_name[name] = created
            print(f"  Created role '{name}'")

    # 2. Probe role assignment (Teams) — proves the bot can hand roles out.
    teams_role = role_by_name.get("Teams")
    probe_ok = False
    if teams_role:
        probe_ok = probe_role_assignment(TARGET_GUILD_ID, bot_user_id,
                                         teams_role["id"], "Teams")

    # 3. Apply the locks.
    for kind, name, chan_id, decision, want, current, status in plan:
        if status != "set":
            continue
        merged = merge_overwrites(current, want)
        done = safe(f"lock {kind} {name}",
                    lambda chan_id=chan_id, merged=merged: api(
                        "PATCH", f"/channels/{chan_id}",
                        {"permission_overwrites": merged}))
        if done is not None:
            print(f"  Locked {kind} {name} -> "
                  f"{decision if decision else 'closed to all'}")

    # 4. Post the button (when missing); refresh its text when the
    # message wording changed (gate form v2, 2026-12-03).
    if gate_msg is None:
        posted = safe("post gate button",
                      lambda: api("POST", f"/channels/{setup_chan['id']}/messages",
                                  {"content": cfg["gate_message_text"],
                                   "components": [{"type": 1, "components": [{
                                       "type": 2, "style": 1,
                                       "label": cfg["gate_button_label"],
                                       "custom_id": cfg["gate_button_custom_id"]}]}]}))
        if posted is not None:
            print("  Posted the profile-setup button in #gga-profile-setup")
    elif gate_msg.get("content") != cfg["gate_message_text"]:
        updated = safe(
            "update gate button text",
            lambda: api("PATCH",
                        f"/channels/{setup_chan['id']}/messages/{gate_msg['id']}",
                        {"content": cfg["gate_message_text"]}))
        if updated is not None:
            print("  Updated the profile-setup button text in #gga-profile-setup")

    # 5. Verify.
    print("\nVerify:")
    roles = api("GET", f"/guilds/{TARGET_GUILD_ID}/roles")
    role_by_name = {r["name"]: r for r in roles}
    channels = api("GET", f"/guilds/{TARGET_GUILD_ID}/channels")
    cat_by_id = {c["id"]: c for c in channels if c["type"] == TYPE_CATEGORY}
    bad = 0
    for chan in channels:
        if chan["type"] == TYPE_CATEGORY:
            continue
        parent = cat_by_id.get(chan.get("parent_id") or "")
        cat_decision = gc.role_for_category(parent["name"], cfg) if parent else "skip"
        decision = gc.role_for_channel(chan["name"], cat_decision, cfg)
        if decision in ("open", "skip"):
            continue
        role = role_by_name.get(decision) if decision else None
        role_id = role["id"] if role else None
        parent_overwrites = (parent or {}).get("permission_overwrites", [])
        if channel_effectively_gated(chan, parent_overwrites,
                                     TARGET_GUILD_ID, role_id, bot_role_ids):
            print(f"  #{chan['name']}: gated -> "
                  f"{decision if decision else 'closed to all'}")
        else:
            bad += 1
            print(f"  !! #{chan['name']}: NOT gated as expected")
    gate_msg = find_gate_message(setup_chan["id"],
                                 cfg["gate_button_custom_id"])
    if gate_msg:
        print("  Button: present in #gga-profile-setup")
    else:
        bad += 1
        print("  !! Button: missing from #gga-profile-setup")
    if bad:
        print(f"\n  !! {bad} check(s) failed — rerun the script; it is idempotent.")
    else:
        print("\n  Gate is up: newcomers see only the 3 Welcome channels, "
              "verified members get their tours.")
    if not probe_ok:
        print("\n  !! WARNING: the bot could not hand out the Teams role — "
              f"drag its role (TourGuide) above {role_names} "
              "in Server Settings → Roles, then members' verifications will "
              "fail to grant roles until that is fixed.")
    if errors:
        print(f"\n{len(errors)} error(s):")
        for e in errors:
            print("  - " + e)
        return 1
    print("\nDone.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
