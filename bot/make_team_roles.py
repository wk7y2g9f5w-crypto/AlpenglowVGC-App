"""Create a basic member role per GGA team channel and lock each channel to it.

Usage (from the Render Shell, where DISCORD_TOKEN is an env var):
    python3 make_team_roles.py            # dry run: prints the plan, changes nothing
    python3 make_team_roles.py --apply    # creates roles + sets overwrites for real

Pure REST (no gateway), same style as remap_server.py. Idempotent: rerunning
reuses existing roles by name and skips channels whose overwrites already
match. The token is read from the environment (or .env for local use) and
never printed.

SAFETY: refuses to touch any guild other than AlpenglowVGC
(1552784688576466994).

What it does, per team (the 12 teams from the GGA layout):
- Create a role named after the team (Packers, Cowboys, ...) with no
  permissions, no colour, not hoisted — a plain label. Reused if it exists.
- Lock the team's channel: deny View Channel for @everyone, allow View
  Channel for the team role and for every role the bot itself holds (so the
  bot keeps access). Other existing overwrites are left alone. Admins keep
  access via the Administrator bypass.

Scope is the 12 team channels only. #clubhouse and #moderator-only were
also created open by the remap but are NOT touched here — Cayden asked for
team channels only.
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

API = "https://discord.com/api/v10"  # api.discord.com is blocked; discord.com/api works
TARGET_GUILD_ID = "1552784688576466994"  # AlpenglowVGC — the ONLY guild this touches

VIEW_CHANNEL = 1 << 10
MANAGE_CHANNELS = 1 << 4
MANAGE_ROLES = 1 << 28
ADMINISTRATOR = 1 << 3

# (team channel name, role name)
TEAMS = [
    ("packers", "Packers"),
    ("cowboys", "Cowboys"),
    ("bears", "Bears"),
    ("vikings", "Vikings"),
    ("49ers", "49ers"),
    ("rams", "Rams"),
    ("colts", "Colts"),
    ("ravens", "Ravens"),
    ("dolphins", "Dolphins"),
    ("bills", "Bills"),
    ("browns", "Browns"),
    ("raiders", "Raiders"),
]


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
                 "User-Agent": "AlpenglowVC-team-roles/1.0 "
                               "(discord bot team roles)"})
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


def desired_overwrites(guild_id, team_role_id, bot_role_ids):
    """The overwrite entries that lock one team channel: @everyone cannot
    see it; the team role and the bot's own roles can."""
    out = [{"id": guild_id, "type": 0,
            "allow": "0", "deny": str(VIEW_CHANNEL)}]
    for rid in [team_role_id] + list(bot_role_ids):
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


def check_permissions(gid):
    """Preflight (read-only, so it runs in dry-run mode too): the bot needs
    Manage Roles to create the roles and Manage Channels to set overwrites."""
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
    return member["roles"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true",
                    help="actually make changes (default is dry run)")
    args = ap.parse_args()

    print(f"Teams: {len(TEAMS)} roles + channel locks")
    print(f"Mode: {'APPLY' if args.apply else 'DRY RUN (no changes)'}")

    guilds = api("GET", "/users/@me/guilds")
    guild = next((g for g in guilds if g["id"] == TARGET_GUILD_ID), None)
    if not guild:
        raise SystemExit(
            f"Target guild {TARGET_GUILD_ID} not found. Is the bot still in it?")
    print(f"Guild: {guild['name']} ({guild['id']}) — AlpenglowVGC only, refusing "
          f"any other guild by design.")

    bot_role_ids = check_permissions(TARGET_GUILD_ID)
    if not bot_role_ids:
        raise SystemExit(
            "The bot holds no roles in this guild — locking @everyone out "
            "would lock the bot out too. Give the bot its role, then rerun.")

    roles = api("GET", f"/guilds/{TARGET_GUILD_ID}/roles")
    role_by_name = {r["name"]: r for r in roles}
    channels = api("GET", f"/guilds/{TARGET_GUILD_ID}/channels")
    chan_by_name = {c["name"]: c for c in channels if c["type"] != 4}

    plan = []
    for chan_name, role_name in TEAMS:
        role = role_by_name.get(role_name)
        chan = chan_by_name.get(chan_name)
        if chan is None:
            plan.append((chan_name, role_name, role, None, "missing"))
            continue
        want = desired_overwrites(TARGET_GUILD_ID,
                                   (role or {}).get("id", "pending"),
                                   bot_role_ids)
        current = api("GET", f"/channels/{chan['id']}").get(
            "permission_overwrites", [])
        locked = (role is not None
                  and overwrites_satisfy(current, want))
        plan.append((chan_name, role_name, role, chan,
                     "already locked" if locked else "lock"))

    n_create = sum(1 for _, _, r, _, s in plan if r is None and s != "missing")
    n_lock = sum(1 for *_, s in plan if s == "lock")
    n_ok = sum(1 for *_, s in plan if s == "already locked")
    n_missing = sum(1 for *_, s in plan if s == "missing")
    print(f"\nPlan — create {n_create} roles, lock {n_lock} channels, "
          f"already locked {n_ok}, missing channels {n_missing}.")
    for chan_name, role_name, role, chan, status in plan:
        if status == "missing":
            print(f"  !! #{chan_name}: channel not found — skipping")
        elif role is None:
            print(f"  CREATE role '{role_name}' + lock #{chan_name}")
        elif status == "already locked":
            print(f"  KEEP role '{role_name}', #{chan_name} already locked")
        else:
            print(f"  KEEP role '{role_name}', lock #{chan_name}")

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
    role_by_name = dict(role_by_name)
    for chan_name, role_name, role, chan, status in plan:
        if role is not None or status == "missing":
            continue
        created = safe(f"create role '{role_name}'",
                       lambda role_name=role_name: api(
                           "POST", f"/guilds/{TARGET_GUILD_ID}/roles",
                           {"name": role_name, "permissions": "0",
                            "mentionable": False, "hoist": False}))
        if created:
            role_by_name[role_name] = created
            print(f"  Created role '{role_name}'")

    # 2. Lock the channels.
    for chan_name, role_name, role, chan, status in plan:
        if status != "lock":
            continue
        role = role_by_name.get(role_name)
        if not role:
            errors.append(f"lock #{chan_name}: role '{role_name}' missing")
            continue
        current = api("GET", f"/channels/{chan['id']}").get(
            "permission_overwrites", [])
        want = desired_overwrites(TARGET_GUILD_ID, role["id"], bot_role_ids)
        if overwrites_satisfy(current, want):
            print(f"  #{chan_name} already locked — skipped")
            continue
        merged = merge_overwrites(current, want)
        done = safe(f"lock #{chan_name}",
                    lambda chan=chan, merged=merged: api(
                        "PATCH", f"/channels/{chan['id']}",
                        {"permission_overwrites": merged}))
        if done is not None:
            print(f"  Locked #{chan_name} to '{role_name}'")

    # 3. Verify.
    print("\nVerify:")
    bad = 0
    for chan_name, role_name, _, _, status in plan:
        if status == "missing":
            bad += 1
            print(f"  !! #{chan_name}: channel missing")
            continue
        role = role_by_name.get(role_name)
        chan = chan_by_name.get(chan_name)
        current = api("GET", f"/channels/{chan['id']}").get(
            "permission_overwrites", [])
        want = desired_overwrites(TARGET_GUILD_ID, role["id"], bot_role_ids)
        if role and overwrites_satisfy(current, want):
            print(f"  #{chan_name}: locked to '{role_name}'")
        else:
            bad += 1
            print(f"  !! #{chan_name}: NOT locked to '{role_name}'")
    if bad:
        print(f"\n  !! {bad} channel(s) not locked — rerun the script; "
              "it is idempotent.")
    else:
        print("\n  All 12 team channels locked to their roles.")
    if errors:
        print(f"\n{len(errors)} error(s):")
        for e in errors:
            print("  - " + e)
        return 1
    print("\nDone.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
