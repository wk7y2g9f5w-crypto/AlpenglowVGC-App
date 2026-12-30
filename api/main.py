"""Alpenglow VGC mobile companion API.

Read-only+write JSON bridge over the Discord tournament bot's SQLite
database. Reuses the bot's own modules (``src.db``, ``src.scoring_logic``,
``src.leaderboard_render``, and pure helpers from ``src.cogs``) so the app
and Discord always agree.

This service NEVER modifies the bot's behavior: it shares the one SQLite
file, keeps transactions short (the bot's db layer opens a fresh connection
per call), and never writes to Discord (channels/messages are bot-only).
The exceptions are two Discord REST API interactions: a read-only lookup of
the caller's guild roles to gate admin-only endpoints — mirroring the bot's
own admin/mod/Tournament Director check — and granting/revoking the
Mod and Tournament Director crew roles for the in-app crew management
screen (Admin-role changes stay owner-managed in Discord itself).

Auth: every request except /api/health, /privacy, /support, /api/auth/signup and
/api/auth/login needs ``Authorization: Bearer <token>``. The token is either
a Discord user OAuth token (validated per-request against Discord's
/users/@me endpoint and never stored or logged) or a JWT issued by the
local email+password login (``local:`` accounts, HS256, ``JWT_SECRET``).
"""

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import sys
import tempfile
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import datetime as _dt
from pathlib import Path
from typing import Annotated
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

# --------------------------------------------------------------------------
# Bot integration: load the bot's .env first (GUILD_ID / DB_PATH), then put
# the bot dir on sys.path so we can import its modules directly.
# --------------------------------------------------------------------------
BOT_DIR = Path(
    os.environ.get("BOT_DIR", str(Path.home() / "workspace/golf-tournament-bot"))
)
load_dotenv(BOT_DIR / ".env", override=False)
sys.path.insert(0, str(BOT_DIR))

from src import cards  # noqa: E402
from src import db  # noqa: E402
from src import config  # noqa: E402
from src import scoring_logic as sl  # noqa: E402
from src import leaderboard_render as lr  # noqa: E402
from src import teams_boards  # noqa: E402
from src import golfplus_courses as gc  # noqa: E402
from src import push as push_mod  # noqa: E402
from src import score_events  # noqa: E402
from src import squabbit  # noqa: E402
from src.cogs.teetimes import parse_in_tz  # noqa: E402  (pure helper, no Discord I/O)
from src.cogs.stats import _parse_pars  # noqa: E402  (pure helper, no Discord I/O)

# Module-level settings. Tests override DB_PATH with a temp DB; read these at
# request time (never bind them as function defaults) so overrides take effect.
_db_path_raw = config.DB_PATH
DB_PATH = (
    _db_path_raw
    if os.path.isabs(_db_path_raw)
    else str(BOT_DIR / _db_path_raw)
)
GUILD_ID = str(config.GUILD_ID)

import httpx  # noqa: E402
import bcrypt  # noqa: E402
import jwt  # noqa: E402
from fastapi import (Depends, FastAPI, File, HTTPException, Request,
                     Response, UploadFile, status)  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from pydantic import BaseModel, Field, field_validator, model_validator  # noqa: E402


# --------------------------------------------------------------------------
# Discord token validation
# --------------------------------------------------------------------------
# Successful validations are cached for a few minutes: the auth
# dependency validates on every request, and during a busy round those
# per-tap calls to Discord rate-limit and time out, which surfaced as
# bogus "Invalid Discord token" 401s for players with good tokens.
# Only successes are cached — a failure can be transient, so the next
# request always retries Discord fresh. Cache keys are SHA-256 hashes,
# so raw tokens are never held in the cache.
_DISCORD_USER_CACHE_TTL_S = 300.0
_DISCORD_USER_CACHE_MAX = 2048
_discord_user_cache: dict[str, tuple[float, dict]] = {}

# Failure verdicts from the most recent validation attempt per token, so
# the auth dependency can answer honestly: a token Discord *definitively*
# rejected (401/403 from /users/@me) is a dead session (401 to the app,
# which then renews or re-logs-in), while a validation that could not be
# completed (Discord rate-limiting us, 5xx, timeout, transport error,
# unparseable body) must never masquerade as a verdict about the token —
# the app gets a 503 and keeps its session. Keyed by the same SHA-256
# token hash as the success cache; raw tokens are never stored.
_DISCORD_VERDICT_TTL_S = 60.0
_DISCORD_VERDICT_MAX = 4096
_discord_token_verdicts: dict[str, tuple[float, str]] = {}


def _record_discord_verdict(cache_key: str, verdict: str) -> None:
    if len(_discord_token_verdicts) >= _DISCORD_VERDICT_MAX:
        _discord_token_verdicts.clear()
    _discord_token_verdicts[cache_key] = (
        time.monotonic() + _DISCORD_VERDICT_TTL_S, verdict)


def discord_token_verdict(token: str) -> str:
    """Latest validation verdict for a token: "invalid" or "unknown".

    Defaults to "invalid" when no verdict was recorded (e.g. tests that
    monkeypatch fetch_discord_user), preserving the long-standing
    401-on-failure behavior for anything but a recorded transient failure.
    """
    cache_key = hashlib.sha256(token.encode("utf-8")).hexdigest()
    rec = _discord_token_verdicts.get(cache_key)
    if rec is not None and rec[0] > time.monotonic():
        return rec[1]
    return "invalid"


async def fetch_discord_user(token: str) -> dict | None:
    """Validate an OAuth bearer token with Discord.

    Returns ``{"id": ..., "display_name": ...}`` on success, None on any
    failure (bad/expired token, network error, unexpected response). Single
    function so unit tests can monkeypatch it. The token is never stored
    or logged; successful results are cached briefly (see above). Each
    real failure also records a verdict (see _discord_token_verdicts):
    "invalid" only when Discord itself rejected the token.
    """
    cache_key = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = time.monotonic()
    cached = _discord_user_cache.get(cache_key)
    if cached is not None:
        if cached[0] > now:
            return cached[1]
        del _discord_user_cache[cache_key]
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                "https://discord.com/api/v10/users/@me",
                headers={"Authorization": f"Bearer {token}"},
            )
    except httpx.HTTPError:
        _record_discord_verdict(cache_key, "unknown")
        return None
    except (httpx.InvalidURL, ValueError, OSError):
        # httpx.InvalidURL: malformed proxy/URL config in the environment
        # (raised at client construction, outside HTTPError). ValueError /
        # OSError: other transport or parsing failures.
        _record_discord_verdict(cache_key, "unknown")
        return None
    if resp.status_code in (401, 403):
        # Discord's definitive answer about this token: it is dead.
        _record_discord_verdict(cache_key, "invalid")
        return None
    if resp.status_code != 200:
        # Rate-limited (429), Discord 5xx, anything else: no verdict.
        _record_discord_verdict(cache_key, "unknown")
        return None
    try:
        data = resp.json()
        discord_id = str(data["id"])
    except (ValueError, KeyError, TypeError):
        _record_discord_verdict(cache_key, "unknown")
        return None
    display_name = (data.get("global_name") or data.get("username") or "Player")[:80]
    info = {"id": discord_id, "display_name": display_name}
    if len(_discord_user_cache) >= _DISCORD_USER_CACHE_MAX:
        # Bound the cache: drop expired entries first, and if it is
        # still full, start over — correctness never depends on it.
        for k in [k for k, (exp, _i) in _discord_user_cache.items()
                  if exp <= now]:
            del _discord_user_cache[k]
        if len(_discord_user_cache) >= _DISCORD_USER_CACHE_MAX:
            _discord_user_cache.clear()
    _discord_user_cache[cache_key] = (
        now + _DISCORD_USER_CACHE_TTL_S, info)
    _discord_token_verdicts.pop(cache_key, None)
    return info


async def get_current_user(request: Request) -> dict:
    """Auth dependency: local JWT first, then Discord OAuth token.

    JWTs are verified locally (no network); anything else is validated
    against Discord's /users/@me as before. Both paths return the same
    player-dict shape, keyed by players.discord_id ("local:..." for local
    accounts)."""
    auth = request.headers.get("Authorization", "")
    token = auth[len("Bearer "):].strip() if auth.startswith("Bearer ") else ""
    player_key = verify_local_jwt(token) if token else None
    if player_key:
        player = await db.get_player(DB_PATH, player_key)
        if player is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Account no longer exists",
            )
        return player
    info = await fetch_discord_user(token) if token else None
    if not info:
        if token and discord_token_verdict(token) == "unknown":
            # Discord could not be checked (rate limit, outage, timeout):
            # that is not a verdict about this token. 503 keeps the app's
            # session intact — it retries later instead of treating the
            # player as logged out.
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Could not verify your session with Discord "
                       "right now — try again in a moment.",
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Discord token",
        )
    # Mirror the bot's ensure-player flow.
    await db.upsert_player(DB_PATH, info["id"], info["display_name"])
    player = await db.get_player(DB_PATH, info["id"])
    if player is None:  # pragma: no cover - defensive
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not load player profile",
        )
    return player


CurrentUser = Annotated[dict, Depends(get_current_user)]


# --------------------------------------------------------------------------
# Local email+password auth (alternative to Discord OAuth)
# --------------------------------------------------------------------------
# Local accounts own a synthetic identity "local:<32 hex>" stored as
# players.discord_id, so every downstream query (scorecards, season points,
# crew lists, ...) works unchanged. Auth is a JWT (HS256) sent as the same
# `Authorization: Bearer <token>` header: the auth dependency tries JWT
# verification first (no network), then falls back to Discord validation.
#
# JWT_SECRET must be set in the environment (Render dashboard). When it is
# missing, the signup/login endpoints answer 503 and JWTs are never issued
# or accepted — Discord OAuth keeps working untouched.
LOCAL_KEY_PREFIX = "local:"
JWT_EXPIRY_DAYS = 30
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _jwt_secret() -> str | None:
    """Read at call time (not import time) so tests can set/unset it."""
    return os.environ.get("JWT_SECRET") or None


def _require_jwt_secret() -> str:
    secret = _jwt_secret()
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Email login is not configured on this server yet.",
        )
    return secret


def _issue_jwt(player_key: str, email: str) -> str:
    now = int(time.time())
    payload = {
        "sub": player_key,
        "email": email,
        "type": "local",
        "iat": now,
        "exp": now + JWT_EXPIRY_DAYS * 86400,
    }
    return jwt.encode(payload, _require_jwt_secret(), algorithm="HS256")


def verify_local_jwt(token: str) -> str | None:
    """Return the player_key when token is a valid local JWT, else None."""
    secret = _jwt_secret()
    if not secret or token.count(".") != 2:
        return None
    try:
        payload = jwt.decode(token, secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    if payload.get("type") != "local":
        return None
    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.startswith(LOCAL_KEY_PREFIX):
        return None
    return sub


# Login brute-force protection: in-memory per-email window. Resets on
# process restart (documented limitation; the API runs as one instance).
_LOGIN_FAILS: dict[str, list[float]] = {}
_LOGIN_WINDOW_S = 10 * 60
_LOGIN_MAX_FAILS = 10


def _login_rate_limited(email: str) -> bool:
    now = time.time()
    fails = [t for t in _LOGIN_FAILS.get(email, []) if now - t < _LOGIN_WINDOW_S]
    _LOGIN_FAILS[email] = fails
    return len(fails) >= _LOGIN_MAX_FAILS


def _record_login_failure(email: str) -> None:
    _LOGIN_FAILS.setdefault(email, []).append(time.time())


class LocalSignup(BaseModel):
    email: str
    password: str
    display_name: str = ""

    @field_validator("email")
    @classmethod
    def _email_ok(cls, v: str) -> str:
        v = v.strip().lower()
        if not _EMAIL_RE.match(v):
            raise ValueError("Enter a valid email address.")
        return v

    @field_validator("password")
    @classmethod
    def _password_ok(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters.")
        return v

    @field_validator("display_name")
    @classmethod
    def _name_ok(cls, v: str) -> str:
        return v.strip()[:80]


class LocalLogin(BaseModel):
    email: str
    password: str


# NOTE: the /api/auth/* route handlers live just below `app = FastAPI(...)`
# further down this file — decorators need the app object to exist.


# --------------------------------------------------------------------------
# Crew (admin/mod) gating
# --------------------------------------------------------------------------
# Mirrors the bot's admin model (cogs/common.py is_admin): the "Tournament
# Admin" role, the "Tournament Director" role, or Manage Server permission —
# plus the "Mod" and "Admin" crew roles, since the app's admin surface is
# meant for any admin/moderator. Discord REST lookups gate crew/admin-only
# endpoints; the only write the API ever performs is granting/revoking the
# Mod and Tournament Director roles in the crew management screen (see
# discord_modify_member_role — Admin-role changes stay owner-managed in
# Discord itself).
CREW_ROLE_NAMES = frozenset(
    {"Tournament Admin", "Admin", "Mod", "Tournament Director"}
)
_MANAGE_GUILD_BIT = 1 << 5


# Guild standings are cached briefly per user. Every crew/admin gate
# used to re-run the full Discord lookup (member + guild + roles), and
# /api/players/me runs three gates back to back — up to nine Discord
# calls to render one screen. Under load those calls rate-limit and
# time out, the gate answers "not verified", and admin surfaces
# flicker in and out (the server owner, holding the Admin role,
# intermittently lost the Settings admin rows). Only successful
# standings are cached — a failed lookup (None) always retries
# Discord fresh on the next call.
_STANDING_CACHE_TTL_S = 300.0
_STANDING_CACHE_MAX = 1024
_standing_cache: dict[str, tuple[float, tuple[bool, frozenset]]] = {}


def _invalidate_standing(discord_id: str) -> None:
    """Drop a user's cached standing (e.g. after a role change)."""
    _standing_cache.pop(str(discord_id), None)


async def _fetch_guild_standing(
    discord_id: str,
) -> tuple[bool, set[str]] | None:
    key = str(discord_id)
    now = time.monotonic()
    cached = _standing_cache.get(key)
    if cached is not None:
        if cached[0] > now:
            privileged, names = cached[1]
            return privileged, set(names)
        del _standing_cache[key]
    standing = await _fetch_guild_standing_uncached(discord_id)
    if standing is not None:
        if len(_standing_cache) >= _STANDING_CACHE_MAX:
            # Bound the cache like the token cache: expired first,
            # then start over — correctness never depends on it.
            for k in [k for k, (exp, _s) in _standing_cache.items()
                      if exp <= now]:
                del _standing_cache[k]
            if len(_standing_cache) >= _STANDING_CACHE_MAX:
                _standing_cache.clear()
        _standing_cache[key] = (
            now + _STANDING_CACHE_TTL_S,
            (standing[0], frozenset(standing[1])))
    return standing


async def _fetch_guild_standing_uncached(
    discord_id: str,
) -> tuple[bool, set[str]] | None:
    """Guild standing for a Discord user: (privileged, role_names).

    privileged = guild owner or holds the Manage Server permission.
    Returns None when Discord couldn't be reached or the user wasn't found.
    """
    bot_token = os.environ.get("DISCORD_TOKEN")
    guild_id = os.environ.get("GUILD_ID") or str(config.GUILD_ID or "")
    if not bot_token or not guild_id:
        return None
    headers = {"Authorization": f"Bot {bot_token}"}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            member_resp = await client.get(
                f"https://discord.com/api/v10/guilds/{guild_id}"
                f"/members/{discord_id}",
                headers=headers,
            )
            if member_resp.status_code != 200:
                return None
            member = member_resp.json()
            privileged = False
            # Guild owner implicitly holds every permission (Administrator),
            # but carries no explicit roles — recognize them directly.
            try:
                guild_resp = await client.get(
                    f"https://discord.com/api/v10/guilds/{guild_id}",
                    headers=headers,
                )
                if guild_resp.status_code == 200 and str(
                    guild_resp.json().get("owner_id")
                ) == str(discord_id):
                    privileged = True
            except (httpx.HTTPError, ValueError, TypeError, KeyError):
                pass
            try:
                if int(member.get("permissions", "0")) & _MANAGE_GUILD_BIT:
                    privileged = True
            except (TypeError, ValueError):
                pass
            roles_resp = await client.get(
                f"https://discord.com/api/v10/guilds/{guild_id}/roles",
                headers=headers,
            )
            if roles_resp.status_code != 200:
                return None
            member_role_ids = set(member.get("roles") or [])
            names = {
                r["name"]
                for r in roles_resp.json()
                if r.get("id") in member_role_ids
            }
            return privileged, names
    except (httpx.HTTPError, httpx.InvalidURL):
        # InvalidURL: malformed proxy/URL config in the environment,
        # raised at client construction (same lesson as
        # fetch_discord_user) — a couldn't-check, never a crash.
        return None
    except (ValueError, TypeError, KeyError):
        return None


async def fetch_crew_status(discord_id: str) -> bool | None:
    """Is this Discord user crew (admin/mod/director) in the guild?

    Returns True/False when Discord answered, None when the check could not
    be performed (no bot token configured, network/Discord failure). Single
    function so unit tests can monkeypatch it.

    Local (email) accounts: only local admins count as crew; everyone else
    is a regular player.
    """
    if str(discord_id).startswith(LOCAL_KEY_PREFIX):
        cred = await db.get_local_credential_by_key(DB_PATH, str(discord_id))
        return bool(cred and cred["is_admin"])
    standing = await _fetch_guild_standing(discord_id)
    if standing is None:
        return None
    privileged, names = standing
    return privileged or bool(names & CREW_ROLE_NAMES)


# Full admins only: mods and tournament directors are deliberately excluded.
ADMIN_ROLE_NAMES = frozenset({"Tournament Admin", "Admin"})


async def fetch_admin_status(discord_id: str) -> bool | None:
    """Is this Discord user a full admin (owner / Manage Server / Admin)?

    Used for destructive actions like tournament delete.

    Local (email) accounts never touch Discord: their admin flag lives in
    local_credentials.is_admin instead.
    """
    if str(discord_id).startswith(LOCAL_KEY_PREFIX):
        cred = await db.get_local_credential_by_key(DB_PATH, str(discord_id))
        return bool(cred and cred["is_admin"])
    standing = await _fetch_guild_standing(discord_id)
    if standing is None:
        return None
    privileged, names = standing
    return privileged or bool(names & ADMIN_ROLE_NAMES)


# Mods may manage submitted AltShot scorecards alongside admins, but
# Tournament Directors may not.
MOD_ADMIN_ROLE_NAMES = frozenset({"Tournament Admin", "Admin", "Mod"})


async def fetch_mod_admin_status(discord_id: str) -> bool | None:
    """Is this Discord user a mod or admin (owner / Manage Server / Admin /
    Mod / Tournament Admin)? Tournament Directors do NOT pass.

    Used for AltShot scorecard manipulation: editing, deleting, or
    otherwise changing a submitted score.

    Local (email) accounts: local admins pass, everyone else does not.
    """
    if str(discord_id).startswith(LOCAL_KEY_PREFIX):
        cred = await db.get_local_credential_by_key(DB_PATH, str(discord_id))
        return bool(cred and cred["is_admin"])
    standing = await _fetch_guild_standing(discord_id)
    if standing is None:
        return None
    privileged, names = standing
    return privileged or bool(names & MOD_ADMIN_ROLE_NAMES)


# The "Solo" Discord role (Cayden 2026-10-18): holders may input their
# own witness for a solo tournament tee time (the witness must be crew).
SOLO_ROLE_NAMES = frozenset({"Solo"})


async def fetch_solo_status(discord_id: str) -> bool | None:
    """Does this Discord user hold the "Solo" role?

    Returns True/False when Discord answered, None when the check could
    not be performed. Local (email) accounts have no Discord roles, so
    they are always False.
    """
    if str(discord_id).startswith(LOCAL_KEY_PREFIX):
        return False
    standing = await _fetch_guild_standing(discord_id)
    if standing is None:
        return None
    _privileged, names = standing
    return bool(names & SOLO_ROLE_NAMES)


# --------------------------------------------------------------------------
# Discord REST helpers for the in-app crew management screen.
# Module-level functions so unit tests can monkeypatch them, mirroring the
# fetch_*_status pattern above. These are the API's only Discord writes:
# granting/revoking Mod and Tournament Director roles.
# --------------------------------------------------------------------------
def _discord_headers() -> dict | None:
    """Bot-token auth headers for the Discord REST API.

    None when no bot token is configured (DISCORD_TOKEN env, else the bot's
    config).
    """
    token = os.environ.get("DISCORD_TOKEN") or config.DISCORD_TOKEN
    if not token:
        return None
    return {"Authorization": f"Bot {token}"}


def _discord_guild_id() -> str:
    """Guild id for Discord REST calls (GUILD_ID env, else bot config)."""
    return os.environ.get("GUILD_ID") or str(config.GUILD_ID or "")


async def discord_guild_roles() -> list[dict] | None:
    """All roles in the guild, via Discord's REST API.

    None when Discord couldn't be reached or the API isn't configured.
    """
    headers = _discord_headers()
    guild_id = _discord_guild_id()
    if not headers or not guild_id:
        return None
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                f"https://discord.com/api/v10/guilds/{guild_id}/roles",
                headers=headers,
            )
    except (httpx.HTTPError, httpx.InvalidURL):
        return None
    if resp.status_code != 200:
        return None
    try:
        return resp.json()
    except (ValueError, TypeError):
        return None


async def discord_guild_members() -> list[dict] | None:
    """Up to 1000 guild members, via Discord's REST API.

    None when Discord couldn't be reached or the API isn't configured.
    """
    headers = _discord_headers()
    guild_id = _discord_guild_id()
    if not headers or not guild_id:
        return None
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                f"https://discord.com/api/v10/guilds/{guild_id}/members",
                params={"limit": 1000},
                headers=headers,
            )
    except (httpx.HTTPError, httpx.InvalidURL):
        return None
    if resp.status_code != 200:
        return None
    try:
        return resp.json()
    except (ValueError, TypeError):
        return None


async def discord_modify_member_role(discord_id: str, role_id: str,
                                     action: str) -> int | None:
    """Grant (PUT) or revoke (DELETE) a guild role for a member.

    Returns the HTTP status code, or None on transport failure. Discord
    answers 204 on success and 404 when the member isn't in the guild.
    """
    headers = _discord_headers()
    guild_id = _discord_guild_id()
    if not headers or not guild_id or action not in ("grant", "revoke"):
        return None
    method = "PUT" if action == "grant" else "DELETE"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.request(
                method,
                f"https://discord.com/api/v10/guilds/{guild_id}"
                f"/members/{discord_id}/roles/{role_id}",
                headers=headers,
            )
    except (httpx.HTTPError, httpx.InvalidURL):
        return None
    return resp.status_code


async def require_crew(user: CurrentUser) -> dict:
    """Dependency: 403 unless the caller is crew, 503 when unverifiable."""
    ok = await fetch_crew_status(user["discord_id"])
    if ok is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify crew status — try again shortly.",
        )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Crew only: requires an admin/moderator role.",
        )
    return user


CrewUser = Annotated[dict, Depends(require_crew)]


async def require_admin_user(user: CurrentUser) -> dict:
    """Dependency: 403 unless the caller is a full admin, 503 when
    unverifiable. Mods and tournament directors do NOT pass."""
    ok = await fetch_admin_status(user["discord_id"])
    if ok is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify admin status — try again shortly.",
        )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin only: requires the Admin role.",
        )
    return user


AdminUser = Annotated[dict, Depends(require_admin_user)]


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def utc_iso(value: str | None) -> str | None:
    """Normalize a stored ``starts_at`` to ISO-8601 UTC.

    Uses the bot's own tee_time_unix parser; unparseable values pass through
    unchanged (same fail-open philosophy as sl.tee_time_passed).
    """
    if not value:
        return None
    unix = sl.tee_time_unix(value)
    if unix is None:
        return value
    return datetime.fromtimestamp(unix, tz=timezone.utc).isoformat()


async def _tournament_or_404(tournament_id: int) -> dict:
    t = await db.get_tournament(DB_PATH, tournament_id)
    if not t or t["guild_id"] != GUILD_ID:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tournament not found",
        )
    return t


async def _tee_time_or_404(tee_time_id: int) -> tuple[dict, dict]:
    """Returns (tee_time, tournament) for a tee time in this guild."""
    tt = await db.get_tee_time(DB_PATH, tee_time_id)
    if not tt:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tee time not found",
        )
    t = await _tournament_or_404(tt["tournament_id"])
    return tt, t


def _round_effective(t: dict, rnd: dict | None) -> tuple[str, str | None]:
    """A round's effective (course, pars_csv) — per-round course
    selection (Cayden 2026-10-28): the round's own values when set,
    else the tournament's. Clients always see resolved values and
    never implement this fallback themselves."""
    if rnd is not None:
        return (rnd.get("course") or t["course"],
                rnd.get("pars") or t.get("pars"))
    return t["course"], t.get("pars")


async def _pars_for_round(t: dict, round_number: int) -> str | None:
    """Effective pars CSV for one round of a tournament."""
    rnd = await db.get_round(DB_PATH, t["id"], round_number)
    return _round_effective(t, rnd)[1]


async def _course_pars_for_round(t: dict,
                                 round_number: int) -> tuple[str, str | None]:
    """Effective (course, pars_csv) for one round of a tournament."""
    rnd = await db.get_round(DB_PATH, t["id"], round_number)
    return _round_effective(t, rnd)


def _reject_nine_hole_only(course: str | None, holes: int) -> None:
    """422 when a 9-hole-only course (e.g. Top of the Rock, Cayden
    2026-12-17) is used for anything but a 9-hole round.

    The check goes through getattr: a course module too old to know
    about 9-hole-only courses (the local test mirror's snapshot) has
    none in its data, so treating every course as 18-hole there is
    correct for that data. Production loads the current module.
    """
    check = getattr(gc, "is_nine_hole_only", None)
    if course and holes != 9 and check is not None and check(course):
        message = getattr(gc, "nine_hole_only_message", None)
        detail = (message(course) if message is not None else
                  "That course is a 9-hole course — it can only be "
                  "used for 9-hole rounds.")
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=detail,
        )


def _pars_or_422(course: str, holes: int) -> list[int]:
    """Auto-fill pars for a course, or 422 with the right reason:
    the 9-hole-only refusal for a short course used over more holes,
    'Unknown course' for a name the course database doesn't know."""
    _reject_nine_hole_only(course, holes)
    auto = gc.course_pars(course, holes)
    if not auto:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Unknown course — pick one from the course list.",
        )
    return auto


async def _require_previous_round_played(tournament_id: int,
                                         player_discord_id: str,
                                         round_number: int) -> None:
    """Play-in-order gate: Round N needs a submitted previous-round card.

    "Submitted" = pending or verified — the round was actually played.
    Raises 403 previous_round_incomplete otherwise. Round 1 is always open.
    """
    if round_number <= 1:
        return
    prev = round_number - 1
    if not await db.has_completed_round_card(DB_PATH, tournament_id,
                                             player_discord_id, prev):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "previous_round_incomplete",
                "message": (
                    f"Round {prev} must be submitted before playing "
                    f"Round {round_number} — tournament rounds are played "
                    "in order."
                ),
            },
        )


def _player_json(p: dict) -> dict:
    return {
        "discord_id": p.get("discord_id"),
        "display_name": p.get("display_name"),
        "golfplus_handle": p.get("golfplus_handle"),
        "team_id": p.get("team_id"),
        "team_name": p.get("team_name"),
    }


async def _player_with_handle(db_path, pid: str) -> dict:
    """Structured player object with Golf+ handle — app-only enrichment.

    display_name stays as composed by display_name_of (Discord surfaces use
    it unchanged); the app prefers golfplus_handle via golferDisplayName().
    """
    p = await db.get_player(db_path, pid)
    return {
        "discord_id": pid,
        "display_name": db.display_name_of(p, pid),
        "golfplus_handle": p.get("golfplus_handle") if p else None,
    }


def _split_name_handle(name: str) -> tuple[str, str | None]:
    """Split a display_name_of-composed name into (display_name, handle).

    display_name_of appends " (Golf+: handle)" when a handle is set; some
    responses only carry the composed string, so the API splits it back
    apart here for the app. Kept in the API layer (never db.py) so Discord
    behavior is untouched.
    """
    m = re.match(r"^(.*) \(Golf\+: (.+)\)$", (name or "").strip())
    if m:
        return m.group(1), m.group(2)
    return (name or "").strip(), None


def _witness_json(w: dict) -> dict:
    return {
        "discord_id": w["discord_id"],
        "display_name": w.get("display_name"),
        "golfplus_handle": w.get("golfplus_handle"),
        "joined_at": utc_iso(w.get("joined_at")),
        "added_by": w.get("added_by"),
        # Viewer is the reserved stand-in witness, not a login account.
        "is_viewer": str(w["discord_id"]) == db.VIEWER_WITNESS_ID,
    }


def _tee_time_json(tt: dict, players: list[dict],
                   witnesses: list[dict] | None = None,
                   course: str | None = None,
                   pars_csv: str | None = None) -> dict:
    return {
        "id": tt["id"],
        "label": tt["label"],
        "starts_at": utc_iso(tt.get("starts_at")),
        "max_players": tt["max_players"],
        "created_by": tt["created_by"],
        "round_number": tt.get("round_number") or 1,
        # The round's effective course/pars (per-round course
        # selection); populated by callers that have the tournament.
        "course": course,
        "pars": _parse_pars(pars_csv),
        "started_at": utc_iso(tt.get("started_at")),
        "archived_at": utc_iso(tt.get("archived_at")),
        "players": [_player_json(p) for p in players],
        # Witness rule (Cayden 2026-10-17): witness_rule marks tee times
        # created under the solo-witness requirement (older tee times
        # are grandfathered and report False).
        "witness_rule": bool(tt.get("witness_rule")),
        "witnesses": [_witness_json(w) for w in (witnesses or [])],
    }


def _card_json(card: dict, pars_csv: str | None) -> dict:
    scores = json.loads(card["holes_json"])
    pars = _parse_pars(pars_csv)
    thru = sum(1 for s in scores if s is not None)
    try:
        hole_times = json.loads(card.get("hole_times_json") or "[]")
    except (ValueError, TypeError):
        hole_times = []
    hole_times = (list(hole_times) + [None] * len(scores))[:len(scores)]
    return {
        "id": card["id"],
        "player_discord_id": card["player_discord_id"],
        "team_id": card.get("team_id"),
        "round_number": card.get("round_number") or 1,
        "scores": scores,
        "total": card["total"],
        "to_par": sl.to_par(card["total"], pars),
        "thru": thru,
        "status": card["status"],
        "submitted_by": card.get("submitted_by"),
        "submitted_at": utc_iso(card.get("submitted_at")),
        "witness_name": card.get("witness_name"),
        # Witness co-submit (Cayden 2026-10-17): a solo card on a
        # witness-rule tee time waits at awaiting_witness until a joined
        # witness co-submits; both submission timestamps are exposed so
        # the app can show when the player submitted and when the
        # witness co-submitted.
        "awaiting_witness": bool(card.get("awaiting_witness")),
        "witness_discord_id": card.get("witness_discord_id"),
        "witness_submitted_at": utc_iso(card.get("witness_submitted_at")),
        "hole_times": hole_times,
    }


def _tournament_json(t: dict, registered: bool,
                     rounds: list[dict] | None = None,
                     my_completed_rounds: list[int] | None = None,
                     seasons: list[dict] | None = None,
                     my_tee_times: list[dict] | None = None) -> dict:
    pars_csv = t.get("pars")
    pars = None
    if pars_csv:
        try:
            pars = [int(p) for p in str(pars_csv).split(",") if p.strip()]
        except ValueError:
            pars = None
    rounds = rounds or []
    return {
        "id": t["id"],
        "name": t["name"],
        "format": t["format"],
        "league": t.get("league"),
        # Team scoring choice (GGA Teams only); None = no choice made.
        "team_scoring": t.get("team_scoring"),
        "holes": t["holes"],
        "course": t["course"],
        "status": t["status"],
        "start_date": t.get("start_date"),
        "end_date": t.get("end_date"),
        "tee_position": t.get("tee_position"),
        "pin_position": t.get("pin_position"),
        "wind_strength": t.get("wind_strength"),
        "green_speed": t.get("green_speed"),
        # Purse in credits (Cayden 2026-12-09); None = no purse.
        "purse": t.get("purse"),
        "pars": pars,
        "registered": registered,
        # Season(s) this tournament counts toward (Cayden 2026-10-18:
        # exactly one by design; empty = counts for no season).
        "seasons": [
            {"id": s["id"], "name": s["name"], "status": s["status"],
             "league": s.get("league")}
            for s in (seasons or [])
        ],
        # Rounds the requesting user has already finished here (submitted
        # own or team card). The app hides them in the tee-time round
        # picker — a finished round can't be booked again.
        "my_completed_rounds": my_completed_rounds or [],
        # The requesting user's own live tee times in this event
        # (id / round / start only), so Profile's "My events" can
        # offer jumping straight to one (Cayden 2026-12-30). Never
        # anyone else's tee times.
        "my_tee_times": my_tee_times or [],
        "num_rounds": len(rounds) or 1,
        "rounds": [
            {
                "round_number": r["round_number"],
                "tee_position": r["tee_position"],
                "pin_position": r["pin_position"],
                "wind_strength": r["wind_strength"],
                "start_date": r.get("start_date"),
                "end_date": r.get("end_date"),
                # Effective per-round format: the round's own when set
                # (Mixed tournaments), else the tournament's.
                "format": r.get("format") or t["format"],
                # Effective per-round course/pars (the round's own when
                # set, else the tournament's) so clients never resolve
                # the fallback themselves.
                "course": r.get("course") or t["course"],
                "pars": _parse_pars(r.get("pars") or pars_csv),
            }
            for r in rounds
        ],
    }


# --------------------------------------------------------------------------
# Request schemas
# --------------------------------------------------------------------------
class TeeTimeCreate(BaseModel):
    label: str
    date: str  # YYYY-MM-DD
    time: str  # HH:MM 24h
    max_players: int = Field(default=4, ge=1, le=4)
    round_number: int = Field(default=1, ge=1, le=5)
    # Alt-shot: the tournament team the creator is repping (one rep per
    # team per sheet). Required for team-format tournaments.
    team_id: int | None = None

    @field_validator("label")
    @classmethod
    def _label_nonempty(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("label must be non-empty")
        return v[:80]


class TeeTimeUpdate(BaseModel):
    """Edit a tee time: any subset of label/date/time/round. At least one required."""
    label: str | None = None
    date: str | None = None  # YYYY-MM-DD
    time: str | None = None  # HH:MM 24h
    round_number: int | None = Field(default=None, ge=1, le=5)

    @field_validator("label")
    @classmethod
    def _label_clean(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not v:
            raise ValueError("label must be non-empty")
        return v[:80]

    @model_validator(mode="after")
    def _at_least_one(self):
        if self.label is None and self.date is None and self.time is None:
            raise ValueError("nothing to change: pass label, date or time")
        return self

    @field_validator("date")
    @classmethod
    def _valid_date(cls, v: str) -> str:
        # Same semantics as the bot: sl.parse_date raises ValueError on bad input.
        sl.parse_date(v)
        return v.strip()

    @field_validator("time")
    @classmethod
    def _valid_time(cls, v: str) -> str:
        if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", (v or "").strip()):
            raise ValueError("time must look like `19:30` (24-hour HH:MM)")
        return v.strip()


class TournamentUpdate(BaseModel):
    """Edit a tournament: any subset of name/description/dates/course.

    Format, holes and rounds are intentionally NOT editable — changing them
    would corrupt existing scorecards.
    """

    name: str | None = None
    description: str | None = None
    start_date: str | None = None  # YYYY-MM-DD
    end_date: str | None = None  # YYYY-MM-DD
    course: str | None = None
    # League change (Cayden 2026-12-01): editable like the other
    # details. A tournament linked to a season in another league is
    # unlinked from it first (its points there are removed) — the
    # endpoint reports the seasons it was counting toward afterwards.
    league: str | None = None
    # Team scoring choice (GGA Teams only): changing it re-computes the
    # leaderboard and, for completed tournaments, re-awards season
    # points. None = leave it alone.
    team_scoring: str | None = None
    # Purse (Cayden 2026-12-09): credits split by finishing position.
    # Absent = leave it alone; a value sets it; explicit null clears it
    # (no purse). The endpoint reads model_fields_set to tell an
    # explicit null from an absent field.
    purse: int | None = None

    @field_validator("purse")
    @classmethod
    def _purse_nonnegative(cls, v: int | None) -> int | None:
        if v is None:
            return None
        if v < 0:
            raise ValueError("purse must be a non-negative number of credits")
        return v

    @field_validator("team_scoring")
    @classmethod
    def _known_team_scoring(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().lower()
        if v not in db.TEAM_SCORINGS:
            raise ValueError(f"Unknown team scoring '{v}'")
        return v

    @field_validator("name", "course")
    @classmethod
    def _nonblank_str(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not v:
            raise ValueError("must be non-empty")
        return v[:80]

    @field_validator("description")
    @classmethod
    def _description_clean(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return v.strip()[:500] or None

    @field_validator("league")
    @classmethod
    def _known_league(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().lower()
        if v not in db.LEAGUES:
            raise ValueError(f"Unknown league '{v}'")
        return v

    @field_validator("start_date", "end_date")
    @classmethod
    def _valid_date(cls, v: str | None) -> str | None:
        if v is None:
            return None
        # Same semantics as the bot: sl.parse_date raises ValueError on bad input.
        sl.parse_date(v)
        return v.strip()

    @model_validator(mode="after")
    def _something_to_change(self):
        if all(
            v is None
            for v in (self.name, self.description, self.start_date,
                      self.end_date, self.course, self.league,
                      self.team_scoring)
        ) and "purse" not in self.model_fields_set:
            # An explicit purse counts as a change even when it is null
            # (clearing the purse) — model_fields_set tells an explicit
            # null from an absent field.
            raise ValueError("nothing to change: pass at least one field")
        return self


class ScorecardSubmit(BaseModel):
    # Player formats (stroke): the card owner. Team formats (alt_shot /
    # scramble): unused — the shared card is filed under team_id. best_ball:
    # the member, filed as player + team.
    player_discord_id: str | None = None
    # Team formats: the tournament team this card belongs to.
    team_id: int | None = None
    # Full-length list; None marks a hole not yet played (live entry).
    scores: list[int | None]
    round_number: int = Field(default=1, ge=1, le=5)
    witness_name: str | None = Field(default=None, max_length=80)
    # complete=False: live partial save (in_progress). complete=True: final
    # submission — every hole must have a score.
    complete: bool = False

    @field_validator("witness_name")
    @classmethod
    def _witness_clean(cls, v: str | None) -> str | None:
        v = (v or "").strip()
        return v[:80] or None

    @field_validator("scores")
    @classmethod
    def _scores_in_range(cls, v: list[int | None]) -> list[int | None]:
        for s in v:
            if s is None:
                continue
            if not isinstance(s, int) or isinstance(s, bool) or not 1 <= s <= 15:
                raise ValueError(f"Score {s} is out of range — holes are scored 1-15.")
        return v


class PlayerUpdate(BaseModel):
    timezone: str | None = None
    golfplus_handle: str | None = None
    stats_private: bool | None = None


class RoundCreate(BaseModel):
    """Per-round Golf+ settings and dates. Round numbers are implied by list order."""

    tee_position: str = "middle"
    pin_position: str = "white"
    wind_strength: str = "moderate"
    # Optional per-round window; when omitted the server splits the
    # tournament's overall date range evenly across rounds.
    start_date: str | None = None
    end_date: str | None = None
    # Optional per-round course (Cayden 2026-10-28). Validated against
    # the course database in _validated_round (unknown → 422); when
    # omitted the round plays the tournament course.
    course: str | None = None
    # Optional per-round format (GGA Teams, Cayden 2026-12-01): only
    # 'mixed' tournaments carry one — 'scramble' (shared team card) or
    # 'strokeplay' (each member plays their own card). None = the round
    # inherits the tournament's format.
    format: str | None = None

    @field_validator("format")
    @classmethod
    def _known_round_format(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().lower()
        if v not in db.ROUND_FORMATS:
            raise ValueError(f"Unknown round format '{v}'")
        return v

    @field_validator("course")
    @classmethod
    def _course_clean(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        return v[:80] or None

    @field_validator("tee_position")
    @classmethod
    def _tee(cls, v: str) -> str:
        v = (v or "").strip()
        if v not in ("front", "middle", "back"):
            raise ValueError(f"Unknown tee position '{v}'")
        return v

    @field_validator("pin_position")
    @classmethod
    def _pin(cls, v: str) -> str:
        v = (v or "").strip()
        if v not in ("black", "white", "red"):
            raise ValueError(f"Unknown pin position '{v}'")
        return v

    @field_validator("wind_strength")
    @classmethod
    def _wind(cls, v: str) -> str:
        v = (v or "").strip()
        if v not in ("low", "moderate", "severe"):
            raise ValueError(f"Unknown wind strength '{v}'")
        return v


class TournamentCreate(BaseModel):
    """Mirrors /tournament create: same fields, same validation, same defaults."""

    name: str
    format: str  # validated against the bot's FORMAT ids below
    league: str  # required: protour | ggaccessible | gga_teams
    # Team scoring choice (GGA Teams only, Cayden 2026-12-01): how the
    # team's totals are produced. 'cumulative' is the only mode for now;
    # required for multi-round and strokeplay events in the teams league.
    team_scoring: str | None = None
    holes: int
    course: str
    start_date: str  # YYYY-MM-DD
    end_date: str  # YYYY-MM-DD
    tee_position: str = "middle"
    pin_position: str = "white"
    wind_strength: str = "moderate"
    green_speed: str = "pro"
    pars: str | None = None  # comma-separated override; auto-filled when omitted
    description: str | None = None
    # Purse (Cayden 2026-12-09): in-app credits split by finishing
    # position at completion (PGA percentages, top 20). None = no purse.
    purse: int | None = None
    # Which season's standings this tournament feeds (Cayden
    # 2026-10-18: seasons run side by side; the creator picks).
    # None = counts for no season.
    season_id: int | None = None
    # 1-5 rounds; each is one full play of the course (18 holes).
    # When omitted, a single round copies the top-level tee/pin/wind.
    rounds: list[RoundCreate] | None = None

    @model_validator(mode="after")
    def _rounds_valid(self) -> "TournamentCreate":
        if self.rounds is not None:
            if not 1 <= len(self.rounds) <= 5:
                raise ValueError("rounds must have 1-5 entries")
            if self.format == "match" and len(self.rounds) > 1:
                raise ValueError("match play tournaments are single-round")
            if len(self.rounds) > 1 and self.holes != 18:
                raise ValueError("multi-round tournaments are 18 holes per round")
        # Mixed format (GGA Teams per-round formats): only the teams
        # league, and every round must carry its own format.
        if self.format == "mixed":
            if self.league != "gga_teams":
                raise ValueError(
                    "Mixed format is only for the GGA Teams league")
            if not self.rounds:
                raise ValueError(
                    "Mixed tournaments need per-round formats — pass rounds"
                    " with a format ('scramble' or 'strokeplay') for each")
            if any(r.format is None for r in self.rounds):
                raise ValueError(
                    "Every round of a Mixed tournament needs a format"
                    " ('scramble' or 'strokeplay')")
        elif self.rounds is not None and any(
                r.format is not None for r in self.rounds):
            raise ValueError("Per-round formats need the Mixed format")
        # Team scoring (GGA Teams only, 'cumulative' the only mode for
        # now): required when the event is multi-round or plays any
        # strokeplay round — the events whose team totals are built up
        # across rounds and members.
        if self.team_scoring is not None and self.league != "gga_teams":
            raise ValueError(
                "Team scoring is only for the GGA Teams league")
        needs_scoring = (
            self.league == "gga_teams"
            and (self.format == "mixed"
                 or (self.rounds is not None and len(self.rounds) > 1)
                 or (self.rounds is not None
                     and any(r.format == "strokeplay" for r in self.rounds)))
        )
        if needs_scoring and self.team_scoring is None:
            raise ValueError(
                "Team scoring is required for multi-round and strokeplay"
                " events in the GGA Teams league — pick 'cumulative'")
        return self

    @field_validator("name", "course")
    @classmethod
    def _nonempty(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("must be non-empty")
        return v[:80]

    @field_validator("format")
    @classmethod
    def _known_format(cls, v: str) -> str:
        v = (v or "").strip()
        if v not in ("stroke", "match", "best_ball", "alt_shot",
                     "scramble", "mixed"):
            raise ValueError(f"Unknown format '{v}'")
        return v

    @field_validator("team_scoring")
    @classmethod
    def _known_team_scoring(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().lower()
        if v not in db.TEAM_SCORINGS:
            raise ValueError(f"Unknown team scoring '{v}'")
        return v

    @field_validator("league")
    @classmethod
    def _known_league(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in db.LEAGUES:
            raise ValueError(f"Unknown league '{v}'")
        return v

    @field_validator("holes")
    @classmethod
    def _nine_or_eighteen(cls, v: int) -> int:
        if v not in (9, 18):
            raise ValueError("holes must be 9 or 18")
        return v

    @field_validator("purse")
    @classmethod
    def _purse_nonnegative(cls, v: int | None) -> int | None:
        if v is None:
            return None
        if v < 0:
            raise ValueError("purse must be a non-negative number of credits")
        return v

    @field_validator("tee_position")
    @classmethod
    def _tee(cls, v: str) -> str:
        v = (v or "").strip()
        if v not in ("front", "middle", "back"):
            raise ValueError(f"Unknown tee position '{v}'")
        return v

    @field_validator("pin_position")
    @classmethod
    def _pin(cls, v: str) -> str:
        v = (v or "").strip()
        if v not in ("black", "white", "red"):
            raise ValueError(f"Unknown pin position '{v}'")
        return v

    @field_validator("wind_strength")
    @classmethod
    def _wind(cls, v: str) -> str:
        v = (v or "").strip()
        if v not in ("low", "moderate", "severe"):
            raise ValueError(f"Unknown wind strength '{v}'")
        return v

    @field_validator("green_speed")
    @classmethod
    def _green(cls, v: str) -> str:
        v = (v or "").strip()
        if v not in ("veryfast", "pro"):
            raise ValueError(f"Unknown green speed '{v}'")
        return v

    @field_validator("description")
    @classmethod
    def _desc_len(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return v.strip()[:500] or None


# --------------------------------------------------------------------------
# App
# --------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    import asyncio

    import aiosqlite

    if not os.path.exists(DB_PATH):
        raise RuntimeError(f"Bot database not found at {DB_PATH}")
    async with aiosqlite.connect(DB_PATH) as con:
        async with con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ) as cur:
            rows = await cur.fetchall()
    tables = {r[0] for r in rows}
    if "players" not in tables:
        raise RuntimeError(f"{DB_PATH} is missing the players table")

    # GGA Teams placeholders (Cayden, 2026-12-11): players already in
    # the app when rosters were seeded take their matching slots on
    # startup too, not only when the bot's init_db runs. Idempotent.
    if {"teams", "team_members", "team_placeholders", "tournaments",
            "registrations", "gate_profiles"} <= tables:
        # init_db also creates the placeholder/Squabbit tables when the
        # API happens to start before the bot, then runs the same sweeps.
        await db.init_db(DB_PATH)

    # Portrait archive backfill (Cayden, 2026-12-09): ready
    # portraits generated before the archive shipped (Baron +
    # Goodknight) get their file on startup. Best effort -- a
    # failure here never blocks startup.
    try:
        await _backfill_portrait_archive()
    except Exception:
        logging.getLogger("vgc.portraits").exception(
            "portrait archive backfill failed")

    # Push-notification engine: drain the push outbox and fire
    # tournament/round-start notifications once a minute.
    async def _push_loop():
        while True:
            try:
                await push_mod.check_starts(DB_PATH)
                await push_mod.drain_push_outbox(DB_PATH)
                # Lock Golf+ handicaps for handicap-mode tournaments
                # that have started (idempotent, usually no events).
                await _ensure_all_handicap_locks()
            except Exception:
                logging.getLogger("vgc.push").exception(
                    "push background loop error")
            await asyncio.sleep(60)

    task = asyncio.create_task(_push_loop())
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(title="Alpenglow VGC companion API", version="1.0.0", lifespan=lifespan)


@app.exception_handler(HTTPException)
async def coded_http_exception_handler(request: Request, exc: HTTPException):
    """Surface machine-readable error codes at the top level.

    The mobile-app contract expects {"code": "..."} — not FastAPI's default
    {"detail": {"code": "..."}} envelope — so the app can match on it.
    Plain-string details keep the standard {"detail": ...} shape.
    """
    from fastapi.responses import JSONResponse

    if isinstance(exc.detail, dict) and "code" in exc.detail:
        return JSONResponse(status_code=exc.status_code, content=exc.detail)
    return JSONResponse(status_code=exc.status_code,
                        content={"detail": exc.detail})


# --------------------------------------------------------------------------
# Local email+password auth routes (helpers/models defined near the top)
# --------------------------------------------------------------------------
@app.post("/api/auth/signup", status_code=status.HTTP_201_CREATED)
async def local_signup(body: LocalSignup) -> dict:
    """Create an email+password account. Returns a JWT on success."""
    _require_jwt_secret()  # 503 when unconfigured
    existing = await db.get_local_credential_by_email(DB_PATH, body.email)
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "email_taken"},
        )
    name = body.display_name or body.email.split("@")[0][:80] or "Player"
    player_key = LOCAL_KEY_PREFIX + secrets.token_hex(16)
    pw_hash = bcrypt.hashpw(
        body.password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
    await db.create_local_user(DB_PATH, body.email, pw_hash, player_key, name)
    return {
        "token": _issue_jwt(player_key, body.email),
        "player": {
            "discord_id": player_key,
            "display_name": name,
            "email": body.email,
        },
    }


@app.post("/api/auth/login")
async def local_login(body: LocalLogin) -> dict:
    """Email+password login. Returns a JWT on success."""
    _require_jwt_secret()  # 503 when unconfigured
    email = body.email.strip().lower()
    if _login_rate_limited(email):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed attempts — try again in a few minutes.",
        )
    cred = await db.get_local_credential_by_email(DB_PATH, email)
    # Always run a bcrypt check (dummy hash when unknown) so unknown and
    # wrong-password emails take the same time.
    dummy = bcrypt.hashpw(b"alpenglow-dummy", bcrypt.gensalt())
    stored = cred["password_hash"].encode("utf-8") if cred else dummy
    ok = bcrypt.checkpw(body.password.encode("utf-8"), stored) and cred
    if not ok:
        _record_login_failure(email)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    _LOGIN_FAILS.pop(email, None)
    player = await db.get_player(DB_PATH, cred["player_key"])
    return {
        "token": _issue_jwt(cred["player_key"], email),
        "player": {
            "discord_id": cred["player_key"],
            "display_name": (player or {}).get("display_name") or email,
            "email": email,
        },
    }


@app.get("/api/health")
async def health() -> dict:
    return {"ok": True}


# --------------------------------------------------------------------------
# Privacy policy (public page; the app links it from Settings)
# --------------------------------------------------------------------------
PRIVACY_POLICY_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Alpenglow VGC Privacy Policy</title>
<style>
  body { font-family: -apple-system, system-ui, sans-serif; max-width: 40em;
         margin: 2em auto; padding: 0 1.2em; line-height: 1.6; color: #222; }
  h1 { font-size: 1.5em; } h2 { font-size: 1.15em; margin-top: 1.8em; }
  .meta { color: #666; font-size: 0.9em; }
  .backbar a { color: #1565c0; font-weight: 600; text-decoration: none; }
</style>
</head>
<body>
<p class="backbar"><a href="/">&larr; Back to Alpenglow VGC</a></p>
<h1>Alpenglow VGC Privacy Policy</h1>
<p class="meta">Dated 2026-10-02</p>

<p>Alpenglow VGC is a community-run golf club for Golf+ players. This policy
describes what data the Alpenglow VGC companion app and its server collect,
how it is used, and how you can delete it.</p>

<h2>What we collect</h2>
<ul>
  <li><strong>Discord identity.</strong> When you sign in with Discord, we
  receive your Discord user ID and username. Your sign-in token is validated
  per request and is never stored.</li>
  <li><strong>Email accounts.</strong> If you create an account with an email
  address instead of Discord, we store your email address and a bcrypt hash of
  your password. We never store your actual password, and we never sell or
  share your email address.</li>
  <li><strong>Player profile.</strong> Your display name, optional Golf+ handle,
  and optional timezone (used to show tee times in your local time).</li>
  <li><strong>Push notifications.</strong> Your device's APNs push token and
  your notification preferences (which event types you want to hear about).</li>
  <li><strong>Tournament activity.</strong> Tournament registrations, tee time
  memberships, and scorecards you submit — including an optional witness name
  you may enter on a scorecard. Completed rounds feed season points, course
  records, and leaderboards.</li>
  <li><strong>Match play, alt-shot, and casual rounds.</strong> Your
  participation, scores, and win/loss records in match-play, alt-shot, and
  casual rounds.</li>
  <li><strong>On-device sign-in.</strong> Your sign-in token is kept on your
  own device (the OS keychain on the mobile app; your browser's local storage
  on the web version) so you stay signed in. It is never stored on our
  servers.</li>
</ul>

<h2>How it is used</h2>
<p>Your data is stored in the app's server database (hosted on Render) and is
used only to operate the community's tournaments, tee times, scorecards, and
leaderboards. Tournament information you participate in is visible to other
community members — for example on leaderboards, the tee sheet, and in posts
the club's Discord bot makes to the community's Discord server. Your data is
never sold, rented, or shared with advertisers.</p>

<h2>Deletion</h2>
<p>You can permanently delete your account and all associated personal data at
any time: in the app, go to <strong>Settings &rarr; Delete Account</strong>.
Alternatively, ask a server admin through the Alpenglow VGC Discord server and
they will delete it for you. Deletion removes your profile, device tokens,
notification preferences, registrations, tee time memberships, scorecards,
and season points. Shared community history (such as completed tournament
results and leaderboards) is left intact so other members' records stay
complete.</p>

<h2>Contact</h2>
<p>Questions about this policy? Reach a server admin through the Alpenglow VGC
Discord server.</p>
</body>
</html>"""


@app.get("/privacy", include_in_schema=False)
async def privacy_policy() -> Response:
    """Public static privacy policy page, linked from the app's Settings."""
    return Response(content=PRIVACY_POLICY_HTML, media_type="text/html")


# --------------------------------------------------------------------------
# Support page (public; the app links it from Settings; used as the
# App Store support URL)
# --------------------------------------------------------------------------
SUPPORT_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Alpenglow VGC &mdash; Support</title>
<style>
  body { font-family: -apple-system, system-ui, sans-serif; max-width: 40em;
         margin: 2em auto; padding: 0 1.2em; line-height: 1.6; color: #222; }
  h1 { font-size: 1.5em; } h2 { font-size: 1.15em; margin-top: 1.8em; }
  .meta { color: #666; font-size: 0.9em; }
  .backbar a { color: #1565c0; font-weight: 600; text-decoration: none; }
</style>
</head>
<body>
<p class="backbar"><a href="/">&larr; Back to Alpenglow VGC</a></p>
<h1>Alpenglow VGC &mdash; Support</h1>
<p class="meta">The companion app for the Alpenglow VGC golf community.</p>

<h2>Contact us</h2>
<p>Email: <a href="mailto:Alpenglowvgc@outlook.com">Alpenglowvgc@outlook.com</a></p>

<h2>Frequently asked questions</h2>

<h2>How do I join?</h2>
<p>Create an account in the app with Discord or with an email address, then set
your Golf+ username in your profile.</p>

<h2>My Golf+ username</h2>
<p>Your Golf+ username must match your Golf+ username <strong>exactly</strong>.
Set it in your profile. Rounds submitted under a mismatched username may be
voided.</p>

<h2>How do I delete my account?</h2>
<p>In the app, go to <strong>Settings &rarr; Delete Account</strong> and type
"delete" to confirm. This permanently removes your account data.</p>

<h2>Something wrong with a score or tournament?</h2>
<p>Contact a crew admin in the Alpenglow VGC Discord server, or email
<a href="mailto:Alpenglowvgc@outlook.com">Alpenglowvgc@outlook.com</a>.</p>
</body>
</html>"""


@app.get("/support", include_in_schema=False)
async def support_page() -> Response:
    """Public static support page, linked from the app's Settings."""
    return Response(content=SUPPORT_HTML, media_type="text/html")


# --------------------------------------------------------------------------
# OAuth intermediary redirect (mobile login)
# --------------------------------------------------------------------------
# Discord does not accept custom URL schemes (myapp://...) as OAuth redirect
# URIs. Register this https URL in the Discord Developer Portal instead; it
# bounces the browser back into the app via the custom scheme, preserving
# the query string (?code=... / ?error=...).
OAUTH_APP_REDIRECT = os.environ.get(
    "OAUTH_APP_REDIRECT", "com.alpenglow.vgc.app://oauth-callback"
)


@app.get("/oauth/callback")
async def oauth_callback(request: Request):
    """Bounce Discord's OAuth response back into the mobile app.

    No auth required — this is a plain browser redirect. The redirect target
    is server-controlled (OAUTH_APP_REDIRECT); only the query string is
    passed through, so this cannot be abused as an open redirect.
    """
    from fastapi.responses import RedirectResponse

    qs = str(request.query_params)
    target = f"{OAUTH_APP_REDIRECT}?{qs}" if qs else OAUTH_APP_REDIRECT
    return RedirectResponse(url=target, status_code=302)


# --------------------------------------------------------------------------
# Tournaments
# --------------------------------------------------------------------------
@app.get("/api/courses")
async def list_courses(user: CurrentUser) -> list[dict]:
    """Golf+ course catalog with official hole-by-hole pars.

    Used by the app's tournament-creation picker and score-entry
    indicators. Pars come from the bot's verified course database.
    """
    return [
        {
            "name": name,
            "pars": list(gc.COURSE_PARS[name]),
            "par_total": sum(gc.COURSE_PARS[name]),
        }
        for name in gc.COURSES
    ]


@app.get("/api/tournaments")
async def list_tournaments(user: CurrentUser,
                           league: str | None = None) -> list[dict]:
    league = _validate_league_param(league)
    rows = await db.list_tournaments(DB_PATH, GUILD_ID, league=league)
    out = []
    for t in rows:
        registered = await db.is_registered(DB_PATH, t["id"], user["discord_id"])
        rounds = await db.list_rounds(DB_PATH, t["id"])
        completed = await db.completed_round_numbers(
            DB_PATH, t["id"], user["discord_id"])
        seasons = await db.get_seasons_for_tournament(
            DB_PATH, t["id"], status=None)
        my_tee_times = [
            {"id": tt["id"], "round_number": tt["round_number"],
             "starts_at": tt["starts_at"]}
            for tt in await db.list_player_tee_times(
                DB_PATH, t["id"], user["discord_id"])
        ]
        out.append(_tournament_json(t, registered, rounds,
                                    my_completed_rounds=completed,
                                    seasons=seasons,
                                    my_tee_times=my_tee_times))
    return out


def _validated_round(r: "RoundCreate", body: "TournamentCreate") -> dict:
    """Validate one RoundCreate's date window and return its db dict.

    Raises HTTPException(400) on a bad range or a window outside the
    tournament's overall dates. Nones fall back to the even-split default
    in db.create_tournament.

    A round course is validated against the course database exactly like
    tournament tee times (unknown → 422) and always takes that course's
    pars; a round without a course stores the tournament's course/pars
    (db.create_tournament fills them in).
    """
    try:
        start_iso, end_iso = sl.validate_round_dates(
            r.start_date, r.end_date, body.start_date, body.end_date)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)
        )
    course = None
    pars_csv = None
    if r.course:
        auto = _pars_or_422(r.course, body.holes)
        course = r.course
        pars_csv = ",".join(str(p) for p in auto)
    return {
        "tee_position": r.tee_position,
        "pin_position": r.pin_position,
        "wind_strength": r.wind_strength,
        "start_date": start_iso,
        "end_date": end_iso,
        "course": course,
        "pars": pars_csv,
        # Per-round format (Mixed tournaments only — validated in the
        # model; None = the round inherits the tournament's format).
        "format": r.format,
    }


def _validate_league_param(league: str | None) -> str | None:
    """Validate a ?league= filter value (None = no filter)."""
    if league is None:
        return None
    v = league.strip().lower()
    if v not in db.LEAGUES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "unknown_league",
                    "message": f"Unknown league '{league}'."},
        )
    return v


async def _validate_season_pick(season_id: int | None,
                                league: str | None = None) -> dict | None:
    """Resolve a creator's season pick to its row (None pick → None).

    422 when the season doesn't exist in this guild or isn't active —
    a completed season's standings are closed to new tournaments.
    When ``league`` is given, 422 when the season plays in another
    league — a tournament only counts toward its own league's seasons.
    """
    if season_id is None:
        return None
    season = await db.get_season(DB_PATH, season_id)
    if not season or str(season["guild_id"]) != str(GUILD_ID):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "season_not_found",
                    "message": "That season does not exist."},
        )
    if season["status"] != "active":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "season_not_active",
                    "message": "That season has ended — pick an active one."},
        )
    if league is not None and season.get("league") != league:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "season_wrong_league",
                    "message": f"That season plays in the "
                               f"{db.LEAGUE_LABELS.get(season.get('league'), season.get('league'))} "
                               f"league — pick a {db.LEAGUE_LABELS[league]} season."},
        )
    return season


GOLFPLUS_API_BASE = "https://api.golfplusvr.com"


async def fetch_golfplus_pro_stats(user_id: int) -> dict | None:
    """Raw Pro round-stats payload for a Golf+ userId, or None.

    Best-effort: any transport/API failure returns None — the caller
    mints with the handicap it already has instead of failing.
    Single function so unit tests can monkeypatch it.
    """
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{GOLFPLUS_API_BASE}/users/round-stats-with-ranks"
                f"?difficulty=pro&userId={user_id}",
                headers={"User-Agent": "AlpenglowVGC-gate/1.0"},
            )
            if resp.status_code != 200:
                return None
            return resp.json()
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return None


async def fetch_golfplus_user(golf_username: str) -> dict | None:
    """Exact-matched Golf+ user row for a username, or None.

    Same search endpoint the gate uses; exact-match only. None when
    Golf+ is unreachable, the name has no exact match, or more than
    one player shares it. Single function so unit tests can
    monkeypatch it.
    """
    clean = (golf_username or "").strip()
    if not clean:
        return None
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{GOLFPLUS_API_BASE}/users/search-by-gp-username"
                f"?startsWith={quote(clean, safe='')}",
                headers={"User-Agent": "AlpenglowVGC-gate/1.0"},
            )
            if resp.status_code != 200:
                return None
            data = resp.json()
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return None
    users = data.get("users") if isinstance(data, dict) else None
    if not isinstance(users, list):
        return None
    needle = clean.lower()
    matches = [u for u in users
               if isinstance(u, dict)
               and str(u.get("username", "")).lower() == needle]
    if len(matches) != 1:
        return None
    return matches[0]


async def fetch_golfplus_profile_image_url(golf_username: str
                                           ) -> str | None:
    """profileImageUrl for a Golf+ username, or None.

    Same search endpoint the gate uses; exact-match only. None when
    Golf+ is unreachable, the name has no exact match, or the player
    has no profile image. The URL is signed/expiring (Oculus CDN) —
    the caller downloads + stores a copy, never hotlinks it. Single
    function so unit tests can monkeypatch it.
    """
    user = await fetch_golfplus_user(golf_username)
    if user is None:
        return None
    url = user.get("profileImageUrl")
    return url if isinstance(url, str) and url.strip() else None


async def download_golfplus_avatar(url: str
                                   ) -> tuple[bytes, str] | None:
    """Download a Golf+ avatar image: (bytes, content_type), or None.

    Server-side download with a timeout and the same 5 MB cap as an
    uploaded card photo. The image kind comes from the bytes
    (magic-byte sniff), never from a header or the URL. None on any
    transport failure, a non-200 status, an over-cap body, or bytes
    that are not a JPEG / PNG / WebP image.
    """
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            async with client.stream(
                    "GET", url,
                    headers={"User-Agent": "AlpenglowVGC-gate/1.0"},
            ) as resp:
                if resp.status_code != 200:
                    return None
                data = b""
                async for chunk in resp.aiter_bytes():
                    data += chunk
                    if len(data) > MAX_CARD_PHOTO_BYTES:
                        return None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return None
    content_type = _sniff_card_photo_bytes(data)
    if content_type is None:
        return None
    return data, content_type


async def _refresh_card_rarities(guild_id, discord_ids) -> None:
    """Guarded card-rarity refresh after points change — a card
    failure must never break the points award itself."""
    try:
        await db.refresh_card_rarities_for_players(
            DB_PATH, guild_id, discord_ids)
        # A fresh/carried T3/T4 or championship assignment with no
        # graphic yet starts its exact pull art (never a re-roll).
        for did in discord_ids or []:
            await _trigger_pull_art_generation(str(did))
    except Exception:
        pass


async def fetch_guild_member(discord_id: str) -> bool | None:
    """Is this Discord user a member of the Alpenglow guild?

    Bot-token lookup GET /guilds/{guild_id}/members/{discord_id} —
    the same mechanism _fetch_guild_standing uses. True = member,
    False = Discord answered 404 (not a member; local accounts are
    never members), None = the check could not be performed (no bot
    token configured, network/Discord failure). Single function so
    unit tests can monkeypatch it.
    """
    if str(discord_id).startswith(LOCAL_KEY_PREFIX):
        return False
    headers = _discord_headers()
    guild_id = _discord_guild_id()
    if headers is None or not guild_id:
        return None
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"https://discord.com/api/v10/guilds/{guild_id}"
                f"/members/{discord_id}",
                headers=headers,
            )
    except (httpx.HTTPError, httpx.InvalidURL):
        return None
    if resp.status_code == 200:
        return True
    if resp.status_code == 404:
        return False
    return None


def _tours_for_handicap(handicap) -> list[str]:
    """Tours for a Pro handicap — the gate's rule (bot/src/
    gate_config.py tours_for_handicap: 5 or better, stored <= 5,
    gets both tours; anything else, or no handicap on file, gets
    Accessible only). Inlined here because the API imports src from
    the golf-tournament-bot copy, which has no gate_config module."""
    if handicap is not None and handicap <= 5:
        return ["protour", "ggaccessible"]
    return ["ggaccessible"]


# --------------------------------------------------------------------------
# Wallet / purse (Cayden 2026-12-09): in-app credits. A tournament's
# purse is split by finishing position using PGA Tour percentages for
# positions 1-20, normalized so the full purse is distributed among
# the paid finishers. No real money anywhere.
# --------------------------------------------------------------------------
PGA_PAYOUT_PCT = [
    18.0, 10.9, 6.9, 4.9, 4.1, 3.7, 3.45, 3.2, 3.0, 2.8,
    2.6, 2.4, 2.2, 2.0, 1.9, 1.8, 1.7, 1.6, 1.5, 1.4,
]
_PGA_MAX_PAID_POSITION = len(PGA_PAYOUT_PCT)  # 20


def split_purse(purse: int, rows: list[dict]) -> list[dict]:
    """Split a purse (credits) across final-standings rows.

    rows: [{"player_discord_id", "position"}] in standing order — the
    same positions as season_points / the leaderboard.
    Returns [{"player_discord_id", "position", "amount"}].

    - Only positions 1-20 are paid (a whole tie group at the cut is
      included, PGA-style).
    - Ties split the combined percentages for the tied positions
      equally (PGA rule).
    - Percentages are normalized to the paid finishers so the full
      purse is distributed.
    - Amounts round to whole credits (half-up); any rounding remainder
      goes to the winner.
    """
    if purse <= 0 or not rows:
        return []
    ordered = sorted(rows, key=lambda r: r["position"])
    groups: list[tuple[int, list[dict]]] = []
    for r in ordered:
        pos = int(r["position"])
        if groups and groups[-1][0] == pos:
            groups[-1][1].append(r)
        else:
            groups.append((pos, [r]))
    raw: list[tuple[dict, float]] = []
    for pos, members in groups:
        if pos > _PGA_MAX_PAID_POSITION:
            continue
        k = len(members)
        combined = sum(
            PGA_PAYOUT_PCT[pos - 1 + i]
            for i in range(k)
            if pos - 1 + i < _PGA_MAX_PAID_POSITION
        )
        each = combined / k if k else 0.0
        for m in members:
            raw.append((m, each))
    total_raw = sum(p for _, p in raw)
    if total_raw <= 0:
        return []
    out = []
    for m, pct in raw:
        amount = int((pct / total_raw * purse) + 0.5)
        out.append({"player_discord_id": m["player_discord_id"],
                    "position": int(m["position"]), "amount": amount})
    # Rounding remainder goes to the winner (first finisher).
    remainder = purse - sum(o["amount"] for o in out)
    if remainder and out:
        out[0]["amount"] += remainder
    return out


async def award_purse(db_path, tournament_id) -> dict:
    """Pay a tournament's purse from its final standings. Idempotent:
    a tournament with purse_earning entries already recorded is never
    paid twice. Returns {"paid": n, "total": credits} (n = players
    paid) or {"paid": 0, "reason": ...} when nothing was paid."""
    t = await db.get_tournament(db_path, tournament_id)
    if t is None:
        return {"paid": 0, "reason": "no_tournament"}
    purse = t.get("purse")
    if not purse or purse <= 0:
        return {"paid": 0, "reason": "no_purse"}
    if await db.has_purse_payout(db_path, tournament_id):
        return {"paid": 0, "reason": "already_paid"}
    rows = await lr.final_standings_points(db_path, tournament_id)
    if not rows:
        return {"paid": 0, "reason": "no_standings"}
    splits = split_purse(purse, rows)
    paid = 0
    total = 0
    for s in splits:
        if s["amount"] <= 0 or not s.get("player_discord_id"):
            # Placeholders keep their finishing position, but Wallet was
            # not approved for them and their share is not redistributed.
            continue
        await db.add_wallet_entry(
            db_path, s["player_discord_id"], s["amount"], "purse_earning",
            tournament_id=tournament_id,
            description=f"Purse payout — {t['name']}"
                        f" (finished P{s['position']})",
        )
        paid += 1
        total += s["amount"]
    return {"paid": paid, "total": total}


async def _reaward_completed_points(t: dict) -> None:
    """Re-award season points for a completed tournament after a change
    that can move its ranking (a round's format, the team-scoring
    choice). Corrections carry their consequences (Cayden 2026-10-18):
    the recorded points follow the new ranking, exactly as when a
    tournament moves between seasons. No-op for tournaments that
    haven't completed.
    """
    if t["status"] != "completed":
        return
    for s in await db.get_seasons_for_tournament(DB_PATH, t["id"],
                                                 status=None):
        if s["status"] != "active":
            continue
        await db.delete_season_points(DB_PATH, s["id"], t["id"])
        rows = await lr.final_standings_points(DB_PATH, t["id"])
        await db.record_final_standings_points(
            DB_PATH, s["id"], t["id"],
            rows,
        )
        await _refresh_card_rarities(
            t.get("guild_id") or GUILD_ID,
            [r["player_discord_id"] for r in rows if r.get("player_discord_id")])
    # Purse payout follows the re-award (idempotent — a tournament
    # already paid is never paid twice).
    await award_purse(DB_PATH, t["id"])


async def _apply_tournament_season(t: dict,
                                   season_id: int | None) -> dict:
    """Set a tournament's season assignment to exactly `season_id`
    (None = counts for no season), moving its points with it.

    Points follow the link: rows in seasons it leaves are deleted,
    and a completed tournament's results are awarded into the new
    season (idempotently) — Cayden 2026-10-18: mistakes must be
    correctable. The target season is validated by the caller.
    """
    tid = t["id"]
    current = await db.get_seasons_for_tournament(DB_PATH, tid, status=None)
    current_ids = [s["id"] for s in current]
    removed_points = 0
    for s in current:
        if season_id is not None and s["id"] == season_id:
            continue
        removed_points += await db.delete_season_points(DB_PATH, s["id"], tid)
        await db.remove_tournament_from_season(DB_PATH, s["id"], tid)
    awarded = 0
    if season_id is not None:
        await db.add_tournament_to_season(DB_PATH, season_id, tid)
        if t["status"] == "completed":
            target = await db.get_season(DB_PATH, season_id)
            if target and target["status"] == "active":
                rows = await lr.final_standings_points(DB_PATH, tid)
                awarded = await db.record_final_standings_points(
                    DB_PATH, season_id, tid,
                    rows,
                )
                await _refresh_card_rarities(
                    t.get("guild_id") or GUILD_ID,
                    [r["player_discord_id"] for r in rows if r.get("player_discord_id")])
                # Purse payout follows the points (idempotent).
                await award_purse(DB_PATH, tid)
    return {
        "previous_season_ids": current_ids,
        "points_removed": removed_points,
        "points_awarded": awarded,
    }


@app.post("/api/tournaments", status_code=status.HTTP_201_CREATED)
async def create_tournament(body: TournamentCreate, user: CrewUser) -> dict:
    """Create a tournament (crew only). Mirrors /tournament create.

    Pars auto-fill from the course database for known courses, exactly
    like the bot. The bot picks the new tournament up from the outbox
    within a minute: it attaches the persistent Register button and
    refreshes the Tee Sheet board.
    """
    # Season pick validated first: a bad pick fails before anything is
    # created.
    await _validate_season_pick(body.season_id, body.league)
    try:
        start_d, end_d = sl.validate_date_range(body.start_date, body.end_date)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)
        )

    # A 9-hole-only course is refused for 18-hole tournaments even
    # when the creator supplies manual pars — the course has no back 9.
    _reject_nine_hole_only(body.course, body.holes)
    pars_clean = None
    if body.pars:
        try:
            parsed = sl.parse_pars(body.pars, body.holes)
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Bad pars: {e}",
            )
        pars_clean = ",".join(str(p) for p in parsed)
    else:
        auto = gc.course_pars(body.course, body.holes)
        if auto:
            pars_clean = ",".join(str(p) for p in auto)

    tid = await db.create_tournament(
        DB_PATH,
        GUILD_ID,
        body.name,
        body.format,
        body.holes,
        body.course,
        pars_clean,
        body.description,
        user["discord_id"],
        start_date=start_d.isoformat(),
        end_date=end_d.isoformat(),
        tee_position=body.tee_position,
        pin_position=body.pin_position,
        wind_strength=body.wind_strength,
        green_speed=body.green_speed,
        league=body.league,
        team_scoring=body.team_scoring,
        purse=body.purse,
        rounds=(
            [_validated_round(r, body) for r in body.rounds]
            if body.rounds
            else None
        ),
    )
    await db.enqueue_outbox(DB_PATH, "tournament_created", {"tournament_id": tid})
    # Link ONLY the season the creator picked (Cayden 2026-10-18:
    # seasons run side by side and the creator chooses which one the
    # standings go to; no pick = counts for no season). Validated
    # before creation above, so this cannot fail on a bad pick.
    # Failure-safe regardless: a link failure must never break
    # tournament creation.
    picked_season = None
    if body.season_id is not None:
        try:
            await db.add_tournament_to_season(DB_PATH, body.season_id, tid)
            picked_season = await db.get_season(DB_PATH, body.season_id)
        except Exception as e:
            print(f"season link failed for tournament {tid}: {e}")
    t = await db.get_tournament(DB_PATH, tid)
    rounds = await db.list_rounds(DB_PATH, tid)
    return _tournament_json(
        t, registered=await db.is_registered(
            DB_PATH, tid, user["discord_id"]), rounds=rounds,
        seasons=[picked_season] if picked_season else [])


@app.post("/api/tournaments/{tournament_id}/register")
async def register(tournament_id: int, user: CurrentUser) -> dict:
    """Compatibility endpoint: registration is automatic now.

    The app has no Register button. This only re-syncs the caller's
    eligibility; it cannot manually add an ineligible player.
    """
    t = await _tournament_or_404(tournament_id)
    if db.tournament_is_historical(t):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "registration_closed"})
    already = await db.is_registered(DB_PATH, t["id"], user["discord_id"])
    await db.sync_automatic_registrations(
        DB_PATH, discord_id=user["discord_id"], tournament_id=t["id"])
    if not await db.is_registered(DB_PATH, t["id"], user["discord_id"]):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "not_eligible",
                    "message": "Registration is automatic for eligible players."})
    return {"registered": True, "already": already}


@app.post("/api/tournaments/{tournament_id}/register/{discord_id}")
async def register_player_admin(tournament_id: int, discord_id: str,
                                user: CurrentUser) -> dict:
    """Admin registers one player for a tournament (GGA Teams rosters
    are admin-managed, so this is the only way onto a GGA Teams event
    besides a placeholder claim)."""
    t = await _tournament_or_404(tournament_id)
    if db.tournament_is_historical(t):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "registration_closed"},
        )
    is_admin = await fetch_admin_status(user["discord_id"])
    if is_admin is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify admin status — try again shortly.",
        )
    if not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "admin_only",
                    "message": "Only admins can register other players."},
        )
    already = await db.is_registered(DB_PATH, t["id"], discord_id)
    await db.sync_automatic_registrations(
        DB_PATH, discord_id=discord_id, tournament_id=t["id"])
    if not await db.is_registered(DB_PATH, t["id"], discord_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "not_eligible",
                    "message": "Registration is automatic; place Teams players on a roster."})
    return {"registered": True, "already": already}


@app.delete("/api/tournaments/{tournament_id}/register")
async def unregister(tournament_id: int, user: CurrentUser) -> dict:
    await _tournament_or_404(tournament_id)
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"code": "automatic_registration",
                "message": "Registration is automatic and cannot be removed manually."})

# --------------------------------------------------------------------------
# Tournament teams (alt-shot / best ball / scramble)
# --------------------------------------------------------------------------
TEAM_FORMATS = ("best_ball", "alt_shot", "scramble", "mixed")


def _require_team_format(t: dict) -> None:
    if t.get("format") not in TEAM_FORMATS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "not_team_format",
                "message": "Teams only apply to best ball / alternate shot / scramble / mixed tournaments.",
            },
        )


async def _team_handle(discord_id: str) -> str:
    """Golf+ handle first (Cayden's display rule), display name fallback."""
    p = await db.get_player(DB_PATH, discord_id)
    if p and (p.get("golfplus_handle") or "").strip():
        return p["golfplus_handle"].strip()
    return db.display_name_of(p, discord_id)


async def _team_json(team: dict) -> dict:
    members = await db.get_team_members(DB_PATH, team["id"])
    out = []
    for m in members:
        p = await db.get_player(DB_PATH, m["discord_id"])
        out.append({
            "discord_id": m["discord_id"],
            "display_name": m["display_name"],
            "golfplus_handle": (p.get("golfplus_handle") if p else None),
            "is_placeholder": False,
        })
    # GGA Teams roster placeholders ride along as members with no
    # discord_id — a name holding a slot until its player shows up.
    for ph in await db.get_team_placeholders(DB_PATH, team["id"]):
        out.append({
            "discord_id": None,
            "display_name": ph["placeholder_name"],
            "golfplus_handle": ph["placeholder_name"],
            "is_placeholder": True,
        })
    return {
        "id": team["id"],
        "name": team["name"],
        "created_by": team["created_by"],
        "partner_name": team.get("partner_name"),
        "members": out,
    }


class TeamCreate(BaseModel):
    """Form a 2-player team. Exactly one partner identifier is required:
    partner_discord_id (registered player, picked from a dropdown) or
    partner_name (typed name for a partner not in the app).

    player_discord_id is Player 1 — normally the caller. Cayden
    2026-10-12: an admin may create a team for two other players; the
    admin names Player 1, who becomes the team's creator and its only
    tee-sheet rep."""

    partner_discord_id: str | None = None
    partner_name: str | None = None
    player_discord_id: str | None = None

    @model_validator(mode="after")
    def _one_partner(self) -> "TeamCreate":
        did = (self.partner_discord_id or "").strip()
        name = (self.partner_name or "").strip()
        if bool(did) == bool(name):
            raise ValueError(
                "exactly one of partner_discord_id / partner_name is required")
        self.partner_discord_id = did or None
        self.partner_name = name[:50] or None
        p1 = (self.player_discord_id or "").strip()
        self.player_discord_id = p1 or None
        return self


class TeamMemberAdd(BaseModel):
    """Add one registered player to an existing team (GGA Teams squads
    need a 3rd member — team creation only picks one partner)."""

    player_discord_id: str


@app.get("/api/tournaments/{tournament_id}/teams")
async def list_teams(tournament_id: int, user: CurrentUser) -> dict:
    t = await _tournament_or_404(tournament_id)
    _require_team_format(t)
    return {
        "tournament_id": t["id"],
        "teams": [await _team_json(team)
                  for team in await db.get_teams(DB_PATH, t["id"])],
    }


@app.post("/api/tournaments/{tournament_id}/teams",
          status_code=status.HTTP_201_CREATED)
async def create_team(tournament_id: int, body: TeamCreate,
                      user: CurrentUser) -> dict:
    t = await _tournament_or_404(tournament_id)
    _require_team_format(t)
    if t["status"] not in ("registration_open", "in_progress"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "registration_closed"},
        )
    me = user["discord_id"]
    # Player 1 defaults to the caller. An admin may instead name two
    # other players — Player 1 becomes the team's creator and rep.
    player1 = body.player_discord_id or me
    if player1 != me:
        is_admin = await fetch_admin_status(me)
        if is_admin is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Could not verify admin status — try again shortly.",
            )
        if not is_admin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "admin_only",
                        "message": "Only admins can form a team for other players."},
            )
    if not await db.is_registered(DB_PATH, t["id"], player1):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "not_registered",
                    "message": "Register for the tournament before forming a team."},
        )
    partner_ids = [player1]
    partner_name = None
    if body.partner_discord_id:
        pid = body.partner_discord_id
        if pid == player1:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "self_partner",
                        "message": "You can't team up with yourself."},
            )
        if not await db.is_registered(DB_PATH, t["id"], pid):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "partner_not_registered",
                        "message": "Your partner must be registered for the tournament."},
            )
        partner_ids.append(pid)
        partner_label = await _team_handle(pid)
    else:
        partner_name = body.partner_name
        partner_label = partner_name
    # Cayden's rule: the same two players can't form a second team (either
    # player may still team up with someone else).
    existing = await db.find_team_by_pair(DB_PATH, t["id"], partner_ids,
                                         partner_name)
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "already_teamed",
                    "team_id": existing["id"],
                    "message": f"Already teamed up as {existing['name']}."},
        )
    name = f"{await _team_handle(player1)} & {partner_label}"[:50]
    if await db.get_team_by_name(DB_PATH, t["id"], name):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "team_name_taken"},
        )
    team_id = await db.create_team(DB_PATH, t["id"], name, player1,
                                   partner_name=partner_name)
    for pid in partner_ids:
        await db.add_team_member(DB_PATH, team_id, pid)
    return await _team_json(await db.get_team(DB_PATH, team_id))


class TeamPlaceholderAdd(BaseModel):
    """Hold a roster slot by name for a player not in the app yet
    (GGA Teams: the placeholder is claimed when that player sets
    their Golf+ handle)."""

    placeholder_name: str


@app.post("/api/tournaments/{tournament_id}/teams/{team_id}/placeholders")
async def add_team_placeholder(tournament_id: int, team_id: int,
                               body: TeamPlaceholderAdd,
                               user: CurrentUser) -> dict:
    """Admin holds a roster slot by name (a Squabbit/Golf+ username).
    The per-format cap counts real members + placeholders."""
    t = await _tournament_or_404(tournament_id)
    _require_team_format(t)
    team = await db.get_team(DB_PATH, team_id)
    if team is None or team["tournament_id"] != t["id"]:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "team_not_found"},
        )
    is_admin = await fetch_admin_status(user["discord_id"])
    if is_admin is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify admin status — try again shortly.",
        )
    if not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "admin_only",
                    "message": "Only admins can add placeholders."},
        )
    name = (body.placeholder_name or "").strip()
    if not name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "placeholder_name_required",
                    "message": "Enter a name for the placeholder."},
        )
    if await db.team_has_submitted_cards(DB_PATH, team_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "team_has_cards",
                    "message": "This team has submitted scorecards and "
                               "can't change its roster."},
        )
    cap = (3 if t.get("format") == "mixed"
           else 2 if t.get("format") == "alt_shot" else 4)
    if await db.team_slot_count(DB_PATH, team_id) >= cap:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "team_full",
                    "message": f"This team is full ({cap})."},
        )
    placeholders = await db.get_team_placeholders(DB_PATH, team_id)
    if any(p["placeholder_name"].lower() == name.lower()
           for p in placeholders):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "placeholder_exists",
                    "message": "That name is already a placeholder "
                               "on this team."},
        )
    members = await db.get_team_members(DB_PATH, team_id)
    for m in members:
        p = await db.get_player(DB_PATH, m["discord_id"])
        if (p and (p.get("golfplus_handle") or "").strip().lower()
                == name.lower()):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "already_on_team",
                        "message": "That player is already on this team."},
            )
    await db.add_team_placeholder(DB_PATH, team_id, name)
    return await _team_json(await db.get_team(DB_PATH, team_id))


@app.delete("/api/tournaments/{tournament_id}/teams/{team_id}/placeholders/{placeholder_name}")
async def remove_team_placeholder(tournament_id: int, team_id: int,
                                  placeholder_name: str,
                                  user: CurrentUser) -> dict:
    """Admin releases a held roster slot (name match is
    case-insensitive)."""
    t = await _tournament_or_404(tournament_id)
    _require_team_format(t)
    team = await db.get_team(DB_PATH, team_id)
    if team is None or team["tournament_id"] != t["id"]:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "team_not_found"},
        )
    is_admin = await fetch_admin_status(user["discord_id"])
    if is_admin is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify admin status — try again shortly.",
        )
    if not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "admin_only",
                    "message": "Only admins can remove placeholders."},
        )
    placeholders = await db.get_team_placeholders(DB_PATH, team_id)
    if not any(p["placeholder_name"].lower() == placeholder_name.lower()
               for p in placeholders):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "placeholder_not_found"},
        )
    if await db.team_has_submitted_cards(DB_PATH, team_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "team_has_cards",
                    "message": "This team has submitted scorecards and "
                               "can't change its roster."},
        )
    await db.remove_team_placeholder(DB_PATH, team_id, placeholder_name)
    return await _team_json(await db.get_team(DB_PATH, team_id))


@app.delete("/api/tournaments/{tournament_id}/teams/{team_id}/members/{discord_id}")
async def remove_team_member(tournament_id: int, team_id: int,
                             discord_id: str, user: CurrentUser) -> dict:
    """Remove a real member from a team. The team creator or an admin
    may remove; a team with submitted scorecards can't change."""
    t = await _tournament_or_404(tournament_id)
    _require_team_format(t)
    team = await db.get_team(DB_PATH, team_id)
    if team is None or team["tournament_id"] != t["id"]:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "team_not_found"},
        )
    me = user["discord_id"]
    is_admin = await fetch_admin_status(me)
    if team["created_by"] != me and not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "not_team_creator"},
        )
    members = await db.get_team_members(DB_PATH, team_id)
    if not any(m["discord_id"] == discord_id for m in members):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "member_not_found"},
        )
    if await db.team_has_submitted_cards(DB_PATH, team_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "team_has_cards",
                    "message": "This team has submitted scorecards and "
                               "can't change its roster."},
        )
    await db.remove_team_member(DB_PATH, team_id, discord_id)
    return await _team_json(await db.get_team(DB_PATH, team_id))


@app.delete("/api/tournaments/{tournament_id}/teams/{team_id}")
async def delete_team(tournament_id: int, team_id: int,
                      user: CurrentUser) -> dict:
    t = await _tournament_or_404(tournament_id)
    _require_team_format(t)
    team = await db.get_team(DB_PATH, team_id)
    if team is None or team["tournament_id"] != t["id"]:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "team_not_found"},
        )
    me = user["discord_id"]
    is_admin = await fetch_admin_status(me)
    if team["created_by"] != me and not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "not_team_creator"},
        )
    if await db.team_has_submitted_cards(DB_PATH, team_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "team_has_cards",
                    "message": "This team has submitted scorecards and can't be deleted."},
        )
    await db.delete_team(DB_PATH, team_id)
    return {"deleted": True}


@app.post("/api/tournaments/{tournament_id}/teams/{team_id}/members")
async def add_team_member(tournament_id: int, team_id: int,
                          body: TeamMemberAdd, user: CurrentUser) -> dict:
    """Add a registered player to a team. The team creator or an admin
    may add; the per-format cap applies (mixed: exactly 3, alt-shot: 2,
    best ball / scramble: 4). The team name stays as formed."""
    t = await _tournament_or_404(tournament_id)
    _require_team_format(t)
    team = await db.get_team(DB_PATH, team_id)
    if team is None or team["tournament_id"] != t["id"]:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "team_not_found"},
        )
    me = user["discord_id"]
    is_admin = await fetch_admin_status(me)
    if team["created_by"] != me and not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "not_team_creator"},
        )
    pid = body.player_discord_id.strip()
    if not await db.is_registered(DB_PATH, t["id"], pid):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "player_not_registered",
                    "message": "Only registered players can join a team."},
        )
    members = await db.get_team_members(DB_PATH, team_id)
    if any(m["discord_id"] == pid for m in members):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "already_on_team",
                    "message": "That player is already on this team."},
        )
    cap = (3 if t.get("format") == "mixed"
           else 2 if t.get("format") == "alt_shot" else 4)
    # Placeholders hold slots too — the cap counts the whole roster.
    if await db.team_slot_count(DB_PATH, team_id) >= cap:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "team_full",
                    "message": f"This team is full ({cap})."},
        )
    await db.add_team_member(DB_PATH, team_id, pid)
    return await _team_json(await db.get_team(DB_PATH, team_id))



class GgaRosterChange(BaseModel):
    action: str
    discord_id: str | None = None
    placeholder_name: str | None = None
    new_placeholder_name: str | None = None
    destination_team_id: int | None = None


async def _gga_roster_admin(tournament_id: int, team_id: int, user: dict):
    t = await _tournament_or_404(tournament_id)
    _require_team_format(t)
    if t.get("league") != "gga_teams":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "not_gga_teams",
                    "message": "Season roster management is for GGA Teams."})
    is_admin = await fetch_admin_status(user["discord_id"])
    if is_admin is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify admin status — try again shortly.")
    if not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "admin_only",
                    "message": "Only admins can manage Teams rosters."})
    team = await db.get_team(DB_PATH, team_id)
    if team is None or team["tournament_id"] != t["id"]:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "team_not_found"})
    return t, team


@app.get("/api/tournaments/{tournament_id}/teams/{team_id}/roster-admin")
async def gga_roster_admin(tournament_id: int, team_id: int,
                           user: CurrentUser) -> dict:
    """Everything the admin Manage roster sheet needs: season scope,
    submitted-card warning, every app player, and move destinations."""
    t, team = await _gga_roster_admin(tournament_id, team_id, user)
    try:
        scope = await db.gga_roster_admin_scope(DB_PATH, t["id"], team_id)
    except db.RosterError as e:
        raise HTTPException(status_code=e.status,
                            detail={"code": e.code, "message": e.message})
    shown_team = team
    shown_tournament_id = t["id"]
    if scope.get("representative_team_id"):
        shown_team = await db.get_team(
            DB_PATH, scope["representative_team_id"]) or team
        shown_tournament_id = scope["representative_tournament_id"]
    return {
        "team": await _team_json(shown_team),
        "scope": scope,
        "teams": [await _team_json(x) for x in await db.get_teams(
            DB_PATH, shown_tournament_id)],
        "players": await db.list_players(DB_PATH),
    }


@app.post("/api/tournaments/{tournament_id}/teams/{team_id}/roster-admin")
async def change_gga_roster(tournament_id: int, team_id: int,
                            body: GgaRosterChange,
                            user: CurrentUser) -> dict:
    """Admin roster correction for the remaining GGA Teams season.
    Historical events and submitted scorecards are never
    deleted; there is no invitation or acceptance step."""
    t, team = await _gga_roster_admin(tournament_id, team_id, user)
    try:
        result = await db.admin_gga_roster_change(
            DB_PATH, t["id"], team_id, body.action,
            discord_id=(body.discord_id or "").strip() or None,
            placeholder_name=body.placeholder_name,
            new_placeholder_name=body.new_placeholder_name,
            destination_team_id=body.destination_team_id)
    except db.RosterError as e:
        raise HTTPException(status_code=e.status,
                            detail={"code": e.code, "message": e.message})
    return {"team": await _team_json(await db.get_team(DB_PATH, team_id)),
            "result": result}


# --------------------------------------------------------------------------
# Squabbit placeholders and imported scores (admins only). Automatic
# matching only claims a sole very-close Golf+ username; this surface is
# the review and correction path for everything else.
# --------------------------------------------------------------------------
class SquabbitSourceUpdate(BaseModel):
    url: str
    enabled: bool = True


class PlaceholderCreate(BaseModel):
    name: str


class PlaceholderUpdate(BaseModel):
    display_name: str | None = None
    mapped_golfplus_handle: str | None = None
    inactive: bool | None = None


class PlaceholderPlayerAction(BaseModel):
    discord_id: str


class PlaceholderAlias(BaseModel):
    name: str


class ImportedScoreUpdate(BaseModel):
    to_par: int | None = None
    locked: bool | None = None
    clear: bool = False


async def _squabbit_admin_data(t: dict, user: dict | None = None) -> dict:
    return {
        "tournament_id": t["id"], "league": t["league"],
        # Cayden (2026-12-13): unlinking a placeholder is his option
        # alone. Server-driven from the authenticated Discord ID, the
        # same owner constant as Cayden-only card regen; the app only
        # uses it to hide the button, the undo endpoint enforces it.
        "can_unlink_placeholders": bool(
            user and user["discord_id"] == cards.CARD_REGEN_OWNER_ID),
        "source": await db.get_squabbit_source(DB_PATH, t["id"]),
        "placeholders": await db.list_league_placeholders(
            DB_PATH, t["guild_id"], t["league"]),
        "imported_scores": await db.list_imported_scores(DB_PATH, t["id"]),
        "players": [p for p in await db.list_players(DB_PATH)
                    if (p.get("golfplus_handle") or "").strip()],
    }


async def _placeholder_for_tournament(t: dict, placeholder_id: int) -> dict:
    p = await db.get_league_placeholder(DB_PATH, placeholder_id)
    if not p or str(p["guild_id"]) != str(t["guild_id"]) \
            or p["league"] != t["league"]:
        raise HTTPException(status_code=404, detail={
            "code": "placeholder_not_found", "message": "Placeholder not found."})
    return p


@app.get("/api/tournaments/{tournament_id}/squabbit-admin")
async def squabbit_admin(tournament_id: int, user: AdminUser) -> dict:
    return await _squabbit_admin_data(
        await _tournament_or_404(tournament_id), user)


@app.put("/api/tournaments/{tournament_id}/squabbit-source")
async def put_squabbit_source(tournament_id: int, body: SquabbitSourceUpdate,
                              user: AdminUser) -> dict:
    t = await _tournament_or_404(tournament_id)
    try:
        url = squabbit.validate_squabbit_url(body.url)
    except ValueError as e:
        raise HTTPException(status_code=422, detail={
            "code": "bad_squabbit_url", "message": str(e)})
    await db.set_squabbit_source(DB_PATH, t["id"], url, body.enabled)
    # Attaching a source can change which scores are official —
    # GGAccessible net vs gross; pausing only stops polling — so a
    # completed event's points follow, as with a score correction.
    await _reaward_completed_points(t)
    return await _squabbit_admin_data(t, user)


@app.delete("/api/tournaments/{tournament_id}/squabbit-source")
async def delete_squabbit_source(tournament_id: int, user: AdminUser) -> dict:
    t = await _tournament_or_404(tournament_id)
    await db.remove_squabbit_source(DB_PATH, t["id"])
    # Removing the link stops the sync but keeps imported scores (see
    # db.squabbit_net_official); if none remain the event returns to
    # normal scoring, and a completed event's points follow either way.
    await _reaward_completed_points(t)
    return await _squabbit_admin_data(t, user)


@app.post("/api/tournaments/{tournament_id}/squabbit-refresh")
async def refresh_squabbit(tournament_id: int, user: AdminUser) -> dict:
    t = await _tournament_or_404(tournament_id)
    if await db.get_squabbit_source(DB_PATH, t["id"]) is None:
        raise HTTPException(status_code=404, detail={
            "code": "squabbit_source_not_found",
            "message": "Paste a Squabbit link first."})
    try:
        result = await squabbit.sync_squabbit_source(DB_PATH, t["id"])
    except Exception as e:
        raise HTTPException(status_code=502, detail={
            "code": "squabbit_refresh_failed",
            "message": f"Squabbit refresh failed; last good scores kept. {e}"})
    # A manual refresh can move a completed event's scores (the poll
    # skips completed events); its official points move with them.
    await _reaward_completed_points(t)
    return {**await _squabbit_admin_data(t, user), "refresh": result}


@app.post("/api/tournaments/{tournament_id}/placeholders")
async def create_league_placeholder(tournament_id: int,
                                    body: PlaceholderCreate,
                                    user: AdminUser) -> dict:
    t = await _tournament_or_404(tournament_id)
    if not body.name.strip():
        raise HTTPException(status_code=422, detail={
            "code": "placeholder_name_required", "message": "Enter a name."})
    await db.ensure_league_placeholder(
        DB_PATH, t["guild_id"], t["league"], body.name, t["id"])
    return await _squabbit_admin_data(t, user)


@app.patch("/api/tournaments/{tournament_id}/placeholders/{placeholder_id}")
async def patch_league_placeholder(tournament_id: int, placeholder_id: int,
                                   body: PlaceholderUpdate,
                                   user: AdminUser) -> dict:
    t = await _tournament_or_404(tournament_id)
    await _placeholder_for_tournament(t, placeholder_id)
    await db.update_league_placeholder(
        DB_PATH, placeholder_id, display_name=body.display_name,
        mapped_golfplus_handle=body.mapped_golfplus_handle,
        inactive=body.inactive)
    return await _squabbit_admin_data(t, user)


@app.post("/api/tournaments/{tournament_id}/placeholders/{placeholder_id}/claim")
async def claim_placeholder(tournament_id: int, placeholder_id: int,
                            body: PlaceholderPlayerAction,
                            user: AdminUser) -> dict:
    t = await _tournament_or_404(tournament_id)
    await _placeholder_for_tournament(t, placeholder_id)
    try:
        await db.claim_league_placeholder(
            DB_PATH, placeholder_id, body.discord_id, "admin", 1.0)
    except ValueError as e:
        raise HTTPException(status_code=409, detail={
            "code": str(e), "message": "That placeholder cannot be claimed "
            "by that player."})
    return await _squabbit_admin_data(t, user)


@app.post("/api/tournaments/{tournament_id}/placeholders/{placeholder_id}/undo")
async def undo_placeholder(tournament_id: int, placeholder_id: int,
                           user: CurrentUser) -> dict:
    """Unlink a claimed placeholder — Cayden and only Cayden.

    Cayden, 2026-12-13: "make an option that me and only I can unlink
    a placeholder if needed." Identity is the authenticated Discord
    ID (cards.CARD_REGEN_OWNER_ID, as card regen), never a role or a
    display name: other admins and crew get 403. This one control
    covers league placeholders in every league, Teams included;
    admins' roster control (add/remove/replace/rename/move) and the
    rest of Squabbit admin are untouched.
    """
    if user["discord_id"] != cards.CARD_REGEN_OWNER_ID:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "not_placeholder_unlink_owner",
                    "message": "Only Cayden can unlink a placeholder."},
        )
    t = await _tournament_or_404(tournament_id)
    await _placeholder_for_tournament(t, placeholder_id)
    await db.undo_league_placeholder_claim(
        DB_PATH, placeholder_id, unlinked_by=user["discord_id"])
    return await _squabbit_admin_data(t, user)


@app.post("/api/tournaments/{tournament_id}/placeholders/{placeholder_id}/reject")
async def reject_placeholder(tournament_id: int, placeholder_id: int,
                             body: PlaceholderPlayerAction,
                             user: AdminUser) -> dict:
    t = await _tournament_or_404(tournament_id)
    await _placeholder_for_tournament(t, placeholder_id)
    await db.reject_placeholder_match(
        DB_PATH, placeholder_id, body.discord_id, user["discord_id"])
    return await _squabbit_admin_data(t, user)


@app.post("/api/tournaments/{tournament_id}/placeholders/{placeholder_id}/alias")
async def alias_placeholder(tournament_id: int, placeholder_id: int,
                            body: PlaceholderAlias, user: AdminUser) -> dict:
    t = await _tournament_or_404(tournament_id)
    p = await _placeholder_for_tournament(t, placeholder_id)
    await db.add_placeholder_alias(DB_PATH, p, body.name)
    return await _squabbit_admin_data(t, user)


@app.patch("/api/tournaments/{tournament_id}/imported-scores/{score_id}")
async def patch_imported_score(tournament_id: int, score_id: int,
                               body: ImportedScoreUpdate,
                               user: AdminUser) -> dict:
    t = await _tournament_or_404(tournament_id)
    scores = await db.list_imported_scores(DB_PATH, t["id"])
    if score_id not in {r["id"] for r in scores}:
        raise HTTPException(status_code=404, detail={
            "code": "imported_score_not_found", "message": "Score not found."})
    await db.admin_update_imported_score(
        DB_PATH, score_id, to_par=body.to_par, locked=body.locked,
        clear=body.clear)
    # A correction to a completed event moves its official points too.
    await _reaward_completed_points(t)
    return await _squabbit_admin_data(t, user)


# --------------------------------------------------------------------------
# Alpenglow course-adjusted handicaps (Cayden, 2026-12-13)
#
# Per-tournament admin switch. 'standard' is today's behavior exactly
# (Squabbit net official where a source/imports exist, else gross);
# 'alpenglow_handicap' ranks submitted app gross cards by net score:
# adjusted par for the round's exact setup + the player's Golf+ Pro
# handicap locked for the tournament, scaled 1.5% per stroke the
# setup is over par (scoring_logic.course_handicap_strokes). Squabbit
# stays official until an admin flips a tournament; completed
# tournaments can never be flipped.

def _tournament_has_started(t: dict) -> bool:
    if t["status"] == "in_progress":
        return True
    start = t.get("start_date")
    if not start:
        return True  # legacy dateless event: nothing to wait for
    return str(start)[:10] <= datetime.now(timezone.utc).date().isoformat()


async def _pull_golfplus_handicap(t: dict, pid: str):
    """(handicap, source) or (None, None): fresh Golf+ Pro pull
    first; Golf+ down falls back to the last known handicap (gate
    profile, then card stats)."""
    profile = await db.get_gate_profile(DB_PATH, t["guild_id"], pid)
    if profile and profile.get("golf_user_id"):
        payload = await fetch_golfplus_pro_stats(profile["golf_user_id"])
        value = payload.get("handicap") if isinstance(payload, dict) else None
        if isinstance(value, (int, float)):
            return float(value), "golfplus"
    if profile and profile.get("pro_handicap") is not None:
        return float(profile["pro_handicap"]), "last_known"
    card = await db.get_player_card(DB_PATH, t["guild_id"], pid)
    stats = (card or {}).get("stats") or {}
    if stats.get("pro_handicap") is not None:
        return float(stats["pro_handicap"]), "last_known"
    return None, None


async def _ensure_handicap_locks(t: dict) -> None:
    """Lock missing handicaps for a started handicap event.

    Idempotent (INSERT OR IGNORE): a locked handicap never moves on
    its own, so the minute loop, the switch itself, and lazy reads
    can all call this. Registered players plus anyone holding a card
    are covered in handicap mode, which is also how a mid-tournament
    joiner gets theirs locked; the comparison/shadow view covers
    app-card holders only. Nothing on file leaves the player
    unlocked until an admin enters one.

    League shadow trial (Cayden, 2026-12-16): in a trial season the
    lock is our own league handicap -- seeded once from Golf+ when
    first needed (a pre-trial Golf+/last-known lock on the current
    event becomes the seed, so the number a player is already
    playing off is the number they start from), then moved only by
    verified rounds in that league. Squabbit stays official; this
    only feeds the comparison net unless an admin ever flips the
    tournament itself. Outside a trial, the Dec 13 behavior exactly:
    a fresh Golf+ pull per player per tournament.
    """
    if (t.get("league") != "ggaccessible" or t["status"] == "completed"
            or db.tournament_is_historical(t)
            or not _tournament_has_started(t)):
        return
    handicap_mode = (await db.tournament_scoring_mode(DB_PATH, t["id"])
                     == "alpenglow_handicap")
    trial = await db.tournament_handicap_trial(DB_PATH, t)
    # Comparison view (Cayden, 2026-12-13): while Squabbit stays
    # official, players with a real app gross card still get a locked
    # handicap so our net can sit next to Squabbit's for analysis.
    # Official standings, points, and purse never read it. A trial
    # event locks its card holders even before a Squabbit source is
    # attached, so the seed is pulled when they first play.
    if (not handicap_mode and trial is None
            and not await db.squabbit_net_official(DB_PATH, t)):
        return
    locks = await db.list_tournament_handicaps(DB_PATH, t["id"])
    pids = ({r["discord_id"] for r in await db.get_roster(DB_PATH, t["id"])}
            if handicap_mode else set())
    pids |= {c["player_discord_id"]
             for c in await db.get_scorecards(DB_PATH, t["id"])
             if c.get("player_discord_id")
             and c["status"] in ("pending", "verified")}
    for pid in sorted(pids):
        if trial is not None:
            season_id = trial["season_id"]
            if await db.get_season_handicap_seed(
                    DB_PATH, season_id, pid) is None:
                lock = locks.get(pid)
                if lock and lock["source"] in ("golfplus", "last_known"):
                    handicap, source = lock["handicap"], lock["source"]
                else:
                    handicap, source = await _pull_golfplus_handicap(t, pid)
                if handicap is not None:
                    await db.seed_season_handicap(
                        DB_PATH, season_id, pid, handicap, source)
            if pid in locks:
                continue  # a started event never moves on its own
            current = await db.current_league_handicap(
                DB_PATH, season_id, pid)
            if current is not None:
                await db.lock_tournament_handicap(
                    DB_PATH, t["id"], pid, current["handicap"],
                    "league_season")
        elif pid not in locks:
            handicap, source = await _pull_golfplus_handicap(t, pid)
            if handicap is not None:
                await db.lock_tournament_handicap(
                    DB_PATH, t["id"], pid, handicap, source)


async def _ensure_all_handicap_locks() -> None:
    for t in await db.list_handicap_mode_tournaments(DB_PATH):
        await _ensure_handicap_locks(t)


async def _comparison_nets(t: dict) -> dict:
    """{pid: {to_par, rounds}} our net for app-card players only.

    Analysis only, while Squabbit is official: a player needs a
    submitted gross card, a locked handicap, and an adjusted par for
    that round; no card means no entry (the app shows a dash), never
    a gross estimated back out of Squabbit's net. Completed events
    only show this when locks already exist -- nothing is locked or
    backfilled for history.
    """
    locks = await db.list_tournament_handicaps(DB_PATH, t["id"])
    if not locks:
        return {}
    rounds = await db.list_rounds(DB_PATH, t["id"])
    out = {}
    latest = {}
    for c in await db.get_scorecards(DB_PATH, t["id"]):
        if c.get("player_discord_id") and c["status"] in ("pending", "verified"):
            latest[(c["player_discord_id"], c.get("round_number") or 1)] = c
    for r in rounds:
        adj = (await lr.round_adjusted_par(DB_PATH, t, r))[0]
        pars = _parse_pars(r.get("pars") or t.get("pars"))
        if adj is None or not pars:
            continue
        for (pid, rn), c in latest.items():
            if rn != r["round_number"] or pid not in locks:
                continue
            strokes = sl.course_handicap_strokes(
                locks[pid]["handicap"], sum(pars), adj)
            row = out.setdefault(pid, {"to_par": 0, "rounds": 0,
                                       "handicap": locks[pid]["handicap"]})
            row["to_par"] += c["total"] - strokes - sum(pars)
            row["rounds"] += 1
    return out


async def _handicap_admin_data(t: dict) -> dict:
    locks = await db.list_tournament_handicaps(DB_PATH, t["id"])
    players = {}
    for r in await db.get_roster(DB_PATH, t["id"]):
        players[r["discord_id"]] = r
    for c in await db.get_scorecards(DB_PATH, t["id"]):
        pid = c.get("player_discord_id")
        if pid and pid not in players:
            p = await db.get_player(DB_PATH, pid) or {}
            players[pid] = {"discord_id": pid,
                            "display_name": db.display_name_of(p, pid),
                            "golfplus_handle": p.get("golfplus_handle")}
    trial = await db.tournament_handicap_trial(DB_PATH, t)
    league = {}
    if trial is not None:
        for pid in await db.list_season_handicap_seeds(
                DB_PATH, trial["season_id"]):
            if pid in players:
                league[pid] = await db.current_league_handicap(
                    DB_PATH, trial["season_id"], pid)
    rounds = []
    for r in await db.list_rounds(DB_PATH, t["id"]):
        adj, override = await lr.round_adjusted_par(DB_PATH, t, r)
        pars = _parse_pars(r.get("pars") or t.get("pars"))
        rounds.append({
            "round_number": r["round_number"],
            "course": r.get("course") or t["course"],
            "tee_position": r["tee_position"],
            "pin_position": r["pin_position"],
            "wind_strength": r["wind_strength"],
            "green_speed": t["green_speed"],
            "par": sum(pars) if pars else None,
            "adjusted_par": adj, "adjusted_par_override": override,
        })
    return {
        "tournament_id": t["id"], "league": t["league"],
        "status": t["status"],
        "mode": await db.tournament_scoring_mode(DB_PATH, t["id"]),
        "squabbit_imports": len([
            r for r in await db.list_imported_scores(DB_PATH, t["id"])
            if r["to_par"] is not None]),
        "rounds": rounds,
        # Shadow trial (2026-12-16): None outside a trial season.
        "league_handicap_trial": (
            {"season_id": trial["season_id"],
             "season_name": trial["season"]["name"],
             "counts_from": trial["counts_from"]}
            if trial is not None else None),
        "players": [{
            "discord_id": pid,
            "display_name": p.get("display_name") or pid,
            "golfplus_handle": p.get("golfplus_handle"),
            "handicap": locks[pid]["handicap"] if pid in locks else None,
            "handicap_source": locks[pid]["source"] if pid in locks else None,
            "league_handicap": (league.get(pid) or {}).get("handicap"),
            "league_seed": (league.get(pid) or {}).get("seed"),
            "league_seed_source": (league.get(pid) or {}).get("seed_source"),
            "league_rounds": (league.get(pid) or {}).get("rounds"),
        } for pid, p in sorted(
            players.items(),
            key=lambda kv: (kv[1].get("golfplus_handle")
                            or kv[1].get("display_name") or "").lower())],
    }


class ScoringModeUpdate(BaseModel):
    mode: str


class LockedHandicapUpdate(BaseModel):
    handicap: float


class AdjustedParUpdate(BaseModel):
    round_number: int
    adjusted_par: float | None = None  # None resets to the seeded value


@app.get("/api/tournaments/{tournament_id}/handicap-admin")
async def handicap_admin(tournament_id: int, user: AdminUser) -> dict:
    t = await _tournament_or_404(tournament_id)
    await _ensure_handicap_locks(t)
    return await _handicap_admin_data(t)


@app.put("/api/tournaments/{tournament_id}/scoring-mode")
async def put_scoring_mode(tournament_id: int, body: ScoringModeUpdate,
                           user: AdminUser) -> dict:
    t = await _tournament_or_404(tournament_id)
    if body.mode not in db.SCORING_MODES:
        raise HTTPException(status_code=422, detail={
            "code": "bad_scoring_mode", "message": "Unknown scoring mode."})
    if body.mode == "alpenglow_handicap":
        if t["league"] != "ggaccessible" or t["format"] != "stroke":
            raise HTTPException(status_code=422, detail={
                "code": "handicap_mode_not_available",
                "message": "Alpenglow handicaps are for GGAccessible "
                           "stroke-play tournaments."})
        if t["status"] == "completed" or db.tournament_is_historical(t):
            raise HTTPException(status_code=409, detail={
                "code": "tournament_completed",
                "message": "Past tournaments never change scoring."})
    await db.set_tournament_scoring_mode(DB_PATH, t["id"], body.mode)
    await _ensure_handicap_locks(t)
    return await _handicap_admin_data(t)


@app.put("/api/tournaments/{tournament_id}/handicaps/{player_id}")
async def put_locked_handicap(tournament_id: int, player_id: str,
                              body: LockedHandicapUpdate,
                              user: AdminUser) -> dict:
    t = await _tournament_or_404(tournament_id)
    if not -20 <= body.handicap <= 54:
        raise HTTPException(status_code=422, detail={
            "code": "bad_handicap",
            "message": "Handicap looks out of range (plus handicaps "
                       "are negative, e.g. +6 is -6)."})
    await db.set_tournament_handicap(
        DB_PATH, t["id"], player_id, body.handicap, "admin")
    await _reaward_completed_points(t)
    return await _handicap_admin_data(t)


@app.put("/api/tournaments/{tournament_id}/handicap-seeds/{player_id}")
async def put_handicap_seed(tournament_id: int, player_id: str,
                            body: LockedHandicapUpdate,
                            user: AdminUser) -> dict:
    """Correct a player's season starting handicap (shadow trial).
    Future locks derive from the corrected seed; an event already
    locked keeps its lock until an admin edits that lock itself, so
    a seed fix can never silently rewrite a started tournament."""
    t = await _tournament_or_404(tournament_id)
    if not -20 <= body.handicap <= 54:
        raise HTTPException(status_code=422, detail={
            "code": "bad_handicap",
            "message": "Handicap looks out of range (plus handicaps "
                       "are negative, e.g. +6 is -6)."})
    trial = await db.tournament_handicap_trial(DB_PATH, t)
    if trial is None:
        raise HTTPException(status_code=409, detail={
            "code": "no_handicap_trial",
            "message": "This tournament is not in a league handicap "
                       "trial season."})
    await db.set_season_handicap_seed(
        DB_PATH, trial["season_id"], player_id, body.handicap)
    return await _handicap_admin_data(t)


@app.put("/api/tournaments/{tournament_id}/adjusted-par")
async def put_adjusted_par(tournament_id: int, body: AdjustedParUpdate,
                           user: AdminUser) -> dict:
    t = await _tournament_or_404(tournament_id)
    rounds = {r["round_number"]: r
              for r in await db.list_rounds(DB_PATH, t["id"])}
    r = rounds.get(body.round_number)
    if r is None:
        raise HTTPException(status_code=404, detail={
            "code": "round_not_found", "message": "Round not found."})
    setup = (r.get("course") or t["course"], r["tee_position"],
             r["pin_position"], r["wind_strength"], t["green_speed"])
    if body.adjusted_par is None:
        await db.clear_adjusted_par_override(DB_PATH, *setup)
    else:
        if not 40 <= body.adjusted_par <= 110:
            raise HTTPException(status_code=422, detail={
                "code": "bad_adjusted_par",
                "message": "Adjusted par looks out of range."})
        await db.set_adjusted_par_override(
            DB_PATH, *setup, body.adjusted_par)
    await _reaward_completed_points(t)
    return await _handicap_admin_data(t)


@app.get("/api/tournaments/{tournament_id}/players")
async def tournament_players(tournament_id: int, user: CurrentUser) -> dict:
    """Read-only players list: every account with a Golf+ username, flagged
    registered or not for this tournament. Registered first, then A-Z."""
    t = await _tournament_or_404(tournament_id)
    rows = await db.get_tournament_players(DB_PATH, t["id"])
    players = [
        {
            "discord_id": r["discord_id"],
            "display_name": r["display_name"],
            "golfplus_handle": r["golfplus_handle"],
            "registered": bool(r["registered"]),
            "registered_at": r.get("registered_at"),
            "placeholder_id": None, "is_placeholder": False,
        }
        for r in rows
    ]
    players += [{
        "discord_id": None, "display_name": p["display_name"],
        "golfplus_handle": p["display_name"], "registered": True,
        "registered_at": None, "placeholder_id": p["id"],
        "is_placeholder": True,
    } for p in await db.list_tournament_placeholders(DB_PATH, t["id"])]
    players.sort(key=lambda r: (not r["registered"],
                                r["golfplus_handle"].lower()))
    return {"tournament_id": t["id"], "players": players}


# --------------------------------------------------------------------------
# GGA Teams waitlist (Cayden 2026-12-10): players who want a team but
# aren't on one yet. Joining is open to any authenticated player who
# isn't already on a GGA team; the list itself is crew/admin-only.
# --------------------------------------------------------------------------
@app.post("/api/teams/waitlist")
async def join_teams_waitlist(user: CurrentUser) -> dict:
    me = user["discord_id"]
    if await db.is_on_any_gga_team(DB_PATH, me):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "already_on_team",
                    "message": "You're already on a GGA Teams roster."},
        )
    if await db.is_on_teams_waitlist(DB_PATH, GUILD_ID, me):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "already_waitlisted",
                    "message": "You're already on the Join Teams waitlist."},
        )
    p = await db.get_player(DB_PATH, me)
    handle = p.get("golfplus_handle") if p else None
    await db.add_to_teams_waitlist(DB_PATH, GUILD_ID, me, handle)
    entries = await db.get_teams_waitlist(DB_PATH, GUILD_ID)
    entry = next((e for e in entries if e["discord_id"] == me), None)
    return {
        "discord_id": me,
        "golfplus_handle": entry["golfplus_handle"] if entry else handle,
        "created_at": entry["created_at"] if entry else None,
    }


@app.get("/api/teams/waitlist")
async def list_teams_waitlist(user: CurrentUser) -> dict:
    is_admin = await fetch_admin_status(user["discord_id"])
    is_crew = await fetch_crew_status(user["discord_id"])
    if is_admin or is_crew:
        pass
    elif is_admin is None or is_crew is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify crew/admin status — try again shortly.",
        )
    else:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "not_crew",
                    "message": "Only crew or admins can see the waitlist."},
        )
    entries = await db.get_teams_waitlist(DB_PATH, GUILD_ID)
    return {
        "entries": [
            {
                "discord_id": e["discord_id"],
                "display_name": e["display_name"],
                "golfplus_handle": e["golfplus_handle"],
                "created_at": e["created_at"],
            }
            for e in entries
        ],
    }


@app.delete("/api/teams/waitlist/me")
async def leave_teams_waitlist(user: CurrentUser) -> dict:
    removed = await db.remove_from_teams_waitlist(
        DB_PATH, GUILD_ID, user["discord_id"])
    return {"removed": removed}


@app.delete("/api/teams/waitlist/{discord_id}")
async def remove_from_teams_waitlist(discord_id: str,
                                     user: CurrentUser) -> dict:
    is_admin = await fetch_admin_status(user["discord_id"])
    if is_admin is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify admin status — try again shortly.",
        )
    if not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "admin_only",
                    "message": "Only admins can remove waitlist entries."},
        )
    removed = await db.remove_from_teams_waitlist(
        DB_PATH, GUILD_ID, discord_id)
    return {"removed": removed}


# --------------------------------------------------------------------------
# Tee times
# --------------------------------------------------------------------------
async def _resolve_team_rep(team: dict, user: dict, is_admin: bool) -> str:
    """Who reps `team` when it goes on a tee time (Cayden 2026-10-12).

    Only the team's creator reps it — for admin-created teams that's
    Player 1. An admin putting someone else's team on a sheet doesn't
    rep it themselves; the creator does. Raises 403 not_team_rep for a
    member who didn't create the team, 403 not_on_team for anyone else.
    """
    caller = user["discord_id"]
    if caller == team["created_by"] or is_admin:
        return team["created_by"]
    members = await db.get_team_members(DB_PATH, team["id"])
    if any(m["discord_id"] == caller for m in members):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "not_team_rep",
                    "message": "Only the team's creator can put it on a tee "
                               "time — ask them or an admin."},
        )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": "not_on_team",
                "message": "You're not on that team."},
    )


@app.get("/api/tournaments/{tournament_id}/tee-times")
async def list_tee_times(tournament_id: int, user: CurrentUser) -> list[dict]:
    t = await _tournament_or_404(tournament_id)
    rows = await db.list_tee_times(DB_PATH, t["id"])
    by_rn = {r["round_number"]: r
             for r in await db.list_rounds(DB_PATH, t["id"])}
    out = []
    for tt in rows:
        # Archived tee times live in the admin-only Archive, not here.
        if tt.get("archived_at"):
            continue
        players = await db.get_tee_time_players(DB_PATH, tt["id"])
        witnesses = await db.get_tee_time_witnesses(DB_PATH, tt["id"])
        course, pars_csv = _round_effective(
            t, by_rn.get(tt.get("round_number") or 1))
        out.append(_tee_time_json(tt, players, witnesses,
                                  course=course, pars_csv=pars_csv))
    return out


@app.post("/api/tournaments/{tournament_id}/tee-times")
async def create_tee_time(
    tournament_id: int, body: TeeTimeCreate, user: CurrentUser
) -> dict:
    t = await _tournament_or_404(tournament_id)
    # Unset timezone defaults to Eastern (Cayden 2026-10-12).
    tz_name = await db.get_timezone_or_default(DB_PATH, user["discord_id"])
    try:
        starts = parse_in_tz(body.date, body.time, tz_name)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e)
        )
    round_row = await db.get_round(DB_PATH, t["id"], body.round_number)
    if round_row is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Round {body.round_number} doesn't exist in this tournament.",
        )
    is_team_format = t.get("format") in TEAM_FORMATS
    # GGA Teams (Cayden 2026-12-10): the tee-time rules branch on the
    # ROUND's format, not the tournament's Mixed format — a scramble
    # round is a shared team sheet, a strokeplay round is an individual
    # card. A gga_teams round without an explicit format falls through
    # to the existing Mixed team flow below.
    is_gga = t.get("league") == "gga_teams"
    gga_round_format = await db.gga_teams_round_format(
        DB_PATH, t["id"], body.round_number) if is_gga else None
    gga_scramble = is_gga and gga_round_format == "scramble"
    gga_singles = is_gga and gga_round_format == "strokeplay"
    rep_id = user["discord_id"]
    my_team = None
    is_admin: bool | None = None
    admin_known = False
    if gga_scramble:
        # Scramble round: team flow, but ANY real member of the team
        # may put it on a sheet (not just the creator, unlike
        # alt-shot). An admin who isn't a member books it under the
        # team's creator.
        if body.team_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "team_required",
                        "message": "Pick which team you're repping on this tee time."},
            )
        team = await db.get_team(DB_PATH, body.team_id)
        if team is None or team["tournament_id"] != t["id"]:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "team_not_found"},
            )
        my_team = await db.get_player_team(DB_PATH, t["id"],
                                           user["discord_id"])
        if my_team is None or my_team["id"] != body.team_id:
            is_admin = await fetch_admin_status(user["discord_id"])
            admin_known = True
            if is_admin is None:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Could not verify admin status — try again shortly.",
                )
            if is_admin:
                rep_id = await _resolve_team_rep(team, user, True)
            else:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"code": "not_team_member",
                            "message": "Only a player on this team can "
                                       "create its tee time."},
                )
        n = await db.count_player_round_tee_times(
            DB_PATH, t["id"], rep_id, body.round_number)
        if n >= 3:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "round_cap",
                        "message": "The team's rep is already repping 3 teams this round — that's the max."},
            )
        # One sheet per team per round.
        other_tt = await db.find_team_round_tee_time(
            DB_PATH, t["id"], body.team_id, body.round_number)
        if other_tt is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "team_round_conflict",
                        "message": (
                            f"{team['name']} is already on "
                            f"{other_tt['label']} for Round {body.round_number} — "
                            "one tee time per team per round."
                        )},
            )
    elif gga_singles:
        # Strokeplay round: INDIVIDUAL flow — body.team_id is ignored.
        # The caller must be a real member of some team in this
        # tournament; the play-in-order gate below checks their team's
        # previous-round shared card.
        my_team = await db.get_player_team(DB_PATH, t["id"],
                                           user["discord_id"])
        if my_team is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "not_team_member",
                        "message": "Only a player on a team in this "
                                   "tournament can create a tee time."},
            )
        conflict = await db.tee_time_for_round(
            DB_PATH, t["id"], body.round_number, user["discord_id"]
        )
        if conflict is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "round_conflict",
                    "message": (
                        f"You're already in {conflict['label']} for "
                        f"Round {body.round_number} — leave it first to create "
                        "a different one."
                    ),
                },
            )
    elif is_team_format:
        # Alt-shot: one rep per team per sheet, up to 2 teams per tee time,
        # and a player may rep up to 3 different teams in one round.
        if body.team_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "team_required",
                        "message": "Pick which team you're repping on this tee time."},
            )
        team = await db.get_team(DB_PATH, body.team_id)
        if team is None or team["tournament_id"] != t["id"]:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "team_not_found"},
            )
        # Only the team's creator reps it (Cayden 2026-10-12). An admin
        # creating a tee time for a team doesn't rep it — the creator
        # does, and the 3-team cap applies to the creator.
        rep_id = user["discord_id"]
        if rep_id != team["created_by"]:
            early_admin = await fetch_admin_status(rep_id)
            if early_admin is None:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Could not verify admin status — try again shortly.",
                )
            rep_id = await _resolve_team_rep(team, user, early_admin)
        n = await db.count_player_round_tee_times(
            DB_PATH, t["id"], rep_id, body.round_number)
        if n >= 3:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "round_cap",
                        "message": "The team's rep is already repping 3 teams this round — that's the max."},
            )
        # One sheet per team per round.
        other_tt = await db.find_team_round_tee_time(
            DB_PATH, t["id"], body.team_id, body.round_number)
        if other_tt is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "team_round_conflict",
                        "message": (
                            f"{team['name']} is already on "
                            f"{other_tt['label']} for Round {body.round_number} — "
                            "one tee time per team per round."
                        )},
            )
    else:
        # One tee time per player per round — no exceptions.
        conflict = await db.tee_time_for_round(
            DB_PATH, t["id"], body.round_number, user["discord_id"]
        )
        if conflict is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "round_conflict",
                    "message": (
                        f"You're already in {conflict['label']} for "
                        f"Round {body.round_number} — leave it first to create "
                        "a different one."
                    ),
                },
            )
    # Play-in-order: non-admins need a submitted card for the previous
    # round before creating a later-round tee time. Team formats check the
    # team's shared card. Admins bypass this — they can set up tee times
    # and add players freely.
    if not admin_known:
        is_admin = await fetch_admin_status(user["discord_id"])
    if is_admin is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify admin status — try again shortly.",
        )
    if not is_admin:
        if gga_scramble:
            if body.round_number > 1 and not await db.has_completed_round_team_card(
                DB_PATH, t["id"], body.team_id, body.round_number - 1
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "code": "previous_round_incomplete",
                        "message": (
                            f"Your team hasn't submitted Round {body.round_number - 1} yet — "
                            "tournament rounds are played in order."
                        ),
                    },
                )
        elif gga_singles:
            if body.round_number > 1 and not await db.has_completed_round_team_card(
                DB_PATH, t["id"], my_team["id"], body.round_number - 1
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "code": "previous_round_incomplete",
                        "message": (
                            f"Your team hasn't submitted Round {body.round_number - 1} yet — "
                            "tournament rounds are played in order."
                        ),
                    },
                )
        elif is_team_format:
            if body.round_number > 1 and not await db.has_completed_round_team_card(
                DB_PATH, t["id"], body.team_id, body.round_number - 1
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "code": "previous_round_incomplete",
                        "message": (
                            f"Your team hasn't submitted Round {body.round_number - 1} yet — "
                            "tournament rounds are played in order."
                        ),
                    },
                )
        else:
            await _require_previous_round_played(
                t["id"], user["discord_id"], body.round_number)
    # GGA singles rounds are individual cards (no team join); every
    # other team flow joins the rep onto the sheet for the team.
    team_join = is_team_format and not gga_singles
    tt_id = await db.create_tee_time(
        DB_PATH,
        t["id"],
        body.label,
        starts.isoformat(),
        (1 if gga_scramble else 4 if gga_singles
         else 2 if team_join else body.max_players),
        user["discord_id"],
        None,  # channel_id: bot-only field
        round_number=body.round_number,
    )
    # The tee time's creator auto-joins their own tee time, like the bot.
    # Team formats: the team's rep (its creator) takes the sheet slot —
    # when an admin set the tee time up, that's not the admin.
    if team_join:
        join_result = await db.join_tee_time_as_team(
            DB_PATH, tt_id, rep_id, body.team_id)
        if join_result != "ok":  # pragma: no cover - pre-checked above
            await db.delete_tee_time(DB_PATH, tt_id)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": join_result},
            )
    else:
        await db.join_tee_time(DB_PATH, tt_id, user["discord_id"])
    tt = await db.get_tee_time(DB_PATH, tt_id)
    players = await db.get_tee_time_players(DB_PATH, tt_id)
    witnesses = await db.get_tee_time_witnesses(DB_PATH, tt_id)
    course, pars_csv = await _course_pars_for_round(
        t, tt.get("round_number") or 1)
    return {**_tee_time_json(tt, players, witnesses,
                             course=course, pars_csv=pars_csv),
            "joined": True}


class TeeTimeJoin(BaseModel):
    # Alt-shot: the tournament team the joiner is repping.
    team_id: int | None = None


@app.post("/api/tee-times/{tee_time_id}/join")
async def join_tee_time(tee_time_id: int, user: CurrentUser,
                        body: TeeTimeJoin | None = None) -> dict:
    tt, t = await _tee_time_or_404(tee_time_id)
    # GGA Teams (Cayden 2026-12-11): scramble is exactly one 3-player
    # team and nobody joins a separate team's sheet; strokeplay is
    # always open to four individual players, and any rostered Teams
    # League member may join regardless of team.
    gga_format = await db.gga_teams_round_format(
        DB_PATH, t["id"], tt.get("round_number") or 1)
    gga_singles = gga_format == "strokeplay"
    my_team = None
    if gga_format == "scramble":
        players = await db.get_tee_time_players(DB_PATH, tt["id"])
        if any(p["discord_id"] == user["discord_id"] for p in players):
            return {"joined": True, "already": True}
        if players:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "one_team_only",
                        "message": "A Teams scramble tee time holds one "
                                   "3-player team only."},
            )
    elif gga_singles:
        my_team = await db.get_player_team(
            DB_PATH, t["id"], user["discord_id"])
        if my_team is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "not_team_member",
                        "message": "Only a player on a Teams League roster "
                                   "can join this tee time."},
            )
    team_id = None if gga_singles else (body.team_id if body else None)
    is_team_format = (gga_format == "scramble"
                      or (not gga_singles
                          and t.get("format") in TEAM_FORMATS))
    if is_team_format:
        if team_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "team_required",
                        "message": "Pick which team you're repping on this tee time."},
            )
        team = await db.get_team(DB_PATH, team_id)
        if team is None or team["tournament_id"] != t["id"]:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "team_not_found"},
            )
    else:
        conflict = await db.tee_time_for_round(
            DB_PATH, t["id"], tt.get("round_number") or 1, user["discord_id"],
            exclude_tee_time_id=tt["id"],
        )
        if conflict is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "round_conflict",
                    "message": (
                        f"You're already in {conflict['label']} for "
                        f"Round {conflict.get('round_number') or 1} — leave it "
                        "first to join this one."
                    ),
                },
            )
    # Play-in-order: non-admins need a submitted card for the previous
    # round (the team's shared card for team formats).
    # Admins bypass (they can place players freely).
    is_admin = await fetch_admin_status(user["discord_id"])
    if is_admin is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify admin status — try again shortly.",
        )
    # Team formats: only the team's creator reps it (Cayden 2026-10-12).
    # An admin adding a team puts the creator on the sheet, not
    # themselves — unless the creator is already here repping another
    # team (one row per player per sheet).
    rep_id = user["discord_id"]
    if is_team_format:
        rep_id = await _resolve_team_rep(team, user, is_admin)
        if rep_id != user["discord_id"]:
            sheet = await db.get_tee_time_players(DB_PATH, tt["id"])
            for p in sheet:
                if p["discord_id"] == rep_id and p.get("team_id") != team_id:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail={"code": "rep_on_sheet",
                                "message": "The team's creator is already on "
                                           "this tee time repping another team."},
                    )
    if not is_admin:
        rnd = tt.get("round_number") or 1
        if is_team_format:
            if rnd > 1 and not await db.has_completed_round_team_card(
                DB_PATH, t["id"], team_id, rnd - 1
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "code": "previous_round_incomplete",
                        "message": (
                            f"Your team hasn't submitted Round {rnd - 1} yet — "
                            "tournament rounds are played in order."
                        ),
                    },
                )
        elif gga_singles:
            if rnd > 1 and not await db.has_completed_round_team_card(
                DB_PATH, t["id"], my_team["id"], rnd - 1
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "code": "previous_round_incomplete",
                        "message": (
                            f"Your team hasn't submitted Round {rnd - 1} yet — "
                            "tournament rounds are played in order."
                        ),
                    },
                )
        else:
            await _require_previous_round_played(t["id"], user["discord_id"], rnd)
    if is_team_format:
        result = await db.join_tee_time_as_team(DB_PATH, tt["id"],
                                               rep_id, team_id)
    else:
        result = await db.join_tee_time(DB_PATH, tt["id"], user["discord_id"])
    if result == "missing":  # pragma: no cover - checked above
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Tee time not found"
        )
    if result == "full":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "tee_time_full"},
        )
    if result in ("team_only", "individual_round"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "one_team_only" if result == "team_only" else result},
        )
    if result == "not_team_member":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "not_team_member"},
        )
    if result == "not_on_team":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "not_on_team",
                    "message": "You're not on that team."},
        )
    if result == "team_taken":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "team_taken",
                    "message": "That team is already repped on this tee time."},
        )
    if result == "round_cap":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "round_cap",
                    "message": "The team's rep is already repping 3 teams this round — that's the max."},
        )
    if result == "round_conflict":  # pragma: no cover - pre-checked above
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "round_conflict"},
        )
    if result == "team_round_conflict":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "team_round_conflict",
                    "message": "That team is already on a tee time for this round."},
        )
    if result == "started":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "round_started",
                "message": "This round has already started — no new players may join.",
            },
        )
    return {"joined": True, "already": result == "already"}


@app.post("/api/tee-times/{tee_time_id}/start")
async def start_tee_time(tee_time_id: int, user: CurrentUser) -> dict:
    """Press Start Round on a tournament tee time.

    Only the tee time creator (or an admin) may start it. Non-admins can
    only start from 5 minutes before the scheduled tee time; admins may
    start any round at any time. Starting locks joining and unlocks
    scorecard entry. The press time is recorded for the archive.
    """
    tt, t = await _tee_time_or_404(tee_time_id)
    # Admins may start any round at any time without being in the tee time.
    is_admin = await fetch_admin_status(user["discord_id"])
    if is_admin is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify admin status — try again shortly.",
        )
    if not is_admin:
        if str(tt.get("created_by")) != str(user["discord_id"]):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "not_creator",
                    "message": "Only the tee time creator (or an admin) "
                               "can start the round.",
                },
            )
        unix = sl.tee_time_unix(tt.get("starts_at") or "")
        if unix is not None:
            unlock_at = datetime.fromtimestamp(
                unix, tz=timezone.utc) - _dt.timedelta(minutes=5)
            if datetime.now(timezone.utc) < unlock_at:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "code": "too_early",
                        "message": "Start Round unlocks 5 minutes before "
                                   "the tee time.",
                    },
                )
    # Witness gate (Cayden 2026-10-17): a solo tee time created under
    # the witness rule cannot start until a witness has joined it. No
    # exceptions — an admin who wants to start it can join as witness
    # or add one first. Grandfathered tee times (witness_rule = 0)
    # never see this gate. Solo-role exemption (Cayden 2026-10-18):
    # a participant holding the Solo role needs no witness at all.
    if tt.get("witness_rule"):
        player_count = await db.tee_time_player_count(DB_PATH, tee_time_id)
        if player_count < 2 and not await db.tee_time_teammates_cover(
                DB_PATH, tt):
            witnesses = await db.get_tee_time_witnesses(
                DB_PATH, tee_time_id)
            if not witnesses and not await _tee_time_solo_exempt(
                    tee_time_id):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={
                        "code": "witness_required",
                        "message": "This is a solo tee time — a witness "
                                   "must join before the round can "
                                   "start. Anyone who isn't playing can "
                                   "tap Join as Witness on the tee time.",
                    },
                )
    result = await db.start_tournament_tee_time(
        DB_PATH, tee_time_id, user["discord_id"], is_admin=is_admin)
    if result == "missing":  # pragma: no cover - checked above
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Tee time not found"
        )
    if result == "already_started":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "already_started",
                    "message": "This round has already started."},
        )
    if result == "not_creator":  # pragma: no cover - checked above
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "not_creator",
                "message": "Only the tee time creator (or an admin) "
                           "can start the round.",
            },
        )
    tt = await db.get_tee_time(DB_PATH, tee_time_id)
    return {"started": True, "started_at": tt.get("started_at")}


@app.post("/api/tee-times/{tee_time_id}/leave")
async def leave_tee_time(tee_time_id: int, user: CurrentUser) -> dict:
    tt, _ = await _tee_time_or_404(tee_time_id)
    await db.leave_tee_time(DB_PATH, tt["id"], user["discord_id"])
    return {"left": True}


# ---------------------------------------------------------------------------
# Witnesses (Cayden 2026-10-17): solo tournament rounds need a witness.
# A witness joins THEMSELVES (Join as Witness) or is added by an admin —
# the tee time creator can never assign one. The witness co-submits the
# solo player's scorecard when the round is done. Viewer (Cayden
# 2026-10-27) is a crew/admin-added stand-in who cannot log in or
# co-submit; a Viewer-witnessed submit goes straight to crew verify.
# ---------------------------------------------------------------------------
async def _require_witness_admin(user: CurrentUser) -> None:
    """Manual form of AdminUser for the witness endpoints, whose Viewer
    path uses a different gate."""
    ok = await fetch_admin_status(user["discord_id"])
    if ok is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify admin status — try again shortly.",
        )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin only: requires the Admin role.",
        )


async def _require_viewer_manager(user: CurrentUser) -> None:
    """Crew/admin gate for adding or removing the Viewer stand-in."""
    is_admin = await fetch_admin_status(user["discord_id"])
    is_crew = await fetch_crew_status(user["discord_id"])
    if is_admin or is_crew:
        return
    if is_admin is None or is_crew is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify crew/admin status — try again shortly.",
        )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Crew/admin only: Viewer can only be added or removed "
               "by crew or an admin.",
    )


@app.post("/api/tee-times/{tee_time_id}/witness")
async def join_as_witness(tee_time_id: int, user: CurrentUser) -> dict:
    tt, _ = await _tee_time_or_404(tee_time_id)
    if not tt.get("witness_rule"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "witness_not_required",
                "message": "This tee time doesn't use witnesses.",
            },
        )
    result = await db.add_tee_time_witness(
        DB_PATH, tt["id"], user["discord_id"],
        added_by=user["discord_id"])
    if result == "is_player":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "is_player",
                "message": "You're playing in this tee time — you can't "
                           "also be its witness.",
            },
        )
    return {"witness": True, "already": result == "already"}


@app.delete("/api/tee-times/{tee_time_id}/witness")
async def leave_as_witness(tee_time_id: int, user: CurrentUser) -> dict:
    tt, _ = await _tee_time_or_404(tee_time_id)
    await db.remove_tee_time_witness(DB_PATH, tt["id"], user["discord_id"])
    return {"witness": False}


@app.post("/api/tee-times/{tee_time_id}/witnesses/{player_id}")
async def admin_add_witness(tee_time_id: int, player_id: str,
                            user: CurrentUser) -> dict:
    """Admin adds a witness to a tee time (the only way to put someone
    ELSE in as witness — the creator can't, and neither can the player).

    The reserved Viewer ID is the stand-in exception: crew or an admin
    may add him to a solo witness-rule tee time, and no player row or
    login exists for him."""
    tt, _ = await _tee_time_or_404(tee_time_id)
    if player_id == db.VIEWER_WITNESS_ID:
        await _require_viewer_manager(user)
        if not tt.get("witness_rule"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "witness_not_required",
                    "message": "This tee time doesn't use witnesses.",
                },
            )
        player_count = await db.tee_time_player_count(DB_PATH, tt["id"])
        if player_count >= 2 or await db.tee_time_teammates_cover(
                DB_PATH, tt):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "viewer_solo_only",
                    "message": "Viewer is only for solo tee times — "
                               "this tee time is already covered.",
                },
            )
    else:
        await _require_witness_admin(user)
        if await db.get_player(DB_PATH, player_id) is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Player not found",
            )
    result = await db.add_tee_time_witness(
        DB_PATH, tt["id"], player_id, added_by=user["discord_id"])
    if result == "is_player":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "is_player",
                "message": "That player is playing in this tee time — "
                           "they can't also be its witness.",
            },
        )
    return {"witness": True, "already": result == "already"}


@app.delete("/api/tee-times/{tee_time_id}/witnesses/{player_id}")
async def admin_remove_witness(tee_time_id: int, player_id: str,
                               user: CurrentUser) -> dict:
    tt, _ = await _tee_time_or_404(tee_time_id)
    if player_id == db.VIEWER_WITNESS_ID:
        await _require_viewer_manager(user)
    else:
        await _require_witness_admin(user)
    removed = await db.remove_tee_time_witness(
        DB_PATH, tt["id"], player_id)
    return {"witness": False, "removed": removed}


# ---------------------------------------------------------------------------
# Solo-role witness exemption (Cayden 2026-10-18, replacing the same-day
# witness-input path at his direction): a player holding the Discord
# "Solo" role needs NO witness at all — none to start the round and no
# co-submit afterwards; their card goes to the normal crew-verify pile
# like any group card. For an alt-shot team, any member holding the
# role covers the team. An unknown role check (Discord unreachable)
# counts as NOT exempt — the witness rule applies; the safe default.
# ---------------------------------------------------------------------------
async def _tee_time_solo_exempt(tee_time_id: int) -> bool:
    participants = await db.tee_time_participant_ids(DB_PATH, tee_time_id)
    for pid in participants:
        if await fetch_solo_status(pid) is True:
            return True
    return False


async def _tee_time_has_viewer_witness(tee_time_id: int) -> bool:
    """Viewer stand-in attached? He satisfies the witness requirement
    but cannot co-submit, so his rounds skip the awaiting-witness park."""
    witnesses = await db.get_tee_time_witnesses(DB_PATH, tee_time_id)
    return any(str(w["discord_id"]) == db.VIEWER_WITNESS_ID
               for w in witnesses)


@app.post("/api/scorecards/{card_id}/witness-submit")
async def witness_submit_scorecard(card_id: int,
                                   user: CurrentUser) -> dict:
    """The witness co-submits a solo scorecard that is waiting on them.

    Only a witness who joined the card's tee time can do this. The card
    keeps its pending status and enters the normal verify flow; the
    co-submit (who + when) is recorded on the card next to the player's
    own submission timestamp.
    """
    card = await db.get_scorecard(DB_PATH, card_id)
    if card is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scorecard not found",
        )
    if not card.get("awaiting_witness"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "not_awaiting_witness",
                "message": "This scorecard isn't waiting for a witness.",
            },
        )
    tee_time_id = card.get("tee_time_id")
    witnesses = (
        await db.get_tee_time_witnesses(DB_PATH, tee_time_id)
        if tee_time_id is not None else []
    )
    if not any(str(w["discord_id"]) == str(user["discord_id"])
               for w in witnesses):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "not_witness",
                "message": "Only a witness on this tee time can "
                           "co-submit its scorecard.",
            },
        )
    result = await db.witness_co_submit_scorecard(
        DB_PATH, card_id, user["discord_id"])
    if result != "ok":  # pragma: no cover - state checked above
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": result},
        )
    card = await db.get_scorecard(DB_PATH, card_id)
    t = await db.get_tournament(DB_PATH, card["tournament_id"])
    pars_csv = (await _pars_for_round(t, card.get("round_number") or 1)
                if t else None)
    return {"card": _card_json(card, pars_csv)}


async def _can_manage_tee_time(tt: dict, user: CurrentUser) -> bool:
    """Only the tee time creator or crew may edit/delete it."""
    if tt["created_by"] == user["discord_id"]:
        return True
    return bool(await fetch_crew_status(user["discord_id"]))


@app.patch("/api/tee-times/{tee_time_id}")
async def update_tee_time(
    tee_time_id: int, body: TeeTimeUpdate, user: CurrentUser
) -> dict:
    tt, t = await _tee_time_or_404(tee_time_id)
    if not await _can_manage_tee_time(tt, user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the tee time creator or crew can edit it.",
        )
    if body.round_number is not None and not await db.get_round(
        DB_PATH, t["id"], body.round_number
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Round {body.round_number} doesn't exist in this tournament.",
        )
    starts_at = None
    if body.date is not None or body.time is not None:
        # Unset timezone defaults to Eastern (Cayden 2026-10-12).
        tz_name = await db.get_timezone_or_default(
            DB_PATH, user["discord_id"])
        try:
            viewer_tz = ZoneInfo(tz_name)
        except ZoneInfoNotFoundError:
            viewer_tz = ZoneInfo(db.DEFAULT_TIMEZONE)
        cur = datetime.fromisoformat(tt["starts_at"]).astimezone(viewer_tz)
        try:
            starts = parse_in_tz(
                body.date or cur.strftime("%Y-%m-%d"),
                body.time or cur.strftime("%H:%M"),
                tz_name,
            )
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e)
            )
        starts_at = starts.isoformat()
    try:
        changed = await db.update_tee_time(
            DB_PATH, tt["id"], label=body.label, starts_at=starts_at,
            round_number=body.round_number,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "tee_time_capacity", "message": str(e)},
        )
    if not changed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tee time not found",
        )
    tt = await db.get_tee_time(DB_PATH, tt["id"])
    players = await db.get_tee_time_players(DB_PATH, tt["id"])
    witnesses = await db.get_tee_time_witnesses(DB_PATH, tt["id"])
    course, pars_csv = await _course_pars_for_round(
        t, tt.get("round_number") or 1)
    return _tee_time_json(tt, players, witnesses,
                          course=course, pars_csv=pars_csv)


@app.delete("/api/tee-times/{tee_time_id}")
async def delete_tee_time(tee_time_id: int, user: CurrentUser) -> dict:
    tt, _ = await _tee_time_or_404(tee_time_id)
    if not await _can_manage_tee_time(tt, user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the tee time creator or crew can delete it.",
        )
    n_cards = await db.count_tee_time_scorecards(DB_PATH, tt["id"])
    if n_cards:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "tee_time_has_scores",
                "message": f"This tee time has {n_cards} submitted scorecard(s) — delete those scores first.",
            },
        )
    await db.delete_tee_time(DB_PATH, tt["id"])
    return {"deleted": True}


@app.patch("/api/tournaments/{tournament_id}")
async def edit_tournament(
    tournament_id: int, patch: TournamentUpdate, user: CrewUser
) -> dict:
    t = await _tournament_or_404(tournament_id)
    # A 9-hole-only course can't be moved onto an 18-hole tournament.
    if patch.course is not None:
        _reject_nine_hole_only(patch.course, t["holes"])
    new_start = patch.start_date or t.get("start_date")
    new_end = patch.end_date or t.get("end_date")
    try:
        sl.validate_date_range(new_start, new_end)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    # League change (Cayden 2026-12-01): a tournament only counts toward
    # its own league's seasons, so moving leagues unlinks it from any
    # season in another league first (its points there are removed, the
    # same consequence as moving it between seasons). The seasons it
    # still counts toward show in the response.
    if patch.league is not None and patch.league != t.get("league"):
        linked = await db.get_seasons_for_tournament(
            DB_PATH, t["id"], status=None)
        for s in linked:
            if s.get("league") != patch.league:
                await db.delete_season_points(DB_PATH, s["id"], t["id"])
                await db.remove_tournament_from_season(
                    DB_PATH, s["id"], t["id"])
    # Team scoring (GGA Teams only): validate against the effective
    # league, and clear it when the tournament leaves the teams league
    # (a ProTour/GGAccessible tournament carries no scoring choice).
    effective_league = patch.league or t.get("league")
    if patch.team_scoring is not None and effective_league != "gga_teams":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "team_scoring_league",
                    "message": "Team scoring is only for the GGA Teams league."},
        )
    scoring_changed = (patch.team_scoring is not None
                       and patch.team_scoring != t.get("team_scoring"))
    clear_scoring = (patch.league is not None
                     and patch.league != "gga_teams"
                     and t.get("team_scoring") is not None)
    update_kwargs: dict = dict(
        name=patch.name,
        description=patch.description,
        start_date=patch.start_date,
        end_date=patch.end_date,
        course=patch.course,
        league=patch.league,
    )
    if patch.team_scoring is not None:
        update_kwargs["team_scoring"] = patch.team_scoring
    elif clear_scoring:
        update_kwargs["team_scoring"] = None
    # Purse (Cayden 2026-12-09): an explicit value sets it, an explicit
    # null clears it; absent leaves it alone. model_fields_set tells an
    # explicit null from an absent field.
    purse_changed = "purse" in patch.model_fields_set
    if purse_changed:
        update_kwargs["purse"] = patch.purse
    changed = await db.update_tournament(DB_PATH, t["id"], **update_kwargs)
    t = await db.get_tournament(DB_PATH, t["id"])
    if purse_changed and t["status"] == "completed":
        # A wrong purse must be correctable (Cayden 2026-10-18): the old
        # payout is removed and the new purse is paid out (or nothing,
        # when the purse was cleared). Idempotent — award_purse skips a
        # tournament that already has entries, so the delete runs first.
        await db.delete_purse_payout(DB_PATH, t["id"])
        await award_purse(DB_PATH, t["id"])
    if scoring_changed or clear_scoring:
        # A scoring-choice change can move the ranking — completed
        # tournaments' points follow it.
        await _reaward_completed_points(t)
    rounds = await db.list_rounds(DB_PATH, t["id"])
    seasons = await db.get_seasons_for_tournament(
        DB_PATH, t["id"], status=None)
    return _tournament_json(t, registered=False, rounds=rounds,
                            seasons=seasons)


class RoundUpdate(BaseModel):
    """Patch a round's Golf+ settings and/or date window (crew only)."""

    tee_position: str | None = None
    pin_position: str | None = None
    wind_strength: str | None = None
    start_date: str | None = None  # YYYY-MM-DD
    end_date: str | None = None  # YYYY-MM-DD
    # Per-round course (Cayden 2026-10-28): validated against the course
    # database in the endpoint (unknown → 422); the round's pars are
    # re-filled from the new course. Changing it after scores exist is
    # allowed — gross scores stand, pars/to-par follow the new course.
    course: str | None = None
    # Per-round format (GGA Teams, Cayden 2026-12-01): only Mixed
    # tournaments carry one — 'scramble' (shared team card) or
    # 'strokeplay' (each member plays their own card). Changing it
    # re-computes the leaderboard (and, for completed tournaments,
    # re-awards season points).
    format: str | None = None

    @field_validator("format")
    @classmethod
    def _known_round_format(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().lower()
        if v not in db.ROUND_FORMATS:
            raise ValueError(f"Unknown round format '{v}'")
        return v

    @field_validator("course")
    @classmethod
    def _course_nonblank(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not v:
            raise ValueError("must be non-empty")
        return v[:80]


@app.patch("/api/tournaments/{tournament_id}/rounds/{round_number}")
async def update_round(
    tournament_id: int, round_number: int, patch: RoundUpdate, user: CrewUser
) -> dict:
    t = await _tournament_or_404(tournament_id)
    rnd = await db.get_round(DB_PATH, t["id"], round_number)
    if rnd is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Round {round_number} doesn't exist in this tournament.",
        )
    new_start = patch.start_date if patch.start_date is not None else rnd.get("start_date")
    new_end = patch.end_date if patch.end_date is not None else rnd.get("end_date")
    try:
        start_iso, end_iso = sl.validate_round_dates(
            new_start, new_end, t.get("start_date"), t.get("end_date"))
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    for field, allowed in (
        ("tee_position", ("front", "middle", "back")),
        ("pin_position", ("black", "white", "red")),
        ("wind_strength", ("low", "moderate", "severe")),
    ):
        v = getattr(patch, field)
        if v is not None and v not in allowed:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown {field} '{v}'.",
            )
    course = None
    pars_csv = None
    if patch.course is not None:
        auto = _pars_or_422(patch.course, t["holes"])
        course = patch.course
        pars_csv = ",".join(str(p) for p in auto)
    if patch.format is not None and t["format"] != "mixed":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "round_format_needs_mixed",
                    "message": "Per-round formats are only for Mixed"
                               " tournaments — this one plays one format"
                               " for every round."},
        )
    format_changed = (patch.format is not None
                      and patch.format != rnd.get("format"))
    rnd = await db.update_round(
        DB_PATH, t["id"], round_number,
        tee_position=patch.tee_position,
        pin_position=patch.pin_position,
        wind_strength=patch.wind_strength,
        start_date=start_iso, end_date=end_iso,
        course=course, pars=pars_csv,
        format=patch.format,
    )
    if format_changed:
        # A round's format moves the team ranking — completed
        # tournaments' points follow it.
        await _reaward_completed_points(t)
    rounds = await db.list_rounds(DB_PATH, t["id"])
    return _tournament_json(t, registered=False, rounds=rounds)


async def _finish_tournament(t: dict, award_points: bool) -> dict:
    """Shared finalize for complete (points + standings post) and end
    (silent close)."""
    if t["status"] == "completed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Tournament is already completed.",
        )
    await db.set_tournament_status(DB_PATH, t["id"], "completed")
    await db.expire_join_requests_for_tournament(DB_PATH, t["id"])
    season_msg = ""
    if award_points:
        try:
            points_rows = await lr.final_standings_points(DB_PATH, t["id"])
            seasons = await db.get_seasons_for_tournament(
                DB_PATH, t["id"], "active")
            awarded = 0
            for s in seasons:
                awarded += await db.record_final_standings_points(
                    DB_PATH, s["id"], t["id"],
                    points_rows,
                )
            if seasons:
                names = ", ".join(s["name"] for s in seasons)
                season_msg = (f" Season points awarded to {awarded} player(s)"
                              f" in {names}.")
                await _refresh_card_rarities(
                    t.get("guild_id") or GUILD_ID,
                    [r["player_discord_id"] for r in points_rows if r.get("player_discord_id")])
        except Exception as e:  # never break the finalize itself
            print(f"season points award failed for tournament {t['id']}: {e}")
            season_msg = " (season points could not be awarded — check the logs)"
        # Purse payout (Cayden 2026-12-09): idempotent, and a failure
        # here must never break the finalize either.
        try:
            await award_purse(DB_PATH, t["id"])
        except Exception as e:
            print(f"purse payout failed for tournament {t['id']}: {e}")
    return {"completed": True, "season_msg": season_msg}


@app.post("/api/tournaments/{tournament_id}/complete")
async def complete_tournament(tournament_id: int, user: CrewUser) -> dict:
    """Finalize a tournament: final standings post in #✍️event-signups +
    season points. The bot's outbox drain posts the leaderboard."""
    t = await _tournament_or_404(tournament_id)
    result = await _finish_tournament(t, award_points=True)
    await db.enqueue_outbox(
        DB_PATH, "tournament_completed",
        {"tournament_id": t["id"], "guild_id": GUILD_ID})
    return result


@app.post("/api/tournaments/{tournament_id}/end")
async def end_tournament(tournament_id: int, user: CrewUser) -> dict:
    """Close a tournament immediately — no final standings, no season points.
    For events that fizzle out. Use /complete for the full finish."""
    t = await _tournament_or_404(tournament_id)
    result = await _finish_tournament(t, award_points=False)
    await db.enqueue_outbox(
        DB_PATH, "tournament_ended",
        {"tournament_id": t["id"], "guild_id": GUILD_ID})
    return result


@app.delete("/api/tournaments/{tournament_id}")
async def delete_tournament(tournament_id: int, user: AdminUser) -> dict:
    """Permanently delete a tournament and everything under it.

    Admins only — mods and tournament directors are refused.
    """
    t = await _tournament_or_404(tournament_id)
    counts = await db.tournament_usage_counts(DB_PATH, t["id"])
    await db.delete_tournament(DB_PATH, t["id"])
    return {"deleted": True, "counts": counts}


# --------------------------------------------------------------------------
# Crew management (admins only): list players with crew roles, grant/revoke
# Mod and Tournament Director. This is the API's only write path to Discord.
# --------------------------------------------------------------------------
@app.get("/api/admin/players")
async def admin_list_players(user: AdminUser) -> dict:
    """Registered players with their crew-relevant Discord roles.

    Resolves roles with one guild-roles fetch and one guild-members fetch
    (not one call per player). 503 when Discord can't be reached.
    """
    players = await db.list_players(DB_PATH)
    roles = await discord_guild_roles()
    members = await discord_guild_members()
    if roles is None or members is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not reach Discord — try again shortly.",
        )
    role_names = {r.get("id"): r.get("name") for r in roles if r.get("id")}
    member_crew_roles: dict[str, list[str]] = {}
    for m in members:
        uid = str((m.get("user") or {}).get("id"))
        names = sorted(
            {role_names[r] for r in (m.get("roles") or [])
             if r in role_names and role_names[r] in CREW_ROLE_NAMES}
        )
        if uid:
            member_crew_roles[uid] = names
    # Local (email) accounts resolve roles from the DB, not Discord.
    local_by_key = {
        c["player_key"]: c for c in await db.list_local_credentials(DB_PATH)
    }
    players_out = []
    for p in players:
        pid = str(p["discord_id"])
        local = local_by_key.get(pid)
        if local is not None:
            role_list = ["Admin"] if local["is_admin"] else []
        else:
            role_list = member_crew_roles.get(pid, [])
        players_out.append({
            "discord_id": pid,
            "display_name": p["display_name"],
            "golfplus_handle": p["golfplus_handle"],
            "roles": role_list,
            "is_local": local is not None,
            "email": local["email"] if local else None,
        })
    return {"players": players_out}


class CrewRoleChange(BaseModel):
    discord_id: str
    role: str
    action: str


# Roles the app may grant/revoke. "Admin" and "Tournament Admin" are
# deliberately excluded: admin changes stay owner-managed in Discord itself,
# so this endpoint can never be used to escalate someone to full admin.
MANAGEABLE_CREW_ROLES = frozenset({"Mod", "Tournament Director"})


@app.post("/api/admin/crew/roles")
async def change_crew_role(body: CrewRoleChange, user: AdminUser) -> dict:
    """Grant or revoke a crew role via the Discord REST API (admins only)."""
    if body.role not in MANAGEABLE_CREW_ROLES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="role must be exactly 'Mod' or 'Tournament Director'."
                   " 'Admin' and 'Tournament Admin' are owner-managed in"
                   " Discord and cannot be changed here.",
        )
    if body.action not in ("grant", "revoke"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="action must be 'grant' or 'revoke'.",
        )
    player = await db.get_player(DB_PATH, body.discord_id)
    if player is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Player is not registered.",
        )
    roles = await discord_guild_roles()
    if roles is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not reach Discord — try again shortly.",
        )
    role_id = next(
        (r.get("id") for r in roles if r.get("name") == body.role), None)
    if role_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Role '{body.role}' not found in the guild.",
        )
    result = await discord_modify_member_role(
        body.discord_id, role_id, body.action)
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Discord request failed — try again shortly.",
        )
    if result == 204:
        # The target's roles just changed; don't let a cached standing
        # keep answering with the old role set.
        _invalidate_standing(body.discord_id)
        return {"ok": True, "discord_id": body.discord_id,
                "role": body.role, "action": body.action}
    if result == 404:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Member is not in the guild.",
        )
    raise HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=f"Discord returned status {result}.",
    )


def _require_local_key(player_key: str) -> str:
    """Local (email) accounts only — Discord users are managed in Discord."""
    if not player_key.startswith(LOCAL_KEY_PREFIX):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Only local (email) accounts can be managed here.",
        )
    return player_key


class LocalAdminChange(BaseModel):
    is_admin: bool


@app.post("/api/admin/users/{player_key}/admin")
async def set_local_user_admin(player_key: str, body: LocalAdminChange,
                               user: AdminUser) -> dict:
    """Grant or revoke the admin flag on a local (email) account."""
    _require_local_key(player_key)
    cred = await db.get_local_credential_by_key(DB_PATH, player_key)
    if cred is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Unknown local account.",
        )
    await db.set_local_admin(DB_PATH, player_key, body.is_admin)
    return {"ok": True, "player_key": player_key,
            "is_admin": body.is_admin}


@app.post("/api/admin/users/{player_key}/reset-password")
async def reset_local_user_password(player_key: str,
                                    user: AdminUser) -> dict:
    """Generate a one-time temporary password for a local account.

    Returned exactly once — the admin reads it to the user out of band.
    """
    _require_local_key(player_key)
    cred = await db.get_local_credential_by_key(DB_PATH, player_key)
    if cred is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Unknown local account.",
        )
    temp = secrets.token_urlsafe(9)  # 12 chars
    pw_hash = bcrypt.hashpw(
        temp.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
    await db.set_local_password_hash(DB_PATH, player_key, pw_hash)
    return {"ok": True, "player_key": player_key, "temp_password": temp}


# --------------------------------------------------------------------------
# Archive (admin-only): completed tee times, solo vs group
# --------------------------------------------------------------------------
@app.get("/api/admin/archive/tournament-tee-times")
async def archive_tournament_tee_times(user: AdminUser) -> dict:
    """Archived tournament tee times, separated into solo and group.

    Each entry includes started_at (when Start Round was pressed) for the
    admin's review.
    """
    # All tournaments the admin can see; collect archived tee times.
    # For simplicity, scan all tournaments (admin-only endpoint).
    solo: list[dict] = []
    group: list[dict] = []
    tournaments = await db.list_tournaments(DB_PATH, GUILD_ID)
    for t in tournaments:
        for tt in await db.list_tee_times(DB_PATH, t["id"]):
            if not tt.get("archived_at"):
                continue
            players = await db.get_tee_time_players(DB_PATH, tt["id"])
            witnesses = await db.get_tee_time_witnesses(DB_PATH, tt["id"])
            course, pars_csv = await _course_pars_for_round(
                t, tt.get("round_number") or 1)
            entry = {
                **_tee_time_json(tt, players, witnesses,
                                 course=course, pars_csv=pars_csv),
                "tournament_id": t["id"],
                "tournament_name": t.get("name"),
            }
            if len(players) <= 1 and not await db.tee_time_teammates_cover(
                    DB_PATH, tt):
                solo.append(entry)
            else:
                group.append(entry)
    # Newest archived first.
    solo.sort(key=lambda e: e.get("archived_at") or "", reverse=True)
    group.sort(key=lambda e: e.get("archived_at") or "", reverse=True)
    return {"solo": solo, "group": group}


@app.get("/api/admin/archive/casual-tee-times")
async def archive_casual_tee_times(user: AdminUser) -> dict:
    """Archived casual tee times, separated into solo and group.

    completed_at/completed_by track the admin's review.
    """
    solo: list[dict] = []
    group: list[dict] = []
    for tt in await db.list_casual_tee_times(DB_PATH):
        if not tt.get("archived_at"):
            continue
        entry = await _casual_json(DB_PATH, tt)
        players = tt.get("players") or []
        if len(players) <= 1:
            solo.append(entry)
        else:
            group.append(entry)
    solo.sort(key=lambda e: e.get("archived_at") or "", reverse=True)
    group.sort(key=lambda e: e.get("archived_at") or "", reverse=True)
    return {"solo": solo, "group": group}


@app.post("/api/admin/casual-tee-times/{tt_id}/complete")
async def complete_casual_tee_time(tt_id: str, user: AdminUser) -> dict:
    """Admin marks an archived casual tee time as reviewed/complete."""
    result = await db.complete_casual_tee_time(
        DB_PATH, tt_id, user["discord_id"])
    if result == "missing":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Casual tee time not found.",
        )
    if result == "not_archived":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Tee time must be archived (all scorecards submitted) "
                   "before it can be marked complete.",
        )
    return {"completed": True}


@app.post("/api/admin/scorecards/{card_id}/verify")
async def verify_scorecard(card_id: int, user: AdminUser) -> dict:
    """Admin verifies a pending scorecard (e.g. a solo round awaiting
    verification)."""
    card = await db.get_scorecard(DB_PATH, card_id)
    if card is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scorecard not found.",
        )
    if card.get("status") == "verified":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "already_verified"},
        )
    if card.get("status") != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "not_pending",
                "message": "Only pending scorecards can be verified — "
                           "submit the card first.",
            },
        )
    ok = await db.verify_scorecard(
        DB_PATH, card_id, user["discord_id"])
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scorecard not found.",
        )
    # Verifying may complete the tee time — archive it if so.
    try:
        tt_id = card.get("tee_time_id")
        if tt_id:
            await db.archive_tournament_tee_time_if_complete(
                DB_PATH, tt_id)
    except Exception:  # noqa: BLE001 - best-effort
        pass
    return {"verified": True}


@app.post("/api/admin/tee-times/{tee_time_id}/verify")
async def verify_tee_time(tee_time_id: int, user: AdminUser) -> dict:
    """Admin verifies all pending scorecards in a tournament tee time."""
    tt = await db.get_tee_time(DB_PATH, tee_time_id)
    if tt is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tee time not found.",
        )
    count = await db.verify_tee_time_scorecards(
        DB_PATH, tee_time_id, user["discord_id"])
    return {"verified": count}


@app.post("/api/tee-times/{tee_time_id}/request")
async def request_join(tee_time_id: int, user: CurrentUser,
                       body: TeeTimeJoin | None = None) -> dict:
    tt, t = await _tee_time_or_404(tee_time_id)
    gga_format = await db.gga_teams_round_format(
        DB_PATH, t["id"], tt.get("round_number") or 1)
    gga_singles = gga_format == "strokeplay"
    if gga_format == "scramble" and await db.get_tee_time_players(
            DB_PATH, tt["id"]):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "one_team_only",
                    "message": "A Teams scramble tee time holds one "
                               "3-player team only."},
        )
    if gga_singles and await db.get_player_team(
            DB_PATH, t["id"], user["discord_id"]) is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "not_team_member",
                    "message": "Only a player on a Teams League roster "
                               "can join this tee time."},
        )
    team_id = None if gga_singles else (body.team_id if body else None)
    if gga_format == "scramble" or (
            not gga_singles and t.get("format") in TEAM_FORMATS):
        # Alt-shot: the request carries which team the requester reps.
        if team_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "team_required",
                        "message": "Pick which team you'd rep on this tee time."},
            )
        team = await db.get_team(DB_PATH, team_id)
        if team is None or team["tournament_id"] != t["id"]:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "team_not_found"},
            )
        members = await db.get_team_members(DB_PATH, team["id"])
        if not any(m["discord_id"] == user["discord_id"] for m in members):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "not_on_team"},
            )
        # Only the team's creator reps it (Cayden 2026-10-12) — a request
        # would put the requester on the sheet as the rep.
        if team["created_by"] != user["discord_id"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "not_team_rep",
                        "message": "Only the team's creator can rep it on a "
                                   "tee time — ask them or an admin."},
            )
        team_id = team["id"]
    result = await db.create_join_request(DB_PATH, tt["id"], user["discord_id"],
                                         team_id=team_id)
    if result == "missing":  # pragma: no cover - checked above
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Tee time not found"
        )
    if result == "full":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "tee_time_full"},
        )
    if result == "not_team_member":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "not_team_member"},
        )
    if result == "team_only":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "one_team_only"},
        )
    if result == "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "request_pending"},
        )
    return {"requested": True, "already": result == "already"}


def _join_request_json(req: dict) -> dict:
    return {
        "id": req["id"],
        "tee_time_id": req["tee_time_id"],
        "player_discord_id": req["player_discord_id"],
        "team_id": req.get("team_id"),
        "status": req["status"],
        "created_at": req.get("created_at"),
        "decided_at": req.get("decided_at"),
        "decided_by": req.get("decided_by"),
    }


async def _creator_only(tt: dict, user: CurrentUser) -> None:
    if tt["created_by"] != user["discord_id"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the tee-time creator can do that",
        )


@app.get("/api/tee-times/{tee_time_id}/requests")
async def list_requests(tee_time_id: int, user: CurrentUser) -> list[dict]:
    tt, _ = await _tee_time_or_404(tee_time_id)
    await _creator_only(tt, user)
    rows = await db.list_pending_join_requests(DB_PATH, tt["id"])
    out = []
    for req in rows:
        player = await db.get_player(DB_PATH, req["player_discord_id"])
        out.append(
            {
                **_join_request_json(req),
                "display_name": db.display_name_of(player, req["player_discord_id"]),
                "golfplus_handle": player.get("golfplus_handle")
                if player else None,
            }
        )
    return out


async def _decide(tee_time_id: int, req_id: int, accept: bool, user: CurrentUser) -> dict:
    tt, t = await _tee_time_or_404(tee_time_id)
    await _creator_only(tt, user)
    req = await db.get_join_request(DB_PATH, req_id)
    if not req or req["tee_time_id"] != tt["id"]:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Request not found"
        )
    if req["status"] != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "request_already_decided"},
        )
    decider = user["discord_id"]
    requester = req["player_discord_id"]
    gga_format = await db.gga_teams_round_format(
        DB_PATH, t["id"], tt.get("round_number") or 1)
    gga_singles = gga_format == "strokeplay"
    is_team_format = (gga_format == "scramble"
                      or (not gga_singles
                          and t.get("format") in TEAM_FORMATS))
    req_team_id = None if gga_singles else req.get("team_id")
    requester_team = (await db.get_player_team(DB_PATH, t["id"], requester)
                      if gga_singles else None)
    if accept:
        # Mirror the bot's accept flow (_decide_join_request_flow): re-validate
        # everything, since the world may have changed while pending.
        if (not await db.is_registered(DB_PATH, t["id"], requester)
                or (gga_singles and requester_team is None)):
            updated = await db.decide_join_request(DB_PATH, req_id, "declined", decider)
            return _join_request_json(updated)
        rnd_num = tt.get("round_number") or 1
        if is_team_format:
            if req_team_id is None:
                updated = await db.decide_join_request(DB_PATH, req_id, "declined", decider)
                return _join_request_json(updated)
            team = await db.get_team(DB_PATH, req_team_id)
            members = await db.get_team_members(DB_PATH, req_team_id) if team else []
            if (team is None or team["tournament_id"] != t["id"]
                    or not any(m["discord_id"] == requester for m in members)):
                updated = await db.decide_join_request(DB_PATH, req_id, "declined", decider)
                return _join_request_json(updated)
            # 3-teams-per-round cap instead of the one-tee-time rule.
            n = await db.count_player_round_tee_times(
                DB_PATH, t["id"], requester, rnd_num,
                exclude_tee_time_id=tt["id"])
            if n >= 3:
                updated = await db.decide_join_request(DB_PATH, req_id, "declined", decider)
                return _join_request_json(updated)
        else:
            other = await db.tee_time_for_round(
                DB_PATH, t["id"], rnd_num, requester,
                exclude_tee_time_id=tt["id"],
            )
            if other is not None:
                updated = await db.decide_join_request(DB_PATH, req_id, "declined", decider)
                return _join_request_json(updated)
        # Play-in-order: the requester needs a submitted card for the
        # previous round (the team's shared card for team formats), unless
        # the approver is an admin (admin override).
        if rnd_num > 1:
            if is_team_format or gga_singles:
                prev_ok = await db.has_completed_round_team_card(
                    DB_PATH, t["id"],
                    requester_team["id"] if gga_singles else req_team_id,
                    rnd_num - 1)
            else:
                prev_ok = await db.has_completed_round_card(
                    DB_PATH, t["id"], requester, rnd_num - 1)
            if not prev_ok:
                is_admin = await fetch_admin_status(user["discord_id"])
                if is_admin is None:
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Could not verify admin status — try again shortly.",
                    )
                if not is_admin:
                    updated = await db.decide_join_request(
                        DB_PATH, req_id, "declined", decider)
                    return _join_request_json(updated)
        if is_team_format:
            join_result = await db.join_tee_time_as_team(
                DB_PATH, tt["id"], requester, req_team_id)
        else:
            join_result = await db.join_tee_time(DB_PATH, tt["id"], requester)
        if join_result in ("full", "round_conflict", "team_taken",
                           "team_round_conflict", "round_cap", "not_on_team",
                           "not_team_member", "team_only", "individual_round",
                           "started"):
            updated = await db.decide_join_request(DB_PATH, req_id, "declined", decider)
            return _join_request_json(updated)
        # join_tee_time AND decide_join_request, exactly like the bot.
        updated = await db.decide_join_request(DB_PATH, req_id, "accepted", decider)
        return _join_request_json(updated)
    updated = await db.decide_join_request(DB_PATH, req_id, "declined", decider)
    return _join_request_json(updated)


@app.post("/api/tee-times/{tee_time_id}/requests/{req_id}/approve")
async def approve_request(
    tee_time_id: int, req_id: int, user: CurrentUser
) -> dict:
    return await _decide(tee_time_id, req_id, True, user)


@app.post("/api/tee-times/{tee_time_id}/requests/{req_id}/decline")
async def decline_request(
    tee_time_id: int, req_id: int, user: CurrentUser
) -> dict:
    return await _decide(tee_time_id, req_id, False, user)


# --------------------------------------------------------------------------
# Scorecards
# --------------------------------------------------------------------------
@app.get("/api/tee-times/{tee_time_id}/scorecard")
async def get_scorecard(
    tee_time_id: int,
    user: CurrentUser,
    round_number: int | None = None,
    player_discord_id: str | None = None,
    team_id: int | None = None,
) -> dict:
    tt, t = await _tee_time_or_404(tee_time_id)
    cards = await db.get_scorecards(DB_PATH, t["id"])
    if team_id is not None:
        # Shared team card (alt-shot / scramble), or one member's card
        # when player_discord_id is also given (best ball).
        team = await db.get_team(DB_PATH, team_id)
        if team is None or team["tournament_id"] != t["id"]:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "team_not_found"},
            )
        # Cayden 2026-10-12: members of EITHER team on this tee time may
        # view both teams' cards (the whole foursome keeps score).
        is_admin = await fetch_admin_status(user["discord_id"])
        if not is_admin:
            sheet_players = await db.get_tee_time_players(DB_PATH, tt["id"])
            visible_team_ids = {p.get("team_id") for p in sheet_players} - {None}
            visible_team_ids.add(team_id)
            caller = user["discord_id"]
            allowed = False
            for vtid in visible_team_ids:
                ms = await db.get_team_members(DB_PATH, vtid)
                if any(m["discord_id"] == caller for m in ms):
                    allowed = True
                    break
            if not allowed:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"code": "not_on_team"},
                )
        mine = next(
            (
                c
                for c in reversed(cards)
                if c.get("team_id") == team_id
                and c.get("tee_time_id") == tt["id"]
                and (round_number is None
                     or (c.get("round_number") or 1) == round_number)
                and (
                    c.get("player_discord_id") == player_discord_id
                    if player_discord_id is not None
                    else c.get("player_discord_id") is None
                )
            ),
            None,
        )
        if not mine:
            return {"card": None}
        return {"card": _card_json(
            mine, await _pars_for_round(t, mine.get("round_number") or 1))}
    target_id = player_discord_id or user["discord_id"]
    if player_discord_id is not None:
        # Only cards for players in this tee time are visible here.
        tt_players = await db.get_tee_time_players(DB_PATH, tt["id"])
        if not any(p["discord_id"] == target_id for p in tt_players):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "player_not_in_tee_time"},
            )
    # The target's latest card *for this tee time* (get_latest_player_card is
    # tournament-wide, so filter down to this tee time).
    mine = next(
        (
            c
            for c in reversed(cards)
            if c.get("player_discord_id") == target_id
            and c.get("tee_time_id") == tt["id"]
            and (round_number is None
                 or (c.get("round_number") or 1) == round_number)
        ),
        None,
    )
    if not mine:
        return {"card": None}
    return {"card": _card_json(
        mine, await _pars_for_round(t, mine.get("round_number") or 1))}


@app.put("/api/tee-times/{tee_time_id}/scorecard")
async def put_scorecard(
    tee_time_id: int, body: ScorecardSubmit, user: CurrentUser
) -> dict:
    tt, t = await _tee_time_or_404(tee_time_id)
    fmt = t.get("format")
    is_team_format = fmt in TEAM_FORMATS
    # The round's effective format decides shared vs per-member cards:
    # a Mixed tournament's scramble rounds share one team card, its
    # strokeplay rounds score one card per team member (like best_ball).
    # The round is resolved up front — every gate below needs it.
    rnd = await db.get_round(DB_PATH, t["id"], body.round_number)
    if rnd is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Round {body.round_number} does not exist for this tournament.",
        )
    round_fmt = db.effective_round_format(t, rnd)
    shared_card = round_fmt in ("alt_shot", "scramble")
    gga_singles = await db.gga_teams_round_format(
        DB_PATH, t["id"], body.round_number) == "strokeplay"
    team = None
    team_members: list[dict] = []
    if is_team_format:
        if gga_singles and body.player_discord_id:
            # Mixed-team singles sheet: rows are individual, so derive
            # the card's team from the player rather than the sheet.
            team = await db.get_player_team(
                DB_PATH, t["id"], body.player_discord_id)
            if team is None:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"code": "not_team_member"},
                )
            body.team_id = team["id"]
        if body.team_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "team_required",
                        "message": "This tournament scores by team — pick a team."},
            )
        team = await db.get_team(DB_PATH, body.team_id)
        if team is None or team["tournament_id"] != t["id"]:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "team_not_found"},
            )
        team_members = await db.get_team_members(DB_PATH, team["id"])
        if not shared_card and not body.player_discord_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "player_required",
                        "message": ("Best ball scores one card per team member."
                                    if round_fmt == "best_ball"
                                    else "Strokeplay rounds score one card"
                                         " per team member.")},
            )
        # GGA Teams mixed tournaments: squads are exactly 3 players.
        if fmt == "mixed" and len(team_members) != 3:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "team_size",
                        "message": f"GGA Teams squads are exactly 3 players"
                                   f" ({team['name']} has {len(team_members)})."},
            )
    elif not body.player_discord_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "player_required"},
        )
    # Gate 1: the caller (submitter) must be in this tee time — for team
    # formats, any team member may enter the shared card (the partner isn't
    # on the sheet, only the rep is). Admins may edit any card.
    is_admin = await fetch_admin_status(user["discord_id"])
    if is_admin is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify admin status — try again shortly.",
        )
    if not is_admin:
        if gga_singles:
            if not await db.is_player_in_tee_time(
                DB_PATH, tt["id"], user["discord_id"]
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"code": "not_in_tee_time"},
                )
        elif is_team_format:
            # Cayden 2026-10-12: the whole foursome keeps score — a
            # member of EITHER team on this tee time may enter/edit both
            # teams' cards (only the reps are on the sheet; partners
            # count through their team's rep row).
            sheet_players = await db.get_tee_time_players(DB_PATH, tt["id"])
            sheet_team_ids = {p.get("team_id") for p in sheet_players} - {None}
            on_sheet_team = False
            for stid in sheet_team_ids:
                ms = await db.get_team_members(DB_PATH, stid)
                if any(m["discord_id"] == user["discord_id"] for m in ms):
                    on_sheet_team = True
                    break
            if not on_sheet_team:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"code": "not_on_team"},
                )
        elif not await db.is_player_in_tee_time(
            DB_PATH, tt["id"], user["discord_id"]
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "not_in_tee_time"},
            )
    # Gate 2: the card's scope must be in the same tee time.
    players = await db.get_tee_time_players(DB_PATH, tt["id"])
    if gga_singles:
        if not any(p["discord_id"] == body.player_discord_id
                   for p in players):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "player_not_in_tee_time"},
            )
    elif is_team_format:
        if not any(p.get("team_id") == team["id"] for p in players):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "team_not_in_tee_time",
                        "message": "That team isn't on this tee time."},
            )
    elif not any(p["discord_id"] == body.player_discord_id for p in players):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "player_not_in_tee_time"},
        )
    # Gate 3: the card is one score per hole of the tournament (nulls
    # allowed for live partial saves); a final submission needs every hole.
    if len(body.scores) != t["holes"]:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Expected {t['holes']} hole scores but got {len(body.scores)}.",
        )
    if body.complete and any(s is None for s in body.scores):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "scorecard_incomplete",
                "message": "Every hole needs a score before the card can be submitted.",
            },
        )
    # Crew status is fetched lazily, once, and shared by every gate below
    # with a crew bypass (3c/3d/3f/4/4b/5). None = not fetched yet.
    is_crew: bool | None = None
    # Gate 3c: the round's window must have opened — nobody plays a round
    # that hasn't started yet. Crew bypass (Cayden 2026-12-30): crew can
    # enter scores at any time, including before the window opens.
    if not sl.round_has_started(rnd.get("start_date")):
        is_crew = await fetch_crew_status(user["discord_id"])
        if is_crew is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Could not verify crew status with Discord — try again shortly.",
            )
        if not is_crew:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "round_not_started",
                    "message": (
                        f"Round {body.round_number} hasn't started yet — it opens "
                        f"{sl.format_date(rnd.get('start_date'))}."
                    ),
                },
            )
    # Gate 3d: hard cutoff at the round's end date — crew can still submit
    # after the window closes (e.g. entering a missed card).
    if sl.round_has_ended(rnd.get("end_date")):
        is_crew = await fetch_crew_status(user["discord_id"])
        if is_crew is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Could not verify crew status with Discord — try again shortly.",
            )
        if not is_crew:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "round_ended",
                    "message": (
                        f"Round {body.round_number} closed "
                        f"{sl.format_date(rnd.get('end_date'))} — scores are "
                        "locked. Ask a crew member if a card still needs "
                        "to go in."
                    ),
                },
            )
    # Gate 3e: one scorecard per round per member — a card already submitted
    # for this round in another tee time blocks a second one. Shared team
    # formats check the team's card (a player may still card with their
    # other teams, up to 3 per round); per-member rounds (best_ball,
    # strokeplay) check the member's own card under that team.
    round_card = None
    round_card_owner = "player"
    if is_team_format and not shared_card:
        bb_card = await db.find_scorecard(
            DB_PATH, t["id"], player_discord_id=body.player_discord_id,
            team_id=team["id"], round_number=body.round_number,
        )
        if bb_card is not None:
            label_tt = await db.get_tee_time(DB_PATH, bb_card["tee_time_id"])
            round_card = {**bb_card,
                          "tee_time_label": (label_tt["label"]
                                             if label_tt else "another tee time")}
    elif is_team_format:
        round_card = await db.find_team_round_card(
            DB_PATH, t["id"], team["id"], body.round_number,
            shared_only=True,
        )
        round_card_owner = "team"
    else:
        round_card = await db.find_round_card(
            DB_PATH, t["id"], body.player_discord_id, body.round_number
        )
    if round_card is not None and round_card["tee_time_id"] != tt["id"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "round_already_submitted",
                "message": (
                    f"A card for Round {body.round_number} was already "
                    f"submitted in {round_card['tee_time_label']} — one "
                    f"scorecard per round per {round_card_owner}."
                ),
            },
        )
    # Gate 3f: rounds are played in order — the card owner needs a submitted
    # (pending or verified) card for the previous round. Team formats check
    # the team's shared card. Crew submitting on someone's behalf bypass
    # this (admin override after the fact).
    if body.round_number > 1:
        if is_team_format:
            prev_ok = await db.has_completed_round_team_card(
                DB_PATH, t["id"], team["id"], body.round_number - 1)
        else:
            prev_ok = await db.has_completed_round_card(
                DB_PATH, t["id"], body.player_discord_id,
                body.round_number - 1)
        if not prev_ok:
            if is_crew is None:
                is_crew = await fetch_crew_status(user["discord_id"])
                if is_crew is None:
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Could not verify crew status with Discord — try again shortly.",
                    )
            if not is_crew:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "code": "previous_round_incomplete",
                        "message": (
                            f"Round {body.round_number - 1} must be submitted "
                            f"before playing Round {body.round_number} — "
                            "tournament rounds are played in order."
                        ),
                    },
                )
    # Gate 4: the tee time must have started (bot's tee-time gate). Crew
    # bypass (Cayden 2026-12-30): crew can enter scores ahead of the
    # scheduled tee time.
    if not sl.tee_time_passed(tt.get("starts_at") or ""):
        if is_crew is None:
            is_crew = await fetch_crew_status(user["discord_id"])
            if is_crew is None:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Could not verify crew status with Discord — try again shortly.",
                )
        if not is_crew:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "tee_time_not_passed"},
            )
    # Gate 4b: Start Round must have been pressed (any player in the
    # tee time). Scorecard entry unlocks only after the round starts —
    # crew bypass (Cayden 2026-12-30): crew can file a card without
    # Start Round having been pressed.
    if not tt.get("started_at"):
        if is_crew is None:
            is_crew = await fetch_crew_status(user["discord_id"])
            if is_crew is None:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Could not verify crew status with Discord — try again shortly.",
                )
        if not is_crew:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "round_not_started",
                    "message": (
                        "Press Start Round to begin — score entry unlocks "
                        "once the round is started."
                    ),
                },
            )
    # Gate 5: a COMPLETED card can only be changed by crew (admins, mods,
    # tournament directors). Finalizing your own in-progress card, or a
    # first submission, stays open to tee-time members.
    if shared_card:
        card_pid, card_tid = None, team["id"]
    elif is_team_format:
        card_pid, card_tid = body.player_discord_id, team["id"]
    else:
        card_pid, card_tid = body.player_discord_id, None
    existing = await db.find_scorecard(
        DB_PATH,
        t["id"],
        player_discord_id=card_pid,
        team_id=card_tid,
        tee_time_id=tt["id"],
        round_number=body.round_number,
    )
    if existing is not None and existing["status"] != "in_progress":
        if is_crew is None:
            is_crew = await fetch_crew_status(user["discord_id"])
        if is_crew is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Could not verify crew status with Discord — try again shortly.",
            )
        if not is_crew:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "scorecard_locked"},
            )
    # Verification rule from the bot: 2+ players in the tee time = partners
    # present -> auto-verified; solo rounds stay pending. A GGA Teams
    # scramble rep row is a 3-player team whose teammates cover each
    # other, so it is covered too (Cayden 2026-12-11).
    player_count = await db.tee_time_player_count(DB_PATH, tt["id"])
    covered = player_count >= 2 or await db.tee_time_teammates_cover(
        DB_PATH, tt, round_number=body.round_number)
    status_value = "verified" if covered else "pending"
    # Witness rule (Cayden 2026-10-17): on a tee time created under the
    # rule, a solo final submit doesn't finish the card — it waits for a
    # joined witness to co-submit it (see /witness-submit). The card is
    # pending meanwhile, like any solo card. Grandfathered tee times
    # skip this entirely and keep the 2026-10-13 behavior below.
    witness_rule = bool(tt.get("witness_rule"))
    awaiting_witness = False
    viewer_witness = False
    if witness_rule and not covered and body.complete:
        # Solo-role exemption (Cayden 2026-10-18): a Solo holder's card
        # skips the witness wait and stays in the normal verify pile.
        # Viewer (Cayden 2026-10-27) does the same when crew/admin
        # attached him as the witness: he can't co-submit, so there is
        # nobody to wait for — but the card records his name so the
        # round history still shows who witnessed it.
        if not await _tee_time_solo_exempt(tt["id"]):
            if await _tee_time_has_viewer_witness(tt["id"]):
                viewer_witness = True
                status_value = "pending"
            else:
                status_value = "pending"
                awaiting_witness = True
    # Cayden 2026-10-13 (alt-shot only, grandfathered tee times): a tee
    # time with a single team has nobody to cross-check the card, so a
    # named witness stands in for the missing team — a witnessed final
    # submit auto-verifies like a two-team round. Without a witness, a
    # regular member's final submit is refused; crew/admin can still
    # file it pending (the standing rescue path, e.g. an admin verifies
    # it afterwards).
    elif fmt == "alt_shot" and not covered and body.complete:
        if (body.witness_name or "").strip():
            status_value = "verified"
        elif not is_admin:
            if is_crew is None:
                is_crew = await fetch_crew_status(user["discord_id"])
            if is_crew is None:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Could not verify crew status with Discord — "
                           "try again shortly.",
                )
            if not is_crew:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={
                        "code": "witness_required",
                        "message": "This team is playing solo — a witness "
                                   "is required to submit. Add the "
                                   "witness's name and submit again.",
                    },
                )
    if body.complete:
        card_id = await db.upsert_scorecard(
            DB_PATH,
            t["id"],
            card_pid,
            card_tid,
            tt["id"],
            body.scores,
            status_value,
            submitted_by=user["discord_id"],
            round_number=body.round_number,
            witness_name=(db.VIEWER_WITNESS_NAME if viewer_witness
                          else body.witness_name),
            awaiting_witness=awaiting_witness,
        )
    else:
        # Live partial save: merge entered holes into the in-progress card.
        card_id = await db.save_partial_scorecard(
            DB_PATH,
            t["id"],
            card_pid,
            card_tid,
            tt["id"],
            body.scores,
            submitted_by=user["discord_id"],
            round_number=body.round_number,
        )
    card = await db.get_scorecard(DB_PATH, card_id)
    # Notable scoring events (ace / albatross / top-3 movement) queue
    # pushes; never allowed to break the save itself.
    await score_events.detect_score_events(
        DB_PATH, t["id"], body.player_discord_id or user["discord_id"],
        existing, card,
        display_name=team["name"] if shared_card else None,
    )
    # The Discord leaderboard board refreshes off this: the bot can't see
    # API writes, so the outbox drain picks it up (~1 min) and re-renders.
    # Partial saves enqueue too — the drain coalesces them per tournament.
    await db.enqueue_outbox(
        DB_PATH, "scorecard_submitted", {"tournament_id": t["id"]}
    )
    # If every player in the tee time now has a verified card, archive it.
    # Best-effort: never allowed to break the save itself.
    try:
        if card.get("status") == "verified":
            await db.archive_tournament_tee_time_if_complete(
                DB_PATH, tt["id"])
    except Exception:  # noqa: BLE001 - archive is best-effort
        pass
    return {"card": _card_json(
        card, await _pars_for_round(t, card.get("round_number") or 1))}


# --------------------------------------------------------------------------
# Shot-by-shot tracking (optional stat tracking on scorecards)
# --------------------------------------------------------------------------
class ShotInput(BaseModel):
    x: float
    y: float
    lie: str
    holed: bool = False
    putts: int = 0

    @field_validator("x", "y")
    @classmethod
    def _coord_ok(cls, v: float) -> float:
        if not 0 <= v <= 1:
            raise ValueError("coordinate must be between 0 and 1")
        return v

    @field_validator("lie")
    @classmethod
    def _lie_ok(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in db.LIES:
            raise ValueError(f"lie must be one of {', '.join(db.LIES)}")
        return v

    @field_validator("putts")
    @classmethod
    def _putts_ok(cls, v: int) -> int:
        if not 0 <= v <= 10:
            raise ValueError("putts must be between 0 and 10")
        return v


class HoleShotsSubmit(BaseModel):
    shots: list[ShotInput] = Field(default_factory=list, max_length=15)


async def _shot_card_or_404(card_id: int) -> dict:
    card = await db.get_scorecard(DB_PATH, card_id)
    if card is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "scorecard_not_found"},
        )
    return card


async def _require_shot_access(card: dict, user: CurrentUser) -> None:
    """Shot data is visible/editable by the card owner and crew only."""
    if card.get("player_discord_id") == user["discord_id"]:
        return
    crew = await fetch_crew_status(user["discord_id"])
    if crew is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify crew status — try again shortly.",
        )
    if not crew:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "not_card_owner"},
        )


@app.put("/api/scorecards/{card_id}/holes/{hole}/shots")
async def put_hole_shots(
    card_id: int, hole: int, body: HoleShotsSubmit, user: CurrentUser
) -> dict:
    card = await _shot_card_or_404(card_id)
    await _require_shot_access(card, user)
    t = await db.get_tournament(DB_PATH, card["tournament_id"])
    hole_count = t["holes"] if t else 18
    if not 1 <= hole <= hole_count:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"hole must be between 1 and {hole_count}",
        )
    holed_at = [i for i, s in enumerate(body.shots) if s.holed]
    if len(holed_at) > 1:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="only one shot per hole can be marked holed",
        )
    if holed_at and holed_at[0] != len(body.shots) - 1:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="the holed shot must be the last shot of the hole",
        )
    for s in body.shots:
        if s.putts > 0 and (s.lie != "green" or not s.holed):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="putts can only be set on a holed green shot",
            )
    n = await db.set_hole_shots(
        DB_PATH, card_id, hole, [s.model_dump() for s in body.shots]
    )
    return {"scorecard_id": card_id, "hole": hole, "shots": n}


@app.get("/api/scorecards/{card_id}/holes/{hole}/shots")
async def get_hole_shots(
    card_id: int, hole: int, user: CurrentUser
) -> dict:
    card = await _shot_card_or_404(card_id)
    await _require_shot_access(card, user)
    shots = await db.get_hole_shots(DB_PATH, card_id, hole)
    return {
        "scorecard_id": card_id,
        "hole": hole,
        "shots": [
            {
                "seq": s["seq"],
                "x": s["x"],
                "y": s["y"],
                "lie": s["lie"],
                "holed": bool(s["holed"]),
                "putts": int(s.get("putts") or 0),
            }
            for s in shots
        ],
    }


# --------------------------------------------------------------------------
# Casual tee times — ad-hoc rounds outside tournaments. No membership
# limits: a player may join any number of casual tee times.
# --------------------------------------------------------------------------
class CasualMatchPlayCreate(BaseModel):
    """Match-play setup for a casual round (mirrors the Match Play tab)."""
    format: str = "single"  # single (1v1) | bestball
    team_size: int = 1  # 1 for single, 2-4 for bestball

    @field_validator("format")
    @classmethod
    def _fmt(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("single", "bestball"):
            raise ValueError("format must be 'single' or 'bestball'")
        return v

    @field_validator("team_size")
    @classmethod
    def _ts(cls, v: int) -> int:
        if not 1 <= v <= 4:
            raise ValueError("team_size must be 1-4")
        return v


class CasualAltShotCreate(BaseModel):
    """Alt-shot setup for a casual round (mirrors the Alt-Shot tab)."""
    max_teams: int = 2  # 1 or 2
    team_size: int = 2  # 2-4

    @field_validator("max_teams")
    @classmethod
    def _mt(cls, v: int) -> int:
        if v not in (1, 2):
            raise ValueError("max_teams must be 1 or 2")
        return v

    @field_validator("team_size")
    @classmethod
    def _ts(cls, v: int) -> int:
        if v not in (2, 3, 4):
            raise ValueError("team_size must be 2, 3, or 4")
        return v


class CasualTeeTimeCreate(BaseModel):
    label: str
    course: str
    tee_position: str = "middle"
    pin_position: str = "white"
    wind_strength: str = "moderate"
    green_speed: str = "pro"
    starts_at: str = Field(default="", validate_default=True)  # ISO-8601
    max_players: int = 4
    notes: str = ""
    format: str = "stroke"  # stroke | best_ball | match_play | alt_shot
    matchplay: CasualMatchPlayCreate | None = None
    altshot: CasualAltShotCreate | None = None

    @field_validator("starts_at")
    @classmethod
    def _starts_at_required(cls, v: str) -> str:
        if not (v or "").strip():
            raise ValueError(
                "starts_at is required — pick a start date & time.")
        return v

    @field_validator("label", "course")
    @classmethod
    def _nonempty(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("must not be empty")
        return v

    @field_validator("tee_position")
    @classmethod
    def _tee(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("front", "middle", "back"):
            raise ValueError(f"Unknown tee position '{v}'")
        return v

    @field_validator("pin_position")
    @classmethod
    def _pin(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("black", "white", "red"):
            raise ValueError(f"Unknown pin position '{v}'")
        return v

    @field_validator("wind_strength")
    @classmethod
    def _wind(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("low", "moderate", "severe"):
            raise ValueError(f"Unknown wind strength '{v}'")
        return v

    @field_validator("green_speed")
    @classmethod
    def _green(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("veryfast", "pro"):
            raise ValueError(f"Unknown green speed '{v}'")
        return v

    @field_validator("max_players")
    @classmethod
    def _cap(cls, v: int) -> int:
        if not 1 <= v <= 8:
            raise ValueError("max_players must be 1-8")
        return v

    @field_validator("format")
    @classmethod
    def _fmt(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("stroke", "best_ball", "match_play", "alt_shot"):
            raise ValueError(
                "format must be 'stroke', 'best_ball',"
                " 'match_play', or 'alt_shot'")
        return v


class CasualTeeTimeUpdate(BaseModel):
    label: str | None = None
    course: str | None = None
    tee_position: str | None = None
    pin_position: str | None = None
    wind_strength: str | None = None
    green_speed: str | None = None
    starts_at: str | None = None
    max_players: int | None = None
    notes: str | None = None

    @field_validator("starts_at")
    @classmethod
    def _starts_at_not_blank(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError(
                "starts_at cannot be cleared — pick a start date & time.")
        return v


async def _casual_json(db_path, tt: dict) -> dict:
    players = []
    for pid in tt.get("players", []):
        p = await db.get_player(db_path, pid)
        players.append({
            "discord_id": pid,
            "display_name": db.display_name_of(p, pid),
            "golfplus_handle": p.get("golfplus_handle") if p else None,
        })
    return {
        "id": tt["id"],
        "creator_discord_id": tt["creator_discord_id"],
        "label": tt["label"],
        "course": tt["course"],
        "pars": tt["pars"],
        "tee_position": tt["tee_position"],
        "pin_position": tt["pin_position"],
        "wind_strength": tt["wind_strength"],
        "green_speed": tt["green_speed"],
        "starts_at": tt["starts_at"],
        "max_players": tt["max_players"],
        "notes": tt["notes"],
        "format": tt.get("format") or "stroke",
        "matchplay_tee_time_id": tt.get("matchplay_tee_time_id"),
        "altshot_tee_time_id": tt.get("altshot_tee_time_id"),
        "created_at": tt["created_at"],
        "archived_at": utc_iso(tt.get("archived_at")),
        "completed_at": utc_iso(tt.get("completed_at")),
        "completed_by": tt.get("completed_by"),
        "players": players,
    }


async def _casual_or_404(tt_id: str) -> dict:
    tt = await db.get_casual_tee_time(DB_PATH, tt_id)
    if tt is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Casual tee time not found.")
    return tt


@app.get("/api/casual-tee-times")
async def list_casual_tee_times(user: CurrentUser) -> dict:
    tts = await db.list_casual_tee_times(DB_PATH)
    # Archived tee times live in the admin-only Archive, not here.
    tts = [tt for tt in tts if not tt.get("archived_at")]
    return {"tee_times": [await _casual_json(DB_PATH, tt) for tt in tts]}


@app.post("/api/casual-tee-times")
async def create_casual_tee_time(body: CasualTeeTimeCreate,
                                user: CurrentUser) -> dict:
    # Pars auto-fill from the course database, like tournaments.
    # Casual cards are 18 holes, so 9-hole-only courses are refused.
    auto = _pars_or_422(body.course.strip(), 18)
    pars = ",".join(str(x) for x in auto)
    try:
        tt_id = await db.create_casual_tee_time(
            DB_PATH, user["discord_id"], body.label.strip(),
            body.course.strip(), pars, tee_position=body.tee_position,
            pin_position=body.pin_position, wind_strength=body.wind_strength,
            green_speed=body.green_speed, starts_at=body.starts_at.strip(),
            max_players=body.max_players, notes=body.notes.strip(),
            format=body.format,
        )
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="format must be 'stroke', 'best_ball',"
                   " 'match_play', or 'alt_shot'.")
    # Match-play / alt-shot casual rounds spin up a linked game in the
    # existing engines; the linked game lives in the Casual tab (its
    # back-reference keeps it out of the dedicated tabs' lists).
    if body.format == "match_play":
        mp = body.matchplay or CasualMatchPlayCreate()
        if mp.format == "bestball" and mp.team_size < 2:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="team_size must be 2-4 for best-ball match play.")
        try:
            mp_id = await db.create_matchplay_tee_time(
                DB_PATH, user["discord_id"], body.label.strip(),
                body.course.strip(), pars, tee_position=body.tee_position,
                pin_position=body.pin_position,
                wind_strength=body.wind_strength,
                green_speed=body.green_speed,
                starts_at=body.starts_at.strip(),
                format=mp.format,
                team_size=mp.team_size if mp.format == "bestball" else 1,
                notes=body.notes.strip(), casual_tee_time_id=tt_id,
            )
        except db.MatchPlayError as e:
            await db.delete_casual_tee_time(DB_PATH, tt_id)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(e))
        await db.update_casual_tee_time(
            DB_PATH, tt_id, {"matchplay_tee_time_id": mp_id})
    elif body.format == "alt_shot":
        alt = body.altshot or CasualAltShotCreate()
        try:
            alt_id = await db.create_altshot_tee_time(
                DB_PATH, user["discord_id"], body.label.strip(),
                body.course.strip(), pars, tee_position=body.tee_position,
                pin_position=body.pin_position,
                wind_strength=body.wind_strength,
                green_speed=body.green_speed,
                starts_at=body.starts_at.strip(), max_teams=alt.max_teams,
                team_size=alt.team_size, notes=body.notes.strip(),
                casual_tee_time_id=tt_id,
            )
        except db.AltShotError as e:
            await db.delete_casual_tee_time(DB_PATH, tt_id)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(e))
        await db.update_casual_tee_time(
            DB_PATH, tt_id, {"altshot_tee_time_id": alt_id})
    tt = await _casual_or_404(tt_id)
    return await _casual_json(DB_PATH, tt)


@app.get("/api/casual-tee-times/{tt_id}")
async def get_casual_tee_time(tt_id: str, user: CurrentUser) -> dict:
    return await _casual_json(DB_PATH, await _casual_or_404(tt_id))


@app.patch("/api/casual-tee-times/{tt_id}")
async def update_casual_tee_time(tt_id: str, body: CasualTeeTimeUpdate,
                                user: CurrentUser) -> dict:
    tt = await _casual_or_404(tt_id)
    crew = await fetch_crew_status(user["discord_id"])
    if tt["creator_discord_id"] != user["discord_id"] and not crew:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Only the creator or crew can edit this.")
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    # The format is fixed at creation — changing it would orphan linked
    # games and scorecards. Delete and recreate the round instead.
    fields.pop("format", None)
    fields.pop("matchplay", None)
    fields.pop("altshot", None)
    if "course" in fields:
        auto = _pars_or_422(fields["course"].strip(), 18)
        fields["pars"] = ",".join(str(x) for x in auto)
    await db.update_casual_tee_time(DB_PATH, tt_id, fields)
    return await _casual_json(DB_PATH, await _casual_or_404(tt_id))


@app.delete("/api/casual-tee-times/{tt_id}")
async def delete_casual_tee_time(tt_id: str, user: CurrentUser) -> dict:
    tt = await _casual_or_404(tt_id)
    crew = await fetch_crew_status(user["discord_id"])
    if tt["creator_discord_id"] != user["discord_id"] and not crew:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Only the creator or crew can delete this.")
    await db.delete_casual_tee_time(DB_PATH, tt_id)
    return {"ok": True}


@app.post("/api/casual-tee-times/{tt_id}/join")
async def join_casual_tee_time(tt_id: str, user: CurrentUser) -> dict:
    ok, reason = await db.join_casual_tee_time(DB_PATH, tt_id,
                                               user["discord_id"])
    if not ok and reason == "not_found":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Casual tee time not found.")
    if not ok and reason == "full":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="This tee time is full.")
    return await _casual_json(DB_PATH, await _casual_or_404(tt_id))


@app.post("/api/casual-tee-times/{tt_id}/leave")
async def leave_casual_tee_time(tt_id: str, user: CurrentUser) -> dict:
    await _casual_or_404(tt_id)
    await db.leave_casual_tee_time(DB_PATH, tt_id, user["discord_id"])
    return await _casual_json(DB_PATH, await _casual_or_404(tt_id))


class CasualScorecardSubmit(BaseModel):
    player_discord_id: str
    scores: list[int | None]
    complete: bool = False
    witness_name: str | None = None


def _casual_card_json(card: dict, pars_csv: str | None) -> dict:
    return _card_json(card, pars_csv)


async def _casual_score_format_or_422(tt: dict) -> str:
    fmt = tt.get("format") or "stroke"
    if fmt not in ("stroke", "best_ball"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "wrong_format",
                    "message": "Scorecards are only for stroke and best-ball"
                               " casual rounds — match-play and alt-shot"
                               " rounds use their linked game."},
        )
    return fmt


@app.get("/api/casual-tee-times/{tt_id}/scorecards")
async def list_casual_scorecards(tt_id: str, user: CurrentUser) -> dict:
    tt = await _casual_or_404(tt_id)
    await _casual_score_format_or_422(tt)
    cards = await db.get_casual_scorecards(DB_PATH, tt["id"])
    return {"scorecards": [_casual_card_json(c, tt.get("pars")) for c in cards]}


@app.get("/api/casual-tee-times/{tt_id}/scorecard")
async def get_casual_scorecard(
    tt_id: str, user: CurrentUser,
    player_discord_id: str | None = None,
) -> dict:
    tt = await _casual_or_404(tt_id)
    await _casual_score_format_or_422(tt)
    target_id = player_discord_id or user["discord_id"]
    if player_discord_id is not None:
        players = await db.list_casual_tee_time_players(DB_PATH, tt["id"])
        if target_id not in players:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "player_not_in_tee_time"},
            )
    card = await db.find_casual_scorecard(DB_PATH, tt["id"], target_id)
    if not card:
        return {"card": None}
    return {"card": _casual_card_json(card, tt.get("pars"))}


@app.put("/api/casual-tee-times/{tt_id}/scorecard")
async def put_casual_scorecard(
    tt_id: str, body: CasualScorecardSubmit, user: CurrentUser,
) -> dict:
    tt = await _casual_or_404(tt_id)
    await _casual_score_format_or_422(tt)
    # Gate 1: the caller must be in this casual round.
    players = await db.list_casual_tee_time_players(DB_PATH, tt["id"])
    if user["discord_id"] not in players:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "not_in_tee_time"},
        )
    # Gate 2: the card owner must be in the same round.
    if body.player_discord_id not in players:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "player_not_in_tee_time"},
        )
    # Gate 3: one score per hole (nulls allowed for live partial saves);
    # a final submission needs every hole.
    if len(body.scores) != 18:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Expected 18 hole scores but got"
                   f" {len(body.scores)}.",
        )
    if body.complete and any(s is None for s in body.scores):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "scorecard_incomplete",
                "message": "Every hole needs a score before the card can be"
                           " submitted.",
            },
        )
    # Casual cards are self-attested: completing one marks it verified
    # directly (no verifier needed), like a 2+ player tournament card.
    status_value = "verified" if body.complete else "in_progress"
    card_id = await db.upsert_scorecard(
        DB_PATH, None, body.player_discord_id, None, None, body.scores,
        status_value, submitted_by=user["discord_id"], round_number=1,
        witness_name=body.witness_name,
        casual_tee_time_id=tt["id"],
    )
    card = await db.get_scorecard(DB_PATH, card_id)
    # If every player now has a verified card, archive the tee time for
    # admin review. Best-effort: never allowed to break the save itself.
    try:
        if card.get("status") == "verified":
            await db.archive_casual_tee_time_if_complete(DB_PATH, tt["id"])
    except Exception:  # noqa: BLE001 - archive is best-effort
        pass
    return {"card": _casual_card_json(card, tt.get("pars"))}


@app.get("/api/casual-tee-times/{tt_id}/leaderboard")
async def casual_leaderboard(tt_id: str, user: CurrentUser) -> dict:
    tt = await _casual_or_404(tt_id)
    fmt = await _casual_score_format_or_422(tt)
    pars = _parse_pars(tt.get("pars")) or [4] * 18
    cards = await db.get_casual_scorecards(DB_PATH, tt["id"])
    # Latest card per player (a re-submit replaces the old one, but be
    # safe against duplicates).
    latest: dict[str, dict] = {}
    for c in cards:
        pid = c.get("player_discord_id")
        if pid and (pid not in latest
                    or c["submitted_at"] >= latest[pid]["submitted_at"]):
            latest[pid] = c

    async def _entry(pid: str, c: dict) -> dict:
        scores = json.loads(c["holes_json"])
        p = await db.get_player(DB_PATH, pid)
        return {
            "player_discord_id": pid,
            "display_name": db.display_name_of(p, pid),
            "golfplus_handle": p.get("golfplus_handle") if p else None,
            "scores": scores,
            "total": c["total"],
            "thru": sum(1 for s in scores if s is not None),
            "to_par": sl.to_par(c["total"], pars),
            "status": c["status"],
        }

    players = []
    for pid, c in latest.items():
        players.append(await _entry(pid, c))
    # Verified cards first (by total), then live cards (by total).
    players.sort(key=lambda e: (0 if e["status"] == "verified" else 1,
                                e["total"]))
    body: dict = {
        "tee_time_id": tt["id"],
        "format": fmt,
        "players": players,
    }
    if fmt == "best_ball":
        # v1: best ball across ALL players on the casual round (no formal
        # teams) — per-hole minimum over each player's latest card.
        best = []
        for h in range(18):
            hole_scores = [p["scores"][h] for p in players
                           if h < len(p["scores"])
                           and p["scores"][h] is not None]
            best.append(min(hole_scores) if hole_scores else None)
        body["best_ball"] = {
            "holes": best,
            "total": sum(s for s in best if s is not None),
            "thru": sum(1 for s in best if s is not None),
        }
    return body


# --------------------------------------------------------------------------
# Match-play records
# --------------------------------------------------------------------------
class MatchPlayTeeTimeCreate(BaseModel):
    label: str = ""
    course: str = ""
    tee_position: str = "back"
    pin_position: str = "black"
    wind_strength: str = "moderate"
    green_speed: str = "pro"
    starts_at: str = Field(default="", validate_default=True)
    format: str = "single"
    team_size: int | None = None
    notes: str = ""
    # No team names in matchplay: sides are identified by their players.

    @field_validator("label", "course")
    @classmethod
    def _nonempty(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("must not be empty")
        return v

    @field_validator("tee_position")
    @classmethod
    def _tee(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("front", "middle", "back"):
            raise ValueError(f"Unknown tee position '{v}'")
        return v

    @field_validator("pin_position")
    @classmethod
    def _pin(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("black", "white", "red"):
            raise ValueError(f"Unknown pin position '{v}'")
        return v

    @field_validator("wind_strength")
    @classmethod
    def _wind(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("low", "moderate", "severe"):
            raise ValueError(f"Unknown wind strength '{v}'")
        return v

    @field_validator("green_speed")
    @classmethod
    def _green(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("veryfast", "pro"):
            raise ValueError(f"Unknown green speed '{v}'")
        return v

    @field_validator("format")
    @classmethod
    def _format(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("single", "bestball"):
            raise ValueError("format must be 'single' or 'bestball'")
        return v

    @model_validator(mode="after")
    def _size(self):
        if self.format == "single":
            if self.team_size not in (None, 1):
                raise ValueError(
                    "team_size must be 1 (or omitted) for single match play")
            self.team_size = 1
        elif self.team_size not in (2, 3, 4):
            raise ValueError(
                "team_size (2-4) is required for best-ball match play")
        return self

    @field_validator("starts_at")
    @classmethod
    def _starts_at_required(cls, v: str) -> str:
        if not (v or "").strip():
            raise ValueError(
                "starts_at is required — pick a start date & time.")
        return v


class MatchPlayTeeTimeUpdate(BaseModel):
    label: str | None = None
    course: str | None = None
    tee_position: str | None = None
    pin_position: str | None = None
    wind_strength: str | None = None
    green_speed: str | None = None
    starts_at: str | None = None
    notes: str | None = None
    # No team names in matchplay: sides are identified by their players.

    @field_validator("starts_at")
    @classmethod
    def _starts_at_not_blank(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError(
                "starts_at cannot be cleared — pick a start date & time.")
        return v

    @field_validator("tee_position")
    @classmethod
    def _tee(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip().lower()
        if v not in ("front", "middle", "back"):
            raise ValueError(f"Unknown tee position '{v}'")
        return v

    @field_validator("pin_position")
    @classmethod
    def _pin(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip().lower()
        if v not in ("black", "white", "red"):
            raise ValueError(f"Unknown pin position '{v}'")
        return v

    @field_validator("wind_strength")
    @classmethod
    def _wind(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip().lower()
        if v not in ("low", "moderate", "severe"):
            raise ValueError(f"Unknown wind strength '{v}'")
        return v

    @field_validator("green_speed")
    @classmethod
    def _green(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip().lower()
        if v not in ("veryfast", "pro"):
            raise ValueError(f"Unknown green speed '{v}'")
        return v


class MatchPlayJoin(BaseModel):
    side_number: int = 1

    @field_validator("side_number")
    @classmethod
    def _side(cls, v: int) -> int:
        if v not in (1, 2):
            raise ValueError("side_number must be 1 or 2")
        return v


class MatchPlayScoreSave(BaseModel):
    hole_results: list[int | None] = []


# --------------------------------------------------------------------------
# Alt-shot records
# --------------------------------------------------------------------------
class AltShotTeeTimeCreate(BaseModel):
    label: str = ""
    course: str = ""
    tee_position: str = "middle"
    pin_position: str = "white"
    wind_strength: str = "moderate"
    green_speed: str = "pro"
    starts_at: str = Field(default="", validate_default=True)
    max_teams: int = 2
    team_size: int = 2
    notes: str = ""
    # No team names in alt-shot: teams are identified by their players.

    @field_validator("label", "course")
    @classmethod
    def _nonempty(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("must not be empty")
        return v

    @field_validator("tee_position")
    @classmethod
    def _tee(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("front", "middle", "back"):
            raise ValueError(f"Unknown tee position '{v}'")
        return v

    @field_validator("pin_position")
    @classmethod
    def _pin(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("black", "white", "red"):
            raise ValueError(f"Unknown pin position '{v}'")
        return v

    @field_validator("wind_strength")
    @classmethod
    def _wind(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("low", "moderate", "severe"):
            raise ValueError(f"Unknown wind strength '{v}'")
        return v

    @field_validator("green_speed")
    @classmethod
    def _green(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("veryfast", "pro"):
            raise ValueError(f"Unknown green speed '{v}'")
        return v

    @field_validator("max_teams")
    @classmethod
    def _teams(cls, v: int) -> int:
        if v not in (1, 2):
            raise ValueError("max_teams must be 1 or 2")
        return v

    @field_validator("team_size")
    @classmethod
    def _size(cls, v: int) -> int:
        if v not in (2, 3, 4):
            raise ValueError("team_size must be 2, 3, or 4")
        return v

    @field_validator("starts_at")
    @classmethod
    def _starts_at_required(cls, v: str) -> str:
        if not (v or "").strip():
            raise ValueError(
                "starts_at is required — pick a start date & time.")
        return v


class AltShotTeeTimeUpdate(BaseModel):
    label: str | None = None
    course: str | None = None
    tee_position: str | None = None
    pin_position: str | None = None
    wind_strength: str | None = None
    green_speed: str | None = None
    starts_at: str | None = None
    max_teams: int | None = None
    team_size: int | None = None
    notes: str | None = None

    @field_validator("starts_at")
    @classmethod
    def _starts_at_not_blank(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError(
                "starts_at cannot be cleared — pick a start date & time.")
        return v

    @field_validator("tee_position")
    @classmethod
    def _tee(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip().lower()
        if v not in ("front", "middle", "back"):
            raise ValueError(f"Unknown tee position '{v}'")
        return v

    @field_validator("pin_position")
    @classmethod
    def _pin(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip().lower()
        if v not in ("black", "white", "red"):
            raise ValueError(f"Unknown pin position '{v}'")
        return v

    @field_validator("wind_strength")
    @classmethod
    def _wind(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip().lower()
        if v not in ("low", "moderate", "severe"):
            raise ValueError(f"Unknown wind strength '{v}'")
        return v

    @field_validator("green_speed")
    @classmethod
    def _green(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip().lower()
        if v not in ("veryfast", "pro"):
            raise ValueError(f"Unknown green speed '{v}'")
        return v

    @field_validator("max_teams")
    @classmethod
    def _teams(cls, v: int | None) -> int | None:
        if v is not None and v not in (1, 2):
            raise ValueError("max_teams must be 1 or 2")
        return v

    @field_validator("team_size")
    @classmethod
    def _size(cls, v: int | None) -> int | None:
        if v is not None and v not in (2, 3, 4):
            raise ValueError("team_size must be 2, 3, or 4")
        return v


class AltShotJoin(BaseModel):
    extra_names: list[str] = []
    team_id: str | None = None
    # No team names in alt-shot: teams are identified by their players.


class AltShotSwitch(BaseModel):
    team_id: str


class AltShotTeamUpdate(BaseModel):
    extra_names: list[str] | None = None
    move_discord_id: str | None = None
    remove_discord_id: str | None = None
    # No team names in alt-shot: teams are identified by their players.


class AltShotPartnerUpdate(BaseModel):
    partner_name: str = ""


class AltShotScoreSubmit(BaseModel):
    holes: list[int] = []


async def _enrich_altshot_team(t: dict | None) -> dict | None:
    """Add structured per-member data (with Golf+ handles) for the app.

    player_names/display_name stay as composed by display_name_of so
    Discord surfaces are untouched; the app recomposes rosters from the
    members array via golferDisplayName().
    """
    if t is None:
        return None
    t = dict(t)
    t["members"] = [await _player_with_handle(DB_PATH, pid)
                    for pid in t.get("member_discord_ids", [])]
    return t


async def _enrich_altshot_tt(tt: dict | None) -> dict | None:
    if tt is None:
        return None
    tt = dict(tt)
    tt["teams"] = [await _enrich_altshot_team(t)
                   for t in tt.get("teams", [])]
    return tt


async def _altshot_or_404(tt_id: str) -> dict:
    tt = await db.get_altshot_tee_time(DB_PATH, tt_id)
    if tt is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Alt-shot tee time not found.")
    return await _enrich_altshot_tt(tt)


async def _altshot_team_or_404(tt_id: str, team_id: str) -> dict:
    team = await db.get_altshot_team(DB_PATH, team_id)
    if team is None or team["tee_time_id"] != tt_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Team not found.")
    return team


async def _altshot_team_guard(team: dict, user: CurrentUser) -> None:
    """Any roster member or crew may edit the team / its score."""
    member_ids = await db.altshot_team_member_ids(DB_PATH, team["id"])
    if user["discord_id"] in member_ids:
        return
    crew = await fetch_crew_status(user["discord_id"])
    if not crew:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Only a team member or crew can do this.")


@app.get("/api/altshot-tee-times")
async def list_altshot_tee_times(user: CurrentUser) -> dict:
    tts = await db.list_altshot_tee_times(DB_PATH)
    return {"tee_times": [await _enrich_altshot_tt(tt) for tt in tts]}


@app.post("/api/altshot-tee-times")
async def create_altshot_tee_time(body: AltShotTeeTimeCreate,
                                  user: CurrentUser) -> dict:
    # Alt-shot cards are 18 holes, so 9-hole-only courses are refused.
    auto = _pars_or_422(body.course.strip(), 18)
    pars = ",".join(str(x) for x in auto)
    try:
        tt_id = await db.create_altshot_tee_time(
            DB_PATH, user["discord_id"], body.label.strip(),
            body.course.strip(), pars, tee_position=body.tee_position,
            pin_position=body.pin_position, wind_strength=body.wind_strength,
            green_speed=body.green_speed, starts_at=body.starts_at.strip(),
            max_teams=body.max_teams, team_size=body.team_size,
            notes=body.notes.strip(),
        )
    except db.AltShotError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="team_size must be 2, 3, or 4.")
    return await _altshot_or_404(tt_id)


@app.get("/api/altshot-tee-times/{tt_id}")
async def get_altshot_tee_time(tt_id: str, user: CurrentUser) -> dict:
    return await _altshot_or_404(tt_id)


@app.patch("/api/altshot-tee-times/{tt_id}")
async def update_altshot_tee_time(tt_id: str, body: AltShotTeeTimeUpdate,
                                  user: CurrentUser) -> dict:
    tt = await _altshot_or_404(tt_id)
    crew = await fetch_crew_status(user["discord_id"])
    if tt["creator_discord_id"] != user["discord_id"] and not crew:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Only the creator or crew can edit this.")
    fields = {k: v for k, v in body.model_dump(exclude_unset=True).items()
              if v is not None or k == "team_size"}
    if "course" in fields:
        auto = _pars_or_422(fields["course"].strip(), 18)
        fields["pars"] = ",".join(str(x) for x in auto)
    try:
        return await _enrich_altshot_tt(
            await db.update_altshot_tee_time(DB_PATH, tt_id, fields))
    except db.AltShotError as e:
        msg = str(e)
        if msg == "bad_team_size":
            detail = "team_size must be 2, 3, or 4."
        elif msg == "too_many":
            detail = ("A team already has more players than that roster"
                      " size.")
        else:
            detail = "Could not update this tee time."
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail)


@app.delete("/api/altshot-tee-times/{tt_id}")
async def delete_altshot_tee_time(tt_id: str, user: CurrentUser) -> dict:
    tt = await _altshot_or_404(tt_id)
    crew = await fetch_crew_status(user["discord_id"])
    if tt["creator_discord_id"] != user["discord_id"] and not crew:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Only the creator or crew can delete this.")
    await db.delete_altshot_tee_time(DB_PATH, tt_id)
    return {"ok": True}


@app.post("/api/altshot-tee-times/{tt_id}/join")
async def join_altshot_tee_time(tt_id: str, body: AltShotJoin,
                                user: CurrentUser) -> dict:
    tt = await _altshot_or_404(tt_id)
    try:
        return await _enrich_altshot_tt(await db.join_altshot_tee_time(
            DB_PATH, tt_id, user["discord_id"],
            extra_names=body.extra_names,
            team_id=body.team_id))
    except db.AltShotError as e:
        msg = str(e)
        if msg == "not_found":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                                detail="Alt-shot tee time not found.")
        if msg == "no_guests":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Only registered players can play 2-team alt-shot"
                       " rounds — no typed-in names.")
        if msg == "need_team":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Pick which team to play for.")
        detail = ("This team is full." if tt.get("team_size")
                  else "This tee time already has 2 teams.")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail=detail)


@app.post("/api/altshot-tee-times/{tt_id}/switch-team")
async def switch_altshot_team(tt_id: str, body: AltShotSwitch,
                              user: CurrentUser) -> dict:
    """Move to the other team of a 2-team tee time (before scoring)."""
    await _altshot_or_404(tt_id)
    try:
        return await _enrich_altshot_tt(await db.switch_altshot_team(
            DB_PATH, tt_id, user["discord_id"], body.team_id))
    except db.AltShotError as e:
        msg = str(e)
        if msg == "not_found":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                                detail="Alt-shot tee time or team not found.")
        if msg == "teams_locked":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Teams are locked once scoring has started.")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="That team is full.")


@app.post("/api/altshot-tee-times/{tt_id}/leave")
async def leave_altshot_tee_time(tt_id: str, user: CurrentUser) -> dict:
    await _altshot_or_404(tt_id)
    return await _enrich_altshot_tt(await db.leave_altshot_tee_time(
        DB_PATH, tt_id, user["discord_id"]))


@app.post("/api/altshot-tee-times/{tt_id}/teams/{team_id}/partner")
async def set_altshot_partner(tt_id: str, team_id: str,
                              body: AltShotPartnerUpdate,
                              user: CurrentUser) -> dict:
    """Set the manual partner name for a team. Any team member may set it."""
    team = await _altshot_team_or_404(tt_id, team_id)
    try:
        return await _enrich_altshot_tt(await db.set_altshot_partner_name(
            DB_PATH, team["id"], user["discord_id"], body.partner_name or ""))
    except db.AltShotError as e:
        msg = str(e)
        if msg == "not_found":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                                detail="Team not found.")
        if msg == "not_member":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail="Only team members can set the partner name.")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Could not update partner name.")


@app.patch("/api/altshot-tee-times/{tt_id}/teams/{team_id}")
async def update_altshot_team(tt_id: str, team_id: str,
                              body: AltShotTeamUpdate,
                              user: CurrentUser) -> dict:
    team = await _altshot_team_or_404(tt_id, team_id)
    tt = await _altshot_or_404(tt_id)
    if tt.get("max_teams") == 2 and tt.get("team_size"):
        # Fixed two teams: only the organizer or crew may edit teams
        # (move a player, remove a player). Returns the full tee
        # time since moves affect both teams.
        crew = await fetch_crew_status(user["discord_id"])
        if tt["creator_discord_id"] != user["discord_id"] and not crew:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only the organizer or crew can edit teams.")
        extras = [(n or "").strip() for n in (body.extra_names or [])]
        if any(extras):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Only registered players can play 2-team alt-shot"
                       " rounds — no typed-in names.")
        try:
            return await _enrich_altshot_tt(await db.manage_altshot_team(
                DB_PATH, tt_id, team_id,
                move_discord_id=body.move_discord_id,
                remove_discord_id=body.remove_discord_id))
        except db.AltShotError as e:
            msg = str(e)
            if msg == "not_found":
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Team not found.")
            if msg == "teams_locked":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Teams are locked once scoring has started.")
            if msg == "not_on_team":
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="That player isn't on a team in this tee time.")
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="That team is full.")
    await _altshot_team_guard(team, user)
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    try:
        await db.update_altshot_team(DB_PATH, team_id, fields)
    except db.AltShotError as e:
        if str(e) == "too_many":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="That would put more players on the team than the"
                       " roster allows.")
        if str(e) == "no_guests":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Only registered players can play 2-team alt-shot"
                       " rounds — no typed-in names.")
        raise
    tt = await _altshot_or_404(tt_id)
    for t in tt["teams"]:
        if t["id"] == team_id:
            return t
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                        detail="Team not found.")


@app.post("/api/altshot-tee-times/{tt_id}/teams/{team_id}/score")
async def submit_altshot_score(tt_id: str, team_id: str,
                               body: AltShotScoreSubmit,
                               user: CurrentUser) -> dict:
    team = await _altshot_team_or_404(tt_id, team_id)
    existing = await db.get_altshot_score(DB_PATH, team_id)
    if existing is not None:
        # Changing a submitted scorecard is mod/admin only —
        # tournament directors and team members may not do it.
        ok = await fetch_mod_admin_status(user["discord_id"])
        if ok is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Could not verify mod/admin status —"
                       " try again shortly.")
        if not ok:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only a mod or admin can change a submitted score.")
    else:
        await _altshot_team_guard(team, user)
    try:
        return await db.submit_altshot_score(DB_PATH, team_id, body.holes,
                                             user["discord_id"])
    except db.AltShotError as e:
        msg = str(e)
        if msg == "not_found":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                                detail="Team not found.")
        if msg == "needs_players":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Add at least 2 players to the team before"
                       " submitting a record.")
        if msg == "team_not_full":
            tt = await _altshot_or_404(tt_id)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"This team needs a full roster of"
                       f" {tt.get('team_size')} players before submitting"
                       " a record.")
        if msg == "teams_not_full":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Both teams need full rosters before either team"
                       " can submit a record.")
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Enter 18 hole scores (1-20 each).")


@app.delete("/api/altshot-tee-times/{tt_id}/teams/{team_id}/score")
async def delete_altshot_score(tt_id: str, team_id: str,
                               user: CurrentUser) -> dict:
    team = await _altshot_team_or_404(tt_id, team_id)
    # Deleting a submitted scorecard is mod/admin only — tournament
    # directors and team members may not do it.
    ok = await fetch_mod_admin_status(user["discord_id"])
    if ok is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify mod/admin status — try again shortly.")
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only a mod or admin can delete a submitted score.")
    await db.delete_altshot_score(DB_PATH, team_id)
    return {"ok": True}


def _altshot_setup_or_422(team_size: int, tee_position: str,
                          pin_position: str, wind_strength: str,
                          green_speed: str) -> tuple[str, str, str, str]:
    """Validate/normalize alt-shot record filters shared by the record
    endpoints."""
    if team_size not in (2, 3, 4):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="team_size must be 2, 3, or 4.")
    out = []
    for name, val, ok in (
            ("tee_position", tee_position, ("front", "middle", "back")),
            ("pin_position", pin_position, ("black", "white", "red")),
            ("wind_strength", wind_strength, ("low", "moderate", "severe")),
            ("green_speed", green_speed, ("veryfast", "pro"))):
        norm = (val or "").strip().lower()
        if norm not in ok:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Unknown {name} '{val}'.")
        out.append(norm)
    return tuple(out)  # type: ignore[return-value]


def _enrich_altshot_record(r: dict) -> dict:
    """Add structured per-player data (with Golf+ handles) to a record.

    Records only carry display_name_of-composed strings (no team_id), so
    the handle is split back out of the "Name (Golf+: handle)" suffix
    here. player_names/team_display are kept for Discord compatibility.
    """
    players = []
    for n in r.get("player_names", []):
        disp, handle = _split_name_handle(n)
        players.append({"discord_id": None, "display_name": disp,
                        "golfplus_handle": handle})
    return {**r, "players": players}


@app.get("/api/altshot-records")
async def altshot_records(user: CurrentUser, course: str, team_size: int,
                          tee_position: str = "back",
                          pin_position: str = "black",
                          wind_strength: str = "moderate",
                          green_speed: str = "pro") -> dict:
    tee, pin, wind, green = _altshot_setup_or_422(
        team_size, tee_position, pin_position, wind_strength, green_speed)
    records = await db.get_altshot_records(
        DB_PATH, course.strip(), team_size, tee_position=tee,
        pin_position=pin, wind_strength=wind, green_speed=green)
    return {"course": course.strip(), "team_size": team_size,
            "tee_position": tee, "pin_position": pin,
            "wind_strength": wind, "green_speed": green,
            "records": [_enrich_altshot_record(r) for r in records]}


@app.get("/api/altshot-records/summary")
async def altshot_records_summary(user: CurrentUser, team_size: int,
                                  tee_position: str = "back",
                                  pin_position: str = "black",
                                  wind_strength: str = "moderate",
                                  green_speed: str = "pro") -> dict:
    """One batched lookup: the best submitted alt-shot record per course
    for the given roster size and setup, keyed by course name. Used by
    the tee-time course picker."""
    tee, pin, wind, green = _altshot_setup_or_422(
        team_size, tee_position, pin_position, wind_strength, green_speed)
    records = await db.get_altshot_records_summary(
        DB_PATH, team_size, tee_position=tee, pin_position=pin,
        wind_strength=wind, green_speed=green)
    out = {}
    for course_name, r in records.items():
        players = []
        for part in (r.get("team_display") or "").split(" & "):
            part = part.strip()
            if not part:
                continue
            disp, handle = _split_name_handle(part)
            players.append({"discord_id": None, "display_name": disp,
                            "golfplus_handle": handle})
        out[course_name] = {**r, "players": players}
    return {"team_size": team_size, "tee_position": tee,
            "pin_position": pin, "wind_strength": wind,
            "green_speed": green, "records": out}


# --------------------------------------------------------------------------
# Match-play
# --------------------------------------------------------------------------
async def _enrich_matchplay_tt(tt: dict | None) -> dict | None:
    """Add structured per-side member data (with Golf+ handles) for the app.

    member_names/display_name stay as composed by display_name_of so
    Discord surfaces are untouched; the app recomposes side labels from
    the members array via golferDisplayName().
    """
    if tt is None:
        return None
    sides = []
    for s in tt.get("sides", []):
        s = dict(s)
        s["members"] = [await _player_with_handle(DB_PATH, pid)
                        for pid in s.get("member_discord_ids", [])]
        sides.append(s)
    tt = dict(tt)
    tt["sides"] = sides
    return tt


async def _matchplay_or_404(tt_id: str) -> dict:
    tt = await db.get_matchplay_tee_time(DB_PATH, tt_id)
    if tt is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Match-play tee time not found.")
    return await _enrich_matchplay_tt(tt)


async def _matchplay_member_guard(tt: dict, user: CurrentUser) -> None:
    """Any side member or crew may save/clear an in-progress score."""
    member_ids = await db.matchplay_member_ids(DB_PATH, tt["id"])
    if user["discord_id"] in member_ids:
        return
    crew = await fetch_crew_status(user["discord_id"])
    if not crew:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Only a match player or crew can do this.")


async def _require_mod_admin(user: CurrentUser) -> None:
    """Completed match-play scores are mod/admin only — tournament
    directors and players may not change them."""
    ok = await fetch_mod_admin_status(user["discord_id"])
    if ok is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify mod/admin status — try again shortly.")
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only a mod or admin can change a completed score.")


@app.get("/api/matchplay/tee-times")
async def list_matchplay_tee_times(user: CurrentUser) -> dict:
    tts = await db.list_matchplay_tee_times(DB_PATH)
    return {"tee_times": [await _enrich_matchplay_tt(tt) for tt in tts]}


@app.post("/api/matchplay/tee-times")
async def create_matchplay_tee_time(body: MatchPlayTeeTimeCreate,
                                    user: CurrentUser) -> dict:
    # Match-play cards are 18 holes, so 9-hole-only courses are refused.
    auto = _pars_or_422(body.course.strip(), 18)
    pars = ",".join(str(x) for x in auto)
    try:
        tt_id = await db.create_matchplay_tee_time(
            DB_PATH, user["discord_id"], body.label.strip(),
            body.course.strip(), pars, tee_position=body.tee_position,
            pin_position=body.pin_position, wind_strength=body.wind_strength,
            green_speed=body.green_speed, starts_at=body.starts_at.strip(),
            format=body.format, team_size=body.team_size or 1,
            notes=body.notes.strip(),
        )
    except db.MatchPlayError as e:
        msg = str(e)
        if msg == "bad_format":
            detail = "format must be 'single' or 'bestball'."
        elif msg == "bad_team_size":
            detail = ("team_size must be 1 for single match play and 2-4"
                      " for best-ball match play.")
        else:
            detail = "Could not create this match-play tee time."
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail)
    return await _matchplay_or_404(tt_id)


@app.get("/api/matchplay/tee-times/{tt_id}")
async def get_matchplay_tee_time(tt_id: str, user: CurrentUser) -> dict:
    return await _matchplay_or_404(tt_id)


@app.patch("/api/matchplay/tee-times/{tt_id}")
async def update_matchplay_tee_time(tt_id: str, body: MatchPlayTeeTimeUpdate,
                                    user: CurrentUser) -> dict:
    tt = await _matchplay_or_404(tt_id)
    crew = await fetch_crew_status(user["discord_id"])
    if tt["creator_discord_id"] != user["discord_id"] and not crew:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Only the creator or crew can edit this.")
    fields = {k: v for k, v in body.model_dump(exclude_unset=True).items()
              if v is not None}
    if "course" in fields:
        auto = _pars_or_422(fields["course"].strip(), 18)
        fields["pars"] = ",".join(str(x) for x in auto)
    return await _enrich_matchplay_tt(
        await db.update_matchplay_tee_time(DB_PATH, tt_id, fields))


@app.delete("/api/matchplay/tee-times/{tt_id}")
async def delete_matchplay_tee_time(tt_id: str, user: CurrentUser) -> dict:
    tt = await _matchplay_or_404(tt_id)
    crew = await fetch_crew_status(user["discord_id"])
    if tt["creator_discord_id"] != user["discord_id"] and not crew:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Only the creator or crew can delete this.")
    await db.delete_matchplay_tee_time(DB_PATH, tt_id)
    return {"ok": True}


@app.post("/api/matchplay/tee-times/{tt_id}/join")
async def join_matchplay_tee_time(tt_id: str, body: MatchPlayJoin,
                                  user: CurrentUser) -> dict:
    await _matchplay_or_404(tt_id)
    try:
        return await _enrich_matchplay_tt(await db.join_matchplay_tee_time(
            DB_PATH, tt_id, user["discord_id"], body.side_number))
    except db.MatchPlayError as e:
        msg = str(e)
        if msg == "not_found":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                                detail="Match-play tee time not found.")
        if msg == "already_in":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="You are already in this match.")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="That side is full.")


@app.post("/api/matchplay/tee-times/{tt_id}/leave")
async def leave_matchplay_tee_time(tt_id: str, user: CurrentUser) -> dict:
    await _matchplay_or_404(tt_id)
    return await _enrich_matchplay_tt(await db.leave_matchplay_tee_time(
        DB_PATH, tt_id, user["discord_id"]))


@app.get("/api/matchplay/tee-times/{tt_id}/score")
async def get_matchplay_score(tt_id: str, user: CurrentUser) -> dict:
    await _matchplay_or_404(tt_id)
    score = await db.matchplay_score_json(DB_PATH, tt_id)
    return {"score": score}


@app.put("/api/matchplay/tee-times/{tt_id}/score")
async def save_matchplay_score(tt_id: str, body: MatchPlayScoreSave,
                               user: CurrentUser) -> dict:
    tt = await _matchplay_or_404(tt_id)
    existing = await db.get_matchplay_score(DB_PATH, tt_id)
    if existing is not None and existing["status"] == "completed":
        # Changing a completed match is mod/admin only — tournament
        # directors and players may not do it.
        await _require_mod_admin(user)
    else:
        await _matchplay_member_guard(tt, user)
    try:
        score = await db.save_matchplay_score(
            DB_PATH, tt_id, body.hole_results, user["discord_id"])
    except db.MatchPlayError as e:
        msg = str(e)
        if msg == "not_found":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                                detail="Match-play tee time not found.")
        if msg == "sides_not_full":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Both sides must be full before scoring can start.")
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Send 18 hole results: 1 (side 1 wins), -1 (side 2"
                   " wins), 0 (halved), or null (not played).")
    return {"score": score}


@app.delete("/api/matchplay/tee-times/{tt_id}/score")
async def delete_matchplay_score(tt_id: str, user: CurrentUser) -> dict:
    tt = await _matchplay_or_404(tt_id)
    existing = await db.get_matchplay_score(DB_PATH, tt_id)
    if existing is not None and existing["status"] == "completed":
        # Clearing a completed match is mod/admin only.
        await _require_mod_admin(user)
    else:
        await _matchplay_member_guard(tt, user)
    try:
        await db.delete_matchplay_score(DB_PATH, tt_id)
    except db.MatchPlayError as e:
        if str(e) == "not_found":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                                detail="Match-play tee time not found.")
        raise
    return {"ok": True}


@app.get("/api/matchplay/records")
async def matchplay_records(user: CurrentUser, format: str) -> dict:
    fmt = (format or "").strip().lower()
    if fmt not in ("single", "bestball"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown format '{format}'.")
    records = await db.get_matchplay_records(DB_PATH, fmt)
    out = []
    for r in records:
        p = await db.get_player(DB_PATH, r["discord_id"])
        out.append({
            **r,
            "golfplus_handle": p.get("golfplus_handle") if p else None,
        })
    return {"format": fmt, "records": out}


# --------------------------------------------------------------------------
# Leaderboard
# --------------------------------------------------------------------------
@app.get("/api/tournaments/{tournament_id}/leaderboard")
async def leaderboard(tournament_id: int, user: CurrentUser) -> dict:
    t = await _tournament_or_404(tournament_id)
    await _ensure_handicap_locks(t)
    pars = _parse_pars(t.get("pars"))
    rounds = await db.list_rounds(DB_PATH, t["id"])
    base = {
        "scoring_mode": await db.tournament_scoring_mode(DB_PATH, t["id"]),
        "tournament_id": t["id"],
        "name": t["name"],
        "format": t["format"],
        "holes": t["holes"],
        "course": t["course"],
        "status": t["status"],
        "settings": sl.format_settings(t),
        "num_rounds": len(rounds) or 1,
        "rounds": [
            {
                "round_number": r["round_number"],
                "tee_position": r["tee_position"],
                "pin_position": r["pin_position"],
                "wind_strength": r["wind_strength"],
                "start_date": r.get("start_date"),
                "end_date": r.get("end_date"),
                # Effective per-round format: the round's own when set
                # (Mixed tournaments), else the tournament's.
                "format": r.get("format") or t["format"],
                # Effective per-round course/pars, same resolution as
                # the tournament JSON.
                "course": r.get("course") or t["course"],
                "pars": _parse_pars(r.get("pars") or t.get("pars")),
            }
            for r in rounds
        ],
    }
    fmt = t["format"]
    if fmt == "stroke":
        # Same ranking helpers the bot uses (lr._stroke_ranked aggregates
        # verified cards across rounds; to_par is the cumulative value).
        # Live in-progress cards are included so the board moves hole by hole.
        # include_dnf so a DNF row can still show the rounds that
        # player did play (Cayden 2026-12-14); they are partitioned
        # straight back out below, so the standings and the pending
        # list are exactly what the default call returns.
        ranked, pending = await lr._stroke_ranked(
            DB_PATH, t, include_in_progress=True, include_dnf=True)
        # Players who missed a closed round: shown in a DNF section, never
        # ranked (and excluded from season points via the ranked filter).
        dnf = await lr.dnf_rows(DB_PATH, t)
        dnf_keys = {(d.get("player_discord_id"), d.get("placeholder_id"))
                    for d in dnf}
        dnf_played = {
            (c.get("player_discord_id"), c.get("placeholder_id")): c
            for c in ranked
            if (c.get("player_discord_id"),
                c.get("placeholder_id")) in dnf_keys}
        ranked = [c for c in ranked
                  if (c.get("player_discord_id"),
                      c.get("placeholder_id")) not in dnf_keys]
        pending = [c for c in pending
                   if (c.get("player_discord_id"), None) not in dnf_keys]
        comparison = (
            await _comparison_nets(t)
            if base["scoring_mode"] == "standard"
            and await db.squabbit_net_official(DB_PATH, t) else {})
        base["comparison"] = bool(comparison) or (
            base["scoring_mode"] == "standard"
            and t.get("league") == "ggaccessible"
            and await db.squabbit_net_official(DB_PATH, t)
            and not db.tournament_is_historical(t))

        # Golf+ handles for the app's handle-first display rule. Fetched
        # here (api layer) rather than in leaderboard_render, which is
        # shared with the Discord bot and must stay untouched.
        handle_by_pid: dict[str, str | None] = {}
        for c in list(ranked) + list(pending) + list(dnf):
            pid = c.get("player_discord_id")
            if pid and pid not in handle_by_pid:
                p = await db.get_player(DB_PATH, pid)
                handle_by_pid[pid] = p.get("golfplus_handle") if p else None

        def _row(i: int, c: dict, verified: bool) -> dict:
            tp = c.get("to_par")
            if tp is None:
                tp = sl.to_par(c["total"], pars)
            live_rounds = [d for d in c.get("rounds", [])
                           if d.get("status") == "in_progress"]
            return {
                "position": i,
                "discord_id": c["player_discord_id"],
                "display_name": c.get("name")
                or db.display_name_of(None, c.get("player_discord_id") or "?"),
                "golfplus_handle": handle_by_pid.get(
                    c.get("player_discord_id")),
                "placeholder_id": c.get("placeholder_id"),
                "is_placeholder": bool(c.get("is_placeholder")),
                "total": c["total"],
                "gross_total": c.get("gross_total"),
                # Official handicap in handicap mode; beside the
                # shadow comparison net, the locked league handicap
                # it was measured with (2026-12-16).
                "handicap": c.get("handicap") if c.get("handicap") is not None
                else comparison.get(c.get("player_discord_id"), {})
                .get("handicap"),
                "comparison_net_to_par": (
                    comparison.get(c.get("player_discord_id"), {})
                    .get("to_par")),
                "comparison_rounds": (
                    comparison.get(c.get("player_discord_id"), {})
                    .get("rounds")),
                "to_par": tp,
                "to_par_display": sl.format_to_par(tp),
                "status": "verified" if verified else c["status"],
                "on_course": bool(c.get("on_course")),
                "thru": (max(d.get("thru", 0) for d in live_rounds)
                         if live_rounds else None),
                "rounds_played": c.get("rounds_played", 1),
                "rounds": c.get("rounds", []),
            }

        async def _pending_row(c: dict) -> dict:
            player = await db.get_player(DB_PATH, c["player_discord_id"])
            return _row(
                0,
                {**c,
                 "name": db.display_name_of(player, c["player_discord_id"])},
                False,
            )

        def _dnf_row(d: dict) -> dict:
            # The rounds this player did play, in the same per-round
            # cells the standings carry, so the app's round columns
            # and tappable cards work in the DNF section too. A DNF
            # with nothing counted gets a dash cell per round.
            played = dnf_played.get(
                (d.get("player_discord_id"), d.get("placeholder_id")), {})
            return {
                "discord_id": d["player_discord_id"],
                "display_name": d["name"],
                "golfplus_handle": handle_by_pid.get(
                    d.get("player_discord_id")),
                "placeholder_id": d.get("placeholder_id"),
                "is_placeholder": bool(d.get("is_placeholder")),
                "missed_round": d["missed_round"],
                "status": "dnf",
                "total": played.get("total"),
                "gross_total": played.get("gross_total"),
                "handicap": played.get("handicap")
                if played.get("handicap") is not None
                else comparison.get(d.get("player_discord_id"), {})
                .get("handicap"),
                "comparison_net_to_par": (
                    comparison.get(d.get("player_discord_id"), {})
                    .get("to_par")),
                "comparison_rounds": (
                    comparison.get(d.get("player_discord_id"), {})
                    .get("rounds")),
                "to_par": played.get("to_par"),
                "to_par_display": sl.format_to_par(played.get("to_par")),
                "on_course": bool(played.get("on_course")),
                "rounds_played": played.get("rounds_played", 0),
                "rounds": played.get("rounds") or [
                    {"round_number": r["round_number"], "total": None,
                     "to_par": None, "status": "not_started", "thru": 0}
                    for r in rounds],
            }

        return {
            **base,
            "standings": [_row(i, c, True)
                          for i, c in enumerate(ranked, 1)],
            "pending": [await _pending_row(c) for c in pending],
            "dnf": [_dnf_row(d) for d in dnf],
        }
    if fmt in ("best_ball", "alt_shot", "scramble", "mixed"):
        # Same ranking the bot uses (lr._team_rows aggregates per round,
        # then sums; to_par is the cumulative value). Live in-progress
        # cards are included so the board moves hole by hole.
        rows, scoreless = await lr._team_rows(
            DB_PATH, t, include_in_progress=True)
        standings = []
        for i, r in enumerate(rows, 1):
            team_members = await db.get_team_members(DB_PATH, r["team_id"])
            member_json = []
            for m in team_members:
                p = await db.get_player(DB_PATH, m["discord_id"])
                member_json.append({
                    "discord_id": m["discord_id"],
                    "display_name": m["display_name"],
                    "golfplus_handle": (p.get("golfplus_handle")
                                        if p else None),
                })
            for ph in await db.get_team_placeholders(DB_PATH, r["team_id"]):
                member_json.append({
                    "discord_id": None,
                    "display_name": ph["placeholder_name"],
                    "golfplus_handle": ph["placeholder_name"],
                    "is_placeholder": True})
            standings.append(
                {
                    "position": i,
                    "team_id": r["team_id"],
                    "team_name": r["name"],
                    "total": r["total"],
                    "to_par": r["to_par"]
                    if r["to_par"] is not None
                    else sl.to_par(r["total"], pars),
                    "to_par_display": sl.format_to_par(
                        r["to_par"]
                        if r["to_par"] is not None
                        else sl.to_par(r["total"], pars)
                    ),
                    "players": r["members"],
                    "members": member_json,
                    "pending": r["pending"],
                    "on_course": bool(r.get("on_course")),
                    "thru": (max((d.get("thru", 0)
                                  for d in r["rounds"]
                                  if d.get("status") == "in_progress"),
                                 default=None)),
                    "rounds_played": r["rounds_played"],
                    "rounds": r["rounds"],
                }
            )
        return {**base, "standings": standings, "no_scores_yet": scoreless}
    if fmt == "match":
        matches = await db.list_matches(DB_PATH, t["id"], status="confirmed")
        records = sl.rank_match_records(sl.match_records(matches))
        standings = []
        for i, (pid, rec) in enumerate(records, 1):
            player = await db.get_player(DB_PATH, pid)
            standings.append(
                {
                    "position": i,
                    "discord_id": pid,
                    "display_name": db.display_name_of(player, pid),
                    "golfplus_handle": player.get("golfplus_handle")
                    if player else None,
                    "wins": rec["w"],
                    "losses": rec["l"],
                    "ties": rec["t"],
                }
            )
        return {**base, "standings": standings}
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=f"Unknown tournament format: {fmt}",
    )


# --------------------------------------------------------------------------
# Leaderboard scorecard (read-only, Cayden 2026-12-14; admin editing
# of app cards added 2026-12-30 through the same resolver)
#
# Tapping a round score on a tournament leaderboard opens that round's
# card. One composite endpoint, resolved through the very same ranking
# helpers the leaderboard uses (lr._stroke_ranked / lr._team_rows), so
# format, roster, and app-vs-Squabbit priority can never drift from the
# board: a round with no counted score there has no card here either,
# which is also what keeps hidden cards hidden (a Teams card still
# awaiting verification, a GGAccessible app-only gross card, a live
# handicap partial). Fetched lazily on tap — holes never ride the
# leaderboard's 30s poll.
#
# The response is built from a whitelist, never from a card row: no
# tracked shots, hole times, witness names or ids, tee-time ids,
# submitted/verified-by, or timestamps ever leave here. Holes are
# never invented — a Squabbit score has no hole-by-hole card, and the
# sheet says so.
# --------------------------------------------------------------------------
_SQUABBIT_CARD_NOTE = "Squabbit score, no hole-by-hole card in the app"


def _card_not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"code": "leaderboard_card_not_found",
                "message": "No posted score for that round."})


def _public_official(cell: dict) -> dict:
    """The leaderboard cell behind the tap, whitelisted (the imported
    score's row id, for one, stays server-side)."""
    return {k: cell.get(k) for k in (
        "total", "to_par", "status", "thru", "source", "gross_total",
        "handicap_strokes", "handicap", "adjusted_par", "partial",
        "posted", "roster_size")}


def _public_card_shell(kind: str, display_name: str,
                       golfplus_handle: str | None = None,
                       is_placeholder: bool = False,
                       label: str | None = None) -> dict:
    return {
        "kind": kind,  # app | squabbit | missing
        "display_name": display_name,
        "golfplus_handle": golfplus_handle,
        "is_placeholder": bool(is_placeholder),
        "label": label,
        "status": None,
        "scores": None,
        "thru": 0,
        "total": None,
        "to_par": None,
        "out_total": None,
        "in_total": None,
        "handicap": None,
        "note": None,
    }


def _public_app_card(card: dict, pars: list[int] | None, display_name: str,
                     golfplus_handle: str | None = None,
                     is_placeholder: bool = False,
                     label: str | None = None,
                     handicap: dict | None = None) -> dict:
    """One app card as the public sheet sees it: holes and golf sums.

    To-par is against the pars of the holes actually entered (a live
    partial through 7 is never measured against all 18 — that is why
    _card_json's whole-card to-par is not reused here)."""
    try:
        scores = json.loads(card["holes_json"])
    except (ValueError, TypeError):
        scores = []
    scores = [s if isinstance(s, int) else None for s in scores]
    entered = [s for s in scores if s is not None]
    to_par = None
    if pars and len(pars) == len(scores) and entered:
        to_par = sum(entered) - sum(p for p, s in zip(pars, scores)
                                    if s is not None)

    def _nine(part: list) -> int | None:
        got = [s for s in part if s is not None]
        return sum(got) if got else None

    out = _public_card_shell("app", display_name, golfplus_handle,
                             is_placeholder, label)
    out.update({
        # A pending solo card still waiting on its witness says so;
        # who the witness is never does.
        "status": ("awaiting_witness"
                   if card["status"] == "pending"
                   and card.get("awaiting_witness")
                   else card["status"]),
        "scores": scores,
        "thru": len(entered),
        "total": sum(entered) if entered else None,
        "to_par": to_par,
        "out_total": _nine(scores[:9]),
        "in_total": _nine(scores[9:]) if len(scores) > 9 else None,
        "handicap": handicap,
    })
    return out


def _public_squabbit_card(cell: dict, display_name: str,
                          golfplus_handle: str | None = None,
                          is_placeholder: bool = False) -> dict:
    out = _public_card_shell("squabbit", display_name, golfplus_handle,
                             is_placeholder)
    out.update({"status": "squabbit", "thru": cell.get("thru") or 0,
                "total": cell.get("total"), "to_par": cell.get("to_par"),
                "note": _SQUABBIT_CARD_NOTE})
    return out


async def _latest_solo_card(tournament_id: int, pid: str,
                            round_number: int) -> dict | None:
    """The card lr._stroke_ranked ranked for this player/round: the
    latest by submission, picked the same way it picks."""
    latest = None
    for c in sorted(await db.get_scorecards(DB_PATH, tournament_id),
                    key=lambda c: c["submitted_at"]):
        if (c["player_discord_id"] == pid
                and (c.get("round_number") or 1) == round_number):
            latest = c
    return latest


async def _resolve_leaderboard_card(
        t: dict, round_number: int,
        discord_id: str | None, placeholder_id: int | None,
        team_id: int | None,
        is_admin: bool) -> tuple[dict, list[dict | None]]:
    """Resolve one leaderboard tap to (sheet payload, raw cards).

    The payload is the public sheet the GET returns; ``raw cards`` is
    a parallel list holding the scorecard row behind each public card
    — None for Squabbit and missing cards, which have no holes. The
    admin edit endpoint (Cayden 2026-12-30) corrects exactly the rows
    resolved here, so what an admin sees on the sheet is what the
    edit lands on, never a drifted second lookup. 404 whenever the
    leaderboard shows no counted score for that round — unplayed,
    hidden pending Teams card, app-only gross in GGAccessible, live
    handicap partial, match play — so this can never surface a card
    the board itself keeps back. DNF players keep the rounds they
    played.
    """
    await _ensure_handicap_locks(t)
    rounds = await db.list_rounds(DB_PATH, t["id"])
    rnd = next((r for r in rounds
                if r["round_number"] == round_number), None)
    if rnd is None:
        raise _card_not_found()
    pars = _parse_pars(rnd.get("pars") or t.get("pars"))
    base = {
        "tournament_name": t["name"],
        "round_number": round_number,
        "format": db.effective_round_format(t, rnd),
        "scoring_mode": await db.tournament_scoring_mode(DB_PATH, t["id"]),
        "course": rnd.get("course") or t["course"],
        "holes": t["holes"],
        # Admin editing (Cayden 2026-12-30): the sheet offers an
        # editor only when the viewer is an admin, and an old
        # tournament (completed, or past its end date Pacific) makes
        # the app confirm before the editor opens.
        "can_edit": bool(is_admin),
        "tournament_finished": sl.tournament_position(t) == "PAST",
        "pars": pars,
        "setup": {
            "tee_position": rnd["tee_position"],
            "pin_position": rnd["pin_position"],
            "wind_strength": rnd["wind_strength"],
            "green_speed": t["green_speed"],
            "label": sl.format_settings(
                {**rnd, "green_speed": t["green_speed"]}),
        },
    }
    fmt = t["format"]
    if fmt == "stroke":
        if team_id is not None:
            raise _card_not_found()
        ranked, _ = await lr._stroke_ranked(
            DB_PATH, t, include_in_progress=True, include_dnf=True)
        entry = next(
            (c for c in ranked
             if (c.get("player_discord_id") == discord_id
                 if discord_id is not None
                 else c.get("placeholder_id") == placeholder_id)), None)
        cell = next((d for d in (entry or {}).get("rounds", [])
                     if d["round_number"] == round_number), None)
        if entry is None or cell is None or cell.get("total") is None:
            raise _card_not_found()
        pid = entry.get("player_discord_id")
        player = await db.get_player(DB_PATH, pid) if pid else None
        handle = player.get("golfplus_handle") if player else None
        name = entry["name"]
        placeholder = bool(entry.get("is_placeholder"))
        if cell["status"] == "squabbit":
            # Squabbit is official and carries no holes. The one
            # exception to the short sheet: a submitted app card also
            # exists (GGAccessible, where the gross card never ranks
            # against the net) — show it, labelled as the player's
            # own app card beside the official Squabbit net. A live
            # partial is not a posted card and stays back.
            card = (await _latest_solo_card(t["id"], pid, round_number)
                    if pid else None)
            if card is not None and card["status"] in ("pending", "verified"):
                cards = [_public_app_card(
                    card, pars, name, handle, placeholder,
                    label="Player's app card")]
                raws = [card]
            else:
                cards = [_public_squabbit_card(cell, name, handle,
                                               placeholder)]
                raws = [None]
        else:
            card = (await _latest_solo_card(t["id"], pid, round_number)
                    if pid else None)
            if card is None or card["status"] != cell["status"]:
                raise _card_not_found()
            handicap = None
            if cell.get("gross_total") is not None:
                handicap = {
                    "gross_total": cell["gross_total"],
                    "strokes": cell.get("handicap_strokes"),
                    "net_total": cell["total"],
                    "net_to_par": cell.get("to_par"),
                    "handicap": cell.get("handicap"),
                    "adjusted_par": cell.get("adjusted_par"),
                }
            cards = [_public_app_card(card, pars, name, handle, placeholder,
                                      handicap=handicap)]
            raws = [card]
        return ({**base,
                 "subject": {"kind": "placeholder" if placeholder
                             else "player",
                             "display_name": name,
                             "golfplus_handle": handle,
                             "is_placeholder": placeholder},
                 "official": _public_official(cell), "cards": cards}, raws)
    if fmt in ("best_ball", "alt_shot", "scramble", "mixed"):
        rows, _ = await lr._team_rows(DB_PATH, t, include_in_progress=True)
        if team_id is None and (discord_id is not None
                                or placeholder_id is not None):
            # A player tap from the native Singles board (Cayden
            # 2026-12-18): resolve the player's team from the same
            # _team_rows member cells. A strokeplay round returns
            # that player's own card; any other round falls through
            # to the team's card below (a scramble tap is the shared
            # team card, exactly like a team-row tap).
            def _member_matches(m: dict) -> bool:
                if discord_id is not None:
                    return m.get("discord_id") == discord_id
                return m.get("placeholder_id") == placeholder_id

            found_row = found_cell = found_member = None
            for r in rows:
                for d in r.get("rounds", []):
                    if d.get("format") != "strokeplay":
                        continue
                    m = next((mm for mm in d.get("member_scores", [])
                              if _member_matches(mm)), None)
                    if m is not None:
                        found_row, found_member = r, m
                        if d["round_number"] == round_number:
                            found_cell = d
                        break
                if found_row is not None:
                    break
            if found_row is None:
                raise _card_not_found()
            if found_cell is not None:
                if found_member.get("total") is None:
                    raise _card_not_found()
                member_pars = pars
                member_player = (
                    await db.get_player(
                        DB_PATH, found_member.get("discord_id"))
                    if found_member.get("discord_id") else None)
                member_handle = (
                    member_player.get("golfplus_handle")
                    if member_player else
                    found_member["display_name"]
                    if found_member.get("is_placeholder") else None)
                if found_member["status"] == "squabbit":
                    cards = [_public_squabbit_card(
                        found_member, found_member["display_name"],
                        member_handle,
                        bool(found_member.get("is_placeholder")))]
                    raws = [None]
                else:
                    card = (await db.get_latest_player_card(
                        DB_PATH, t["id"], found_member.get("discord_id"),
                        round_number)
                        if found_member.get("discord_id") else None)
                    if (card is None
                            or card["status"] != found_member["status"]):
                        raise _card_not_found()
                    cards = [_public_app_card(
                        card, member_pars, found_member["display_name"],
                        member_handle,
                        bool(found_member.get("is_placeholder")))]
                    raws = [card]
                return ({
                    **base,
                    "format": "strokeplay",
                    "subject": {
                        "kind": ("placeholder"
                                 if found_member.get("is_placeholder")
                                 else "player"),
                        "display_name": found_member["display_name"],
                        "golfplus_handle": member_handle,
                        "is_placeholder": bool(
                            found_member.get("is_placeholder")),
                    },
                    "official": _public_official(found_member),
                    "cards": cards,
                }, raws)
            team_id = found_row["team_id"]
        if team_id is None:
            raise _card_not_found()
        row = next((r for r in rows if r["team_id"] == team_id), None)
        cell = next((d for d in (row or {}).get("rounds", [])
                     if d["round_number"] == round_number), None)
        if row is None or cell is None or cell.get("total") is None:
            raise _card_not_found()
        rfmt = cell.get("format") or base["format"]
        base["format"] = rfmt
        team_name = row["name"]

        async def _member_card(pid, name, placeholder, member_cell):
            """One roster slot's card, or a dashed missing one, as a
            (public, raw) pair — raw is the scorecard row behind an
            app card, None for Squabbit/missing. A slot the board
            counted nothing for (not posted, or a Teams card still
            awaiting verification) is missing here too — its holes
            and score stay hidden."""
            player = await db.get_player(DB_PATH, pid) if pid else None
            handle = (player.get("golfplus_handle") if player
                      else name if placeholder else None)
            if member_cell is None or member_cell.get("total") is None:
                return (_public_card_shell("missing", name, handle,
                                           placeholder), None)
            if member_cell["status"] == "squabbit":
                return (_public_squabbit_card(member_cell, name, handle,
                                              placeholder), None)
            card = (await db.get_latest_player_card(
                        DB_PATH, t["id"], pid, round_number)
                    if pid else None)
            if card is None or card["status"] != member_cell["status"]:
                return (_public_card_shell("missing", name, handle,
                                           placeholder), None)
            return (_public_app_card(card, pars, name, handle,
                                     placeholder), card)

        if rfmt == "strokeplay":
            # GGA Teams singles: all three players together, a
            # missing one dashed, in the board's own roster order.
            pairs = [await _member_card(m.get("discord_id"),
                                        m["display_name"],
                                        bool(m.get("is_placeholder")), m)
                     for m in cell.get("member_scores", [])]
            cards = [p for p, _ in pairs]
            raws = [r for _, r in pairs]
        elif rfmt == "best_ball":
            # The counted member cards behind the per-hole best:
            # verified, or live with holes entered. Pending stays
            # hidden, exactly as _team_rows counts it.
            cards = []
            raws = []
            for m in await db.get_team_members(DB_PATH, team_id):
                card = await db.get_latest_player_card(
                    DB_PATH, t["id"], m["discord_id"], round_number)
                counted = card is not None and (
                    card["status"] == "verified"
                    or (card["status"] == "in_progress"
                        and lr._holes_played(card) > 0))
                public, raw = await _member_card(
                    m["discord_id"], m["display_name"], False,
                    {"total": card["total"], "status": card["status"]}
                    if counted else None)
                cards.append(public)
                raws.append(raw)
            for ph in await db.get_team_placeholders(DB_PATH, team_id):
                cards.append(_public_card_shell(
                    "missing", ph["placeholder_name"],
                    ph["placeholder_name"], True))
                raws.append(None)
        elif cell["status"] == "squabbit":
            cards = [_public_squabbit_card(cell, team_name)]
            raws = [None]
        else:
            # Scramble / alt-shot: the one shared team card.
            card = await db.get_latest_team_card(
                DB_PATH, t["id"], team_id, round_number, shared_only=True)
            if card is None or card["status"] != cell["status"]:
                raise _card_not_found()
            cards = [_public_app_card(card, pars, team_name)]
            raws = [card]
        return ({**base,
                 "subject": {"kind": "team", "display_name": team_name,
                             "golfplus_handle": None,
                             "is_placeholder": False},
                 "official": _public_official(cell), "cards": cards}, raws)
    # Match play has no round scores to tap.
    raise _card_not_found()


def _check_card_selector(discord_id, placeholder_id, team_id) -> None:
    if sum(x is not None
           for x in (discord_id, placeholder_id, team_id)) != 1:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "one_selector_required",
                    "message": "Pick exactly one player, placeholder, "
                               "or team."})


@app.get("/api/tournaments/{tournament_id}/rounds/{round_number}"
         "/leaderboard-card")
async def leaderboard_card(tournament_id: int, round_number: int,
                           user: CurrentUser,
                           discord_id: str | None = None,
                           placeholder_id: int | None = None,
                           team_id: int | None = None) -> dict:
    """Read-only scorecard behind one leaderboard round score.

    Exactly one selector: ``discord_id`` / ``placeholder_id`` for a
    stroke board, ``team_id`` for a team board. The payload carries
    ``can_edit`` (the viewer is an admin) and ``tournament_finished``
    so the sheet can offer the admin editor — with a confirmation
    first on an old tournament — without a second round trip.
    """
    _check_card_selector(discord_id, placeholder_id, team_id)
    t = await _tournament_or_404(tournament_id)
    is_admin = await fetch_admin_status(user["discord_id"]) is True
    payload, _ = await _resolve_leaderboard_card(
        t, round_number, discord_id, placeholder_id, team_id, is_admin)
    return payload


class LeaderboardCardEdit(BaseModel):
    """Admin correction of one card on a leaderboard sheet: the same
    selectors as the GET, the index of the card within the sheet (a
    Teams singles sheet shows several), the new hole scores, and the
    scores the sheet showed when the editor opened — a mismatch means
    the card moved underneath the admin, and the edit is refused
    rather than applied to the wrong card."""

    discord_id: str | None = None
    placeholder_id: int | None = None
    team_id: int | None = None
    card_index: int = Field(default=0, ge=0)
    scores: list[int | None]
    expected_scores: list[int | None] | None = None

    @field_validator("scores", "expected_scores")
    @classmethod
    def _scores_in_range(cls, v):
        if v is None:
            return v
        for s in v:
            if s is None:
                continue
            if not isinstance(s, int) or isinstance(s, bool) \
                    or not 1 <= s <= 15:
                raise ValueError(
                    f"Score {s} is out of range — holes are scored 1-15.")
        return v


@app.put("/api/tournaments/{tournament_id}/rounds/{round_number}"
         "/leaderboard-card")
async def edit_leaderboard_card(tournament_id: int, round_number: int,
                                body: LeaderboardCardEdit,
                                user: AdminUser) -> dict:
    """Admin-only correction of one app card behind a leaderboard
    score (Cayden 2026-12-30). The card is resolved through the very
    same path as the read-only sheet, so the edit lands on the card
    the board counts. Only holes/total change — the card keeps its
    status and place, and every derived number (totals, to-par, net)
    is recomputed from the holes at read time. On a completed
    tournament that means the tournament leaderboard moves but
    season points and purse payouts, locked in at completion, do
    not. Squabbit scores have no holes and no edit path here — the
    Squabbit admin tools own those."""
    _check_card_selector(body.discord_id, body.placeholder_id,
                         body.team_id)
    t = await _tournament_or_404(tournament_id)
    payload, raws = await _resolve_leaderboard_card(
        t, round_number, body.discord_id, body.placeholder_id,
        body.team_id, True)
    cards = payload["cards"]
    if body.card_index >= len(cards):
        raise _card_not_found()
    public = cards[body.card_index]
    raw = raws[body.card_index]
    if public["kind"] == "squabbit":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "squabbit_no_holes",
                    "message": "Squabbit scores have no hole-by-hole "
                               "card in the app — correct them from "
                               "the Squabbit admin tools."})
    if raw is None:
        raise _card_not_found()
    if len(body.scores) != t["holes"]:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Expected {t['holes']} hole scores but got "
                   f"{len(body.scores)}.")
    if raw["status"] in ("pending", "verified") \
            and any(s is None for s in body.scores):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "scorecard_incomplete",
                    "message": "A posted card stays complete — every "
                               "hole needs a score."})
    if body.expected_scores is not None:
        try:
            current = json.loads(raw["holes_json"])
        except (ValueError, TypeError):
            current = []
        current = [s if isinstance(s, int) else None for s in current]
        if list(body.expected_scores) != current:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "card_changed",
                        "message": "That card changed since you "
                                   "opened it — reopen it to see the "
                                   "latest scores."})
    await db.update_scorecard_holes(DB_PATH, raw["id"], body.scores)
    payload, _ = await _resolve_leaderboard_card(
        t, round_number, body.discord_id, body.placeholder_id,
        body.team_id, True)
    return payload


# --------------------------------------------------------------------------
# Native GGA Teams boards (Cayden 2026-12-18)
#
# The Discord bot's Scoreboard / Singles / Standings boards, computed
# by src/teams_boards.py from the app's own scores (the leaderboard's
# helpers, so app cards win over Squabbit imports) for the Flutter
# app to draw natively. One payload carries all three boards so
# they can never disagree with each other. Corrections — a week's
# matchups, the seeded Week 1 historical finals, missing-player
# penalties — are admin-editable per season/week and stored in
# teams_board_config over the defaults in src/teams_boards.py.
# --------------------------------------------------------------------------
@app.get("/api/tournaments/{tournament_id}/teams-boards")
async def teams_boards_payload(tournament_id: int,
                               user: CurrentUser) -> dict:
    t = await _tournament_or_404(tournament_id)
    if t.get("league") != "gga_teams":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "teams_boards_unavailable",
                    "message": "Teams boards are for GGA Teams events."})
    return await teams_boards.compute_boards(DB_PATH, t)


class TeamsBoardConfigUpdate(BaseModel):
    """One week's board correction. ``matchups`` replaces the
    week's pairings (six pairings, each team exactly once);
    ``historical_finals`` replaces the week's seeded record-only
    finals (or null clears the seed); ``penalties`` replaces the
    week's missing-player penalties (or null clears them). Fields
    left out are untouched."""

    week: int
    matchups: list[list[str]] | None = None
    historical_finals: dict[str, int] | None = None
    penalties: dict[str, dict[str, int]] | None = None


async def _teams_season_or_404(tournament_id: int) -> tuple[dict, dict]:
    t = await _tournament_or_404(tournament_id)
    if t.get("league") != "gga_teams":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "teams_boards_unavailable",
                    "message": "Teams boards are for GGA Teams events."})
    seasons = await db.get_seasons_for_tournament(
        DB_PATH, t["id"], status=None)
    season = next((s for s in seasons if s.get("league") == "gga_teams"),
                  None)
    if season is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "no_teams_season",
                    "message": "This tournament is not in a Teams season."})
    return t, season


@app.get("/api/tournaments/{tournament_id}/teams-board-config")
async def get_teams_board_config(tournament_id: int,
                                 user: AdminUser) -> dict:
    """The effective board config (defaults + admin corrections) for
    this tournament's season, plus the stored correction rows."""
    t, season = await _teams_season_or_404(tournament_id)
    effective = await teams_boards.resolve_config(
        DB_PATH, t["guild_id"], season["id"])
    overrides = await db.get_teams_board_config(
        DB_PATH, t["guild_id"], season["id"])
    return {
        "season_id": season["id"],
        "matchups": {
            str(week): [list(pair) for pair in pairs]
            for week, pairs in effective["matchups"].items()
        },
        "penalties": {
            str(week): value
            for week, value in effective["penalties"].items()
        },
        "historical_finals": {
            str(week): value
            for week, value in effective["historical_finals"].items()
        },
        "overrides": [
            {"week": row["week"], "kind": row["kind"],
             "data": row["data"], "updated_by": row.get("updated_by"),
             "updated_at": row.get("updated_at")}
            for row in overrides
        ],
    }


@app.put("/api/tournaments/{tournament_id}/teams-board-config")
async def put_teams_board_config(tournament_id: int,
                                 body: TeamsBoardConfigUpdate,
                                 user: AdminUser) -> dict:
    """Correct one week's matchups / historical finals / penalties.
    A correction carries its consequences: records, standings, and
    the scoreboard all recompute from it on the next read."""
    t, season = await _teams_season_or_404(tournament_id)
    fields = body.model_fields_set
    if body.week < 1:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "invalid_week",
                    "message": "Week must be 1 or higher."})
    if "matchups" in fields:
        if teams_boards._valid_matchups(body.matchups) is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "invalid_matchups",
                        "message": "Matchups must be six pairings "
                                   "covering each of the twelve teams "
                                   "exactly once."})
        await db.set_teams_board_config(
            DB_PATH, t["guild_id"], season["id"], body.week, "matchups",
            body.matchups, user["discord_id"])
    if "historical_finals" in fields:
        if (body.historical_finals is not None
                and teams_boards._valid_totals(body.historical_finals)
                is None):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "invalid_historical_finals",
                        "message": "Historical finals must map team "
                                   "names to to-par totals."})
        await db.set_teams_board_config(
            DB_PATH, t["guild_id"], season["id"], body.week,
            "historical_finals", body.historical_finals,
            user["discord_id"])
    if "penalties" in fields:
        if (body.penalties is not None
                and teams_boards._valid_penalties(body.penalties) is None):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "invalid_penalties",
                        "message": "Penalties must map teams to "
                                   "{player: strokes}."})
        await db.set_teams_board_config(
            DB_PATH, t["guild_id"], season["id"], body.week, "penalties",
            body.penalties, user["discord_id"])
    return await get_teams_board_config(tournament_id, user)


@app.delete("/api/tournaments/{tournament_id}/teams-board-config")
async def delete_teams_board_config(tournament_id: int, week: int,
                                    kind: str, user: AdminUser) -> dict:
    """Remove one week's correction entirely (the built-in default
    applies again). ``kind`` is matchups, historical_finals, or
    penalties."""
    t, season = await _teams_season_or_404(tournament_id)
    if kind not in ("matchups", "historical_finals", "penalties"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "invalid_kind",
                    "message": "kind must be matchups, historical_finals, "
                               "or penalties."})
    removed = await db.delete_teams_board_config(
        DB_PATH, t["guild_id"], season["id"], week, kind)
    return {"removed": removed,
            **(await get_teams_board_config(tournament_id, user))}


# --------------------------------------------------------------------------
# Seasons
# --------------------------------------------------------------------------
class SeasonCreate(BaseModel):
    """Mirrors /season create: admin-only, one active season at a time."""

    name: str
    league: str  # required: protour | ggaccessible | gga_teams
    start_date: str | None = None  # YYYY-MM-DD
    end_date: str | None = None  # YYYY-MM-DD

    @field_validator("name")
    @classmethod
    def _nonempty(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("must be non-empty")
        return v[:80]

    @field_validator("league")
    @classmethod
    def _known_league(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in db.LEAGUES:
            raise ValueError(f"Unknown league '{v}'")
        return v

    @field_validator("start_date", "end_date")
    @classmethod
    def _iso_date(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = (v or "").strip()
        if not v:
            return None
        try:
            _dt.date.fromisoformat(v)
        except ValueError:
            raise ValueError("must be a valid YYYY-MM-DD date")
        return v

    @model_validator(mode="after")
    def _date_order(self) -> "SeasonCreate":
        if self.start_date and self.end_date:
            if _dt.date.fromisoformat(self.start_date) > _dt.date.fromisoformat(
                self.end_date
            ):
                raise ValueError("start_date must not be after end_date")
        return self


class SeasonDateUpdate(BaseModel):
    """Adjust an active season's date window (admin-only). Either date may
    be cleared by passing null. ``league`` moves the season to another
    league — refused when a tournament linked to it plays in a different
    league (move those tournaments first)."""

    start_date: str | None = None  # YYYY-MM-DD
    end_date: str | None = None  # YYYY-MM-DD
    league: str | None = None

    @field_validator("league")
    @classmethod
    def _known_league(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().lower()
        if v not in db.LEAGUES:
            raise ValueError(f"Unknown league '{v}'")
        return v

    @field_validator("start_date", "end_date")
    @classmethod
    def _iso_date(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = (v or "").strip()
        if not v:
            return None
        try:
            _dt.date.fromisoformat(v)
        except ValueError:
            raise ValueError("must be a valid YYYY-MM-DD date")
        return v

    @model_validator(mode="after")
    def _date_order(self) -> "SeasonDateUpdate":
        if self.start_date and self.end_date:
            if _dt.date.fromisoformat(self.start_date) > _dt.date.fromisoformat(
                self.end_date
            ):
                raise ValueError("start_date must not be after end_date")
        return self


@app.get("/api/seasons/standings")
async def season_standings(user: CurrentUser,
                           season_id: int | None = None) -> dict:
    # With side-by-side seasons the caller picks which one to view;
    # without a pick it defaults to the newest active season.
    if season_id is not None:
        season = await db.get_season(DB_PATH, season_id)
        if not season or str(season["guild_id"]) != str(GUILD_ID):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "season_not_found"},
            )
    else:
        season = await db.get_active_season(DB_PATH, GUILD_ID)
    if not season:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "no_active_season"},
        )
    rows = await db.get_season_standings(DB_PATH, season["id"])
    return {
        "season": {
            "id": season["id"],
            "name": season["name"],
            "league": season.get("league"),
            "status": season["status"],
            "start_date": season.get("start_date"),
            "end_date": season.get("end_date"),
        },
        "standings": [
            {
                "discord_id": r["discord_id"],
                "display_name": r["display_name"],
                "golfplus_handle": r.get("golfplus_handle"),
                "total_points": r["total_points"],
                "tournaments_played": r["tournaments_played"],
                "placeholder_id": r.get("placeholder_id"),
                "is_placeholder": bool(r.get("is_placeholder")),
            }
            for r in rows
        ],
    }


def _season_json(season: dict) -> dict:
    return {
        "id": season["id"],
        "name": season["name"],
        "league": season.get("league"),
        "status": season["status"],
        "start_date": season.get("start_date"),
        "end_date": season.get("end_date"),
    }


@app.get("/api/seasons")
async def list_seasons(user: CurrentUser,
                       league: str | None = None) -> dict:
    """All seasons (newest first) — the pickers and the Seasons screen.

    Seasons run side by side (Cayden 2026-10-18): any number may be
    active at once, and each tournament picks the one it counts toward.
    ``?league=`` narrows to one league's seasons.
    """
    league = _validate_league_param(league)
    rows = await db.list_seasons(DB_PATH, GUILD_ID, league=league)
    return {
        "seasons": [
            {**_season_json(s),
             "tournament_count": s.get("tournament_count", 0)}
            for s in rows
        ],
    }


@app.post("/api/seasons", status_code=status.HTTP_201_CREATED)
async def create_season(body: SeasonCreate, user: AdminUser) -> dict:
    # No one-active-season block (Cayden 2026-10-18): seasons run side
    # by side; each ends independently.
    sid = await db.create_season(
        DB_PATH, GUILD_ID, body.name, user["discord_id"],
        start_date=body.start_date, end_date=body.end_date,
        league=body.league,
    )
    season = await db.get_season(DB_PATH, sid)
    return {
        "id": season["id"],
        "name": season["name"],
        "league": season.get("league"),
        "status": season["status"],
        "start_date": season.get("start_date"),
        "end_date": season.get("end_date"),
    }


@app.post("/api/seasons/{season_id}/complete")
async def complete_season(season_id: int, user: AdminUser) -> dict:
    season = await db.get_season(DB_PATH, season_id)
    if not season or str(season["guild_id"]) != str(GUILD_ID):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "season_not_found"},
        )
    if season["status"] != "active":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "season_not_active"},
        )
    await db.complete_season(DB_PATH, season_id)
    season = await db.get_season(DB_PATH, season_id)
    return {
        "id": season["id"],
        "name": season["name"],
        "status": season["status"],
        "start_date": season.get("start_date"),
        "end_date": season.get("end_date"),
    }


@app.patch("/api/seasons/{season_id}")
async def update_season_dates(
    season_id: int, body: SeasonDateUpdate, user: AdminUser
) -> dict:
    """Adjust the active season's date window. Only provided fields change
    (explicit null clears that end). Completed seasons are historical
    record and can't be edited."""
    season = await db.get_season(DB_PATH, season_id)
    if not season or str(season["guild_id"]) != str(GUILD_ID):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "season_not_found"},
        )
    if season["status"] != "active":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "season_not_active",
                "message": "Only the active season's dates can be adjusted.",
            },
        )
    # Validate the merged window (a single provided date is checked
    # against the stored other end).
    fields = body.model_fields_set
    new_start = (body.start_date if "start_date" in fields
                 else season.get("start_date"))
    new_end = (body.end_date if "end_date" in fields
               else season.get("end_date"))
    if new_start and new_end and new_start > new_end:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "invalid_dates",
                "message": "start_date must not be after end_date",
            },
        )
    # League move (Cayden 2026-12-01): refused while any tournament
    # linked to this season plays in another league — move those
    # tournaments first (their league change unlinks them).
    if ("league" in fields and body.league is not None
            and body.league != season.get("league")):
        linked = await db.get_season_tournaments(DB_PATH, season_id)
        wrong = [t for t in linked if t.get("league") != body.league]
        if wrong:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "code": "league_season_mismatch",
                    "message": f"Season still has {len(wrong)} tournament(s) "
                               f"in another league — move them first.",
                },
            )
        await db.update_season_league(DB_PATH, season_id, body.league)
    kwargs: dict = {}
    if "start_date" in fields:
        kwargs["start_date"] = body.start_date
    if "end_date" in fields:
        kwargs["end_date"] = body.end_date
    await db.update_season_dates(DB_PATH, season_id, **kwargs)
    season = await db.get_season(DB_PATH, season_id)
    return {
        "id": season["id"],
        "name": season["name"],
        "league": season.get("league"),
        "status": season["status"],
        "start_date": season.get("start_date"),
        "end_date": season.get("end_date"),
    }


class TournamentSeasonSet(BaseModel):
    season_id: int | None = None


@app.put("/api/tournaments/{tournament_id}/season")
async def set_tournament_season(tournament_id: int,
                                body: TournamentSeasonSet,
                                user: CrewUser) -> dict:
    """Set which season a tournament counts toward (crew only).

    The correction path for a wrong pick at creation (Cayden
    2026-10-18: editing must be available for everything). Points
    move with the assignment; season_id null = counts for no season.
    """
    t = await _tournament_or_404(tournament_id)
    target = await _validate_season_pick(body.season_id, t.get("league"))
    result = await _apply_tournament_season(t, body.season_id)
    return {
        "tournament_id": t["id"],
        "season": _season_json(target) if target else None,
        **result,
    }


# --------------------------------------------------------------------------
# Player profile
# --------------------------------------------------------------------------
def _profile_json(row: dict, is_crew: bool = False,
                  is_admin: bool = False,
                  can_manage_scores: bool = False,
                  is_solo: bool = False) -> dict:
    return {
        "discord_id": row["discord_id"],
        "display_name": row["display_name"],
        "golfplus_handle": row.get("golfplus_handle"),
        "timezone": row.get("timezone"),
        "stats_private": bool(row.get("stats_private")),
        "is_crew": is_crew,
        "is_admin": is_admin,
        "can_manage_scores": can_manage_scores,
        "is_solo": is_solo,
    }


@app.get("/api/players/me")
async def get_me(user: CurrentUser) -> dict:
    crew = await fetch_crew_status(user["discord_id"])
    admin = await fetch_admin_status(user["discord_id"])
    mod_admin = await fetch_mod_admin_status(user["discord_id"])
    solo = await fetch_solo_status(user["discord_id"])
    return _profile_json(user, is_crew=bool(crew), is_admin=bool(admin),
                         can_manage_scores=bool(mod_admin),
                         is_solo=bool(solo))


@app.patch("/api/players/me")
async def update_me(body: PlayerUpdate, user: CurrentUser) -> dict:
    pid = user["discord_id"]
    if body.timezone is not None:
        # Mirror /set_timezone: any valid IANA name, 422 on invalid.
        try:
            ZoneInfo(body.timezone.strip())
        except (ZoneInfoNotFoundError, ValueError):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"'{body.timezone}' is not a valid IANA timezone name.",
            )
        await db.set_timezone(DB_PATH, pid, body.timezone.strip())
    if body.golfplus_handle is not None:
        handle = body.golfplus_handle.strip()
        # Empty string -> NULL (unlink), like the bot's /unlink_golfplus.
        # set_golfplus_handle also claims any matching GGA Teams
        # placeholder, for every handle-setting path.
        await db.set_golfplus_handle(DB_PATH, pid, handle or None)
    if body.stats_private is not None:
        await db.set_stats_private(DB_PATH, pid, body.stats_private)
    return _profile_json(await db.get_player(DB_PATH, pid))


@app.delete("/api/players/me")
async def delete_me(user: CurrentUser) -> dict:
    """Permanently delete the caller's account and personal data.

    Removes the player row, device tokens, notification preferences, and
    every registration, tee time membership, scorecard, and season-points
    row tied to the user (see db.delete_player_data for the full cascade).
    Shared tournament history is left intact. Irreversible.
    """
    await db.delete_player_data(DB_PATH, user["discord_id"])
    return {"deleted": True, "discord_id": user["discord_id"]}


# --------------------------------------------------------------------------
# Wallet (Cayden 2026-12-09): in-app credits. The wallet belongs to the
# logged-in player — balance, ledger history, and per-tournament
# earnings. The starting balance is granted on player creation
# (db.upsert_player) and backfilled in db._migrate; the endpoints
# ensure it too, so a player created before the wallet existed still
# gets it on first read.
# --------------------------------------------------------------------------
@app.get("/api/wallet/me")
async def get_my_wallet(user: CurrentUser) -> dict:
    pid = user["discord_id"]
    await db.ensure_starting_balance(DB_PATH, pid)
    balance = await db.get_wallet_balance(DB_PATH, pid)
    entries = await db.get_wallet_entries(DB_PATH, pid)
    return {
        "balance": balance,
        "entries": [
            {
                "id": e["id"],
                "amount": e["amount"],
                "type": e["type"],
                "tournament_id": e.get("tournament_id"),
                "tournament_name": e.get("tournament_name"),
                "description": e.get("description"),
                "created_at": e.get("created_at"),
            }
            for e in entries
        ],
    }


@app.get("/api/wallet/me/earnings")
async def get_my_earnings(user: CurrentUser) -> dict:
    pid = user["discord_id"]
    await db.ensure_starting_balance(DB_PATH, pid)
    rows = await db.get_wallet_earnings(DB_PATH, pid)
    # Finishing position comes from the final standings, not
    # season_points — a tournament only has season_points rows when it
    # counts toward a season, but the purse pays out either way.
    out = []
    for r in rows:
        position = None
        try:
            standings = await lr.final_standings_points(
                DB_PATH, r["tournament_id"])
            for s in standings:
                if s["player_discord_id"] == pid:
                    position = s["position"]
                    break
        except Exception as e:  # standings lookup must not break the list
            print(f"earnings position lookup failed for"
                  f" tournament {r['tournament_id']}: {e}")
        out.append({
            "tournament_id": r["tournament_id"],
            "tournament_name": r["tournament_name"],
            "position": position,
            "amount": r["amount"],
            "date": r["date"],
        })
    return {"earnings": out}


# --------------------------------------------------------------------------
# Push notifications: device registration + per-user prefs
# --------------------------------------------------------------------------
class DeviceRegister(BaseModel):
    push_token: str
    platform: str = "ios"

    @field_validator("push_token")
    @classmethod
    def _token_ok(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 16:
            raise ValueError("push_token looks invalid")
        return v


@app.post("/api/devices/register")
async def register_device(body: DeviceRegister,
                          user: CurrentUser) -> dict:
    await db.register_device(DB_PATH, user["discord_id"], body.push_token,
                             body.platform)
    return {"ok": True}


@app.delete("/api/devices")
async def unregister_device(push_token: str, user: CurrentUser) -> dict:
    await db.unregister_device(DB_PATH, user["discord_id"], push_token)
    return {"ok": True}


class NotificationPrefsUpdate(BaseModel):
    tournament_starts: bool | None = None
    round_starts: bool | None = None
    ace: bool | None = None
    albatross: bool | None = None
    top3_changes: bool | None = None


@app.get("/api/notifications/prefs")
async def get_notification_prefs(user: CurrentUser) -> dict:
    return await db.get_notification_prefs(DB_PATH, user["discord_id"])


@app.put("/api/notifications/prefs")
async def put_notification_prefs(body: NotificationPrefsUpdate,
                                 user: CurrentUser) -> dict:
    current = await db.get_notification_prefs(DB_PATH, user["discord_id"])
    merged = {
        k: (current[k] if v is None else v)
        for k, v in body.model_dump().items()
    }
    return await db.set_notification_prefs(DB_PATH, user["discord_id"],
                                           merged)


@app.get("/api/players/me/stats")
async def my_stats(user: CurrentUser) -> dict:
    # Mirror the /stats command: verified individual cards -> sl.career_stats.
    pid = user["discord_id"]
    cards = await db.get_player_verified_cards(DB_PATH, GUILD_ID, pid)
    rounds = []
    for c in cards:
        try:
            holes = json.loads(c["holes_json"])
        except (ValueError, TypeError):
            continue
        if not holes:
            continue
        rounds.append({"holes": holes, "pars": _parse_pars(c.get("pars"))})
    s = sl.career_stats(rounds)
    matches = await db.list_confirmed_matches_for_player(DB_PATH, GUILD_ID, pid)
    rec = sl.match_records(matches).get(pid, {"w": 0, "l": 0, "t": 0})
    return {
        "rounds_played": s["rounds_played"],
        "best_total": s["best_total"],
        "best_to_par": s["best_to_par"],
        "best_to_par_display": sl.format_to_par(s["best_to_par"]),
        "avg_total": s["avg_total"],
        "birdies_or_better": s["birdies_or_better"],
        "pars_made": s["pars_made"],
        "bogeys": s["bogeys"],
        "doubles_or_worse": s["doubles_or_worse"],
        "best_par_streak": s["best_par_streak"],
        "match_record": {"wins": rec["w"], "losses": rec["l"], "ties": rec["t"]},
        "confirmed_matches": len(matches),
    }


# --------------------------------------------------------------------------
# GGA trading cards (Cayden, 2026-12-09): one card per player per
# card-season, minted at signup, serial GGA-S1-0001..., rarity from
# tournament wins / finishes. In-app only — no blockchain.
# --------------------------------------------------------------------------
class FeaturedRoundUpdate(BaseModel):
    featured: dict | None = None


async def _own_live_card(discord_id: str) -> dict | None:
    """The caller's live card with their free re-pull count filled
    in. The live card is the only card (Vault rolled back by
    Cayden, 2026-12-11 -- no backfill, sync, or display overlay
    runs on any read)."""
    card = await db.get_player_card(DB_PATH, GUILD_ID, discord_id)
    if card is not None:
        card["free_repulls_available"] = (
            await db.count_free_repulls_available(
                DB_PATH, GUILD_ID, discord_id))
    return card


class CardAvatarsRequest(BaseModel):
    discord_ids: list[str] = []


@app.post("/api/cards/avatars")
async def get_card_avatars_route(body: CardAvatarsRequest,
                                 user: CurrentUser) -> dict:
    """Batched avatar heads for mini-card/name rows (Cayden,
    2026-12-11 rollback): one lightweight DB query for the whole
    batch, no stats/eligibility/history/Discord work. Public to
    any authenticated member like the card front; hidden stats
    are irrelevant because no stats fields are returned. Ids are
    stripped, blanks omitted, duplicates deduped; more than 200
    distinct ids is 422 (the app sends at most 100)."""
    ids = list(dict.fromkeys(
        str(i).strip() for i in body.discord_ids or []
        if str(i).strip()))
    if len(ids) > 200:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "avatar_batch_too_large",
                    "message": "At most 200 players per avatar batch."},
        )
    return {"avatars": await db.get_card_avatars(DB_PATH, GUILD_ID, ids)}


@app.get("/api/players/me/card")
async def get_my_card(user: CurrentUser) -> dict:
    """The caller's card. 404 when none — GET never auto-mints.

    A card minted before stash auto-assign claims its stash avatar
    lazily here (idempotent; a read that assigns is intended): the
    owner opening Profile is how a placeholder card picks up its
    portrait. A placed portrait never gets a claim."""
    card = await db.get_player_card(DB_PATH, GUILD_ID, user["discord_id"])
    if card is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "card_not_found",
                    "message": "No trading card yet — mint one first."},
        )
    if card.get("avatar_asset") is None:
        claimed = await db.claim_stash_avatar(
            DB_PATH, GUILD_ID, user["discord_id"])
        if claimed is not None:
            card = await db.get_player_card(
                DB_PATH, GUILD_ID, user["discord_id"])
    # Auto-run (Cayden, 2026-12-10): a likeness stored by the bot at
    # gate verification (the bot runs in another process and cannot
    # schedule here) starts generating on the first card read — no
    # crew tap, no refresh. Only a 'pending' portrait triggers;
    # ready / failed / none never re-schedule from a read, and the
    # worker's own eligibility check still applies.
    if card.get("portrait_status") == "pending":
        await _trigger_portrait_generation(user["discord_id"])
    # A bot mint/ladder state may have assigned pull art this process
    # has never seen: start it if it has never been attempted.
    await _trigger_pull_art_generation(user["discord_id"])
    # Re-read with the live free re-pull count (1 per active
    # tournament registered in, no stacking -- Cayden, 2026-12-10
    # 10:39 MST). The live card is always what shows.
    card = await _own_live_card(user["discord_id"])
    view = cards.public_card_view(card, True)
    return {"card": view}


@app.post("/api/players/me/card/mint")
async def mint_my_card(user: CurrentUser) -> dict:
    """Mint the caller's card from their verified gate profile.

    Idempotent: minting twice returns the same serial. A card minted
    while Golf+ was unreachable carries a partial stats snapshot; the
    first mint call after that fills in the full stats (a full
    snapshot is frozen and never changes).
    """
    pid = user["discord_id"]
    profile = await db.get_gate_profile(DB_PATH, GUILD_ID, pid)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "no_gate_profile",
                    "message": "Verify your Golf+ account in Discord first."},
        )
    existing = await db.get_player_card(DB_PATH, GUILD_ID, pid)
    if existing is not None:
        if cards.is_partial(existing.get("stats")):
            payload = await fetch_golfplus_pro_stats(
                profile["golf_user_id"])
            stats = (cards.parse_pro_stats(payload)
                     if payload is not None else None)
            if stats is not None:
                existing, _ = await db.fill_card_stats(
                    DB_PATH, GUILD_ID, pid, stats)
        # Defensive: a likeness uploaded before the card existed
        # (photo upload only needs a gate profile) gets its portrait
        # generated now that the card — and its stored features — exist.
        await _ensure_golfplus_likeness(pid, profile["golf_username"])
        await _trigger_portrait_generation(pid)
        return {"card": existing, "created": False}
    payload = await fetch_golfplus_pro_stats(profile["golf_user_id"])
    stats = (cards.parse_pro_stats(payload)
             if payload is not None else None)
    if stats is None:
        stats = cards.partial_stats(profile.get("pro_handicap"))
    card, created = await db.mint_player_card(
        DB_PATH, GUILD_ID, pid, profile["golf_username"], stats=stats)
    await _ensure_golfplus_likeness(pid, profile["golf_username"])
    await _trigger_portrait_generation(pid)
    return {"card": card, "created": created}


class MintByUsername(BaseModel):
    golfplus_username: str


@app.post("/api/players/me/card/mint-by-username")
async def mint_my_card_by_username(user: CurrentUser,
                                   body: MintByUsername) -> dict:
    """Mint the caller's card from a Golf+ username typed in the app.

    Cayden (2026-12-09): the ONLY requirements for a card are being
    in the Discord server AND (a Golf+ username in the app OR
    verifying through Discord) — Discord verification is not
    required. The username must be an exact Golf+ match, must not
    already belong to another Discord account, and the caller must be
    a guild member (bot-token member lookup). The gate profile is
    saved from the in-app input (the table has no source field), so
    later mint/refresh calls work exactly as if the player had
    verified in Discord — including the full-stats fetch at mint.
    """
    pid = user["discord_id"]
    username = (body.golfplus_username or "").strip()
    if not username or len(username) > 64:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "golfplus_username_invalid",
                    "message": "Enter your exact Golf+ username."},
        )
    member = await fetch_guild_member(pid)
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "guild_check_unavailable",
                    "message": "Could not check Discord membership — "
                               "try again shortly."},
        )
    if not member:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "not_guild_member",
                    "message": "You need to be a member of the "
                               "Alpenglow Discord server to get a card."},
        )
    golf_user = await fetch_golfplus_user(username)
    if golf_user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "golfplus_user_not_found",
                    "message": "No Golf+ player has that exact "
                               "username — check the spelling."},
        )
    taken = await db.get_gate_profile_by_golfplus_username(
        DB_PATH, GUILD_ID, username)
    if taken is not None and str(taken["discord_id"]) != pid:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "golfplus_username_taken",
                    "message": "That Golf+ username is already linked "
                               "to another Discord account."},
        )
    try:
        golf_user_id = int(golf_user.get("userId"))
    except (TypeError, ValueError):
        golf_user_id = None
    if golf_user_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "golfplus_user_not_found",
                    "message": "No Golf+ player has that exact "
                               "username — check the spelling."},
        )
    payload = await fetch_golfplus_pro_stats(golf_user_id)
    stats = (cards.parse_pro_stats(payload)
             if payload is not None else None)
    handicap = stats["pro_handicap"] if stats is not None else None
    await db.upsert_player(DB_PATH, pid,
                           user.get("display_name") or username)
    # set_golfplus_handle also claims any matching GGA Teams
    # placeholder, for every handle-setting path.
    await db.set_golfplus_handle(DB_PATH, pid, golf_user["username"])
    await db.save_gate_profile(
        DB_PATH, GUILD_ID, pid, golf_user["username"], golf_user_id,
        handicap, _tours_for_handicap(handicap))
    existing = await db.get_player_card(DB_PATH, GUILD_ID, pid)
    if existing is not None:
        if cards.is_partial(existing.get("stats")) and stats is not None:
            existing, _ = await db.fill_card_stats(
                DB_PATH, GUILD_ID, pid, stats)
        await _ensure_golfplus_likeness(
            pid, golf_user["username"],
            profile_image_url=golf_user.get("profileImageUrl"))
        await _trigger_portrait_generation(pid)
        return {"card": existing, "created": False}
    if stats is None:
        stats = cards.partial_stats(handicap)
    card, created = await db.mint_player_card(
        DB_PATH, GUILD_ID, pid, golf_user["username"], stats=stats)
    await _ensure_golfplus_likeness(
        pid, golf_user["username"],
        profile_image_url=golf_user.get("profileImageUrl"))
    await _trigger_portrait_generation(pid)
    return {"card": card, "created": created}


@app.get("/api/players/{discord_id}/card")
async def get_player_card_route(discord_id: str,
                                user: CurrentUser) -> dict:
    """One player's card — public to any authenticated member
    (Cayden, 2026-12-09: long-press a name anywhere to see their
    profile). "me" maps to the caller. When the owner hid their
    stats, other players (not crew) see the front only: the
    back-stats fields are omitted and stats_hidden is true. The
    owner and crew always see the full card. A crew check that can't
    be performed fails closed (stats hidden) rather than failing
    the whole read."""
    target = user["discord_id"] if discord_id == "me" else discord_id
    card = await db.get_player_card(DB_PATH, GUILD_ID, target)
    if card is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "card_not_found"},
        )
    # Auto-run (Cayden, 2026-12-10): same read-trigger as the own
    # card — a 'pending' likeness (e.g. stored by the bot at gate
    # verification) starts generating on the first read, whoever
    # reads it. Ready / failed / none never re-schedule here.
    if card.get("portrait_status") == "pending":
        await _trigger_portrait_generation(target)
    await _trigger_pull_art_generation(target)
    sees_stats = True
    if target != user["discord_id"] and card.get("hide_stats"):
        crew = await fetch_crew_status(user["discord_id"])
        sees_stats = bool(crew)
    if target == user["discord_id"]:
        # The owner's own profile flow reads this route too, so it
        # carries the same live free re-pull count as /me/card.
        card["free_repulls_available"] = (
            await db.count_free_repulls_available(
                DB_PATH, GUILD_ID, target))
    return {"card": cards.public_card_view(card, sees_stats)}


class CardPrivacyUpdate(BaseModel):
    hide_stats: bool


@app.post("/api/players/me/card/privacy")
async def set_my_card_privacy(user: CurrentUser,
                              body: CardPrivacyUpdate) -> dict:
    """Hide (or show) the BACK of the caller's card from other
    players. The front — avatar, wins, handicap, rarity, the card
    itself — is always visible (Cayden, 2026-12-09)."""
    card = await db.set_card_hide_stats(
        DB_PATH, GUILD_ID, user["discord_id"], body.hide_stats)
    if card is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "card_not_found",
                    "message": "No trading card yet — mint one first."},
        )
    card = await _own_live_card(user["discord_id"])
    return {"card": cards.public_card_view(card, True)}


@app.post("/api/players/{discord_id}/card/refresh")
async def refresh_player_card(discord_id: str, user: CrewUser) -> dict:
    """Crew: refresh one member's card in place (same serial) — the
    crew-side twin of the member's own Refresh card (Cayden,
    2026-12-10). A minted card is LOCKED: refresh never re-pulls a
    complete stats snapshot and never recomputes rarity — it only
    heals a partial (faulty) snapshot and starts a pending portrait
    generation when eligible (same auto-queue rules as mint). 404
    when the player has no gate profile or no card; portrait logic
    never fails the refresh."""
    pid = str(discord_id)
    profile = await db.get_gate_profile(DB_PATH, GUILD_ID, pid)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "no_gate_profile",
                    "message": "This player has not verified a Golf+ "
                               "account."},
        )
    existing = await db.get_player_card(DB_PATH, GUILD_ID, pid)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "card_not_found"},
        )
    if cards.is_partial(existing.get("stats")):
        payload = await fetch_golfplus_pro_stats(profile["golf_user_id"])
        stats = (cards.parse_pro_stats(payload)
                 if payload is not None else None)
        if stats is not None:
            existing, _ = await db.fill_card_stats(
                DB_PATH, GUILD_ID, pid, stats)
    # Portrait steps never fail a refresh (same rule as mint).
    try:
        await _ensure_golfplus_likeness(pid, profile["golf_username"])
        await _trigger_portrait_generation(pid, retry_pull_failed=True)
    except Exception:
        pass
    return {"card": existing, "created": False}


async def _stats_for_card_reroll(existing: dict, profile: dict):
    """Stats for a re-pull/regen under the season lock (Cayden,
    2026-12-11): a COMPLETE snapshot is returned as-is with NO
    Golf+ fetch and no possible 503. Only a partial/faulty snapshot
    fetches, as the one repair; Golf+ unreachable then is 503 and
    the caller consumes/charges nothing."""
    if not cards.is_partial(existing.get("stats")):
        return existing["stats"]
    payload = await fetch_golfplus_pro_stats(profile["golf_user_id"])
    stats = cards.parse_pro_stats(payload) if payload is not None else None
    if stats is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "golfplus_unavailable",
                    "message": "Golf+ stats are unreachable right now "
                               "— try again later."},
        )
    return stats


@app.post("/api/players/{discord_id}/card/regenerate")
async def regenerate_player_card(discord_id: str,
                                 user: CurrentUser) -> dict:
    """Cayden only: regenerate one member's card state in place
    (same serial) — base rarity from current season points, foil
    and assigned artwork only (Cayden, 2026-12-10; season stats
    locked 2026-12-11).

    A complete stats snapshot is never fetched or refreshed; only a
    partial/faulty one is repaired (503, nothing consumed, when
    Golf+ cannot repair it). This deliberate re-roll belongs to
    Cayden alone — everyone else, crew included, gets 403. The base
    portrait and eligibility are untouched; an assigned T3/T4 state
    starts its exact pull art. 404 when no gate profile or no card.
    Cost (Cayden, 2026-12-10 12:07 MST; free/paid rule 2026-12-10
    13:15 MST): the FIRST regeneration in a card season is free
    (included); each ADDITIONAL regeneration in the same season
    costs cards.CARD_REGEN_COST_CREDITS Wallet credits (0 for now —
    free, updatable later), with NO cap on how many paid
    regenerations. The charge lands only on a successful
    regeneration and is recorded in wallet_ledger (type
    'card_regen'; a 0-credit row is still recorded). Insufficient
    balance on a paid regen returns 402 insufficient_credits and
    consumes nothing; the partial-repair 503 charges nothing."""
    if user["discord_id"] != cards.CARD_REGEN_OWNER_ID:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "not_card_regen_owner",
                    "message": "Only Cayden can regenerate a card."},
        )
    pid = str(discord_id)
    profile = await db.get_gate_profile(DB_PATH, GUILD_ID, pid)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "no_gate_profile",
                    "message": "This player has not verified a Golf+ "
                               "account."},
        )
    existing = await db.get_player_card(DB_PATH, GUILD_ID, pid)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "card_not_found"},
        )
    # Free / paid (Cayden, 2026-12-10 13:15 MST): the first
    # regeneration in a card season is free (included); additional
    # ones cost cards.CARD_REGEN_COST_CREDITS each, no cap. The
    # charge lands only on success, but an unaffordable PAID regen
    # is refused before any work happens — nothing is rewritten and
    # no regeneration is recorded. The free regen never needs a
    # balance check, so the cost check is skipped while this is the
    # first regen or the price is 0.
    used = await db.count_card_regenerations_this_season(
        DB_PATH, GUILD_ID, pid)
    free = used == 0
    cost = 0 if free else cards.CARD_REGEN_COST_CREDITS
    if cost > 0:
        balance = await db.get_wallet_balance(DB_PATH,
                                              user["discord_id"])
        if balance < cost:
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail={"code": "insufficient_credits",
                        "cost": cost, "balance": balance,
                        "message": "Not enough Wallet credits to "
                                   f"regenerate this card ({cost} "
                                   f"credits, balance {balance})."},
            )
    stats = await _stats_for_card_reroll(existing, profile)
    # History first (Cayden, 2026-12-10): the version BEFORE the
    # change is saved as its own copy, so the old card survives for
    # collections. Snapshot before the rewrite, never after.
    await db.snapshot_card_version(DB_PATH, GUILD_ID, pid, "card_regen")
    # A regen rolls regular odds, opens no pack, and can never win
    # the re-pull championship bonus.
    card = await db.regenerate_card_stats(
        DB_PATH, GUILD_ID, pid, stats, reroll_source="regen")
    if card is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "card_not_found"},
        )
    await _trigger_pull_art_generation(pid)
    card = await db.get_player_card(DB_PATH, GUILD_ID, pid) or card
    # Record the regeneration (one row per regen, with what it
    # cost — 0 for the free one). No season cap any more, so this
    # cannot fail on a duplicate.
    await db.record_card_regeneration(DB_PATH, GUILD_ID, pid,
                                      cost_charged=cost)
    # Charge only on success: a repair 503 raises before any
    # rewrite, so a failed regen never costs credits or records a
    # regeneration. A 0-credit row is still recorded — the cost stays
    # visible in Wallet history and the path stays testable.
    await db.add_wallet_entry(
        DB_PATH, user["discord_id"], -cost, "card_regen",
        description=f"Card regeneration — {card['serial']}")
    return {"card": card, "created": False, "cost_charged": cost,
            "free": free}


class CardRepullRequest(BaseModel):
    # Pack tier to open the re-pull from (Cayden, 2026-12-10
    # 23:01 MST): higher tiers have better foil odds (Bunker 1x,
    # Rough 1.5x, Fairway 2.25x, Green 6.75x, Ace 20.25x).
    # Defaults to Bunker — a free re-pull is always Bunker (any
    # free pack is a Bunker pack, Cayden 2026-12-10 23:04 MST),
    # and a 0-cost tier is Bunker regardless of what the client
    # asks for (the server enforces it). Optional so older app
    # builds that post no body keep working.
    pack_tier: str = "bunker"


@app.get("/api/cards/pack-tiers")
async def list_pack_tiers(user: CurrentUser) -> dict:
    """The pack tiers a re-pull can open (Cayden, 2026-12-10
    23:01 MST): Bunker / Rough / Fairway / Green / Ace, each with
    its colour, its cost in Wallet credits (all 0 for now — free,
    set later) and its foil-odds multiplier. Server-driven so the
    app never hard-codes the tiers or their prices; the picker
    shows these. A tier is only actually openable once it is
    priced — until then every opening is Bunker."""
    return {"pack_tiers": [dict(t) for t in cards.PACK_TIERS]}


@app.post("/api/players/me/card/repull")
async def repull_my_card(user: CurrentUser,
                         body: CardRepullRequest | None = None) -> dict:
    """Re-pull the caller's OWN card in place (same serial) — the
    player-facing re-roll (Cayden, 2026-12-10 10:19 MST). Each
    re-pull recomputes base rarity from current season points,
    re-rolls the foil tier and assigns artwork ONLY: complete
    season stats are locked, never fetched, and can never 503 the
    pull (Cayden, 2026-12-11); a partial/faulty snapshot is the one
    repair exception. The base portrait is untouched.
    The old version is snapshotted into history first
    (reason 'card_repull'), like the Cayden-only regen.

    Free cap (Cayden, 2026-12-10 10:39 MST): 1 free re-roll per
    tournament, no stacking — a free re-pull is available for every
    tournament the player is REGISTERED in while that tournament is
    still active; an unused grant expires when its tournament ends.
    Extra re-pulls beyond the free one cost
    cards.CARD_REPULL_COST_CREDITS Wallet credits (0 for now —
    free, updatable later), with no cap. The charge lands only on
    a successful re-pull and is recorded in wallet_ledger (type
    'card_repull'; a 0-credit row is still recorded). Insufficient
    balance on a paid re-pull returns 402 insufficient_credits
    and consumes nothing; a partial-repair 503 charges/consumes
    nothing. 404 when the player has no gate profile or no card
    (a re-pull never mints).

    Pack tier (Cayden, 2026-12-10 23:01 + 23:04 MST): the re-pull
    opens a pack, and higher pack tiers have better foil odds —
    Bunker 1x, Rough 1.5x, Fairway 2.25x, Green 6.75x (3x
    Fairway), Ace 20.25x (3x Green; Cayden, 2026-12-11 — rarity
    odds unchanged). No pack guarantee rule — an Ace
    Common/Uncommon can miss entirely; the table's Epic T1 1/1
    and Legendary T2 1/1 floors remain (and Rare T2 caps at 1
    by arithmetic at 20.25x). The tier comes from the
    request body (`pack_tier`, default Bunker). A FREE re-pull is
    always Bunker — any free pack is a Bunker pack, no picker —
    and a 0-cost tier is Bunker regardless of what the client
    asked for, so a higher tier is only openable once Cayden has
    priced it. The one exception is Cayden re-pulling his own card
    (2026-12-11): authenticated server-side by Discord ID, he may
    open any known tier for real even on a free grant or at 0
    credits, with that tier's actual multiplier. The paid charge is
    the re-pull price plus the tier's own price (both 0 for now);
    a free grant still charges 0 and is consumed on success.
    Unknown tiers 422. The response carries the EFFECTIVE tier actually opened
    (`pack_tier`), which is what the pack animation must show.

    Assigned artwork: a foil re-pull has the
    1-in-5 championship bonus (venue assigned and stored at the
    pull, overriding everything); otherwise T3/T4 is assigned one
    full-art scene and T0/T1/T2 is normal. Pull art is scheduled in
    the background and the response does NOT wait for it. Pull art
    consumes no portrait budget/8-month clock and is not
    history-gated; placed or Golf+-blocked likenesses and
    nothing-to-generate-from skip generation without losing the
    assignment.

    INTERPRETATION (flagged for Cayden — the one ambiguity):
    "1 free re-roll per tournament" is read as one free re-roll
    per tournament the player is REGISTERED in. A grant is usable
    while that tournament is still active (not finalized/ended);
    an unused grant expires when its tournament ends — that is
    what "do not stack" means (no banking across tournaments).
    """
    pid = user["discord_id"]
    profile = await db.get_gate_profile(DB_PATH, GUILD_ID, pid)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "no_gate_profile",
                    "message": "Verify your Golf+ account in Discord "
                               "first."},
        )
    existing = await db.get_player_card(DB_PATH, GUILD_ID, pid)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "card_not_found"},
        )
    # Free / paid: one free re-roll per active tournament the player
    # is registered in (no stacking — an unused grant expires with
    # its tournament). The charge lands only on success, but an
    # unaffordable PAID re-pull is refused before any work happens
    # — nothing is rewritten and no grant is consumed. The free
    # re-pull never needs a balance check.
    free_available = await db.count_free_repulls_available(
        DB_PATH, GUILD_ID, pid)
    free = free_available > 0
    # Pack tier (Cayden, 2026-12-10 23:01 + 23:04 MST): the re-pull
    # opens a pack, and higher pack tiers have better foil odds
    # (Bunker 1x, Rough 1.5x, Fairway 2.25x, Green 6.75x, Ace
    # 20.25x). A free re-pull is always Bunker — any free pack is
    # a Bunker pack, no picker — and a 0-cost tier is Bunker
    # regardless of what the client asked for (the server enforces
    # it, so a higher tier is only openable once Cayden has priced
    # it). Unknown tiers 422. The paid charge is the re-pull price
    # plus the tier's own price (both 0 for now).
    try:
        effective_tier = cards.effective_pack_tier(
            body.pack_tier if body is not None else "bunker", free,
            allow_all_packs=(pid == cards.CARD_REGEN_OWNER_ID))
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e),
        )
    cost = 0 if free else (cards.CARD_REPULL_COST_CREDITS
                           + effective_tier["cost_credits"])
    if cost > 0:
        balance = await db.get_wallet_balance(DB_PATH, pid)
        if balance < cost:
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail={"code": "insufficient_credits",
                        "cost": cost, "balance": balance,
                        "message": "Not enough Wallet credits to "
                                   f"re-pull this card ({cost} "
                                   f"credits, balance {balance})."},
            )
    stats = await _stats_for_card_reroll(existing, profile)
    # History first (Cayden, 2026-12-10): the version BEFORE the
    # change is saved as its own copy, so the old card survives for
    # collections. Snapshot before the rewrite, never after.
    await db.snapshot_card_version(DB_PATH, GUILD_ID, pid, "card_repull")
    # The 1-in-5 bonus and its venue are rolled at pull time; the
    # DB applies them only if the pull lands a foil and stores the
    # assignment with the state (generation status never decides
    # whether generation succeeds.
    bonus_scene = (cards.pick_championship_scene()
                   if cards.roll_foil_portrait_bonus() else None)
    card = await db.regenerate_card_stats(
        DB_PATH, GUILD_ID, pid, stats,
        pack_multiplier=effective_tier["odds_multiplier"],
        reroll_source="repull",
        championship_scene=bonus_scene)
    if card is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "card_not_found"},
        )
    # The grant is consumed only on a successful re-pull: a repair
    # 503 raises before any rewrite, so a failed re-pull
    # never costs a grant.
    if free:
        await db.consume_free_repull_grant(DB_PATH, GUILD_ID, pid)
    # Charge only on success: a 0-credit row is still recorded —
    # the cost stays visible in Wallet history and the path stays
    # testable.
    await db.add_wallet_entry(
        DB_PATH, pid, -cost, "card_repull",
        description=f"Card re-pull — {card['serial']}")
    # Exact assigned pull art (championship or T3/T4 full art),
    # in the background; normal states schedule nothing.
    foil_tier = int(card.get("foil_tier") or 0)
    scheduled = await _trigger_pull_art_generation(pid)
    portrait_bonus = bool(
        scheduled and card.get("artwork_kind") == "championship")
    # Re-read so the card JSON reflects a bonus generation that
    # just went pending (and the free re-pulls left after this
    # one, for the dialog's next cost).
    card = await db.get_player_card(DB_PATH, GUILD_ID, pid)
    card["free_repulls_available"] = (
        await db.count_free_repulls_available(DB_PATH, GUILD_ID, pid))
    return {"card": card, "free": free, "cost_charged": cost,
            "foil_tier": foil_tier, "portrait_bonus": portrait_bonus,
            "pack_tier": effective_tier["id"]}


@app.post("/api/players/{discord_id}/card/featured")
async def set_card_featured_route(discord_id: str,
                                  body: FeaturedRoundUpdate,
                                  user: CrewUser) -> dict:
    """Crew: set (or, with {"featured": null}, clear) a card's featured
    round. The correction path for featured rounds — featured rounds
    are user-stated, never invented by the system."""
    try:
        card = await db.set_card_featured(
            DB_PATH, GUILD_ID, discord_id, body.featured)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e),
        )
    if card is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "card_not_found"},
        )
    return {"card": card}


@app.get("/api/cards/portrait-queue")
async def list_portrait_queue(user: CrewUser) -> dict:
    """Crew: players with a likeness on file but no generated
    portrait yet, oldest first -- the portrait status view -- plus
    the crew-blocked Golf+ avatars, so crew can review and
    unblock them. New likenesses auto-run on capture (Cayden,
    2026-12-10), so this is normally short: failed / skipped
    items waiting on a manual retry. Placed-portrait players never
    appear (nothing to generate for them).

    Defined BEFORE /api/cards/{serial} below: Starlette matches
    routes in registration order, and {serial} would otherwise
    swallow "portrait-queue" as a serial.
    """
    queue = await db.list_portrait_queue(DB_PATH, GUILD_ID)
    blocked = await db.list_golfplus_portrait_blocked(DB_PATH, GUILD_ID)
    return {"queue": queue, "blocked": blocked}


@app.get("/api/cards/portrait-queue/{discord_id}/golfplus-avatar")
async def get_queue_golfplus_avatar(discord_id: str,
                                    user: CrewUser) -> Response:
    """Crew: the stored Golf+ avatar image for one queued player,
    so crew can judge whether it is human-like — to void a bad
    generated portrait, or to block / unblock the likeness
    (Cayden, 2026-12-10 — the queue is no longer a pre-generation
    review gate; likenesses auto-run on capture). Only a
    source='golfplus' likeness is ever served: an uploaded photo
    is NEVER served by any endpoint (404 for any other source)."""
    photo = await db.get_card_photo(DB_PATH, GUILD_ID, discord_id)
    if photo is None or (photo.get("source") or "") != "golfplus":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "golfplus_avatar_missing",
                    "message": "No Golf+ avatar on file for this "
                               "player."},
        )
    return Response(content=photo["photo"],
                    media_type=photo.get("content_type")
                    or "image/png")


# One portrait batch at a time — a second "Generate all" while one
# is running is a no-op for whoever tapped it.
_portrait_batch_running = False


async def _run_portrait_batch(discord_ids: list[str]) -> None:
    """Generate each queued portrait in turn, oldest first.

    Sequential on purpose: one deploy must not fire dozens of
    simultaneous OpenAI calls. One player's failure never stops the
    batch — the worker records it per player and we move on. A
    player whose generation started elsewhere since the snapshot is
    skipped (the in-flight guard), never duplicated.
    """
    global _portrait_batch_running
    try:
        for did in discord_ids:
            if f"{did}:base" in _portrait_generation_inflight:
                continue
            _portrait_generation_inflight.add(f"{did}:base")
            try:
                await _generate_portrait_for_player(GUILD_ID, did)
            except Exception:
                pass  # worker records failures; never crash the batch
            finally:
                _portrait_generation_inflight.discard(f"{did}:base")
    finally:
        _portrait_batch_running = False


@app.post("/api/cards/portrait-queue/process")
async def process_portrait_queue(user: CrewUser) -> dict:
    """Crew: retry the portraits that did not make themselves —
    failed / skipped items and players minted before Golf+ auto-run
    shipped (Cayden, 2026-12-10 — new likenesses auto-run on
    capture, so this is a RETRY / backfill action, not the path
    portraits normally get made).

    Backfills players minted before the Golf+ auto-download shipped:
    anyone with a Golf+ user id but no likeness on file gets their
    Golf+ avatar fetched + stored + generated at once (best effort,
    20s budget — a slow Golf+ API must never stall the batch).
    Then snapshots the queue oldest-first, skips players already
    being generated, marks the rest `pending`, and runs them
    SEQUENTIALLY in one background task, so the response never
    waits for OpenAI. Returns immediately with the players
    scheduled plus the ones skipped by the portrait rules (each
    with its reason + next-eligible date). A second tap while a
    batch is running returns already_running with nothing scheduled.
    """
    global _portrait_batch_running
    if _portrait_batch_running:
        return {"scheduled": 0, "players": [], "skipped": [],
                "backfilled": 0, "already_running": True}
    backfilled, backfill_started = await _backfill_golfplus_likenesses()
    queue = await db.list_portrait_queue(DB_PATH, GUILD_ID)
    players: list[dict] = []
    skipped: list[dict] = []
    # Crew-blocked Golf+ avatars never reach the queue query (it
    # excludes them), but the batch still reports them as skipped:
    # crew can see WHY a waiting player was not generated.
    for b in await db.list_golfplus_portrait_blocked(DB_PATH, GUILD_ID):
        did = b["discord_id"]
        photo = await db.get_card_photo(DB_PATH, GUILD_ID, did)
        if photo is None or (photo.get("source") or "") != "golfplus":
            continue
        if await db.get_portrait_status(
                DB_PATH, GUILD_ID, did) == "ready":
            continue
        skipped.append({"discord_id": did,
                        "reason": "golfplus_blocked",
                        "next_eligible_at": None})
    for q in queue:
        did = q["discord_id"]
        if f"{did}:base" in _portrait_generation_inflight:
            continue
        elig = await db.portrait_eligibility(DB_PATH, GUILD_ID, did)
        if not elig["allowed"]:
            skipped.append({
                "discord_id": did,
                "reason": elig["reason"],
                "next_eligible_at": elig["next_eligible_at"],
            })
            continue
        players.append(q)
    for p in players:
        await db.mark_portrait_pending(DB_PATH, GUILD_ID, p["discord_id"])
    # Backfilled likenesses were already scheduled by the backfill
    # itself (auto-run): count them as scheduled so the response is
    # honest even though the in-flight guard kept them out of the
    # batch loop above. (With the fake scheduler in tests they are
    # already in `players` — the merge is a no-op there.)
    have = {p["discord_id"] for p in players}
    for q in queue:
        if q["discord_id"] in backfill_started and q["discord_id"] not in have:
            players.append(q)
    if not players:
        return {"scheduled": 0, "players": [], "skipped": skipped,
                "backfilled": backfilled}
    _portrait_batch_running = True
    asyncio.create_task(_run_portrait_batch(
        [p["discord_id"] for p in players]))
    return {"scheduled": len(players), "players": players,
            "skipped": skipped, "backfilled": backfilled}


async def _backfill_golfplus_likenesses() -> tuple[int, list[str]]:
    """Fetch + store Golf+ avatars for minted players who have a
    Golf+ user id but no likeness on file (Cayden, 2026-12-09 --
    the automatic first generation applies to existing members
    too, not just new mints). Best effort per player; a 20s total
    budget keeps a slow Golf+ API from stalling the batch. Returns
    (likenesses stored, discord ids whose generation actually
    started). A newly stored likeness auto-runs at once (Cayden,
    2026-12-10) — the batch no longer waits for a crew tap to
    start it; a time-locked / blocked player stores the likeness
    but never starts (their id is not in the started list).
    """
    import time
    deadline = time.monotonic() + 20.0
    stored = 0
    started: list[str] = []
    try:
        players = await db.list_players_without_likeness(
            DB_PATH, GUILD_ID)
    except Exception:
        return 0, []
    for p in players:
        if time.monotonic() > deadline:
            break
        try:
            if await _ensure_golfplus_likeness(
                    p["discord_id"], p.get("golfplus_username") or ""):
                stored += 1
                if await _trigger_portrait_generation(p["discord_id"]):
                    started.append(str(p["discord_id"]))
        except Exception:
            continue
    return stored, started


@app.get("/api/cards/{serial}")
async def get_card_by_serial_route(serial: str,
                                   user: CurrentUser) -> dict:
    """Look a card up by serial (e.g. GGA-S1-0001). Same hide-my-stats
    rule as the per-player route: a hidden back stays hidden from
    other players (not crew). A serial names the LIVE card."""
    card = await db.get_card_by_serial(DB_PATH, serial)
    if card is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "card_not_found"},
        )
    sees_stats = True
    if (card.get("discord_id") != user["discord_id"]
            and card.get("hide_stats")):
        crew = await fetch_crew_status(user["discord_id"])
        sees_stats = bool(crew)
    return {"card": cards.public_card_view(card, sees_stats)}


# Card photos (Cayden, 2026-12-09): an optional photo a player takes
# at sign-in / on Profile, used ONLY as the likeness reference for
# generating their card portrait. The photo is NEVER shown on the
# card (the card always shows the generated dimpled golf-ball head,
# Josh style) and there is no GET endpoint for it — it lives in the
# DB only so the portrait generator can see it. Opt-in, and removable
# (DELETE) at any time. JPEG / PNG / WebP, max 5 MB.
MAX_CARD_PHOTO_BYTES = 5 * 1024 * 1024
CARD_PHOTO_TYPES = {
    "image/jpeg": "jpeg",
    "image/png": "png",
    "image/webp": "webp",
}


def _sniff_card_photo_bytes(data: bytes) -> str | None:
    """Image kind from the bytes alone (magic-byte sniff), or None.

    The content type comes from what the bytes are, never from a
    header or a URL — a Golf+ CDN download is sniffed this way.
    """
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _sniff_card_photo(data: bytes, content_type: str) -> str | None:
    """Magic-byte check: returns the matching image kind, or None
    when the bytes are not that kind of image."""
    kind = _sniff_card_photo_bytes(data)
    if kind is None or CARD_PHOTO_TYPES.get(content_type) != kind[6:]:
        return None
    return kind


@app.post("/api/players/me/card/photo")
async def upload_my_card_photo(user: CurrentUser,
                               photo: UploadFile = File(...)) -> dict:
    """Store the caller's card photo (likeness reference only).

    Requires a verified gate profile. Re-uploading replaces the
    previous photo. The photo is never returned by any endpoint.
    """
    profile = await db.get_gate_profile(DB_PATH, GUILD_ID,
                                        user["discord_id"])
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "no_gate_profile",
                    "message": "Verify your Golf+ account in Discord "
                               "first."},
        )
    content_type = (photo.content_type or "").lower().strip()
    if content_type not in CARD_PHOTO_TYPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "photo_not_image",
                    "message": "Card photo must be a JPEG, PNG or "
                               "WebP image."},
        )
    data = await photo.read()
    if len(data) > MAX_CARD_PHOTO_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail={"code": "photo_too_large",
                    "message": "Card photo must be 5 MB or smaller."},
        )
    if _sniff_card_photo(data, content_type) is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "photo_not_image",
                    "message": "That file is not a valid "
                               f"{CARD_PHOTO_TYPES[content_type]} image."},
        )
    # Portrait rules (Cayden, 2026-12-09): a new photo is a new
    # portrait, so a time-locked player cannot upload one — 429 with
    # the date it unlocks. The needs-new-photo state is the
    # exception (a new photo IS the remedy), and the first
    # generation is always free. Placed-portrait players still
    # store (legacy behaviour — it never generates).
    elig = await db.portrait_eligibility(DB_PATH, GUILD_ID,
                                         user["discord_id"])
    if not elig["can_upload"]:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"code": "portrait_locked",
                    "reason": elig["reason"],
                    "next_eligible_at": elig["next_eligible_at"],
                    "message": _portrait_lock_message(
                        elig["reason"], elig["next_eligible_at"])},
        )
    await db.save_card_photo(DB_PATH, GUILD_ID, user["discord_id"],
                             data, content_type)
    # Background portrait generation (2026-12-09): never blocks this
    # response — the upload returns now and the portrait appears on
    # the card once it is ready. The row is marked 'pending' HERE
    # (synchronously) so the card JSON reads 'pending' from the
    # moment the upload lands, even before the worker picks it up.
    # Placed-portrait players never generate (their portrait_status
    # stays 'none').
    placed = cards.avatar_asset_path(user["discord_id"]) is not None
    if not placed:
        await db.mark_portrait_pending(DB_PATH, GUILD_ID,
                                       user["discord_id"])
        _schedule_portrait_generation(user["discord_id"])
        # A fresh likeness may complete a missing/failed assigned
        # graphic; a ready one is never touched.
        await _trigger_pull_art_generation(
            user["discord_id"], retry_failed=True)
    return {"stored": True, "has_card_photo": True,
            "content_type": content_type, "bytes": len(data),
            "placed": placed,
            "portrait_status": "none" if placed else "pending"}


@app.delete("/api/players/me/card/photo")
async def delete_my_card_photo(user: CurrentUser) -> dict:
    """Remove the caller's card photo (opt-out). Their portrait then
    falls back to the random features stored on their card."""
    deleted = await db.delete_card_photo(DB_PATH, GUILD_ID,
                                         user["discord_id"])
    return {"deleted": deleted, "has_card_photo": False}


@app.post("/api/players/me/card/golfplus-avatar")
async def use_my_golfplus_avatar(user: CurrentUser) -> dict:
    """Use the caller's Golf+ avatar photo as the likeness reference.

    Requires a verified gate profile. Pulls profileImageUrl from the
    player's own verified Golf+ account — that is what makes it "of
    them" (Cayden, 2026-12-09) — downloads it server-side and stores
    a copy with source='golfplus'. The CDN URL is signed/expiring
    and is never hotlinked or stored. Replaces an uploaded photo:
    one likeness reference per player, latest choice wins. The
    avatar image itself is never shown on the card.
    """
    profile = await db.get_gate_profile(DB_PATH, GUILD_ID,
                                        user["discord_id"])
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "no_gate_profile",
                    "message": "Verify your Golf+ account in Discord "
                               "first."},
        )
    # Portrait rules (Cayden, 2026-12-09): same lock as a photo
    # upload, plus the crew block — a blocked Golf+ avatar cannot
    # be (re-)set at all (409). The needs-new-photo state is the
    # exception: a fresh likeness is the remedy.
    elig = await db.portrait_eligibility(DB_PATH, GUILD_ID,
                                         user["discord_id"])
    if not elig["can_use_golfplus"]:
        if elig["reason"] == "golfplus_blocked":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "golfplus_blocked",
                        "reason": "golfplus_blocked",
                        "message": _portrait_lock_message(
                            "golfplus_blocked", None)},
            )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"code": "portrait_locked",
                    "reason": elig["reason"],
                    "next_eligible_at": elig["next_eligible_at"],
                    "message": _portrait_lock_message(
                        elig["reason"], elig["next_eligible_at"])},
        )
    url = await fetch_golfplus_profile_image_url(
        profile["golf_username"])
    if url is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "golfplus_avatar_missing",
                    "message": "Golf+ has no avatar photo for that "
                               "username."},
        )
    downloaded = await download_golfplus_avatar(url)
    if downloaded is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "golfplus_avatar_download_failed",
                    "message": "Could not download a valid avatar "
                               "image from Golf+ — try again shortly."},
        )
    data, content_type = downloaded
    await db.save_card_photo(DB_PATH, GUILD_ID, user["discord_id"],
                             data, content_type, source="golfplus")
    # Auto-run (Cayden, 2026-12-10): a Golf+ likeness generates in
    # the background exactly like an uploaded photo — no crew review
    # step, no Generate-all tap. Marked 'pending' synchronously so
    # the card JSON reads 'pending' from the moment it lands.
    placed = cards.avatar_asset_path(user["discord_id"]) is not None
    if not placed:
        await db.mark_portrait_pending(DB_PATH, GUILD_ID,
                                       user["discord_id"])
        _schedule_portrait_generation(user["discord_id"])
        # A fresh likeness may complete a missing/failed assigned
        # graphic; a ready one is never touched.
        await _trigger_pull_art_generation(
            user["discord_id"], retry_failed=True)
    return {"stored": True, "has_card_photo": True,
            "avatar_source": "golfplus",
            "content_type": content_type, "bytes": len(data),
            "placed": placed,
            "portrait_status": "none" if placed else "pending"}


@app.delete("/api/players/me/card/golfplus-avatar")
async def remove_my_golfplus_avatar(user: CurrentUser) -> dict:
    """Remove the Golf+ avatar reference — only when that is what is
    on file. An uploaded photo is left untouched (404)."""
    deleted = await db.delete_card_photo(DB_PATH, GUILD_ID,
                                         user["discord_id"],
                                         source="golfplus")
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "golfplus_avatar_missing",
                    "message": "No Golf+ avatar on file."},
        )
    return {"deleted": True, "has_card_photo": False}


# --------------------------------------------------------------------------
# Server-generated portraits (Cayden, 2026-12-09 — portrait automation):
# when a player uploads a card photo or sets their Golf+ avatar, the
# API generates their dimpled golf-ball-head portrait in the
# BACKGROUND and stores it in db.generated_portraits (blob in SQLite,
# same pattern as card_photos, so it survives restarts). The upload
# response never waits for generation — it returns as today, and the
# card flips to the generated portrait (avatar_url) once it is ready.
# Precedence: placed portrait (cards.AVATAR_PORTRAITS) > generated
# portrait > stash avatar > trait-drawn placeholder. Generation is
# skipped entirely for placed-portrait players — their portraits are
# never regenerated or replaced. (No placed players right now:
# HASKE23's placed portrait was retired 2026-12-09, Alumec's Josh
# was un-placed 2026-12-10.)
#
# OpenAI call (verified against the OpenAI API docs, 2026-12-09):
# POST https://api.openai.com/v1/images/edits, multipart/form-data,
# the likeness image as the `image` part + the shared prompt from
# cards.portrait_prompt (same builder the bot script uses — one
# prompt, one place). /v1/images/generations is text-to-image ONLY,
# so it cannot take a likeness input; the edits endpoint is the one
# that accepts an image. Model: gpt-image-1 was SHUT DOWN on
# 2026-10-23 and gpt-image-1.5 followed on 2026-12-01 (OpenAI
# deprecations page, checked 2026-12-09), so the default is
# gpt-image-2.6-sunburst — OpenAI's current image model, which
# supports /v1/images/edits; override with PORTRAIT_IMAGE_MODEL.
# 1024x1024, medium quality (~$0.044 per portrait at 2.6 rates:
# 1,449 output tokens x $30/1M, plus a small input charge).
# Plain httpx — no new dependency (the openai SDK is not installed).
# The key comes from OPENAI_API_KEY in the environment ONLY, is read
# at call time, and is NEVER logged, printed, stored, or sent
# anywhere except the Authorization header of this one call.
# --------------------------------------------------------------------------
PORTRAIT_IMAGE_MODEL_DEFAULT = "gpt-image-2.6-sunburst"
PORTRAIT_IMAGE_URL = "https://api.openai.com/v1/images/edits"
PORTRAIT_GENERATION_TIMEOUT_S = 180.0
PORTRAIT_MAX_ATTEMPTS = 3  # attempts per generation, consecutive
# (Cayden, 2026-12-09: retry until it succeeds, up to 3; 3 failures
# in a row means the player must upload a NEW photo). Retries cover
# ANY failure now — a 400 from a bad likeness is just as retryable
# as a 500; the strike counter in db.generated_portraits is the
# backstop, not the error kind.
PORTRAIT_MAX_IMAGE_BYTES = 5 * 1024 * 1024


class PortraitGenerationError(Exception):
    """A portrait generation failure. `transient` marks failures
    worth one retry (network errors, 429s, 5xxs); anything else
    (bad request, bad image back) fails at once."""

    def __init__(self, message: str, transient: bool = False):
        super().__init__(message)
        self.transient = transient


async def generate_portrait_image(likeness: bytes, content_type: str,
                                  prompt: str, *,
                                  api_key: str | None = None,
                                  model: str | None = None
                                  ) -> tuple[bytes, str]:
    """Call OpenAI's image-edits endpoint with a likeness image.

    Returns (image bytes, mime type). Raises PortraitGenerationError
    on any failure — the message is a safe diagnostic, never a key
    and never a response body. Monkeypatchable in tests
    (main.generate_portrait_image) so the suite never hits OpenAI.
    """
    key = (api_key if api_key is not None
           else os.environ.get("OPENAI_API_KEY") or "")
    if not key:
        raise PortraitGenerationError("openai_api_key_missing")
    model = model or os.environ.get(
        "PORTRAIT_IMAGE_MODEL", PORTRAIT_IMAGE_MODEL_DEFAULT)
    ext = {"image/jpeg": "jpg", "image/png": "png",
           "image/webp": "webp"}.get(content_type or "", "png")
    files = {"image": (f"likeness.{ext}", likeness, content_type)}
    data = {"model": model, "prompt": prompt, "size": "1024x1024",
            "quality": "medium", "output_format": "png", "n": "1"}
    try:
        async with httpx.AsyncClient(
                timeout=PORTRAIT_GENERATION_TIMEOUT_S) as client:
            resp = await client.post(
                PORTRAIT_IMAGE_URL,
                headers={"Authorization": f"Bearer {key}"},
                files=files, data=data)
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        raise PortraitGenerationError(
            f"openai_request_failed:{type(e).__name__}",
            transient=True) from e
    return await _portrait_image_from_response(resp)


async def _portrait_image_from_payload(payload) -> tuple[bytes, str]:
    """(image bytes, mime) from an OpenAI image-response payload.

    Shared by the edits and generations callers: b64_json first
    (what gpt-image models return), a URL download as fallback.
    Raises PortraitGenerationError on an empty / bad payload.
    """
    items = payload.get("data") if isinstance(payload, dict) else None
    if not items:
        raise PortraitGenerationError("openai_empty_response")
    first = items[0] or {}
    if first.get("b64_json"):
        try:
            image = base64.b64decode(first["b64_json"], validate=True)
        except (ValueError, TypeError):
            raise PortraitGenerationError("openai_bad_image") from None
    elif first.get("url"):
        # gpt-image models return b64_json; a URL is only a fallback.
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                dl = await client.get(first["url"])
            dl.raise_for_status()
            image = dl.content
        except httpx.HTTPError:
            raise PortraitGenerationError(
                "openai_url_download_failed", transient=True) from None
    else:
        raise PortraitGenerationError("openai_empty_response")
    kind = _sniff_card_photo_bytes(image)
    if kind is None:
        raise PortraitGenerationError("openai_bad_image")
    if len(image) > PORTRAIT_MAX_IMAGE_BYTES:
        raise PortraitGenerationError("openai_image_too_large")
    return image, kind


async def _portrait_image_from_response(resp) -> tuple[bytes, str]:
    """(image bytes, mime) from one OpenAI image response: the
    status check (429/5xx transient, other 4xx not) plus the
    payload handling. Shared by both image callers."""
    if resp.status_code == 429 or resp.status_code >= 500:
        raise PortraitGenerationError(
            f"openai_http_{resp.status_code}", transient=True)
    if resp.status_code >= 400:
        raise PortraitGenerationError(
            f"openai_http_{resp.status_code}", transient=False)
    try:
        payload = resp.json()
    except ValueError:
        raise PortraitGenerationError("openai_bad_response") from None
    return await _portrait_image_from_payload(payload)


PORTRAIT_IMAGE_GENERATIONS_URL = (
    "https://api.openai.com/v1/images/generations")


async def generate_portrait_image_from_prompt(
        prompt: str, *, api_key=None,
        model: str | None = None) -> tuple[bytes, str]:
    """Call OpenAI's image-generations endpoint with a prompt only
    (no likeness image). Used for a feature-only (re)generation --
    HASKE23, 2026-12-09: un-placed, remade from his stored random
    features with the fixed prompt. Same model / size / quality and
    response handling as generate_portrait_image. Monkeypatchable
    in tests (main.generate_portrait_image_from_prompt) so the
    suite never hits OpenAI.
    """
    key = (api_key if api_key is not None
           else os.environ.get("OPENAI_API_KEY") or "")
    if not key:
        raise PortraitGenerationError("openai_api_key_missing")
    model = model or os.environ.get(
        "PORTRAIT_IMAGE_MODEL", PORTRAIT_IMAGE_MODEL_DEFAULT)
    payload = {"model": model, "prompt": prompt, "size": "1024x1024",
               "quality": "medium", "output_format": "png", "n": "1"}
    try:
        async with httpx.AsyncClient(
                timeout=PORTRAIT_GENERATION_TIMEOUT_S) as client:
            resp = await client.post(
                PORTRAIT_IMAGE_GENERATIONS_URL,
                headers={"Authorization": f"Bearer {key}"},
                json=payload)
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        raise PortraitGenerationError(
            f"openai_request_failed:{type(e).__name__}",
            transient=True) from e
    return await _portrait_image_from_response(resp)


PORTRAIT_ARCHIVE_EXTS = {"image/png": "png", "image/jpeg": "jpg",
                         "image/webp": "webp"}


def _portrait_archive_dir() -> str:
    """Where generated portraits are archived on disk (Cayden,
    2026-12-09): <dirname(DB_PATH)>/portraits by default -- on
    Render the DB is /data/tournament_bot.db, so the archive lands
    on the persistent disk at /data/portraits and survives deploys.
    Never under the git repo, never a commit per portrait.
    PORTRAIT_ARCHIVE_DIR overrides it (tests point it at a temp
    dir). Read per call so the override can change.
    """
    override = (os.environ.get("PORTRAIT_ARCHIVE_DIR") or "").strip()
    if override:
        return override
    return os.path.join(
        os.path.dirname(os.path.abspath(DB_PATH)), "portraits")


def _archive_timestamp(generated_at: str | None) -> str:
    """ISO datetime -> 'YYYYMMDDTHHMMSSZ' for the archive
    filename; now when unparseable."""
    try:
        dt = (datetime.fromisoformat(generated_at)
              if generated_at else None)
    except (ValueError, TypeError):
        dt = None
    if dt is None:
        dt = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _archive_portrait_file(discord_id: str, generation_id: int,
                           generated_at: str | None,
                           image: bytes, mime: str) -> str | None:
    """Write one successful portrait to the on-disk archive:
    <archive>/<discord_id>/<timestamp>-<generation-id>.<ext>.
    Every successful generation is kept, never overwritten -- the
    history is the point (a future-season card may reuse an older
    portrait as its placeholder). Atomic (temp file + os.replace).
    Returns the path, or None on any failure (logged, never
    raised): a failed write must NEVER fail the generation -- the
    DB blob is the source of truth for serving.
    """
    try:
        ext = PORTRAIT_ARCHIVE_EXTS.get(mime or "", "png")
        player_dir = os.path.join(_portrait_archive_dir(),
                                  str(discord_id))
        os.makedirs(player_dir, exist_ok=True)
        name = (f"{_archive_timestamp(generated_at)}-"
                f"{generation_id}.{ext}")
        final = os.path.join(player_dir, name)
        if os.path.exists(final):
            return final
        fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=player_dir)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(image)
            os.replace(tmp, final)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return final
    except Exception:
        logging.getLogger("vgc.portraits").exception(
            "portrait archive write failed for %s", discord_id)
        return None


async def _backfill_portrait_archive() -> int:
    """Archive every ready portrait missing an archive file
    (Cayden, 2026-12-09): the two live portraits generated before
    the archive shipped (Baron GGA-S1-0003, Goodknight GGA-S1-0004)
    exist as DB blobs with no file. Runs at startup; also callable
    directly (tests). A portrait predating the history table gets
    a history row first (from its updated_at), so the generation
    counts and the file has an id to key off. Returns how many
    files were written. Never raises.
    """
    try:
        rows = await db.list_ready_portraits_for_archive(
            DB_PATH, GUILD_ID)
    except Exception:
        logging.getLogger("vgc.portraits").exception(
            "portrait archive backfill list failed")
        return 0
    stored = 0
    for row in rows:
        try:
            path = row.get("archive_path")
            if path and os.path.exists(path):
                continue
            # Never archive a legacy bonus (ready row newer than its
            # latest generation by more than the save window) into a
            # prior generation's file -- that evidence must stay
            # intact (Cayden, 2026-12-11).
            if row.get("generated_at") and row.get("updated_at"):
                try:
                    _gen = datetime.fromisoformat(row["generated_at"])
                    _upd = datetime.fromisoformat(row["updated_at"])
                    if (_upd - _gen).total_seconds() > 5:
                        continue
                except (ValueError, TypeError):
                    pass
            gen_id = row.get("generation_id")
            gen_at = row.get("generated_at")
            if gen_id is None:
                gen_id = await db.record_portrait_generation(
                    DB_PATH, GUILD_ID, row["discord_id"],
                    row.get("likeness_source") or "upload",
                    generated_at=row.get("updated_at"))
                gen_at = row.get("updated_at")
            final = _archive_portrait_file(
                row["discord_id"], gen_id, gen_at,
                row["image"], row.get("content_type") or "image/png")
            if final:
                await db.set_portrait_generation_archive_path(
                    DB_PATH, gen_id, final)
                stored += 1
        except Exception:
            logging.getLogger("vgc.portraits").exception(
                "portrait archive backfill failed for %s",
                row.get("discord_id"))
            continue
    return stored


async def _mark_generation_failed(guild_id, did, state, special_kind,
                                  scene, reason,
                                  count_attempt=True,
                                  origin=None) -> None:
    """Failure lands on the row that was generating: a special's own
    state row (never a base strike) or the base portrait."""
    if special_kind is not None:
        await db.mark_special_portrait_failed(
            DB_PATH, guild_id, did, state["card_season"],
            state["state_version"], special_kind, reason, scene,
            origin=origin)
    else:
        await db.mark_portrait_failed(
            DB_PATH, guild_id, did, reason,
            count_attempt=count_attempt)


async def _generate_portrait_for_player(guild_id, discord_id: str, *,
                                        force: bool = False,
                                        bonus: bool = False,
                                        championship_scene: str | None = None,
                                        captured_state: dict | None = None
                                        ) -> str:
    """Generate one player's portrait from their likeness on file --
    or, for a crew regenerate (force=True) with no likeness on
    file, from the card's stored random features (HASKE23,
    2026-12-09 -- un-placed, remade with the fixed prompt).

    ``bonus`` is pull-triggered exact artwork (the 1-in-5
    championship bonus or assigned T3/T4 full art): it bypasses the
    history gate (grace / regens / 8-month cooldown), ignores banked
    strikes, records no strike and no portrait_generations row, so
    it consumes no budget and moves no clock. It still respects a
    placed portrait, a crew-blocked Golf+ likeness, a missing key
    (failed special, assignment kept) and nothing to generate
    from; with no likeness it uses the stored features, exactly as
    the championship bonus always has. A NORMAL photo/Golf+
    generation is the base headshot only and never creates or
    reclassifies the assigned artwork; callers may separately complete
    a missing/failed assigned graphic, never a ready one.
    Crew force remakes the current exact assigned special when there
    is one (same kind/scene), else the base -- a legacy unknown
    T3/T4 crew graphic records no scene.

    Returns a short outcome ('ready' | 'failed' | 'failed_no_key' |
    'skipped_placed' | 'skipped_locked' | 'no_likeness' | 'no_card' |
    'already_ready'). Never raises for a generation failure — the
    failure is recorded in generated_portraits (status 'failed' +
    reason + a strike toward the 3-in-a-row limit) so the crew
    regenerate endpoint can pick it up. A player with no card yet
    stays pending: the mint path triggers generation once the card
    exists (a portrait's features come from the card's stored
    random set, so generating before mint would use the wrong face).
    Up to 3 attempts per generation (any failure is retried); a
    missing OpenAI key fails at once without counting a strike.
    The eligibility rules (grace window, 8-month cooldown, block)
    are checked here too, so a stale scheduled task can never
    generate a portrait the rules forbid — crew cannot bypass the
    lock, not even with force=True.
    """
    did = str(discord_id)
    if cards.avatar_asset_path(did) is not None:
        return "skipped_placed"
    photo = await db.get_card_photo(DB_PATH, guild_id, did)
    card = await db.get_player_card(DB_PATH, guild_id, did)
    if card is None:
        return "no_card"
    # Pull-specific art belongs to the state captured when it was
    # obtained, stored separately from the base. A later re-pull
    # mid-generation cannot redirect it: the finished special
    # updates only its own state's special row.
    state = captured_state or {
        "card_season": card["card_season"],
        "state_version": int(card.get("state_version") or 1),
        "foil_tier": int(card.get("foil_tier") or 0),
        "artwork_kind": card.get("artwork_kind"),
        "artwork_scene": card.get("artwork_scene")}
    assigned = state.get("artwork_kind")
    scene = state.get("artwork_scene")
    if bonus and championship_scene is not None:
        special_kind, scene = "championship", championship_scene
    elif bonus or (force and assigned in ("full_art", "championship")
                   and scene):
        special_kind = assigned if assigned in (
            "full_art", "championship") else None
    elif (force and state["foil_tier"] >= 3
          and assigned in (None, "full_art") and not scene):
        special_kind, scene = "full_art", None  # legacy, unrecorded
    else:
        special_kind, scene = None, None  # normal base headshot
    if bonus and special_kind is None:
        return "no_pull_art"
    special_origin = (
        "pull_bonus" if bonus and special_kind == "championship"
        else "pull_full_art" if bonus else "normal")
    if photo is None and not force and not bonus:
        # Only a crew regenerate (force=True) may generate from
        # the card's stored features alone (HASKE23, 2026-12-09 --
        # un-placed, remade with the fixed prompt). Every other
        # trigger needs a likeness on file.
        return "no_likeness"
    if photo is None and bonus:
        # Bonus with no likeness: generate from the card's stored
        # random features (like a crew force-regenerate) — but only
        # when the card HAS a stored set. No likeness and no
        # features means nothing to generate from: skip silently,
        # never fail the re-pull.
        if not (card.get("avatar_features") or {}):
            return "no_likeness"
    if not force and not bonus and special_kind is None:
        status = await db.get_portrait_status(DB_PATH, guild_id, did)
        if status == "ready":
            portrait = await db.get_generated_portrait(
                DB_PATH, guild_id, did)
            if (portrait and portrait.get("image")
                    and portrait.get("updated_at")
                    and photo.get("uploaded_at")
                    and portrait["updated_at"] >= photo["uploaded_at"]):
                return "already_ready"
    # Crew cannot bypass the normal lock, not even with force=True.
    # Pull art bypasses the history gate only: a crew-blocked Golf+
    # likeness never generates in any mode.
    if (photo is not None and (photo.get("source") or "") == "golfplus"
            and await db.is_golfplus_portrait_blocked(
                DB_PATH, guild_id, did)):
        return "skipped_locked"
    if not bonus:
        elig = await db.portrait_eligibility(DB_PATH, guild_id, did)
        if not elig["allowed"]:
            return "skipped_locked"
    features = card.get("avatar_features") or {}
    if not cards.is_valid_avatar_features(features):
        # Old / partial stored set: keep the keys it already has and
        # randomly fill only the missing ones — never re-roll the
        # whole look (same rule as the bot portrait script).
        features = cards.fill_avatar_features(features)
    prompt = cards.portrait_prompt(
        features, photo is not None,
        likeness_kind=(photo.get("source") or "upload")
        if photo is not None else "photo",
        # A base generation is always the headshot, whatever tier
        # the live state wears; a special uses its exact tier and
        # ASSIGNED scene (never a prompt-time re-roll).
        foil_tier=state["foil_tier"] if special_kind else 0,
        championship_scene=scene if special_kind == "championship"
        else None,
        full_art_scene=scene if special_kind == "full_art" else None)
    if special_kind is not None:
        await db.mark_special_portrait_pending(
            DB_PATH, guild_id, did, state["card_season"],
            state["state_version"], special_kind, scene,
            origin=special_origin)
    else:
        await db.mark_portrait_pending(DB_PATH, guild_id, did)
    api_key = os.environ.get("OPENAI_API_KEY") or ""
    if not api_key:
        # A missing key is a server-side problem, not a bad likeness:
        # record the failure WITHOUT counting a strike, so the player
        # is never forced to re-upload because the server had no key.
        await _mark_generation_failed(
            guild_id, did, state, special_kind, scene,
            "openai_api_key_missing", count_attempt=False,
            origin=special_origin)
        return "failed_no_key"
    # Strikes already banked against this likeness (0 on a fresh one)
    # leave fewer tries in this call: 3 consecutive failures total,
    # across triggers, is the limit. A bonus ignores banked strikes
    # (it is not gated by the portrait rules at all): a full 3
    # attempts, whatever the failure history says.
    row = await db.get_generated_portrait(DB_PATH, guild_id, did)
    banked = int(row.get("attempts") or 0) if row else 0
    remaining = (PORTRAIT_MAX_ATTEMPTS if special_kind is not None
                 else max(0, PORTRAIT_MAX_ATTEMPTS - banked))
    for attempt in range(remaining):
        try:
            if photo is not None:
                image, mime = await generate_portrait_image(
                    photo["photo"],
                    photo.get("content_type") or "image/png",
                    prompt, api_key=api_key)
            else:
                # Feature-only: no likeness image exists, so the
                # generations endpoint gets the prompt alone.
                image, mime = await generate_portrait_image_from_prompt(
                    prompt, api_key=api_key)
            if special_kind is not None:
                # Special: exact captured state only, no base
                # overwrite, no history row / budget / clock move.
                await db.save_special_portrait(
                    DB_PATH, guild_id, did, state["card_season"],
                    state["state_version"], special_kind, image, mime,
                    scene, origin=special_origin)
                gen_id = 0
            else:
                gen_id = await db.save_generated_portrait(
                    DB_PATH, guild_id, did, image, mime)
            # Archive (Cayden, 2026-12-09): every successful
            # generation is also written to disk (future-season
            # placeholder material). A failed write never fails
            # the generation -- the blob is the source of truth. A
            # bonus has no history row, so no generation id — the
            # archive step is skipped for it.
            if gen_id:
                archived = _archive_portrait_file(
                    did, gen_id, datetime.now(timezone.utc).isoformat(),
                    image, mime)
                if archived:
                    await db.set_portrait_generation_archive_path(
                        DB_PATH, gen_id, archived)
            return "ready"
        except PortraitGenerationError as e:
            await _mark_generation_failed(
                guild_id, did, state, special_kind,
                scene, str(e)[:200],
                # A failed bonus never counts a strike (Cayden,
                # 2026-12-10): it must never push the player into
                # needs-new-photo — the bonus is free, its failure
                # costs the player nothing.
                count_attempt=not bonus,
                origin=special_origin)
        except Exception as e:  # never let a worker crash the loop
            await _mark_generation_failed(
                guild_id, did, state, special_kind,
                scene, type(e).__name__,
                count_attempt=not bonus, origin=special_origin)
            break
    return "failed"


# In-flight generations: one base per player plus one per exact
# pull state, so a new likeness can make the base and complete its
# assigned art without either duplicating the other.
_portrait_generation_inflight: set[str] = set()


def _schedule_portrait_generation(discord_id: str, *,
                                  force: bool = False,
                                  bonus: bool = False,
                                  championship_scene: str | None = None,
                                  captured_state: dict | None = None
                                  ) -> bool:
    """Kick off background generation for one player (never blocks
    the caller). Returns False when one is already running for them.
    The task runs on the server's event loop via asyncio.create_task
    — no await in the request handler, so the upload response is
    never held up by OpenAI. ``bonus`` + ``championship_scene``
    carry the foil portrait bonus (Cayden, 2026-12-10) through to
    the worker."""
    did = str(discord_id)
    key = (f"{did}:pull:{captured_state.get('card_season')}:"
           f"{captured_state.get('state_version')}"
           if bonus and captured_state else f"{did}:base")

    async def _run():
        try:
            await _generate_portrait_for_player(
                GUILD_ID, did, force=force, bonus=bonus,
                championship_scene=championship_scene,
                captured_state=captured_state)
        except Exception:
            pass  # the worker records failures; never crash the loop
        finally:
            _portrait_generation_inflight.discard(key)

    if key in _portrait_generation_inflight:
        return False
    _portrait_generation_inflight.add(key)
    asyncio.create_task(_run())
    return True


async def _trigger_pull_art_generation(
        discord_id: str, *, retry_failed: bool = False) -> bool:
    """Start the current state's EXACT assigned pull art if it has
    never been attempted (or, with ``retry_failed``, failed).

    Championship and T3/T4 full art only; normal/unknown states,
    ready or pending graphics, placed portraits, a blocked Golf+
    likeness, and no likeness + no stored features schedule nothing
    -- the assignment stays with its fallback either way. A
    ready graphic is never overwritten by a later likeness.
    Marked pending synchronously so polling sees it at once; the
    in-flight guard is per exact state, so retries/races cannot
    duplicate an OpenAI call for that state in this process."""
    did = str(discord_id)
    if cards.avatar_asset_path(did) is not None:
        return False
    card = await db.get_player_card(DB_PATH, GUILD_ID, did)
    if (card is None
            or card.get("artwork_kind")
            not in ("full_art", "championship")
            or not cards.is_valid_artwork_assignment(
                card.get("base_rarity"), card.get("foil_tier"),
                card.get("artwork_kind"), card.get("artwork_scene"))):
        return False
    special = await db.get_special_portrait(
        DB_PATH, GUILD_ID, did, card["card_season"],
        int(card.get("state_version") or 1))
    if special is not None and not (
            retry_failed and special.get("status") == "failed"):
        return False
    photo = await db.get_card_photo(DB_PATH, GUILD_ID, did)
    if photo is None and not (card.get("avatar_features") or {}):
        return False
    if (photo is not None and (photo.get("source") or "") == "golfplus"
            and await db.is_golfplus_portrait_blocked(
                DB_PATH, GUILD_ID, did)):
        return False
    state = {"card_season": card["card_season"],
             "state_version": int(card.get("state_version") or 1),
             "foil_tier": int(card.get("foil_tier") or 0),
             "artwork_kind": card["artwork_kind"],
             "artwork_scene": card["artwork_scene"]}
    await db.mark_special_portrait_pending(
        DB_PATH, GUILD_ID, did, state["card_season"],
        state["state_version"], state["artwork_kind"],
        state["artwork_scene"],
        origin=("pull_bonus" if state["artwork_kind"] == "championship"
                else "pull_full_art"))
    return _schedule_portrait_generation(
        did, bonus=True,
        championship_scene=(state["artwork_scene"]
                            if state["artwork_kind"] == "championship"
                            else None),
        captured_state=state)


async def _trigger_portrait_generation(
        discord_id: str, *, retry_pull_failed: bool = False) -> bool:
    """Schedule the normal base generation when a likeness is on
    file and eligible, and separately complete missing assigned
    pull art. The base never reclassifies the assignment;
    pull art is history-gate-free, so it is attempted even when the
    base is locked or there is no likeness (stored features).
    Returns whether the BASE was scheduled (existing callers)."""
    did = str(discord_id)
    await _trigger_pull_art_generation(
        did, retry_failed=retry_pull_failed)
    elig = await db.portrait_eligibility(DB_PATH, GUILD_ID, did)
    if not elig["allowed"]:
        return False
    photo = await db.get_card_photo(DB_PATH, GUILD_ID, did)
    if photo is None:
        return False
    return _schedule_portrait_generation(did)

def _portrait_lock_message(reason: str | None,
                           next_eligible_at: str | None) -> str:
    """Human message for a time-locked portrait (429/409 details)."""
    date = _format_portrait_date(next_eligible_at)
    if reason == "grace_regens_used":
        return ("You have used your 3 portrait changes for this "
                "card's first 3 weeks"
                + (f" — your next portrait is available {date}."
                   if date else "."))
    if reason == "cooldown":
        return ("Your portrait is set"
                + (f" until {date}" if date else "")
                + " — a new portrait is allowed 8 months after the "
                  "last one.")
    if reason == "needs_new_photo":
        return ("The last portrait failed 3 times — upload a new "
                "photo to try again.")
    if reason == "golfplus_blocked":
        return ("Your Golf+ avatar was set aside by crew — upload a "
                "photo for your portrait instead.")
    return "A new portrait is not available right now."


def _format_portrait_date(next_eligible_at: str | None) -> str | None:
    """ISO datetime -> 'Aug 10, 2027', or None when unparseable."""
    if not next_eligible_at:
        return None
    try:
        dt = datetime.fromisoformat(next_eligible_at)
    except (ValueError, TypeError):
        return None
    return dt.strftime("%b %d, %Y")


async def _ensure_golfplus_likeness(discord_id: str,
                                    golf_username: str,
                                    profile_image_url: str | None = None
                                    ) -> bool:
    """Best-effort: download + store the player's Golf+ avatar as
    their likeness (source 'golfplus') when they have no likeness on
    file — the automatic first generation (Cayden, 2026-12-09).
    Never raises, never overwrites an existing likeness, never
    stores one for a blocked or placed player. Returns True when a
    likeness was stored. The portrait itself is triggered by the
    caller via _trigger_portrait_generation (mint paths) or right
    after the backfill store — Golf+ likenesses auto-run like photo
    uploads (Cayden, 2026-12-10, no crew review step).
    """
    did = str(discord_id)
    try:
        if await db.has_card_photo(DB_PATH, GUILD_ID, did):
            return False
        if cards.avatar_asset_path(did) is not None:
            return False
        if await db.is_golfplus_portrait_blocked(DB_PATH, GUILD_ID, did):
            return False
        url = profile_image_url
        if not isinstance(url, str) or not url.strip():
            url = await fetch_golfplus_profile_image_url(golf_username)
        if not url:
            return False
        downloaded = await download_golfplus_avatar(url)
        if downloaded is None:
            return False
        data, content_type = downloaded
        await db.save_card_photo(DB_PATH, GUILD_ID, did, data,
                                 content_type, source="golfplus")
        await db.mark_portrait_pending(DB_PATH, GUILD_ID, did)
        return True
    except Exception:
        return False


@app.get("/api/players/{discord_id}/card/portrait")
async def get_player_card_portrait(discord_id: str,
                                   user: CurrentUser) -> Response:
    """Serve one player's server-generated portrait.

    Same visibility as the card front: any authenticated member may
    view it (hide_stats only ever hides the card BACK). 404 when no
    generated portrait is ready — a placed portrait lives in the app
    bundle instead, and the likeness photo itself is NEVER served by
    any endpoint."""
    target = user["discord_id"] if discord_id == "me" else discord_id
    # Current state's special, else the base -- never an old pull's.
    portrait = await db.get_live_card_portrait(DB_PATH, GUILD_ID, target)
    if portrait is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "portrait_not_ready",
                    "message": "No generated portrait is ready for "
                               "this player yet."},
        )
    return Response(content=portrait["image"],
                    media_type=portrait.get("content_type")
                    or "image/png")


@app.post("/api/players/{discord_id}/card/portrait/regenerate")
async def regenerate_player_card_portrait(discord_id: str,
                                          user: CrewUser) -> dict:
    """Crew: (re)generate one player's portrait — also the retry for
    a failed generation. 404 when no likeness is on file; 409 when
    the player already has a placed portrait (those are never
    regenerated). The portrait rules apply here too: a time-locked
    portrait is 429 (with the unlock date), a blocked
    Golf+ avatar or a 3-strike failure is 409. Queues
    immediately (status reads 'pending') and generates
    in the background."""
    photo = await db.get_card_photo(DB_PATH, GUILD_ID, discord_id)
    if photo is None:
        # Feature-only (HASKE23, 2026-12-09 -- un-placed, remade
        # from his stored random features): the crew regenerate
        # may run from the stored set. No likeness AND no stored
        # features is still a 404 -- there is nothing to generate
        # from.
        card = await db.get_player_card(DB_PATH, GUILD_ID, discord_id)
        features = (card or {}).get("avatar_features") or {}
        if not features:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "no_likeness_on_file",
                        "message": "No card photo or Golf+ avatar is "
                                   "on file for this player, and no "
                                   "stored features either."},
            )
    if cards.avatar_asset_path(discord_id) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "placed_portrait_exists",
                    "message": "This player already has a placed "
                               "portrait — generated portraits never "
                               "replace one."},
        )
    # Portrait rules (Cayden, 2026-12-09): crew cannot bypass
    # the lock — a time-locked portrait is 429 with the unlock
    # date, a blocked Golf+ avatar or a 3-strike failure is 409.
    elig = await db.portrait_eligibility(DB_PATH, GUILD_ID, discord_id)
    if not elig["allowed"]:
        reason = elig["reason"]
        if reason in ("grace_regens_used", "cooldown"):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={"code": "portrait_locked", "reason": reason,
                        "next_eligible_at": elig["next_eligible_at"],
                        "message": _portrait_lock_message(
                            reason, elig["next_eligible_at"])},
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": reason or "portrait_locked",
                    "reason": reason,
                    "next_eligible_at": elig["next_eligible_at"],
                    "message": _portrait_lock_message(
                        reason, elig["next_eligible_at"])},
        )
    _card = await db.get_player_card(DB_PATH, GUILD_ID, discord_id)
    if (_card is not None and _card.get("artwork_kind")
            in ("full_art", "championship")
            and _card.get("artwork_scene")):
        # Crew remake of the EXACT assigned graphic; same combo.
        await db.mark_special_portrait_pending(
            DB_PATH, GUILD_ID, discord_id, _card["card_season"],
            int(_card.get("state_version") or 1),
            _card["artwork_kind"], _card["artwork_scene"],
            origin="normal")
    elif (_card is not None and int(_card.get("foil_tier") or 0) >= 3
            and _card.get("artwork_kind") in (None, "full_art")
            and not _card.get("artwork_scene")):
        await db.mark_special_portrait_pending(
            DB_PATH, GUILD_ID, discord_id, _card["card_season"],
            int(_card.get("state_version") or 1), "full_art",
            origin="normal")
    else:
        await db.mark_portrait_pending(DB_PATH, GUILD_ID, discord_id)
    _schedule_portrait_generation(discord_id, force=True)
    return {"scheduled": True, "discord_id": str(discord_id),
            "portrait_status": "pending"}


class GolfplusBlockUpdate(BaseModel):
    blocked: bool


@app.post("/api/players/{discord_id}/card/golfplus-block")
async def set_golfplus_portrait_block(discord_id: str,
                                      body: GolfplusBlockUpdate,
                                      user: CrewUser) -> dict:
    """Crew: block (or unblock) a player's Golf+ avatar as a
    portrait likeness (Cayden, 2026-12-09 -- portrait rules).
    Blocked: the avatar is not human-like (logo, animal, text)
    and never generates -- the player keeps their stash avatar
    for the Golf+ path (they may still upload a photo). Unblock
    is the correction path: the likeness stays on file, so the
    player returns to the queue. 404 when the player has no card.
    """
    card = await db.get_player_card(DB_PATH, GUILD_ID, discord_id)
    if card is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "card_not_found"},
        )
    blocked = await db.set_golfplus_portrait_blocked(
        DB_PATH, GUILD_ID, discord_id, bool(body.blocked),
        blocked_by=user["discord_id"])
    if not blocked:
        # Auto-run resumes (Cayden, 2026-12-10): the likeness is
        # back on the table, so it generates like any other — no
        # crew tap needed after unblocking. Skips silently when
        # the portrait rules forbid it.
        await _trigger_portrait_generation(discord_id)
    return {"discord_id": str(discord_id), "golfplus_blocked": blocked}


@app.post("/api/players/{discord_id}/card/portrait/void")
async def void_player_card_portrait(discord_id: str,
                                    user: CrewUser) -> dict:
    """Crew: void a generated portrait that came out wrong
    (Cayden, 2026-12-09 -- Baron + Goodknight: the model pasted
    the photo's human face onto the ball). Deletes the portrait
    blob and VOIDS its generation-history row, so the bad
    generation never counts toward the window budget or the
    8-month clock -- a quality failure costs the player nothing.
    Status becomes 'failed' (reason 'quality_rejected') and the
    player re-enters the portrait queue; needs-new-photo is NOT
    set (the likeness is fine, the prompt was the problem), so a
    normal regenerate / batch run remakes it. 404 when there is
    no ready portrait to void; 409 for a placed portrait (those
    are never generated, so there is nothing to void).
    """
    if cards.avatar_asset_path(discord_id) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "placed_portrait_exists",
                    "message": "This player has a placed portrait -- "
                               "there is no generated portrait to void."},
        )
    voided = await db.void_generated_portrait(
        DB_PATH, GUILD_ID, discord_id)
    if not voided:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "portrait_not_ready",
                    "message": "No generated portrait is ready for "
                               "this player."},
        )
    return {"voided": True, "discord_id": str(discord_id),
            "portrait_status": "failed"}


def _pct(num: int, den: int) -> float | None:
    return round(100 * num / den, 1) if den else None


def _compute_shot_stats(cards: list[dict],
                        shots_by_card: dict[int, dict]) -> dict:
    """Honest stat aggregation from shot tracking — no strokes-gained math.

    cards: verified individual 18-hole scorecards. Only holes carrying shot
    data contribute to shot stats; putts_per_round uses only rounds whose
    18 holes all carry shot data (a partial round would undercount putts).
    Handicap differentials need no shot data, so every completed 18-hole
    round counts toward the index.
    """
    rounds_tracked = 0
    rounds_fully_tracked = 0
    fir_num = fir_den = 0
    gir_num = gir_den = 0
    putts_total = 0
    putts_gir = 0
    gir_holes = 0
    up_num = up_den = 0
    sand_num = sand_den = 0
    differentials: list[tuple[str, int]] = []
    for c in cards:
        try:
            holes = json.loads(c["holes_json"])
        except (ValueError, TypeError):
            continue
        if not holes or len(holes) != 18 or any(s is None for s in holes):
            continue
        pars = _parse_pars(c.get("pars"))
        if not pars or len(pars) != 18:
            continue
        differentials.append(
            (c.get("submitted_at") or "", sum(holes) - sum(pars)))
        card_shots = shots_by_card.get(c["id"], {})
        if not card_shots:
            continue
        rounds_tracked += 1
        full = all(card_shots.get(h) for h in range(1, 19))
        if full:
            rounds_fully_tracked += 1
        round_putts = 0
        for i in range(18):
            hs = card_shots.get(i + 1)
            if not hs:
                continue
            par = pars[i]
            score = holes[i]
            green_seq = next(
                (s["seq"] for s in hs if s["lie"] == "green" or s["holed"]),
                None,
            )
            gir = green_seq is not None and green_seq <= par - 2
            if par >= 4:
                fir_den += 1
                if hs[0]["lie"] == "fairway":
                    fir_num += 1
            gir_den += 1
            if gir:
                gir_num += 1
            # Putts: a green shot may carry an explicit putt count (one
            # tap + count instead of one point per putt); otherwise fall
            # back to counting shots that follow a green lie.
            counted = [int(s.get("putts") or 0) for s in hs]
            if any(counted):
                putts = sum(counted)
            else:
                putts = sum(
                    1 for j in range(1, len(hs)) if hs[j - 1]["lie"] == "green"
                )
            round_putts += putts
            if gir:
                gir_holes += 1
                putts_gir += putts
            else:
                up_den += 1
                if score <= par:
                    up_num += 1
            if any(s["lie"] == "sand" for s in hs) and not gir:
                sand_den += 1
                if score <= par:
                    sand_num += 1
        if full:
            putts_total += round_putts
    handicap_index = None
    if len(differentials) >= 3:
        last20 = sorted(differentials, key=lambda d: d[0], reverse=True)[:20]
        best = sorted(d for _, d in last20)[:8]
        handicap_index = round(sum(best) / len(best) * 0.96, 1)
    return {
        "rounds_tracked": rounds_tracked,
        "rounds_fully_tracked": rounds_fully_tracked,
        "fairways_hit_pct": _pct(fir_num, fir_den),
        "gir_pct": _pct(gir_num, gir_den),
        "putts_per_round": (
            round(putts_total / rounds_fully_tracked, 1)
            if rounds_fully_tracked else None
        ),
        "putts_per_gir": (
            round(putts_gir / gir_holes, 2) if gir_holes else None
        ),
        "up_down_pct": _pct(up_num, up_den),
        "sand_save_pct": _pct(sand_num, sand_den),
        "handicap_index": handicap_index,
    }


@app.get("/api/players/{key}/stats")
async def player_stats(key: str, user: CurrentUser) -> dict:
    """Shot-tracking stats + handicap for any player.

    Respects the player's privacy toggle: anyone except the owner gets a
    403 (code stats_private) when stats are private. Registered after
    /api/players/me/stats so "me" still hits that route; key == "me" is
    also accepted here for convenience.
    """
    target_key = user["discord_id"] if key == "me" else key
    player = await db.get_player(DB_PATH, target_key)
    if player is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "player_not_found"},
        )
    if target_key != user["discord_id"] and player.get("stats_private"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "stats_private"},
        )
    cards = await db.get_player_stat_cards(DB_PATH, GUILD_ID, target_key)
    shots_by_card = await db.get_shots_for_scorecards(
        DB_PATH, [c["id"] for c in cards])
    stats = _compute_shot_stats(cards, shots_by_card)
    stats["player"] = {
        "discord_id": player["discord_id"],
        "display_name": player["display_name"],
        "golfplus_handle": player.get("golfplus_handle"),
    }
    return stats


@app.get("/api/players/{key}/rounds")
async def player_rounds(key: str, user: CurrentUser) -> dict:
    """Round history: a player's completed/submitted rounds.

    Tournament and casual scorecards unified, newest tee time first, each
    labeled with its kind and tee-time timestamp. Only non-in_progress
    cards (pending/verified) — live partials are not history yet.
    Owner or crew only. Registered after /api/players/me/* routes so "me"
    is not swallowed; key == "me" is also accepted here for convenience.
    """
    target_key = user["discord_id"] if key == "me" else key
    player = await db.get_player(DB_PATH, target_key)
    if player is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "player_not_found"},
        )
    if target_key != user["discord_id"]:
        crew = await fetch_crew_status(user["discord_id"])
        if crew is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Could not verify crew status — try again shortly.",
            )
        if not crew:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "not_card_owner"},
            )
    rows = await db.get_player_round_history(DB_PATH, GUILD_ID, target_key)
    rounds = []
    for r in rows:
        try:
            scores = json.loads(r["holes_json"])
        except (json.JSONDecodeError, TypeError):
            scores = []
        pars = _parse_pars(r["pars"])
        if pars is not None and len(pars) != len(scores):
            pars = None
        rounds.append(
            {
                "scorecard_id": r["scorecard_id"],
                "kind": r["kind"],
                "tournament_id": r["tournament_id"],
                "tournament_name": r["tournament_name"],
                "round_number": r["round_number"],
                "label": r["label"],
                "course": r["course"],
                "format": r["format"],
                "starts_at": r["starts_at"],
                "submitted_at": r["submitted_at"],
                "status": r["status"],
                "witness_name": r["witness_name"],
                "witness_discord_id": r["witness_discord_id"],
                "witness_submitted_at": r["witness_submitted_at"],
                "holes": r["holes"],
                "scores": scores,
                "pars": pars,
                "total": r["total"],
                "to_par": sl.to_par(r["total"], pars),
            }
        )
    return {
        "player": {
            "discord_id": player["discord_id"],
            "display_name": player["display_name"],
            "golfplus_handle": player.get("golfplus_handle"),
        },
        "rounds": rounds,
    }


# --------------------------------------------------------------------------
# PWA (web) hosting + web Discord OAuth
# --------------------------------------------------------------------------
# Phase 1 of the PWA distribution path (branch `pwa`). The Flutter web build
# output is copied to api/static_web/ at build time (see tools/build_pwa.sh;
# that directory is gitignored and only exists when the web build ran).
#
# Everything here is additive: the native app's /oauth/callback bounce and
# all /api/* routes are registered earlier and take precedence. The catch-all
# below is deliberately the last route in the file.
# --------------------------------------------------------------------------

_STATIC_WEB_DIR = Path(__file__).resolve().parent / "static_web"

# Cache-busting: the PWA shell AND the code it loads must never be served
# stale — Safari aggressively heuristic-caches responses with no
# Cache-Control header. index.html alone was not enough (2026-12-11): the
# shell revalidated, but flutter_bootstrap.js / main.dart.js came from
# heuristic cache, so an installed iOS PWA ran the old app across deploys
# and force-close/reopen. no-cache forces a revalidation on every load
# (cheap with etag/last-modified). Headers can't evict copies a phone
# already cached under the plain URLs, so tools/stamp_pwa_cache_bust.py
# also stamps content hashes into the bootstrap/main URLs at build time;
# the query string is ignored by the catch-all route below. Assets and
# canvaskit (everything below the top level) keep their caching as-is.
_NO_CACHE = {"Cache-Control": "no-cache, must-revalidate"}
_NO_CACHE_NAMES = ("index.html", "flutter_service_worker.js",
                   "flutter_bootstrap.js", "flutter.js", "main.dart.js",
                   "manifest.json", "version.json")


def _web_file(target: Path) -> FileResponse:
    top_level = target.resolve().parent == _STATIC_WEB_DIR.resolve()
    return FileResponse(
        target,
        headers=_NO_CACHE
        if top_level and target.name in _NO_CACHE_NAMES else None,
    )

# In-memory PKCE verifiers for the web OAuth flow: state -> (verifier,
# client_id, redirect_uri, expires_at). Short-lived; single-process only.
_oauth_pkce_store: dict[str, tuple[str, str, str, float]] = {}


def _pwa_enabled() -> bool:
    return _STATIC_WEB_DIR.is_dir()


def _prune_pkce_store() -> None:
    now = time.time()
    for k in [k for k, v in _oauth_pkce_store.items() if v[3] < now]:
        _oauth_pkce_store.pop(k, None)


@app.post("/api/oauth/pkce", include_in_schema=False)
async def oauth_pkce_register(request: Request) -> dict:
    """Web login step 1: stash the PKCE verifier server-side, keyed by state.

    The browser can't keep the verifier across the full-page Discord redirect
    (and must never see a client secret), so the client registers
    {state, code_verifier, client_id, redirect_uri} here first, then redirects
    to Discord with that state. /oauth/web-callback consumes it.
    """
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="invalid JSON")
    state = str(body.get("state", ""))
    verifier = str(body.get("code_verifier", ""))
    client_id = str(body.get("client_id", ""))
    redirect_uri = str(body.get("redirect_uri", ""))
    ok = (
        re.fullmatch(r"[A-Za-z0-9\-._~]{16,128}", state) is not None
        and re.fullmatch(r"[A-Za-z0-9\-._~]{43,128}", verifier) is not None
        and re.fullmatch(r"\d{8,32}", client_id) is not None
        and redirect_uri.startswith("https://")
        and len(redirect_uri) < 256
    )
    if not ok:
        raise HTTPException(status_code=400, detail="invalid parameters")
    _prune_pkce_store()
    _oauth_pkce_store[state] = (verifier, client_id, redirect_uri, time.time() + 600)
    return {"ok": True}


@app.get("/oauth/web-callback", include_in_schema=False)
async def oauth_web_callback(request: Request):
    """Web login step 2: Discord redirects here with ?code=&state=.

    Completes the PKCE code exchange server-side (no client secret in the
    browser, no CORS issue calling discord.com), then redirects back to the
    PWA root with the Discord access token in the URL fragment (fragments are
    never sent to the server or leaked via Referer). The app picks it up on
    startup, stores it, and strips it from the URL.
    """
    from fastapi.responses import RedirectResponse
    from urllib.parse import quote

    qp = request.query_params
    if qp.get("error"):
        return RedirectResponse(f"/#oauth_error={quote(qp['error'])}", status_code=302)
    code = qp.get("code") or ""
    state = qp.get("state") or ""
    rec = _oauth_pkce_store.pop(state, None) if state else None
    if not code or rec is None or rec[3] < time.time():
        return RedirectResponse("/#oauth_error=expired_or_invalid", status_code=302)
    verifier, client_id, redirect_uri = rec[0], rec[1], rec[2]
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                "https://discord.com/api/oauth2/token",
                data={
                    "client_id": client_id,
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "code_verifier": verifier,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
    except (httpx.HTTPError, httpx.InvalidURL):
        return RedirectResponse("/#oauth_error=exchange_failed", status_code=302)
    if resp.status_code != 200:
        return RedirectResponse("/#oauth_error=exchange_failed", status_code=302)
    try:
        token_data = resp.json()
        token = token_data.get("access_token") or ""
        refresh = token_data.get("refresh_token") or ""
        expires_in = token_data.get("expires_in") or ""
    except Exception:
        token, refresh, expires_in = "", "", ""
    if not token:
        return RedirectResponse("/#oauth_error=no_token", status_code=302)
    # Pass the refresh token + lifetime through as well (fragment only,
    # like the access token): the app stores them and renews the session
    # silently instead of letting it die a week later.
    frag = f"discord_token={quote(token, safe='')}"
    if refresh:
        frag += f"&discord_refresh={quote(str(refresh), safe='')}"
    if expires_in:
        frag += f"&discord_expires={quote(str(expires_in), safe='')}"
    return RedirectResponse(f"/#{frag}", status_code=302)


# --------------------------------------------------------------------------
# Discord session renewal
# --------------------------------------------------------------------------
# Discord access tokens live ~1 week; the refresh token issued alongside
# them is long-lived. The app stores both on-device and asks this endpoint
# to trade the refresh token for a fresh pair when the access token dies,
# so a session renews invisibly instead of surfacing as broken screens.
# The exchange happens server-side (one implementation for web + native,
# no CORS detour); the app is a PKCE public client, so no client secret
# is required — DISCORD_CLIENT_SECRET is forwarded when configured, for
# deployments whose Discord app is set up as a confidential client.
_REFRESH_RATE_WINDOW_S = 600.0
_REFRESH_RATE_MAX = 30
_refresh_attempts: dict[str, list[float]] = {}


def _refresh_rate_ok(ip: str) -> bool:
    now = time.monotonic()
    hits = [t for t in _refresh_attempts.get(ip, [])
            if now - t < _REFRESH_RATE_WINDOW_S]
    if len(hits) >= _REFRESH_RATE_MAX:
        _refresh_attempts[ip] = hits
        return False
    hits.append(now)
    _refresh_attempts[ip] = hits
    return True


@app.post("/api/oauth/refresh", include_in_schema=False)
async def oauth_refresh(request: Request) -> dict:
    """Trade a Discord refresh token for a fresh access/refresh pair.

    Unauthenticated by design: the refresh token itself is the credential
    (same trust level as the access token the app already holds). Answers
    deliberately distinguish the outcomes the app must handle differently:
      200 — new pair (Discord rotates the refresh token; store both).
      401 — Discord rejected the refresh token (revoked / password
            changed): renewing is impossible, the user must log in again.
      503 — Discord unreachable, or this server cannot perform renewals:
            the session is NOT declared dead; the app keeps it and the
            user retries later.
    """
    ip = request.client.host if request.client else "unknown"
    if not _refresh_rate_ok(ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many session renewal attempts — try again shortly.",
        )
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="invalid JSON")
    refresh_token = str(body.get("refresh_token", ""))
    client_id = str(body.get("client_id", ""))
    ok = (
        re.fullmatch(r"\d{8,32}", client_id) is not None
        and 16 <= len(refresh_token) <= 1024
        and not any(c.isspace() for c in refresh_token)
    )
    if not ok:
        raise HTTPException(status_code=400, detail="invalid parameters")
    form = {
        "client_id": client_id,
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    }
    client_secret = os.environ.get("DISCORD_CLIENT_SECRET") or ""
    if client_secret:
        form["client_secret"] = client_secret
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                "https://discord.com/api/oauth2/token",
                data=form,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
    except (httpx.HTTPError, httpx.InvalidURL):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not reach Discord to renew your session.",
        )
    if resp.status_code != 200:
        error = ""
        try:
            error = str(resp.json().get("error", ""))
        except Exception:
            error = ""
        if error == "invalid_grant":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Discord session can no longer be renewed — "
                       "log in again.",
            )
        if error == "invalid_client":
            # The Discord app demands a client secret this server does not
            # have configured: an operator problem, not a dead session.
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Session renewal is not configured on this server.",
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not renew your session right now.",
        )
    try:
        data = resp.json()
        access = str(data.get("access_token") or "")
        new_refresh = str(data.get("refresh_token") or refresh_token)
        expires_in = int(data.get("expires_in") or 0)
    except (ValueError, TypeError):
        access, new_refresh, expires_in = "", refresh_token, 0
    if not access:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not renew your session right now.",
        )
    return {
        "access_token": access,
        "refresh_token": new_refresh,
        "expires_in": expires_in,
    }


@app.get("/", include_in_schema=False)
async def pwa_index() -> FileResponse:
    """Serve the PWA entry point (only when a web build was staged)."""
    if not _pwa_enabled():
        raise HTTPException(status_code=404, detail="web app not deployed")
    return _web_file(_STATIC_WEB_DIR / "index.html")


@app.get("/{pwa_path:path}", include_in_schema=False)
async def pwa_frontend(pwa_path: str) -> FileResponse:
    """Serve the PWA's static files + SPA fallback.

    Registered LAST on purpose: every /api/*, /oauth/*, /support, /privacy
    and /docs route above takes precedence. Reserved prefixes 404 here
    rather than serving the app shell, so API 404s stay JSON-ish 404s.
    """
    if not _pwa_enabled():
        raise HTTPException(status_code=404, detail="web app not deployed")
    first = pwa_path.split("/", 1)[0]
    if first in ("api", "oauth", "support", "privacy", "docs",
                 "openapi.json", "redoc"):
        raise HTTPException(status_code=404, detail="not found")
    target = (_STATIC_WEB_DIR / pwa_path).resolve()
    if not str(target).startswith(str(_STATIC_WEB_DIR.resolve()) + os.sep):
        raise HTTPException(status_code=400, detail="bad path")
    if target.is_file():
        return _web_file(target)
    # SPA fallback: Flutter uses hash routing, so deep links still land here.
    return _web_file(_STATIC_WEB_DIR / "index.html")


# --------------------------------------------------------------------------
# Run
# --------------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8420")))
