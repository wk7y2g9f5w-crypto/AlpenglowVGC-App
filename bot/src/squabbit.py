"""Squabbit public-page parsing and score sync.

The parser is deliberately raw: it returns every row and round cell,
including DNF and unrostered names. Identity decisions and persistence
live in the sync functions below, using the placeholder rules in db.py.
Round cells are authoritative; Squabbit totals are never imported.
"""
import asyncio
import os
import re
from html.parser import HTMLParser
from urllib.parse import urlparse

import aiohttp

from src import db

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
_SYNC_LOCK = asyncio.Lock()


def validate_squabbit_url(url: str) -> str:
    url = (url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "app.squabbitgolf.com":
        raise ValueError("Paste a https://app.squabbitgolf.com tournament link.")
    return url


async def fetch_squabbit(url: str) -> str:
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(
                validate_squabbit_url(url),
                headers={"User-Agent": BROWSER_USER_AGENT},
                proxy=proxy) as response:
            response.raise_for_status()
            return await response.text()


class _TableParser(HTMLParser):
    """Tables plus their Squabbit format-chip labels."""

    def __init__(self):
        super().__init__()
        self.tables = []
        self.labels = {}
        self._table = None
        self._row = None
        self._cell = None
        self._divs = []
        self._chip = None
        self._chip_text = []

    def handle_starttag(self, tag, attrs):
        attrs = {k: v for k, v in attrs if v is not None}
        if tag == "div":
            self._divs.append(attrs.get("data-format"))
        elif tag == "button" and "format-chip" in attrs.get("class", "").split():
            self._chip = attrs.get("data-format")
            self._chip_text = []
        elif tag == "table":
            self._table = []
            format_id = next((x for x in reversed(self._divs) if x), None)
            self.tables.append((format_id, self._table))
        elif tag == "tr" and self._table is not None:
            self._row = []
            self._table.append(self._row)
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag):
        if tag == "div" and self._divs:
            self._divs.pop()
        elif tag == "button" and self._chip is not None:
            self.labels[self._chip] = "".join(self._chip_text).strip()
            self._chip = None
        elif tag in ("td", "th") and self._cell is not None:
            if self._row is not None:
                self._row.append("".join(self._cell).strip())
            self._cell = None
        elif tag == "tr":
            self._row = None
        elif tag == "table":
            self._table = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)
        if self._chip is not None:
            self._chip_text.append(data)


def _score(value):
    value = (value or "").strip()
    if value in ("", "-"):
        return None
    if value == "E":
        return 0
    if not re.fullmatch(r"[+-]?\d+", value):
        raise ValueError(f"malformed Squabbit score {value!r}")
    return int(value)


def _rows(table):
    if not table:
        raise ValueError("empty Squabbit table")
    header = [x.strip() for x in table[0]]
    if "Name" not in header or "Tot" not in header:
        raise ValueError("Squabbit table header not recognised")
    name_i = header.index("Name")
    pos_i = header.index("#") if "#" in header else None
    round_cols = {}
    for i, label in enumerate(header):
        m = re.fullmatch(r"R(\d+)", label)
        if m:
            round_cols[int(m.group(1))] = i
    if not round_cols:
        raise ValueError("Squabbit table has no round columns")
    out, seen = [], set()
    for cells in table[1:]:
        if not cells or all(not x.strip() for x in cells):
            continue
        if len(cells) < len(header):
            raise ValueError("short Squabbit row")
        name = cells[name_i].strip()
        if not name:
            continue
        norm = db.normalize_placeholder_name(name)
        if norm in seen:
            raise ValueError(f"duplicate Squabbit name {name}")
        seen.add(norm)
        out.append({
            "position": cells[pos_i].strip() if pos_i is not None else "",
            "name": name,
            "rounds": {rn: _score(cells[i]) for rn, i in round_cols.items()},
            "total": _score(cells[header.index("Tot")]),
        })
    if not out:
        raise ValueError("Squabbit table has no rows")
    return out


def parse_solo(html: str) -> list[dict]:
    parser = _TableParser(); parser.feed(html)
    tables = []
    for _format_id, table in parser.tables:
        if table and "Name" in table[0] and "Tot" in table[0]:
            tables.append(table)
    if len(tables) != 1:
        raise ValueError(f"expected one solo Squabbit table, found {len(tables)}")
    return _rows(tables[0])


def parse_teams(html: str) -> dict:
    parser = _TableParser(); parser.feed(html)
    found = {}
    for format_id, table in parser.tables:
        label = (parser.labels.get(format_id) or "").lower()
        if "scramble" in label:
            found.setdefault("scramble", []).append(table)
        elif label == "strokeplay":
            found.setdefault("strokeplay", []).append(table)
    if len(found.get("scramble", [])) != 1 \
            or len(found.get("strokeplay", [])) != 1:
        raise ValueError("Squabbit Teams page needs one Scramble and "
                         "one Strokeplay table")
    return {"scramble": _rows(found["scramble"][0]),
            "strokeplay": _rows(found["strokeplay"][0])}


async def _app_card_exists(db_path, tournament_id, round_number, *,
                           player_id=None, team_id=None):
    if player_id:
        row = await db._fetchone(
            db_path,
            "SELECT 1 FROM scorecards WHERE tournament_id = ?"
            " AND round_number = ? AND player_discord_id = ?"
            " AND status IN ('pending','verified') LIMIT 1",
            (tournament_id, round_number, player_id))
    else:
        row = await db._fetchone(
            db_path,
            "SELECT 1 FROM scorecards WHERE tournament_id = ?"
            " AND round_number = ? AND team_id = ?"
            " AND player_discord_id IS NULL"
            " AND status IN ('pending','verified') LIMIT 1",
            (tournament_id, round_number, team_id))
    return row is not None


def _unique_close(name, options):
    """options: [(value, comparable_name)]; sole >=.90 match or None."""
    ranked = []
    for value, comparable in options:
        m = db.placeholder_name_match(name, comparable)
        ranked.append((m["confidence"], value, m))
    ranked.sort(key=lambda x: -x[0])
    if not ranked or ranked[0][0] < 0.90:
        return None
    if len(ranked) > 1 and ranked[1][0] >= 0.85 \
            and ranked[0][0] - ranked[1][0] < 0.07:
        return None
    return ranked[0][1]


async def _resolve_identity(db_path, tournament, name):
    guild, league = str(tournament["guild_id"]), tournament["league"]
    norm = db.normalize_placeholder_name(name)
    existing = await db._fetchone(
        db_path,
        "SELECT p.* FROM placeholder_aliases a"
        " JOIN league_placeholders p ON p.id = a.placeholder_id"
        " WHERE a.guild_id = ? AND a.league = ? AND a.normalized_name = ?",
        (guild, league, norm))
    if existing:
        return existing
    identities = await db._fetchall(
        db_path,
        "SELECT * FROM league_placeholders WHERE guild_id = ? AND league = ?"
        " AND status != 'inactive'", (guild, league))
    close = _unique_close(name, [(p, p["display_name"]) for p in identities])
    if close:
        # A concurrent writer may have attached this spelling first;
        # the alias row, not our guess, decides the identity.
        return await db.add_placeholder_alias(db_path, close, name)
    # A new spelling for a player who already claimed this league's
    # identity aliases to that identity instead of duplicating them.
    players = await db._fetchall(
        db_path,
        "SELECT * FROM players WHERE TRIM(COALESCE(golfplus_handle,'')) != ''")
    player = _unique_close(
        name, [(p, p["golfplus_handle"]) for p in players])
    if player:
        claimed = next((p for p in identities
                        if p.get("claimed_by") == player["discord_id"]), None)
        if claimed:
            return await db.add_placeholder_alias(db_path, claimed, name)
    return await db.ensure_league_placeholder(
        db_path, guild, league, name, tournament["id"], auto_match=True)


async def _mark_missing(db_path, tournament_id, seen_slots):
    for row in await db.list_imported_scores(db_path, tournament_id):
        if (row["round_number"], row["slot_key"]) not in seen_slots \
                and row["to_par"] is not None and not row["suppressed"]:
            await db._execute(
                db_path, "UPDATE imported_scores SET missing = 1 WHERE id = ?",
                (row["id"],))


async def _sync_solo(db_path, tournament, html):
    rows = parse_solo(html)
    rounds = await db.list_rounds(db_path, tournament["id"])
    expected = {r["round_number"] for r in rounds}
    page_rounds = set(rows[0]["rounds"])
    if page_rounds != expected:
        raise ValueError(
            f"Squabbit rounds {sorted(page_rounds)} do not match "
            f"Alpenglow rounds {sorted(expected)}")
    # GGAccessible: Squabbit applies the handicaps itself, so its net
    # score is official and a straight-stroke app card never blocks
    # the import (Cayden, 2026-12-11). ProTour keeps app-card-wins.
    net_official = await db.squabbit_net_official(db_path, tournament)
    counts, seen, review = {}, set(), []
    for row in rows:
        ident = await _resolve_identity(db_path, tournament, row["name"])
        await db._execute(
            db_path,
            "INSERT OR IGNORE INTO placeholder_entries"
            " (placeholder_id, tournament_id) VALUES (?,?)",
            (ident["id"], tournament["id"]))
        if ident["status"] == "active":
            review.append(row["name"])
        for rn, score in row["rounds"].items():
            slot = f"solo:{ident['id']}"
            seen.add((rn, slot))
            player = ident.get("claimed_by") if ident["status"] == "claimed" else None
            if player and not net_official and await _app_card_exists(
                    db_path, tournament["id"], rn, player_id=player):
                await db.suppress_imported_score_for_card(
                    db_path, tournament["id"], rn, player, None)
                result = "app_card"
            else:
                result = await db.upsert_imported_score(
                    db_path, tournament["id"], rn, slot, "solo", row["name"],
                    score, placeholder_id=ident["id"], player_discord_id=player)
            counts[result] = counts.get(result, 0) + 1
    await _mark_missing(db_path, tournament["id"], seen)
    return {"rows": len(rows), "scores": counts, "unmatched": review,
            "placeholders": len(review), "matched": len(rows) - len(review)}


async def _sync_teams(db_path, tournament, html):
    page = parse_teams(html)
    rounds = await db.list_rounds(db_path, tournament["id"])
    scramble_rounds = [r["round_number"] for r in rounds
                       if db.effective_round_format(tournament, r) == "scramble"]
    stroke_rounds = [r["round_number"] for r in rounds
                     if db.effective_round_format(tournament, r) == "strokeplay"]
    if not scramble_rounds or not stroke_rounds:
        raise ValueError("Teams Squabbit sync needs scramble and strokeplay rounds")
    for rn in scramble_rounds:
        if rn not in page["scramble"][0]["rounds"]:
            raise ValueError(f"Squabbit Scramble table has no R{rn}")
    for rn in stroke_rounds:
        if rn not in page["strokeplay"][0]["rounds"]:
            raise ValueError(f"Squabbit Strokeplay table has no R{rn}")
    await db.ensure_team_placeholder_identities(db_path)
    teams = await db.get_teams(db_path, tournament["id"])
    counts, seen, unmatched = {}, set(), []

    def count(result):
        counts[result] = counts.get(result, 0) + 1

    for row in page["scramble"]:
        team = _unique_close(row["name"], [(t, t["name"]) for t in teams])
        if team is None:
            unmatched.append(row["name"]); continue
        for rn in scramble_rounds:
            if rn not in row["rounds"]:
                raise ValueError(f"Squabbit Scramble table has no R{rn}")
            slot = f"team:{team['id']}"; seen.add((rn, slot))
            if await _app_card_exists(db_path, tournament["id"], rn,
                                      team_id=team["id"]):
                await db.suppress_imported_score_for_card(
                    db_path, tournament["id"], rn, None, team["id"])
                count("app_card")
            else:
                count(await db.upsert_imported_score(
                    db_path, tournament["id"], rn, slot, "team", row["name"],
                    row["rounds"][rn], team_id=team["id"]))

    slots = []
    for team in teams:
        for m in await db.get_team_members(db_path, team["id"]):
            player = await db.get_player(db_path, m["discord_id"])
            names = [x for x in [(player or {}).get("golfplus_handle"),
                                 m["display_name"]] if x]
            ident = await db._fetchone(
                db_path,
                "SELECT * FROM league_placeholders WHERE guild_id = ?"
                " AND league = 'gga_teams' AND claimed_by = ?",
                (str(tournament["guild_id"]), m["discord_id"]))
            if ident:
                names.append(ident["display_name"])
                names += [r["source_name"] for r in await db._fetchall(
                    db_path,
                    "SELECT source_name FROM placeholder_aliases"
                    " WHERE placeholder_id = ?", (ident["id"],))]
            slots.append({"team": team, "player": m["discord_id"],
                          "placeholder": None, "names": names})
        for ph in await db.get_team_placeholders(db_path, team["id"]):
            ident = await db.ensure_league_placeholder(
                db_path, tournament["guild_id"], "gga_teams",
                ph["placeholder_name"], tournament["id"], auto_match=False)
            slots.append({"team": team, "player": None,
                          "placeholder": ident["id"],
                          "names": [ph["placeholder_name"], ident["display_name"]]
                          + [r["source_name"] for r in await db._fetchall(
                              db_path,
                              "SELECT source_name FROM placeholder_aliases"
                              " WHERE placeholder_id = ?", (ident["id"],))]})
    matched = 0
    for row in page["strokeplay"]:
        options = []
        for slot in slots:
            best = max(slot["names"], key=lambda n:
                       db.placeholder_name_match(row["name"], n)["confidence"])
            options.append((slot, best))
        slot = _unique_close(row["name"], options)
        if slot is None:
            unmatched.append(row["name"]); continue
        matched += 1
        team = slot["team"]
        key = (f"team_player:{team['id']}:player:{slot['player']}"
               if slot["player"] else
               f"team_player:{team['id']}:placeholder:{slot['placeholder']}")
        for rn in stroke_rounds:
            if rn not in row["rounds"]:
                raise ValueError(f"Squabbit Strokeplay table has no R{rn}")
            seen.add((rn, key))
            if slot["player"] and await _app_card_exists(
                    db_path, tournament["id"], rn, player_id=slot["player"]):
                await db.suppress_imported_score_for_card(
                    db_path, tournament["id"], rn, slot["player"], team["id"])
                count("app_card")
            else:
                count(await db.upsert_imported_score(
                    db_path, tournament["id"], rn, key, "team_player",
                    row["name"], row["rounds"][rn],
                    placeholder_id=slot["placeholder"],
                    player_discord_id=slot["player"], team_id=team["id"]))
    await _mark_missing(db_path, tournament["id"], seen)
    return {"rows": len(page["scramble"]) + len(page["strokeplay"]),
            "teams": len(page["scramble"]), "players": len(page["strokeplay"]),
            "matched_players": matched, "scores": counts,
            "unmatched": unmatched}


async def sync_squabbit_source(db_path, tournament_id, fetch=fetch_squabbit):
    source = await db.get_squabbit_source(db_path, tournament_id)
    tournament = await db.get_tournament(db_path, tournament_id)
    if source is None or tournament is None:
        raise ValueError("Squabbit source not found")
    try:
        html = await fetch(source["url"])
        if tournament["league"] == "gga_teams":
            result = await _sync_teams(db_path, tournament, html)
        else:
            result = await _sync_solo(db_path, tournament, html)
    except Exception as exc:
        # Last good scores stay exactly as they were.
        await db.record_squabbit_attempt(
            db_path, tournament_id, error=f"{type(exc).__name__}: {exc}")
        raise
    await db.record_squabbit_attempt(
        db_path, tournament_id, unmatched=result.get("unmatched", []))
    return {"tournament_id": tournament_id, "name": tournament["name"],
            **result}


async def sync_all_squabbit(db_path, fetch=fetch_squabbit):
    """One isolated poll of every enabled, unfinished source."""
    async with _SYNC_LOCK:
        results = []
        for source in await db.list_squabbit_sources(db_path):
            try:
                results.append(await sync_squabbit_source(
                    db_path, source["tournament_id"], fetch=fetch))
            except Exception as exc:  # one page never blocks the others
                results.append({"tournament_id": source["tournament_id"],
                                "error": f"{type(exc).__name__}: {exc}"})
        return results
