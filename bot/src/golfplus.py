"""Golf+ player verification for the new-member gate.

Endpoints found in the site's lazy JS chunks (TourStandings.oFdlxn5N.js,
GpUsernameAutocomplete.DMmDee-z.js) and verified live 2026-12-02 with
unauthenticated curl — no login or session cookie is needed for any of them:

- GET /users/search-by-gp-username?startsWith=<name>
  -> {"users": [{userId, username, discriminator, ...}]} (prefix matching)
- GET /users/round-stats-with-ranks?difficulty=pro&userId=<id>
  -> {"handicap": -5.9, "tournamentHandicap": -4.85, ...}

The verification chain is: search the typed name, keep only the
case-insensitive EXACT username match (the search is prefix-based, so the
bot must filter itself), then read that player's Pro handicap.

Handicap sign convention: the API negates plus-handicaps, so -5.9 is
displayed +5.9 (same convention as the GGA profile bot: "+7" stores -7.0).

Fail closed: any transport or API failure raises GolfPlusError and the
caller tells the member to try again — never grant a role on an error.
"""
import asyncio
from dataclasses import dataclass
from urllib.parse import quote

import aiohttp

from src import cards

API_BASE = "https://api.golfplusvr.com"
USER_AGENT = "AlpenglowVGC-gate/1.0"
REQUEST_TIMEOUT = 10

# Verification outcomes for verify_username().
OK = "ok"                  # exactly one exact match; handicap read (may be None)
NOT_FOUND = "not_found"    # no Golf+ player has that exact username
AMBIGUOUS = "ambiguous"    # two or more players share the exact username
UNAVAILABLE = "unavailable"  # Golf+ didn't answer (transport/API failure)


class GolfPlusError(Exception):
    """Transport or API failure talking to api.golfplusvr.com."""


@dataclass
class Verification:
    status: str
    user: dict | None = None      # the matched Golf+ user row, when status == OK
    handicap: float | None = None  # Pro handicap as stored by the API
    # (negative = plus-handicap, e.g. -5.9 displays as +5.9)


def exact_matches(users: list[dict], name: str) -> list[dict]:
    """Users whose username is exactly `name` (case-insensitive).

    The search endpoint is prefix-based ("Alum" returns Alumach, Alumah00,
    Alumec, ...), so the caller filters for the exact name itself.
    """
    needle = (name or "").strip().lower()
    if not needle:
        return []
    return [u for u in (users or [])
            if str(u.get("username", "")).lower() == needle]


def display_handicap(handicap: float | None) -> str:
    """API value -> the number members see: -5.9 -> "+5.9", 3.2 -> "3.2"."""
    if handicap is None:
        return "—"
    try:
        value = float(handicap)
    except (TypeError, ValueError):
        return "—"
    shown = -value if value < 0 else value
    text = f"{shown:g}"
    return f"+{text}" if value < 0 else text


async def _get_json(session, url: str) -> dict:
    try:
        async with session.get(
            url,
            headers={"Content-Type": "application/json",
                     "User-Agent": USER_AGENT},
            timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
        ) as resp:
            if resp.status != 200:
                raise GolfPlusError(f"GET {url} -> HTTP {resp.status}")
            return await resp.json()
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        raise GolfPlusError(f"GET {url} failed: {e}") from e


async def search_users(session, name: str) -> list[dict]:
    """Raw prefix search — returns every user whose name starts with `name`."""
    data = await _get_json(
        session,
        f"{API_BASE}/users/search-by-gp-username?startsWith={quote(name, safe='')}",
    )
    users = data.get("users")
    if not isinstance(users, list):
        raise GolfPlusError("search response has no users list")
    return users


async def fetch_profile_image_url(session, name: str) -> str | None:
    """profileImageUrl for a Golf+ username, or None.

    Same search endpoint verify_username uses; exact-match only.
    Returns None when Golf+ is unreachable, the name has no exact
    match, more than one player shares it, or the player has no
    profile image. The URL is signed/expiring (Oculus CDN) — the
    caller must download + store a copy, never hotlink it.
    """
    clean = (name or "").strip()
    if not clean:
        return None
    try:
        users = await search_users(session, clean)
    except GolfPlusError:
        return None
    matches = exact_matches(users, clean)
    if len(matches) != 1:
        return None
    url = matches[0].get("profileImageUrl")
    return url if isinstance(url, str) and url.strip() else None


MAX_AVATAR_BYTES = 5 * 1024 * 1024


def _sniff_image_kind(data: bytes) -> str | None:
    """Image kind from the bytes alone (magic-byte sniff), or None.

    The content type comes from what the bytes are, never from a
    header or a URL — a Golf+ CDN download is sniffed this way
    (same rule as the API's card-photo sniff).
    """
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


async def download_profile_image(session, url: str
                                 ) -> tuple[bytes, str] | None:
    """Download a Golf+ avatar image: (bytes, content_type), or None.

    Server-side download with a timeout and the same 5 MB cap as an
    uploaded card photo. The image kind comes from the bytes
    (magic-byte sniff), never from a header or the URL. None on any
    transport failure, a non-200 status, an over-cap body, or bytes
    that are not a JPEG / PNG / WebP image. The caller stores the
    copy — the signed CDN URL is never hotlinked or kept.
    """
    try:
        async with session.get(
            url,
            headers={"User-Agent": USER_AGENT},
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            if resp.status != 200:
                return None
            data = b""
            async for chunk in resp.content.iter_chunked(65536):
                data += chunk
                if len(data) > MAX_AVATAR_BYTES:
                    return None
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        return None
    kind = _sniff_image_kind(data)
    if kind is None:
        return None
    return data, kind



async def fetch_pro_handicap(session, user_id) -> float | None:
    """Pro handicap for a Golf+ userId, or None when the field is absent."""
    data = await _get_json(
        session,
        f"{API_BASE}/users/round-stats-with-ranks?difficulty=pro"
        f"&userId={user_id}",
    )
    value = data.get("handicap")
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        raise GolfPlusError("handicap field is not a number")


async def fetch_pro_stats(session, user_id) -> dict | None:
    """Full Pro stats snapshot for a Golf+ userId, mapped for a card.

    Same round-stats endpoint fetch_pro_handicap uses. Returns the
    parsed snapshot dict (cards.parse_pro_stats), or None when Golf+
    is unreachable / the payload is unusable — the caller mints with
    the handicap it already has instead of failing.
    """
    try:
        data = await _get_json(
            session,
            f"{API_BASE}/users/round-stats-with-ranks?difficulty=pro"
            f"&userId={user_id}",
        )
    except GolfPlusError:
        return None
    return cards.parse_pro_stats(data)


async def verify_username(session, name: str) -> Verification:
    """Verify a typed Golf+ username exactly and read its Pro handicap."""
    clean = (name or "").strip()
    if not clean:
        return Verification(status=NOT_FOUND)
    try:
        users = await search_users(session, clean)
    except GolfPlusError:
        return Verification(status=UNAVAILABLE)
    matches = exact_matches(users, clean)
    if not matches:
        return Verification(status=NOT_FOUND)
    if len(matches) > 1:
        return Verification(status=AMBIGUOUS)
    user = matches[0]
    try:
        handicap = await fetch_pro_handicap(session, user.get("userId"))
    except GolfPlusError:
        return Verification(status=UNAVAILABLE)
    return Verification(status=OK, user=user, handicap=handicap)
