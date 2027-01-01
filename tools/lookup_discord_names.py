"""One-off: resolve Discord user IDs to usernames via the bot token in env.

Used 2027-01-01 to name the GGA ProTour Season 1 trophy-case graphic:
most S1 players predate the app/gate databases, so their pasted rows are
raw <@id> mentions. Prints one line per ID: id|username|global_name.
The token is read from DISCORD_TOKEN and never printed.
"""
import json
import os
import sys
import urllib.request

IDS = [
    "795097167933079592",
    "943707157914849310",
    "961028213381947462",
    "678802288533569578",
    "934938747701710908",
    "1356261200672854091",
    "975241592975814707",
    "1324447378027184170",
    "646909877285027862",
    "953446075283439637",
    "897926671498375219",
    "964818874719698964",
]


def main() -> int:
    token = os.environ.get("DISCORD_TOKEN", "")
    if not token:
        print("NO_TOKEN")
        return 1
    for uid in IDS:
        req = urllib.request.Request(
            f"https://discord.com/api/v10/users/{uid}",
            headers={
                "Authorization": f"Bot {token}",
                "User-Agent": "AlpenglowTools/1.0 (name lookup for trophy graphic)",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                u = json.load(resp)
            print(f"{uid}|{u.get('username', '')}|{u.get('global_name') or ''}")
        except Exception as e:  # noqa: BLE001 - report and continue
            print(f"{uid}|ERROR|{e}")
    print("DONE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
