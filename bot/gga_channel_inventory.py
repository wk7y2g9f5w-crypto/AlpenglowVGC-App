"""Read-only channel inventory for the GGA Discord guild.

Purpose (Cayden, 2026-12-31): gather the data needed to discuss how the
GGA server's channels might be consolidated. This script only reads the
server layout. It cannot change roles, channels, permissions, messages,
or any other Discord state: its API helper accepts GET requests only.

Usage (from the Render Shell, where the live DISCORD_TOKEN is an env
var), with this file in bot/ next to setup_gate.py:
    cd /opt/render/project/src/bot
    python3 gga_channel_inventory.py
    python3 gga_channel_inventory.py --json /tmp/gga-channel-inventory.json

The token is read ONLY from the DISCORD_TOKEN environment variable and
is never printed. bot/.env is deliberately not consulted because the
token stored there is stale.

Output:
- the guild's role id -> name map;
- every bot-visible channel, grouped by category in position order,
  with its type, parent category, topic prefix, age of its last message
  (derived locally from the last_message_id snowflake), and a compact
  summary of who can view it;
- a footer with counts per category and total channels by type.

IMPORTANT CAVEAT (learned 2026-12-04): Discord's List Guild Channels
endpoint only returns channels the BOT can view. Locked channels the bot
cannot view will not appear here — a missing channel is not proof it is
gone. Counts below are counts of what the bot can see.
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import setup_gate as sg  # noqa: E402  (pure overwrite helpers only)
from src import gate_config as gc  # noqa: E402

API = "https://discord.com/api/v10"  # api.discord.com is blocked; discord.com/api works
GUILD_ID = gc.GGA_GUILD_ID

VIEW_CHANNEL = 1 << 10
TYPE_CATEGORY = 4

DISCORD_EPOCH_MS = 1_420_070_400_000
MS_PER_DAY = 86_400_000

# Discord channel types (discord.com/developers/docs/resources/channel).
TYPE_LABEL = {
    0: "text",
    1: "dm",
    2: "voice",
    3: "group-dm",
    4: "category",
    5: "announcement",
    10: "announcement-thread",
    11: "public-thread",
    12: "private-thread",
    13: "stage",
    14: "directory",
    15: "forum",
    16: "media",
}


def load_token():
    """The bot token from the environment only. Never printed, and the
    stale bot/.env token is deliberately not used as a fallback."""
    tok = os.environ.get("DISCORD_TOKEN")
    if not tok:
        raise SystemExit(
            "DISCORD_TOKEN is not set in the environment. Run this in "
            "the Render Shell, where the live token is available.")
    return tok


class ApiError(Exception):
    def __init__(self, method, path, code, body):
        super().__init__(f"Discord API {code} on {method} {path}: {body}")
        self.method, self.path, self.code, self.body = method, path, code, body


def api(method, path, _retries=2):
    """One Discord REST call, modeled on setup_gate.api() (custom
    User-Agent because urllib's default is Cloudflare-blocked, plus
    429 retry). GET is the only method this inventory is allowed to use;
    anything else is refused before a request is even built."""
    if method != "GET":
        raise ValueError(
            f"gga_channel_inventory is read-only; refusing {method} {path}")
    req = urllib.request.Request(
        API + path, method="GET",
        headers={"Authorization": "Bot " + load_token(),
                 "Content-Type": "application/json",
                 "User-Agent": "AlpenglowVGC-gga-channel-inventory/1.0 "
                               "(read-only GGA channel inventory)"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        response_body = e.read().decode()
        if e.code == 429 and _retries > 0:
            try:
                wait = float(
                    json.loads(response_body).get("retry_after", 1)) + 0.25
            except Exception:
                wait = 2.0
            print(f"  rate-limited, waiting {wait:.1f}s and retrying "
                  f"GET {path}")
            time.sleep(wait)
            return api(method, path, _retries - 1)
        raise ApiError(method, path, e.code, response_body[:400])


# ------------------------------------------------------------ pure bits

def clean(value):
    """One-line, separator-safe text for names and summaries."""
    return " ".join(str(value or "").replace("|", "/").split())


def clean_role_name(value):
    """Role names in the comma-separated view summary cannot contain
    the separator itself."""
    return clean(value).replace(",", "/")


def channel_type_label(channel_type):
    try:
        numeric = int(channel_type)
    except (TypeError, ValueError):
        return f"type{channel_type}"
    return TYPE_LABEL.get(numeric, f"type{numeric}")


def snowflake_timestamp_ms(snowflake):
    """Creation time (Unix ms) encoded in a Discord snowflake id, or
    None when there is no usable id."""
    if snowflake in (None, ""):
        return None
    try:
        value = int(snowflake)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    return (value >> 22) + DISCORD_EPOCH_MS


def last_message_age_days(last_message_id, now_ms=None):
    """Whole days between a channel's last message and now, derived
    from the message snowflake (no message fetch needed). None when
    the channel has no last_message_id."""
    ts = snowflake_timestamp_ms(last_message_id)
    if ts is None:
        return None
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    return max(0, (int(now_ms) - ts) // MS_PER_DAY)


def topic_summary(topic, limit=60):
    """First `limit` chars of a channel topic, one line, or '-'."""
    text = clean(topic)
    if not text:
        return "-"
    return text[:limit]


def _topic_field(topic):
    return topic_summary(topic).replace("\\", "\\\\").replace('"', '\\"')


def role_map(roles):
    """Role id -> name, ordered by role position (highest first), then
    name/id so the output is deterministic."""
    ordered = sorted(
        roles or [],
        key=lambda r: (-int(r.get("position", 0)),
                       clean(r.get("name", "")), str(r.get("id", ""))))
    return {str(r.get("id", "")): clean(r.get("name", ""))
            for r in ordered}


def view_summary(channel, parent, role_by_id):
    """Compact who-can-view summary from permission overwrites.

    The channel's own overwrite wins over its category's (the same
    effective-entry rule setup_gate uses). When the effective @everyone
    entry denies View Channel, the summary lists the role names whose
    effective overwrite allows View Channel — or 'admin-only' when no
    role has an explicit allow (administrators bypass overwrites, and
    individual member overwrites are not summarised). Otherwise
    @everyone can view and the summary is 'everyone'.
    """
    chan_ow = channel.get("permission_overwrites")
    cat_ow = (parent or {}).get("permission_overwrites")
    everyone = sg.effective_entry(chan_ow, cat_ow, GUILD_ID)
    if not sg.view_denied(everyone):
        return "everyone"
    allowed = []
    for rid, role in role_by_id.items():
        if rid == GUILD_ID:
            continue
        entry = sg.effective_entry(chan_ow, cat_ow, rid)
        if sg.view_allowed(entry):
            allowed.append(clean_role_name(role.get("name", "")))
    if not allowed:
        return "admin-only"
    return "roles:" + ",".join(allowed)


def _channel_record(channel, parent, role_by_id, now_ms):
    age = last_message_age_days(channel.get("last_message_id"), now_ms)
    record = {
        "id": str(channel.get("id", "")),
        "name": clean(channel.get("name", "")),
        "type": channel.get("type"),
        "type_label": channel_type_label(channel.get("type")),
        "parent_id": (str(channel.get("parent_id"))
                      if channel.get("parent_id") else None),
        "parent_name": clean(parent["name"]) if parent else None,
        "position": channel.get("position", 0),
        "topic": topic_summary(channel.get("topic")),
        "last_message_id": (str(channel.get("last_message_id"))
                            if channel.get("last_message_id") else None),
        "last_msg_age_days": age,
        "view": view_summary(channel, parent, role_by_id),
    }
    record["line"] = format_channel_line(record)
    return record


def format_channel_line(record):
    """The one compact inventory line for a channel record."""
    age = record["last_msg_age_days"]
    return (
        f"#{record['name']} [{record['id']}] "
        f"type={record['type_label']} "
        f"parent={record['parent_name'] or '-'} "
        f"topic=\"{_topic_field(record['topic'])}\" "
        f"last_msg_age_days={age if age is not None else '-'} "
        f"view={record['view']}")


def build_inventory(roles, channels, now_ms=None):
    """Group raw Discord role/channel payloads into the inventory
    structure used by both the text report and --json output. Pure:
    no I/O, `now_ms` is injectable for tests."""
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    raw_roles_by_id = {str(r.get("id", "")): r for r in roles or []}
    ordered_roles = role_map(roles)
    # Keep role objects in the same hierarchy order as the printed map;
    # view summaries then list higher roles first.
    roles_by_id = {rid: raw_roles_by_id[rid] for rid in ordered_roles
                   if rid in raw_roles_by_id}

    categories = sorted(
        (c for c in channels or [] if c.get("type") == TYPE_CATEGORY),
        key=lambda c: (c.get("position", 0), clean(c.get("name", "")),
                       str(c.get("id", ""))))
    cat_by_id = {str(c.get("id", "")): c for c in categories}

    chan_by_id = {str(c.get("id", "")): c for c in channels or []}

    def category_for(chan):
        """The category a non-category channel belongs to. Threads sit
        under a regular channel, so walk up to that channel's category;
        the inventory's parent field is the category, per the report
        format."""
        seen = set()
        pid = str(chan.get("parent_id") or "")
        while pid and pid not in seen:
            seen.add(pid)
            if pid in cat_by_id:
                return cat_by_id[pid]
            parent = chan_by_id.get(pid)
            if parent is None:
                return None
            pid = str(parent.get("parent_id") or "")
        return None

    def sort_key(c):
        return (c.get("position", 0), clean(c.get("name", "")),
                str(c.get("id", "")))

    groups = []
    grouped_ids = set()
    for cat in categories:
        children = sorted(
            (c for c in channels or []
             if c.get("type") != TYPE_CATEGORY
             and category_for(c) is cat),
            key=sort_key)
        grouped_ids.update(str(c.get("id", "")) for c in children)
        groups.append({
            "category": _channel_record(cat, None, roles_by_id, now_ms),
            "channels": [
                _channel_record(c, cat, roles_by_id, now_ms)
                for c in children],
        })

    uncategorized = sorted(
        (c for c in channels or []
         if c.get("type") != TYPE_CATEGORY
         and str(c.get("id", "")) not in grouped_ids),
        key=sort_key)

    by_type = {}
    for c in channels or []:
        label = channel_type_label(c.get("type"))
        by_type[label] = by_type.get(label, 0) + 1
    by_category = {}
    for group in groups:
        by_category[group["category"]["name"]] = len(group["channels"])
    if uncategorized:
        by_category["(no category)"] = len(uncategorized)

    return {
        "guild_id": GUILD_ID,
        "generated_at": datetime.fromtimestamp(
            now_ms / 1000, tz=timezone.utc).isoformat(),
        "roles": ordered_roles,
        "categories": groups,
        "uncategorized": [
            _channel_record(c, None, roles_by_id, now_ms)
            for c in uncategorized],
        "counts": {
            "per_category": by_category,
            "by_type": by_type,
            "total_channels": len(channels or []),
        },
    }


def format_inventory(inventory):
    """The full text report (also what --json mode prints)."""
    lines = [
        "GGA CHANNEL INVENTORY (read-only — GET requests only)",
        f"Guild: Golf Geeks Association ({inventory['guild_id']})",
        "CAVEAT: Discord only lists channels the bot can VIEW. Locked "
        "channels the bot cannot view are missing from this report — "
        "missing is not proof a channel is gone.",
        "",
        f"ROLES ({len(inventory['roles'])}):",
    ]
    for rid, name in inventory["roles"].items():
        lines.append(f"  {rid} = {name}")
    lines.append("")
    lines.append("CHANNELS:")
    for group in inventory["categories"]:
        lines.append(f"  {group['category']['line']}")
        for record in group["channels"]:
            lines.append(f"    {record['line']}")
    if inventory["uncategorized"]:
        lines.append("  (no category):")
        for record in inventory["uncategorized"]:
            lines.append(f"    {record['line']}")
    counts = inventory["counts"]
    lines.append("")
    lines.append("FOOTER:")
    lines.append("  Counts per category:")
    for name, count in counts["per_category"].items():
        lines.append(f"    {name}: {count}")
    by_type = ", ".join(
        f"{label}={counts['by_type'][label]}"
        for label in sorted(counts["by_type"]))
    lines.append(f"  Total channels by type: {by_type}")
    lines.append(f"  Total channels: {counts['total_channels']}")
    return "\n".join(lines)


# ---------------------------------------------------------------- main

def fetch_inventory(api_fn=api, now_ms=None):
    """The two read-only GETs behind the inventory, nothing else."""
    roles = api_fn("GET", f"/guilds/{GUILD_ID}/roles")
    channels = api_fn("GET", f"/guilds/{GUILD_ID}/channels")
    return build_inventory(roles, channels, now_ms=now_ms)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Read-only GGA channel inventory (GET requests only).")
    ap.add_argument("--json", dest="json_path", metavar="PATH",
                    help="also write the same inventory as JSON to PATH")
    args = ap.parse_args(argv)

    inventory = fetch_inventory()
    if args.json_path:
        parent_dir = os.path.dirname(os.path.abspath(args.json_path))
        os.makedirs(parent_dir, exist_ok=True)
        with open(args.json_path, "w", encoding="utf-8") as fh:
            json.dump(inventory, fh, indent=2)
            fh.write("\n")
        print(f"JSON inventory written to {args.json_path}")
    print(format_inventory(inventory))
    return 0


if __name__ == "__main__":
    sys.exit(main())
