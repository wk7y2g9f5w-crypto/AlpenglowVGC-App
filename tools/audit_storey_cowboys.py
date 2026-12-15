#!/usr/bin/env python3
"""Read-only Discord check: is Storey still in GGA, and what does the
audit log show about him / the Cowboys channel?

Cayden, 2026-12-15: another admin said Storey "left the channel"; he
wants to know whether Storey was kicked from the Cowboys team channel.

Discord has no "left a text channel" event. A member stops seeing a
locked channel only by leaving / being kicked or banned from the
SERVER, losing a role the channel allows, or having a channel
permission overwrite changed or removed. The audit log records the
admin actions among those (kick, ban, role update, overwrite changes)
and keeps entries for 45 days. A voluntary server leave is NOT in the
audit log, so "no entry + no longer a member" means he left on his
own (or it happened over 45 days ago).

This script makes read-only GETs only and prints only entries that
involve Storey or a Cowboys channel the bot can see. The bot token
comes from the DISCORD_TOKEN env var (Render) and is never printed.

Usage (Render shell):
    python3 /opt/render/project/src/tools/audit_storey_cowboys.py
"""
import json
import os
import sqlite3
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

API = "https://discord.com/api/v10"  # api.discord.com is blocked; discord.com/api works
GUILD_ID = "1494041887022121023"  # GGA

ADMINISTRATOR = 1 << 3
MANAGE_GUILD = 1 << 5
VIEW_AUDIT_LOG = 1 << 7

# Audit log action types (Discord docs, Audit Logs resource).
ACTIONS = {
    13: "CHANNEL_OVERWRITE_CREATE",
    14: "CHANNEL_OVERWRITE_UPDATE",
    15: "CHANNEL_OVERWRITE_DELETE",
    20: "MEMBER_KICK",
    22: "MEMBER_BAN_ADD",
    23: "MEMBER_BAN_REMOVE",
    24: "MEMBER_UPDATE",
    25: "MEMBER_ROLE_UPDATE",
}
OVERWRITE_ACTIONS = {13, 14, 15}
MAX_PAGES_PER_ACTION = 10  # 100 entries a page; 45 days of retention


class ApiError(Exception):
    def __init__(self, path, code, body):
        super().__init__(f"Discord API {code} on GET {path}: {body}")
        self.path, self.code, self.body = path, code, body


def api_get(path, _retries=2):
    token = os.environ.get("DISCORD_TOKEN")
    if not token:
        raise SystemExit("DISCORD_TOKEN env var not set — run this in "
                         "the Render shell, where the live token lives.")
    req = urllib.request.Request(
        API + path, method="GET",
        headers={"Authorization": "Bot " + token,
                 # urllib's default User-Agent gets Cloudflare-blocked.
                 "User-Agent": "AlpenglowVGC-audit-check/1.0 (read-only)"})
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
            print(f"  rate-limited, waiting {wait:.1f}s and retrying")
            time.sleep(wait)
            return api_get(path, _retries - 1)
        raise ApiError(path, e.code, body)


def snowflake_time(snowflake):
    ms = (int(snowflake) >> 22) + 1420070400000
    return datetime.fromtimestamp(ms / 1000, timezone.utc)


def clean(text):
    return "_".join(str(text).split()) if text else "-"


def user_label(user):
    if not user:
        return "unknown"
    name = user.get("global_name") or user.get("username") or "unknown"
    return f"{clean(name)}({clean(user.get('username'))})"


def name_matches(*names, needle="storey"):
    return any(needle in str(n).lower() for n in names if n)


def db_storey_ids():
    """Discord IDs for Storey from gate_profiles / players, read-only."""
    path = os.environ.get("DB_PATH") or "/data/tournament_bot.db"
    if not os.path.exists(path):
        print(f"DB not found at {path} — skipping DB lookup")
        return set()
    ids = set()
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        for row in con.execute(
                "SELECT discord_id, golf_username FROM gate_profiles "
                "WHERE guild_id=? AND golf_username LIKE '%storey%'",
                (GUILD_ID,)):
            print(f"DB gate_profile: discord_id={row[0]} "
                  f"golf_username={clean(row[1])}")
            ids.add(str(row[0]))
        for row in con.execute(
                "SELECT discord_id, display_name, golfplus_handle "
                "FROM players WHERE display_name LIKE '%storey%' "
                "OR golfplus_handle LIKE '%storey%'"):
            print(f"DB player: discord_id={row[0]} "
                  f"name={clean(row[1])} handle={clean(row[2])}")
            ids.add(str(row[0]))
    finally:
        con.close()
    if not ids:
        print("DB: no Storey row in gate_profiles/players")
    return ids


def summarise_changes(entry, role_by_id):
    parts = []
    for change in entry.get("changes") or []:
        key = change.get("key")
        if key in ("$add", "$remove"):
            roles = [clean(r.get("name") or
                           role_by_id.get(str(r.get("id")), {}).get("name")
                           or r.get("id"))
                     for r in change.get("new_value") or []]
            verb = "role_added" if key == "$add" else "role_removed"
            parts.append(f"{verb}={','.join(roles) or '-'}")
        elif key in ("allow", "deny", "nick", "deaf", "mute",
                     "communication_disabled_until"):
            parts.append(f"{key}:{clean(change.get('old_value'))}"
                         f"->{clean(change.get('new_value'))}")
        else:
            parts.append(str(key))
    return " ".join(parts) or "-"


def main():
    storey_ids = db_storey_ids()

    guild = api_get(f"/guilds/{GUILD_ID}")
    print(f"Guild: {clean(guild.get('name'))} ({GUILD_ID})")
    roles = api_get(f"/guilds/{GUILD_ID}/roles")
    role_by_id = {r["id"]: r for r in roles}

    # Guild member endpoints need a real snowflake; "@me" is only valid
    # on /users/@me (production 400, 2026-12-15).
    bot_user = api_get("/users/@me")
    me = api_get(f"/guilds/{GUILD_ID}/members/{bot_user['id']}")
    perms = int(role_by_id.get(GUILD_ID, {}).get("permissions", "0"))
    for rid in me.get("roles", []):
        perms |= int(role_by_id.get(rid, {}).get("permissions", "0"))
    is_admin = bool(perms & ADMINISTRATOR)
    print("Bot permissions: "
          f"administrator={is_admin} "
          f"manage_guild={bool(perms & MANAGE_GUILD) or is_admin} "
          f"view_audit_log={bool(perms & VIEW_AUDIT_LOG) or is_admin} "
          f"roles={','.join(clean(role_by_id.get(r, {}).get('name', r)) for r in me.get('roles', []))}")

    # Members: is Storey still in the server?
    members = []
    try:
        after = "0"
        while True:
            page = api_get(f"/guilds/{GUILD_ID}/members"
                           f"?limit=1000&after={after}")
            if not page:
                break
            members.extend(page)
            after = page[-1]["user"]["id"]
            if len(page) < 1000:
                break
    except ApiError as e:
        print(f"Members list failed: {e}")
    member_by_id = {m["user"]["id"]: m for m in members}
    found = []
    for m in members:
        u = m["user"]
        if u["id"] in storey_ids or name_matches(
                u.get("username"), u.get("global_name"), m.get("nick")):
            found.append(m)
            storey_ids.add(u["id"])
    if found:
        for m in found:
            u = m["user"]
            role_names = [clean(role_by_id.get(r, {}).get("name", r))
                          for r in m.get("roles", [])]
            print(f"STOREY STILL A MEMBER: {user_label(u)} id={u['id']} "
                  f"nick={clean(m.get('nick'))} "
                  f"joined_at={m.get('joined_at')} "
                  f"roles={','.join(role_names) or 'none'}")
    else:
        print(f"STOREY NOT IN MEMBER LIST ({len(members)} members "
              "checked; no name or DB-id match)")

    # Channels the bot can see. Locked team channels were invisible to
    # the bot on 2026-12-04, so absence here proves nothing about the
    # channel existing — only that the bot cannot see it.
    channels = api_get(f"/guilds/{GUILD_ID}/channels")
    cowboys = [c for c in channels if "cowboy" in c.get("name", "").lower()]
    if cowboys:
        for c in cowboys:
            print(f"Cowboys channel visible: #{clean(c['name'])} "
                  f"id={c['id']} type={c['type']}")
    else:
        print(f"No Cowboys channel among the {len(channels)} channels "
              "the bot can see (locked channels are omitted by Discord)")
    cowboys_ids = {c["id"] for c in cowboys}
    channel_by_id = {c["id"]: c for c in channels}
    # The channel may be invisible, but an overwrite change against a
    # Cowboys ROLE is still identifiable in the audit log.
    cowboys_role_ids = {r["id"] for r in roles
                        if "cowboy" in r.get("name", "").lower()}
    if cowboys_role_ids:
        print("Cowboys roles: " + ",".join(
            clean(role_by_id[r]["name"]) for r in sorted(cowboys_role_ids)))

    # Audit log, one action type at a time, all 45 days Discord keeps.
    entries, users = [], {}
    for action in sorted(ACTIONS):
        before = None
        for _ in range(MAX_PAGES_PER_ACTION):
            path = (f"/guilds/{GUILD_ID}/audit-logs"
                    f"?action_type={action}&limit=100")
            if before:
                path += f"&before={before}"
            try:
                data = api_get(path)
            except ApiError as e:
                print(f"AUDIT LOG NOT ACCESSIBLE: {e}")
                return
            page = data.get("audit_log_entries") or []
            for u in data.get("users") or []:
                users[u["id"]] = u
            entries.extend(page)
            if len(page) < 100:
                break
            before = page[-1]["id"]
    print(f"Audit entries fetched (relevant actions, 45-day window): "
          f"{len(entries)}")

    # A kicked/banned Storey is gone from members but may still be in
    # the audit log's referenced users.
    for uid, u in users.items():
        if name_matches(u.get("username"), u.get("global_name")):
            if uid not in storey_ids:
                print(f"Storey identified from audit users: "
                      f"{user_label(u)} id={uid}")
            storey_ids.add(uid)
    if not storey_ids:
        print("Could not identify Storey's Discord ID from DB, members, "
              "or audit users — only Cowboys-channel overwrites below "
              "can be shown.")

    def actor_label(uid):
        if not uid:
            return "unknown"
        if uid in users:
            return user_label(users[uid])
        if uid in member_by_id:
            return user_label(member_by_id[uid]["user"])
        return f"id={uid}"

    relevant = []
    for e in entries:
        action = e.get("action_type")
        target = str(e.get("target_id") or "")
        options = e.get("options") or {}
        if action in OVERWRITE_ACTIONS:
            # target_id is the channel; options.id is the overwritten
            # role ("0") or member ("1").
            if str(options.get("id") or "") in storey_ids | cowboys_role_ids \
                    or target in cowboys_ids \
                    or "cowboy" in str(options.get("role_name") or "").lower():
                relevant.append(e)
        elif target in storey_ids:
            relevant.append(e)
    relevant.sort(key=lambda e: int(e["id"]))

    if not relevant:
        print("NO relevant audit entries: no kick, ban, role update, "
              "member update, or channel-overwrite change involving "
              "Storey (or a visible Cowboys channel) in the last "
              "45 days.")
    for e in relevant:
        action = e["action_type"]
        options = e.get("options") or {}
        extra = ""
        if action in OVERWRITE_ACTIONS:
            chan = channel_by_id.get(str(e.get("target_id") or ""))
            extra = (f" channel=#{clean(chan['name']) if chan else e.get('target_id')}"
                     f" overwritten={options.get('id')}"
                     f" type={'member' if options.get('type') == '1' else 'role'}"
                     f" role_name={clean(options.get('role_name'))}")
        print(f"AUDIT {snowflake_time(e['id']).isoformat()} "
              f"{ACTIONS[action]} actor={actor_label(e.get('user_id'))} "
              f"target={e.get('target_id')}{extra} "
              f"changes={summarise_changes(e, role_by_id)} "
              f"reason={clean(e.get('reason'))}")

    print("Reminder: Discord has no 'left a text channel' event, and a "
          "voluntary server leave is not audit-logged. Kick/ban/role "
          "removal/overwrite changes by an admin would appear above.")


if __name__ == "__main__":
    main()
