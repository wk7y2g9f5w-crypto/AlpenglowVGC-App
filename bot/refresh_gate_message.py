"""Edit the already-posted Profile Setup gate message(s) in place so the
wording matches gate_config (admins assign league roles manually since
2026-12-22, b469a69). Edit-only: no roles, locks, or new messages touched,
and the button component is left exactly as posted.

Usage (from the Render Shell, where DISCORD_TOKEN is an env var), with this
file placed in bot/ next to setup_gate.py:
    python3 refresh_gate_message.py            # dry run, both guilds
    python3 refresh_gate_message.py --apply    # PATCH differing messages
    python3 refresh_gate_message.py --guild gga --apply
"""
import argparse
import sys

import setup_gate as sg
from src import gate_config as gc

GUILDS = {"gga": gc.GGA_GUILD_ID, "alpenglow": gc.ALPENGLOW_GUILD_ID}


def refresh(guild_key, apply):
    cfg = gc.get_config(GUILDS[guild_key])
    channels = sg.api("GET", f"/guilds/{GUILDS[guild_key]}/channels")
    chan = next((c for c in channels if c["name"] == "gga-profile-setup"
                 and c["type"] != sg.TYPE_CATEGORY), None)
    if chan is None:
        print(f"{cfg['guild_name']}: #gga-profile-setup not found — skipped")
        return False
    msg = sg.find_gate_message(chan["id"], cfg["gate_button_custom_id"])
    if msg is None:
        print(f"{cfg['guild_name']}: no gate button message found — skipped")
        return False
    if msg.get("content") == cfg["gate_message_text"]:
        print(f"{cfg['guild_name']}: wording already current — nothing to do")
        return True
    print(f"{cfg['guild_name']}: posted wording is stale.")
    print(f"  current ends: ...{msg.get('content', '')[-120:]!r}")
    print(f"  new ends:     ...{cfg['gate_message_text'][-120:]!r}")
    if not apply:
        print("  dry run — rerun with --apply to edit it in place")
        return True
    sg.api("PATCH", f"/channels/{chan['id']}/messages/{msg['id']}",
           {"content": cfg["gate_message_text"]})
    print(f"  edited in place (message {msg['id']}, button untouched)")
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--guild", choices=sorted(GUILDS))
    args = ap.parse_args()
    keys = [args.guild] if args.guild else ["gga", "alpenglow"]
    ok = all([refresh(k, args.apply) for k in keys])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
