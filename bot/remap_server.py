"""Remap the Alpenglow TEST server to the GGA layout (from Cayden's video).

Usage (from the Render Shell, where DISCORD_TOKEN is an env var):
    python3 remap_server.py            # dry run: prints the plan, changes nothing
    python3 remap_server.py --apply    # deletes/creates/moves for real

Pure REST (no gateway), same style as setup_server.py. Idempotent: rerunning
converges on the layout. The token is read from the environment (or .env for
local use) and never printed.

SAFETY: refuses to touch any guild other than AlpenglowVGC
(1552784688576466994). Anything in AlpenglowVGC that is not in
server_layout_gga.json is DELETED (Cayden's call, 2026-12-02 — target
changed from the test server to the main server the same day).

What the video cannot show (and the script does not invent):
- Permission overwrites. Channels marked "private" in the layout (lock icon in
  the video: clubhouse, moderator-only, the 12 team channels) are created OPEN;
  the video does not say which roles may see them, and AlpenglowVGC does
  not have GGA's roles. They are listed in the final report for hand-locking.
- Announcement channels (type 5) need the guild to be a Community server.
  The script reads the guild's features first; on a non-Community guild the
  announcement specs are treated as plain text everywhere (plan, create,
  verify) so a rerun converges instead of deleting and recreating them
  forever. If Discord still rejects one, it falls back to text and reports it.
- Positions are set with a bulk PATCH carrying positions only: Discord
  rejects a bulk call that changes parent_id on more than one channel at a
  time (40009), so parent moves use individual PATCH calls.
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
LAYOUT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "server_layout_gga.json")

TEXT, VOICE, NEWS, CATEGORY = 0, 2, 5, 4
TYPE_NAMES = {TEXT: "text", VOICE: "voice", NEWS: "announcement", CATEGORY: "category"}
MANAGE_CHANNELS = 1 << 4
ADMINISTRATOR = 1 << 3

# (layout type string, Discord channel type)
TYPE_MAP = {"text": TEXT, "voice": VOICE, "announcement": NEWS}


def load_token():
    tok = os.environ.get("DISCORD_TOKEN")
    if tok:
        return tok
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if os.path.exists(env_path):
        with open(env_path) as f:
            for line in f:
                if line.startswith("DISCORD_TOKEN"):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit("DISCORD_TOKEN not found (env var or .env)")


_TOKEN = None


def get_token():
    """Resolved lazily so the planning logic is importable (and testable)
    without a token present."""
    global _TOKEN
    if _TOKEN is None:
        _TOKEN = load_token()
    return _TOKEN


def api(method, path, data=None, _retries=2):
    req = urllib.request.Request(
        API + path,
        data=json.dumps(data).encode() if data is not None else None,
        method=method,
        headers={
            "Authorization": f"Bot {get_token()}",
            "Content-Type": "application/json",
            "User-Agent": "AlpenglowVC-remap/1.0 (discord bot server remap)",
        },
    )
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
            return api(method, path, data, _retries - 1)
        raise ApiError(method, path, e.code, body)


class ApiError(Exception):
    def __init__(self, method, path, code, body):
        super().__init__(f"Discord API {code} on {method} {path}: {body}")
        self.method, self.path, self.code, self.body = method, path, code, body


def load_layout():
    with open(LAYOUT_PATH) as f:
        return json.load(f)["categories"]


def effective_type(spec_type, community):
    """Discord channel type for a layout spec. Announcement channels only
    exist in Community servers; on any other guild the same channel is a
    plain text channel — and the plan must treat it as one, or every rerun
    would delete the text channel and fail to recreate the announcement
    one, forever."""
    if spec_type == "announcement" and not community:
        return TEXT
    return TYPE_MAP[spec_type]


def desired_channels(layout, community=True):
    """{(name, type): (category_name, spec)} for every channel in the layout."""
    out = {}
    for cat in layout:
        for spec in cat["channels"]:
            out[(spec["name"], effective_type(spec["type"], community))] = (
                cat["name"], spec)
    return out


def build_position_payload(channels, layout, community=True):
    """Bulk position payload: [{"id", "position"}] for every category and
    channel, in layout order. Positions ONLY — Discord rejects a bulk call
    that changes parent_id on more than one channel at a time (40009), so
    parent moves are done with individual PATCH calls elsewhere."""
    cat_by_name = {c["name"]: c for c in channels if c["type"] == CATEGORY}
    payload = []
    for i, cat in enumerate(layout):
        payload.append({"id": cat_by_name[cat["name"]]["id"], "position": i})
        kids = [c for c in channels
                if c.get("parent_id") == cat_by_name[cat["name"]]["id"]]
        ordered = sorted(
            kids,
            key=lambda c: next(
                (j for j, s in enumerate(cat["channels"])
                 if s["name"] == c["name"]
                 and effective_type(s["type"], community) == c["type"]),
                999))
        for j, c in enumerate(ordered):
            payload.append({"id": c["id"], "position": j})
    return payload


def check_order(channels, layout):
    """Layout-order mismatches in the visible order, [] when it matches."""
    problems = []
    cats = sorted((c for c in channels if c["type"] == CATEGORY),
                  key=lambda c: c.get("position", 0))
    want_cats = [c["name"] for c in layout]
    got_cats = [c["name"] for c in cats]
    if got_cats != want_cats:
        problems.append(f"categories in order {got_cats}, want {want_cats}")
    cat_ids = {c["name"]: c["id"] for c in cats}
    for cat in layout:
        kids = sorted(
            (c for c in channels
             if c.get("parent_id") == cat_ids.get(cat["name"])),
            key=lambda c: c.get("position", 0))
        want = [s["name"] for s in cat["channels"]]
        got = [c["name"] for c in kids]
        if got != want:
            problems.append(f"in '{cat['name']}': {got}, want {want}")
    return problems


def build_plan(current, layout, community=True):
    """Pure diff of the guild's current channels against the layout.

    current: list of channel dicts from GET /guilds/{id}/channels.
    Returns dict with: keep (existing, already right), move (existing, wrong
    parent), create (specs to create), delete_channels, delete_categories,
    create_categories (names, in layout order), keep_categories (names).
    Matching is by (name, type) for channels and by name for categories.
    """
    want = desired_channels(layout, community)
    want_cat_names = [c["name"] for c in layout]

    cur_cats = {c["name"]: c for c in current if c["type"] == CATEGORY}
    cur_chans = [c for c in current if c["type"] != CATEGORY]

    # One existing channel per desired (name, type); extras are deleted.
    by_key = {}
    for c in cur_chans:
        by_key.setdefault((c["name"], c["type"]), []).append(c)

    plan = {"keep": [], "move": [], "create": [], "delete_channels": [],
            "create_categories": [], "keep_categories": [],
            "delete_categories": []}
    for name in want_cat_names:
        if name in cur_cats:
            plan["keep_categories"].append(name)
        else:
            plan["create_categories"].append(name)
    for c in current:
        if c["type"] == CATEGORY and c["name"] not in want_cat_names:
            plan["delete_categories"].append(c)

    for (name, ctype), (cat_name, spec) in want.items():
        matches = by_key.get((name, ctype), [])
        if not matches:
            plan["create"].append((cat_name, spec))
            continue
        keep = matches[0]
        for extra in matches[1:]:
            plan["delete_channels"].append(extra)
        if keep.get("parent_id") != (cur_cats.get(cat_name) or {}).get("id"):
            plan["move"].append((keep, cat_name))
        else:
            plan["keep"].append(keep)
    for (name, ctype), matches in by_key.items():
        if (name, ctype) not in want:
            plan["delete_channels"].extend(matches)
    return plan


def check_manage_channels(gid):
    """Preflight: the bot needs Manage Channels (or Administrator) in the guild."""
    me = api("GET", "/users/@me")
    member = api("GET", f"/guilds/{gid}/members/{me['id']}")
    roles = api("GET", f"/guilds/{gid}/roles")
    by_id = {r["id"]: r for r in roles}
    perms = 0
    for rid in [gid] + member["roles"]:  # @everyone id == guild id
        perms |= int(by_id.get(rid, {}).get("permissions", "0"))
    if not (perms & ADMINISTRATOR) and not (perms & MANAGE_CHANNELS):
        raise SystemExit(
            "Bot lacks Manage Channels in this guild (and is not Administrator). "
            "Grant it in Server Settings > Roles, then rerun.")
    print("Preflight: bot has Manage Channels.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true",
                    help="actually make changes (default is dry run)")
    args = ap.parse_args()

    layout = load_layout()
    n_want = sum(len(c["channels"]) for c in layout)
    print(f"Layout: {len(layout)} categories, {n_want} channels "
          f"({LAYOUT_PATH})")
    print(f"Mode: {'APPLY' if args.apply else 'DRY RUN (no changes)'}")

    guilds = api("GET", "/users/@me/guilds")
    guild = next((g for g in guilds if g["id"] == TARGET_GUILD_ID), None)
    if not guild:
        raise SystemExit(
            f"Target guild {TARGET_GUILD_ID} not found. Is the bot still in it?")
    print(f"Guild: {guild['name']} ({guild['id']}) — AlpenglowVGC only, refusing "
          f"any other guild by design.")
    guild_full = api("GET", f"/guilds/{TARGET_GUILD_ID}")
    community = "COMMUNITY" in guild_full.get("features", [])
    print(f"Community server: {'yes' if community else 'no'} — announcement "
          f"channels in the layout will be created as "
          f"{'announcement channels' if community else 'plain text channels'}.")

    if args.apply:
        check_manage_channels(TARGET_GUILD_ID)

    current = api("GET", f"/guilds/{TARGET_GUILD_ID}/channels")
    plan = build_plan(current, layout, community)

    print(f"\nPlan — keep {len(plan['keep'])}, move {len(plan['move'])}, "
          f"create {len(plan['create'])} channels; "
          f"delete {len(plan['delete_channels'])} channels; "
          f"create {len(plan['create_categories'])} / keep "
          f"{len(plan['keep_categories'])} / delete "
          f"{len(plan['delete_categories'])} categories.")
    for c in plan["delete_channels"]:
        print(f"  DELETE #{c['name']} ({TYPE_NAMES.get(c['type'], c['type'])})")
    for c in plan["delete_categories"]:
        print(f"  DELETE category '{c['name']}'")
    for name in plan["create_categories"]:
        print(f"  CREATE category '{name}'")
    for cat_name, spec in plan["create"]:
        print(f"  CREATE #{spec['name']} "
              f"({TYPE_NAMES[effective_type(spec['type'], community)]}) "
              f"under '{cat_name}'")
    for ch, cat_name in plan["move"]:
        print(f"  MOVE #{ch['name']} under '{cat_name}'")

    if not args.apply:
        print("\nDry run done — nothing changed. Rerun with --apply to do it.")
        return 0

    errors, notes = [], []
    if not community:
        notes.append("announcement channels are plain text: the guild is not "
                     "a Community server (enable Community in Server Settings "
                     "to get real announcement channels)")

    def safe(label, fn):
        try:
            out = fn()
            time.sleep(0.4)
            return out
        except ApiError as e:
            print(f"  !! {label} failed: {e}")
            errors.append(f"{label}: {e}")
            return None
        except SystemExit as e:
            print(f"  !! {label} failed: {e}")
            errors.append(f"{label}: {e}")
            return None

    # 1. Delete unwanted channels, then unwanted categories.
    for c in plan["delete_channels"]:
        safe(f"delete #{c['name']}",
             lambda c=c: api("DELETE", f"/channels/{c['id']}"))
        print(f"  Deleted #{c['name']}")
    for c in plan["delete_categories"]:
        safe(f"delete category '{c['name']}'",
             lambda c=c: api("DELETE", f"/channels/{c['id']}"))
        print(f"  Deleted category '{c['name']}'")

    # 2. Create missing categories, in layout order.
    cats = api("GET", f"/guilds/{TARGET_GUILD_ID}/channels")
    cat_by_name = {c["name"]: c for c in cats if c["type"] == CATEGORY}
    for name in plan["create_categories"]:
        created = safe(f"create category '{name}'",
                       lambda name=name: api(
                           "POST", f"/guilds/{TARGET_GUILD_ID}/channels",
                           {"name": name, "type": CATEGORY}))
        if created:
            cat_by_name[name] = created
            print(f"  Created category '{name}'")

    # 3. Move kept channels into the right category.
    for ch, cat_name in plan["move"]:
        parent = cat_by_name.get(cat_name)
        if not parent:
            errors.append(f"move #{ch['name']}: category '{cat_name}' missing")
            continue
        safe(f"move #{ch['name']}",
             lambda ch=ch, parent=parent: api(
                 "PATCH", f"/channels/{ch['id']}", {"parent_id": parent["id"]}))
        print(f"  Moved #{ch['name']} under '{cat_name}'")

    # 4. Create missing channels, in layout order. On a non-Community guild
    # the announcement specs already resolve to text (see effective_type);
    # the try/except below is only a belt-and-braces fallback.
    for cat_name, spec in plan["create"]:
        parent = cat_by_name.get(cat_name)
        if not parent:
            errors.append(f"create #{spec['name']}: category '{cat_name}' missing")
            continue
        ctype = effective_type(spec["type"], community)
        body = {"name": spec["name"], "type": ctype, "parent_id": parent["id"]}
        created_as = ctype
        try:
            api("POST", f"/guilds/{TARGET_GUILD_ID}/channels", body)
            time.sleep(0.4)
        except ApiError as e:
            if ctype == NEWS:
                print(f"  !! #{spec['name']}: announcement type rejected "
                      f"({e.code}) — creating as plain text instead")
                notes.append(f"#{spec['name']}: announcement -> text "
                             f"(guild may not be a Community server)")
                created_as = TEXT
                safe(f"create #{spec['name']} as text",
                     lambda body=dict(body, type=TEXT): api(
                         "POST", f"/guilds/{TARGET_GUILD_ID}/channels", body))
            else:
                print(f"  !! create #{spec['name']} failed: {e}")
                errors.append(f"create #{spec['name']}: {e}")
                continue
        print(f"  Created #{spec['name']} ({TYPE_NAMES[created_as]}) "
              f"under '{cat_name}'")

    # 5. Set exact positions: categories in layout order, channels in order.
    # Positions only — no parent_id (Discord rejects bulk parent changes).
    final = api("GET", f"/guilds/{TARGET_GUILD_ID}/channels")
    payload = build_position_payload(final, layout, community)
    if safe("set positions",
            lambda: api("PATCH", f"/guilds/{TARGET_GUILD_ID}/channels",
                        payload)) is not None:
        print("  Positions set.")

    # 6. Verify against the layout.
    final = api("GET", f"/guilds/{TARGET_GUILD_ID}/channels")
    plan2 = build_plan(final, layout, community)
    print(f"\nVerify — keep {len(plan2['keep'])}, move {len(plan2['move'])}, "
          f"create {len(plan2['create'])}, delete "
          f"{len(plan2['delete_channels'])} channels; create "
          f"{len(plan2['create_categories'])} / delete "
          f"{len(plan2['delete_categories'])} categories.")
    order_problems = check_order(final, layout)
    if order_problems:
        print("  !! Order does not match the layout:")
        for p in order_problems:
            print("     - " + p)
    if plan2["create"] or plan2["delete_channels"] or plan2["move"] \
            or plan2["create_categories"] or plan2["delete_categories"] \
            or order_problems:
        print("  !! Server does NOT match the layout yet — rerun the script; "
              "it is idempotent.")
    else:
        print("  Server matches the layout.")

    # Locks the video showed but the script cannot reproduce.
    locked = [f"#{s['name']}" for cat in layout for s in cat["channels"]
              if s.get("private")]
    print("\nNOTE — created OPEN, need hand-locking (private in GGA, roles not "
          "visible in the video): " + ", ".join(locked))
    for n in notes:
        print("NOTE — " + n)
    if errors:
        print(f"\n{len(errors)} error(s):")
        for e in errors:
            print("  - " + e)
        return 1
    print("\nDone.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
