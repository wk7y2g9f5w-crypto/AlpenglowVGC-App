"""Remove the 4 ProTour channels from GGA's Discord Onboarding config
(Cayden's approval, 2026-12-22).

Why: newcomer_lockdown.py --apply hid #teams-standings and #server-hub,
but Discord refuses to hide a channel its Onboarding config references
(400, code 350003 — "Onboarding channels must be readable by
@everyone"). Cayden chose to have the bot remove these 4 channels from
Onboarding so the lockdown can then hide them:

    #protour-hall-of-fame   1494897086649336068
    #protour-trophy-case    1494896882395119748
    #protour-schedule       1494895787124195368
    #protour-settings       1494895082112028784

What this script does:
- Default run is INSPECT ONLY (read-only GET, zero writes): it prints
  exactly WHERE each of the 4 channels is referenced in the onboarding
  config — default_channel_ids and/or specific prompts/options — and
  the exact edits a removal would make, including every structural
  consequence (an option or prompt that would be dropped entirely).
- --apply PUTs the full onboarding object back with ONLY those channel
  references removed (enabled flag, prompts, titles, descriptions,
  option roles and ordering are resent unchanged), then GETs the
  config again and verifies none of the 4 IDs appear anywhere in it.
- After a successful --apply, rerun the lockdown to finish the job:
      python3 newcomer_lockdown.py --apply

Removal rules (anything outside them is a REFUSAL — no write):
- default_channel_ids: the 4 IDs are simply dropped from the list.
- Prompt options: the 4 IDs are dropped from the option's
  channel_ids. If that leaves the option with zero channel_ids and
  the option has no role_ids either (its only purpose was those
  channels), the whole option is dropped. If dropping options leaves
  a prompt with no options at all, the prompt is dropped too. Every
  such drop is printed in the inspect output before any write.
- If an emptied option still carries role_ids, or a target ID turns
  up anywhere else in the config (a shape the rules above don't
  cover), the script refuses and reports the location — no PUT.

Conventions (same as setup_gate.py / newcomer_lockdown.py):
- Pure REST via setup_gate.api() — custom User-Agent + 429 retry; the
  token comes from the DISCORD_TOKEN env var (bot/.env locally is
  stale). Editing onboarding needs Manage Server; a 403 is reported
  cleanly, never a traceback.
- The transform (transform_onboarding) is a pure function of the GET
  response so it can be mock-tested offline; inspect and --apply run
  the exact same transform, so what inspect prints is what --apply
  would send.

Usage (from the Render Shell, where DISCORD_TOKEN is an env var), with
this file in bot/ next to setup_gate.py:
    cd /opt/render/project/src/bot
    python3 onboarding_unblock.py            # inspect (no writes)
    python3 onboarding_unblock.py --apply    # remove + verify
"""
import argparse
import copy
import sys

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

ONBOARDING_PATH = f"/guilds/{GUILD_ID}/onboarding"


class UncoveredShape(Exception):
    """A target reference (or side effect) the removal rules don't
    cover. Raised by the transform; the caller must NOT write."""


def discord_message(err):
    """Best-effort human-readable message from a Discord ApiError."""
    import json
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


def clean(name):
    return " ".join(str(name).replace("|", "/").split())


# ------------------------------------------------------- pure analysis

def find_references(ob):
    """Every place a target channel is referenced, in covered spots.

    Returns {channel_id: [reference, ...]} where each reference is a
    dict: {"kind": "default"} or {"kind": "option", "prompt_index",
    "prompt_title", "option_index", "option_title"}."""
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
    shapes the removal rules don't cover, and to verify the result."""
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
    """True when a deep_find path is one of the two spots the removal
    rules handle: $.default_channel_ids[...] or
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
    """Return (new_ob, edits, consequences) with every target channel
    reference removed per the module-docstring rules. new_ob is a deep
    copy — everything not removed is identical to the input. `edits`
    and `consequences` are human-readable lines describing exactly
    what changed. Raises UncoveredShape (no write allowed) when a
    target appears somewhere the rules don't cover, or an option
    emptied of channels still carries role_ids."""
    # Refuse on any reference shape the rules don't cover.
    for path in deep_find(ob, TARGET_IDS):
        if not _covered_path(path):
            raise UncoveredShape(
                f"target channel referenced at {path}, which the "
                f"removal rules do not cover — refusing, no write")

    new = copy.deepcopy(ob)
    edits, consequences = [], []

    defaults = new.get("default_channel_ids")
    if isinstance(defaults, list):
        removed = [c for c in defaults if c in TARGET_IDS]
        if removed:
            new["default_channel_ids"] = [
                c for c in defaults if c not in TARGET_IDS]
            for cid in removed:
                edits.append(
                    f"default_channel_ids: remove "
                    f"{TARGET_LABEL[cid]} [{cid}]")

    prompts_out = []
    for pi, prompt in enumerate(new.get("prompts") or []):
        ptitle = clean(prompt.get("title") or "(untitled prompt)")
        options = prompt.get("options")
        if not isinstance(options, list):
            prompts_out.append(prompt)  # no options — nothing to change
            continue
        options_out = []
        for oi, opt in enumerate(options):
            otitle = clean(opt.get("title") or "(untitled option)")
            chan_ids = opt.get("channel_ids")
            if not isinstance(chan_ids, list) or \
                    not TARGET_IDS.intersection(chan_ids):
                options_out.append(opt)
                continue
            hit = [c for c in chan_ids if c in TARGET_IDS]
            kept = [c for c in chan_ids if c not in TARGET_IDS]
            for cid in hit:
                edits.append(
                    f"prompt[{pi}] '{ptitle}' option[{oi}] '{otitle}': "
                    f"remove {TARGET_LABEL[cid]} [{cid}] from "
                    f"channel_ids")
            if kept:
                opt["channel_ids"] = kept
                options_out.append(opt)
                continue
            # The option's channel list is now empty.
            if opt.get("role_ids"):
                raise UncoveredShape(
                    f"prompt[{pi}] '{ptitle}' option[{oi}] '{otitle}' "
                    f"would lose all its channel_ids but still carries "
                    f"role_ids {opt['role_ids']} — the removal rules "
                    f"don't cover a channel+role option; refusing, "
                    f"no write")
            consequences.append(
                f"DROP OPTION prompt[{pi}] '{ptitle}' option[{oi}] "
                f"'{otitle}': its only channel(s) were removed and it "
                f"has no role_ids, so the whole option goes away")
            # option dropped — not appended to options_out
        if options and not options_out:
            consequences.append(
                f"DROP PROMPT prompt[{pi}] '{ptitle}': all of its "
                f"options were dropped, so the prompt goes away too")
            continue  # prompt dropped — not appended to prompts_out
        prompt["options"] = options_out
        prompts_out.append(prompt)
    if "prompts" in new:
        new["prompts"] = prompts_out

    # Belt and braces: nothing target-shaped may survive.
    leftovers = deep_find(new, TARGET_IDS)
    if leftovers:
        raise UncoveredShape(
            f"transform left target references at {leftovers} — "
            f"refusing, no write")
    return new, edits, consequences


def summarize(ob):
    """One-line shape summary of an onboarding config."""
    prompts = ob.get("prompts") or []
    n_options = sum(len(p.get("options") or []) for p in prompts)
    return (f"enabled={ob.get('enabled')} "
            f"default_channel_ids={len(ob.get('default_channel_ids') or [])} "
            f"prompts={len(prompts)} options={n_options}")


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
    """GET the onboarding config; on ApiError print a clean message
    and return None (never a traceback)."""
    try:
        return sg.api("GET", ONBOARDING_PATH)
    except sg.ApiError as e:
        print(f"  FAILED to read the onboarding config — "
              f"{discord_message(e)}")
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
    print("\nWHERE EACH TARGET CHANNEL IS REFERENCED:")
    print_references(find_references(ob))
    try:
        _new, edits, consequences = transform_onboarding(ob)
    except UncoveredShape as e:
        print(f"\nREFUSAL: {e}")
        print("No write would be made. Resolve the shape above "
              "manually (Server Settings → Onboarding), then rerun.")
        return 1
    print("\nEDITS A REMOVAL WOULD MAKE (--apply):")
    if edits:
        for line in edits:
            print(f"  - {line}")
    else:
        print("  (none — none of the 4 channels are referenced; "
              "nothing to remove)")
    print("\nSTRUCTURAL CONSEQUENCES:")
    if consequences:
        for line in consequences:
            print(f"  ! {line}")
    else:
        print("  (none — no option or prompt would be dropped; only "
              "channel IDs come out of lists)")
    print("\nEverything else in the config — enabled flag, prompt and "
          "option titles/descriptions, option role_ids, ordering — is "
          "resent byte-identical on the PUT.")
    print("Inspect only — nothing was changed. Rerun with --apply to "
          "remove the references, then run "
          "`python3 newcomer_lockdown.py --apply` to hide the "
          "channels.")
    return 0


def apply_mode():
    print("GGA ONBOARDING UNBLOCK — APPLY (remove the 4 ProTour "
          "channels from Onboarding)")
    print(f"Guild: Golf Geeks Association ({GUILD_ID})")
    ob = fetch_onboarding()
    if ob is None:
        return 1
    print(f"Config before: {summarize(ob)}")
    print("\nREFERENCES BEFORE:")
    print_references(find_references(ob))
    try:
        new_ob, edits, consequences = transform_onboarding(ob)
    except UncoveredShape as e:
        print(f"\nREFUSAL: {e}")
        print("No write was made.")
        return 1
    if not edits:
        print("\nNothing to remove — none of the 4 channels are "
              "referenced in the onboarding config. No write made.")
        return 0
    print("\nEDITS BEING APPLIED:")
    for line in edits:
        print(f"  - {line}")
    for line in consequences:
        print(f"  ! {line}")
    try:
        sg.api("PUT", ONBOARDING_PATH, new_ob)
    except sg.ApiError as e:
        print(f"\nFAILED: Discord refused the onboarding update — "
              f"{discord_message(e)}")
        if e.code == 403:
            print("A 403 here means the bot lacks Manage Server in "
                  "GGA, which Discord requires to edit Onboarding. "
                  "Nothing was changed.")
        return 1
    print("\nPUT accepted. Re-reading the config to verify…")
    after = fetch_onboarding()
    if after is None:
        print("Could not re-read the config — the PUT was accepted "
              "but the result is UNVERIFIED.")
        return 1
    print(f"Config after: {summarize(after)}")
    leftovers = deep_find(after, TARGET_IDS)
    print("\nREFERENCES AFTER:")
    print_references(find_references(after))
    if leftovers:
        print(f"\nVERIFY FAILED: target channel IDs still appear at "
              f"{leftovers}")
        return 1
    print("\nVERIFIED: none of the 4 channel IDs appear anywhere in "
          "the onboarding config.")
    print("Next step: run `python3 newcomer_lockdown.py --apply` to "
          "hide the 4 channels from @everyone.")
    return 0


def main():
    ap = argparse.ArgumentParser(
        description="Remove the 4 ProTour channels from GGA's "
                    "Discord Onboarding config (inspect by default).")
    ap.add_argument("--apply", action="store_true",
                    help="PUT the config with the 4 channels' "
                         "references removed, then verify")
    args = ap.parse_args()
    return apply_mode() if args.apply else inspect_mode()


if __name__ == "__main__":
    sys.exit(main())
