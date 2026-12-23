"""Remove the 4 ProTour channels from GGA's Discord Onboarding config
(Cayden's approvals, 2026-12-22/23).

Why: newcomer_lockdown.py --apply hid #teams-standings and #server-hub,
but Discord refuses to hide a channel its Onboarding config references
(400, code 350003 — "Onboarding channels must be readable by
@everyone"). The 4 channels below must come out of Onboarding first:

    #protour-hall-of-fame   1494897086649336068
    #protour-trophy-case    1494896882395119748
    #protour-schedule       1494895787124195368
    #protour-settings       1494895082112028784
    #start-here (swap-in)   1498117879684534272

History — read this before trusting any single run's output:
- The 2026-12-22 inspect (a2e849d) reported ONE prompt with ONE option
  ('yes') whose channel_ids were exactly the 4 targets, and its
  --apply died on Discord 50035 (an option's channel_ids must be
  1–100 long — emptying is invalid). Cayden ruled: swap that option
  to #start-here instead of emptying it.
- A later lockdown pre-check, reading the same GET through a separate
  script, counted 18 onboarding-referenced channels — more than the
  7 (3 defaults + 4) the inspect above implies — and the 62f9162
  --apply reportedly refused on a second, 16-channel option. (That
  refusal text named an option id/type no version of this script
  prints, so that report may itself be garbled; either way this
  version no longer cares which shape is live.)
- THIS version therefore enumerates EVERY prompt and EVERY option in
  inspect, and its transform handles every referencing option (rules
  below) instead of assuming exactly one referencing option exists.

Transform rules (anything outside them is a REFUSAL — no write):
- An option whose channel_ids are EXACTLY the 4 targets → swap to
  [#start-here] (Cayden's 2026-12-23 ruling; #start-here is the
  Welcome channel newcomers already see, and the swap keeps the
  option valid — it still grants 1 channel).
- An option whose channel_ids include ALL 4 targets among others →
  remove ONLY the 4, keep the rest (the list stays ≥1, stays valid).
- default_channel_ids: any of the 4 IDs there are simply dropped.
- Any other shape — an option holding only SOME of the targets with
  nothing else to keep it valid, a partial overlap, or a target ID
  anywhere else in the config — refuses with detail, no write.
  Nothing is ever dropped: no option, no prompt.

What this script does:
- Default run is INSPECT ONLY (read-only GET, zero writes): a FULL
  enumeration of every prompt and option (index, prompt id/title/
  type, option id/title, complete channel_ids and role_ids, with
  target-referencing options flagged), where each target is
  referenced, and the exact edits an --apply would make.
- --apply PUTs the full onboarding object back with ONLY those edits
  (enabled flag, titles, descriptions, role_ids and ordering resent
  unchanged), then GETs the config again and verifies: none of the 4
  IDs anywhere; the swapped option (if one existed) now has
  channel_ids == [#start-here]; every other option's channel_ids are
  unchanged except the 4 removed. Only after that verified success
  does --apply save a local snapshot to onboarding_config.json (next
  to this script) — a failed PUT never touches the local file.
  Nothing else in the repo reads that snapshot; it exists so the
  deployed copy can be diffed/resynced.
- --restore-local rewrites onboarding_config.json from the LIVE
  Discord GET, to resync a deployed copy that has diverged.
- Discord refusals print the FULL error body — top-level message plus
  every nested per-field error — never a traceback. (setup_gate.api()
  truncates error bodies at 400 chars, which hid the field errors on
  the first live --apply's 50035; this script therefore uses its own
  api_full() twin of sg.api() that keeps the whole body.)
- After a successful --apply, rerun the lockdown to finish the job:
      python3 newcomer_lockdown.py --apply

Conventions (same as setup_gate.py / newcomer_lockdown.py):
- Pure REST with the same custom User-Agent + 429 retry as
  setup_gate.api(), via this script's api_full() twin (identical
  except it does not truncate Discord error bodies); the token comes
  from the DISCORD_TOKEN env var (bot/.env locally is stale).
  Editing onboarding needs Manage Server; a 403 is reported
  cleanly, never a traceback.
- The transform (transform_onboarding) is a pure function of the GET
  response so it can be mock-tested offline; inspect and --apply run
  the exact same transform, so what inspect prints is what --apply
  would send.

Usage (from the Render Shell, where DISCORD_TOKEN is an env var), with
this file in bot/ next to setup_gate.py:
    cd /opt/render/project/src/bot
    python3 onboarding_unblock.py            # inspect (no writes)
    python3 onboarding_unblock.py --apply    # swap/trim + verify
    python3 onboarding_unblock.py --restore-local  # resync local file
"""
import argparse
import copy
import json
import os
import sys
import time
import urllib.error
import urllib.request

import setup_gate as sg
from src import gate_config as gc

GUILD_ID = gc.GGA_GUILD_ID

# (channel id, label) — the 4 channels blocked by onboarding.
TARGETS = [
    ("1494897086649336068", "#protour-hall-of-fame"),
    ("1494896882395119748", "#protour-trophy-case"),
    ("1494895787124195368", "#protour-schedule"),
    ("1494895082112028784", "#protour-settings"),
]
TARGET_IDS = {cid for cid, _ in TARGETS}
TARGET_LABEL = dict(TARGETS)

# Swap-in channel: #start-here, the ⛳ Welcome channel newcomers
# already see. Hardcoded per Cayden's 2026-12-23 ruling; the ID was
# verified in the 2026-12-22 lockdown inventory:
#   ⛳ Welcome | #start-here [1498117879684534272]
START_HERE_ID = "1498117879684534272"
START_HERE_LABEL = "#start-here"

ONBOARDING_PATH = f"/guilds/{GUILD_ID}/onboarding"

# Local snapshot of the onboarding config, next to this script. Written
# ONLY by --restore-local, or by --apply after a verified successful
# PUT. Nothing else in the repo reads it (verified by grep 2026-12-22:
# no reference to "onboarding_config" anywhere in bot/, api/, tools/).
LOCAL_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "onboarding_config.json")


class UncoveredShape(Exception):
    """A target reference (or side effect) the transform rules don't
    cover. Raised by the transform; the caller must NOT write."""


def api_full(method, path, body=None, _retries=2):
    """setup_gate.api() twin that keeps the FULL Discord error body.

    sg.api() truncates error bodies to 400 chars, which cuts off the
    nested per-field errors of a 50035 — the first live --apply saw
    only "Invalid Form Body" with no field named. Same conventions
    otherwise: token via sg.load_token(), same base URL and
    User-Agent, same 429 retry. Raises sg.ApiError with the whole
    body on failure."""
    req = urllib.request.Request(
        sg.API + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "Bot " + sg.load_token(),
                 "Content-Type": "application/json",
                 "User-Agent": "AlpenglowVGC-gate-setup/1.0 "
                               "(discord new-member gate setup)"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        if e.code == 429 and _retries > 0:
            try:
                wait = float(json.loads(raw).get("retry_after", 1)) + 0.25
            except Exception:
                wait = 2.0
            print(f"  rate-limited, waiting {wait:.1f}s and retrying "
                  f"{method} {path}")
            time.sleep(wait)
            return api_full(method, path, body, _retries - 1)
        raise sg.ApiError(method, path, e.code, raw)


def discord_message(err):
    """Best-effort human-readable message from a Discord ApiError."""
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


def _flatten_errors(node, path, out):
    """Flatten Discord's nested `errors` tree into 'path: message'
    lines, e.g. prompts.0.options.0.channel_ids: <message>."""
    if isinstance(node, dict):
        for key, val in node.items():
            if key == "_errors" and isinstance(val, list):
                for entry in val:
                    if isinstance(entry, dict):
                        msg = entry.get("message") or str(entry)
                        code = entry.get("code")
                        out.append(f"{path}: {msg}"
                                   + (f" [{code}]" if code else ""))
                    else:
                        out.append(f"{path}: {entry}")
            else:
                _flatten_errors(val, f"{path}.{key}" if path else key,
                                out)
    elif isinstance(node, list):
        for i, val in enumerate(node):
            _flatten_errors(val, f"{path}[{i}]", out)


def print_discord_error(err, context):
    """Print a Discord refusal in full: top-level message/code, every
    nested per-field error flattened, then the raw body. Never a
    traceback."""
    print(f"{context} — {discord_message(err)}")
    body = getattr(err, "body", "") or ""
    if not isinstance(body, str):
        body = (json.dumps(body, ensure_ascii=False)
                if isinstance(body, (dict, list)) else str(body))
    try:
        parsed = json.loads(body)
    except (ValueError, TypeError):
        parsed = None
    if isinstance(parsed, dict) and parsed.get("errors"):
        lines = []
        _flatten_errors(parsed["errors"], "", lines)
        if lines:
            print("  Field errors:")
            for line in lines:
                print(f"    - {line}")
    print("  Raw error body:")
    raw = (json.dumps(parsed, indent=2, ensure_ascii=False)
           if parsed is not None else body)
    for line in (raw or "(empty)").splitlines():
        print(f"    {line}")


def clean(name):
    return " ".join(str(name).replace("|", "/").split())


# ------------------------------------------------------- pure analysis

def find_references(ob):
    """Every place a target channel is referenced, in covered spots.

    Returns {channel_id: [reference, ...]} where each reference is a
    dict: {"kind": "default"} or {"kind": "option", "prompt_index",
    "prompt_title", "option_index", "option_title"}. Enumerates ALL
    prompts and ALL options — no early exit."""
    refs = {cid: [] for cid, _ in TARGETS}
    for cid in ob.get("default_channel_ids") or []:
        if cid in TARGET_IDS:
            refs[cid].append({"kind": "default"})
    for pi, prompt in enumerate(ob.get("prompts") or []):
        for oi, opt in enumerate(prompt.get("options") or []):
            for cid in opt.get("channel_ids") or []:
                if cid in TARGET_IDS:
                    refs[cid].append({
                        "kind": "option",
                        "prompt_index": pi,
                        "prompt_title": prompt.get("title"),
                        "option_index": oi,
                        "option_title": opt.get("title"),
                    })
    return refs


def deep_find(obj, target_ids, path="$"):
    """Paths of every occurrence of a target ID anywhere in obj —
    as a list element or a scalar value. Used to catch reference
    shapes the transform rules don't cover, and to verify the
    result."""
    hits = []
    if isinstance(obj, dict):
        for key, val in obj.items():
            hits += deep_find(val, target_ids, f"{path}.{key}")
    elif isinstance(obj, list):
        for i, val in enumerate(obj):
            hits += deep_find(val, target_ids, f"{path}[{i}]")
    elif isinstance(obj, str) and obj in target_ids:
        hits.append(path)
    return hits


def _covered_path(path):
    """True when a deep_find path is one of the two spots the
    transform rules handle: $.default_channel_ids[...] or
    $.prompts[i].options[j].channel_ids[...]."""
    parts = path.lstrip("$").lstrip(".").split(".") if path != "$" else []
    if not parts:
        return False
    if parts[0].startswith("default_channel_ids"):
        return len(parts) == 1
    if parts[0].startswith("prompts[") and len(parts) == 3:
        return (parts[1].startswith("options[")
                and parts[2].startswith("channel_ids["))
    return False


def transform_onboarding(ob):
    """Return (new_ob, edits, consequences, plan) applying the
    module-docstring rules to EVERY referencing option. new_ob is a
    deep copy — everything not edited is byte-identical to the
    input. `plan` records what was done for post-PUT verification:
    {"swapped": [(pi, oi, option_id), ...],
     "trimmed": {(pi, oi): [expected channel_ids after trim]},
     "defaults_removed": [channel_id, ...]}.
    Raises UncoveredShape (no write allowed) when a target appears
    somewhere the rules don't cover, or in an option shape they
    don't cover (only some targets, or some targets and nothing
    else would remain valid)."""
    # Refuse on any reference shape the rules don't cover.
    for path in deep_find(ob, TARGET_IDS):
        if not _covered_path(path):
            raise UncoveredShape(
                f"target channel referenced at {path}, which the "
                f"transform rules do not cover — refusing, no write")

    new = copy.deepcopy(ob)
    edits, consequences = [], []
    plan = {"swapped": [], "trimmed": {}, "defaults_removed": []}

    defaults = new.get("default_channel_ids")
    if isinstance(defaults, list):
        removed = [c for c in defaults if c in TARGET_IDS]
        if removed:
            new["default_channel_ids"] = [
                c for c in defaults if c not in TARGET_IDS]
            plan["defaults_removed"] = removed
            for cid in removed:
                edits.append(
                    f"default_channel_ids: remove "
                    f"{TARGET_LABEL[cid]} [{cid}]")

    for pi, prompt in enumerate(new.get("prompts") or []):
        ptitle = clean(prompt.get("title") or "(untitled prompt)")
        options = prompt.get("options")
        if not isinstance(options, list):
            continue  # no options — nothing can reference the targets
        for oi, opt in enumerate(options):
            otitle = clean(opt.get("title") or "(untitled option)")
            oid = opt.get("id")
            chan_ids = opt.get("channel_ids")
            if not isinstance(chan_ids, list):
                continue
            present = [c for c in chan_ids if c in TARGET_IDS]
            if not present:
                continue
            where = (f"prompt[{pi}] '{ptitle}' (id={prompt.get('id')}, "
                     f"type={prompt.get('type')}) option[{oi}] "
                     f"'{otitle}' (id={oid})")
            if set(chan_ids) == TARGET_IDS and \
                    len(chan_ids) == len(TARGET_IDS):
                # Rule (a): exactly the 4 targets → swap wholesale.
                opt["channel_ids"] = [START_HERE_ID]
                plan["swapped"].append((pi, oi, oid))
                edits.append(
                    f"{where}: channel_ids: "
                    f"[{', '.join(chan_ids)}] → "
                    f"[{START_HERE_ID} {START_HERE_LABEL}] (swap)")
                consequences.append(
                    f"Answering '{otitle}' on prompt[{pi}] "
                    f"'{ptitle}' would grant {START_HERE_LABEL} "
                    f"only — the 4 ProTour channels are no longer "
                    f"granted by Onboarding, so the lockdown can "
                    f"hide them")
            elif TARGET_IDS.issubset(set(chan_ids)):
                # Rule (b): all 4 among others → remove only the 4.
                kept = [c for c in chan_ids if c not in TARGET_IDS]
                opt["channel_ids"] = kept
                plan["trimmed"][(pi, oi)] = kept
                edits.append(
                    f"{where}: channel_ids: remove the 4 ProTour "
                    f"channels, keep {len(kept)}: {kept} (trim)")
                consequences.append(
                    f"Answering '{otitle}' on prompt[{pi}] "
                    f"'{ptitle}' would no longer grant the 4 "
                    f"ProTour channels; its other "
                    f"{len(kept)} channel(s) are unchanged")
            else:
                # Partial overlap / subset-only: not covered.
                raise UncoveredShape(
                    f"{where} channel_ids are {chan_ids}: they "
                    f"contain only {sorted(set(present))} of the 4 "
                    f"target channels"
                    + ("" if len(chan_ids) > len(present) else
                       " and nothing else — removing them would "
                       "leave the option invalid")
                    + " — the transform rules do not cover this "
                      "shape; refusing, no write")
            if opt.get("role_ids"):
                consequences.append(
                    f"{where} also keeps its role_ids "
                    f"{opt['role_ids']} (unchanged)")

    # Belt and braces: nothing target-shaped may survive.
    leftovers = deep_find(new, TARGET_IDS)
    if leftovers:
        raise UncoveredShape(
            f"transform left target references at {leftovers} — "
            f"refusing, no write")
    return new, edits, consequences, plan


def verify_after(before, after, plan):
    """Check a post-PUT config against the pre-PUT one and the plan.
    Returns a list of problems (empty = verified):
    - no target ID anywhere in `after`;
    - the swapped option(s) now have channel_ids == [#start-here];
    - trimmed options have exactly the planned channel_ids;
    - every OTHER option's channel_ids and every option's role_ids
      are unchanged; default_channel_ids equal the original minus
      the removed targets; prompt count/order unchanged."""
    problems = []
    leftovers = deep_find(after, TARGET_IDS)
    if leftovers:
        problems.append(f"target channel IDs still appear at "
                        f"{leftovers}")

    b_prompts = before.get("prompts") or []
    a_prompts = after.get("prompts") or []
    if len(a_prompts) != len(b_prompts):
        problems.append(f"prompt count changed: {len(b_prompts)} → "
                        f"{len(a_prompts)}")
    swapped = {(pi, oi) for pi, oi, _oid in plan["swapped"]}
    for pi, bp in enumerate(b_prompts):
        if pi >= len(a_prompts):
            break
        ap = a_prompts[pi]
        b_opts = bp.get("options") or []
        a_opts = ap.get("options") or []
        if len(a_opts) != len(b_opts):
            problems.append(f"prompt[{pi}] option count changed: "
                            f"{len(b_opts)} → {len(a_opts)}")
            continue
        for oi, bo in enumerate(b_opts):
            ao = a_opts[oi]
            if ao.get("role_ids") != bo.get("role_ids"):
                problems.append(
                    f"prompt[{pi}] option[{oi}] role_ids changed: "
                    f"{bo.get('role_ids')} → {ao.get('role_ids')}")
            if (pi, oi) in swapped:
                if ao.get("channel_ids") != [START_HERE_ID]:
                    problems.append(
                        f"prompt[{pi}] option[{oi}] was swapped "
                        f"but channel_ids are "
                        f"{ao.get('channel_ids')}, expected "
                        f"[{START_HERE_ID}]")
            elif (pi, oi) in plan["trimmed"]:
                if ao.get("channel_ids") != plan["trimmed"][(pi, oi)]:
                    problems.append(
                        f"prompt[{pi}] option[{oi}] was trimmed "
                        f"but channel_ids are "
                        f"{ao.get('channel_ids')}, expected "
                        f"{plan['trimmed'][(pi, oi)]}")
            elif ao.get("channel_ids") != bo.get("channel_ids"):
                problems.append(
                    f"prompt[{pi}] option[{oi}] channel_ids "
                    f"changed unexpectedly: "
                    f"{bo.get('channel_ids')} → "
                    f"{ao.get('channel_ids')}")

    expected_defaults = [c for c in (before.get("default_channel_ids")
                                     or [])
                         if c not in TARGET_IDS]
    if (after.get("default_channel_ids") or []) != expected_defaults:
        problems.append(
            f"default_channel_ids are "
            f"{after.get('default_channel_ids')}, expected "
            f"{expected_defaults} (original minus targets)")
    if after.get("enabled") != before.get("enabled"):
        problems.append(f"enabled changed: {before.get('enabled')} "
                        f"→ {after.get('enabled')}")
    return problems


def summarize(ob):
    """One-line shape summary of an onboarding config."""
    prompts = ob.get("prompts") or []
    n_options = sum(len(p.get("options") or []) for p in prompts)
    return (f"enabled={ob.get('enabled')} "
            f"default_channel_ids={len(ob.get('default_channel_ids') or [])} "
            f"prompts={len(prompts)} options={n_options}")


def print_enumeration(ob):
    """FULL enumeration of the config: every prompt (index, id,
    title, type, required, single_select, in_onboarding) and every
    option (index, id, title, complete channel_ids and role_ids),
    flagging any option that references a target. No early exit —
    this is the ground truth both earlier runs lacked."""
    prompts = ob.get("prompts") or []
    print(f"\nFULL ENUMERATION — {len(prompts)} prompt(s), "
          f"{len(ob.get('default_channel_ids') or [])} "
          f"default_channel_ids:")
    print(f"  default_channel_ids = "
          f"{ob.get('default_channel_ids') or []}")
    for pi, prompt in enumerate(prompts):
        print(f"  prompt[{pi}] id={prompt.get('id')} "
              f"title='{clean(prompt.get('title') or '(untitled)')}' "
              f"type={prompt.get('type')} "
              f"required={prompt.get('required')} "
              f"single_select={prompt.get('single_select')} "
              f"in_onboarding={prompt.get('in_onboarding')}")
        options = prompt.get("options") or []
        if not options:
            print("    (no options)")
        for oi, opt in enumerate(options):
            chan_ids = opt.get("channel_ids") or []
            hits = [c for c in chan_ids if c in TARGET_IDS]
            flag = (f"  <<< REFERENCES TARGET(S): "
                    f"{[TARGET_LABEL[c] for c in hits]}"
                    if hits else "")
            print(f"    option[{oi}] id={opt.get('id')} "
                  f"title='{clean(opt.get('title') or '(untitled)')}'")
            print(f"      channel_ids={chan_ids}")
            print(f"      role_ids={opt.get('role_ids') or []}{flag}")


def print_affected_prompts(ob):
    """Full JSON of every prompt that references a target channel,
    shown raw so the exact pre-write state is on record."""
    shown = False
    for pi, prompt in enumerate(ob.get("prompts") or []):
        hit = any(TARGET_IDS.intersection(opt.get("channel_ids") or [])
                  for opt in prompt.get("options") or [])
        if not hit:
            continue
        shown = True
        print(f"\nFULL CONTENTS — prompt[{pi}] "
              f"'{clean(prompt.get('title') or '(untitled prompt)')}' "
              f"(type={prompt.get('type')}, "
              f"required={prompt.get('required')}, "
              f"single_select={prompt.get('single_select')}, "
              f"in_onboarding={prompt.get('in_onboarding')}):")
        print(json.dumps(prompt, indent=2, ensure_ascii=False))
    if not shown:
        print("\nFULL CONTENTS: no prompt references any target "
              "channel.")


def save_local_config(ob, why):
    """Write the local onboarding_config.json snapshot. Call ONLY
    after a successful, verified Discord PUT, or via --restore-local
    — a failed PUT must never leave the local file modified."""
    with open(LOCAL_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(ob, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"Local snapshot saved ({why}): {LOCAL_CONFIG_PATH}")


def print_references(refs):
    for cid, label in TARGETS:
        entries = refs.get(cid) or []
        if not entries:
            print(f"  {label} [{cid}]: not referenced anywhere in "
                  f"the onboarding config")
            continue
        print(f"  {label} [{cid}]: {len(entries)} reference(s)")
        for ref in entries:
            if ref["kind"] == "default":
                print(f"    - default_channel_ids")
            else:
                print(f"    - prompt[{ref['prompt_index']}] "
                      f"'{clean(ref['prompt_title'] or '(untitled prompt)')}'"
                      f" → option[{ref['option_index']}] "
                      f"'{clean(ref['option_title'] or '(untitled option)')}'"
                      f" channel_ids")


# ---------------------------------------------------------------- modes

def fetch_onboarding():
    """GET the onboarding config; on ApiError print the full error
    and return None (never a traceback)."""
    try:
        return api_full("GET", ONBOARDING_PATH)
    except sg.ApiError as e:
        print_discord_error(e, "  FAILED to read the onboarding config")
        if e.code == 403:
            print("  A 403 here means the bot lacks Manage Server in "
                  "GGA, which Discord requires to view/edit "
                  "Onboarding. Nothing was changed.")
        return None


def inspect_mode():
    print("GGA ONBOARDING UNBLOCK — INSPECT (read-only, no writes)")
    print(f"Guild: Golf Geeks Association ({GUILD_ID})")
    ob = fetch_onboarding()
    if ob is None:
        return 1
    print(f"Config before: {summarize(ob)}")
    print_enumeration(ob)
    print("\nWHERE EACH TARGET CHANNEL IS REFERENCED:")
    print_references(find_references(ob))
    print_affected_prompts(ob)
    try:
        _new, edits, consequences, _plan = transform_onboarding(ob)
    except UncoveredShape as e:
        print(f"\nREFUSAL: {e}")
        print("No write would be made. Resolve the shape above "
              "manually (Server Settings → Onboarding), then rerun.")
        return 1
    print("\nEDITS AN --apply WOULD MAKE:")
    if edits:
        for line in edits:
            print(f"  - {line}")
    else:
        print("  (none — none of the 4 channels are referenced; "
              "nothing to change)")
    print("\nCONSEQUENCES:")
    if consequences:
        for line in consequences:
            print(f"  ! {line}")
    else:
        print("  (none)")
    print("\nEverything else in the config — enabled flag, prompt and "
          "option titles/descriptions, option role_ids, ordering — is "
          "resent byte-identical on the PUT.")
    print("Inspect only — nothing was changed. Rerun with --apply to "
          "apply, then run `python3 newcomer_lockdown.py --apply` to "
          "hide the channels.")
    return 0


def apply_mode():
    print("GGA ONBOARDING UNBLOCK — APPLY (remove the 4 ProTour "
          "channels from Onboarding; an exactly-4 option is swapped "
          "to #start-here)")
    print(f"Guild: Golf Geeks Association ({GUILD_ID})")
    ob = fetch_onboarding()
    if ob is None:
        return 1
    print(f"Config before: {summarize(ob)}")
    print_enumeration(ob)
    print("\nREFERENCES BEFORE:")
    print_references(find_references(ob))
    try:
        new_ob, edits, consequences, plan = transform_onboarding(ob)
    except UncoveredShape as e:
        print(f"\nREFUSAL: {e}")
        print("No write was made.")
        return 1
    if not edits:
        print("\nNothing to change — none of the 4 channels are "
              "referenced in the onboarding config. No write made.")
        return 0
    print("\nEDITS BEING APPLIED:")
    for line in edits:
        print(f"  - {line}")
    for line in consequences:
        print(f"  ! {line}")
    try:
        api_full("PUT", ONBOARDING_PATH, new_ob)
    except sg.ApiError as e:
        print_discord_error(
            e, "\nFAILED: Discord refused the onboarding update")
        if e.code == 403:
            print("A 403 here means the bot lacks Manage Server in "
                  "GGA, which Discord requires to edit Onboarding. "
                  "Nothing was changed.")
        print("The local onboarding_config.json was NOT touched "
              "(it is written only after a verified successful PUT).")
        return 1
    print("\nPUT accepted. Re-reading the config to verify…")
    after = fetch_onboarding()
    if after is None:
        print("Could not re-read the config — the PUT was accepted "
              "but the result is UNVERIFIED.")
        return 1
    print(f"Config after: {summarize(after)}")
    print("\nREFERENCES AFTER:")
    print_references(find_references(after))
    problems = verify_after(ob, after, plan)
    if problems:
        print("\nVERIFY FAILED:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    for pi, oi, oid in plan["swapped"]:
        print(f"Swap confirmed: prompt[{pi}] option[{oi}] "
              f"(id={oid}) channel_ids == [{START_HERE_ID}] "
              f"({START_HERE_LABEL})")
    for (pi, oi), kept in sorted(plan["trimmed"].items()):
        print(f"Trim confirmed: prompt[{pi}] option[{oi}] "
              f"channel_ids == {kept} (targets removed, rest kept)")
    print("\nVERIFIED: none of the 4 channel IDs appear anywhere in "
          "the onboarding config, and every other option is "
          "unchanged except the 4 removed.")
    save_local_config(after, "verified post-PUT config")
    print("Next step: run `python3 newcomer_lockdown.py --apply` to "
          "hide the 4 channels from @everyone.")
    return 0


def restore_local_mode():
    print("GGA ONBOARDING UNBLOCK — RESTORE LOCAL (rewrite "
          "onboarding_config.json from the LIVE Discord config)")
    print(f"Guild: Golf Geeks Association ({GUILD_ID})")
    ob = fetch_onboarding()
    if ob is None:
        return 1
    print(f"Live config: {summarize(ob)}")
    save_local_config(ob, "resync from live Discord GET")
    print("Note: this changes ONLY the local snapshot file — the "
          "Discord config itself is untouched, and the 4 channels "
          "stay onboarding-referenced until a successful --apply.")
    return 0


def main():
    ap = argparse.ArgumentParser(
        description="Remove the 4 ProTour channels from GGA's "
                    "Discord Onboarding (inspect by default; an "
                    "exactly-4 option is swapped to #start-here, "
                    "a superset option is trimmed).")
    ap.add_argument("--apply", action="store_true",
                    help="PUT the transformed config, then verify")
    ap.add_argument("--restore-local", action="store_true",
                    help="rewrite the local onboarding_config.json "
                         "snapshot from the live Discord GET "
                         "(no Discord writes)")
    args = ap.parse_args()
    if args.apply and args.restore_local:
        print("Refusing: --apply and --restore-local are mutually "
              "exclusive. Run them separately.")
        return 2
    if args.restore_local:
        return restore_local_mode()
    return apply_mode() if args.apply else inspect_mode()


if __name__ == "__main__":
    sys.exit(main())
