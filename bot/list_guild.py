#!/usr/bin/env python3
"""Read-only listing of one guild: roles, channels (+ overwrites), members.

For planning a gate dry run — it changes nothing. Token comes from the
DISCORD_TOKEN env var or bot/.env, same as setup_gate.py.

Usage: python3 list_guild.py <guild_id>
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

API = "https://discord.com/api/v10"  # api.discord.com is blocked; discord.com/api works
VIEW_CHANNEL = 1 << 10

TYPE_NAMES = {0: "text", 2: "voice", 4: "category", 5: "announcement",
              10: "news-thread", 11: "thread", 12: "thread", 13: "stage",
              15: "forum"}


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


def api(method, path, _retries=2):
    req = urllib.request.Request(
        API + path, method=method,
        headers={"Authorization": "Bot " + load_token(),
                 "User-Agent": "AlpenglowVGC-list-guild/1.0 (read-only)"})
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
            return api(method, path, _retries - 1)
        raise ApiError(method, path, e.code, body)


def main():
    if len(sys.argv) < 2:
        raise SystemExit("usage: python3 list_guild.py <guild_id>")
    gid = sys.argv[1]

    guilds = api("GET", "/users/@me/guilds")
    guild = next((g for g in guilds if g["id"] == gid), None)
    if not guild:
        raise SystemExit(f"Guild {gid} not found — is the bot in it?")
    print(f"Guild: {guild['name']} ({guild['id']})")

    roles = api("GET", f"/guilds/{gid}/roles")
    role_by_id = {r["id"]: r for r in roles}
    print(f"\nRoles ({len(roles)}):")
    for r in sorted(roles, key=lambda x: -int(x.get("position", 0))):
        print(f"  {r['name']} (id {r['id']}, pos {r.get('position')}, "
              f"managed={r.get('managed')}, perms={r.get('permissions')})")

    channels = api("GET", f"/guilds/{gid}/channels")
    cat_by_id = {c["id"]: c for c in channels if c["type"] == 4}
    print(f"\nChannels ({len(channels)}):")
    for c in sorted(channels, key=lambda x: (x.get("position", 0))):
        parent = cat_by_id.get(c.get("parent_id") or "")
        parent_name = parent["name"] if parent else "-"
        ow = []
        for o in c.get("permission_overwrites", []):
            target = (role_by_id.get(o["id"], {}).get("name")
                      or ("@everyone" if o["id"] == gid else o["id"]))
            allow, deny = int(o.get("allow", "0")), int(o.get("deny", "0"))
            bits = []
            if allow & VIEW_CHANNEL:
                bits.append("allow-view")
            if deny & VIEW_CHANNEL:
                bits.append("deny-view")
            ow.append(f"{target}:{'/'.join(bits) if bits else 'other'}")
        print(f"  [{TYPE_NAMES.get(c['type'], c['type'])}] #{c['name']} "
              f"(id {c['id']}, parent {parent_name})"
              + (f" overwrites: {', '.join(ow)}" if ow else ""))

    try:
        me = api("GET", f"/guilds/{gid}/members/@me")
        my_roles = [role_by_id.get(rid, {}).get("name", rid)
                    for rid in me.get("roles", [])]
        top = max((int(role_by_id[rid].get("position", 0))
                   for rid in me.get("roles", []) if rid in role_by_id),
                  default=0)
        print(f"\nBot member roles: {my_roles} (top position {top})")
        for name in ("Pro", "Accessible", "Teams"):
            role = next((r for r in roles if r["name"] == name), None)
            pos = int(role["position"]) if role else None
            print(f"  {name}: position {pos} — "
                  f"{'bot can hand it out' if pos is not None and top > pos else 'BOT TOO LOW' if pos is not None else 'MISSING'}")
    except ApiError as e:
        print(f"\nBot member lookup failed: {e}")

    try:
        members, after = [], "0"
        while True:
            page = api("GET", f"/guilds/{gid}/members?limit=1000&after={after}")
            if not page:
                break
            members.extend(page)
            after = page[-1]["user"]["id"]
            if len(page) < 1000:
                break
        humans = [m for m in members if not m["user"].get("bot")]
        bots = [m for m in members if m["user"].get("bot")]
        print(f"\nMembers: {len(members)} total, {len(humans)} humans, {len(bots)} bots")
        missing = []
        for m in humans:
            have = {role_by_id.get(rid, {}).get("name")
                    for rid in m.get("roles", [])}
            lack = [n for n in ("Pro", "Accessible", "Teams") if n not in have]
            if lack:
                missing.append((m["user"].get("username"), lack))
        print(f"Humans missing any of Pro/Accessible/Teams: {len(missing)}")
        for name, lack in missing:
            print(f"  {name}: missing {', '.join(lack)}")
    except ApiError as e:
        print(f"\nMembers lookup failed: {e}")


if __name__ == "__main__":
    main()
