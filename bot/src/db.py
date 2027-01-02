"""Async SQLite storage layer (aiosqlite).
All queries are parameterized (``?`` placeholders) — no f-string SQL.
Each function opens its own short-lived connection, which is fine at the
scale of a Discord community bot.
"""
import json
import re
from difflib import SequenceMatcher
import os
import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import aiosqlite

from src import cards, scoring_logic

# Viewer is a built-in stand-in witness (Cayden 2026-10-27), not a real
# Discord/local account. The reserved ID can appear in
# tee_time_witnesses without a players row; UI/API code treats it as a
# crew/admin-added witness who cannot log in or co-submit.
VIEWER_WITNESS_ID = "viewer"
VIEWER_WITNESS_NAME = "Viewer"

# Leagues (Cayden 2026-12-01): every tournament and every season belongs
# to exactly one league. Stored as lowercase codes; the Home tab shows
# one league at a time. Pre-league rows backfill to 'protour' (see
# _migrate) — the live pre-league tournaments/seasons were wiped, but
# the migration must still not fail on a non-empty table.
LEAGUES = ("protour", "ggaccessible", "gga_teams")
LEAGUE_LABELS = {
    "protour": "ProTour",
    "ggaccessible": "GGAccessible",
    "gga_teams": "GGA Teams",
}


def validate_league(league) -> str:
    """Normalize + validate a league code; raises ValueError when unknown.

    The API and the bot require the caller to pass a league explicitly
    (no silent default there); the db create helpers default pre-league
    callers to 'protour' via their own default argument.
    """
    v = (league or "").strip().lower()
    if v not in LEAGUES:
        raise ValueError(f"Unknown league '{league}'")
    return v


# Per-round formats (Cayden 2026-12-01, GGA Teams team scoring): a round
# of a 'mixed' tournament plays either scramble (the team shares one
# card) or strokeplay (each team member plays their own solo card and
# the round's team score is the sum of the members' totals). Stored on
# rounds.format; NULL = the round inherits the tournament's format.
# Only 'mixed' tournaments carry explicit per-round formats.
ROUND_FORMATS = ("scramble", "strokeplay")
ROUND_FORMAT_LABELS = {
    "scramble": "Scramble",
    "strokeplay": "Strokeplay",
}


def validate_round_format(fmt) -> str | None:
    """Normalize + validate a per-round format; None stays None.

    Raises ValueError when unknown.
    """
    if fmt is None:
        return None
    v = (fmt or "").strip().lower()
    if v not in ROUND_FORMATS:
        raise ValueError(f"Unknown round format '{fmt}'")
    return v


def effective_round_format(t: dict, r: dict) -> str:
    """A round's play format: its own format when set, else the
    tournament's. Used everywhere a round's scoring mode matters
    (leaderboard aggregation, score entry) so 'mixed' tournaments
    behave per round and every other tournament behaves exactly as
    before."""
    return (r or {}).get("format") or t["format"]


# Team scoring modes (Cayden 2026-12-01, GGA Teams): how a tournament's
# team totals are produced. Only 'cumulative' exists for now — the team
# total is the sum of the round team scores — but it is stored as a real
# field so best-ball and other modes can be added later without a
# migration. NULL outside gga_teams, and on gga_teams events that don't
# need it (single-round scramble).
TEAM_SCORINGS = ("cumulative",)

# Wallet (Cayden 2026-12-09): in-app credits. Every player gets this
# one-time starting balance (a 'starting_balance' ledger entry) when
# their player row is created, and pre-existing players backfill it in
# _migrate. Never granted twice to the same player.
WALLET_STARTING_BALANCE = 1000
WALLET_ENTRY_TYPES = ("starting_balance", "purse_earning", "bet_stake",
                      "bet_payout", "adjustment", "card_regen",
                      "card_repull")
TEAM_SCORING_LABELS = {
    "cumulative": "Cumulative",
}


def validate_team_scoring(v) -> str | None:
    """Normalize + validate a team-scoring mode; None stays None.

    Raises ValueError when unknown.
    """
    if v is None:
        return None
    s = (v or "").strip().lower()
    if s not in TEAM_SCORINGS:
        raise ValueError(f"Unknown team scoring '{v}'")
    return s

SCHEMA = """
CREATE TABLE IF NOT EXISTS tournaments(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  guild_id TEXT NOT NULL,
  name TEXT NOT NULL,
  format TEXT NOT NULL CHECK(format IN ('stroke','match','best_ball','alt_shot','scramble','mixed')),
  league TEXT NOT NULL CHECK(league IN ('protour','ggaccessible','gga_teams')),
  team_scoring TEXT CHECK(team_scoring IN ('cumulative')),
  holes INTEGER NOT NULL CHECK(holes IN (9,18)),
  course TEXT NOT NULL,
  pars TEXT,
  description TEXT,
  status TEXT NOT NULL DEFAULT 'registration_open'
    CHECK(status IN ('registration_open','in_progress','completed')),
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  leaderboard_channel_id TEXT,
  leaderboard_message_id TEXT,
  start_date TEXT,
  end_date TEXT,
  tee_position TEXT NOT NULL DEFAULT 'middle'
    CHECK(tee_position IN ('front','middle','back')),
  pin_position TEXT NOT NULL DEFAULT 'white'
    CHECK(pin_position IN ('black','white','red')),
  wind_strength TEXT NOT NULL DEFAULT 'moderate'
    CHECK(wind_strength IN ('low','moderate','severe')),
  green_speed TEXT NOT NULL DEFAULT 'pro'
    CHECK(green_speed IN ('veryfast','pro')),
  purse INTEGER CHECK(purse IS NULL OR purse >= 0)
);
CREATE TABLE IF NOT EXISTS rounds(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tournament_id INTEGER NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
  round_number INTEGER NOT NULL CHECK(round_number BETWEEN 1 AND 5),
  format TEXT CHECK(format IN ('scramble','strokeplay')),
  tee_position TEXT NOT NULL DEFAULT 'middle'
    CHECK(tee_position IN ('front','middle','back')),
  pin_position TEXT NOT NULL DEFAULT 'white'
    CHECK(pin_position IN ('black','white','red')),
  wind_strength TEXT NOT NULL DEFAULT 'moderate'
    CHECK(wind_strength IN ('low','moderate','severe')),
  start_date TEXT,
  end_date TEXT,
  course TEXT,
  pars TEXT,
  UNIQUE(tournament_id, round_number)
);
CREATE TABLE IF NOT EXISTS players(
  discord_id TEXT PRIMARY KEY,
  display_name TEXT NOT NULL,
  golfplus_handle TEXT,
  timezone TEXT
);
CREATE TABLE IF NOT EXISTS local_credentials(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  player_key TEXT UNIQUE NOT NULL,
  display_name TEXT,
  is_admin INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_local_credentials_key
  ON local_credentials(player_key);
CREATE TABLE IF NOT EXISTS registrations(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tournament_id INTEGER NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
  player_discord_id TEXT NOT NULL,
  registered_at TEXT NOT NULL,
  UNIQUE(tournament_id, player_discord_id)
);
CREATE TABLE IF NOT EXISTS teams(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tournament_id INTEGER NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  created_by TEXT NOT NULL,
  partner_name TEXT,
  UNIQUE(tournament_id, name)
);
CREATE TABLE IF NOT EXISTS team_members(
  team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  player_discord_id TEXT NOT NULL,
  UNIQUE(team_id, player_discord_id)
);
-- GGA Teams roster placeholders (Cayden 2026-12-10): a roster slot held
-- by a Squabbit/Golf+ USERNAME for a player not yet in the app. When
-- that player sets their Golf+ handle, claim_placeholders promotes the
-- placeholder into a real team member + tournament registration.
CREATE TABLE IF NOT EXISTS team_placeholders(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  placeholder_name TEXT NOT NULL COLLATE NOCASE,
  created_at TEXT NOT NULL,
  UNIQUE(team_id, placeholder_name)
);
-- GGA Teams waitlist: players who want a team but aren't on one yet.
-- One row per Discord account per guild.
CREATE TABLE IF NOT EXISTS teams_waitlist(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  guild_id TEXT NOT NULL,
  discord_id TEXT NOT NULL,
  golfplus_handle TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(guild_id, discord_id)
);
CREATE TABLE IF NOT EXISTS tee_times(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tournament_id INTEGER NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
  label TEXT NOT NULL,
  starts_at TEXT,
  max_players INTEGER NOT NULL DEFAULT 4,
  created_by TEXT NOT NULL,
  channel_id TEXT,
  round_number INTEGER NOT NULL DEFAULT 1,
  reminded_30 INTEGER NOT NULL DEFAULT 0,
  reminded_5 INTEGER NOT NULL DEFAULT 0,
  witness_rule INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tee_time_players(
  tee_time_id INTEGER NOT NULL REFERENCES tee_times(id) ON DELETE CASCADE,
  player_discord_id TEXT NOT NULL,
  team_id INTEGER REFERENCES teams(id) ON DELETE SET NULL,
  UNIQUE(tee_time_id, player_discord_id)
);
-- Witnesses on tournament tee times (Cayden 2026-10-17): a solo tee time
-- created under the witness rule (tee_times.witness_rule = 1) cannot start
-- until at least one witness has joined here, and its scorecard stays
-- 'awaiting witness' until a witness co-submits it. Witnesses join
-- themselves (added_by = their own id) or are added by an admin; the tee
-- time creator can never assign one. A witness is never a player on the
-- same tee time. Viewer (VIEWER_WITNESS_ID, Cayden 2026-10-27) is the
-- one stand-in exception: crew/admin may add that reserved ID, and a
-- Viewer-witnessed final submit skips the co-submit wait.
CREATE TABLE IF NOT EXISTS tee_time_witnesses(
  tee_time_id INTEGER NOT NULL REFERENCES tee_times(id) ON DELETE CASCADE,
  player_discord_id TEXT NOT NULL,
  joined_at TEXT NOT NULL,
  added_by TEXT,
  PRIMARY KEY (tee_time_id, player_discord_id)
);
CREATE TABLE IF NOT EXISTS boards(
  guild_id TEXT NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('register','teesheet')),
  channel_id TEXT NOT NULL,
  message_id TEXT NOT NULL,
  PRIMARY KEY (guild_id, kind)
);
CREATE TABLE IF NOT EXISTS scorecards(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tournament_id INTEGER REFERENCES tournaments(id) ON DELETE CASCADE,
  casual_tee_time_id TEXT REFERENCES casual_tee_times(id) ON DELETE CASCADE,
  round_number INTEGER NOT NULL DEFAULT 1 CHECK(round_number BETWEEN 1 AND 5),
  player_discord_id TEXT,
  team_id INTEGER REFERENCES teams(id) ON DELETE SET NULL,
  tee_time_id INTEGER REFERENCES tee_times(id) ON DELETE SET NULL,
  holes_json TEXT NOT NULL,
  total INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','verified','in_progress')),
  submitted_at TEXT NOT NULL,
  verified_by TEXT,
  submitted_by TEXT,
  witness_name TEXT,
  awaiting_witness INTEGER NOT NULL DEFAULT 0,
  witness_discord_id TEXT,
  witness_submitted_at TEXT,
  hole_times_json TEXT,
  CHECK((tournament_id IS NULL) != (casual_tee_time_id IS NULL))
);
-- Shot-by-shot tracking (optional): where each shot landed on the hole,
-- as normalized 0..1 coordinates on the hole schematic. lie is where the
-- shot finished: tee, fairway, rough, sand, green. The final shot of a hole
-- carries holed=1. putts counts putts on a green shot instead of tapping
-- one point per putt (0 = not a putt-counted shot; the counted putts finish
-- the hole). Replaced wholesale per hole by set_hole_shots.
CREATE TABLE IF NOT EXISTS hole_shots(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  scorecard_id INTEGER NOT NULL REFERENCES scorecards(id) ON DELETE CASCADE,
  hole_number INTEGER NOT NULL CHECK(hole_number BETWEEN 1 AND 18),
  seq INTEGER NOT NULL CHECK(seq >= 1),
  x REAL NOT NULL CHECK(x >= 0 AND x <= 1),
  y REAL NOT NULL CHECK(y >= 0 AND y <= 1),
  lie TEXT NOT NULL CHECK(lie IN ('tee','fairway','rough','sand','green')),
  holed INTEGER NOT NULL DEFAULT 0 CHECK(holed IN (0,1)),
  putts INTEGER NOT NULL DEFAULT 0 CHECK(putts >= 0 AND putts <= 10),
  UNIQUE(scorecard_id, hole_number, seq)
);
CREATE INDEX IF NOT EXISTS idx_hole_shots_card ON hole_shots(scorecard_id);
CREATE TABLE IF NOT EXISTS matches(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tournament_id INTEGER NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
  player1 TEXT NOT NULL,
  player2 TEXT NOT NULL,
  winner TEXT CHECK(winner IN ('player1','player2','tie')),
  score_note TEXT,
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','confirmed')),
  reported_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_scorecards_tournament ON scorecards(tournament_id);
CREATE INDEX IF NOT EXISTS idx_registrations_tournament ON registrations(tournament_id);
CREATE INDEX IF NOT EXISTS idx_teetimes_tournament ON tee_times(tournament_id);
CREATE TABLE IF NOT EXISTS join_requests(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tee_time_id INTEGER NOT NULL REFERENCES tee_times(id) ON DELETE CASCADE,
  player_discord_id TEXT NOT NULL,
  team_id INTEGER REFERENCES teams(id) ON DELETE SET NULL,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK(status IN ('pending','accepted','declined')),
  created_at TEXT NOT NULL,
  decided_at TEXT,
  decided_by TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_join_requests_one_pending
  ON join_requests(tee_time_id, player_discord_id) WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS idx_join_requests_tee_time ON join_requests(tee_time_id);
CREATE TABLE IF NOT EXISTS side_quests(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  guild_id TEXT NOT NULL,
  quest_group TEXT NOT NULL,
  format TEXT NOT NULL CHECK(format IN ('stroke','alt_shot','scramble')),
  course TEXT NOT NULL,
  holes INTEGER NOT NULL CHECK(holes IN (9,18)),
  player_name TEXT NOT NULL,
  scores_json TEXT NOT NULL,
  total INTEGER NOT NULL,
  logged_by TEXT NOT NULL,
  logged_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_side_quests_guild ON side_quests(guild_id);
CREATE INDEX IF NOT EXISTS idx_side_quests_group ON side_quests(quest_group);
CREATE TABLE IF NOT EXISTS seasons(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  guild_id TEXT NOT NULL,
  name TEXT NOT NULL,
  league TEXT NOT NULL CHECK(league IN ('protour','ggaccessible','gga_teams')),
  status TEXT NOT NULL DEFAULT 'active'
    CHECK(status IN ('active','completed')),
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  start_date TEXT,
  end_date TEXT
);
CREATE TABLE IF NOT EXISTS season_tournaments(
  season_id INTEGER NOT NULL REFERENCES seasons(id) ON DELETE CASCADE,
  tournament_id INTEGER NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
  UNIQUE(season_id, tournament_id)
);
CREATE TABLE IF NOT EXISTS season_points(
  season_id INTEGER NOT NULL REFERENCES seasons(id) ON DELETE CASCADE,
  tournament_id INTEGER NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
  player_discord_id TEXT NOT NULL,
  position INTEGER NOT NULL,
  points INTEGER NOT NULL,
  UNIQUE(season_id, tournament_id, player_discord_id)
);
CREATE TABLE IF NOT EXISTS teams_board_config(
  guild_id TEXT NOT NULL,
  season_id INTEGER NOT NULL REFERENCES seasons(id) ON DELETE CASCADE,
  week INTEGER NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('matchups','historical_finals','penalties')),
  data TEXT NOT NULL,
  updated_by TEXT,
  updated_at TEXT,
  PRIMARY KEY (guild_id, season_id, week, kind)
);
CREATE TABLE IF NOT EXISTS tournament_leaders(
  tournament_id INTEGER PRIMARY KEY REFERENCES tournaments(id) ON DELETE CASCADE,
  leader_key TEXT NOT NULL,
  leader_sort TEXT NOT NULL
);
-- Wallet (Cayden 2026-12-09): in-app credits ledger. amount > 0 is a
-- credit, < 0 a debit. type is one of 'starting_balance' (the one-time
-- 1,000-credit welcome grant), 'purse_earning' (tournament purse payout),
-- 'bet_stake' / 'bet_payout' (reserved for betting — not built yet),
-- 'adjustment' (crew correction), 'card_regen' (Cayden-only card
-- regeneration charge, Cayden 2026-12-10), 'card_repull' (player
-- card re-pull charge, Cayden 2026-12-10 — a different charge from
-- the Cayden-only regen, different endpoint, different constant).
-- Balance is SUM(amount) per player.
CREATE TABLE IF NOT EXISTS wallet_ledger(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  player_discord_id TEXT NOT NULL,
  amount INTEGER NOT NULL,
  type TEXT NOT NULL CHECK(type IN ('starting_balance','purse_earning',
    'bet_stake','bet_payout','adjustment','card_regen','card_repull')),
  tournament_id INTEGER REFERENCES tournaments(id) ON DELETE SET NULL,
  round_id INTEGER,
  description TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wallet_player ON wallet_ledger(player_discord_id);
CREATE INDEX IF NOT EXISTS idx_wallet_tournament ON wallet_ledger(tournament_id);
CREATE INDEX IF NOT EXISTS idx_seasons_guild ON seasons(guild_id);
CREATE INDEX IF NOT EXISTS idx_season_points_season ON season_points(season_id);
CREATE TABLE IF NOT EXISTS outbox(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,
  payload TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_outbox_kind ON outbox(kind);

-- Push notifications (APNs). Devices register their push token via the
-- companion app; notification_prefs holds per-user toggles (all default
-- on). push_outbox is drained by a background loop that sends via APNs.
CREATE TABLE IF NOT EXISTS devices(
  discord_id TEXT NOT NULL,
  push_token TEXT NOT NULL,
  platform TEXT NOT NULL DEFAULT 'ios',
  updated_at TEXT NOT NULL,
  PRIMARY KEY (discord_id, push_token)
);
CREATE INDEX IF NOT EXISTS idx_devices_discord ON devices(discord_id);
CREATE TABLE IF NOT EXISTS notification_prefs(
  discord_id TEXT PRIMARY KEY,
  tournament_starts INTEGER NOT NULL DEFAULT 1,
  round_starts INTEGER NOT NULL DEFAULT 1,
  ace INTEGER NOT NULL DEFAULT 1,
  albatross INTEGER NOT NULL DEFAULT 1,
  top3_changes INTEGER NOT NULL DEFAULT 1,
  witness_designated INTEGER NOT NULL DEFAULT 1,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS push_outbox(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  discord_id TEXT NOT NULL,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  data_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  sent_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_push_outbox_unsent ON push_outbox(sent_at);
-- Dedup for one-shot notifications (tournament/round starts).
CREATE TABLE IF NOT EXISTS push_sent_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,
  ref_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(kind, ref_id)
);
-- Last-known top-3 (player discord_ids in order) per tournament, used to
-- detect top-3 leaderboard changes worth notifying about.
CREATE TABLE IF NOT EXISTS leaderboard_snapshots(
  tournament_id TEXT PRIMARY KEY,
  top3_json TEXT NOT NULL DEFAULT '[]',
  updated_at TEXT NOT NULL
);

-- Casual tee times: free-form rounds outside tournaments. No membership
-- limits — a player may join any number of them.
CREATE TABLE IF NOT EXISTS casual_tee_times(
  id TEXT PRIMARY KEY,
  creator_discord_id TEXT NOT NULL,
  label TEXT NOT NULL,
  course TEXT NOT NULL,
  pars TEXT NOT NULL,
  tee_position TEXT NOT NULL DEFAULT 'middle',
  pin_position TEXT NOT NULL DEFAULT 'white',
  wind_strength TEXT NOT NULL DEFAULT 'moderate',
  green_speed TEXT NOT NULL DEFAULT 'medium',
  starts_at TEXT NOT NULL,
  max_players INTEGER NOT NULL DEFAULT 4,
  notes TEXT NOT NULL DEFAULT '',
  format TEXT NOT NULL DEFAULT 'stroke'
    CHECK(format IN ('stroke','best_ball','match_play','alt_shot')),
  matchplay_tee_time_id TEXT,
  altshot_tee_time_id TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS casual_tee_time_players(
  tee_time_id TEXT NOT NULL,
  discord_id TEXT NOT NULL,
  joined_at TEXT NOT NULL,
  PRIMARY KEY (tee_time_id, discord_id)
);
CREATE INDEX IF NOT EXISTS idx_casual_players_discord ON casual_tee_time_players(discord_id);

-- Alt-shot records: team alternate-shot rounds. A tee time holds 1-2 teams.
-- A 1-team tee time has a fixed roster size (team_size 2-4, chosen at
-- creation): other players join the single team until it is full. A 2-team
-- tee time has two pre-created teams (team_number 1/2), each with the same
-- fixed roster size (team_size 2-4): the creator starts on team 1 and
-- other players pick a team to join. Only registered players may play on
-- 2-team tee times — no typed-in guest names.
-- Team rosters live in altshot_team_members: registered players (discord_id)
-- and, on 1-team / legacy 2-team tee times only, text names for partners
-- who aren't in the app. Scores are submitted once per team — not live.
-- Teams must have full rosters to submit (1-team: the single team; 2-team:
-- both teams). Record leaderboards are split by team size (2, 3, or 4
-- players). No record-change notifications, by design.
CREATE TABLE IF NOT EXISTS altshot_tee_times(
  id TEXT PRIMARY KEY,
  creator_discord_id TEXT NOT NULL,
  label TEXT NOT NULL,
  course TEXT NOT NULL,
  pars TEXT NOT NULL,
  tee_position TEXT NOT NULL DEFAULT 'middle',
  pin_position TEXT NOT NULL DEFAULT 'white',
  wind_strength TEXT NOT NULL DEFAULT 'moderate',
  green_speed TEXT NOT NULL DEFAULT 'medium',
  starts_at TEXT NOT NULL,
  max_teams INTEGER NOT NULL DEFAULT 2,
  team_size INTEGER,
  notes TEXT NOT NULL DEFAULT '',
  casual_tee_time_id TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS altshot_teams(
  id TEXT PRIMARY KEY,
  tee_time_id TEXT NOT NULL,
  team_number INTEGER NOT NULL DEFAULT 1,
  player1_discord_id TEXT,
  team_name TEXT NOT NULL DEFAULT '',
  player2_name TEXT NOT NULL DEFAULT '',
  player3_name TEXT NOT NULL DEFAULT '',
  player4_name TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_altshot_teams_tt ON altshot_teams(tee_time_id);
CREATE TABLE IF NOT EXISTS altshot_team_members(
  id TEXT PRIMARY KEY,
  team_id TEXT NOT NULL,
  discord_id TEXT,
  name TEXT NOT NULL DEFAULT '',
  position INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_altshot_members_team
  ON altshot_team_members(team_id);
CREATE TABLE IF NOT EXISTS altshot_scores(
  team_id TEXT PRIMARY KEY,
  holes TEXT NOT NULL,
  total INTEGER NOT NULL,
  submitted_by TEXT NOT NULL,
  submitted_at TEXT NOT NULL
);

-- Match-play records: head-to-head (single) or best-ball team matches.
-- Every tee time has exactly 2 sides. 'single' = 1 player per side;
-- 'bestball' = team_size (2-4) players per side, same size both sides,
-- with an optional team name per side. All participants must be registered
-- app users (Discord-linked) — win/loss records need identity, so there
-- are no text-name guests. Both sides must be full before any score can be
-- saved. Scores are live (hole-by-hole); the server auto-completes the
-- match when the result is decided (3&2, 2 UP, All Square, ...).
-- matchplay_records holds per-player W-L-T tallies keyed by format only
-- ('single' for 1v1, 'bestball' for team best-ball). Migrated from the old
-- course+setup-keyed shape in _migrate (table is dropped and recreated).
CREATE TABLE IF NOT EXISTS matchplay_tee_times(
  id TEXT PRIMARY KEY,
  creator_discord_id TEXT NOT NULL,
  label TEXT NOT NULL,
  course TEXT NOT NULL,
  pars TEXT NOT NULL,
  tee_position TEXT NOT NULL DEFAULT 'back',
  pin_position TEXT NOT NULL DEFAULT 'black',
  wind_strength TEXT NOT NULL DEFAULT 'moderate',
  green_speed TEXT NOT NULL DEFAULT 'pro',
  starts_at TEXT NOT NULL,
  format TEXT NOT NULL DEFAULT 'single',
  team_size INTEGER NOT NULL DEFAULT 1,
  notes TEXT NOT NULL DEFAULT '',
  casual_tee_time_id TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS matchplay_sides(
  id TEXT PRIMARY KEY,
  tee_time_id TEXT NOT NULL,
  side_number INTEGER NOT NULL,
  team_name TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  UNIQUE (tee_time_id, side_number)
);
CREATE INDEX IF NOT EXISTS idx_matchplay_sides_tt
  ON matchplay_sides(tee_time_id);
CREATE TABLE IF NOT EXISTS matchplay_side_members(
  id TEXT PRIMARY KEY,
  side_id TEXT NOT NULL,
  discord_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (side_id, discord_id)
);
CREATE INDEX IF NOT EXISTS idx_matchplay_side_members_side
  ON matchplay_side_members(side_id);
CREATE TABLE IF NOT EXISTS matchplay_scores(
  tee_time_id TEXT PRIMARY KEY,
  hole_results TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'in_progress',
  winner_side INTEGER,
  result_text TEXT NOT NULL DEFAULT '',
  submitted_by TEXT NOT NULL,
  submitted_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS matchplay_records(
  id TEXT PRIMARY KEY,
  format TEXT NOT NULL,
  discord_id TEXT NOT NULL,
  player_name TEXT NOT NULL DEFAULT '',
  wins INTEGER NOT NULL DEFAULT 0,
  losses INTEGER NOT NULL DEFAULT 0,
  ties INTEGER NOT NULL DEFAULT 0,
  UNIQUE (format, discord_id)
);

-- Global team-name lock (AltShot + Matchplay best-ball). A name, once
-- chosen, belongs to the crew that first used it: no other group of
-- players may play under it. team_name is the normalized key
-- (strip + collapse whitespace + casefold); owner_ids is a JSON array
-- of sorted discord_id strings. A row starts pending (is_final=0,
-- pending_claim set to the team/side that claimed it) and is finalized
-- to the full roster once the roster is full or a score is submitted.
CREATE TABLE IF NOT EXISTS team_name_registry(
  team_name TEXT PRIMARY KEY,
  display_name TEXT NOT NULL DEFAULT '',
  owner_ids TEXT NOT NULL DEFAULT '[]',
  is_final INTEGER NOT NULL DEFAULT 0,
  pending_claim TEXT,
  created_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS gate_profiles(
  guild_id TEXT NOT NULL,
  discord_id TEXT NOT NULL,
  golf_username TEXT NOT NULL,
  golf_user_id INTEGER NOT NULL,
  pro_handicap REAL,
  tours TEXT NOT NULL DEFAULT '[]',
  first_name TEXT,
  heard_from TEXT,
  age INTEGER,
  timezone TEXT,
  verified_at TEXT NOT NULL,
  first_verified_at TEXT,
  PRIMARY KEY (guild_id, discord_id)
);
-- Durable ProTour placement (Cayden, 2026-12-11): once a gate
-- verification places a player in ProTour, a later handicap change
-- never takes it away. gate_profiles.tours is overwritten on
-- re-verify, so automatic registration reads this table instead.
CREATE TABLE IF NOT EXISTS protour_eligibility(
  guild_id TEXT NOT NULL,
  discord_id TEXT NOT NULL,
  granted_at TEXT NOT NULL,
  PRIMARY KEY (guild_id, discord_id)
);
CREATE TABLE IF NOT EXISTS gate_board(
  guild_id TEXT PRIMARY KEY,
  channel_id TEXT NOT NULL,
  message_id TEXT NOT NULL
);

-- GGA invite tracking (Cayden, 2026-12-14): clean start, no historical
-- invite uses credited. invite_cache is the last invite snapshot the bot
-- saw (re-baselined without credit on every startup, so joins/uses while
-- the bot was down are never guessed at). invite_attributions holds ONE
-- row per (guild, member) ever seen joining after tracking went live --
-- inviter_id NULL means unknown or admin-removed, and the row persisting
-- is what makes leave/rejoin count once and an admin removal stick.
-- A credit only counts on the leaderboard once the member also has a
-- gate_profiles row in the same guild (verified through the gate).
CREATE TABLE IF NOT EXISTS invite_cache(
  guild_id TEXT NOT NULL,
  code TEXT NOT NULL,
  inviter_id TEXT,
  inviter_name TEXT,
  uses INTEGER NOT NULL DEFAULT 0,
  max_uses INTEGER NOT NULL DEFAULT 0,
  deleted_at TEXT,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (guild_id, code)
);
CREATE TABLE IF NOT EXISTS invite_attributions(
  guild_id TEXT NOT NULL,
  member_id TEXT NOT NULL,
  inviter_id TEXT,
  inviter_name TEXT,
  invite_code TEXT,
  source TEXT NOT NULL
    CHECK(source IN ('join','unknown','admin','admin_removed')),
  joined_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (guild_id, member_id)
);
CREATE TABLE IF NOT EXISTS invite_board(
  guild_id TEXT PRIMARY KEY,
  channel_id TEXT NOT NULL,
  message_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invite_tracking_status(
  guild_id TEXT PRIMARY KEY,
  status TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL
);

-- GGA trading cards (Cayden, 2026-12-09): one card per player per
-- card-season ("S1" is a trading-card season, NOT an Alpenglow season
-- id). Serials are sequential per card-season (GGA-S1-0001, ...),
-- edition is 1/1, rarity comes from tournament wins / finishes.
-- stats_json is the frozen Golf+ snapshot at mint time; featured_json
-- is an optional manual featured round (user-stated, never invented);
-- avatar_traits_json is the LEGACY seeded avatar (deterministic per
-- Discord id). It no longer drives the face (Cayden, 2026-12-09):
-- the face comes from avatar_features_json (random at mint time) or
-- from the player's card photo. The column stays for backward
-- compatibility and is never deleted.
-- avatar_features_json is the portrait feature set, chosen AT RANDOM
-- at mint time (hair, cap, jersey, facial hair, expression,
-- background, pose) and stored — never re-rolled.
CREATE TABLE IF NOT EXISTS player_cards(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  guild_id TEXT NOT NULL,
  discord_id TEXT NOT NULL,
  golfplus_username TEXT NOT NULL,
  card_season TEXT NOT NULL DEFAULT 'S1',
  serial TEXT NOT NULL UNIQUE,
  rarity TEXT NOT NULL DEFAULT 'common'
    CHECK(rarity IN ('common','uncommon','rare','epic','legendary')),
  -- Foil tier (Cayden, 2026-12-10 14:41 MST): 0 = no foil,
  -- 1 = neutral glossy shine (no rainbow), 2 = same glossy foil
  -- + white golf-ball/dimpled border (headshot), 3 = full art
  -- rainbow foil, 4 = full art + textures, gold dimpled border +
  -- purple-and-gold foil (Cayden, 2026-12-11).
  -- Rolled per rarity at mint. Purely visual — never changes stats
  -- or serial. Existing cards stay 0 (no retroactive roll); they
  -- get their foil shot later via the re-pull.
  foil_tier INTEGER NOT NULL DEFAULT 0,
  edition TEXT NOT NULL DEFAULT '1/1',
  minted_at TEXT NOT NULL,
  stats_json TEXT,
  featured_json TEXT,
  avatar_traits_json TEXT NOT NULL DEFAULT '{}',
  avatar_features_json TEXT NOT NULL DEFAULT '{}',
  -- Hide-my-stats (Cayden, 2026-12-09): 1 hides the BACK of the
  -- card (the stats) from other players; the front — avatar, wins,
  -- handicap, rarity, the card itself — is always visible.
  hide_stats INTEGER NOT NULL DEFAULT 0,
  -- state_version increments on every genuine live-card state
  -- change (re-pull / regen / rarity-ladder change; mint is 1),
  -- so pull-specific special portraits key to the exact state.
  -- display_vault_id is UNUSED legacy data from the rolled-back
  -- Vault (Cayden, 2026-12-11): kept for schema compatibility,
  -- never read -- everyone displays the live card.
  state_version INTEGER NOT NULL DEFAULT 1,
  display_vault_id INTEGER,
  -- Artwork assigned when this exact state was obtained
  -- (Cayden, 2026-12-11): 'normal' (scene NULL),
  -- 'full_art' (one of three scenes, T3/T4) or 'championship'
  -- (one of four venues, re-pull bonus / legitimate ladder carry).
  -- NULL only on pre-assignment legacy states, whose art is read
  -- from exact special evidence and never guessed.
  artwork_kind TEXT,
  artwork_scene TEXT,
  updated_at TEXT NOT NULL,
  UNIQUE(guild_id, discord_id, card_season)
);
CREATE INDEX IF NOT EXISTS idx_player_cards_serial ON player_cards(serial);
CREATE INDEX IF NOT EXISTS idx_player_cards_player
  ON player_cards(guild_id, discord_id);
-- Card photos (Cayden, 2026-12-09): an optional photo a player takes
-- at sign-in / on Profile, used ONLY as the likeness reference for
-- generating their card portrait. The photo itself is NEVER shown on
-- the card (the card always shows the generated dimpled golf-ball
-- head) and is never served by any GET endpoint — it exists only so
-- the portrait generator can see it. One photo per player per guild;
-- re-uploading replaces it. `source` is 'upload' (the player took a
-- photo) or 'golfplus' (their Golf+ avatar photo, pulled from their
-- verified Golf+ account — that is what makes it "of them", Cayden
-- 2026-12-09); setting one source replaces the other, latest choice
-- wins. The Golf+ CDN URL is signed/expiring, so only the
-- downloaded copy is stored — the URL itself is never kept.
CREATE TABLE IF NOT EXISTS card_photos(
  guild_id TEXT NOT NULL,
  discord_id TEXT NOT NULL,
  photo BLOB NOT NULL,
  content_type TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'upload'
    CHECK(source IN ('upload', 'golfplus')),
  uploaded_at TEXT NOT NULL,
  PRIMARY KEY (guild_id, discord_id)
);

-- Server-generated portraits (Cayden, 2026-12-09 — portrait
-- automation): when a player uploads a card photo or sets their
-- Golf+ avatar, the API generates their dimpled golf-ball-head
-- portrait in the background (OpenAI image edit, likeness as input)
-- and stores the result HERE, in the DB, so it survives restarts —
-- same blob-in-SQLite pattern as card_photos. One row per player
-- per guild. `status` is 'pending' (likeness on file, generation
-- not finished), 'ready' (image holds the portrait), 'failed'
-- (generation failed; failure_reason says why — never a key), or no
-- row at all ('none': no likeness, nothing to generate). A new
-- likeness re-upload flips the row back to 'pending' (image cleared)
-- so the card never shows a stale portrait. A placed portrait in
-- cards.AVATAR_PORTRAITS always wins over this table and generation
-- is skipped entirely for those players — Alumec's and HASKE23's
-- placed portraits are never regenerated or replaced.
CREATE TABLE IF NOT EXISTS generated_portraits(
  guild_id TEXT NOT NULL,
  discord_id TEXT NOT NULL,
  image BLOB,
  content_type TEXT,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK(status IN ('pending','ready','failed')),
  failure_reason TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  needs_new_photo INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (guild_id, discord_id)
);
-- `attempts` counts CONSECUTIVE failed generation attempts for the
-- current likeness (Cayden, 2026-12-09: retry up to 3 attempts per
-- generation; a new likeness resets the count, a success resets it
-- too). `needs_new_photo` is 1 once 3 attempts have failed in a row
-- — the player must upload a NEW photo to try again; a missing
-- OpenAI key never counts as an attempt (server-side problem, not
-- a bad likeness).

-- Successful portrait generations (Cayden, 2026-12-09 — portrait
-- rules): one row per successful generation, append-only. The
-- eligibility rules read this history: the FIRST generation is
-- free; after it, up to 3 successful regenerations are allowed
-- inside the 3-week grace window from mint, and after the window a
-- new portrait needs 8 months since the last success here.
CREATE TABLE IF NOT EXISTS portrait_generations(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  guild_id TEXT NOT NULL,
  discord_id TEXT NOT NULL,
  source TEXT NOT NULL CHECK(source IN ('upload', 'golfplus')),
  generated_at TEXT NOT NULL,
  archive_path TEXT
);
CREATE INDEX IF NOT EXISTS idx_portrait_generations_player
  ON portrait_generations(guild_id, discord_id, generated_at);

-- Pull-specific special portraits (Cayden, 2026-12-11): the 1-in-5
-- championship bonus and T3/T4 full art belong to the EXACT card
-- state (season + state_version) that earned them, never to the
-- player. generated_portraits above is the BASE headshot only and
-- is never overwritten by a special, so the next re-pull/regen
-- reverts to the base (or stash) unless it earns its own special.
-- A special that finishes late updates only its own state's row,
-- never the live card. One special per state: a championship
-- bonus replaces that state's full art and vice versa (the latest
-- generation for the pull is the pull's art).
CREATE TABLE IF NOT EXISTS player_card_special_portraits(
  guild_id TEXT NOT NULL,
  discord_id TEXT NOT NULL,
  card_season TEXT NOT NULL,
  state_version INTEGER NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('championship', 'full_art')),
  -- Why this art exists (2026-12-11):
  -- 'pull_bonus' (the re-pull 1-in-5 championship bonus),
  -- 'pull_full_art' (T3/T4 art the obtained state itself starts),
  -- 'normal' (photo / Golf+ / crew generation, even T3/T4 full
  -- art), or 'ladder_carry' (existing art copied to a ladder state,
  -- not newly generated). NULL only on rows predating the column.
  origin TEXT,
  scene TEXT,
  image BLOB,
  content_type TEXT,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK(status IN ('pending','ready','failed')),
  failure_reason TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (guild_id, discord_id, card_season, state_version)
);

-- Full card regenerations (Cayden, 2026-12-10 — card lock): a minted
-- card's stats + rarity are LOCKED, so the deliberate re-roll
-- belongs to Cayden alone. One row per regeneration — the first
-- regen in a card season is free (included), additional regens in
-- the same season are charged at CARD_REGEN_COST_CREDITS each, with
-- NO cap on how many paid regens (ruled 2026-12-10 13:15 MST — the
-- once-per-season limit was removed once credits are charged).
-- `cost_charged` is 0 for the free one, the price for paid ones.
CREATE TABLE IF NOT EXISTS card_regenerations(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  guild_id TEXT NOT NULL,
  discord_id TEXT NOT NULL,
  card_season TEXT NOT NULL,
  cost_charged INTEGER NOT NULL DEFAULT 0,
  regenerated_at TEXT NOT NULL
);

-- Free card re-pull grants (Cayden, 2026-12-10 10:39 MST): 1 free
-- re-roll per tournament, and they DO NOT stack (use it or lose
-- it). One row per consumed free re-pull — a grant is "available"
-- for every tournament the player is REGISTERED in while that
-- tournament is still active (registration_open / in_progress)
-- and no used grant row exists for it; an unused grant expires
-- when its tournament ends (it was never banked anywhere — the
-- row only exists once consumed, so nothing carries across
-- tournaments). Extra re-pulls beyond the free one cost
-- cards.CARD_REPULL_COST_CREDITS each (0 for now).
CREATE TABLE IF NOT EXISTS card_repull_grants(
  guild_id TEXT NOT NULL,
  discord_id TEXT NOT NULL,
  tournament_id INTEGER NOT NULL,
  used_at TEXT,
  PRIMARY KEY (guild_id, discord_id, tournament_id)
);

-- Card history (Cayden, 2026-12-10): every time a card changes, the
-- version BEFORE the change is saved as its own copy — "all minted
-- copies are saved prior to being changed" — so old-season cards
-- survive for collections. Append-only; one row per saved version.
-- `reason` names what changed it ('card_regen' now; the automatic
-- rarity upgrade is a later follow-up and reuses the same helper).
-- The live card stays the single current version; these rows are the
-- archive. The portrait is referenced, not copied: portrait_version
-- (the generated portrait's updated_at, the same value the card
-- JSON carries) + avatar_asset (placed / stash asset path), so a
-- saved version can say which portrait it had.
CREATE TABLE IF NOT EXISTS player_card_versions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  guild_id TEXT NOT NULL,
  discord_id TEXT NOT NULL,
  card_season TEXT NOT NULL,
  serial TEXT NOT NULL,
  stats_json TEXT,
  rarity TEXT NOT NULL,
  -- Foil tier of the saved version (Cayden, 2026-12-10): a saved
  -- prior version keeps the foil tier it had when it was saved.
  foil_tier INTEGER NOT NULL DEFAULT 0,
  featured_json TEXT,
  portrait_version TEXT,
  avatar_asset TEXT,
  -- The live card's state_version when snapshotted (2026-12-11);
  -- NULL on older rows.
  state_version INTEGER,
  artwork_kind TEXT,
  artwork_scene TEXT,
  reason TEXT NOT NULL,
  saved_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_player_card_versions_player
  ON player_card_versions(guild_id, discord_id, card_season, saved_at);

-- UNUSED legacy Card Vault table: Cayden rolled the Vault back
-- 2026-12-11 ("I take back the vault idea. It's really slowed
-- down the app."). The table/columns/data are retained only for
-- schema compatibility -- no runtime path reads or writes it, and
-- there is no destructive migration. The live card is the only
-- card; player_card_versions history snapshots still record
-- pre-change states, but no UI recovers them.
CREATE TABLE IF NOT EXISTS player_card_vault(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  guild_id TEXT NOT NULL,
  discord_id TEXT NOT NULL,
  card_season TEXT NOT NULL,
  serial TEXT NOT NULL,
  golfplus_username TEXT NOT NULL,
  edition TEXT NOT NULL DEFAULT '1/1',
  minted_at TEXT NOT NULL,
  card_updated_at TEXT,
  state_version INTEGER,
  stats_json TEXT,
  rarity TEXT NOT NULL DEFAULT 'common',
  foil_tier INTEGER NOT NULL DEFAULT 0,
  featured_json TEXT,
  avatar_traits_json TEXT NOT NULL DEFAULT '{}',
  avatar_features_json TEXT NOT NULL DEFAULT '{}',
  avatar_asset TEXT,
  portrait BLOB,
  portrait_content_type TEXT,
  portrait_version TEXT,
  source TEXT NOT NULL,
  pack_tier TEXT,
  source_key TEXT NOT NULL,
  saved_at TEXT NOT NULL,
  -- Manual pin (2026-12-11): the player saved this exact state by
  -- hand (unused legacy);
  -- `source` still names how the state was pulled when the row
  -- already existed, so this flag, not source, is the pin.
  is_manual INTEGER NOT NULL DEFAULT 0,
  -- Pull-artwork evidence only for a legacy championship bonus
  -- healed onto a pre-state-version history row, which has no
  -- player_card_special_portraits key. State rows read the special
  -- row's origin instead (so a void/replacement stays truthful).
  pull_artwork_kind TEXT,
  pull_artwork_at TEXT,
  -- When this state was pulled (the live card's updated_at at the
  -- pull; a history import's snapshot time, the best evidence a
  -- pre-Vault row carries). Unused legacy, unlike
  -- card_updated_at -- this is what sort/filter UI reads.
  pulled_at TEXT,
  -- Assigned artwork frozen with the state (see player_cards);
  -- NULL only for legacy rows with no recorded assignment.
  artwork_kind TEXT,
  artwork_scene TEXT,
  UNIQUE(guild_id, discord_id, source_key)
);
CREATE INDEX IF NOT EXISTS idx_player_card_vault_player
  ON player_card_vault(guild_id, discord_id, card_season, saved_at);

-- Crew review of Golf+ avatars (Cayden, 2026-12-09 — portrait
-- rules): a Golf+ avatar is only a valid likeness when it is
-- relatable to a human (a cartoon/humanoid is fine). Logos,
-- animals, text images and anything not based on human features
-- are NOT — a blocked player stays with their stash avatar for the
-- Golf+ path (they may still upload a photo during the window).
-- One row per blocked player; deleting the row unblocks them
-- (the correction path — every decision needs an undo).
CREATE TABLE IF NOT EXISTS golfplus_portrait_blocks(
  guild_id TEXT NOT NULL,
  discord_id TEXT NOT NULL,
  blocked_by TEXT,
  blocked_at TEXT NOT NULL,
  PRIMARY KEY (guild_id, discord_id)
);

-- Stash avatar claims (Cayden, 2026-12-09): the 45 pre-generated
-- stash portraits are auto-assigned at mint — one stash id per
-- player per guild, lowest-numbered unclaimed id first. stash_id is
-- the primary key, so an id can only ever be claimed once, by one
-- player. The DB is the live source of truth for who holds what;
-- the stash registry.json in the goal files is the generation
-- record. A player with a placed portrait (cards.AVATAR_PORTRAITS)
-- never gets a claim.
CREATE TABLE IF NOT EXISTS stash_avatar_claims(
  stash_id TEXT PRIMARY KEY,
  guild_id TEXT,
  discord_id TEXT NOT NULL,
  claimed_at TEXT
);

-- League placeholders + Squabbit scores (Cayden, 2026-12-11). These
-- are deliberately NOT players, scorecards, tee times, or witnesses:
-- a placeholder is a league identity waiting for its real app account,
-- and an imported score is one final to-par round score with its source.
CREATE TABLE IF NOT EXISTS league_placeholders(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  guild_id TEXT NOT NULL,
  league TEXT NOT NULL CHECK(league IN ('protour','ggaccessible','gga_teams')),
  display_name TEXT NOT NULL,
  normalized_name TEXT NOT NULL,
  mapped_golfplus_handle TEXT,
  anchor_tournament_id INTEGER REFERENCES tournaments(id) ON DELETE SET NULL,
  eligible_from TEXT,
  status TEXT NOT NULL DEFAULT 'active'
    CHECK(status IN ('active','claimed','inactive')),
  claimed_by TEXT,
  match_method TEXT,
  match_confidence REAL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(guild_id, league, normalized_name)
);
CREATE TABLE IF NOT EXISTS placeholder_aliases(
  guild_id TEXT NOT NULL,
  league TEXT NOT NULL,
  normalized_name TEXT NOT NULL,
  source_name TEXT NOT NULL,
  placeholder_id INTEGER NOT NULL
    REFERENCES league_placeholders(id) ON DELETE CASCADE,
  PRIMARY KEY(guild_id, league, normalized_name)
);
CREATE TABLE IF NOT EXISTS placeholder_entries(
  placeholder_id INTEGER NOT NULL
    REFERENCES league_placeholders(id) ON DELETE CASCADE,
  tournament_id INTEGER NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
  PRIMARY KEY(placeholder_id, tournament_id)
);
CREATE TABLE IF NOT EXISTS placeholder_match_rejections(
  placeholder_id INTEGER NOT NULL
    REFERENCES league_placeholders(id) ON DELETE CASCADE,
  discord_id TEXT NOT NULL,
  rejected_by TEXT,
  rejected_at TEXT NOT NULL,
  PRIMARY KEY(placeholder_id, discord_id)
);
CREATE TABLE IF NOT EXISTS placeholder_team_claims(
  placeholder_id INTEGER NOT NULL
    REFERENCES league_placeholders(id) ON DELETE CASCADE,
  team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  PRIMARY KEY(placeholder_id, team_id)
);
CREATE TABLE IF NOT EXISTS squabbit_sources(
  tournament_id INTEGER PRIMARY KEY
    REFERENCES tournaments(id) ON DELETE CASCADE,
  url TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  last_attempt_at TEXT,
  last_success_at TEXT,
  last_error TEXT,
  unmatched_json TEXT NOT NULL DEFAULT '[]',
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS imported_scores(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tournament_id INTEGER NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
  round_number INTEGER NOT NULL,
  slot_key TEXT NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('solo','team','team_player')),
  placeholder_id INTEGER REFERENCES league_placeholders(id) ON DELETE SET NULL,
  player_discord_id TEXT,
  team_id INTEGER REFERENCES teams(id) ON DELETE CASCADE,
  source_name TEXT NOT NULL,
  to_par INTEGER,
  locked INTEGER NOT NULL DEFAULT 0,
  admin_override INTEGER NOT NULL DEFAULT 0,
  suppressed INTEGER NOT NULL DEFAULT 0,
  missing INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL,
  UNIQUE(tournament_id, round_number, slot_key)
);
CREATE INDEX IF NOT EXISTS idx_imported_scores_tournament
  ON imported_scores(tournament_id, round_number);
CREATE TABLE IF NOT EXISTS placeholder_season_points(
  season_id INTEGER NOT NULL REFERENCES seasons(id) ON DELETE CASCADE,
  tournament_id INTEGER NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
  placeholder_id INTEGER NOT NULL
    REFERENCES league_placeholders(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  points INTEGER NOT NULL,
  transferred_to TEXT,
  UNIQUE(season_id, tournament_id, placeholder_id)
);
-- Alpenglow course-adjusted handicaps (Cayden, 2026-12-13). The mode
-- lives in its own table: no row = 'standard' (today's behavior,
-- including Squabbit-net-official GGAccessible), so shipping this
-- changes nothing live. Adjusted pars themselves ship in code
-- (src/adjusted_pars.json, imported by tools/import_adjusted_pars.py);
-- only admin corrections are stored here, so a re-import can never
-- overwrite a correction -- resetting deletes the override row.
CREATE TABLE IF NOT EXISTS tournament_scoring_modes(
  tournament_id INTEGER PRIMARY KEY
    REFERENCES tournaments(id) ON DELETE CASCADE,
  mode TEXT NOT NULL CHECK(mode IN ('standard','alpenglow_handicap')),
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS adjusted_par_overrides(
  course TEXT NOT NULL,
  tee_position TEXT NOT NULL,
  pin_position TEXT NOT NULL,
  wind_strength TEXT NOT NULL,
  green_speed TEXT NOT NULL,
  adjusted_par REAL NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY(course, tee_position, pin_position, wind_strength, green_speed)
);
CREATE TABLE IF NOT EXISTS tournament_handicaps(
  tournament_id INTEGER NOT NULL
    REFERENCES tournaments(id) ON DELETE CASCADE,
  player_discord_id TEXT NOT NULL,
  handicap REAL NOT NULL,
  source TEXT NOT NULL,
  locked_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY(tournament_id, player_discord_id)
);
-- League handicap shadow trial (Cayden, 2026-12-16): Squabbit net
-- stays official while our own GGAccessible handicap builds beside
-- it from app cards. Opt-in per season -- no row, no trial, so a
-- deploy changes nothing. counts_from is a Pacific date: only
-- tournaments ending on/after it ever feed the handicap, which is
-- how starting mid-season counts the current event onward without
-- backfilling events that had already ended. The seed is pulled
-- once per player per season and never re-pulled; the current
-- handicap itself is derived on read (no mutable table), so score
-- corrections carry into future events on their own, while the
-- tournament_handicaps lock keeps a started event still.
CREATE TABLE IF NOT EXISTS season_handicap_trials(
  season_id INTEGER PRIMARY KEY
    REFERENCES seasons(id) ON DELETE CASCADE,
  counts_from TEXT NOT NULL,
  activated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS season_handicap_seeds(
  season_id INTEGER NOT NULL REFERENCES seasons(id) ON DELETE CASCADE,
  player_discord_id TEXT NOT NULL,
  seed_handicap REAL NOT NULL,
  source TEXT NOT NULL,
  seeded_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY(season_id, player_discord_id)
);
"""


def _json_list(raw) -> list:
    """Decode a JSON-encoded int list column; [] on anything unexpected."""
    try:
        val = json.loads(raw or "[]")
    except (ValueError, TypeError):
        return []
    return [int(x) for x in val] if isinstance(val, list) else []


def _json_str_list(raw) -> list:
    """Decode a JSON-encoded string list column; [] on anything unexpected."""
    try:
        val = json.loads(raw or "[]")
    except (ValueError, TypeError):
        return []
    return [str(x) for x in val] if isinstance(val, list) else []


def utcnow_iso() -> str:    return datetime.now(timezone.utc).isoformat()


def tournament_is_historical(tournament, today=None) -> bool:
    """The one current/future boundary for rosters and registration.

    Historical means manually completed OR the tournament's end date
    has fully passed in Pacific time. Tournament end_date is the
    overall window (round dates are validated inside it), and the
    existing round-end rule applies: ending today Pacific is still
    current through Pacific midnight; a missing/unparseable end date
    never closes by date. ``today`` is injectable for tests.
    """
    tournament = tournament or {}
    return (tournament.get("status") == "completed"
            or scoring_logic.round_has_ended(
                tournament.get("end_date"), today=today))


# Window for "upcoming" tee-time lists: a tee time whose start is this many
# minutes in the past still shows as upcoming. A four-man round takes ~2h,
# and the list entry is the only path to score entry, so tee times must not
# drop off mid-round. (The original 10-minute grace was for backdating a tee
# time at setup — creation never rejected past starts, so that still works.)
# Deliberately NOT applied to get_reminder_due (push reminders must only
# target future starts).
_UPCOMING_GRACE_MINUTES = 180


def upcoming_bound_iso() -> str:
    """ISO-8601 lower bound for upcoming tee-time filters (now minus grace).

    Same string format as utcnow_iso(), so lexicographic comparison stays
    chronological (see get_reminder_due).
    """
    return (datetime.now(timezone.utc)
            - timedelta(minutes=_UPCOMING_GRACE_MINUTES)).isoformat()


_BUSY_TIMEOUT_MS = 30000


async def _tune(con: aiosqlite.Connection) -> None:
    """Tune a fresh connection for the bot + API sharing one SQLite file.

    WAL mode lets readers and the one writer work at the same time
    instead of blocking each other (the mode is stored on the database
    file, so setting it per connection is just insurance for fresh
    files). The busy timeout makes a connection wait for the write
    lock instead of failing with 'database is locked' when several
    players submit at once.
    """
    await con.execute("PRAGMA journal_mode=WAL")
    await con.execute(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}")


async def _open(db_path: str) -> aiosqlite.Connection:
    """Open a tuned connection; the caller closes it."""
    con = await aiosqlite.connect(db_path, timeout=_BUSY_TIMEOUT_MS / 1000)
    await _tune(con)
    return con


@asynccontextmanager
async def _connect(db_path: str):
    """Open a tuned connection as an async context manager."""
    con = await _open(db_path)
    try:
        yield con
    finally:
        await con.close()


async def init_db(db_path: str) -> None:
    async with _connect(db_path) as con:
        await con.executescript(SCHEMA)
        await con.commit()
    await _migrate(db_path)
    # Players who were already in the app when GGA Teams placeholders
    # were seeded never passed through a handle-setting claim hook.
    # Repair them on every startup; the sweep is idempotent.
    await ensure_team_placeholder_identities(db_path)
    await auto_claim_league_placeholders(db_path)
    await claim_placeholders_for_existing_players(db_path)
    await sync_automatic_registrations(db_path)
    await repair_gga_teams_tee_time_capacities(db_path)


async def _migrate(db_path: str) -> None:
    """Bring pre-existing databases up to the current schema.

    - Adds tournaments.start_date / end_date when missing.
    - Adds tournaments.tee_position / pin_position / wind_strength /
      green_speed when missing (NOT NULL with the same defaults as a
      fresh schema).
    - Adds tournaments.league / seasons.league when missing (NOT NULL
      DEFAULT 'protour' — pre-league rows backfill to ProTour; the live
      pre-league tournaments/seasons were wiped, but the migration must
      not fail on a non-empty table).
    - Adds tournaments.team_scoring (NULL = no team-scoring choice) and
      rounds.format (NULL = the round inherits the tournament's format)
      when missing (GGA Teams team scoring, Cayden 2026-12-01).
    - Rebuilds the tournaments table when its format CHECK predates
      'mixed' (SQLite can't ALTER a CHECK constraint, so the table is
      copied into the new shape — all rows are preserved, including
      league and team_scoring).
    - Rebuilds the tournaments table when its format CHECK predates
      'scramble' (SQLite can't ALTER a CHECK constraint, so the table is
      copied into the new shape — all rows are preserved).
    - Rebuilds the scorecards table when its status CHECK predates
      'in_progress' (live hole-by-hole entry), same copy-preserve pattern.
    - Rebuilds the scorecards table when casual_tee_time_id is missing:
      tournament_id becomes nullable and exactly one of tournament_id /
      casual_tee_time_id must be set (CHECK).
    - Rebuilds the wallet_ledger table when its type CHECK predates
      'card_regen' (Cayden-only card regeneration charge, Cayden
      2026-12-10) or 'card_repull' (player card re-pull charge,
      Cayden 2026-12-10): SQLite can't ALTER a CHECK constraint, so
      the table is copied into the new shape — all rows are
      preserved.
    - Adds casual_tee_times.format / matchplay_tee_time_id /
      altshot_tee_time_id when missing (casual formats).
    - Adds matchplay_tee_times.casual_tee_time_id and
      altshot_tee_times.casual_tee_time_id when missing (back-references so
      linked games stay out of the dedicated tabs).
    - Adds players.golfplus_handle / timezone / stats_private when missing.
    - Adds gate_profiles.first_verified_at when missing (backfilled from
      verified_at; the gate-status board's "new signups" window, Cayden
      2026-12-02).
    - Adds gate_profiles.heard_from / age / timezone when missing (gate
      form v2, Cayden 2026-12-03).
    - Adds gate_profiles.first_name when missing, backfilled to ''
      (gate form v3 — first name asked at profile setup, Cayden
      2027-01-01).
    - Rebuilds gate_profiles with a (guild_id, discord_id) primary key
      when guild_id is missing (gate goes live in GGA too, Cayden
      2026-12-04): pre-existing rows backfill to the Alpenglow guild id
      — a member in both guilds now holds one profile per guild.
    - Adds scorecards.submitted_by when missing.
    - Adds tee_time_players.team_id (which tournament team the rep is
      playing for) and teams.partner_name (typed non-app partner) when
      missing (alt-shot team play).
    - player_cards is created by the SCHEMA executescript (CREATE
      TABLE IF NOT EXISTS), so pre-existing databases gain it on init
      (trading cards, Cayden 2026-12-09); avatar_features_json is
      added by ALTER TABLE when missing (random features, 2026-12-09).
      card_photos is a new table, also created by the SCHEMA script.
      generated_portraits is likewise created by the SCHEMA script
      (server-generated portraits, 2026-12-09) — no ALTER needed.
    New tables (join_requests, side_quests) are handled by the idempotent
    CREATE TABLE IF NOT EXISTS in SCHEMA.
    """
    async with _connect(db_path) as con:
        cur = await con.execute("PRAGMA table_info(tournaments)")
        cols = [r[1] for r in await cur.fetchall()]
        if "start_date" not in cols:
            await con.execute("ALTER TABLE tournaments ADD COLUMN start_date TEXT")
        if "end_date" not in cols:
            await con.execute("ALTER TABLE tournaments ADD COLUMN end_date TEXT")
        for col, default in (("tee_position", "'middle'"),
                             ("pin_position", "'white'"),
                             ("wind_strength", "'moderate'"),
                             ("green_speed", "'pro'")):
            if col not in cols:
                await con.execute(
                    f"ALTER TABLE tournaments ADD COLUMN {col} "
                    f"TEXT NOT NULL DEFAULT {default}"
                )
        if "league" not in cols:
            await con.execute(
                "ALTER TABLE tournaments ADD COLUMN league TEXT NOT NULL"
                " DEFAULT 'protour'"
                " CHECK(league IN ('protour','ggaccessible','gga_teams'))"
            )
        if "team_scoring" not in cols:
            await con.execute(
                "ALTER TABLE tournaments ADD COLUMN team_scoring TEXT"
                " CHECK(team_scoring IN ('cumulative'))"
            )
        if "purse" not in cols:
            await con.execute(
                "ALTER TABLE tournaments ADD COLUMN purse INTEGER"
                " CHECK(purse IS NULL OR purse >= 0)"
            )
        await con.commit()

        cur = await con.execute("PRAGMA table_info(players)")
        player_cols = [r[1] for r in await cur.fetchall()]
        if "golfplus_handle" not in player_cols:
            await con.execute("ALTER TABLE players ADD COLUMN golfplus_handle TEXT")
            await con.commit()
        if "timezone" not in player_cols:
            await con.execute("ALTER TABLE players ADD COLUMN timezone TEXT")
            await con.commit()
        if "stats_private" not in player_cols:
            await con.execute(
                "ALTER TABLE players ADD COLUMN stats_private INTEGER"
                " NOT NULL DEFAULT 0"
            )
            await con.commit()

        cur = await con.execute("PRAGMA table_info(notification_prefs)")
        pref_cols = [r[1] for r in await cur.fetchall()]
        if "witness_designated" not in pref_cols:
            await con.execute(
                "ALTER TABLE notification_prefs ADD COLUMN"
                " witness_designated INTEGER NOT NULL DEFAULT 1"
            )
            await con.commit()

        cur = await con.execute("PRAGMA table_info(scorecards)")
        card_cols = [r[1] for r in await cur.fetchall()]
        if "submitted_by" not in card_cols:
            await con.execute("ALTER TABLE scorecards ADD COLUMN submitted_by TEXT")
            await con.commit()
        if "round_number" not in card_cols:
            await con.execute(
                "ALTER TABLE scorecards ADD COLUMN round_number INTEGER"
                " NOT NULL DEFAULT 1"
            )
            await con.commit()
        if "witness_name" not in card_cols:
            await con.execute(
                "ALTER TABLE scorecards ADD COLUMN witness_name TEXT")
            await con.commit()
        if "hole_times_json" not in card_cols:
            await con.execute(
                "ALTER TABLE scorecards ADD COLUMN hole_times_json TEXT")
            await con.commit()
        # Trading cards (Cayden, 2026-12-09): avatar_features_json is
        # the random-at-mint feature set; pre-existing cards (minted
        # before it existed) keep '{}' and the portrait script treats
        # a missing/empty set as "roll a fresh one and store it".
        # card_photos is created by the SCHEMA executescript above.
        cur = await con.execute("PRAGMA table_info(player_cards)")
        pc_cols = [r[1] for r in await cur.fetchall()]
        if "avatar_features_json" not in pc_cols:
            await con.execute(
                "ALTER TABLE player_cards ADD COLUMN"
                " avatar_features_json TEXT NOT NULL DEFAULT '{}'")
            await con.commit()
        # Trading cards (Cayden, 2026-12-09): card_photos.source
        # ('upload' | 'golfplus') records where the likeness
        # reference came from. Pre-existing rows are uploads.
        cur = await con.execute("PRAGMA table_info(card_photos)")
        cp_cols = [r[1] for r in await cur.fetchall()]
        if "source" not in cp_cols:
            await con.execute(
                "ALTER TABLE card_photos ADD COLUMN"
                " source TEXT NOT NULL DEFAULT 'upload'")
            await con.commit()
        # Trading cards (Cayden, 2026-12-09): portrait rules —
        # generated_portraits.attempts / needs_new_photo track
        # consecutive failed generations (3 in a row = upload a new
        # photo). portrait_generations and golfplus_portrait_blocks
        # are created by the SCHEMA executescript above.
        cur = await con.execute("PRAGMA table_info(generated_portraits)")
        gen_cols = [r[1] for r in await cur.fetchall()]
        if "attempts" not in gen_cols:
            await con.execute(
                "ALTER TABLE generated_portraits ADD COLUMN"
                " attempts INTEGER NOT NULL DEFAULT 0")
            await con.commit()
        if "needs_new_photo" not in gen_cols:
            await con.execute(
                "ALTER TABLE generated_portraits ADD COLUMN"
                " needs_new_photo INTEGER NOT NULL DEFAULT 0")
            await con.commit()
        # Portrait archive (Cayden, 2026-12-09): every successful
        # generation also lands as a file on disk; the history row
        # records where, so a future-season card can reuse it.
        cur = await con.execute(
            "PRAGMA table_info(portrait_generations)")
        hist_cols = [r[1] for r in await cur.fetchall()]
        if "archive_path" not in hist_cols:
            await con.execute(
                "ALTER TABLE portrait_generations ADD COLUMN"
                " archive_path TEXT")
            await con.commit()
        # Trading cards (Cayden, 2026-12-09): player_cards.hide_stats
        # (1 hides the card BACK from other players; the front is
        # always visible). Pre-existing cards default to visible.
        # stash_avatar_claims is created by the SCHEMA executescript.
        cur = await con.execute("PRAGMA table_info(player_cards)")
        pc_cols = [r[1] for r in await cur.fetchall()]
        if "hide_stats" not in pc_cols:
            await con.execute(
                "ALTER TABLE player_cards ADD COLUMN"
                " hide_stats INTEGER NOT NULL DEFAULT 0")
            await con.commit()
        # Foil tier (Cayden, 2026-12-10 14:41 MST):
        # player_cards.foil_tier (0 = no foil, 1-4) and the same
        # column on player_card_versions, so a saved prior version
        # keeps the foil tier it had. Pre-existing cards/versions
        # default to 0 — NO retroactive roll; existing players get
        # their foil shot later via the re-pull.
        cur = await con.execute("PRAGMA table_info(player_cards)")
        pc_cols = [r[1] for r in await cur.fetchall()]
        if "foil_tier" not in pc_cols:
            await con.execute(
                "ALTER TABLE player_cards ADD COLUMN"
                " foil_tier INTEGER NOT NULL DEFAULT 0")
            await con.commit()
        cur = await con.execute(
            "PRAGMA table_info(player_card_versions)")
        ver_cols = [r[1] for r in await cur.fetchall()]
        if "foil_tier" not in ver_cols:
            await con.execute(
                "ALTER TABLE player_card_versions ADD COLUMN"
                " foil_tier INTEGER NOT NULL DEFAULT 0")
            await con.commit()
        # player_cards.state_version (existing cards start at 1) +
        # the now-unused legacy display_vault_id column, and
        # player_card_versions.state_version. player_card_vault
        # itself is created by the SCHEMA executescript above and
        # kept only for schema compatibility (Vault rolled back
        # 2026-12-11; nothing reads or writes it at runtime).
        cur = await con.execute("PRAGMA table_info(player_cards)")
        pc_cols = [r[1] for r in await cur.fetchall()]
        if "state_version" not in pc_cols:
            await con.execute(
                "ALTER TABLE player_cards ADD COLUMN"
                " state_version INTEGER NOT NULL DEFAULT 1")
            await con.commit()
        if "display_vault_id" not in pc_cols:
            await con.execute(
                "ALTER TABLE player_cards ADD COLUMN"
                " display_vault_id INTEGER")
            await con.commit()
        cur = await con.execute(
            "PRAGMA table_info(player_card_versions)")
        ver_cols = [r[1] for r in await cur.fetchall()]
        if "state_version" not in ver_cols:
            await con.execute(
                "ALTER TABLE player_card_versions ADD COLUMN"
                " state_version INTEGER")
            await con.commit()
        # Legacy Vault columns (compatibility only; data unused)
        # and generation origin on specials. Special origin stays
        # NULL on old rows and is interpreted from kind at read
        # time (see _legacy_artwork) rather than guessed here.
        cur = await con.execute(
            "PRAGMA table_info(player_card_vault)")
        vault_cols = [r[1] for r in await cur.fetchall()]
        for col, ddl in (("is_manual", "INTEGER NOT NULL DEFAULT 0"),
                         ("pull_artwork_kind", "TEXT"),
                         ("pull_artwork_at", "TEXT"),
                         ("pulled_at", "TEXT")):
            if col not in vault_cols:
                await con.execute(
                    "ALTER TABLE player_card_vault ADD COLUMN"
                    f" {col} {ddl}")
                await con.commit()
        cur = await con.execute(
            "PRAGMA table_info(player_card_special_portraits)")
        if "origin" not in [r[1] for r in await cur.fetchall()]:
            await con.execute(
                "ALTER TABLE player_card_special_portraits"
                " ADD COLUMN origin TEXT")
            await con.commit()
        # Assigned artwork (Cayden, 2026-12-11) on the live
        # state and its history snapshot (plus the unused legacy
        # Vault table, for schema compatibility). Legacy rows stay
        # NULL -- read-time evidence
        # (exact special scene, or T0/T1/T2 with no bonus = normal)
        # classifies what it can and guesses nothing.
        for table in ("player_cards", "player_card_versions",
                      "player_card_vault"):
            cur = await con.execute(f"PRAGMA table_info({table})")
            cols = [row[1] for row in await cur.fetchall()]
            for col in ("artwork_kind", "artwork_scene"):
                if col not in cols:
                    await con.execute(
                        f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
                    await con.commit()
        # Gate-status board (Cayden 2026-12-02): first_verified_at never
        # moves on re-verify, so "new signups" measures from first signup.
        # Pre-existing rows backfill to their verified_at.
        cur = await con.execute("PRAGMA table_info(gate_profiles)")
        gate_cols = [r[1] for r in await cur.fetchall()]
        if "first_verified_at" not in gate_cols:
            await con.execute(
                "ALTER TABLE gate_profiles ADD COLUMN first_verified_at TEXT")
            await con.commit()
            await con.execute(
                "UPDATE gate_profiles SET first_verified_at = verified_at"
                " WHERE first_verified_at IS NULL")
            await con.commit()
        # Gate form v2 (Cayden 2026-12-03): where they heard about us,
        # age, and timezone. Old rows keep NULLs — /gate_status just
        # omits the fields it doesn't have.
        for col, ddl in (("heard_from", "TEXT"),
                         ("age", "INTEGER"),
                         ("timezone", "TEXT")):
            if col not in gate_cols:
                await con.execute(
                    f"ALTER TABLE gate_profiles ADD COLUMN {col} {ddl}")
                await con.commit()
        # Gate form v3 (Cayden 2027-01-01): the member's first name,
        # collected at profile setup. Existing rows default to '' —
        # the name only lands when a member (re-)runs the form.
        if "first_name" not in gate_cols:
            await con.execute(
                "ALTER TABLE gate_profiles ADD COLUMN first_name TEXT")
            await con.commit()
            await con.execute(
                "UPDATE gate_profiles SET first_name = ''"
                " WHERE first_name IS NULL")
            await con.commit()
        # Gate goes guild-scoped (Cayden, 2026-12-04 — the gate goes
        # live in GGA too). The old table keyed on discord_id alone, so
        # a member in both guilds could only hold one profile; the new
        # key is (guild_id, discord_id). SQLite can't ALTER a primary
        # key, so the table is rebuilt (copy-preserve, same pattern as
        # the tournaments/scorecards rebuilds above). Pre-existing rows
        # backfill to Alpenglow — every profile in the live DB came
        # from there; GGA profiles start empty.
        if "guild_id" not in gate_cols:
            await con.execute(
                """CREATE TABLE gate_profiles_new(
                  guild_id TEXT NOT NULL,
                  discord_id TEXT NOT NULL,
                  golf_username TEXT NOT NULL,
                  golf_user_id INTEGER NOT NULL,
                  pro_handicap REAL,
                  tours TEXT NOT NULL DEFAULT '[]',
                  first_name TEXT,
                  heard_from TEXT,
                  age INTEGER,
                  timezone TEXT,
                  verified_at TEXT NOT NULL,
                  first_verified_at TEXT,
                  PRIMARY KEY (guild_id, discord_id)
                )"""
            )
            await con.execute(
                """INSERT INTO gate_profiles_new
                  (guild_id, discord_id, golf_username, golf_user_id,
                   pro_handicap, tours, first_name, heard_from, age,
                   timezone, verified_at, first_verified_at)
                SELECT '1552784688576466994', discord_id, golf_username,
                   golf_user_id, pro_handicap, tours, first_name,
                   heard_from, age, timezone, verified_at,
                   first_verified_at
                FROM gate_profiles"""
            )
            await con.execute("DROP TABLE gate_profiles")
            await con.execute(
                "ALTER TABLE gate_profiles_new RENAME TO gate_profiles")
            await con.commit()
        # Witness co-submit (Cayden 2026-10-17): a solo card on a
        # witness-rule tee time waits at awaiting_witness = 1 until a
        # joined witness co-submits; witness_discord_id /
        # witness_submitted_at record who co-submitted and when (the
        # player's own submission time is submitted_at).
        if "awaiting_witness" not in card_cols:
            await con.execute(
                "ALTER TABLE scorecards ADD COLUMN awaiting_witness"
                " INTEGER NOT NULL DEFAULT 0")
            await con.commit()
        if "witness_discord_id" not in card_cols:
            await con.execute(
                "ALTER TABLE scorecards ADD COLUMN witness_discord_id TEXT")
            await con.commit()
        if "witness_submitted_at" not in card_cols:
            await con.execute(
                "ALTER TABLE scorecards ADD COLUMN witness_submitted_at TEXT")
            await con.commit()

        # hole_shots.putts — putt count on a green shot instead of one
        # point per putt (0 = not putt-counted; older rows default to 0).
        cur = await con.execute("PRAGMA table_info(hole_shots)")
        hs_cols = [r[1] for r in await cur.fetchall()]
        if "putts" not in hs_cols:
            await con.execute(
                "ALTER TABLE hole_shots ADD COLUMN putts INTEGER"
                " NOT NULL DEFAULT 0 CHECK(putts >= 0 AND putts <= 10)"
            )
            await con.commit()

        # tee_time_players.team_id / teams.partner_name (alt-shot team play):
        # which tournament team the rep is playing for; typed non-app
        # partner name when the partner isn't a registered player.
        cur = await con.execute("PRAGMA table_info(tee_time_players)")
        ttp_cols = [r[1] for r in await cur.fetchall()]
        if "team_id" not in ttp_cols:
            await con.execute(
                "ALTER TABLE tee_time_players ADD COLUMN team_id INTEGER")
            await con.commit()
        cur = await con.execute("PRAGMA table_info(teams)")
        team_cols = [r[1] for r in await cur.fetchall()]
        if "partner_name" not in team_cols:
            await con.execute(
                "ALTER TABLE teams ADD COLUMN partner_name TEXT")
            await con.commit()
        # join_requests.team_id: which team the requester reps (alt-shot).
        cur = await con.execute("PRAGMA table_info(join_requests)")
        jr_cols = [r[1] for r in await cur.fetchall()]
        if "team_id" not in jr_cols:
            await con.execute(
                "ALTER TABLE join_requests ADD COLUMN team_id INTEGER")
            await con.commit()

        # tee_times.round_number (defaults to 1 for existing tee times).
        cur = await con.execute("PRAGMA table_info(tee_times)")
        tt_cols = [r[1] for r in await cur.fetchall()]
        if "round_number" not in tt_cols:
            await con.execute(
                "ALTER TABLE tee_times ADD COLUMN round_number INTEGER"
                " NOT NULL DEFAULT 1"
            )
            await con.commit()

        # tee_times.started_at / archived_at (Start Round flow).
        # started_at: when any player pressed Start Round (NULL = not started).
        # archived_at: when all scorecards were submitted (NULL = active).
        if "started_at" not in tt_cols:
            await con.execute(
                "ALTER TABLE tee_times ADD COLUMN started_at TEXT")
            await con.commit()
        if "archived_at" not in tt_cols:
            await con.execute(
                "ALTER TABLE tee_times ADD COLUMN archived_at TEXT")
            await con.commit()
        # tee_times.witness_rule (Cayden 2026-10-17): 1 = the solo-round
        # witness requirement applies to this tee time. Existing tee
        # times default to 0 — grandfathered, the rule never applies to
        # them. create_tee_time sets 1 for every new tee time.
        if "witness_rule" not in tt_cols:
            await con.execute(
                "ALTER TABLE tee_times ADD COLUMN witness_rule INTEGER"
                " NOT NULL DEFAULT 0")
            await con.commit()

        # casual_tee_times.archived_at / completed_at / completed_by
        # (admin review flow; no Start Round for casual).
        cur = await con.execute("PRAGMA table_info(casual_tee_times)")
        ctt_cols = [r[1] for r in await cur.fetchall()]
        if "archived_at" not in ctt_cols:
            await con.execute(
                "ALTER TABLE casual_tee_times ADD COLUMN archived_at TEXT")
            await con.commit()
        if "completed_at" not in ctt_cols:
            await con.execute(
                "ALTER TABLE casual_tee_times ADD COLUMN completed_at TEXT")
            await con.commit()
        if "completed_by" not in ctt_cols:
            await con.execute(
                "ALTER TABLE casual_tee_times"
                " ADD COLUMN completed_by TEXT")
            await con.commit()

        # rounds.start_date / end_date. Existing rounds inherit their
        # tournament's overall window until crew tunes them.
        cur = await con.execute("PRAGMA table_info(rounds)")
        round_cols = [r[1] for r in await cur.fetchall()]
        for col in ("start_date", "end_date"):
            if col not in round_cols:
                await con.execute(
                    f"ALTER TABLE rounds ADD COLUMN {col} TEXT")
                await con.commit()
        # rounds.format (GGA Teams team scoring, Cayden 2026-12-01):
        # NULL = the round inherits the tournament's format.
        if "format" not in round_cols:
            await con.execute(
                "ALTER TABLE rounds ADD COLUMN format TEXT"
                " CHECK(format IN ('scramble','strokeplay'))"
            )
            await con.commit()
        await con.execute(
            "UPDATE rounds SET start_date = "
            " (SELECT start_date FROM tournaments t"
            "  WHERE t.id = rounds.tournament_id)"
            " WHERE start_date IS NULL"
        )
        await con.execute(
            "UPDATE rounds SET end_date = "
            " (SELECT end_date FROM tournaments t"
            "  WHERE t.id = rounds.tournament_id)"
            " WHERE end_date IS NULL"
        )
        await con.commit()

        # rounds.course / pars (per-round course selection, Cayden
        # 2026-10-28). Nullable: NULL means the round inherits the
        # tournament's course/pars, so existing rows need no backfill.
        for col in ("course", "pars"):
            if col not in round_cols:
                await con.execute(
                    f"ALTER TABLE rounds ADD COLUMN {col} TEXT")
                await con.commit()

        # seasons.start_date / end_date (nullable; older seasons have none).
        cur = await con.execute("PRAGMA table_info(seasons)")
        season_cols = [r[1] for r in await cur.fetchall()]
        for col in ("start_date", "end_date"):
            if col not in season_cols:
                await con.execute(
                    f"ALTER TABLE seasons ADD COLUMN {col} TEXT")
                await con.commit()
        if "league" not in season_cols:
            await con.execute(
                "ALTER TABLE seasons ADD COLUMN league TEXT NOT NULL"
                " DEFAULT 'protour'"
                " CHECK(league IN ('protour','ggaccessible','gga_teams'))"
            )
            await con.commit()

        # Every tournament gets at least round 1 (copies the tournament's
        # own tee/pin/wind and overall dates). The rounds table itself is
        # created by SCHEMA.
        cur = await con.execute(
            "SELECT id, tee_position, pin_position, wind_strength,"
            " start_date, end_date"
            " FROM tournaments t WHERE NOT EXISTS"
            " (SELECT 1 FROM rounds r WHERE r.tournament_id = t.id)"
        )
        for tid, tee, pin, wind, sdate, edate in await cur.fetchall():
            await con.execute(
                "INSERT INTO rounds (tournament_id, round_number,"
                " tee_position, pin_position, wind_strength,"
                " start_date, end_date)"
                " VALUES (?,?,?,?,?,?,?)",
                (tid, 1, tee or "middle", pin or "white",
                 wind or "moderate", sdate, edate),
            )
        await con.commit()

        cur = await con.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'tournaments'"
        )
        row = await cur.fetchone()
        table_sql = row[0] if row else ""
        if "'mixed'" not in table_sql:
            # Rebuild with the new CHECK constraint, preserving every row.
            # FK enforcement is off in this app (legacy SQLite behavior), so
            # child tables referencing tournaments(id) are unaffected.
            await con.execute(
                """CREATE TABLE tournaments_new(
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  guild_id TEXT NOT NULL,
                  name TEXT NOT NULL,
                  format TEXT NOT NULL CHECK(format IN ('stroke','match','best_ball','alt_shot','scramble','mixed')),
                  league TEXT NOT NULL CHECK(league IN ('protour','ggaccessible','gga_teams')),
                  team_scoring TEXT CHECK(team_scoring IN ('cumulative')),
                  holes INTEGER NOT NULL CHECK(holes IN (9,18)),
                  course TEXT NOT NULL,
                  pars TEXT,
                  description TEXT,
                  status TEXT NOT NULL DEFAULT 'registration_open'
                    CHECK(status IN ('registration_open','in_progress','completed')),
                  created_by TEXT NOT NULL,
                  created_at TEXT NOT NULL,
                  leaderboard_channel_id TEXT,
                  leaderboard_message_id TEXT,
                  start_date TEXT,
                  end_date TEXT,
                  tee_position TEXT NOT NULL DEFAULT 'middle'
                    CHECK(tee_position IN ('front','middle','back')),
                  pin_position TEXT NOT NULL DEFAULT 'white'
                    CHECK(pin_position IN ('black','white','red')),
                  wind_strength TEXT NOT NULL DEFAULT 'moderate'
                    CHECK(wind_strength IN ('low','moderate','severe')),
                  green_speed TEXT NOT NULL DEFAULT 'pro'
                    CHECK(green_speed IN ('veryfast','pro')),
                  purse INTEGER CHECK(purse IS NULL OR purse >= 0)
                )"""
            )
            await con.execute(
                """INSERT INTO tournaments_new
                  (id, guild_id, name, format, league, team_scoring, holes, course, pars, description,
                   status, created_by, created_at, leaderboard_channel_id,
                   leaderboard_message_id, start_date, end_date,
                   tee_position, pin_position, wind_strength, green_speed, purse)
                SELECT id, guild_id, name, format, league, team_scoring, holes, course, pars, description,
                   status, created_by, created_at, leaderboard_channel_id,
                   leaderboard_message_id, start_date, end_date,
                   tee_position, pin_position, wind_strength, green_speed, purse
                FROM tournaments"""
            )
            await con.execute("DROP TABLE tournaments")
            await con.execute("ALTER TABLE tournaments_new RENAME TO tournaments")
            await con.commit()

        # scorecards.status gains 'in_progress' (live hole-by-hole entry).
        # Rebuild with the new CHECK, preserving every row.
        cur = await con.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'scorecards'"
        )
        row = await cur.fetchone()
        card_sql = row[0] if row else ""
        if "'in_progress'" not in card_sql:
            await con.execute(
                """CREATE TABLE scorecards_new(
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  tournament_id INTEGER NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
                  round_number INTEGER NOT NULL DEFAULT 1 CHECK(round_number BETWEEN 1 AND 5),
                  player_discord_id TEXT,
                  team_id INTEGER REFERENCES teams(id) ON DELETE SET NULL,
                  tee_time_id INTEGER REFERENCES tee_times(id) ON DELETE SET NULL,
                  holes_json TEXT NOT NULL,
                  total INTEGER NOT NULL,
                  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','verified','in_progress')),
                  submitted_at TEXT NOT NULL,
                  verified_by TEXT,
                  submitted_by TEXT,
                  witness_name TEXT
                )"""
            )
            await con.execute(
                """INSERT INTO scorecards_new
                  (id, tournament_id, round_number, player_discord_id, team_id,
                   tee_time_id, holes_json, total, status, submitted_at,
                   verified_by, submitted_by, witness_name)
                SELECT id, tournament_id, round_number, player_discord_id, team_id,
                   tee_time_id, holes_json, total, status, submitted_at,
                   verified_by, submitted_by, witness_name
                FROM scorecards"""
            )
            await con.execute("DROP TABLE scorecards")
            await con.execute("ALTER TABLE scorecards_new RENAME TO scorecards")
            await con.commit()

        # Casual formats: scorecards gain casual_tee_time_id and tournament_id
        # becomes nullable (exactly one of the two is set — enforced by the
        # new CHECK). Rebuild with the new shape, preserving every row.
        cur = await con.execute("PRAGMA table_info(scorecards)")
        card_cols2 = [r[1] for r in await cur.fetchall()]
        if "casual_tee_time_id" not in card_cols2:
            await con.execute(
                """CREATE TABLE scorecards_new(
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  tournament_id INTEGER REFERENCES tournaments(id)
                    ON DELETE CASCADE,
                  casual_tee_time_id TEXT REFERENCES casual_tee_times(id)
                    ON DELETE CASCADE,
                  round_number INTEGER NOT NULL DEFAULT 1
                    CHECK(round_number BETWEEN 1 AND 5),
                  player_discord_id TEXT,
                  team_id INTEGER REFERENCES teams(id) ON DELETE SET NULL,
                  tee_time_id INTEGER REFERENCES tee_times(id)
                    ON DELETE SET NULL,
                  holes_json TEXT NOT NULL,
                  total INTEGER NOT NULL,
                  status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending','verified','in_progress')),
                  submitted_at TEXT NOT NULL,
                  verified_by TEXT,
                  submitted_by TEXT,
                  witness_name TEXT,
                  CHECK((tournament_id IS NULL)
                        != (casual_tee_time_id IS NULL))
                )"""
            )
            await con.execute(
                """INSERT INTO scorecards_new
                  (id, tournament_id, casual_tee_time_id, round_number,
                   player_discord_id, team_id, tee_time_id, holes_json, total,
                   status, submitted_at, verified_by, submitted_by,
                   witness_name)
                SELECT id, tournament_id, NULL, round_number,
                   player_discord_id, team_id, tee_time_id, holes_json, total,
                   status, submitted_at, verified_by, submitted_by,
                   witness_name
                FROM scorecards"""
            )
            await con.execute("DROP TABLE scorecards")
            await con.execute("ALTER TABLE scorecards_new RENAME TO scorecards")
            await con.commit()

        # Casual scorecards index: create (or ensure) once the column exists,
        # whether via the fresh schema or the rebuild above.
        await con.execute(
            "CREATE INDEX IF NOT EXISTS idx_scorecards_casual"
            " ON scorecards(casual_tee_time_id)")
        await con.commit()

        # wallet_ledger.type gains 'card_regen' (Cayden-only card
        # regeneration charge, Cayden 2026-12-10) and 'card_repull'
        # (player card re-pull charge, Cayden 2026-12-10). Rebuild
        # with the new CHECK, preserving every row — the live DB
        # predates the types, and SQLite can't ALTER a CHECK
        # constraint.
        cur = await con.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table'"
            " AND name = 'wallet_ledger'"
        )
        row = await cur.fetchone()
        wallet_sql = row[0] if row else ""
        if "'card_repull'" not in wallet_sql:
            await con.execute(
                """CREATE TABLE wallet_ledger_new(
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  player_discord_id TEXT NOT NULL,
                  amount INTEGER NOT NULL,
                  type TEXT NOT NULL CHECK(type IN ('starting_balance',
                    'purse_earning', 'bet_stake', 'bet_payout',
                    'adjustment', 'card_regen', 'card_repull')),
                  tournament_id INTEGER REFERENCES tournaments(id)
                    ON DELETE SET NULL,
                  round_id INTEGER,
                  description TEXT,
                  created_at TEXT NOT NULL
                )"""
            )
            await con.execute(
                """INSERT INTO wallet_ledger_new
                  (id, player_discord_id, amount, type, tournament_id,
                   round_id, description, created_at)
                SELECT id, player_discord_id, amount, type, tournament_id,
                   round_id, description, created_at
                FROM wallet_ledger"""
            )
            await con.execute("DROP TABLE wallet_ledger")
            await con.execute(
                "ALTER TABLE wallet_ledger_new RENAME TO wallet_ledger")
            await con.execute(
                "CREATE INDEX IF NOT EXISTS idx_wallet_player"
                " ON wallet_ledger(player_discord_id)")
            await con.execute(
                "CREATE INDEX IF NOT EXISTS idx_wallet_tournament"
                " ON wallet_ledger(tournament_id)")
            await con.commit()

        # card_regenerations gains an autoincrement id + cost_charged
        # (Cayden, 2026-12-10 13:15 MST: the once-per-season limit is
        # gone — first regen free, additional regens charged, no cap,
        # so one row per regen instead of one row per player+season).
        # Rebuild with the new shape, preserving every row — the live
        # DB predates it, and the old rows were all free regens, so
        # they migrate with cost_charged 0.
        cur = await con.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table'"
            " AND name = 'card_regenerations'"
        )
        row = await cur.fetchone()
        regen_sql = row[0] if row else ""
        if "'cost_charged'" not in regen_sql:
            await con.execute(
                """CREATE TABLE card_regenerations_new(
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  guild_id TEXT NOT NULL,
                  discord_id TEXT NOT NULL,
                  card_season TEXT NOT NULL,
                  cost_charged INTEGER NOT NULL DEFAULT 0,
                  regenerated_at TEXT NOT NULL
                )"""
            )
            await con.execute(
                """INSERT INTO card_regenerations_new
                  (guild_id, discord_id, card_season, cost_charged,
                   regenerated_at)
                SELECT guild_id, discord_id, card_season, 0,
                   regenerated_at
                FROM card_regenerations"""
            )
            await con.execute("DROP TABLE card_regenerations")
            await con.execute(
                "ALTER TABLE card_regenerations_new"
                " RENAME TO card_regenerations")
            await con.commit()

        # Casual formats on casual_tee_times: format + links to the existing
        # match-play / alt-shot engines.
        cur = await con.execute("PRAGMA table_info(casual_tee_times)")
        ctt_cols = [r[1] for r in await cur.fetchall()]
        if "format" not in ctt_cols:
            await con.execute(
                "ALTER TABLE casual_tee_times ADD COLUMN format TEXT"
                " NOT NULL DEFAULT 'stroke'")
            await con.commit()
        if "matchplay_tee_time_id" not in ctt_cols:
            await con.execute(
                "ALTER TABLE casual_tee_times"
                " ADD COLUMN matchplay_tee_time_id TEXT")
            await con.commit()
        if "altshot_tee_time_id" not in ctt_cols:
            await con.execute(
                "ALTER TABLE casual_tee_times ADD COLUMN altshot_tee_time_id TEXT")
            await con.commit()

        # Back-references so linked games stay out of the dedicated tabs'
        # lists (they live in the Casual tab instead).
        cur = await con.execute("PRAGMA table_info(matchplay_tee_times)")
        mp_cols = [r[1] for r in await cur.fetchall()]
        if "casual_tee_time_id" not in mp_cols:
            await con.execute(
                "ALTER TABLE matchplay_tee_times"
                " ADD COLUMN casual_tee_time_id TEXT")
            await con.commit()
        cur = await con.execute("PRAGMA table_info(altshot_tee_times)")
        as_cols = [r[1] for r in await cur.fetchall()]
        if "casual_tee_time_id" not in as_cols:
            await con.execute(
                "ALTER TABLE altshot_tee_times"
                " ADD COLUMN casual_tee_time_id TEXT")
            await con.commit()


        # Alt-shot fixed rosters: altshot_tee_times.team_size (NULL = flexible
        # 2-team tee times; 2/3/4 = fixed 1-team roster) and the
        # altshot_team_members roster table. Backfill roster rows for teams
        # created before the roster table existed (owner + text names).
        cur = await con.execute("PRAGMA table_info(altshot_tee_times)")
        alt_cols = [r[1] for r in await cur.fetchall()]
        if "team_size" not in alt_cols:
            await con.execute(
                "ALTER TABLE altshot_tee_times ADD COLUMN team_size INTEGER")
            await con.commit()
        await con.execute(
            """CREATE TABLE IF NOT EXISTS altshot_team_members(
              id TEXT PRIMARY KEY,
              team_id TEXT NOT NULL,
              discord_id TEXT,
              name TEXT NOT NULL DEFAULT '',
              position INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL)""")
        await con.execute(
            "CREATE INDEX IF NOT EXISTS idx_altshot_members_team"
            " ON altshot_team_members(team_id)")
        await con.commit()
        cur = await con.execute(
            "SELECT t.id, t.player1_discord_id, t.player2_name,"
            " t.player3_name, t.player4_name,"
            " COALESCE(p.display_name,"
            " '<@' || t.player1_discord_id || '>', '') AS pname"
            " FROM altshot_teams t LEFT JOIN players p"
            " ON p.discord_id = t.player1_discord_id"
            " WHERE NOT EXISTS (SELECT 1 FROM altshot_team_members m"
            " WHERE m.team_id = t.id)")
        import uuid as _uuid
        from datetime import datetime as _dt, timezone as _tz
        _now = _dt.now(_tz.utc).isoformat()
        for tid, did, p2, p3, p4, pname in await cur.fetchall():
            await con.execute(
                "INSERT INTO altshot_team_members (id, team_id, discord_id,"
                " name, position, created_at) VALUES (?,?,?,?,?,?)",
                (_uuid.uuid4().hex[:12], tid, did, pname, 1, _now))
            _pos = 2
            for _extra in (p2, p3, p4):
                if (_extra or "").strip():
                    await con.execute(
                        "INSERT INTO altshot_team_members (id, team_id,"
                        " discord_id, name, position, created_at)"
                        " VALUES (?,?,?,?,?,?)",
                        (_uuid.uuid4().hex[:12], tid, None,
                         _extra.strip(), _pos, _now))
                    _pos += 1
        await con.commit()

        # Alt-shot 2-team rework: altshot_teams gains an explicit team_number
        # (1/2, creation order within the tee time) and player1_discord_id
        # becomes nullable (the pre-created second team of a 2-team tee
        # time has no founder yet); the old
        # UNIQUE(tee_time_id, player1_discord_id) is dropped. Idempotent:
        # skipped once team_number exists.
        cur = await con.execute("PRAGMA table_info(altshot_teams)")
        _team_cols = [r[1] for r in await cur.fetchall()]
        if "team_number" not in _team_cols:
            await con.execute(
                """CREATE TABLE altshot_teams_new(
                  id TEXT PRIMARY KEY,
                  tee_time_id TEXT NOT NULL,
                  team_number INTEGER NOT NULL DEFAULT 1,
                  player1_discord_id TEXT,
                  team_name TEXT NOT NULL DEFAULT '',
                  player2_name TEXT NOT NULL DEFAULT '',
                  player3_name TEXT NOT NULL DEFAULT '',
                  player4_name TEXT NOT NULL DEFAULT '',
                  created_at TEXT NOT NULL)""")
            cur2 = await con.execute(
                "SELECT id, tee_time_id, player1_discord_id, team_name,"
                " player2_name, player3_name, player4_name, created_at"
                " FROM altshot_teams ORDER BY tee_time_id, created_at, id")
            _tnum = {}
            for (_tid, _ttid, _p1, _tname, _p2, _p3, _p4,
                    _created) in await cur2.fetchall():
                _tnum[_ttid] = _tnum.get(_ttid, 0) + 1
                await con.execute(
                    "INSERT INTO altshot_teams_new (id, tee_time_id,"
                    " team_number, player1_discord_id, team_name,"
                    " player2_name, player3_name, player4_name, created_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?)",
                    (_tid, _ttid, _tnum[_ttid], _p1, _tname, _p2, _p3,
                     _p4, _created))
            await con.execute("DROP TABLE altshot_teams")
            await con.execute(
                "ALTER TABLE altshot_teams_new RENAME TO altshot_teams")
            await con.execute(
                "CREATE INDEX IF NOT EXISTS idx_altshot_teams_tt"
                " ON altshot_teams(tee_time_id)")
            await con.commit()

        # matchplay_records v2: tallies are keyed by format ('single' /
        # 'bestball') only. If the old course+setup-keyed table exists,
        # drop it and recreate the new shape. Not yet deployed to
        # production, so no rows need preserving. Idempotent: a fresh
        # SCHEMA already has the new shape (no 'course' column -> skip).
        cur = await con.execute("PRAGMA table_info(matchplay_records)")
        _rec_cols = [r[1] for r in await cur.fetchall()]
        if _rec_cols and "course" in _rec_cols:
            await con.execute("DROP TABLE matchplay_records")
            await con.commit()
            await con.execute(
                """CREATE TABLE matchplay_records(
                  id TEXT PRIMARY KEY,
                  format TEXT NOT NULL,
                  discord_id TEXT NOT NULL,
                  player_name TEXT NOT NULL DEFAULT '',
                  wins INTEGER NOT NULL DEFAULT 0,
                  losses INTEGER NOT NULL DEFAULT 0,
                  ties INTEGER NOT NULL DEFAULT 0,
                  UNIQUE (format, discord_id))""")
            await con.commit()

        # Wallet (Cayden 2026-12-09): every player gets the one-time
        # 1,000-credit starting balance. The wallet_ledger table is
        # created by the SCHEMA executescript above, so pre-existing
        # databases backfill here; new players get it in upsert_player.
        # Single INSERT...SELECT, idempotent — the NOT EXISTS guard
        # means a re-run grants nothing twice.
        await con.execute(
            "INSERT INTO wallet_ledger (player_discord_id, amount, type,"
            " description, created_at)"
            " SELECT p.discord_id, ?, 'starting_balance',"
            " 'Welcome bonus — 1,000 starting credits', ?"
            " FROM players p WHERE NOT EXISTS (SELECT 1 FROM wallet_ledger w"
            " WHERE w.player_discord_id = p.discord_id"
            " AND w.type = 'starting_balance')",
            (WALLET_STARTING_BALANCE, utcnow_iso()),
        )
        await con.commit()


def _dicts(rows) -> list[dict]:
    return [dict(r) for r in rows]


async def _fetchall(db_path: str, sql: str, params: tuple = ()) -> list[dict]:
    async with _connect(db_path) as con:
        con.row_factory = aiosqlite.Row
        async with con.execute(sql, params) as cur:
            return _dicts(await cur.fetchall())


async def _fetchone(db_path: str, sql: str, params: tuple = ()) -> dict | None:
    async with _connect(db_path) as con:
        con.row_factory = aiosqlite.Row
        async with con.execute(sql, params) as cur:
            row = await cur.fetchone()
            return dict(row) if row is not None else None


async def _execute(db_path: str, sql: str, params: tuple = ()) -> tuple[int, int]:
    """Returns (lastrowid, rowcount)."""
    async with _connect(db_path) as con:
        cur = await con.execute(sql, params)
        await con.commit()
        return cur.lastrowid, cur.rowcount


# ---------------------------------------------------------------- tournaments
async def create_tournament(db_path, guild_id, name, format, holes, course,
                            pars, description, created_by,
                            start_date=None, end_date=None,
                            tee_position="middle", pin_position="white",
                            wind_strength="moderate",
                            green_speed="pro", league="protour",
                            team_scoring=None, rounds=None,
                            purse=None) -> int:
    """Create a tournament plus its rounds.

    ``rounds`` is an optional list of dicts with tee_position/pin_position/
    wind_strength/start_date/end_date keys (round numbers implied by order,
    1-based). When omitted, a single round copies the tournament-level
    settings. Round dates left blank default to an even split of the
    tournament's overall date range. A round dict may also carry
    course/pars (per-round course selection); a round without them stores
    the tournament's course/pars explicitly. A round dict may also carry
    format ('scramble'/'strokeplay') — only 'mixed' tournaments use it;
    a round without one inherits the tournament's format.

    ``league`` is validated (unknown values raise ValueError); the API
    and the bot require the caller to pass it explicitly, while direct
    db callers (tests, backfills) fall back to 'protour'. ``team_scoring``
    is validated the same way (None = no team-scoring choice).
    """
    league = validate_league(league)
    scoring = validate_team_scoring(team_scoring)
    if purse is not None and (not isinstance(purse, int) or purse < 0):
        raise ValueError("purse must be a non-negative integer of credits")
    lastrowid, _ = await _execute(
        db_path,
        "INSERT INTO tournaments (guild_id, name, format, league, team_scoring, holes, course, pars,"
        " description, status, created_by, created_at, start_date, end_date,"
        " tee_position, pin_position, wind_strength, green_speed, purse)"
        " VALUES (?,?,?,?,?,?,?,?,?,'registration_open', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (guild_id, name, format, league, scoring, holes, course, pars, description,
         created_by, utcnow_iso(), start_date, end_date,
         tee_position, pin_position, wind_strength, green_speed, purse),
    )
    if not rounds:
        rounds = [{"tee_position": tee_position,
                   "pin_position": pin_position,
                   "wind_strength": wind_strength}]
    default_dates = _split_date_range(start_date, end_date, len(rounds))
    for i, r in enumerate(rounds, start=1):
        dflt_start, dflt_end = default_dates[i - 1]
        await create_round(
            db_path, lastrowid, i,
            r.get("tee_position") or "middle",
            r.get("pin_position") or "white",
            r.get("wind_strength") or "moderate",
            start_date=r.get("start_date") or dflt_start,
            end_date=r.get("end_date") or dflt_end,
            course=r.get("course") or course,
            pars=r.get("pars") or pars,
            format=r.get("format"),
        )
    await sync_automatic_registrations(db_path, tournament_id=lastrowid)
    await sync_placeholder_entries(db_path, tournament_id=lastrowid)
    return lastrowid


def _split_date_range(start_s: str | None, end_s: str | None,
                      n: int) -> list[tuple[str | None, str | None]]:
    """Evenly split a YYYY-MM-DD range into n (start, end) date slices.

    Used as the default per-round window: round 1 gets the first slice,
    round n the last. With unparseable/missing dates every slice is None.
    """
    try:
        from datetime import date
        start = date.fromisoformat(start_s) if start_s else None
        end = date.fromisoformat(end_s) if end_s else None
        if start is None or end is None or n < 1:
            raise ValueError
    except (ValueError, TypeError):
        return [(None, None)] * max(n, 1)
    total_days = (end - start).days + 1
    out = []
    for i in range(n):
        s = start + timedelta(days=(total_days * i) // n)
        e = start + timedelta(days=(total_days * (i + 1)) // n) - timedelta(days=1)
        if e < s:
            e = s
        out.append((s.isoformat(), e.isoformat()))
    return out


async def create_round(db_path, tournament_id: int, round_number: int,
                       tee_position: str = "middle",
                       pin_position: str = "white",
                       wind_strength: str = "moderate",
                       start_date: str | None = None,
                       end_date: str | None = None,
                       course: str | None = None,
                       pars: str | None = None,
                       format: str | None = None) -> int:
    """Insert (or overwrite) one round row.

    course/pars default to None = the round inherits the tournament's
    course/pars wherever an effective value is needed. format defaults
    to None = the round inherits the tournament's format (only 'mixed'
    tournaments carry explicit per-round formats).
    """
    fmt = validate_round_format(format)
    lastrowid, _ = await _execute(
        db_path,
        "INSERT INTO rounds (tournament_id, round_number,"
        " tee_position, pin_position, wind_strength, start_date, end_date,"
        " course, pars, format)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)"
        " ON CONFLICT(tournament_id, round_number) DO UPDATE SET"
        " tee_position = excluded.tee_position,"
        " pin_position = excluded.pin_position,"
        " wind_strength = excluded.wind_strength,"
        " start_date = excluded.start_date,"
        " end_date = excluded.end_date,"
        " course = excluded.course,"
        " pars = excluded.pars,"
        " format = excluded.format",
        (tournament_id, round_number, tee_position, pin_position,
         wind_strength, start_date, end_date, course, pars, fmt),
    )
    return lastrowid


async def list_rounds(db_path, tournament_id: int) -> list[dict]:
    """Rounds for a tournament, ordered by round_number (never empty)."""
    rows = await _fetchall(
        db_path,
        "SELECT * FROM rounds WHERE tournament_id = ? ORDER BY round_number",
        (tournament_id,),
    )
    if rows:
        return rows
    # Defensive: tournaments predating the rounds table.
    t = await get_tournament(db_path, tournament_id)
    if t is None:
        return []
    await create_round(db_path, tournament_id, 1,
                       t.get("tee_position") or "middle",
                       t.get("pin_position") or "white",
                       t.get("wind_strength") or "moderate",
                       start_date=t.get("start_date"),
                       end_date=t.get("end_date"))
    return await _fetchall(
        db_path,
        "SELECT * FROM rounds WHERE tournament_id = ? ORDER BY round_number",
        (tournament_id,),
    )


async def get_round(db_path, tournament_id: int,
                    round_number: int) -> dict | None:
    return await _fetchone(
        db_path,
        "SELECT * FROM rounds WHERE tournament_id = ? AND round_number = ?",
        (tournament_id, round_number),
    )


async def update_round(db_path, tournament_id: int, round_number: int,
                       tee_position: str | None = None,
                       pin_position: str | None = None,
                       wind_strength: str | None = None,
                       start_date: str | None = None,
                       end_date: str | None = None,
                       course: str | None = None,
                       pars: str | None = None,
                       format: str | None = None) -> dict | None:
    """Patch a round's settings/dates/course/format; returns the updated
    round (or None). A None argument leaves the stored value untouched.
    format ('scramble'/'strokeplay') is only meaningful on 'mixed'
    tournaments — the API and the bot enforce that; here it is just
    validated and stored."""
    rnd = await get_round(db_path, tournament_id, round_number)
    if rnd is None:
        return None
    fmt = validate_round_format(format)
    await _execute(
        db_path,
        "UPDATE rounds SET tee_position = ?, pin_position = ?,"
        " wind_strength = ?, start_date = ?, end_date = ?,"
        " course = ?, pars = ?, format = ?"
        " WHERE tournament_id = ? AND round_number = ?",
        (tee_position or rnd["tee_position"],
         pin_position or rnd["pin_position"],
         wind_strength or rnd["wind_strength"],
         start_date or rnd["start_date"],
         end_date or rnd["end_date"],
         course if course is not None else rnd.get("course"),
         pars if pars is not None else rnd.get("pars"),
         fmt if fmt is not None else rnd.get("format"),
         tournament_id, round_number),
    )
    return await get_round(db_path, tournament_id, round_number)


async def get_tournament(db_path, tournament_id) -> dict | None:
    return await _fetchone(db_path, "SELECT * FROM tournaments WHERE id = ?",
                           (tournament_id,))


# ------------------------------------------------------------------- boards
async def get_board(db_path, guild_id, kind) -> dict | None:
    """Recorded location of a persistent board message ('register'/'teesheet')."""
    return await _fetchone(
        db_path, "SELECT * FROM boards WHERE guild_id = ? AND kind = ?",
        (guild_id, kind),
    )


async def set_board(db_path, guild_id, kind, channel_id, message_id) -> None:
    await _execute(
        db_path,
        "INSERT INTO boards (guild_id, kind, channel_id, message_id)"
        " VALUES (?,?,?,?)"
        " ON CONFLICT(guild_id, kind) DO UPDATE SET"
        " channel_id = excluded.channel_id, message_id = excluded.message_id",
        (guild_id, kind, str(channel_id), str(message_id)),
    )


async def list_tournaments(db_path, guild_id, statuses=None, search=None,
                           league=None) -> list[dict]:
    sql = "SELECT * FROM tournaments WHERE guild_id = ?"
    params: list = [guild_id]
    if league is not None:
        sql += " AND league = ?"
        params.append(validate_league(league))
    if statuses:
        sql += " AND status IN (%s)" % ",".join("?" for _ in statuses)
        params.extend(statuses)
    if search:
        sql += " AND name LIKE ?"
        params.append(f"%{search}%")
    # Open tournaments first, then live ones, then completed; within each
    # group the soonest-starting (dated) tournaments come first. This keeps
    # the registration list view useful when 2+ events run side by side.
    sql += (" ORDER BY CASE status WHEN 'registration_open' THEN 0"
            " WHEN 'in_progress' THEN 1 ELSE 2 END,"
            " start_date IS NULL, start_date ASC, id DESC")
    return await _fetchall(db_path, sql, tuple(params))


async def set_tournament_status(db_path, tournament_id, status) -> None:
    await _execute(db_path, "UPDATE tournaments SET status = ? WHERE id = ?",
                   (status, tournament_id))


async def set_leaderboard_message(db_path, tournament_id, channel_id, message_id) -> None:
    await _execute(
        db_path,
        "UPDATE tournaments SET leaderboard_channel_id = ?,"
        " leaderboard_message_id = ? WHERE id = ?",
        (str(channel_id), str(message_id), tournament_id),
    )


async def list_tournaments_by_status(db_path, statuses) -> list[dict]:
    """All guilds — used to re-attach persistent views after a restart."""
    sql = "SELECT * FROM tournaments WHERE status IN (%s) ORDER BY id DESC" % ",".join(
        "?" for _ in statuses
    )
    return await _fetchall(db_path, sql, tuple(statuses))


# ------------------------------------------------------------------- players
async def upsert_player(db_path, discord_id, display_name) -> None:
    await _execute(
        db_path,
        "INSERT INTO players (discord_id, display_name) VALUES (?, ?)"
        " ON CONFLICT(discord_id) DO UPDATE SET display_name = excluded.display_name",
        (discord_id, display_name),
    )
    # Wallet (Cayden 2026-12-09): a new player gets the one-time
    # 1,000-credit starting balance at creation/verification; the grant
    # is idempotent, so re-upserts (every login) are a no-op.
    await ensure_starting_balance(db_path, discord_id)


async def get_player(db_path, discord_id) -> dict | None:
    return await _fetchone(db_path, "SELECT * FROM players WHERE discord_id = ?",
                           (discord_id,))


def display_name_of(player_row: dict | None, discord_id: str) -> str:
    if player_row and player_row.get("display_name"):
        name = player_row["display_name"]
    else:
        return f"<@{discord_id}>"
    handle = (player_row.get("golfplus_handle") or "").strip()
    if handle:
        name = f"{name} (Golf+: {handle})"
    return name


async def set_golfplus_handle(db_path, discord_id: str, handle: str | None) -> None:
    """Link (or, with None, unlink) a player's Golf+ username.

    This is the one handle-setting path used by the app profile,
    in-app verification, Discord gate/onboarding, and /link_golfplus,
    so the GGA Teams placeholder claim lives here rather than in each
    caller. A missing player row claims nothing.
    """
    _, rowcount = await _execute(
        db_path,
        "UPDATE players SET golfplus_handle = ? WHERE discord_id = ?",
        (handle, discord_id),
    )
    if rowcount:
        if (handle or "").strip():
            await ensure_team_placeholder_identities(db_path)
            await auto_claim_league_placeholders(db_path, discord_id=discord_id)
            await claim_placeholders(db_path, discord_id, handle)
        await sync_automatic_registrations(db_path, discord_id=discord_id)


async def sync_automatic_registrations(db_path, discord_id=None,
                                       tournament_id=None, today=None) -> dict:
    """Sync internal registrations to Cayden's automatic leagues.

    Historical tournaments (completed, or end date fully passed in
    Pacific time) are never touched. For every
    current/future event: GGAccessible gets every app player with a
    Golf+ name; ProTour gets players with durable gate placement
    (handicap 5 or better at verification, never lost later); GGA
    Teams gets only real roster members. Ineligible registrations in
    the requested scope are removed, but scorecards and tee times are
    never deleted. Optional discord_id/tournament_id narrow the work
    for signup and tournament creation/edit paths.
    """
    added = removed = 0
    async with _connect(db_path) as con:
        con.row_factory = aiosqlite.Row
        await con.execute(
            "CREATE TABLE IF NOT EXISTS protour_eligibility("
            " guild_id TEXT NOT NULL, discord_id TEXT NOT NULL,"
            " granted_at TEXT NOT NULL,"
            " PRIMARY KEY (guild_id, discord_id))")
        await con.execute("BEGIN IMMEDIATE")
        try:
            # Backfill placements already on file before this table
            # existed. JSON tours are written by us, so the quoted
            # value check is exact enough; handicap is authoritative
            # too in case an old tours list is incomplete.
            await con.execute(
                "INSERT OR IGNORE INTO protour_eligibility"
                " (guild_id, discord_id, granted_at)"
                " SELECT guild_id, discord_id, verified_at"
                " FROM gate_profiles"
                " WHERE pro_handicap <= 5 OR tours LIKE '%\"protour\"%'")
            sql = "SELECT * FROM tournaments"
            params = []
            if tournament_id is not None:
                sql += " WHERE id = ?"; params.append(tournament_id)
            cur = await con.execute(sql, tuple(params))
            tournaments = [t for t in
                           (dict(r) for r in await cur.fetchall())
                           if not tournament_is_historical(t, today=today)]
            sql = "SELECT * FROM players"; params = []
            if discord_id is not None:
                sql += " WHERE discord_id = ?"; params.append(str(discord_id))
            cur = await con.execute(sql, tuple(params))
            players = [dict(r) for r in await cur.fetchall()]
            player_ids = {p["discord_id"] for p in players}
            for tour in tournaments:
                if tour["league"] == "gga_teams":
                    cur = await con.execute(
                        "SELECT DISTINCT tm.player_discord_id AS discord_id"
                        " FROM team_members tm"
                        " JOIN teams t ON t.id = tm.team_id"
                        " WHERE t.tournament_id = ?", (tour["id"],))
                    eligible = {r["discord_id"] for r in await cur.fetchall()}
                    # Admins may roster an app player without a handle;
                    # a member row for a missing player is not invented
                    # into a registration.
                    eligible &= player_ids
                elif tour["league"] == "protour":
                    cur = await con.execute(
                        "SELECT discord_id FROM protour_eligibility"
                        " WHERE guild_id = ?", (tour["guild_id"],))
                    placed = {r["discord_id"] for r in await cur.fetchall()}
                    eligible = {
                        p["discord_id"] for p in players
                        if p["discord_id"] in placed
                        and (p.get("golfplus_handle") or "").strip()}
                else:  # ggaccessible
                    eligible = {
                        p["discord_id"] for p in players
                        if (p.get("golfplus_handle") or "").strip()}
                cur = await con.execute(
                    "SELECT player_discord_id FROM registrations"
                    " WHERE tournament_id = ?", (tour["id"],))
                existing = {r["player_discord_id"]
                            for r in await cur.fetchall()}
                scoped_existing = (existing & player_ids
                                   if discord_id is not None else existing)
                for player_id in sorted(eligible - existing):
                    await con.execute(
                        "INSERT OR IGNORE INTO registrations"
                        " (tournament_id, player_discord_id, registered_at)"
                        " VALUES (?,?,?)",
                        (tour["id"], player_id, utcnow_iso()))
                    added += 1
                for player_id in sorted(scoped_existing - eligible):
                    await con.execute(
                        "DELETE FROM registrations"
                        " WHERE tournament_id = ?"
                        " AND player_discord_id = ?",
                        (tour["id"], player_id))
                    removed += 1
            await con.commit()
        except Exception:
            await con.rollback()
            raise
    return {"added": added, "removed": removed,
            "tournaments": len(tournaments)}


# ------------------------------------------------------------ gate profiles
async def save_gate_profile(db_path, guild_id, discord_id: str,
                            golf_username: str,
                            golf_user_id: int, pro_handicap: float | None,
                            tours, heard_from=None, age=None,
                            timezone=None, first_name=None) -> None:
    """Insert or replace a verified gate profile (new-member gate).

    Keyed on (guild_id, discord_id) — a member verified in both guilds
    holds one profile per guild, and re-verifying in one never touches
    the other. guild_id is required (no default): a forgotten guild
    must fail loudly, not silently land in Alpenglow.

    Re-verifying updates the row (username, handicap, tours, and the
    form answers) and refreshes verified_at. first_verified_at is set
    on first insert only — it never moves, so the gate-status board's
    "new signups" window measures from when a member first signed up,
    not their latest re-verify.
    Roles are never removed by re-verifying — a member keeps
    every role once acquired (Cayden, 2026-12-02).
    """
    now = utcnow_iso()
    await _execute(
        db_path,
        "INSERT INTO gate_profiles"
        " (guild_id, discord_id, golf_username, golf_user_id, pro_handicap,"
        " tours, first_name, heard_from, age, timezone, verified_at,"
        " first_verified_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(guild_id, discord_id) DO UPDATE SET"
        " golf_username = excluded.golf_username,"
        " golf_user_id = excluded.golf_user_id,"
        " pro_handicap = excluded.pro_handicap,"
        " tours = excluded.tours, first_name = excluded.first_name,"
        " heard_from = excluded.heard_from,"
        " age = excluded.age, timezone = excluded.timezone,"
        " verified_at = excluded.verified_at",
        (str(guild_id), discord_id, golf_username, golf_user_id,
         pro_handicap, json.dumps(list(tours)), first_name, heard_from,
         age, timezone, now, now),
    )
    if "protour" in list(tours) or (pro_handicap is not None
                                    and pro_handicap <= 5):
        await _execute(
            db_path,
            "CREATE TABLE IF NOT EXISTS protour_eligibility("
            " guild_id TEXT NOT NULL, discord_id TEXT NOT NULL,"
            " granted_at TEXT NOT NULL,"
            " PRIMARY KEY (guild_id, discord_id))")
        await _execute(
            db_path,
            "INSERT OR IGNORE INTO protour_eligibility"
            " (guild_id, discord_id, granted_at) VALUES (?,?,?)",
            (str(guild_id), discord_id, now))
    if await get_player(db_path, discord_id) is not None:
        await sync_automatic_registrations(db_path, discord_id=discord_id)


async def get_gate_profile(db_path, guild_id, discord_id: str) -> dict | None:
    row = await _fetchone(
        db_path,
        "SELECT * FROM gate_profiles WHERE guild_id = ? AND discord_id = ?",
        (str(guild_id), discord_id),
    )
    if row is not None:
        row["tours"] = _json_str_list(row.get("tours"))
    return row


async def get_gate_profile_by_golfplus_username(db_path, guild_id,
                                                golf_username: str
                                                ) -> dict | None:
    """Gate profile for a Golf+ username in a guild (case-insensitive),
    or None. Used by in-app username minting (Cayden, 2026-12-09): one
    Golf+ username belongs to one Discord account."""
    row = await _fetchone(
        db_path,
        "SELECT * FROM gate_profiles WHERE guild_id = ?"
        " AND LOWER(golf_username) = LOWER(?)",
        (str(guild_id), (golf_username or "").strip()),
    )
    if row is not None:
        row["tours"] = _json_str_list(row.get("tours"))
    return row


async def list_gate_profiles(db_path, guild_id) -> list[dict]:
    """Verified profiles for one guild only — a GGA board never lists
    Alpenglow verifiers, and vice versa."""
    rows = await _fetchall(
        db_path,
        "SELECT * FROM gate_profiles WHERE guild_id = ?"
        " ORDER BY verified_at ASC",
        (str(guild_id),),
    )
    for row in rows:
        row["tours"] = _json_str_list(row.get("tours"))
    return rows


async def get_gate_board(db_path, guild_id) -> dict | None:
    """Recorded location of the live gate-status board message."""
    return await _fetchone(
        db_path, "SELECT * FROM gate_board WHERE guild_id = ?",
        (str(guild_id),),
    )


async def set_gate_board(db_path, guild_id, channel_id, message_id) -> None:
    await _execute(
        db_path,
        "INSERT INTO gate_board (guild_id, channel_id, message_id)"
        " VALUES (?,?,?)"
        " ON CONFLICT(guild_id) DO UPDATE SET"
        " channel_id = excluded.channel_id, message_id = excluded.message_id",
        (str(guild_id), str(channel_id), str(message_id)),
    )


async def clear_gate_board(db_path, guild_id) -> None:
    await _execute(
        db_path, "DELETE FROM gate_board WHERE guild_id = ?",
        (str(guild_id),),
    )


# ------------------------------------------------------------ invite tracking
# GGA invite tracking (Cayden, 2026-12-14). See the SCHEMA comment: clean
# start, one attribution row per member ever, credit counts only once the
# member verifies through the gate. The Discord-side logic (diffing
# invites, the live board, commands) lives in src/cogs/invites.py.
async def get_invite_cache(db_path, guild_id) -> dict:
    """Last invite snapshot for a guild, keyed by invite code."""
    rows = await _fetchall(
        db_path, "SELECT * FROM invite_cache WHERE guild_id = ?",
        (str(guild_id),))
    return {r["code"]: r for r in rows}


async def replace_invite_cache(db_path, guild_id, invites) -> None:
    """Replace a guild's invite snapshot with `invites` (dicts with
    code / inviter_id / inviter_name / uses / max_uses) in one
    transaction. Used for the startup baseline and after every join —
    the fetched list becomes the new truth, deleted rows included."""
    now = utcnow_iso()
    async with _connect(db_path) as con:
        await con.execute("DELETE FROM invite_cache WHERE guild_id = ?",
                          (str(guild_id),))
        for inv in invites:
            await con.execute(
                "INSERT OR REPLACE INTO invite_cache"
                " (guild_id, code, inviter_id, inviter_name, uses,"
                " max_uses, deleted_at, updated_at)"
                " VALUES (?,?,?,?,?,?,NULL,?)",
                (str(guild_id), inv["code"],
                 str(inv["inviter_id"]) if inv.get("inviter_id") else None,
                 inv.get("inviter_name"), int(inv.get("uses") or 0),
                 int(inv.get("max_uses") or 0), now))
        await con.commit()


async def upsert_invite_cache(db_path, guild_id, invite) -> None:
    """Record one newly created invite (or refresh a known one)."""
    await _execute(
        db_path,
        "INSERT INTO invite_cache"
        " (guild_id, code, inviter_id, inviter_name, uses, max_uses,"
        " deleted_at, updated_at) VALUES (?,?,?,?,?,?,NULL,?)"
        " ON CONFLICT(guild_id, code) DO UPDATE SET"
        " inviter_id = excluded.inviter_id,"
        " inviter_name = excluded.inviter_name,"
        " uses = excluded.uses, max_uses = excluded.max_uses,"
        " deleted_at = NULL, updated_at = excluded.updated_at",
        (str(guild_id), invite["code"],
         str(invite["inviter_id"]) if invite.get("inviter_id") else None,
         invite.get("inviter_name"), int(invite.get("uses") or 0),
         int(invite.get("max_uses") or 0), utcnow_iso()))


async def mark_invite_deleted(db_path, guild_id, code) -> None:
    """Mark a cached invite deleted WITHOUT dropping the row.

    A single-use invite's delete event can arrive before the member-join
    event it caused; keeping the row (with deleted_at set) lets the join
    diff still see it as the invite that disappeared. The next snapshot
    replace clears it for good.
    """
    await _execute(
        db_path,
        "UPDATE invite_cache SET deleted_at = ?, updated_at = ?"
        " WHERE guild_id = ? AND code = ?",
        (utcnow_iso(), utcnow_iso(), str(guild_id), code))


async def get_invite_attribution(db_path, guild_id, member_id) -> dict | None:
    return await _fetchone(
        db_path,
        "SELECT * FROM invite_attributions"
        " WHERE guild_id = ? AND member_id = ?",
        (str(guild_id), str(member_id)))


async def record_invite_join(db_path, guild_id, member_id, inviter_id=None,
                             inviter_name=None, invite_code=None) -> bool:
    """Record a member's first tracked join. Returns False (and changes
    nothing) when a row already exists — leave/rejoin counts once, an
    unknown first join stays unknown, and an admin removal sticks until
    an admin sets a credit again."""
    now = utcnow_iso()
    _, rowcount = await _execute(
        db_path,
        "INSERT OR IGNORE INTO invite_attributions"
        " (guild_id, member_id, inviter_id, inviter_name, invite_code,"
        " source, joined_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
        (str(guild_id), str(member_id),
         str(inviter_id) if inviter_id else None,
         inviter_name if inviter_id else None,
         invite_code if inviter_id else None,
         "join" if inviter_id else "unknown", now, now))
    return rowcount > 0


async def set_invite_credit(db_path, guild_id, member_id, inviter_id,
                            inviter_name=None) -> None:
    """Admin correction: credit `inviter_id` for `member_id`, creating
    the row when the join was never tracked (joined before tracking, or
    while the bot was down)."""
    now = utcnow_iso()
    await _execute(
        db_path,
        "INSERT INTO invite_attributions"
        " (guild_id, member_id, inviter_id, inviter_name, invite_code,"
        " source, joined_at, updated_at) VALUES (?,?,?,?,NULL,'admin',?,?)"
        " ON CONFLICT(guild_id, member_id) DO UPDATE SET"
        " inviter_id = excluded.inviter_id,"
        " inviter_name = excluded.inviter_name,"
        " invite_code = NULL, source = 'admin',"
        " updated_at = excluded.updated_at",
        (str(guild_id), str(member_id), str(inviter_id), inviter_name,
         now, now))


async def remove_invite_credit(db_path, guild_id, member_id) -> None:
    """Admin correction: nobody gets credit for `member_id`. The row is
    kept with source 'admin_removed' so a later rejoin never silently
    re-credits anyone."""
    now = utcnow_iso()
    await _execute(
        db_path,
        "INSERT INTO invite_attributions"
        " (guild_id, member_id, inviter_id, inviter_name, invite_code,"
        " source, joined_at, updated_at)"
        " VALUES (?,?,NULL,NULL,NULL,'admin_removed',?,?)"
        " ON CONFLICT(guild_id, member_id) DO UPDATE SET"
        " inviter_id = NULL, inviter_name = NULL, invite_code = NULL,"
        " source = 'admin_removed', updated_at = excluded.updated_at",
        (str(guild_id), str(member_id), now, now))


async def invite_leaderboard(db_path, guild_id) -> list[dict]:
    """Inviters leaderboard for a guild: verified + pending counts.

    A verified credit counts ONLY once the invited member has a
    gate_profiles row in the same guild — never verify, no credit, and
    verification makes an existing attribution count with no extra
    bookkeeping. An attribution whose member has no gate profile yet is
    pending: it shows on the board with its own count (Cayden,
    2026-12-19) but earns no verified credit until they verify.
    Display name prefers the inviter's own gate Golf+ username, else
    the name stored at attribution time. Verified desc, then pending
    desc, then name, then id — ties are deterministic.
    """
    return await _fetchall(
        db_path,
        "SELECT a.inviter_id AS inviter_id,"
        " COALESCE(gp.golf_username, MAX(a.inviter_name), a.inviter_id)"
        "   AS display_name,"
        " COUNT(invited.discord_id) AS verified_count,"
        " COUNT(*) - COUNT(invited.discord_id) AS pending_count"
        " FROM invite_attributions a"
        " LEFT JOIN gate_profiles invited"
        "   ON invited.guild_id = a.guild_id"
        "  AND invited.discord_id = a.member_id"
        " LEFT JOIN gate_profiles gp"
        "   ON gp.guild_id = a.guild_id AND gp.discord_id = a.inviter_id"
        " WHERE a.guild_id = ? AND a.inviter_id IS NOT NULL"
        " GROUP BY a.inviter_id, gp.golf_username"
        " ORDER BY verified_count DESC, pending_count DESC,"
        " LOWER(display_name) ASC, a.inviter_id ASC",
        (str(guild_id),))


async def list_pending_invites(db_path, guild_id) -> list[dict]:
    """The individual members behind the leaderboard's pending count.

    Pending means exactly what invite_leaderboard counts as pending:
    an attribution with a known inviter whose member has NO
    gate_profiles row in the same guild — they were invited but have
    not verified through the gate yet. Inviterless attributions
    (unknown joins, admin removals) never appear. Newest join first;
    member_id breaks same-timestamp ties deterministically.
    """
    return await _fetchall(
        db_path,
        "SELECT a.member_id AS member_id,"
        " a.inviter_id AS inviter_id,"
        " a.inviter_name AS inviter_name,"
        " a.joined_at AS joined_at"
        " FROM invite_attributions a"
        " LEFT JOIN gate_profiles invited"
        "   ON invited.guild_id = a.guild_id"
        "  AND invited.discord_id = a.member_id"
        " WHERE a.guild_id = ? AND a.inviter_id IS NOT NULL"
        "  AND invited.discord_id IS NULL"
        " ORDER BY a.joined_at DESC, a.member_id ASC",
        (str(guild_id),))


async def get_invite_board(db_path, guild_id) -> dict | None:
    return await _fetchone(
        db_path, "SELECT * FROM invite_board WHERE guild_id = ?",
        (str(guild_id),))


async def set_invite_board(db_path, guild_id, channel_id, message_id) -> None:
    await _execute(
        db_path,
        "INSERT INTO invite_board (guild_id, channel_id, message_id)"
        " VALUES (?,?,?)"
        " ON CONFLICT(guild_id) DO UPDATE SET"
        " channel_id = excluded.channel_id, message_id = excluded.message_id",
        (str(guild_id), str(channel_id), str(message_id)))


async def clear_invite_board(db_path, guild_id) -> None:
    await _execute(
        db_path, "DELETE FROM invite_board WHERE guild_id = ?",
        (str(guild_id),))


async def get_invite_tracking_status(db_path, guild_id) -> dict | None:
    return await _fetchone(
        db_path,
        "SELECT * FROM invite_tracking_status WHERE guild_id = ?",
        (str(guild_id),))


async def set_invite_tracking_status(db_path, guild_id, status,
                                     detail="") -> None:
    await _execute(
        db_path,
        "INSERT INTO invite_tracking_status"
        " (guild_id, status, detail, updated_at) VALUES (?,?,?,?)"
        " ON CONFLICT(guild_id) DO UPDATE SET"
        " status = excluded.status, detail = excluded.detail,"
        " updated_at = excluded.updated_at",
        (str(guild_id), status, detail or "", utcnow_iso()))


# ------------------------------------------------------------ trading cards
# GGA trading cards (Cayden, 2026-12-09): minted once per player per
# card-season, serials sequential in mint order, rarity from tournament
# wins / finishes. Minting is idempotent — minting twice returns the
# same card, never a duplicate — and rarity can be refreshed in place
# (same serial) when a player's results improve.
def _artwork_fields(kind, scene) -> dict:
    """Normalized assigned-artwork fields.

    An unknown kind is None/None; a scene that does not belong to
    its kind is dropped rather than trusted.
    """
    if kind not in cards.ARTWORK_KINDS:
        kind, scene = None, None
    elif kind == "normal":
        scene = None
    elif kind == "full_art" and scene not in cards.FULL_ART_SCENES:
        scene = None
    elif (kind == "championship"
          and scene not in cards.CHAMPIONSHIP_VENUE_SCENES):
        scene = None
    return {"artwork_kind": kind, "artwork_scene": scene}


def _legacy_artwork(foil_tier, special=None, marker=None):
    """(kind, scene) a pre-assignment state can PROVE, else unknown.

    A championship special (any status -- pending/failed bonus art
    was still assigned at the pull) or the healed-history marker is
    championship, counting only when its exact venue was recorded.
    Full art counts only with an exact scene recorded by a
    pull-triggered generation or a legitimate ladder carry: normal
    photo/Golf+/crew full art (and pre-origin full art, which was
    always normal) never reclassifies the assigned artwork, so
    its scene is not read here. T0/T1/T2 with no bonus was normal.
    T3/T4 with no such evidence is genuinely unknown (None) -- no
    scene is ever guessed.
    """
    foil = int(foil_tier or 0)
    if marker == "championship" and foil >= 1:
        return "championship", None
    if special is not None:
        kind = special.get("kind")
        origin = special.get("origin")
        scene = special.get("scene")
        if kind == "championship" and foil >= 1 and origin != "normal":
            return "championship", (
                scene if scene in cards.CHAMPIONSHIP_VENUE_SCENES
                else None)
        if kind == "full_art" and foil >= 3:
            return "full_art", (
                scene if origin in ("pull_full_art", "ladder_carry")
                and scene in cards.FULL_ART_SCENES else None)
    if foil <= 2:
        return "normal", None
    return None, None


def card_to_json(row: dict | None) -> dict | None:
    """A player_cards row with its JSON columns decoded."""
    if row is None:
        return None
    row = dict(row)
    for key in ("stats_json", "featured_json", "avatar_traits_json",
                "avatar_features_json"):
        raw = row.pop(key, None)
        try:
            row[key[:-5]] = json.loads(raw) if raw else None
        except (ValueError, TypeError):
            row[key[:-5]] = None
    if row.get("avatar_traits") is None:
        row["avatar_traits"] = {}
    if row.get("avatar_features") is None:
        row["avatar_features"] = {}
    # Where the likeness reference on file came from: 'upload' (the
    # player took a photo), 'golfplus' (their Golf+ avatar photo), or
    # None (no reference on file). Callers that know the photo state
    # (get_player_card and friends) put it on the row before calling
    # this; anything else reports None. The photo itself is never in
    # the JSON.
    row.setdefault("avatar_source", None)
    # Hide-my-stats (Cayden, 2026-12-09): 1 hides the card BACK
    # from other players; the front is always visible. False when
    # the column is missing (pre-migration rows).
    row["hide_stats"] = bool(row.get("hide_stats"))
    # Foil tier (Cayden, 2026-12-10 14:41 MST): 0 = no foil, 1-4.
    # 0 when the column is missing (pre-migration rows).
    row["foil_tier"] = int(row.get("foil_tier") or 0)
    # Rarity/foil blend (Cayden, 2026-12-10 23:49 MST): the row's
    # stored `rarity` is the BASE rarity from results; the JSON
    # `rarity` is the DISPLAYED (blended) rarity — base + foil
    # tier, capped at Mythic — and `base_rarity` carries the base.
    # Existing clients reading `rarity` keep working and show the
    # blend; server-side logic that compares rarities must use
    # `base_rarity`, never this blended value.
    row["base_rarity"] = (row.get("rarity") or "common").lower()
    row["rarity"] = cards.blended_rarity(row["base_rarity"],
                                         row["foil_tier"])
    # Bundled generated portrait, when one exists for this player
    # (cards.AVATAR_PORTRAITS). None -> the app shows the trait-drawn
    # placeholder.
    row["avatar_asset"] = cards.avatar_asset_path(row.get("discord_id"))
    # Placed portrait (Cayden, 2026-12-09): the card's portrait is a
    # bundled asset that is never regenerated. The app shows the
    # "placed" note in the photo section when this is true and a
    # likeness is on file -- a saved photo never generates for these
    # players.
    row["placed"] = row["avatar_asset"] is not None
    # Server-generated portrait (2026-12-09): defaults for card
    # dicts built without a DB lookup (e.g. the mint conflict path);
    # get_player_card / get_card_by_serial overwrite these from
    # generated_portraits. 'none' = no generation ever queued.
    row.setdefault("portrait_status", "none")
    row.setdefault("avatar_url", None)
    row.setdefault("portrait_version", None)
    # Portrait lock state (Cayden, 2026-12-09 — portrait rules):
    # set by _attach_generated_portrait on DB-backed cards; these
    # defaults cover card dicts built without a DB lookup.
    row.setdefault("next_portrait_eligible_at", None)
    row.setdefault("portrait_lock_reason", None)
    # Cost of a Cayden-only full card regeneration, in Wallet
    # credits (Cayden, 2026-12-10 12:07 MST): server-driven from
    # cards.CARD_REGEN_COST_CREDITS (0 for now — free, updatable
    # later by changing that one constant), so the app shows it in
    # the regen confirmation dialog without hard-coding it.
    row["regen_cost_credits"] = cards.CARD_REGEN_COST_CREDITS
    # Cost of a player card re-pull, in Wallet credits (Cayden,
    # 2026-12-10 10:19 MST): server-driven from
    # cards.CARD_REPULL_COST_CREDITS (0 for now — free, updatable
    # later by changing that one constant), so the app shows it in
    # the re-pull confirmation dialog without hard-coding it. A
    # different cost from the Cayden-only regen.
    row["repull_cost_credits"] = cards.CARD_REPULL_COST_CREDITS
    # Free re-pulls remaining (Cayden, 2026-12-10 10:39 MST): 1
    # free re-roll per tournament the player is registered in,
    # no stacking. The API fills in the real count on own-card
    # reads (it needs a DB query); anything else reports 0.
    row.setdefault("free_repulls_available", 0)
    # state_version keys pull-specific special portraits to the
    # exact state. The legacy display_vault_id column is dropped
    # here and never read (Vault rolled back 2026-12-11): the live
    # card is always the displayed card, and no Vault fields are
    # carried in the JSON.
    row["state_version"] = int(row.get("state_version") or 1)
    row.pop("display_vault_id", None)
    # Assigned artwork: the stored assignment
    # when the state has one. A legacy NULL is classified in
    # _attach_generated_portrait from exact special evidence.
    row.update(_artwork_fields(row.get("artwork_kind"),
                               row.get("artwork_scene")))
    row.setdefault("live_portrait_status", row.get("portrait_status"))
    return row


async def _apply_stash_asset(db_path, guild_id, card: dict | None
                             ) -> dict | None:
    """Fill in avatar_asset from a stash claim when the player has no
    placed portrait and no ready generated portrait. Precedence:
    placed portrait > generated portrait > stash avatar >
    trait-drawn placeholder (Cayden, 2026-12-09). A ready generated
    portrait suppresses the stash asset so the card JSON points at
    the generated portrait (avatar_url) instead of the stash file."""
    if card is None or card.get("avatar_asset"):
        return card
    if card.get("portrait_status") == "ready":
        return card
    claim = await get_stash_claim(db_path, guild_id,
                                  card.get("discord_id"))
    if claim:
        card["avatar_asset"] = cards.stash_avatar_asset_path(claim)
    return card


async def _attach_generated_portrait(db_path, guild_id,
                                     card: dict | None) -> dict | None:
    """Add the server-generated portrait fields to a card dict.

    portrait_status: 'pending' | 'ready' | 'failed' | 'none'.
    avatar_url: the authenticated route serving the portrait, only
    when one is ready — otherwise None. Placed portraits are
    untouched (avatar_asset still carries them); a ready generated
    portrait is the card's avatar when there is no placed one.
    portrait_version: the generated portrait row's updated_at when
    one is ready, else None — the app's portrait cache-buster
    (Cayden, 2026-12-10 — Baron: a void/regenerate never moved
    player_cards.updated_at, so the app served the old bytes from
    its in-memory cache under the same key; the portrait carries
    its own version now). Only status + updated_at are read here —
    never the image bytes, so a card read stays cheap.
    """
    if card is None:
        return None
    row = await _fetchone(
        db_path,
        "SELECT status, updated_at FROM generated_portraits"
        " WHERE guild_id = ? AND discord_id = ?",
        (str(guild_id), card.get("discord_id")),
    )
    if row is None:
        status = "none"
    else:
        status = row.get("status")
        status = status if status in ("pending", "ready", "failed") \
            else "none"
    card["portrait_status"] = status
    card["live_portrait_status"] = status
    card["avatar_url"] = (
        cards.generated_portrait_url(card.get("discord_id"))
        if status == "ready" else None)
    card["portrait_version"] = (
        row.get("updated_at") if status == "ready" else None)
    # Pull-specific special (Cayden, 2026-12-11): only the special
    # keyed to the card's CURRENT state can show live. Ready wins
    # over the base; pending reports pending (app polling) with the
    # stash underneath; failed is ignored so the base shows. A
    # previous pull's bonus/full art is simply not this state's
    # row, so it can never carry into a new pull.
    special = await _fetchone(
        db_path,
        "SELECT status, updated_at, kind, origin, scene"
        " FROM player_card_special_portraits"
        " WHERE guild_id = ? AND discord_id = ? AND card_season = ?"
        " AND state_version = ?",
        (str(guild_id), card.get("discord_id"),
         card.get("card_season") or cards.CARD_SEASON,
         int(card.get("state_version") or 1)),
    )
    if card.get("artwork_kind") is None:
        card.update(_artwork_fields(
            *_legacy_artwork(card["foil_tier"], special)))
    if special is not None and special.get("status") in (
            "ready", "pending"):
        status = special["status"]
        card["portrait_status"] = status
        card["live_portrait_status"] = status
        card["avatar_url"] = (
            cards.generated_portrait_url(card.get("discord_id"))
            if status == "ready" else None)
        card["portrait_version"] = (
            special.get("updated_at") if status == "ready" else None)
    # Portrait lock state (Cayden, 2026-12-09 — portrait rules):
    # next_portrait_eligible_at is an ISO datetime when a new
    # portrait is time-locked (grace regens used / 8-month
    # cooldown), else None; portrait_lock_reason names the lock
    # ('needs_new_photo' / 'golfplus_blocked' / 'placed_portrait' /
    # None). The app shows "Your portrait is set until <date>"
    # when the date is set.
    elig = await portrait_eligibility(db_path, guild_id,
                                      card.get("discord_id"))
    card["next_portrait_eligible_at"] = elig.get("next_eligible_at")
    card["portrait_lock_reason"] = elig.get("reason")
    return card


async def has_card_photo(db_path, guild_id, discord_id: str) -> bool:
    """True when the player has a card photo on file (likeness
    reference only — the photo itself is never served or shown)."""
    row = await _fetchone(
        db_path,
        "SELECT 1 AS x FROM card_photos"
        " WHERE guild_id = ? AND discord_id = ?",
        (str(guild_id), discord_id),
    )
    return row is not None


async def save_card_photo(db_path, guild_id, discord_id: str,
                          photo: bytes, content_type: str,
                          source: str = "upload") -> None:
    """Store (or replace) one player's card photo. One photo per
    player per guild; re-uploading replaces the previous one — and
    setting one source replaces the other (latest choice wins)."""
    if source not in ("upload", "golfplus"):
        raise ValueError(f"unknown card photo source: {source!r}")
    await _execute(
        db_path,
        "INSERT INTO card_photos"
        " (guild_id, discord_id, photo, content_type, source,"
        " uploaded_at)"
        " VALUES (?,?,?,?,?,?)"
        " ON CONFLICT(guild_id, discord_id) DO UPDATE SET"
        " photo=excluded.photo, content_type=excluded.content_type,"
        " source=excluded.source, uploaded_at=excluded.uploaded_at",
        (str(guild_id), discord_id, photo, content_type, source,
         utcnow_iso()),
    )
    # A new likeness starts a fresh failure cycle (Cayden,
    # 2026-12-09): the 3-strike count and the needs-new-photo state
    # belong to the OLD likeness, never to the new one.
    await _execute(
        db_path,
        "UPDATE generated_portraits SET attempts = 0,"
        " needs_new_photo = 0 WHERE guild_id = ? AND discord_id = ?",
        (str(guild_id), discord_id),
    )


async def get_card_photo(db_path, guild_id,
                         discord_id: str) -> dict | None:
    """One player's stored card photo (bytes + content_type + source
    + uploaded_at), or None.

    Internal only — for the portrait-generation script, which exports
    the photo as the likeness reference. There is NO API GET endpoint
    for photos: the photo is never shown anywhere in the app.
    """
    return await _fetchone(
        db_path,
        "SELECT photo, content_type, source, uploaded_at FROM card_photos"
        " WHERE guild_id = ? AND discord_id = ?",
        (str(guild_id), discord_id),
    )


async def get_card_photo_source(db_path, guild_id,
                                discord_id: str) -> str | None:
    """'upload' | 'golfplus' for the likeness reference on file, or
    None when there is none."""
    row = await _fetchone(
        db_path,
        "SELECT source FROM card_photos"
        " WHERE guild_id = ? AND discord_id = ?",
        (str(guild_id), discord_id),
    )
    if row is None:
        return None
    source = row.get("source")
    return source if source in ("upload", "golfplus") else None


async def delete_card_photo(db_path, guild_id,
                            discord_id: str,
                            source: str | None = None) -> bool:
    """Remove one player's card photo (opt-out). True when one
    existed. With `source` set, only a photo of that source is
    removed — deleting a Golf+ avatar reference must not remove an
    uploaded photo (and vice versa)."""
    if source is None:
        _, rowcount = await _execute(
            db_path,
            "DELETE FROM card_photos"
            " WHERE guild_id = ? AND discord_id = ?",
            (str(guild_id), discord_id),
        )
    else:
        _, rowcount = await _execute(
            db_path,
            "DELETE FROM card_photos"
            " WHERE guild_id = ? AND discord_id = ? AND source = ?",
            (str(guild_id), discord_id, source),
        )
    return rowcount > 0


# Portrait rules (Cayden, 2026-12-09 — minted cards stay fixed):
# - PORTRAIT_GRACE_DAYS: the window from the card's minted date in
#   which a player may import a photo for a look-alike.
# - PORTRAIT_GRACE_REGENS: successful regenerations allowed inside
#   that window, AFTER the first (free) generation.
# - PORTRAIT_REGEN_COOLDOWN_DAYS: after the window, a new portrait
#   is allowed only this many days after the last successful
#   generation (8 months, rounded to days).
PORTRAIT_GRACE_DAYS = 21
PORTRAIT_GRACE_REGENS = 3
PORTRAIT_REGEN_COOLDOWN_DAYS = 243


def _parse_portrait_time(raw) -> datetime | None:
    """ISO timestamp -> aware datetime, or None when unparseable."""
    try:
        dt = datetime.fromisoformat(raw)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


async def get_portrait_status(db_path, guild_id,
                              discord_id: str) -> str:
    """'pending' | 'ready' | 'failed' for a player's server-generated
    portrait, or 'none' when no generation has ever been queued
    (no likeness on file, or a placed portrait — generation is
    skipped entirely for placed-portrait players)."""
    row = await _fetchone(
        db_path,
        "SELECT status FROM generated_portraits"
        " WHERE guild_id = ? AND discord_id = ?",
        (str(guild_id), discord_id),
    )
    if row is None:
        return "none"
    status = row.get("status")
    return status if status in ("pending", "ready", "failed") else "none"


async def get_generated_portrait(db_path, guild_id,
                                 discord_id: str) -> dict | None:
    """A player's generated portrait row (image bytes + content_type
    + status + failure_reason + updated_at), or None.

    Only 'ready' rows carry an image. Served ONLY by the
    authenticated GET /api/players/{discord_id}/card/portrait route
    — same visibility as the card front.
    """
    return await _fetchone(
        db_path,
        "SELECT image, content_type, status, failure_reason,"
        " attempts, needs_new_photo,"
        " updated_at FROM generated_portraits"
        " WHERE guild_id = ? AND discord_id = ?",
        (str(guild_id), discord_id),
    )


async def mark_portrait_pending(db_path, guild_id,
                                discord_id: str) -> None:
    """Queue (or re-queue) portrait generation for a player.

    A new likeness flips a 'ready' row back to 'pending' and clears
    the old image, so the card never shows a portrait generated
    from a superseded likeness. Idempotent — re-queueing a pending
    row just refreshes its timestamp."""
    await _execute(
        db_path,
        "INSERT INTO generated_portraits"
        " (guild_id, discord_id, image, content_type, status,"
        " failure_reason, created_at, updated_at)"
        " VALUES (?,?,NULL,NULL,'pending',NULL,?,?)"
        " ON CONFLICT(guild_id, discord_id) DO UPDATE SET"
        " image=NULL, content_type=NULL, status='pending',"
        " failure_reason=NULL, updated_at=excluded.updated_at",
        (str(guild_id), discord_id, utcnow_iso(), utcnow_iso()),
    )


async def save_generated_portrait(db_path, guild_id, discord_id: str,
                                  image: bytes, content_type: str,
                                  record_history: bool = True
                                  ) -> int:
    """Store a finished generated portrait ('ready').

    A success resets the failure cycle (attempts back to 0, the
    needs-new-photo flag cleared) and, unless ``record_history``
    is False, is recorded in portrait_generations — the history
    the eligibility rules read. The foil portrait bonus (Cayden,
    2026-12-10) passes record_history=False: a bonus regeneration
    must not consume the player's portrait budget or move the
    8-month clock, so it leaves no history row — and the archive
    filename then has no generation id (the caller skips the
    archive step when this returns 0).
    """
    await _execute(
        db_path,
        "INSERT INTO generated_portraits"
        " (guild_id, discord_id, image, content_type, status,"
        " failure_reason, attempts, needs_new_photo,"
        " created_at, updated_at)"
        " VALUES (?,?,?,?, 'ready', NULL, 0, 0,?,?)"
        " ON CONFLICT(guild_id, discord_id) DO UPDATE SET"
        " image=excluded.image, content_type=excluded.content_type,"
        " status='ready', failure_reason=NULL, attempts=0,"
        " needs_new_photo=0,"
        " updated_at=excluded.updated_at",
        (str(guild_id), discord_id, image, content_type,
         utcnow_iso(), utcnow_iso()),
    )
    if not record_history:
        return 0
    photo = await get_card_photo(db_path, guild_id, discord_id)
    return await record_portrait_generation(
        db_path, guild_id, discord_id,
        photo.get("source") if photo else "upload")


async def record_portrait_generation(db_path, guild_id, discord_id: str,
                                     source: str,
                                     generated_at: str | None = None
                                     ) -> int:
    """Append one successful generation to the history; returns
    the new row id (the archive filename keys off it).

    `generated_at` is injectable (ISO string) so tests can place a
    success in the past; production always passes None (now).
    """
    if source not in ("upload", "golfplus"):
        source = "upload"
    lastrowid, _ = await _execute(
        db_path,
        "INSERT INTO portrait_generations"
        " (guild_id, discord_id, source, generated_at)"
        " VALUES (?,?,?,?)",
        (str(guild_id), discord_id, source,
         generated_at or utcnow_iso()),
    )
    return lastrowid


async def list_portrait_generations(db_path, guild_id,
                                    discord_id: str) -> list[dict]:
    """Successful generations for a player, oldest first."""
    return await _fetchall(
        db_path,
        "SELECT id, source, generated_at, archive_path"
        " FROM portrait_generations"
        " WHERE guild_id = ? AND discord_id = ?"
        " ORDER BY generated_at ASC, id ASC",
        (str(guild_id), discord_id),
    )


async def set_portrait_generation_archive_path(
        db_path, generation_id: int, archive_path: str) -> None:
    """Record where one successful generation's archive file lives
    (Cayden, 2026-12-09 -- portrait archive)."""
    await _execute(
        db_path,
        "UPDATE portrait_generations SET archive_path = ?"
        " WHERE id = ?",
        (archive_path, generation_id),
    )


async def list_ready_portraits_for_archive(
        db_path, guild_id) -> list[dict]:
    """Ready portraits with their latest generation row, for the
    archive backfill: one row per player whose generated portrait
    is live. generation_id is None when the portrait predates the
    history table (Baron + Goodknight, generated before this
    build) -- the backfill records a history row for those from
    the portrait's updated_at, so the generation counts and the
    archive file has an id to key off.
    """
    return await _fetchall(
        db_path,
        "SELECT gp.discord_id, gp.image, gp.content_type,"
        " gp.updated_at, pg.id AS generation_id,"
        " pg.generated_at, pg.archive_path,"
        " cp.source AS likeness_source"
        " FROM generated_portraits gp"
        " LEFT JOIN portrait_generations pg ON pg.id = ("
        "  SELECT MAX(id) FROM portrait_generations"
        "  WHERE guild_id = gp.guild_id"
        "  AND discord_id = gp.discord_id)"
        " LEFT JOIN card_photos cp ON cp.guild_id = gp.guild_id"
        "  AND cp.discord_id = gp.discord_id"
        " WHERE gp.guild_id = ? AND gp.status = 'ready'"
        " AND gp.image IS NOT NULL"
        " ORDER BY gp.discord_id",
        (str(guild_id),),
    )


async def mark_portrait_failed(db_path, guild_id, discord_id: str,
                               reason: str,
                               count_attempt: bool = True) -> None:
    """Record a failed generation ('failed' + reason, max 500 chars).

    The reason is a safe diagnostic (e.g. 'openai_api_key_missing',
    'openai_http_500') — never an API key, never a response body.
    A failed row stays retryable via the crew regenerate endpoint.

    Each counted failure is one strike toward the 3-in-a-row limit
    (Cayden, 2026-12-09): at 3 strikes the player must upload a NEW
    photo (needs_new_photo = 1) before anyone can try again. A
    missing OpenAI key is NOT counted (count_attempt=False) — that
    is a server-side problem, not a bad likeness, and must never
    force a player to re-upload.
    """
    row = await get_generated_portrait(db_path, guild_id, discord_id)
    attempts = int(row.get("attempts") or 0) if row else 0
    if count_attempt:
        attempts += 1
    needs_new = 1 if attempts >= 3 else 0
    await _execute(
        db_path,
        "INSERT INTO generated_portraits"
        " (guild_id, discord_id, image, content_type, status,"
        " failure_reason, attempts, needs_new_photo,"
        " created_at, updated_at)"
        " VALUES (?,?,NULL,NULL,'failed',?,?,?, ?,?)"
        " ON CONFLICT(guild_id, discord_id) DO UPDATE SET"
        " image=NULL, content_type=NULL, status='failed',"
        " failure_reason=excluded.failure_reason,"
        " attempts=excluded.attempts,"
        " needs_new_photo=excluded.needs_new_photo,"
        " updated_at=excluded.updated_at",
        (str(guild_id), discord_id, str(reason or "unknown")[:500],
         attempts, needs_new, utcnow_iso(), utcnow_iso()),
    )


async def void_generated_portrait(db_path, guild_id,
                                  discord_id: str) -> bool:
    """Void a generated portrait that came out wrong (crew quality
    rejection, Cayden 2026-12-09 -- Baron GGA-S1-0003 and Goodknight
    GGA-S1-0004: the first live portraits pasted the photo's human
    face onto the ball).

    Deletes the portrait blob (status back to 'failed', reason
    'quality_rejected') and VOIDS its row in portrait_generations
    -- the generation never counts toward the window budget or the
    8-month clock, as if it never happened. No strike is counted
    and needs_new_photo is NOT set: the likeness is fine, the
    prompt was the problem, so a normal regenerate / batch run
    remakes it. The player re-enters the portrait queue (status
    'failed', likeness still on file). Returns False when there is
    no ready portrait to void.
    """
    # A ready special for the current state is what the card shows,
    # so it is what a crew void rejects: fail it (not delete, so a
    # profile read does not instantly re-spend on the rejected art;
    # crew refresh/new likeness can retry), so the base
    # (or stash) shows on the live card again, and leave
    # the base + generation history untouched.
    card = await get_player_card(db_path, guild_id, discord_id)
    if card is not None:
        special = await get_special_portrait(
            db_path, guild_id, discord_id, card["card_season"],
            int(card.get("state_version") or 1))
        if special is not None and special.get("status") == "ready":
            await _execute(
                db_path,
                "UPDATE player_card_special_portraits"
                " SET image=NULL, content_type=NULL, status='failed',"
                " failure_reason='quality_rejected', updated_at = ?"
                " WHERE guild_id = ? AND discord_id = ?"
                " AND card_season = ? AND state_version = ?",
                (utcnow_iso(), str(guild_id), discord_id,
                 card["card_season"],
                 int(card.get("state_version") or 1)))
            return True
    row = await get_generated_portrait(db_path, guild_id, discord_id)
    if row is None or row.get("status") != "ready" or not row.get("image"):
        return False
    # The portrait on file is always from the latest successful
    # generation (each success replaces it), so the newest history
    # row is the one to void.
    await _execute(
        db_path,
        "DELETE FROM portrait_generations WHERE id = ("
        " SELECT id FROM portrait_generations"
        " WHERE guild_id = ? AND discord_id = ?"
        " ORDER BY generated_at DESC, id DESC LIMIT 1)",
        (str(guild_id), discord_id),
    )
    await mark_portrait_failed(db_path, guild_id, discord_id,
                               "quality_rejected", count_attempt=False)
    return True



def _special_origin(kind: str, origin: str | None) -> str:
    """Generation origin for a special, defaulted truthfully for
    callers that do not name one: in the code as built, a
    championship special is the re-pull 1-in-5 bonus (or its legacy
    heal); full art defaults to normal because pull-triggered full
    art always names 'pull_full_art' explicitly, as does the ladder
    carry."""
    if origin in ("pull_bonus", "pull_full_art", "normal",
                  "ladder_carry"):
        return origin
    return "pull_bonus" if kind == "championship" else "normal"


async def get_special_portrait(db_path, guild_id, discord_id: str,
                               card_season: str, state_version: int
                               ) -> dict | None:
    """The pull-specific special portrait row for one exact card
    state, or None."""
    return await _fetchone(
        db_path,
        "SELECT kind, origin, scene, image, content_type, status,"
        " failure_reason, updated_at"
        " FROM player_card_special_portraits"
        " WHERE guild_id = ? AND discord_id = ? AND card_season = ?"
        " AND state_version = ?",
        (str(guild_id), discord_id, card_season, int(state_version)),
    )


async def mark_special_portrait_pending(db_path, guild_id,
                                        discord_id: str,
                                        card_season: str,
                                        state_version: int,
                                        kind: str,
                                        scene: str | None = None,
                                        origin: str | None = None
                                        ) -> None:
    """Queue a special for one exact state without touching the base
    portrait row at all. `origin` records why it is generating
    (pull bonus/full art vs normal photo/Golf+/crew). The stored
    state assignment, not generation status, is authoritative."""
    await _execute(
        db_path,
        "INSERT INTO player_card_special_portraits"
        " (guild_id, discord_id, card_season, state_version, kind,"
        " origin, scene, image, content_type, status, failure_reason,"
        " created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,NULL,NULL,'pending',NULL,?,?)"
        " ON CONFLICT(guild_id, discord_id, card_season,"
        " state_version) DO UPDATE SET kind=excluded.kind,"
        " origin=excluded.origin,"
        " scene=excluded.scene, image=NULL, content_type=NULL,"
        " status='pending', failure_reason=NULL,"
        " updated_at=excluded.updated_at",
        (str(guild_id), discord_id, card_season, int(state_version),
         kind, _special_origin(kind, origin), scene, utcnow_iso(),
         utcnow_iso()),
    )


async def mark_special_portrait_failed(db_path, guild_id,
                                       discord_id: str,
                                       card_season: str,
                                       state_version: int,
                                       kind: str, reason: str,
                                       scene: str | None = None,
                                       origin: str | None = None
                                       ) -> None:
    """Record a failed special. No base strike, no needs-new-photo:
    the live card simply keeps showing the base/stash."""
    await mark_special_portrait_pending(
        db_path, guild_id, discord_id, card_season, state_version,
        kind, scene, origin=origin)
    await _execute(
        db_path,
        "UPDATE player_card_special_portraits SET status='failed',"
        " failure_reason = ?, updated_at = ?"
        " WHERE guild_id = ? AND discord_id = ? AND card_season = ?"
        " AND state_version = ?",
        (str(reason or "unknown")[:500], utcnow_iso(), str(guild_id),
         discord_id, card_season, int(state_version)),
    )


async def save_special_portrait(db_path, guild_id, discord_id: str,
                                card_season: str, state_version: int,
                                kind: str, image: bytes,
                                content_type: str,
                                scene: str | None = None,
                                origin: str | None = None) -> None:
    """Store a finished special for the exact state that earned
    it -- even when generation finished after a later re-pull
    changed the live state (then the live card is never touched:
    it reads only its own state's row). The base portrait,
    portrait budget and strikes are untouched; `origin` only
    records why the graphic exists (and classifies legacy rows)."""
    version = utcnow_iso()
    await _execute(
        db_path,
        "INSERT INTO player_card_special_portraits"
        " (guild_id, discord_id, card_season, state_version, kind,"
        " origin, scene, image, content_type, status, failure_reason,"
        " created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?, 'ready', NULL,?,?)"
        " ON CONFLICT(guild_id, discord_id, card_season,"
        " state_version) DO UPDATE SET kind=excluded.kind,"
        " origin=excluded.origin,"
        " scene=excluded.scene, image=excluded.image,"
        " content_type=excluded.content_type, status='ready',"
        " failure_reason=NULL, updated_at=excluded.updated_at",
        (str(guild_id), discord_id, card_season, int(state_version),
         kind, _special_origin(kind, origin), scene, image,
         content_type, version, version),
    )

async def get_live_card_portrait(db_path, guild_id, discord_id: str
                                 ) -> dict | None:
    """Bytes the live card portrait route serves: the current
    state's ready special, else the ready base, else None."""
    card = await get_player_card(db_path, guild_id, discord_id)
    if card is not None:
        special = await get_special_portrait(
            db_path, guild_id, discord_id, card["card_season"],
            int(card.get("state_version") or 1))
        if (special is not None and special.get("status") == "ready"
                and special.get("image")):
            return special
    row = await get_generated_portrait(db_path, guild_id, discord_id)
    if row is None or row.get("status") != "ready" or not row.get("image"):
        return None
    return row


async def list_portrait_queue(db_path, guild_id) -> list[dict]:
    """Players with a likeness on file but no ready generated
    portrait — the portrait status / retry queue (2026-12-09;
    since 2026-12-10 new likenesses auto-run on capture, so this
    normally holds only failed / skipped items).

    One row per player: discord_id, golfplus_username (from the
    card when minted, else the gate profile), source ('upload' |
    'golfplus'), portrait_status ('pending' | 'failed' | 'none'),
    likeness_uploaded_at. Oldest likeness first. Players with a
    placed portrait never appear: generation is skipped for them,
    so they are not "waiting" for anything.
    """
    rows = await _fetchall(
        db_path,
        "SELECT cp.discord_id AS discord_id,"
        " COALESCE(pc.golfplus_username, gp.golf_username)"
        "   AS golfplus_username,"
        " cp.source AS source, cp.uploaded_at AS uploaded_at,"
        " gen.status AS portrait_status,"
        " COALESCE(gen.needs_new_photo, 0) AS needs_new_photo,"
        " CASE WHEN blk.discord_id IS NOT NULL THEN 1 ELSE 0 END"
        "   AS golfplus_blocked"
        " FROM card_photos cp"
        " LEFT JOIN player_cards pc"
        "   ON pc.guild_id = cp.guild_id"
        "  AND pc.discord_id = cp.discord_id"
        " LEFT JOIN gate_profiles gp"
        "   ON gp.guild_id = cp.guild_id"
        "  AND gp.discord_id = cp.discord_id"
        " LEFT JOIN generated_portraits gen"
        "   ON gen.guild_id = cp.guild_id"
        "  AND gen.discord_id = cp.discord_id"
        " LEFT JOIN golfplus_portrait_blocks blk"
        "   ON blk.guild_id = cp.guild_id"
        "  AND blk.discord_id = cp.discord_id"
        " WHERE cp.guild_id = ?"
        "   AND (gen.status IS NULL OR gen.status != 'ready')"
        " ORDER BY cp.uploaded_at ASC",
        (str(guild_id),),
    )
    out = []
    for row in rows:
        did = str(row.get("discord_id"))
        if cards.avatar_asset_path(did) is not None:
            continue  # placed portrait — never in the queue
        # A crew-blocked Golf+ avatar never queues: the player stays
        # with their stash avatar for the Golf+ path (Cayden,
        # 2026-12-09). An uploaded photo is unaffected — the block
        # only ever covers the Golf+ avatar.
        if (row.get("source") == "golfplus"
                and row.get("golfplus_blocked")):
            continue
        out.append({
            "discord_id": did,
            "golfplus_username": row.get("golfplus_username"),
            "source": row.get("source"),
            "portrait_status": row.get("portrait_status") or "none",
            "likeness_uploaded_at": row.get("uploaded_at"),
            "needs_new_photo": bool(row.get("needs_new_photo")),
        })
    return out


async def set_golfplus_portrait_blocked(db_path, guild_id,
                                        discord_id: str, blocked: bool,
                                        blocked_by: str | None = None
                                        ) -> bool:
    """Set (or clear) the crew block on a player's Golf+ avatar.

    Blocked: their Golf+ avatar is not human-like (logo, animal,
    text) and never generates — they keep their stash avatar for
    the Golf+ path. Clearing is the correction path (every decision
    needs an undo). Returns the new blocked state.
    """
    if blocked:
        await _execute(
            db_path,
            "INSERT INTO golfplus_portrait_blocks"
            " (guild_id, discord_id, blocked_by, blocked_at)"
            " VALUES (?,?,?,?)"
            " ON CONFLICT(guild_id, discord_id) DO UPDATE SET"
            " blocked_by=excluded.blocked_by,"
            " blocked_at=excluded.blocked_at",
            (str(guild_id), discord_id, blocked_by, utcnow_iso()),
        )
        return True
    _, rowcount = await _execute(
        db_path,
        "DELETE FROM golfplus_portrait_blocks"
        " WHERE guild_id = ? AND discord_id = ?",
        (str(guild_id), discord_id),
    )
    return False


async def is_golfplus_portrait_blocked(db_path, guild_id,
                                       discord_id: str) -> bool:
    """True when crew blocked this player's Golf+ avatar."""
    row = await _fetchone(
        db_path,
        "SELECT 1 AS x FROM golfplus_portrait_blocks"
        " WHERE guild_id = ? AND discord_id = ?",
        (str(guild_id), discord_id),
    )
    return row is not None


async def list_golfplus_portrait_blocked(db_path, guild_id
                                         ) -> list[dict]:
    """Crew-blocked players with a Golf+ likeness on file — the
    queue's 'blocked' list, same entry shape as list_portrait_queue
    (plus golfplus_blocked=True). Placed-portrait players never
    appear. Unblocking returns them to the queue."""
    rows = await _fetchall(
        db_path,
        "SELECT cp.discord_id AS discord_id,"
        " COALESCE(pc.golfplus_username, gp.golf_username)"
        "   AS golfplus_username,"
        " cp.source AS source, cp.uploaded_at AS uploaded_at,"
        " gen.status AS portrait_status,"
        " COALESCE(gen.needs_new_photo, 0) AS needs_new_photo"
        " FROM card_photos cp"
        " JOIN golfplus_portrait_blocks blk"
        "   ON blk.guild_id = cp.guild_id"
        "  AND blk.discord_id = cp.discord_id"
        " LEFT JOIN player_cards pc"
        "   ON pc.guild_id = cp.guild_id"
        "  AND pc.discord_id = cp.discord_id"
        " LEFT JOIN gate_profiles gp"
        "   ON gp.guild_id = cp.guild_id"
        "  AND gp.discord_id = cp.discord_id"
        " LEFT JOIN generated_portraits gen"
        "   ON gen.guild_id = cp.guild_id"
        "  AND gen.discord_id = cp.discord_id"
        " WHERE cp.guild_id = ? AND cp.source = 'golfplus'"
        "   AND (gen.status IS NULL OR gen.status != 'ready')"
        " ORDER BY cp.uploaded_at ASC",
        (str(guild_id),),
    )
    out = []
    for row in rows:
        did = str(row.get("discord_id"))
        if cards.avatar_asset_path(did) is not None:
            continue
        out.append({
            "discord_id": did,
            "golfplus_username": row.get("golfplus_username"),
            "source": row.get("source"),
            "portrait_status": row.get("portrait_status") or "none",
            "likeness_uploaded_at": row.get("uploaded_at"),
            "needs_new_photo": bool(row.get("needs_new_photo")),
            "golfplus_blocked": True,
        })
    return out


async def list_players_without_likeness(db_path, guild_id
                                        ) -> list[dict]:
    """Minted players with a Golf+ user id but no likeness on file
    — the backfill set for the portrait-queue batch (Cayden,
    2026-12-09): players minted before the Golf+ auto-download
    shipped get their Golf+ avatar fetched + queued by the batch.
    Blocked and placed-portrait players never appear."""
    rows = await _fetchall(
        db_path,
        "SELECT gp.discord_id AS discord_id,"
        " gp.golf_username AS golfplus_username,"
        " gp.golf_user_id AS golf_user_id"
        " FROM gate_profiles gp"
        " JOIN player_cards pc"
        "   ON pc.guild_id = gp.guild_id"
        "  AND pc.discord_id = gp.discord_id"
        " LEFT JOIN card_photos cp"
        "   ON cp.guild_id = gp.guild_id"
        "  AND cp.discord_id = gp.discord_id"
        " LEFT JOIN golfplus_portrait_blocks blk"
        "   ON blk.guild_id = gp.guild_id"
        "  AND blk.discord_id = gp.discord_id"
        " WHERE gp.guild_id = ? AND gp.golf_user_id IS NOT NULL"
        "   AND cp.discord_id IS NULL AND blk.discord_id IS NULL"
        " ORDER BY pc.minted_at ASC",
        (str(guild_id),),
    )
    out = []
    for row in rows:
        did = str(row.get("discord_id"))
        if cards.avatar_asset_path(did) is not None:
            continue
        out.append({
            "discord_id": did,
            "golfplus_username": row.get("golfplus_username"),
            "golf_user_id": row.get("golf_user_id"),
        })
    return out


def _history_gate(now: datetime, minted_at: datetime | None,
                  successes: list[dict]):
    """(allowed, reason, next_eligible_at) from generation history
    alone — no likeness / block / failure state, just the clock.

    The first generation is always free. Inside the grace window
    (minted_at + PORTRAIT_GRACE_DAYS) up to PORTRAIT_GRACE_REGENS
    successful regenerations are allowed after the first; past the
    window a new portrait needs PORTRAIT_REGEN_COOLDOWN_DAYS since
    the last success. Failures never count (only successes do).
    """
    if not successes:
        return True, None, None
    last = _parse_portrait_time(successes[-1].get("generated_at"))
    if (minted_at is not None
            and now < minted_at + timedelta(days=PORTRAIT_GRACE_DAYS)):
        if len(successes) - 1 < PORTRAIT_GRACE_REGENS:
            return True, None, None
        nxt = (last + timedelta(days=PORTRAIT_REGEN_COOLDOWN_DAYS)
               if last is not None else None)
        return False, "grace_regens_used", nxt
    if (last is not None
            and now < last + timedelta(days=PORTRAIT_REGEN_COOLDOWN_DAYS)):
        return (False, "cooldown",
                last + timedelta(days=PORTRAIT_REGEN_COOLDOWN_DAYS))
    return True, None, None


async def portrait_eligibility(db_path, guild_id, discord_id: str,
                               now: datetime | None = None) -> dict:
    """One shared eligibility check for portrait generation (Cayden,
    2026-12-09 — portrait rules). Every trigger — photo upload,
    Golf+ avatar set, crew regenerate, the batch, the mint paths —
    asks this one function, so the rules can never drift apart.

    Returns:
      allowed: a generation may run from the likeness on file now.
      can_upload: storing a NEW photo now is allowed (and would
        lead to a generation). A player in needs-new-photo state
        may always upload (it is the remedy); a blocked Golf+ player
        may always upload a photo (the block only covers Golf+).
      can_use_golfplus: setting the Golf+ avatar as the likeness
        now is allowed (can_upload, unless crew blocked it).
      reason: None when allowed, else 'placed_portrait' |
        'needs_new_photo' | 'no_card' | 'no_likeness' |
        'golfplus_blocked' | 'grace_regens_used' | 'cooldown'.
      next_eligible_at: ISO datetime when a generation becomes
        allowed again (time-gated locks only), else None.
      generations / regens_used_in_window / needs_new_photo /
        golfplus_blocked: the state behind the decision.

    Placed-portrait players (Alumec) may still store a
    likeness — legacy behaviour, harmless, it never generates —
    so can_upload stays True for them.
    """
    if isinstance(now, str):
        now = _parse_portrait_time(now)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    did = str(discord_id)
    card_row = await _fetchone(
        db_path,
        "SELECT minted_at, avatar_features_json FROM player_cards"
        " WHERE guild_id = ? AND discord_id = ?",
        (str(guild_id), did),
    )
    minted_at = (_parse_portrait_time(card_row.get("minted_at"))
                 if card_row else None)
    features = {}
    if card_row and card_row.get("avatar_features_json"):
        try:
            features = json.loads(
                card_row["avatar_features_json"]) or {}
        except (ValueError, TypeError):
            features = {}
    has_features = isinstance(features, dict) and bool(features)
    photo = await get_card_photo(db_path, guild_id, did)
    source = photo.get("source") if photo else None
    successes = await list_portrait_generations(db_path, guild_id, did)
    gen_row = await get_generated_portrait(db_path, guild_id, did)
    needs_new = bool(gen_row.get("needs_new_photo")) if gen_row else False
    blocked = await is_golfplus_portrait_blocked(db_path, guild_id, did)
    hist_allowed, hist_reason, hist_next = _history_gate(
        now, minted_at, successes)
    in_window = (minted_at is not None
                 and now < minted_at + timedelta(days=PORTRAIT_GRACE_DAYS))
    base = {
        "generations": len(successes),
        "regens_used_in_window": (max(0, len(successes) - 1)
                                  if in_window else 0),
        "needs_new_photo": needs_new,
        "golfplus_blocked": blocked,
    }
    if cards.avatar_asset_path(did) is not None:
        return {**base, "allowed": False, "can_upload": True,
                "can_use_golfplus": True,
                "reason": "placed_portrait", "next_eligible_at": None}
    if needs_new:
        # The remedy is a NEW likeness — uploading (or setting the
        # Golf+ avatar) is always allowed, generating from the
        # current one is not.
        return {**base, "allowed": False, "can_upload": True,
                "can_use_golfplus": True,
                "reason": "needs_new_photo", "next_eligible_at": None}
    if card_row is None:
        # No card yet: nothing to generate from (a portrait's
        # features come from the card), but a likeness may be stored
        # now — the mint path triggers generation once the card
        # exists.
        return {**base, "allowed": False, "can_upload": True,
                "can_use_golfplus": True,
                "reason": "no_card", "next_eligible_at": None}
    if photo is None and not has_features:
        return {**base, "allowed": False, "can_upload": hist_allowed,
                "can_use_golfplus": hist_allowed and not blocked,
                "reason": "no_likeness",
                "next_eligible_at": (hist_next.isoformat()
                                    if hist_next is not None else None)}
    if photo is None:
        # Feature-only (HASKE23, 2026-12-09 -- un-placed, remade
        # from his stored random features): no likeness on file,
        # but the generation can run from the stored set, so the
        # history gate decides. A fresh first generation is free
        # and starts the 8-month clock like anyone else's. Only a
        # crew regenerate (force=True) can reach the worker this
        # way -- the mint trigger and the batch both require a
        # likeness on file, so no-likeness players still get their
        # stash avatar at mint.
        return {**base, "allowed": hist_allowed,
                "can_upload": hist_allowed,
                "can_use_golfplus": hist_allowed and not blocked,
                "reason": hist_reason,
                "next_eligible_at": (hist_next.isoformat()
                                    if hist_next is not None else None)}
    if source == "golfplus" and blocked:
        # The block only ever covers the Golf+ path: a photo upload
        # replaces the likeness and is still allowed.
        return {**base, "allowed": False, "can_upload": True,
                "can_use_golfplus": False,
                "reason": "golfplus_blocked", "next_eligible_at": None}
    return {**base, "allowed": hist_allowed,
            "can_upload": hist_allowed,
            "can_use_golfplus": hist_allowed and not blocked,
            "reason": hist_reason,
            "next_eligible_at": (hist_next.isoformat()
                                if hist_next is not None else None)}


async def get_player_card(db_path, guild_id, discord_id: str,
                          card_season: str = cards.CARD_SEASON
                          ) -> dict | None:
    """One player's card for one card-season, or None."""
    card = card_to_json(await _fetchone(
        db_path,
        "SELECT * FROM player_cards"
        " WHERE guild_id = ? AND discord_id = ? AND card_season = ?",
        (str(guild_id), discord_id, card_season),
    ))
    if card is not None:
        card["has_card_photo"] = await has_card_photo(
            db_path, guild_id, discord_id)
        card["avatar_source"] = await get_card_photo_source(
            db_path, guild_id, discord_id)
        await _attach_generated_portrait(db_path, guild_id, card)
    return await _apply_stash_asset(db_path, guild_id, card)


async def get_card_avatars(db_path, guild_id, discord_ids,
                           card_season: str = cards.CARD_SEASON
                           ) -> dict[str, dict]:
    """Lightweight live-card avatar heads for a batch of players
    (Cayden, 2026-12-11 rollback: mini cards become avatar heads).

    ONE SQL query for the whole batch -- the live card row joined to
    its base portrait, the exact current state's special, and the
    guild-preferred stash claim. No stats, eligibility, history,
    photo, Discord, or legacy Vault reads, and no image bytes (only
    whether a ready row has any). Every requested id is present in
    the result; a player with no card reports has_card False.

    Precedence matches the live card: placed portrait, then the
    current state's READY special, then the ready base, then the
    stash asset. One deliberate difference from the full card JSON:
    a PENDING special does not hide a usable base/stash head here
    (the profile card still reports pending for polling) -- the
    portrait route already serves the base in that case.
    artwork_kind is the stored assignment, classified from exact
    special evidence for legacy rows, else None.
    """
    ids = list(dict.fromkeys(str(i) for i in discord_ids or [] if str(i)))
    out = {i: {"discord_id": i, "has_card": False, "avatar_url": None,
               "avatar_asset": None, "portrait_version": None,
               "artwork_kind": None} for i in ids}
    if not ids:
        return out
    marks = ",".join("?" * len(ids))
    rows = await _fetchall(
        db_path,
        "SELECT pc.discord_id AS discord_id,"
        " pc.foil_tier AS foil_tier,"
        " pc.artwork_kind AS artwork_kind,"
        " pc.artwork_scene AS artwork_scene,"
        " gp.status AS base_status, gp.updated_at AS base_version,"
        " (gp.image IS NOT NULL) AS base_has_image,"
        " sp.status AS special_status,"
        " sp.updated_at AS special_version,"
        " (sp.image IS NOT NULL) AS special_has_image,"
        " sp.kind AS special_kind, sp.origin AS special_origin,"
        " sp.scene AS special_scene,"
        " (SELECT stash_id FROM stash_avatar_claims"
        "   WHERE discord_id = pc.discord_id"
        "   ORDER BY CASE WHEN guild_id = ? THEN 0 ELSE 1 END"
        "   LIMIT 1) AS stash_id"
        " FROM player_cards pc"
        " LEFT JOIN generated_portraits gp"
        "   ON gp.guild_id = pc.guild_id"
        "  AND gp.discord_id = pc.discord_id"
        " LEFT JOIN player_card_special_portraits sp"
        "   ON sp.guild_id = pc.guild_id"
        "  AND sp.discord_id = pc.discord_id"
        "  AND sp.card_season = pc.card_season"
        "  AND sp.state_version = pc.state_version"
        f" WHERE pc.guild_id = ? AND pc.card_season = ?"
        f" AND pc.discord_id IN ({marks})",
        (str(guild_id), str(guild_id), card_season, *ids),
    )
    for row in rows:
        did = str(row["discord_id"])
        special = None
        if row.get("special_kind") is not None:
            special = {"kind": row["special_kind"],
                       "origin": row.get("special_origin"),
                       "scene": row.get("special_scene"),
                       "status": row.get("special_status")}
        art = _artwork_fields(row.get("artwork_kind"),
                              row.get("artwork_scene"))
        if art["artwork_kind"] is None:
            art = _artwork_fields(*_legacy_artwork(
                int(row.get("foil_tier") or 0), special))
        entry = out[did]
        entry["has_card"] = True
        entry["artwork_kind"] = art["artwork_kind"]
        placed = cards.avatar_asset_path(did)
        if placed:
            entry["avatar_asset"] = placed
        elif (row.get("special_status") == "ready"
              and row.get("special_has_image")):
            entry["avatar_url"] = cards.generated_portrait_url(did)
            entry["portrait_version"] = row.get("special_version")
        elif (row.get("base_status") == "ready"
              and row.get("base_has_image")):
            entry["avatar_url"] = cards.generated_portrait_url(did)
            entry["portrait_version"] = row.get("base_version")
        else:
            entry["avatar_asset"] = cards.stash_avatar_asset_path(
                row.get("stash_id"))
    return out


async def get_player_cards(db_path, guild_id,
                           discord_id: str) -> list[dict]:
    """All of one player's cards in a guild, oldest season first."""
    rows = await _fetchall(
        db_path,
        "SELECT * FROM player_cards"
        " WHERE guild_id = ? AND discord_id = ?"
        " ORDER BY card_season ASC",
        (str(guild_id), discord_id),
    )
    cards_out = [card_to_json(r) for r in rows]
    has_photo = await has_card_photo(db_path, guild_id, discord_id)
    source = await get_card_photo_source(db_path, guild_id, discord_id)
    for card in cards_out:
        card["has_card_photo"] = has_photo
        card["avatar_source"] = source
        await _attach_generated_portrait(db_path, guild_id, card)
        await _apply_stash_asset(db_path, guild_id, card)
    return cards_out


async def count_player_cards(db_path,
                             card_season: str = cards.CARD_SEASON) -> int:
    """How many cards exist for a card-season (serial allocation)."""
    row = await _fetchone(
        db_path,
        "SELECT COUNT(*) AS n FROM player_cards WHERE card_season = ?",
        (card_season,),
    )
    return int((row or {}).get("n") or 0)


async def get_card_by_serial(db_path, serial: str) -> dict | None:
    """A card by its serial (e.g. GGA-S1-0001), or None."""
    card = card_to_json(await _fetchone(
        db_path, "SELECT * FROM player_cards WHERE serial = ?",
        (serial,),
    ))
    if card is not None:
        card["has_card_photo"] = await has_card_photo(
            db_path, card["guild_id"], card["discord_id"])
        card["avatar_source"] = await get_card_photo_source(
            db_path, card["guild_id"], card["discord_id"])
        await _attach_generated_portrait(
            db_path, card["guild_id"], card)
    return await _apply_stash_asset(
        db_path, card["guild_id"] if card else None, card)


async def get_stash_claim(db_path, guild_id, discord_id: str
                          ) -> str | None:
    """Stash avatar id claimed by a player in a guild, or None.

    Falls back to a claim held in another guild — or recorded
    without a guild (manual --assign-stash for a player with no card
    yet): one player holds one stash avatar, whichever guild it was
    recorded under (like placed portraits, which are global per
    Discord id)."""
    row = await _fetchone(
        db_path,
        "SELECT stash_id FROM stash_avatar_claims"
        " WHERE guild_id = ? AND discord_id = ?",
        (str(guild_id), discord_id),
    )
    if row is not None:
        return row.get("stash_id")
    row = await _fetchone(
        db_path,
        "SELECT stash_id FROM stash_avatar_claims"
        " WHERE discord_id = ? LIMIT 1",
        (discord_id,),
    )
    return (row or {}).get("stash_id")


async def _claim_stash_in_tx(con, guild_id, discord_id: str
                             ) -> str | None:
    """Claim the lowest-numbered unclaimed stash avatar, inside an
    open BEGIN IMMEDIATE transaction (the caller commits).

    Returns the stash id — an existing claim is returned as-is — or
    None when the player has a placed portrait or the stash is empty.
    Minting must never fail because the stash ran out.
    """
    if cards.avatar_asset_path(discord_id) is not None:
        return None
    cur = await con.execute(
        "SELECT stash_id FROM stash_avatar_claims"
        " WHERE guild_id = ? AND discord_id = ?",
        (str(guild_id), discord_id))
    row = await cur.fetchone()
    if row is not None:
        return row[0]
    # A claim held in another guild (or recorded guild-less) is the
    # player's stash avatar everywhere — one avatar per player.
    cur = await con.execute(
        "SELECT stash_id FROM stash_avatar_claims"
        " WHERE discord_id = ? LIMIT 1",
        (discord_id,))
    row = await cur.fetchone()
    if row is not None:
        return row[0]
    cur = await con.execute("SELECT stash_id FROM stash_avatar_claims")
    claimed = {r[0] for r in await cur.fetchall()}
    for sid in cards.STASH_AVATAR_IDS:
        if sid not in claimed:
            await con.execute(
                "INSERT INTO stash_avatar_claims"
                " (stash_id, guild_id, discord_id, claimed_at)"
                " VALUES (?,?,?,?)",
                (sid, str(guild_id), discord_id, utcnow_iso()))
            return sid
    return None


async def claim_stash_avatar(db_path, guild_id, discord_id: str
                             ) -> str | None:
    """Claim a stash avatar for a player (or return their existing
    claim). Atomic — the BEGIN IMMEDIATE transaction serializes
    concurrent mints. None when the player has a placed portrait or
    the stash is empty."""
    async with _connect(db_path) as con:
        con.row_factory = aiosqlite.Row
        await con.execute("BEGIN IMMEDIATE")
        try:
            sid = await _claim_stash_in_tx(con, guild_id, discord_id)
            await con.execute("COMMIT")
        except Exception:
            await con.execute("ROLLBACK")
            raise
        return sid


async def record_stash_claim(db_path, guild_id, discord_id: str,
                             stash_id: str) -> bool:
    """Record a manual stash assignment (e.g. --assign-stash) in the
    claims table. False when the stash id is already claimed by
    someone else — the caller must refuse the assignment — or the id
    is not one of the 45. True when recorded (or already recorded
    for this player)."""
    sid = str(stash_id or "").strip()
    if sid not in cards.STASH_AVATAR_IDS:
        return False
    existing = await _fetchone(
        db_path,
        "SELECT guild_id, discord_id FROM stash_avatar_claims"
        " WHERE stash_id = ?",
        (sid,),
    )
    if existing is not None:
        # Same player, any guild: already theirs (idempotent).
        return str(existing.get("discord_id")) == str(discord_id)
    try:
        await _execute(
            db_path,
            "INSERT INTO stash_avatar_claims"
            " (stash_id, guild_id, discord_id, claimed_at)"
            " VALUES (?,?,?,?)",
            (sid, str(guild_id), discord_id, utcnow_iso()),
        )
    except sqlite3.IntegrityError:
        return False
    return True


async def set_card_hide_stats(db_path, guild_id, discord_id: str,
                              value: bool,
                              card_season: str = cards.CARD_SEASON
                              ) -> dict | None:
    """Set a card's hide_stats flag (1 hides the card BACK from other
    players; the front is always visible). Returns the card, or None
    when the player has none."""
    card = await get_player_card(db_path, guild_id, discord_id,
                                 card_season)
    if card is None:
        return None
    await _execute(
        db_path,
        "UPDATE player_cards SET hide_stats = ?, updated_at = ?"
        " WHERE guild_id = ? AND discord_id = ? AND card_season = ?",
        (1 if value else 0, utcnow_iso(), str(guild_id), discord_id,
         card_season),
    )
    return await get_player_card(db_path, guild_id, discord_id,
                                 card_season)


async def compute_card_rarity(db_path, guild_id,
                              discord_id: str) -> str:
    """A player's rarity from their Alpenglow finishes.

    Reads season_points only — the only finishes the app can verify.
    Wins in Golf+ itself (e.g. Alumec's Cliffs win) are NOT in this
    table; they belong on the card as a featured round instead.
    Major-win Epic is deferred (tournaments carry no major flag yet),
    so Epic here is 2+ wins in one card season only. Rare is a win,
    or 5+ top-10 finishes in one card season (Cayden, 2026-12-09).

    ONE CARD SEASON (Cayden, 2026-12-09): the 3 overlapping league
    seasons (ProTour, GGAccessible, GGA Teams) count as ONE season
    for the card, so wins and top-10s aggregate across ALL of the
    player's finishes — no per-league-season grouping, no date
    filter; every current finish counts toward the S1 card. Split
    across CARD seasons (S1 vs S2) does NOT count — that scoping
    lives in rarity_for_finishes' per-card-season lists, and only
    matters once S2 cards exist.
    """
    rows = await _fetchall(
        db_path,
        "SELECT sp.position FROM season_points sp"
        " JOIN seasons s ON s.id = sp.season_id"
        " WHERE s.guild_id = ? AND sp.player_discord_id = ?",
        (str(guild_id), discord_id),
    )
    if not rows:
        return "common"
    best = min(r["position"] for r in rows)
    wins = sum(1 for r in rows if r["position"] == 1)
    top10s = sum(1 for r in rows if r["position"] <= 10)
    champion = False
    for season in await list_seasons(db_path, str(guild_id)):
        if season.get("status") != "completed":
            continue
        standings = await get_season_standings(db_path, season["id"])
        if standings and standings[0].get("discord_id") == discord_id:
            champion = True
            break
    return cards.rarity_for_finishes(best, [wins], champion, [top10s])


async def mint_player_card(db_path, guild_id, discord_id: str,
                           golfplus_username: str, stats=None,
                           featured=None, card_season: str = cards.CARD_SEASON
                           ) -> tuple[dict, bool]:
    """Mint a card, or return the existing one (idempotent).

    Returns (card, created). Serial allocation runs inside one
    BEGIN IMMEDIATE transaction, so two concurrent mints cannot take
    the same serial; the UNIQUE constraints are the backstop — on a
    conflict the existing card is returned instead of an error.
    ``stats`` is the Golf+ snapshot dict (or a partial one when Golf+
    was unreachable); ``featured`` is a validated featured-round dict
    or None. Rarity is computed from season_points at mint time.
    """
    guild_id = str(guild_id)
    rarity = await compute_card_rarity(db_path, guild_id, discord_id)
    # Foil tier (Cayden, 2026-12-10 14:41 MST): rolled once at
    # mint from the rarity odds table. The card never re-rolls its
    # tier except when rarity is re-determined. The tier also
    # lifts the DISPLAYED rarity (base + tier, capped at Mythic);
    # the stored rarity stays the base.
    foil_tier = cards.roll_foil_tier(rarity)
    # Assigned once, here: T3/T4 one full-art scene, else normal.
    # A mint opens no re-pull, so no championship bonus is possible.
    artwork_kind, artwork_scene = cards.assign_artwork(foil_tier)
    if featured is not None:
        featured = cards.validate_featured(featured)
    traits = cards.avatar_traits(discord_id)
    # Portrait features are chosen AT RANDOM at mint time (Cayden,
    # 2026-12-09) — never seeded from the Discord id, never from real
    # traits — and stored, so the same card never re-rolls its face.
    features = cards.random_avatar_features()
    now = utcnow_iso()
    async with _connect(db_path) as con:
        con.row_factory = aiosqlite.Row
        await con.execute("BEGIN IMMEDIATE")
        try:
            async with con.execute(
                "SELECT * FROM player_cards"
                " WHERE guild_id = ? AND discord_id = ? AND card_season = ?",
                (guild_id, discord_id, card_season),
            ) as cur:
                row = await cur.fetchone()
            if row is not None:
                # A card minted before stash auto-assign (Cayden,
                # 2026-12-09) claims on re-mint / Refresh — same
                # serial, same card, now with a stash avatar unless
                # it already has a placed portrait.
                await _claim_stash_in_tx(con, guild_id, discord_id)
                await con.execute("COMMIT")
                existing = await get_player_card(
                    db_path, guild_id, discord_id, card_season)
                if existing is None:
                    return card_to_json(dict(row)), False
                return existing, False
            async with con.execute(
                "SELECT serial FROM player_cards WHERE card_season = ?",
                (card_season,),
            ) as cur:
                taken = [dict(r)["serial"] for r in await cur.fetchall()]
            used = set()
            for serial in taken:
                try:
                    used.add(int(str(serial).rsplit("-", 1)[1]))
                except (ValueError, IndexError):
                    continue
            serial = cards.format_serial(card_season, max(used) + 1
                                         if used else 1)
            await con.execute(
                "INSERT INTO player_cards"
                " (guild_id, discord_id, golfplus_username, card_season,"
                " serial, rarity, foil_tier, edition, minted_at, stats_json,"
                " featured_json, avatar_traits_json, avatar_features_json,"
                " artwork_kind, artwork_scene, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (guild_id, discord_id, golfplus_username, card_season,
                 serial, rarity, foil_tier, "1/1", now,
                 json.dumps(stats) if stats is not None else None,
                 json.dumps(featured) if featured is not None else None,
                 json.dumps(traits), json.dumps(features),
                 artwork_kind, artwork_scene, now),
            )
            # Stash auto-assign (Cayden, 2026-12-09): everyone gets a
            # random avatar at mint — claimed in the same transaction
            # as the card, so two concurrent mints can't take the
            # same stash id. A placed portrait skips the claim; an
            # empty stash leaves the placeholder (mint never fails).
            await _claim_stash_in_tx(con, guild_id, discord_id)
            await con.commit()
        except sqlite3.IntegrityError:
            await con.execute("ROLLBACK")
            existing = await get_player_card(db_path, guild_id, discord_id,
                                             card_season)
            if existing is not None:
                return existing, False
            raise
    card = await get_player_card(db_path, guild_id, discord_id,
                                 card_season)
    return card, True


async def refresh_card_rarity(db_path, guild_id, discord_id: str,
                              card_season: str = cards.CARD_SEASON
                              ) -> dict | None:
    """Recompute a card's rarity in place (same serial, updated_at
    bumped). Returns the card, or None when the player has none."""
    card = await get_player_card(db_path, guild_id, discord_id,
                                 card_season)
    if card is None:
        return None
    rarity = await compute_card_rarity(db_path, guild_id, discord_id)
    # Compare BASE rarities: card["rarity"] is the BLENDED display
    # rarity (base + foil tier), so comparing the computed base
    # against it would fire a spurious "upgrade" whenever the card
    # has any foil at all.
    if rarity != card["base_rarity"]:
        # History first (Cayden, 2026-12-10): the version BEFORE the
        # change is saved as its own copy, so the old card survives
        # for collections. Snapshot before the UPDATE, never after —
        # the saved version carries the OLD stats/rarity/featured/
        # portrait reference. A history failure must never block the
        # ladder upgrade itself, so the snapshot is best-effort here:
        # unlike the Cayden-only regen (whose unguarded snapshot
        # aborts the regen on failure), this path is automatic and
        # routine, and the rarity update still lands.
        try:
            await snapshot_card_version(db_path, guild_id, discord_id,
                                        "rarity_upgrade", card_season)
        except Exception:
            pass
        # Foil tier is re-determined with the new rarity (Cayden,
        # 2026-12-10 14:41 MST): a fresh roll from the tier odds
        # table — a card can gain, lose, or change foil tier when
        # its rarity moves.
        foil_tier = cards.roll_foil_tier(rarity)
        # Assigned artwork for the ladder state.
        # A ladder move is automatic, not a new pull, so an exact
        # assignment the new tier can still wear CARRIES: a recorded
        # championship venue to any foil tier, a recorded full-art
        # scene only to T3/T4 (same scene, never a re-roll). Anything
        # else -- normal, unknown legacy, championship landing
        # non-foil, full art landing T1/T2 -- is assigned fresh for
        # the new tier (T3/T4 one scene, else normal), so the new
        # state always has a known assignment and no legacy scene
        # is guessed. Stats never move on the ladder.
        old_kind = card.get("artwork_kind")
        old_scene = card.get("artwork_scene")
        if ((old_kind == "championship" and old_scene
             and foil_tier >= 1)
                or (old_kind == "full_art" and old_scene
                    and foil_tier >= 3)):
            artwork_kind, artwork_scene = old_kind, old_scene
        else:
            artwork_kind, artwork_scene = cards.assign_artwork(foil_tier)
        # A ladder change is a genuine new card state, so
        # state_version bumps (no pack was opened).
        await _execute(
            db_path,
            "UPDATE player_cards SET rarity = ?, foil_tier = ?,"
            " artwork_kind = ?, artwork_scene = ?,"
            " state_version = state_version + 1, updated_at = ?"
            " WHERE guild_id = ? AND discord_id = ? AND card_season = ?",
            (rarity, foil_tier, artwork_kind, artwork_scene,
             utcnow_iso(), str(guild_id), discord_id, card_season),
        )
        new_card = await get_player_card(db_path, guild_id, discord_id,
                                         card_season)
        # Copy the graphic only when the exact assignment carried
        # and it is ready (no regeneration -- T3 art on a T4 ladder
        # move lacks the T4 textures until remade). A carried
        # assignment whose art was pending/failed/missing has no
        # special row on the new state, so the API can complete the
        # exact art; a fresh T3/T4 assignment likewise starts its
        # own pull-art generation there.
        special = await get_special_portrait(
            db_path, guild_id, discord_id, card_season,
            int(card.get("state_version") or 1))
        if (special is not None and special.get("status") == "ready"
                and special.get("image")
                and special.get("kind") == artwork_kind
                and special.get("scene") == artwork_scene
                and artwork_kind in ("championship", "full_art")):
            await save_special_portrait(
                db_path, guild_id, discord_id, card_season,
                int(new_card.get("state_version") or 1),
                artwork_kind, special["image"],
                special.get("content_type") or "image/png",
                artwork_scene, origin="ladder_carry")
        card = await get_player_card(db_path, guild_id, discord_id,
                                     card_season) or new_card
    return card


async def refresh_card_rarities_for_players(db_path, guild_id,
                                            discord_ids) -> int:
    """Refresh rarities for several players; one player's failure never
    stops the others. Returns how many cards changed rarity."""
    changed = 0
    for discord_id in discord_ids or []:
        try:
            before = await get_player_card(db_path, guild_id, discord_id)
            if before is None:
                continue
            after = await refresh_card_rarity(db_path, guild_id,
                                              discord_id)
            # BASE rarities: the JSON "rarity" is the blended
            # display value, which can move on a foil re-roll
            # alone — only a base change counts here.
            if (after is not None
                    and after["base_rarity"] != before["base_rarity"]):
                changed += 1
        except Exception:
            continue
    return changed


async def set_card_featured(db_path, guild_id, discord_id: str,
                            featured, card_season: str = cards.CARD_SEASON
                            ) -> dict | None:
    """Set (or, with None, clear) a card's featured round.

    The correction path for featured rounds (Cayden 2026-10-18: an
    editing option must exist for everything we set). Returns the card,
    or None when the player has none.
    """
    if featured is not None:
        featured = cards.validate_featured(featured)
    card = await get_player_card(db_path, guild_id, discord_id,
                                 card_season)
    if card is None:
        return None
    await _execute(
        db_path,
        "UPDATE player_cards SET featured_json = ?, updated_at = ?"
        " WHERE guild_id = ? AND discord_id = ? AND card_season = ?",
        (json.dumps(featured) if featured is not None else None,
         utcnow_iso(), str(guild_id), discord_id, card_season),
    )
    card = await get_player_card(db_path, guild_id, discord_id,
                                 card_season)
    return card



async def fill_card_stats(db_path, guild_id, discord_id: str,
                          stats: dict,
                          card_season: str = cards.CARD_SEASON
                          ) -> tuple[dict | None, bool]:
    """Fill in a card's stats snapshot — only when it is partial.

    A full snapshot is locked for the season and never overwritten;
    a partial/faulty one (minted while Golf+ was unreachable) gets
    completed by the first full fetch and locks then. A partial
    repair payload never replaces anything. Returns (card, filled).
    """
    card = await get_player_card(db_path, guild_id, discord_id,
                                 card_season)
    if card is None:
        return None, False
    if not cards.is_partial(card.get("stats")) or cards.is_partial(stats):
        return card, False
    await _execute(
        db_path,
        "UPDATE player_cards SET stats_json = ?, updated_at = ?"
        " WHERE guild_id = ? AND discord_id = ? AND card_season = ?",
        (json.dumps(stats), utcnow_iso(), str(guild_id), discord_id,
         card_season),
    )
    card = await get_player_card(db_path, guild_id, discord_id,
                                 card_season)
    return card, True


async def regenerate_card_stats(db_path, guild_id, discord_id: str,
                                stats: dict | None = None,
                                card_season: str = cards.CARD_SEASON,
                                pack_multiplier: float = 1.0,
                                reroll_source: str = "regen",
                                championship_scene: str | None = None
                                ) -> dict | None:
    """Re-roll a card state: base rarity from current season points,
    foil tier, and assigned artwork -- same serial, same card.

    Season stats are LOCKED (Cayden, 2026-12-11), enforced here
    centrally whatever the caller passes: a complete snapshot is
    never replaced (the API does not even fetch Golf+ for one), and
    ``stats`` is used only to repair a partial/faulty snapshot with
    a complete one, which then locks. The base portrait, stored features, stash
    claim and featured round are untouched. Returns the card, or
    None when the player has none.

    ``pack_multiplier`` is the pack tier's foil-odds multiplier
    (Bunker 1x ... Ace 20.25x; no pack guarantees a foil). The
    Cayden-only regen rolls at 1x and opens no pack; only a re-pull
    passes a higher multiplier, for the tier actually opened.
    ``championship_scene`` is a re-pull 1-in-5 bonus the API rolled
    and picked before the pull: it applies only when the pull lands
    a foil, overriding full art/normal, and is stored as the state's
    assignment whether generation later succeeds or not. Without
    it T3/T4 is assigned one full-art scene, T0/T1/T2 normal.

    Every re-roll is a new state (state_version bumps), so a
    previous pull's special portrait can never carry into it."""
    card = await get_player_card(db_path, guild_id, discord_id,
                                 card_season)
    if card is None:
        return None
    locked = card.get("stats")
    if cards.is_partial(locked) and not cards.is_partial(stats):
        locked = stats  # the one faulty-snapshot repair
    rarity = await compute_card_rarity(db_path, guild_id, discord_id)
    foil_tier = cards.roll_foil_tier(rarity,
                                     pack_multiplier=pack_multiplier)
    artwork_kind, artwork_scene = cards.assign_artwork(
        foil_tier,
        championship_scene if reroll_source == "repull" else None)
    await _execute(
        db_path,
        "UPDATE player_cards SET stats_json = ?, rarity = ?,"
        " foil_tier = ?, artwork_kind = ?, artwork_scene = ?,"
        " state_version = state_version + 1, updated_at = ?"
        " WHERE guild_id = ? AND discord_id = ? AND card_season = ?",
        (json.dumps(locked) if locked is not None else None,
         rarity, foil_tier, artwork_kind, artwork_scene, utcnow_iso(),
         str(guild_id), discord_id, card_season),
    )
    card = await get_player_card(db_path, guild_id, discord_id,
                                 card_season)
    return card

async def count_card_regenerations_this_season(
        db_path, guild_id, discord_id: str,
        card_season: str = cards.CARD_SEASON) -> int:
    """How many full card regenerations Cayden already used for this
    player in this card season. The first one is free (included);
    additional ones are charged — there is no cap (Cayden,
    2026-12-10 13:15 MST)."""
    row = await _fetchone(
        db_path,
        "SELECT COUNT(*) AS n FROM card_regenerations"
        " WHERE guild_id = ? AND discord_id = ? AND card_season = ?",
        (str(guild_id), discord_id, card_season),
    )
    return int(row["n"]) if row else 0


async def record_card_regeneration(db_path, guild_id, discord_id: str,
                                   card_season: str = cards.CARD_SEASON,
                                   cost_charged: int = 0) -> bool:
    """Record a full card regeneration — one row per regen. The
    first regen in a card season is free (cost_charged 0); additional
    ones carry the price that was charged. Always returns True: with
    no season cap there is nothing to refuse, and the autoincrement
    id means concurrent attempts simply record two rows."""
    await _execute(
        db_path,
        "INSERT INTO card_regenerations"
        " (guild_id, discord_id, card_season, cost_charged,"
        " regenerated_at)"
        " VALUES (?,?,?,?,?)",
        (str(guild_id), discord_id, card_season, int(cost_charged),
         utcnow_iso()),
    )
    return True


async def count_free_repulls_available(db_path, guild_id,
                                       discord_id: str) -> int:
    """How many free card re-pulls the player has right now
    (Cayden, 2026-12-10 10:39 MST): 1 free re-roll per tournament,
    no stacking.

    A free re-roll is available for every tournament the player is
    REGISTERED in while that tournament is still active
    (registration_open / in_progress) and no used grant row exists
    for it. An unused grant expires when its tournament ends — it
    was never banked anywhere, so nothing carries across
    tournaments and nothing accumulates: "use it or lose it".
    Paid re-pulls (beyond the free one per tournament) are not
    counted here — they cost cards.CARD_REPULL_COST_CREDITS each.
    """
    rows = await _fetchall(
        db_path,
        "SELECT t.id AS tid FROM tournaments t"
        " JOIN registrations r ON r.tournament_id = t.id"
        " WHERE t.guild_id = ? AND r.player_discord_id = ?"
        " AND t.status IN ('registration_open', 'in_progress')"
        " AND NOT EXISTS (SELECT 1 FROM card_repull_grants g"
        "  WHERE g.guild_id = t.guild_id AND g.discord_id = ?"
        "  AND g.tournament_id = t.id AND g.used_at IS NOT NULL)",
        (str(guild_id), discord_id, discord_id),
    )
    return len(rows)


async def consume_free_repull_grant(db_path, guild_id,
                                    discord_id: str) -> int | None:
    """Consume one free re-pull grant for the player — the lowest-id
    active tournament they are registered in without a used grant
    — and return that tournament id, or None when no free grant is
    available. Runs in one BEGIN IMMEDIATE transaction, so two
    concurrent re-pulls cannot consume the same grant. Call only
    AFTER the re-pull has succeeded (a partial-repair Golf+
    failure consumes nothing)."""
    async with _connect(db_path) as con:
        con.row_factory = aiosqlite.Row
        await con.execute("BEGIN IMMEDIATE")
        try:
            async with con.execute(
                "SELECT t.id AS tid FROM tournaments t"
                " JOIN registrations r ON r.tournament_id = t.id"
                " WHERE t.guild_id = ? AND r.player_discord_id = ?"
                " AND t.status IN ('registration_open', 'in_progress')"
                " AND NOT EXISTS (SELECT 1 FROM card_repull_grants g"
                "  WHERE g.guild_id = t.guild_id AND g.discord_id = ?"
                "  AND g.tournament_id = t.id AND g.used_at IS NOT NULL)"
                " ORDER BY t.id ASC LIMIT 1",
                (str(guild_id), discord_id, discord_id),
            ) as cur:
                row = await cur.fetchone()
            if row is None:
                await con.execute("ROLLBACK")
                return None
            tid = int(row["tid"])
            await con.execute(
                "INSERT INTO card_repull_grants"
                " (guild_id, discord_id, tournament_id, used_at)"
                " VALUES (?,?,?,?)"
                " ON CONFLICT(guild_id, discord_id, tournament_id)"
                " DO UPDATE SET used_at=excluded.used_at",
                (str(guild_id), discord_id, tid, utcnow_iso()),
            )
            await con.commit()
            return tid
        except Exception:
            await con.execute("ROLLBACK")
            raise


async def snapshot_card_version(db_path, guild_id, discord_id: str,
                                reason: str,
                                card_season: str = cards.CARD_SEASON
                                ) -> int | None:
    """Save the card's CURRENT version to the history BEFORE it is
    changed (Cayden, 2026-12-10: every version before a change is
    saved as its own copy, so old cards survive for collections).

    Shared by every change path — the Cayden-only regen calls it
    before the re-roll, and the automatic rarity
    upgrade calls it (reason 'rarity_upgrade') before writing the
    new rarity. Returns the history row id, or
    None when the player has no card (nothing to snapshot). The
    portrait is referenced, not copied: portrait_version is the
    generated portrait's updated_at when one is ready, and
    avatar_asset is the placed / stash asset path — together they
    say which portrait the saved version had."""
    card = await get_player_card(db_path, guild_id, discord_id,
                                 card_season)
    if card is None:
        return None
    # The portrait this state actually showed: its special when it
    # has one, else the base (get_player_card already resolved it).
    portrait_version = (
        card.get("portrait_version")
        if card.get("portrait_status") == "ready" else None)
    lastrowid, _ = await _execute(
        db_path,
        "INSERT INTO player_card_versions"
        " (guild_id, discord_id, card_season, serial, stats_json,"
        " rarity, foil_tier, featured_json, portrait_version, avatar_asset,"
        " state_version, artwork_kind, artwork_scene, reason, saved_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (str(guild_id), discord_id, card_season, card["serial"],
         json.dumps(card.get("stats"))
         if card.get("stats") is not None else None,
         # The snapshot stores the BASE rarity + foil tier (the
         # display recomputes the blend from those two); card
         # ["rarity"] is the blended display value, never stored.
         card["base_rarity"], int(card.get("foil_tier") or 0),
         json.dumps(card.get("featured"))
         if card.get("featured") is not None else None,
         portrait_version, card.get("avatar_asset"),
         int(card.get("state_version") or 1),
         card.get("artwork_kind"), card.get("artwork_scene"), reason,
         utcnow_iso()),
    )
    return lastrowid


async def list_card_versions(db_path, guild_id, discord_id: str,
                             card_season: str = cards.CARD_SEASON
                             ) -> list[dict]:
    """Saved pre-change versions of a card, oldest first — the
    collection archive. Each row carries the version's stats,
    rarity, featured round, portrait reference, reason, and when
    it was saved."""
    rows = await _fetchall(
        db_path,
        "SELECT id, guild_id, discord_id, card_season, serial,"
        " stats_json, rarity, foil_tier, featured_json, portrait_version,"
        " avatar_asset, state_version, artwork_kind, artwork_scene,"
        " reason, saved_at FROM player_card_versions"
        " WHERE guild_id = ? AND discord_id = ? AND card_season = ?"
        " ORDER BY saved_at ASC, id ASC",
        (str(guild_id), discord_id, card_season),
    )
    out = []
    for row in rows:
        row = dict(row)
        row["foil_tier"] = int(row.get("foil_tier") or 0)
        try:
            row["stats"] = (json.loads(row.pop("stats_json"))
                            if row.get("stats_json") else None)
        except (ValueError, TypeError):
            row["stats"] = None
        try:
            row["featured"] = (json.loads(row.pop("featured_json"))
                               if row.get("featured_json") else None)
        except (ValueError, TypeError):
            row["featured"] = None
        out.append(row)
    return out

async def set_timezone(db_path, discord_id: str, tz_name: str | None) -> None:
    """Store a player's IANA timezone (e.g. 'America/Denver')."""
    await _execute(
        db_path,
        "UPDATE players SET timezone = ? WHERE discord_id = ?",
        (tz_name, discord_id),
    )


# Cayden 2026-10-12: nobody is blocked for not setting a timezone —
# unset means Eastern (America/New_York, DST-aware) everywhere a
# timezone is needed to parse or display times.
DEFAULT_TIMEZONE = "America/New_York"


async def get_timezone(db_path, discord_id: str) -> str | None:
    """A player's stored IANA timezone, or None when never set."""
    row = await _fetchone(
        db_path, "SELECT timezone FROM players WHERE discord_id = ?",
        (discord_id,),
    )
    return (row or {}).get("timezone") or None


async def get_timezone_or_default(db_path, discord_id: str) -> str:
    """The player's timezone, or DEFAULT_TIMEZONE when never set."""
    return await get_timezone(db_path, discord_id) or DEFAULT_TIMEZONE


async def list_players(db_path) -> list[dict]:
    """All registered players, for the admin player list. Ordered by name."""
    return await _fetchall(
        db_path,
        "SELECT discord_id, display_name, golfplus_handle FROM players"
        " ORDER BY display_name ASC",
    )


async def delete_player_data(db_path, discord_id: str) -> dict:
    """Permanently erase one player's personal data (account deletion).

    Deletes every row where the user is the subject:
      players, local_credentials, devices, notification_prefs, push_outbox,
      registrations, team_members, tee_time_players, join_requests,
      scorecards, season_points, casual_tee_time_players,
      altshot_team_members, matchplay_side_members, matchplay_records,
      hole_shots (via the deleted scorecards).
    altshot_teams.player1_discord_id is SET NULL (the column is nullable and
    the team row is shared with the other teammates).

    Deliberately LEFT intact (documented here so nobody "fixes" it later):
      tournaments, tee_times, teams, casual/altshot/matchplay tee times and
      their scores, seasons, season_tournaments, matches (shared tournament
      history that also belongs to the opponent), side_quests, boards,
      outbox, tournament_leaders, leaderboard_snapshots, push_sent_log,
      team_name_registry, and all created_by / submitted_by / verified_by /
      reported_by / decided_by / logged_by audit columns. Some of those
      audit columns are NOT NULL; they identify shared community entities,
      not the deleted user as personal data.
    """
    tables = [
        ("players", "discord_id"),
        ("local_credentials", "player_key"),
        ("devices", "discord_id"),
        ("notification_prefs", "discord_id"),
        ("push_outbox", "discord_id"),
        ("registrations", "player_discord_id"),
        ("team_members", "player_discord_id"),
        ("tee_time_players", "player_discord_id"),
        ("join_requests", "player_discord_id"),
        ("scorecards", "player_discord_id"),
        ("season_points", "player_discord_id"),
        ("casual_tee_time_players", "discord_id"),
        ("altshot_team_members", "discord_id"),
        ("matchplay_side_members", "discord_id"),
        ("matchplay_records", "discord_id"),
    ]
    deleted: dict[str, int] = {}
    # hole_shots belong to the player's scorecards (no player key of its
    # own) — remove them BEFORE the scorecards rows disappear below.
    _, n = await _execute(
        db_path,
        "DELETE FROM hole_shots WHERE scorecard_id IN"
        " (SELECT id FROM scorecards WHERE player_discord_id = ?)",
        (discord_id,),
    )
    deleted["hole_shots"] = n
    for table, col in tables:
        _, n = await _execute(
            db_path, f"DELETE FROM {table} WHERE {col} = ?", (discord_id,))
        deleted[table] = n
    _, n = await _execute(
        db_path,
        "UPDATE altshot_teams SET player1_discord_id = NULL"
        " WHERE player1_discord_id = ?",
        (discord_id,),
    )
    deleted["altshot_teams.player1_discord_id_nulled"] = n
    return {"discord_id": discord_id, "deleted": deleted}


# ------------------------------------------------------- local credentials
# Email+password accounts (alternative to Discord OAuth). Each account owns a
# synthetic identity "local:<32 hex>" stored as players.discord_id so every
# scorecard / season-points / crew-list query works unchanged.


async def create_local_user(db_path, email: str, password_hash: str,
                            player_key: str, display_name: str) -> None:
    """Insert local_credentials + matching players row, atomically.

    Email pre-lowercased. Raises on duplicate email or player_key."""
    async with _connect(db_path) as con:
        await con.execute(
            "INSERT INTO local_credentials (email, password_hash, player_key,"
            " display_name, created_at) VALUES (?,?,?,?,?)",
            (email, password_hash, player_key, display_name, utcnow_iso()),
        )
        await con.execute(
            "INSERT INTO players (discord_id, display_name) VALUES (?, ?)",
            (player_key, display_name),
        )
        await con.commit()


async def get_local_credential_by_email(db_path, email: str) -> dict | None:
    return await _fetchone(
        db_path, "SELECT * FROM local_credentials WHERE email = ?",
        (email.strip().lower(),),
    )


async def get_local_credential_by_key(db_path, player_key: str) -> dict | None:
    return await _fetchone(
        db_path, "SELECT * FROM local_credentials WHERE player_key = ?",
        (player_key,),
    )


async def list_local_credentials(db_path) -> list[dict]:
    """player_key, email, display_name, is_admin for all local accounts."""
    return await _fetchall(
        db_path,
        "SELECT player_key, email, display_name, is_admin"
        " FROM local_credentials",
    )


async def set_local_admin(db_path, player_key: str, is_admin: bool) -> bool:
    """Grant/revoke the local admin flag. Returns False when unknown key."""
    _, n = await _execute(
        db_path,
        "UPDATE local_credentials SET is_admin = ? WHERE player_key = ?",
        (1 if is_admin else 0, player_key),
    )
    return n == 1


async def set_local_password_hash(db_path, player_key: str,
                                  password_hash: str) -> bool:
    """Replace the stored bcrypt hash (password reset)."""
    _, n = await _execute(
        db_path,
        "UPDATE local_credentials SET password_hash = ? WHERE player_key = ?",
        (password_hash, player_key),
    )
    return n == 1


# ------------------------------------------------------------- registrations
async def register_player(db_path, tournament_id, discord_id) -> bool:
    """Returns True if this is a new registration, False if already registered."""
    _, rowcount = await _execute(
        db_path,
        "INSERT OR IGNORE INTO registrations (tournament_id, player_discord_id,"
        " registered_at) VALUES (?,?,?)",
        (tournament_id, discord_id, utcnow_iso()),
    )
    return rowcount == 1


async def unregister_player(db_path, tournament_id, discord_id) -> bool:
    _, rowcount = await _execute(
        db_path,
        "DELETE FROM registrations WHERE tournament_id = ? AND player_discord_id = ?",
        (tournament_id, discord_id),
    )
    return rowcount > 0


async def is_registered(db_path, tournament_id, discord_id) -> bool:
    row = await _fetchone(
        db_path,
        "SELECT 1 FROM registrations WHERE tournament_id = ? AND player_discord_id = ?",
        (tournament_id, discord_id),
    )
    return row is not None


async def get_roster(db_path, tournament_id) -> list[dict]:
    return await _fetchall(
        db_path,
        "SELECT r.player_discord_id AS discord_id,"
        " COALESCE(p.display_name, r.player_discord_id) AS display_name,"
        " p.golfplus_handle,"
        " r.registered_at FROM registrations r"
        " LEFT JOIN players p ON p.discord_id = r.player_discord_id"
        " WHERE r.tournament_id = ? ORDER BY r.registered_at ASC",
        (tournament_id,),
    )


async def get_tournament_players(db_path, tournament_id) -> list[dict]:
    """Every player account with a Golf+ username, flagged registered or not
    for the given tournament. Registered players first, then alphabetical
    by handle (case-insensitive)."""
    return await _fetchall(
        db_path,
        "SELECT p.discord_id, p.display_name, p.golfplus_handle,"
        " CASE WHEN r.tournament_id IS NOT NULL THEN 1 ELSE 0 END"
        " AS registered,"
        " r.registered_at FROM players p"
        " LEFT JOIN registrations r ON r.player_discord_id = p.discord_id"
        " AND r.tournament_id = ?"
        " WHERE p.golfplus_handle IS NOT NULL AND p.golfplus_handle != ''"
        " ORDER BY registered DESC, p.golfplus_handle COLLATE NOCASE ASC",
        (tournament_id,),
    )


# --------------------------------------------------------------------- teams
async def create_team(db_path, tournament_id, name, created_by,
                      partner_name: str | None = None) -> int:
    lastrowid, _ = await _execute(
        db_path,
        "INSERT INTO teams (tournament_id, name, created_by, partner_name)"
        " VALUES (?,?,?,?)",
        (tournament_id, name, created_by, partner_name),
    )
    return lastrowid


async def get_team(db_path, team_id) -> dict | None:
    return await _fetchone(db_path, "SELECT * FROM teams WHERE id = ?", (team_id,))


async def get_team_by_name(db_path, tournament_id, name) -> dict | None:
    return await _fetchone(
        db_path,
        "SELECT * FROM teams WHERE tournament_id = ? AND name = ? COLLATE NOCASE",
        (tournament_id, name),
    )


async def get_teams(db_path, tournament_id) -> list[dict]:
    return await _fetchall(
        db_path, "SELECT * FROM teams WHERE tournament_id = ? ORDER BY name ASC",
        (tournament_id,),
    )


async def add_team_member(db_path, team_id, discord_id) -> bool:
    _, rowcount = await _execute(
        db_path,
        "INSERT OR IGNORE INTO team_members (team_id, player_discord_id) VALUES (?,?)",
        (team_id, discord_id),
    )
    return rowcount == 1


async def remove_team_member(db_path, team_id, discord_id) -> bool:
    _, rowcount = await _execute(
        db_path,
        "DELETE FROM team_members WHERE team_id = ? AND player_discord_id = ?",
        (team_id, discord_id),
    )
    return rowcount > 0


async def get_team_members(db_path, team_id) -> list[dict]:
    return await _fetchall(
        db_path,
        "SELECT tm.player_discord_id AS discord_id,"
        " COALESCE(p.display_name, tm.player_discord_id) AS display_name"
        " FROM team_members tm LEFT JOIN players p ON p.discord_id = tm.player_discord_id"
        " WHERE tm.team_id = ? ORDER BY tm.player_discord_id ASC",
        (team_id,),
    )


async def get_player_teams(db_path, tournament_id, discord_id) -> list[dict]:
    return await _fetchall(
        db_path,
        "SELECT t.* FROM teams t JOIN team_members tm ON tm.team_id = t.id"
        " WHERE t.tournament_id = ? AND tm.player_discord_id = ?",
        (tournament_id, discord_id),
    )


def _pair_key(discord_ids: list[str],
              partner_name: str | None) -> tuple[tuple[str, ...], str]:
    """Normalized identity of a 2-player pairing for uniqueness checks."""
    return (tuple(sorted(discord_ids)), (partner_name or "").strip().lower())


async def find_team_by_pair(db_path, tournament_id, discord_ids: list[str],
                            partner_name: str | None = None,
                            exclude_team_id=None) -> dict | None:
    """The existing team with the same pairing, if any.

    Cayden's rule: the same two players can't form a second team in a
    tournament — the pairing itself is unique (not just the name). Either
    player may still team up with someone else.
    """
    want = _pair_key(discord_ids, partner_name)
    for team in await get_teams(db_path, tournament_id):
        if exclude_team_id is not None and team["id"] == exclude_team_id:
            continue
        members = await get_team_members(db_path, team["id"])
        got = _pair_key([m["discord_id"] for m in members],
                        team.get("partner_name"))
        if got == want:
            return team
    return None


async def delete_team(db_path, team_id) -> bool:
    """Delete a team (members cascade; tee-time rep rows keep the player but
    lose the team link via ON DELETE SET NULL)."""
    _, rowcount = await _execute(
        db_path, "DELETE FROM teams WHERE id = ?", (team_id,))
    return rowcount > 0


async def team_has_submitted_cards(db_path, team_id) -> bool:
    """True when the team has any pending/verified scorecard — such teams
    can't be deleted (leaderboard history must stay intact)."""
    row = await _fetchone(
        db_path,
        "SELECT 1 FROM scorecards WHERE team_id = ?"
        " AND status IN ('pending','verified') LIMIT 1",
        (team_id,),
    )
    return row is not None


async def has_completed_round_team_card(db_path, tournament_id, team_id,
                                        round_number) -> bool:
    """Team-level play-in-order gate: a submitted (pending/verified) shared
    team card for the round. In-progress cards don't count."""
    row = await _fetchone(
        db_path,
        "SELECT 1 FROM scorecards WHERE tournament_id = ? AND team_id = ?"
        " AND round_number = ? AND status IN ('pending','verified') LIMIT 1",
        (tournament_id, team_id, round_number),
    )
    if row is not None:
        return True
    row = await _fetchone(
        db_path,
        "SELECT 1 FROM imported_scores WHERE tournament_id = ?"
        " AND team_id = ? AND round_number = ? AND kind = 'team'"
        " AND to_par IS NOT NULL AND suppressed = 0 LIMIT 1",
        (tournament_id, team_id, round_number))
    return row is not None


# ------------------------------------------------- team placeholders (GGA)
async def correct_gga_teams_hulk_placeholder(db_path) -> dict:
    """Rename the seeded Cowboys Hulk31 placeholder to Hulk0331.

    Cayden ruled on 2026-12-11 that Hulk0331 is the Cowboys' third
    player from now on; the Season 1 seed still said Hulk31, a
    different Golf+ account. This runs before placeholder claims so a
    startup sweep can never give the slot to Hulk31. Idempotent: when
    Hulk0331 already holds the same team's placeholder, the stale
    Hulk31 row is removed instead of violating the unique slot.
    """
    renamed = duplicates_removed = 0
    async with _connect(db_path) as con:
        con.row_factory = aiosqlite.Row
        # The API and bot can run this startup correction at once; the
        # duplicate check and rename must see one serialized state.
        await con.execute("BEGIN IMMEDIATE")
        cur = await con.execute(
            "SELECT tp.id, tp.team_id FROM team_placeholders tp"
            " JOIN teams t ON t.id = tp.team_id"
            " JOIN tournaments tour ON tour.id = t.tournament_id"
            " WHERE tour.league = 'gga_teams'"
            " AND t.name = 'Cowboys' COLLATE NOCASE"
            " AND tp.placeholder_name = 'Hulk31' COLLATE NOCASE"
            " ORDER BY tp.id ASC")
        rows = [dict(r) for r in await cur.fetchall()]
        for row in rows:
            cur = await con.execute(
                "SELECT 1 FROM team_placeholders WHERE team_id = ?"
                " AND placeholder_name = 'Hulk0331' COLLATE NOCASE",
                (row["team_id"],))
            if await cur.fetchone() is not None:
                await con.execute(
                    "DELETE FROM team_placeholders WHERE id = ?",
                    (row["id"],))
                duplicates_removed += 1
            else:
                await con.execute(
                    "UPDATE team_placeholders"
                    " SET placeholder_name = 'Hulk0331' WHERE id = ?",
                    (row["id"],))
                renamed += 1
        await con.commit()
    return {"renamed": renamed, "duplicates_removed": duplicates_removed}


async def _matching_placeholder_players(db_path, handle,
                                        guild_id=None) -> list[dict]:
    """App players whose Golf+ handle exactly matches (case-insensitive).

    A gate-verified identity for that username sorts ahead of an
    unverified duplicate typed handle; discord_id makes the remaining
    order deterministic. Display names are never consulted.
    """
    return await _fetchall(
        db_path,
        "SELECT p.discord_id, p.golfplus_handle,"
        " EXISTS (SELECT 1 FROM gate_profiles gp"
        "  WHERE gp.discord_id = p.discord_id"
        "  AND TRIM(gp.golf_username) = TRIM(p.golfplus_handle)"
        "      COLLATE NOCASE"
        "  AND (? IS NULL OR gp.guild_id = ?)) AS verified"
        " FROM players p"
        " WHERE TRIM(p.golfplus_handle) = ? COLLATE NOCASE"
        " ORDER BY verified DESC, p.discord_id ASC",
        (guild_id, guild_id, (handle or "").strip()),
    )


async def add_team_placeholder(db_path, team_id, placeholder_name) -> bool:
    """Hold a roster slot by name, or fill it with the real player.

    On a GGA Teams tournament, a name matching an existing app
    player's Golf+ handle never becomes a placeholder: that player
    (gate-verified identity first on duplicates) joins the team and
    is registered instead. True when the slot was newly filled,
    whether by a placeholder or the real player; False when the
    placeholder already exists or the player is already a member.
    Non-GGA placeholders keep the original name-only behavior.
    """
    name = (placeholder_name or "").strip()
    team = await _fetchone(
        db_path,
        "SELECT t.id, t.tournament_id, tour.league, tour.guild_id"
        " FROM teams t JOIN tournaments tour ON tour.id = t.tournament_id"
        " WHERE t.id = ?",
        (team_id,),
    )
    if team is not None and team["league"] == "gga_teams" and name:
        players = await _matching_placeholder_players(
            db_path, name, guild_id=team["guild_id"])
        if players:
            discord_id = players[0]["discord_id"]
            # A stale placeholder under the same name must not sit
            # beside the real member.
            await remove_team_placeholder(db_path, team_id, name)
            added = await add_team_member(db_path, team_id, discord_id)
            await register_player(
                db_path, team["tournament_id"], discord_id)
            return added
    _, rowcount = await _execute(
        db_path,
        "INSERT OR IGNORE INTO team_placeholders"
        " (team_id, placeholder_name, created_at) VALUES (?,?,?)",
        (team_id, placeholder_name, utcnow_iso()),
    )
    return rowcount == 1


async def remove_team_placeholder(db_path, team_id,
                                  placeholder_name) -> bool:
    """Delete a placeholder by name (case-insensitive). True when a row
    was deleted."""
    _, rowcount = await _execute(
        db_path,
        "DELETE FROM team_placeholders WHERE team_id = ?"
        " AND placeholder_name = ? COLLATE NOCASE",
        (team_id, placeholder_name),
    )
    return rowcount > 0


async def get_team_placeholders(db_path, team_id) -> list[dict]:
    return await _fetchall(
        db_path,
        "SELECT team_id, placeholder_name FROM team_placeholders"
        " WHERE team_id = ? ORDER BY placeholder_name COLLATE NOCASE ASC",
        (team_id,),
    )


async def team_slot_count(db_path, team_id) -> int:
    """Real members + placeholders: the roster size the per-format cap
    applies to."""
    row = await _fetchone(
        db_path,
        "SELECT (SELECT COUNT(*) FROM team_members WHERE team_id = ?) "
        " + (SELECT COUNT(*) FROM team_placeholders WHERE team_id = ?) "
        " AS c",
        (team_id, team_id),
    )
    return int(row["c"]) if row else 0


async def claim_placeholders(db_path, discord_id,
                             golfplus_handle) -> list[dict]:
    """Promote matching placeholders into real team memberships.

    Finds placeholder rows on gga_teams tournaments only whose name
    matches the player's Golf+ handle (case-insensitive) and claims
    every one on the SAME team name — a team lives per tournament, so
    one player holds the same team slot in each tournament of the
    season (e.g. Alumec on Raiders in all 14 GGA Teams events), and
    joining must place them on that team everywhere at once. Each
    claimed row is deleted, the player joins the team, and is
    registered for the tournament so they can play. Returns the list
    of claimed {team_id, tournament_id, placeholder_name} dicts.

    Idempotent: a second claim is a no-op (the placeholders are gone).
    A redundant placeholder beside an existing real member is removed
    and that member's registration is ensured. An empty handle claims
    nothing. A placeholder on a DIFFERENTLY-named team is left alone
    (a player is on one team); only the first team name's matches are
    claimed. When another account gate-verified this username in a
    matching tournament's guild, an unverified duplicate cannot take
    the slots.
    """
    if not (golfplus_handle or "").strip():
        return []
    await correct_gga_teams_hulk_placeholder(db_path)
    rows = await _fetchall(
        db_path,
        "SELECT tp.id, tp.team_id, tp.placeholder_name,"
        " t.tournament_id, t.name AS team_name, tour.guild_id"
        " FROM team_placeholders tp"
        " JOIN teams t ON t.id = tp.team_id"
        " JOIN tournaments tour ON tour.id = t.tournament_id"
        " WHERE tour.league = 'gga_teams'"
        " AND tp.placeholder_name = ? COLLATE NOCASE"
        " ORDER BY tp.team_id ASC, tp.id ASC",
        (golfplus_handle.strip(),),
    )
    if not rows:
        return []
    guild_ids = {str(r["guild_id"]) for r in rows}
    verified = {
        r["discord_id"]
        for r in await _fetchall(
            db_path,
            "SELECT guild_id, discord_id FROM gate_profiles"
            " WHERE TRIM(golf_username) = ? COLLATE NOCASE",
            (golfplus_handle.strip(),),
        )
        if str(r["guild_id"]) in guild_ids
    }
    if verified and discord_id not in verified:
        return []
    team_name = (rows[0]["team_name"] or "").strip().lower()
    claimed = []
    for row in rows:
        if (row["team_name"] or "").strip().lower() != team_name:
            continue
        await _execute(
            db_path,
            "DELETE FROM team_placeholders WHERE id = ?",
            (row["id"],),
        )
        await add_team_member(db_path, row["team_id"], discord_id)
        await register_player(db_path, row["tournament_id"], discord_id)
        claimed.append({
            "team_id": row["team_id"],
            "tournament_id": row["tournament_id"],
            "placeholder_name": row["placeholder_name"],
        })
    return claimed


async def claim_placeholders_for_existing_players(db_path) -> list[dict]:
    """Sweep GGA Teams placeholders against players already in the app.

    This repairs rosters seeded after a player had already set their
    Golf+ handle (Alumec/Raiders, Cayden 2026-12-11) and runs from
    init_db and the API lifespan. Exact case-insensitive Golf+ handle
    only; on duplicates the gate-verified identity wins. Returns the
    claimed rows, each with discord_id and golfplus_handle added.
    """
    await correct_gga_teams_hulk_placeholder(db_path)
    rows = await _fetchall(
        db_path,
        "SELECT DISTINCT tp.placeholder_name FROM team_placeholders tp"
        " JOIN teams t ON t.id = tp.team_id"
        " JOIN tournaments tour ON tour.id = t.tournament_id"
        " WHERE tour.league = 'gga_teams'"
        " ORDER BY tp.placeholder_name COLLATE NOCASE ASC",
    )
    claimed = []
    seen = set()
    for row in rows:
        handle = (row["placeholder_name"] or "").strip()
        if not handle or handle.lower() in seen:
            continue
        seen.add(handle.lower())
        players = await _matching_placeholder_players(db_path, handle)
        if not players:
            continue
        player = players[0]
        for claim in await claim_placeholders(
                db_path, player["discord_id"], handle):
            claimed.append({
                **claim,
                "discord_id": player["discord_id"],
                "golfplus_handle": player["golfplus_handle"],
            })
    return claimed



class RosterError(Exception):
    """Admin GGA Teams roster correction refused, with an API code."""

    def __init__(self, code, message, status=409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


async def _con_fetchall(con, sql, params=()):
    con.row_factory = aiosqlite.Row
    cur = await con.execute(sql, params)
    return [dict(r) for r in await cur.fetchall()]


async def _con_fetchone(con, sql, params=()):
    rows = await _con_fetchall(con, sql, params)
    return rows[0] if rows else None


async def _gga_roster_scope(con, tournament_id, team_id, today=None) -> dict:
    source = await _con_fetchone(
        con,
        "SELECT t.id AS team_id, t.name AS team_name, t.tournament_id,"
        " tour.guild_id, tour.league, tour.status, tour.end_date"
        " FROM teams t"
        " JOIN tournaments tour ON tour.id = t.tournament_id"
        " WHERE t.id = ? AND t.tournament_id = ?",
        (team_id, tournament_id))
    if source is None:
        raise RosterError("team_not_found", "Team not found.", 404)
    if source["league"] != "gga_teams":
        raise RosterError(
            "not_gga_teams", "Season roster management is for GGA Teams.")
    seasons = await _con_fetchall(
        con,
        "SELECT s.* FROM seasons s"
        " JOIN season_tournaments st ON st.season_id = s.id"
        " WHERE st.tournament_id = ? AND s.guild_id = ?"
        " AND s.league = 'gga_teams' ORDER BY s.id ASC",
        (tournament_id, source["guild_id"]))
    if len(seasons) > 1:
        raise RosterError(
            "ambiguous_season",
            "This tournament is linked to more than one GGA Teams season.")
    if seasons:
        season = seasons[0]
        tournaments = await _con_fetchall(
            con,
            "SELECT tour.id, tour.name, tour.status, tour.end_date"
            " FROM tournaments tour"
            " JOIN season_tournaments st ON st.tournament_id = tour.id"
            " WHERE st.season_id = ? AND tour.guild_id = ?"
            " AND tour.league = 'gga_teams' ORDER BY tour.id ASC",
            (season["id"], source["guild_id"]))
        tournaments = [t for t in tournaments
                       if not tournament_is_historical(t, today=today)]
    else:
        season = None
        tournaments = ([] if tournament_is_historical(source, today=today)
                       else [{"id": tournament_id, "name": None,
                              "status": source["status"],
                              "end_date": source["end_date"]}])
    counterparts, missing = [], []
    for tour in tournaments:
        team = await _con_fetchone(
            con,
            "SELECT id AS team_id, tournament_id, name AS team_name"
            " FROM teams WHERE tournament_id = ? AND name = ? COLLATE NOCASE",
            (tour["id"], source["team_name"]))
        if team is None:
            missing.append(tour["id"])
        else:
            counterparts.append(team)
    cards = 0
    for team in counterparts:
        row = await _con_fetchone(
            con,
            "SELECT COUNT(*) AS c FROM scorecards WHERE team_id = ?"
            " AND status IN ('pending','verified')", (team["team_id"],))
        cards += int(row["c"]) if row else 0
    return {
        "source": source, "season": season, "tournaments": tournaments,
        "counterparts": counterparts, "missing_tournament_ids": missing,
        "submitted_cards": cards,
    }


async def gga_roster_admin_scope(db_path, tournament_id, team_id,
                                 today=None) -> dict:
    async with _connect(db_path) as con:
        scope = await _gga_roster_scope(
            con, tournament_id, team_id, today=today)
    return {
        "season_id": scope["season"]["id"] if scope["season"] else None,
        "season_name": scope["season"]["name"] if scope["season"] else None,
        "tournament_count": len(scope["tournaments"]),
        "team_count": len(scope["counterparts"]),
        "missing_tournament_ids": scope["missing_tournament_ids"],
        "submitted_cards": scope["submitted_cards"],
        "source_completed": scope["source"]["status"] == "completed",
        "source_historical": tournament_is_historical(
            scope["source"], today=today),
        "representative_team_id": (scope["counterparts"][0]["team_id"]
                                   if scope["counterparts"] else None),
        "representative_tournament_id": (
            scope["counterparts"][0]["tournament_id"]
            if scope["counterparts"] else None),
        "tournament_ids": [t["id"] for t in scope["tournaments"]],
    }


async def admin_gga_roster_change(
        db_path, tournament_id, team_id, action, *, discord_id=None,
        placeholder_name=None, new_placeholder_name=None,
        destination_team_id=None, today=None) -> dict:
    """One admin GGA Teams roster correction for the season remainder.

    Cayden, 2026-12-11: already-played tournaments keep their
    historical rosters — completed OR end date fully passed in
    Pacific time, even if nobody manually completed them; the
    same-named team in every current/future tournament of the linked
    season changes together. A tournament with no season changes
    alone if not historical, and missing counterpart
    teams are reported rather than invented. One IMMEDIATE
    transaction validates the 3-slot cap and one-team-per-player rule
    before writing, then syncs Teams registrations. Scorecards are
    never touched: submitted scores stay with the team.
    """
    async with _connect(db_path) as con:
        await con.execute("BEGIN IMMEDIATE")
        try:
            result = await _admin_gga_roster_change(
                con, tournament_id, team_id, action, discord_id=discord_id,
                placeholder_name=placeholder_name,
                new_placeholder_name=new_placeholder_name,
                destination_team_id=destination_team_id, today=today)
            await con.commit()
            return result
        except Exception:
            await con.rollback()
            raise


async def _admin_gga_roster_change(
        con, tournament_id, team_id, action, *, discord_id,
        placeholder_name, new_placeholder_name, destination_team_id,
        today=None):
    scope = await _gga_roster_scope(con, tournament_id, team_id, today=today)
    targets = scope["counterparts"]
    target_ids = {t["team_id"] for t in targets}
    tournament_ids = [t["id"] for t in scope["tournaments"]]
    guild_id = scope["source"]["guild_id"]
    if not tournament_ids or not targets:
        raise RosterError(
            "no_remaining_tournaments",
            "There are no remaining tournaments to change.")

    async def slots(team_id):
        row = await _con_fetchone(
            con,
            "SELECT (SELECT COUNT(*) FROM team_members WHERE team_id = ?)"
            " + (SELECT COUNT(*) FROM team_placeholders WHERE team_id = ?)"
            " AS c", (team_id, team_id))
        return int(row["c"]) if row else 0

    async def memberships(player_id):
        rows = []
        for tid in tournament_ids:
            rows += await _con_fetchall(
                con,
                "SELECT t.id AS team_id, t.tournament_id, t.name AS team_name"
                " FROM team_members tm JOIN teams t ON t.id = tm.team_id"
                " WHERE t.tournament_id = ? AND tm.player_discord_id = ?",
                (tid, player_id))
        return rows

    async def placeholders(name):
        rows = []
        for tid in tournament_ids:
            rows += await _con_fetchall(
                con,
                "SELECT tp.id, tp.team_id, tp.placeholder_name,"
                " t.tournament_id, t.name AS team_name"
                " FROM team_placeholders tp JOIN teams t ON t.id = tp.team_id"
                " WHERE t.tournament_id = ?"
                " AND tp.placeholder_name = ? COLLATE NOCASE",
                (tid, (name or "").strip()))
        return rows

    async def player_or_error(player_id):
        player = await _con_fetchone(
            con, "SELECT * FROM players WHERE discord_id = ?", (player_id,))
        if player is None:
            raise RosterError("player_not_found", "Player not found.", 404)
        return player

    async def matching_player(name):
        rows = await _con_fetchall(
            con,
            "SELECT p.*, EXISTS (SELECT 1 FROM gate_profiles gp"
            " WHERE gp.discord_id = p.discord_id AND gp.guild_id = ?"
            " AND TRIM(gp.golf_username) = TRIM(p.golfplus_handle)"
            " COLLATE NOCASE) AS verified FROM players p"
            " WHERE TRIM(p.golfplus_handle) = ? COLLATE NOCASE"
            " ORDER BY verified DESC, p.discord_id ASC",
            (guild_id, (name or "").strip()))
        return rows[0] if rows else None

    async def place_player(player, teams, replacing=None):
        player_id = player["discord_id"]
        member_rows = await memberships(player_id)
        team_ids = {t["team_id"] for t in teams}
        if any(r["team_id"] not in team_ids for r in member_rows):
            raise RosterError(
                "player_on_other_team",
                "That player is already on another team this season.")
        handle = (player.get("golfplus_handle") or "").strip()
        handle_rows = await placeholders(handle) if handle else []
        if any(r["team_id"] not in team_ids for r in handle_rows):
            raise RosterError(
                "placeholder_on_other_team",
                "That Golf+ name already holds a slot on another team.")
        replacing_rows = (await placeholders(replacing)
                          if replacing else [])
        member_ids = {r["team_id"] for r in member_rows}
        for team in teams:
            if team["team_id"] in member_ids:
                continue
            removable = {
                r["id"] for r in handle_rows + replacing_rows
                if r["team_id"] == team["team_id"]}
            if await slots(team["team_id"]) - len(removable) >= 3:
                raise RosterError(
                    "team_full", "This team is full in at least one event.")
        if len(member_ids) == len(teams) and not replacing:
            raise RosterError(
                "already_on_team", "That player is already on this team.")
        changed = []
        for team in teams:
            for row in handle_rows + replacing_rows:
                if row["team_id"] == team["team_id"]:
                    await con.execute(
                        "DELETE FROM team_placeholders WHERE id = ?",
                        (row["id"],))
            cur = await con.execute(
                "INSERT OR IGNORE INTO team_members"
                " (team_id, player_discord_id) VALUES (?,?)",
                (team["team_id"], player_id))
            await con.execute(
                "INSERT OR IGNORE INTO registrations"
                " (tournament_id, player_discord_id, registered_at)"
                " VALUES (?,?,?)",
                (team["tournament_id"], player_id, utcnow_iso()))
            if cur.rowcount or replacing:
                changed.append(team["tournament_id"])
        await con.execute(
            "DELETE FROM teams_waitlist WHERE guild_id = ? AND discord_id = ?",
            (guild_id, player_id))
        return changed

    name = (placeholder_name or "").strip()
    changed = []
    if action == "add_player":
        changed = await place_player(await player_or_error(discord_id), targets)
    elif action == "add_placeholder":
        if not name:
            raise RosterError(
                "placeholder_name_required", "Enter a Golf+ name.", 422)
        player = await matching_player(name)
        if player is not None:
            changed = await place_player(player, targets)
        else:
            rows = await placeholders(name)
            if any(r["team_id"] not in target_ids for r in rows):
                raise RosterError(
                    "placeholder_on_other_team",
                    "That Golf+ name already holds a slot on another team.")
            existing = {r["team_id"] for r in rows}
            if len(existing) == len(targets):
                raise RosterError(
                    "placeholder_exists", "That placeholder already exists.")
            for team in targets:
                if team["team_id"] not in existing and await slots(
                        team["team_id"]) >= 3:
                    raise RosterError(
                        "team_full",
                        "This team is full in at least one event.")
            for team in targets:
                if team["team_id"] in existing:
                    continue
                await con.execute(
                    "INSERT INTO team_placeholders"
                    " (team_id, placeholder_name, created_at) VALUES (?,?,?)",
                    (team["team_id"], name, utcnow_iso()))
                changed.append(team["tournament_id"])
    elif action == "remove_player":
        rows = [r for r in await memberships(discord_id)
                if r["team_id"] in target_ids]
        if not rows:
            raise RosterError("member_not_found", "Member not found.", 404)
        for row in rows:
            await con.execute(
                "DELETE FROM team_members WHERE team_id = ?"
                " AND player_discord_id = ?", (row["team_id"], discord_id))
            changed.append(row["tournament_id"])
    elif action in ("remove_placeholder", "rename_placeholder",
                    "replace_placeholder"):
        rows = [r for r in await placeholders(name)
                if r["team_id"] in target_ids]
        if not rows:
            raise RosterError(
                "placeholder_not_found", "Placeholder not found.", 404)
        if action == "remove_placeholder":
            for row in rows:
                await con.execute(
                    "DELETE FROM team_placeholders WHERE id = ?", (row["id"],))
                changed.append(row["tournament_id"])
        elif action == "replace_placeholder":
            changed = await place_player(
                await player_or_error(discord_id), targets, replacing=name)
        else:
            new_name = (new_placeholder_name or "").strip()
            if not new_name:
                raise RosterError(
                    "placeholder_name_required", "Enter a Golf+ name.", 422)
            player = await matching_player(new_name)
            if player is not None:
                changed = await place_player(player, targets, replacing=name)
            else:
                conflicts = await placeholders(new_name)
                if any(r["id"] not in {x["id"] for x in rows}
                       for r in conflicts):
                    raise RosterError(
                        "placeholder_exists",
                        "That Golf+ name already holds a roster slot.")
                for row in rows:
                    await con.execute(
                        "UPDATE team_placeholders SET placeholder_name = ?"
                        " WHERE id = ?", (new_name, row["id"]))
                    changed.append(row["tournament_id"])
    elif action == "move_player":
        player = await player_or_error(discord_id)
        destination = await _con_fetchone(
            con,
            "SELECT id AS team_id, tournament_id, name AS team_name"
            " FROM teams WHERE id = ? AND tournament_id IN (%s)"
            % ",".join("?" for _ in [tournament_id, *tournament_ids]),
            (destination_team_id, tournament_id, *tournament_ids))
        if destination is None or destination["team_id"] == team_id:
            raise RosterError(
                "destination_not_found", "Choose another team.", 422)
        destinations = []
        for tid in tournament_ids:
            row = await _con_fetchone(
                con,
                "SELECT id AS team_id, tournament_id, name AS team_name"
                " FROM teams WHERE tournament_id = ?"
                " AND name = ? COLLATE NOCASE",
                (tid, destination["team_name"]))
            if row is None:
                raise RosterError(
                    "missing_team",
                    "The destination team is missing from at least one event.")
            destinations.append(row)
        if scope["missing_tournament_ids"]:
            raise RosterError(
                "missing_team",
                "The source team is missing from at least one event.")
        member_rows = await memberships(discord_id)
        if not any(r["team_id"] in target_ids for r in member_rows):
            raise RosterError("member_not_found", "Member not found.", 404)
        destination_ids = {t["team_id"] for t in destinations}
        if any(r["team_id"] not in target_ids | destination_ids
               for r in member_rows):
            raise RosterError(
                "player_on_other_team",
                "That player is also on a third team this season.")
        handle = (player.get("golfplus_handle") or "").strip()
        handle_rows = await placeholders(handle) if handle else []
        if any(r["team_id"] not in target_ids | destination_ids
               for r in handle_rows):
            raise RosterError(
                "placeholder_on_other_team",
                "That Golf+ name already holds a slot on another team.")
        member_ids = {r["team_id"] for r in member_rows}
        for team in destinations:
            removable = {r["id"] for r in handle_rows
                         if r["team_id"] == team["team_id"]}
            if (team["team_id"] not in member_ids
                    and await slots(team["team_id"]) - len(removable) >= 3):
                raise RosterError(
                    "team_full",
                    "The destination team is full in at least one event.")
        for row in member_rows:
            if row["team_id"] in target_ids:
                await con.execute(
                    "DELETE FROM team_members WHERE team_id = ?"
                    " AND player_discord_id = ?",
                    (row["team_id"], discord_id))
        for row in handle_rows:
            await con.execute(
                "DELETE FROM team_placeholders WHERE id = ?", (row["id"],))
        for team in destinations:
            await con.execute(
                "INSERT OR IGNORE INTO team_members"
                " (team_id, player_discord_id) VALUES (?,?)",
                (team["team_id"], discord_id))
            await con.execute(
                "INSERT OR IGNORE INTO registrations"
                " (tournament_id, player_discord_id, registered_at)"
                " VALUES (?,?,?)",
                (team["tournament_id"], discord_id, utcnow_iso()))
            changed.append(team["tournament_id"])
        await con.execute(
            "DELETE FROM teams_waitlist WHERE guild_id = ? AND discord_id = ?",
            (guild_id, discord_id))
    else:
        raise RosterError("unknown_roster_action", "Unknown roster action.", 422)

    # Teams registration is roster membership, nothing else. Sync in
    # this transaction; historical events and all scorecards stay.
    for tid in tournament_ids:
        await con.execute(
            "INSERT OR IGNORE INTO registrations"
            " (tournament_id, player_discord_id, registered_at)"
            " SELECT ?, tm.player_discord_id, ? FROM team_members tm"
            " JOIN teams t ON t.id = tm.team_id"
            " JOIN players p ON p.discord_id = tm.player_discord_id"
            " WHERE t.tournament_id = ?", (tid, utcnow_iso(), tid))
        await con.execute(
            "DELETE FROM registrations WHERE tournament_id = ?"
            " AND player_discord_id NOT IN"
            " (SELECT tm.player_discord_id FROM team_members tm"
            "  JOIN teams t ON t.id = tm.team_id"
            "  WHERE t.tournament_id = ?)", (tid, tid))

    return {
        "action": action,
        "season_id": scope["season"]["id"] if scope["season"] else None,
        "season_name": scope["season"]["name"] if scope["season"] else None,
        "tournament_count": len(scope["tournaments"]),
        "team_count": len(targets),
        "changed_tournament_ids": sorted(set(changed)),
        "missing_tournament_ids": scope["missing_tournament_ids"],
        "submitted_cards": scope["submitted_cards"],
    }


# ---------------------------------------------------- teams waitlist (GGA)
async def add_to_teams_waitlist(db_path, guild_id, discord_id,
                                golfplus_handle=None) -> bool:
    """True when inserted, False when already waitlisted."""
    _, rowcount = await _execute(
        db_path,
        "INSERT OR IGNORE INTO teams_waitlist"
        " (guild_id, discord_id, golfplus_handle, created_at)"
        " VALUES (?,?,?,?)",
        (guild_id, discord_id, golfplus_handle, utcnow_iso()),
    )
    return rowcount == 1


async def remove_from_teams_waitlist(db_path, guild_id, discord_id) -> bool:
    _, rowcount = await _execute(
        db_path,
        "DELETE FROM teams_waitlist WHERE guild_id = ? AND discord_id = ?",
        (guild_id, discord_id),
    )
    return rowcount > 0


async def get_teams_waitlist(db_path, guild_id) -> list[dict]:
    """Waitlist entries oldest first, joined with players for the
    current display name / Golf+ handle (falling back to the snapshot
    stored at join time)."""
    return await _fetchall(
        db_path,
        "SELECT w.discord_id,"
        " COALESCE(p.display_name, w.discord_id) AS display_name,"
        " COALESCE(p.golfplus_handle, w.golfplus_handle) AS golfplus_handle,"
        " w.created_at FROM teams_waitlist w"
        " LEFT JOIN players p ON p.discord_id = w.discord_id"
        " WHERE w.guild_id = ? ORDER BY w.created_at ASC",
        (guild_id,),
    )


async def is_on_teams_waitlist(db_path, guild_id, discord_id) -> bool:
    row = await _fetchone(
        db_path,
        "SELECT 1 FROM teams_waitlist WHERE guild_id = ? AND discord_id = ?",
        (guild_id, discord_id),
    )
    return row is not None


async def is_real_team_member(db_path, tournament_id, discord_id) -> bool:
    """True when a real member of ANY team in the tournament."""
    row = await _fetchone(
        db_path,
        "SELECT 1 FROM team_members tm JOIN teams t ON t.id = tm.team_id"
        " WHERE t.tournament_id = ? AND tm.player_discord_id = ? LIMIT 1",
        (tournament_id, discord_id),
    )
    return row is not None


async def get_player_team(db_path, tournament_id,
                          discord_id) -> dict | None:
    """The team row the player is a real member of in the tournament,
    else None."""
    return await _fetchone(
        db_path,
        "SELECT t.* FROM teams t JOIN team_members tm ON tm.team_id = t.id"
        " WHERE t.tournament_id = ? AND tm.player_discord_id = ?",
        (tournament_id, discord_id),
    )


async def is_on_any_gga_team(db_path, discord_id, today=None) -> bool:
    """True when rostered in any remaining gga_teams tournament.

    Historical rosters (completed or past their Pacific end date) do
    not block a removed player from rejoining the waitlist.
    """
    rows = await _fetchall(
        db_path,
        "SELECT tour.status, tour.end_date FROM team_members tm"
        " JOIN teams t ON t.id = tm.team_id"
        " JOIN tournaments tour ON tour.id = t.tournament_id"
        " WHERE tour.league = 'gga_teams'"
        " AND tm.player_discord_id = ?",
        (discord_id,),
    )
    return any(not tournament_is_historical(r, today=today) for r in rows)


async def count_player_round_tee_times(db_path, tournament_id, discord_id,
                                       round_number,
                                       exclude_tee_time_id=None) -> int:
    """How many tee times the player is in for a tournament round.

    Backs the alt-shot multi-team cap (up to 3 teams per round).
    """
    sql = ("SELECT COUNT(*) AS c FROM tee_time_players tp"
           " JOIN tee_times tt ON tt.id = tp.tee_time_id"
           " WHERE tt.tournament_id = ? AND tp.player_discord_id = ?"
           " AND tt.round_number = ?")
    params: list = [tournament_id, discord_id, round_number]
    if exclude_tee_time_id is not None:
        sql += " AND tp.tee_time_id != ?"
        params.append(exclude_tee_time_id)
    row = await _fetchone(db_path, sql, tuple(params))
    return row["c"] if row else 0


async def gga_teams_round_format(db_path, tournament_id,
                                 round_number) -> str | None:
    """'scramble'/'strokeplay' for a GGA Teams round, else None.

    The round's explicit format wins; a single-format Teams event
    inherits scramble/stroke from the tournament. This is the shared
    boundary for app, API and Discord tee-time capacity rules.
    """
    t = await get_tournament(db_path, tournament_id)
    if t is None or t.get("league") != "gga_teams":
        return None
    rnd = await get_round(db_path, tournament_id, round_number)
    fmt = (rnd or {}).get("format")
    if fmt in ("scramble", "strokeplay"):
        return fmt
    return {"scramble": "scramble", "stroke": "strokeplay"}.get(
        t.get("format"))


async def tee_time_teammates_cover(db_path, tt, round_number=None) -> bool:
    """GGA Teams scramble teammates cover each other (Cayden 2026-12-11).

    The sheet stores one rep row for the 3-player team, so row count
    alone would misread it as solo. An occupied team sheet is covered
    exactly like a 2+ player tee time: no witness to start or submit,
    and its shared card auto-verifies. Strokeplay singles and legacy
    formats never take this path. When a score names a round, it must
    be the tee time's own scramble round.
    """
    tt_round = tt.get("round_number") or 1
    if round_number is not None and round_number != tt_round:
        return False
    if await gga_teams_round_format(
            db_path, tt["tournament_id"], tt_round) != "scramble":
        return False
    players = await get_tee_time_players(db_path, tt["id"])
    return any(p.get("team_id") is not None for p in players)


async def repair_gga_teams_tee_time_capacities(db_path, today=None) -> dict:
    """Idempotent startup repair for remaining GGA Teams tee times.

    Strokeplay is always open to four individual players. Scramble
    sheets with at most one rep become one-team sheets. A legacy sheet
    that somehow already contains multiple reps is left exactly as-is
    (never delete/rewrite players) and counted in the report.
    Historical tournaments are untouched.
    """
    report = {"strokeplay_fixed": 0, "scramble_fixed": 0,
              "scramble_multi_team_left": 0}
    tournaments = await _fetchall(
        db_path, "SELECT * FROM tournaments WHERE league = 'gga_teams'")
    for t in tournaments:
        if tournament_is_historical(t, today=today):
            continue
        for tt in await list_tee_times(db_path, t["id"]):
            fmt = await gga_teams_round_format(
                db_path, t["id"], tt.get("round_number") or 1)
            if fmt == "strokeplay" and tt.get("max_players") != 4:
                await _execute(
                    db_path,
                    "UPDATE tee_times SET max_players = 4 WHERE id = ?",
                    (tt["id"],))
                report["strokeplay_fixed"] += 1
            elif fmt == "scramble":
                players = await get_tee_time_players(db_path, tt["id"])
                if len(players) > 1:
                    report["scramble_multi_team_left"] += 1
                elif tt.get("max_players") != 1:
                    await _execute(
                        db_path,
                        "UPDATE tee_times SET max_players = 1 WHERE id = ?",
                        (tt["id"],))
                    report["scramble_fixed"] += 1
    return report


async def join_tee_time_as_team(db_path, tee_time_id, discord_id,
                                team_id) -> str:
    """Join a tournament tee time repping a tournament team (alt-shot).

    One player per team per sheet. Legacy formats allow up to 2 teams;
    a GGA Teams scramble allows exactly one 3-player team, and its
    strokeplay rounds are individual. Returns 'ok', 'missing', 'started',
    'already', 'not_on_team', 'team_taken', 'full', 'individual_round',
    or 'round_cap'.
    """
    tt = await get_tee_time(db_path, tee_time_id)
    if tt is None:
        return "missing"
    if tt.get("started_at"):
        return "started"
    rn = tt.get("round_number") or 1
    gga_format = await gga_teams_round_format(
        db_path, tt["tournament_id"], rn)
    if gga_format == "strokeplay":
        return "individual_round"
    team = await get_team(db_path, team_id)
    if team is None or team["tournament_id"] != tt["tournament_id"]:
        return "missing"
    members = await get_team_members(db_path, team_id)
    if not any(m["discord_id"] == discord_id for m in members):
        return "not_on_team"
    players = await get_tee_time_players(db_path, tee_time_id)
    if any(p["discord_id"] == discord_id for p in players):
        return "already"
    if any(p.get("team_id") == team_id for p in players):
        return "team_taken"
    # One sheet per team per round: the team can't be repped in two tee
    # times for the same round (one shared card per team per round).
    other = await _fetchone(
        db_path,
        "SELECT tt.id FROM tee_time_players tp"
        " JOIN tee_times tt ON tt.id = tp.tee_time_id"
        " WHERE tt.tournament_id = ? AND tp.team_id = ?"
        " AND tt.round_number = ? AND tp.tee_time_id != ? LIMIT 1",
        (tt["tournament_id"], team_id, rn, tee_time_id),
    )
    if other is not None:
        return "team_round_conflict"
    if len(players) >= (1 if gga_format == "scramble" else 2):
        return "full"
    if await count_player_round_tee_times(db_path, tt["tournament_id"],
                                         discord_id, rn,
                                         exclude_tee_time_id=tee_time_id) >= 3:
        return "round_cap"
    await _execute(
        db_path,
        "INSERT OR IGNORE INTO tee_time_players"
        " (tee_time_id, player_discord_id, team_id) VALUES (?,?,?)",
        (tee_time_id, discord_id, team_id),
    )
    return "ok"


# ----------------------------------------------------------------- tee times
async def create_tee_time(db_path, tournament_id, label, starts_at, max_players,
                          created_by, channel_id, round_number: int = 1) -> int:
    round_number = max(1, min(5, int(round_number or 1)))
    gga_format = await gga_teams_round_format(
        db_path, tournament_id, round_number)
    if gga_format == "scramble":
        max_players = 1  # one team rep; the team itself has 3 players
    elif gga_format == "strokeplay":
        max_players = 4  # always open to four individual players
    lastrowid, _ = await _execute(
        db_path,
        "INSERT INTO tee_times (tournament_id, label, starts_at, max_players,"
        " created_by, channel_id, round_number, witness_rule)"
        " VALUES (?,?,?,?,?,?,?,1)",
        (tournament_id, label, starts_at, max_players, created_by, channel_id,
         round_number),
    )
    return lastrowid


async def get_tee_time(db_path, tee_time_id) -> dict | None:
    return await _fetchone(db_path, "SELECT * FROM tee_times WHERE id = ?",
                           (tee_time_id,))


async def list_tee_times(db_path, tournament_id) -> list[dict]:
    return await _fetchall(
        db_path,
        "SELECT tt.*, (SELECT COUNT(*) FROM tee_time_players tp"
        " WHERE tp.tee_time_id = tt.id) AS player_count"
        " FROM tee_times tt WHERE tt.tournament_id = ?"
        " ORDER BY tt.starts_at ASC, tt.id ASC",
        (tournament_id,),
    )


async def update_tee_time(db_path, tee_time_id, *, label=None,
                          starts_at=None, round_number=None) -> bool:
    """Update a tee time's label, start time (ISO string) and/or round.

    Returns True when a row was actually changed. Moving a GGA Teams
    sheet between rounds also resets its fixed capacity, and refuses
    (ValueError) a move whose current occupants cannot fit the target
    round's scramble/strokeplay shape.
    """
    capacity = None
    if round_number is not None:
        tt = await get_tee_time(db_path, tee_time_id)
        if tt is not None:
            target = max(1, min(5, int(round_number)))
            fmt = await gga_teams_round_format(
                db_path, tt["tournament_id"], target)
            if fmt:
                players = await get_tee_time_players(db_path, tee_time_id)
                if fmt == "scramble" and (
                        len(players) > 1
                        or any(not p.get("team_id") for p in players)):
                    raise ValueError(
                        "A GGA Teams scramble tee time holds one team only.")
                if fmt == "strokeplay" and (
                        len(players) > 4
                        or any(p.get("team_id") for p in players)):
                    raise ValueError(
                        "A GGA Teams strokeplay tee time holds up to four "
                        "individual players.")
                capacity = 1 if fmt == "scramble" else 4
    sets, params = [], []
    if label is not None:
        sets.append("label = ?")
        params.append(label)
    if starts_at is not None:
        sets.append("starts_at = ?")
        params.append(starts_at)
    if round_number is not None:
        sets.append("round_number = ?")
        params.append(max(1, min(5, int(round_number))))
    if capacity is not None:
        sets.append("max_players = ?")
        params.append(capacity)
    if not sets:
        return False
    params.append(tee_time_id)
    _, rowcount = await _execute(
        db_path,
        "UPDATE tee_times SET %s WHERE id = ?" % ", ".join(sets),
        tuple(params),
    )
    return rowcount > 0


async def count_tee_time_scorecards(db_path, tee_time_id) -> int:
    row = await _fetchone(
        db_path,
        "SELECT COUNT(*) AS c FROM scorecards WHERE tee_time_id = ?",
        (tee_time_id,),
    )
    return int(row["c"]) if row else 0


async def delete_tee_time(db_path, tee_time_id) -> None:
    """Delete a tee time plus its players and join requests.

    No FK enforcement in this DB, so cascade manually. Callers should
    refuse when scorecards exist (count_tee_time_scorecards) rather than
    orphaning submitted scores.
    """
    await _execute(
        db_path, "DELETE FROM tee_time_players WHERE tee_time_id = ?",
        (tee_time_id,))
    await _execute(
        db_path, "DELETE FROM join_requests WHERE tee_time_id = ?",
        (tee_time_id,))
    await _execute(
        db_path, "DELETE FROM tee_times WHERE id = ?", (tee_time_id,))


# Sentinel for update_tournament's team_scoring: the parameter's three
# states are "leave unchanged" (_UNSET), "clear" (None) and "set" (a
# mode). None alone can't mean both "leave it" and "clear it".
_UNSET = object()


async def update_tournament(db_path, tournament_id, *, name=None,
                            description=None, start_date=None, end_date=None,
                            course=None, league=None, team_scoring=_UNSET,
                            purse=_UNSET) -> bool:
    """Update safe tournament fields (never format/holes/rounds — those
    would corrupt existing scorecards). Returns True when a row changed.

    team_scoring: _UNSET (default) leaves it alone, None clears it
    (used when a tournament leaves the gga_teams league), a mode sets it.
    purse: _UNSET leaves it alone, None clears it (no purse), a
    non-negative integer sets it (credits).
    """
    sets, params = [], []
    if name is not None:
        sets.append("name = ?")
        params.append(name)
    if description is not None:
        sets.append("description = ?")
        params.append(description)
    if start_date is not None:
        sets.append("start_date = ?")
        params.append(start_date)
    if end_date is not None:
        sets.append("end_date = ?")
        params.append(end_date)
    if course is not None:
        sets.append("course = ?")
        params.append(course)
    if league is not None:
        sets.append("league = ?")
        params.append(validate_league(league))
    if team_scoring is not _UNSET:
        sets.append("team_scoring = ?")
        params.append(validate_team_scoring(team_scoring))
    if purse is not _UNSET:
        if purse is not None and (not isinstance(purse, int) or purse < 0):
            raise ValueError("purse must be a non-negative integer of credits")
        sets.append("purse = ?")
        params.append(purse)
    if not sets:
        return False
    params.append(tournament_id)
    _, rowcount = await _execute(
        db_path,
        "UPDATE tournaments SET %s WHERE id = ?" % ", ".join(sets),
        tuple(params),
    )
    if rowcount and league is not None:
        await sync_automatic_registrations(
            db_path, tournament_id=tournament_id)
    return rowcount > 0


async def tournament_usage_counts(db_path, tournament_id) -> dict:
    """Counts for the delete confirmation prompt."""
    out = {}
    for key, table, col in [
        ("registrations", "registrations", "tournament_id"),
        ("tee_times", "tee_times", "tournament_id"),
        ("scorecards", "scorecards", "tournament_id"),
    ]:
        row = await _fetchone(
            db_path,
            f"SELECT COUNT(*) AS c FROM {table} WHERE {col} = ?",
            (tournament_id,),
        )
        out[key] = int(row["c"]) if row else 0
    return out


async def delete_tournament(db_path, tournament_id) -> None:
    """Delete a tournament and everything under it.

    No FK enforcement in this DB, so cascade manually, children first.
    Pending outbox rows for the tournament are left alone — the drain
    skips (and acks) events whose tournament no longer exists.
    """
    tt_rows = await _fetchall(
        db_path, "SELECT id FROM tee_times WHERE tournament_id = ?",
        (tournament_id,))
    for r in tt_rows:
        await delete_tee_time(db_path, r["id"])
    for table in ("scorecards", "matches", "tournament_leaders",
                  "season_points", "placeholder_season_points",
                  "imported_scores", "squabbit_sources",
                  "placeholder_entries", "season_tournaments",
                  "registrations", "teams", "rounds"):
        await _execute(
            db_path, f"DELETE FROM {table} WHERE tournament_id = ?",
            (tournament_id,))
    await _execute(
        db_path,
        "UPDATE league_placeholders SET anchor_tournament_id = NULL"
        " WHERE anchor_tournament_id = ?", (tournament_id,))
    await _execute(
        db_path, "DELETE FROM tournaments WHERE id = ?", (tournament_id,))


async def reset_tournament_ids(db_path, keep_ids=(16, 17)) -> dict:
    """One-time operation: delete all tournaments except keep_ids, then
    renumber the keepers to 1..N (in keep_ids order), updating every
    referencing table. Resets the tournaments autoincrement sequence.

    Returns a report dict: {"deleted": [...], "renumbered": {old: new},
    "outbox_updated": N}. The renumber phase runs in a single transaction
    (all-or-nothing). Uses temp negative IDs to avoid collisions.
    """
    report: dict = {"deleted": [], "renumbered": {}, "outbox_updated": 0}

    # Phase 1: delete everything except the keepers (tested cascade).
    all_ids = [r["id"] for r in await _fetchall(
        db_path, "SELECT id FROM tournaments ORDER BY id")]
    keep_set = set(keep_ids)
    for tid in all_ids:
        if tid not in keep_set:
            await delete_tournament(db_path, tid)
            await _execute(
                db_path,
                "DELETE FROM leaderboard_snapshots WHERE tournament_id = ?",
                (str(tid),))
            report["deleted"].append(tid)

    # Phase 2: renumber keepers to 1..N in a single transaction.
    keep_existing = [tid for tid in keep_ids if tid in all_ids]
    mapping = {old: new for new, old in enumerate(keep_existing, start=1)}
    if not mapping:
        return report

    tables = ["rounds", "registrations", "teams", "tee_times", "scorecards",
              "matches", "season_tournaments", "season_points",
              "tournament_leaders"]

    async with _connect(db_path) as con:
        await con.execute("BEGIN IMMEDIATE")
        try:
            for old, new in mapping.items():
                await con.execute(
                    "UPDATE tournaments SET id = ? WHERE id = ?", (-new, old))
                for tbl in tables:
                    await con.execute(
                        f"UPDATE {tbl} SET tournament_id = ? "
                        f"WHERE tournament_id = ?",
                        (-new, old))
                await con.execute(
                    "UPDATE leaderboard_snapshots SET tournament_id = ? "
                    "WHERE tournament_id = ?",
                    (str(-new), str(old)))
            for old, new in mapping.items():
                await con.execute(
                    "UPDATE tournaments SET id = ? WHERE id = ?", (new, -new))
                for tbl in tables:
                    await con.execute(
                        f"UPDATE {tbl} SET tournament_id = ? "
                        f"WHERE tournament_id = ?",
                        (new, -new))
                await con.execute(
                    "UPDATE leaderboard_snapshots SET tournament_id = ? "
                    "WHERE tournament_id = ?",
                    (str(new), str(-new)))
            # Fix any pending outbox payloads referencing old IDs.
            async with con.execute("SELECT id, payload FROM outbox") as cur:
                rows = await cur.fetchall()
            for oid, payload in rows:
                try:
                    data = json.loads(payload or "{}")
                except (ValueError, TypeError):
                    continue
                tid = data.get("tournament_id")
                if tid in mapping:
                    data["tournament_id"] = mapping[tid]
                    await con.execute(
                        "UPDATE outbox SET payload = ? WHERE id = ?",
                        (json.dumps(data), oid))
                    report["outbox_updated"] += 1
            # Next tournament gets MAX(id)+1.
            await con.execute(
                "UPDATE sqlite_sequence SET seq = "
                "(SELECT MAX(id) FROM tournaments) WHERE name = 'tournaments'")
            await con.commit()
        except Exception:
            await con.rollback()
            raise

    report["renumbered"] = mapping
    return report


async def search_tee_times(db_path, guild_id, current) -> list[dict]:
    sql = ("SELECT tt.*, t.name AS tournament_name FROM tee_times tt"
           " JOIN tournaments t ON t.id = tt.tournament_id"
           " WHERE t.guild_id = ? AND t.status IN ('registration_open','in_progress')")
    params: list = [guild_id]
    if current:
        sql += " AND (tt.label LIKE ? OR t.name LIKE ?)"
        params.extend([f"%{current}%", f"%{current}%"])
    sql += " ORDER BY tt.starts_at ASC LIMIT 25"
    return await _fetchall(db_path, sql, tuple(params))


async def get_tee_time_players(db_path, tee_time_id) -> list[dict]:
    return await _fetchall(
        db_path,
        "SELECT tp.player_discord_id AS discord_id,"
        " COALESCE(p.display_name, tp.player_discord_id) AS display_name,"
        " p.golfplus_handle, tp.team_id, tm.name AS team_name"
        " FROM tee_time_players tp LEFT JOIN players p ON p.discord_id = tp.player_discord_id"
        " LEFT JOIN teams tm ON tm.id = tp.team_id"
        " WHERE tp.tee_time_id = ?",
        (tee_time_id,),
    )


async def tee_time_player_count(db_path, tee_time_id) -> int:
    row = await _fetchone(
        db_path, "SELECT COUNT(*) AS c FROM tee_time_players WHERE tee_time_id = ?",
        (tee_time_id,),
    )
    return row["c"] if row else 0


async def get_tee_time_witnesses(db_path, tee_time_id) -> list[dict]:
    return await _fetchall(
        db_path,
        "SELECT w.player_discord_id AS discord_id,"
        " COALESCE(p.display_name,"
        " CASE WHEN w.player_discord_id = ? THEN ?"
        " ELSE w.player_discord_id END) AS display_name,"
        " p.golfplus_handle, w.joined_at, w.added_by"
        " FROM tee_time_witnesses w"
        " LEFT JOIN players p ON p.discord_id = w.player_discord_id"
        " WHERE w.tee_time_id = ? ORDER BY w.joined_at ASC",
        (VIEWER_WITNESS_ID, VIEWER_WITNESS_NAME, tee_time_id),
    )


async def add_tee_time_witness(db_path, tee_time_id, discord_id,
                               added_by) -> str:
    """Attach a witness to a tee time. Returns 'ok', 'already',
    'is_player' (a player on the tee time can't witness it), or
    'missing' (no such tee time). Callers enforce who may add: the
    witness themselves, or an admin — never the tee time creator
    assigning someone else. The reserved Viewer ID is crew/admin-only."""
    tt = await get_tee_time(db_path, tee_time_id)
    if tt is None:
        return "missing"
    row = await _fetchone(
        db_path,
        "SELECT 1 AS x FROM tee_time_players WHERE tee_time_id = ?"
        " AND player_discord_id = ?",
        (tee_time_id, discord_id),
    )
    if row:
        return "is_player"
    existing = await _fetchone(
        db_path,
        "SELECT 1 AS x FROM tee_time_witnesses WHERE tee_time_id = ?"
        " AND player_discord_id = ?",
        (tee_time_id, discord_id),
    )
    if existing:
        return "already"
    await _execute(
        db_path,
        "INSERT INTO tee_time_witnesses (tee_time_id, player_discord_id,"
        " joined_at, added_by) VALUES (?,?,?,?)",
        (tee_time_id, discord_id, utcnow_iso(), added_by),
    )
    return "ok"


async def remove_tee_time_witness(db_path, tee_time_id, discord_id) -> bool:
    _, rowcount = await _execute(
        db_path,
        "DELETE FROM tee_time_witnesses WHERE tee_time_id = ?"
        " AND player_discord_id = ?",
        (tee_time_id, discord_id),
    )
    return rowcount > 0


async def tee_time_participant_ids(db_path, tee_time_id) -> set:
    """Everyone playing in a tee time: the direct roster rows plus every
    member of any team on the roster (a team row names its rep; the
    whole team is playing). Used where "is this person in the tee
    time" must include team partners, not just roster reps."""
    rows = await _fetchall(
        db_path,
        "SELECT player_discord_id AS pid FROM tee_time_players"
        " WHERE tee_time_id = ?"
        " UNION"
        " SELECT tm.player_discord_id AS pid FROM tee_time_players tp"
        " JOIN team_members tm ON tm.team_id = tp.team_id"
        " WHERE tp.tee_time_id = ? AND tp.team_id IS NOT NULL",
        (tee_time_id, tee_time_id),
    )
    return {str(r["pid"]) for r in rows}


async def witness_co_submit_scorecard(db_path, card_id, witness_id) -> str:
    """A joined witness co-submits an awaiting scorecard: records who
    co-submitted and when, and clears the awaiting flag so the card
    enters the normal verify flow. Returns 'ok', 'missing', or
    'not_awaiting'."""
    card = await get_scorecard(db_path, card_id)
    if card is None:
        return "missing"
    if not card.get("awaiting_witness"):
        return "not_awaiting"
    await _execute(
        db_path,
        "UPDATE scorecards SET awaiting_witness = 0,"
        " witness_discord_id = ?, witness_submitted_at = ? WHERE id = ?",
        (witness_id, utcnow_iso(), card_id),
    )
    return "ok"


async def join_tee_time(db_path, tee_time_id, discord_id) -> str:
    """Returns 'ok', 'full', 'already', 'round_conflict', 'started', or 'missing'.

    'round_conflict': the player is already in a different tee time for the
    same tournament round. One tee time per player per round — no exceptions.
    'started': the round has started; no new players may join.
    """
    tt = await get_tee_time(db_path, tee_time_id)
    if tt is None:
        return "missing"
    if tt.get("started_at"):
        return "started"
    players = await get_tee_time_players(db_path, tee_time_id)
    if any(p["discord_id"] == discord_id for p in players):
        return "already"
    gga_format = await gga_teams_round_format(
        db_path, tt["tournament_id"], tt.get("round_number") or 1)
    if gga_format == "scramble":
        return "team_only"
    if gga_format == "strokeplay" and not await is_real_team_member(
            db_path, tt["tournament_id"], discord_id):
        return "not_team_member"
    conflict = await tee_time_for_round(
        db_path, tt["tournament_id"], tt.get("round_number") or 1, discord_id,
        exclude_tee_time_id=tee_time_id,
    )
    if conflict is not None:
        return "round_conflict"
    capacity = 4 if gga_format == "strokeplay" else (tt["max_players"] or 4)
    if len(players) >= capacity:
        return "full"
    await _execute(
        db_path,
        "INSERT OR IGNORE INTO tee_time_players (tee_time_id, player_discord_id)"
        " VALUES (?,?)",
        (tee_time_id, discord_id),
    )
    return "ok"


async def start_tournament_tee_time(db_path, tee_time_id, discord_id,
                                   is_admin=False) -> str:
    """Press Start Round on a tournament tee time.

    Only the tee time creator (or a server admin/owner) may start it.
    Returns 'ok', 'missing', 'not_creator', or 'already_started'.
    Sets started_at to the press time (UTC ISO); joining locks at this point.
    """
    tt = await get_tee_time(db_path, tee_time_id)
    if tt is None:
        return "missing"
    if tt.get("started_at"):
        return "already_started"
    if not is_admin:
        if str(tt.get("created_by")) != str(discord_id):
            return "not_creator"
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    await _execute(
        db_path,
        "UPDATE tee_times SET started_at = ? WHERE id = ?",
        (now, tee_time_id),
    )
    return "ok"


async def archive_tournament_tee_time_if_complete(db_path, tee_time_id) -> bool:
    """Archive a tournament tee time once every player has a verified card.

    Team formats (alt_shot/scramble): every repped team needs a verified
    shared team card instead. Returns True if newly archived.
    """
    tt = await get_tee_time(db_path, tee_time_id)
    if tt is None or tt.get("archived_at"):
        return False
    players = await get_tee_time_players(db_path, tee_time_id)
    if not players:
        return False
    t = await get_tournament(db_path, tt["tournament_id"])
    rn = tt.get("round_number") or 1
    # Shared-card rounds (alt_shot/scramble — including a Mixed
    # tournament's scramble rounds) need a verified shared team card per
    # repped team; every other round needs each player's own verified card.
    round_fmt = None
    if t is not None:
        rnd = await get_round(db_path, t["id"], rn)
        round_fmt = effective_round_format(t, rnd) if rnd else t["format"]
    if round_fmt in ("alt_shot", "scramble"):
        team_ids = {p["team_id"] for p in players if p.get("team_id")}
        if not team_ids:
            return False
        for tid in team_ids:
            card = await get_latest_team_card(db_path, tt["tournament_id"],
                                              tid, rn, shared_only=True)
            if card is None or card.get("status") != "verified":
                return False
    else:
        for p in players:
            card = await find_scorecard(
                db_path, tt["tournament_id"],
                player_discord_id=p["discord_id"],
                tee_time_id=tee_time_id,
                round_number=rn)
            if card is None or card.get("status") != "verified":
                return False
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    await _execute(
        db_path,
        "UPDATE tee_times SET archived_at = ? WHERE id = ?",
        (now, tee_time_id),
    )
    return True


async def leave_tee_time(db_path, tee_time_id, discord_id) -> bool:
    _, rowcount = await _execute(
        db_path,
        "DELETE FROM tee_time_players WHERE tee_time_id = ? AND player_discord_id = ?",
        (tee_time_id, discord_id),
    )
    return rowcount > 0


async def is_player_in_tee_time(db_path, tee_time_id, discord_id) -> bool:
    """Direct membership check — is this player in THIS tee time?

    Prefer this over get_player_tee_time() when gating an action on a specific
    tee time: get_player_tee_time() returns one arbitrary tee time per
    tournament, which misfires when a player is in several.
    """
    row = await _fetchone(
        db_path,
        "SELECT 1 FROM tee_time_players"
        " WHERE tee_time_id = ? AND player_discord_id = ?",
        (tee_time_id, discord_id),
    )
    return row is not None


async def tee_time_for_round(db_path, tournament_id, round_number,
                             discord_id,
                             exclude_tee_time_id=None) -> dict | None:
    """Another tee time in this tournament + round the player is in.

    One tee time per player per round — a submitted scorecard does NOT free
    the player to join a second one, because nobody may play a round twice.
    """
    rows = await _fetchall(
        db_path,
        "SELECT tt.* FROM tee_times tt"
        " JOIN tee_time_players tp ON tp.tee_time_id = tt.id"
        " WHERE tt.tournament_id = ? AND tt.round_number = ?"
        " AND tp.player_discord_id = ?",
        (tournament_id, round_number, discord_id),
    )
    for tt in rows:
        if exclude_tee_time_id is not None and tt["id"] == exclude_tee_time_id:
            continue
        return tt
    return None


async def find_round_card(db_path, tournament_id, discord_id,
                          round_number) -> dict | None:
    """The scorecard covering this player for this tournament + round, in any
    tee time — their own card, or a team card for a team they're on.

    Enforces one scorecard per round per member: a second card for the same
    round (even from a different tee time) is refused by the submit paths.
    """
    round_number = max(1, min(5, int(round_number or 1)))
    return await _fetchone(
        db_path,
        "SELECT s.*, tt.label AS tee_time_label"
        " FROM scorecards s JOIN tee_times tt ON tt.id = s.tee_time_id"
        " WHERE s.tournament_id = ? AND s.round_number = ?"
        " AND (s.player_discord_id = ?"
        "      OR (s.team_id IS NOT NULL AND s.player_discord_id IS NULL"
        "          AND EXISTS ("
        "            SELECT 1 FROM team_members tm"
        "            WHERE tm.team_id = s.team_id"
        "              AND tm.player_discord_id = ?)))"
        " ORDER BY s.submitted_at DESC LIMIT 1",
        (tournament_id, round_number, discord_id, discord_id),
    )


async def find_team_round_card(db_path, tournament_id, team_id,
                               round_number, *, shared_only: bool = False
                               ) -> dict | None:
    """The team's shared scorecard for a tournament round, in any tee time.

    Enforces one team card per round per team for alt-shot/scramble.
    ``shared_only`` restricts to the shared card (player NULL) — a Mixed
    tournament's strokeplay rounds file per-member cards under the same
    team_id, and those must never stand in for the shared card.
    """
    round_number = max(1, min(5, int(round_number or 1)))
    sql = ("SELECT s.*, tt.label AS tee_time_label"
           " FROM scorecards s JOIN tee_times tt ON tt.id = s.tee_time_id"
           " WHERE s.tournament_id = ? AND s.team_id = ?"
           " AND s.round_number = ?")
    if shared_only:
        sql += " AND s.player_discord_id IS NULL"
    sql += " ORDER BY s.submitted_at DESC LIMIT 1"
    return await _fetchone(
        db_path, sql, (tournament_id, team_id, round_number),
    )


async def find_team_round_tee_time(db_path, tournament_id, team_id,
                                   round_number) -> dict | None:
    """The tee time repping this team for a tournament round, if any.

    Backs the one-sheet-per-team-per-round rule.
    """
    return await _fetchone(
        db_path,
        "SELECT tt.* FROM tee_time_players tp"
        " JOIN tee_times tt ON tt.id = tp.tee_time_id"
        " WHERE tt.tournament_id = ? AND tp.team_id = ?"
        " AND tt.round_number = ? LIMIT 1",
        (tournament_id, team_id, max(1, min(5, int(round_number or 1)))),
    )


async def leave_all_tee_times(db_path, tournament_id, discord_id) -> int:
    """Remove a player from every tee time they're in for this tournament.
    Returns the number of tee times left."""
    rows = await _fetchall(
        db_path,
        "SELECT tt.id FROM tee_times tt"
        " JOIN tee_time_players tp ON tp.tee_time_id = tt.id"
        " WHERE tt.tournament_id = ? AND tp.player_discord_id = ?",
        (tournament_id, discord_id),
    )
    for r in rows:
        await leave_tee_time(db_path, r["id"], discord_id)
    return len(rows)


async def get_player_tee_time(db_path, tournament_id, discord_id) -> dict | None:
    return await _fetchone(
        db_path,
        "SELECT tt.* FROM tee_times tt JOIN tee_time_players tp ON tp.tee_time_id = tt.id"
        " WHERE tt.tournament_id = ? AND tp.player_discord_id = ? LIMIT 1",
        (tournament_id, discord_id),
    )


async def list_player_tee_times(db_path, tournament_id, discord_id) -> list[dict]:
    """Every live (non-archived) tee time the player is on in one
    tournament, earliest first — id, round number and start only.

    Powers the Profile "My events" tap-through (Cayden 2026-12-30):
    the app offers jumping straight to one of your own tee times.
    Only the requesting player's own tee times are ever returned;
    archived ones are excluded because they open in the admin
    Archive, not the tee-time detail screen.
    """
    return await _fetchall(
        db_path,
        "SELECT tt.id, tt.round_number, tt.starts_at FROM tee_times tt"
        " JOIN tee_time_players tp ON tp.tee_time_id = tt.id"
        " WHERE tt.tournament_id = ? AND tp.player_discord_id = ?"
        " AND tt.archived_at IS NULL"
        " ORDER BY tt.starts_at ASC, tt.id ASC",
        (tournament_id, discord_id),
    )


async def get_reminder_due(db_path, now_iso: str, horizon_iso: str) -> list[dict]:
    """Tee times starting after now but within the horizon.

    Both bounds are Python-generated ISO-8601 strings in identical format, so
    lexicographic comparison is chronological (avoids SQLite datetime() which
    normalizes to a different string format).
    """
    return await _fetchall(
        db_path,
        "SELECT * FROM tee_times WHERE starts_at IS NOT NULL AND starts_at > ?"
        " AND starts_at <= ? AND (reminded_30 = 0 OR reminded_5 = 0)",
        (now_iso, horizon_iso),
    )


async def mark_reminded(db_path, tee_time_id, kind: str) -> None:
    col = "reminded_30" if kind == "30" else "reminded_5"
    await _execute(db_path, f"UPDATE tee_times SET {col} = 1 WHERE id = ?",
                   (tee_time_id,))
    # NOTE: column name is chosen from a fixed pair above, never user input.


# ------------------------------------------------------------ join requests
async def create_join_request(db_path, tee_time_id, discord_id,
                              team_id=None) -> str:
    """Create a PENDING join request for someone else's tee time.

    team_id: the tournament team the requester reps (alt-shot). Returns
    'ok', 'pending' (already has a pending request for this tee time),
    'already' (already in the tee time), 'full' (tee time is full),
    or 'missing' (no such tee time).
    """
    tt = await get_tee_time(db_path, tee_time_id)
    if tt is None:
        return "missing"
    players = await get_tee_time_players(db_path, tee_time_id)
    if any(p["discord_id"] == discord_id for p in players):
        return "already"
    gga_format = await gga_teams_round_format(
        db_path, tt["tournament_id"], tt.get("round_number") or 1)
    if gga_format == "scramble":
        # Nobody may request into a separate team's scramble sheet.
        # An empty sheet may still receive a team request.
        if players:
            return "full"
        if team_id is None:
            return "team_only"
    elif gga_format == "strokeplay":
        if not await is_real_team_member(
                db_path, tt["tournament_id"], discord_id):
            return "not_team_member"
        team_id = None  # individual cards, regardless of team
    capacity = (1 if gga_format == "scramble"
                else 4 if gga_format == "strokeplay"
                else (tt["max_players"] or 4))
    if len(players) >= capacity:
        return "full"
    existing = await _fetchone(
        db_path,
        "SELECT id FROM join_requests WHERE tee_time_id = ? AND player_discord_id = ?"
        " AND status = 'pending'",
        (tee_time_id, discord_id),
    )
    if existing:
        return "pending"
    try:
        await _execute(
            db_path,
            "INSERT INTO join_requests (tee_time_id, player_discord_id, team_id, status, created_at)"
            " VALUES (?, ?, ?, 'pending', ?)",
            (tee_time_id, discord_id, team_id, utcnow_iso()),
        )
    except Exception:
        # Partial unique index race: treat as already pending.
        return "pending"
    return "ok"


async def get_join_request(db_path, request_id) -> dict | None:
    return await _fetchone(db_path, "SELECT * FROM join_requests WHERE id = ?",
                           (request_id,))


async def get_pending_request(db_path, tee_time_id, discord_id) -> dict | None:
    return await _fetchone(
        db_path,
        "SELECT * FROM join_requests WHERE tee_time_id = ? AND player_discord_id = ?"
        " AND status = 'pending'",
        (tee_time_id, discord_id),
    )


async def list_pending_join_requests(db_path, tee_time_id=None) -> list[dict]:
    """Pending requests; all guilds when tee_time_id is None (used to
    re-attach persistent Accept/Decline buttons after a restart)."""
    sql = ("SELECT jr.*, tt.tournament_id, tt.label AS tee_time_label,"
           " tt.created_by AS tee_time_creator, tt.channel_id"
           " FROM join_requests jr JOIN tee_times tt ON tt.id = jr.tee_time_id"
           " WHERE jr.status = 'pending'")
    params: list = []
    if tee_time_id is not None:
        sql += " AND jr.tee_time_id = ?"
        params.append(tee_time_id)
    sql += " ORDER BY jr.created_at ASC"
    return await _fetchall(db_path, sql, tuple(params))


async def decide_join_request(db_path, request_id, decision, decided_by) -> dict | None:
    """Mark a request 'accepted' or 'declined'. Returns the updated row.

    Only transitions pending requests; returns None when the request is
    missing or already decided.
    """
    req = await get_join_request(db_path, request_id)
    if req is None or req["status"] != "pending":
        return None
    if decision not in ("accepted", "declined"):
        raise ValueError("decision must be 'accepted' or 'declined'")
    await _execute(
        db_path,
        "UPDATE join_requests SET status = ?, decided_at = ?, decided_by = ?"
        " WHERE id = ? AND status = 'pending'",
        (decision, utcnow_iso(), decided_by, request_id),
    )
    return await get_join_request(db_path, request_id)


async def expire_join_requests_for_tournament(db_path, tournament_id) -> int:
    """Decline all pending join requests on a tournament's tee times.

    Called when a tournament completes so stale requests can't linger.
    Returns the number of requests expired.
    """
    _, rowcount = await _execute(
        db_path,
        "UPDATE join_requests SET status = 'declined', decided_at = ?"
        " WHERE status = 'pending' AND tee_time_id IN"
        " (SELECT id FROM tee_times WHERE tournament_id = ?)",
        (utcnow_iso(), tournament_id),
    )
    return rowcount


# -------------------------------------------------------------- side quests
async def log_side_quest(db_path, guild_id, quest_group, format, course, holes,
                         entries: list[tuple[str, list[int]]], logged_by) -> str:
    """Log one casual round. entries = [(player_name, scores), ...].

    One row per player-round; all rows share quest_group so a round stays
    together. Returns the quest_group id.
    """
    logged_at = utcnow_iso()
    for player_name, scores in entries:
        await _execute(
            db_path,
            "INSERT INTO side_quests (guild_id, quest_group, format, course, holes,"
            " player_name, scores_json, total, logged_by, logged_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (guild_id, quest_group, format, course, holes, player_name,
             json.dumps(scores), sum(scores), logged_by, logged_at),
        )
    return quest_group


async def side_quest_bests(db_path, guild_id, player_name=None, course=None,
                           format=None) -> list[dict]:
    """Lowest total per player per format+course (personal/course bests)."""
    sql = ("SELECT format, course, player_name, MIN(total) AS best,"
           " COUNT(*) AS rounds FROM side_quests WHERE guild_id = ?")
    params: list = [guild_id]
    if player_name:
        sql += " AND player_name = ? COLLATE NOCASE"
        params.append(player_name)
    if course:
        sql += " AND course = ? COLLATE NOCASE"
        params.append(course)
    if format:
        sql += " AND format = ?"
        params.append(format)
    sql += " GROUP BY format, course, player_name ORDER BY format, course, best ASC"
    return await _fetchall(db_path, sql, tuple(params))


async def side_quest_recent(db_path, guild_id, limit=10) -> list[dict]:
    """Most recent logged rounds, grouped (one entry per round)."""
    groups = await _fetchall(
        db_path,
        "SELECT DISTINCT quest_group, format, course, holes, logged_at"
        " FROM side_quests WHERE guild_id = ? ORDER BY logged_at DESC, quest_group DESC"
        " LIMIT ?",
        (guild_id, limit),
    )
    out = []
    for g in groups:
        rows = await _fetchall(
            db_path,
            "SELECT player_name, total FROM side_quests WHERE quest_group = ?"
            " ORDER BY total ASC",
            (g["quest_group"],),
        )
        out.append({**g, "players": rows})
    return out


# ------------------------------------------------------------------- seasons
async def create_season(db_path, guild_id, name, created_by,
                      start_date: str | None = None,
                      end_date: str | None = None,
                      league: str = "protour") -> int:
    """Create a season in a league (validated; direct db callers fall
    back to 'protour' — the API and the bot require it explicitly)."""
    league = validate_league(league)
    lastrowid, _ = await _execute(
        db_path,
        "INSERT INTO seasons (guild_id, name, league, status, created_by, created_at,"
        " start_date, end_date)"
        " VALUES (?,?,?,'active',?,?,?,?)",
        (guild_id, name, league, created_by, utcnow_iso(), start_date, end_date),
    )
    return lastrowid


async def get_season(db_path, season_id) -> dict | None:
    return await _fetchone(db_path, "SELECT * FROM seasons WHERE id = ?",
                           (season_id,))


async def get_active_season(db_path, guild_id) -> dict | None:
    return await _fetchone(
        db_path,
        "SELECT * FROM seasons WHERE guild_id = ? AND status = 'active'"
        " ORDER BY id DESC LIMIT 1",
        (guild_id,),
    )


async def get_active_seasons(db_path, guild_id) -> list[dict]:
    """All active seasons (oldest first) for auto-linking new tournaments."""
    return await _fetchall(
        db_path,
        "SELECT * FROM seasons WHERE guild_id = ? AND status = 'active'"
        " ORDER BY id ASC",
        (guild_id,),
    )


async def list_seasons(db_path, guild_id, league=None) -> list[dict]:
    sql = (
        "SELECT s.*, (SELECT COUNT(*) FROM season_tournaments st"
        " WHERE st.season_id = s.id) AS tournament_count"
        " FROM seasons s WHERE s.guild_id = ?"
    )
    params: list = [guild_id]
    if league is not None:
        sql += " AND s.league = ?"
        params.append(validate_league(league))
    sql += " ORDER BY s.id DESC"
    return await _fetchall(db_path, sql, tuple(params))


async def complete_season(db_path, season_id) -> bool:
    _, rowcount = await _execute(
        db_path,
        "UPDATE seasons SET status = 'completed' WHERE id = ? AND status = 'active'",
        (season_id,),
    )
    return rowcount > 0


# NOTE: _UNSET is defined once above (update_tournament's sentinel) and
# shared here — a second `_UNSET = object()` would rebind the name and
# break every `is not _UNSET` guard evaluated after it.
async def update_season_dates(db_path, season_id, *, start_date=_UNSET,
                              end_date=_UNSET) -> bool:
    """Update an active season's date window. Only the provided fields are
    changed (explicit None clears that end). False when the season is
    missing or not active."""
    sets, params = [], []
    if start_date is not _UNSET:
        sets.append("start_date = ?")
        params.append(start_date)
    if end_date is not _UNSET:
        sets.append("end_date = ?")
        params.append(end_date)
    if not sets:
        return True
    params.append(season_id)
    _, rowcount = await _execute(
        db_path,
        f"UPDATE seasons SET {', '.join(sets)}"
        " WHERE id = ? AND status = 'active'",
        tuple(params),
    )
    return rowcount > 0


async def update_season_league(db_path, season_id, league) -> bool:
    """Move an active season to another league. False when the season is
    missing or not active. Callers must check the season's linked
    tournaments first — a season may only move when every tournament
    linked to it already plays in the new league."""
    league = validate_league(league)
    _, rowcount = await _execute(
        db_path,
        "UPDATE seasons SET league = ? WHERE id = ? AND status = 'active'",
        (league, season_id),
    )
    return rowcount > 0


async def add_tournament_to_season(db_path, season_id, tournament_id) -> bool:
    """Link a tournament to a season. False when already linked."""
    _, rowcount = await _execute(
        db_path,
        "INSERT OR IGNORE INTO season_tournaments (season_id, tournament_id)"
        " VALUES (?,?)",
        (season_id, tournament_id),
    )
    return rowcount == 1


async def remove_tournament_from_season(db_path, season_id,
                                        tournament_id) -> bool:
    """Unlink a tournament from a season. False when it wasn't linked.

    Does NOT touch season_points — callers moving a completed
    tournament delete its points rows explicitly (delete_season_points)
    so the old season's standings stop counting it.
    """
    _, rowcount = await _execute(
        db_path,
        "DELETE FROM season_tournaments WHERE season_id = ?"
        " AND tournament_id = ?",
        (season_id, tournament_id),
    )
    return rowcount > 0


async def delete_season_points(db_path, season_id, tournament_id) -> int:
    """Remove a tournament's points rows from one season. Returns the
    number of rows deleted."""
    _, rowcount = await _execute(
        db_path,
        "DELETE FROM season_points WHERE season_id = ?"
        " AND tournament_id = ?",
        (season_id, tournament_id),
    )
    _, placeholder_count = await _execute(
        db_path,
        "DELETE FROM placeholder_season_points WHERE season_id = ?"
        " AND tournament_id = ?",
        (season_id, tournament_id),
    )
    return rowcount + placeholder_count


async def get_season_tournaments(db_path, season_id) -> list[dict]:
    return await _fetchall(
        db_path,
        "SELECT t.* FROM tournaments t JOIN season_tournaments st"
        " ON st.tournament_id = t.id WHERE st.season_id = ? ORDER BY t.id ASC",
        (season_id,),
    )


async def get_teams_board_config(db_path, guild_id, season_id) -> list[dict]:
    """Admin correction rows for the native GGA Teams boards
    (src/teams_boards.py): one row per (week, kind) override, with
    ``data`` already JSON-decoded (None when the stored text is not
    valid JSON — the caller then falls back to the defaults). Kinds:
    'matchups', 'historical_finals', 'penalties'."""
    rows = await _fetchall(
        db_path,
        "SELECT * FROM teams_board_config WHERE guild_id = ?"
        " AND season_id = ? ORDER BY week, kind",
        (str(guild_id), season_id),
    )
    for row in rows:
        try:
            row["data"] = json.loads(row["data"])
        except (ValueError, TypeError):
            row["data"] = None
    return rows


async def set_teams_board_config(db_path, guild_id, season_id, week, kind,
                                 data, updated_by) -> None:
    """Upsert one Teams-board correction row. ``data`` is any
    JSON-serializable value; None is stored as a JSON null, which
    src/teams_boards.resolve_config reads as "no value for this
    week" — the way an admin clears a seeded default (e.g. the
    Week 1 historical finals) without deleting history. Use
    delete_teams_board_config to remove a correction entirely."""
    await _execute(
        db_path,
        "INSERT INTO teams_board_config"
        " (guild_id, season_id, week, kind, data, updated_by, updated_at)"
        " VALUES (?,?,?,?,?,?,?)"
        " ON CONFLICT(guild_id, season_id, week, kind) DO UPDATE SET"
        " data = excluded.data, updated_by = excluded.updated_by,"
        " updated_at = excluded.updated_at",
        (str(guild_id), season_id, week, kind, json.dumps(data),
         updated_by, utcnow_iso()),
    )


async def delete_teams_board_config(db_path, guild_id, season_id, week,
                                    kind) -> bool:
    """Remove one Teams-board correction row entirely, so the
    built-in default applies again. True when a row was removed."""
    _, rowcount = await _execute(
        db_path,
        "DELETE FROM teams_board_config WHERE guild_id = ?"
        " AND season_id = ? AND week = ? AND kind = ?",
        (str(guild_id), season_id, week, kind),
    )
    return bool(rowcount)


async def get_seasons_for_tournament(db_path, tournament_id,
                                     status="active") -> list[dict]:
    """Seasons a tournament is linked to. status=None returns every
    link regardless of season status (the season-assignment views)."""
    if status is None:
        return await _fetchall(
            db_path,
            "SELECT s.* FROM seasons s JOIN season_tournaments st"
            " ON st.season_id = s.id WHERE st.tournament_id = ?",
            (tournament_id,),
        )
    return await _fetchall(
        db_path,
        "SELECT s.* FROM seasons s JOIN season_tournaments st ON st.season_id = s.id"
        " WHERE st.tournament_id = ? AND s.status = ?",
        (tournament_id, status),
    )


async def record_season_points(db_path, season_id, tournament_id,
                               rows: list[tuple[str, int, int]]) -> int:
    """Insert per-player points rows: [(player_discord_id, position, points)].

    INSERT OR IGNORE makes re-awards idempotent. Returns rows inserted.
    """
    count = 0
    for player_discord_id, position, points in rows:
        _, rowcount = await _execute(
            db_path,
            "INSERT OR IGNORE INTO season_points"
            " (season_id, tournament_id, player_discord_id, position, points)"
            " VALUES (?,?,?,?,?)",
            (season_id, tournament_id, player_discord_id, position, points),
        )
        count += rowcount
    return count


async def get_season_standings(db_path, season_id) -> list[dict]:
    """Aggregate official points for real players and placeholders."""
    rows = await _fetchall(
        db_path,
        "SELECT sp.player_discord_id AS discord_id,"
        " COALESCE(p.display_name, sp.player_discord_id) AS display_name,"
        " p.golfplus_handle,"
        " SUM(sp.points) AS total_points,"
        " COUNT(DISTINCT sp.tournament_id) AS tournaments_played"
        " FROM season_points sp"
        " LEFT JOIN players p ON p.discord_id = sp.player_discord_id"
        " WHERE sp.season_id = ?"
        " GROUP BY sp.player_discord_id"
        " ORDER BY total_points DESC, tournaments_played DESC, discord_id ASC",
        (season_id,),
    )
    for r in rows:
        r.update({"placeholder_id": None, "is_placeholder": False})
    rows += await _fetchall(
        db_path,
        "SELECT NULL AS discord_id, p.display_name,"
        " NULL AS golfplus_handle, SUM(sp.points) AS total_points,"
        " COUNT(DISTINCT sp.tournament_id) AS tournaments_played,"
        " p.id AS placeholder_id, 1 AS is_placeholder"
        " FROM placeholder_season_points sp"
        " JOIN league_placeholders p ON p.id = sp.placeholder_id"
        " WHERE sp.season_id = ? AND sp.transferred_to IS NULL"
        " GROUP BY p.id",
        (season_id,),
    )
    return sorted(rows, key=lambda r: (-r["total_points"],
                                       -r["tournaments_played"],
                                       r["display_name"].lower()))


# ------------------------------------------------------------------- wallet
# In-app credits (Cayden 2026-12-09). The ledger is append-only in
# spirit: balances are SUM(amount) per player, and purse payouts are
# corrected by deleting + re-paying (never by editing an entry in
# place) so a wrong purse stays fixable. bet_stake / bet_payout are
# reserved types for the betting step — no betting logic writes them yet.
async def ensure_starting_balance(db_path, discord_id) -> bool:
    """Grant the one-time 1,000-credit starting balance. Returns True
    when a new entry was created, False when the player already has one."""
    _, rowcount = await _execute(
        db_path,
        "INSERT INTO wallet_ledger (player_discord_id, amount, type,"
        " description, created_at)"
        " SELECT ?, ?, 'starting_balance',"
        " 'Welcome bonus — 1,000 starting credits', ?"
        " WHERE NOT EXISTS (SELECT 1 FROM wallet_ledger"
        " WHERE player_discord_id = ? AND type = 'starting_balance')",
        (discord_id, WALLET_STARTING_BALANCE, utcnow_iso(), discord_id),
    )
    return rowcount > 0


async def add_wallet_entry(db_path, discord_id, amount, type,
                           tournament_id=None, round_id=None,
                           description=None) -> int:
    """Append one ledger entry. Returns the entry id."""
    if type not in WALLET_ENTRY_TYPES:
        raise ValueError(f"Unknown wallet entry type '{type}'")
    lastrowid, _ = await _execute(
        db_path,
        "INSERT INTO wallet_ledger (player_discord_id, amount, type,"
        " tournament_id, round_id, description, created_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (discord_id, amount, type, tournament_id, round_id, description,
         utcnow_iso()),
    )
    return lastrowid


async def get_wallet_balance(db_path, discord_id) -> int:
    """Current credit balance: SUM(amount) over the player's ledger."""
    row = await _fetchone(
        db_path,
        "SELECT COALESCE(SUM(amount), 0) AS balance FROM wallet_ledger"
        " WHERE player_discord_id = ?",
        (discord_id,),
    )
    return int(row["balance"]) if row else 0


async def get_wallet_entries(db_path, discord_id, limit=50,
                             offset=0) -> list[dict]:
    """Most-recent-first ledger entries, with the tournament name when
    the entry is tied to one."""
    return await _fetchall(
        db_path,
        "SELECT w.*, t.name AS tournament_name FROM wallet_ledger w"
        " LEFT JOIN tournaments t ON t.id = w.tournament_id"
        " WHERE w.player_discord_id = ?"
        " ORDER BY w.created_at DESC, w.id DESC LIMIT ? OFFSET ?",
        (discord_id, limit, offset),
    )


async def get_wallet_earnings(db_path, discord_id) -> list[dict]:
    """Per-tournament purse earnings: tournament, total credits, and
    the event's end date. Most recent first. The finishing position is
    NOT here — season_points only records it when the event counts
    toward a season, so the API looks it up from the final standings
    instead (see api/main.py get_my_earnings)."""
    return await _fetchall(
        db_path,
        "SELECT w.tournament_id, t.name AS tournament_name,"
        " SUM(w.amount) AS amount, t.end_date AS date,"
        " MAX(w.created_at) AS earned_at"
        " FROM wallet_ledger w"
        " JOIN tournaments t ON t.id = w.tournament_id"
        " WHERE w.player_discord_id = ? AND w.type = 'purse_earning'"
        " GROUP BY w.tournament_id"
        " ORDER BY earned_at DESC",
        (discord_id,),
    )


async def has_purse_payout(db_path, tournament_id) -> bool:
    """True when this tournament already has purse_earning entries —
    the idempotency guard for finalization (a re-run must not double-pay)."""
    row = await _fetchone(
        db_path,
        "SELECT COUNT(*) AS c FROM wallet_ledger"
        " WHERE tournament_id = ? AND type = 'purse_earning'",
        (tournament_id,),
    )
    return bool(row and row["c"])


async def delete_purse_payout(db_path, tournament_id) -> int:
    """Remove a tournament's purse_earning entries (purse correction:
    a wrong purse is fixed by deleting the old payout and re-paying).
    Returns the number of rows deleted."""
    _, rowcount = await _execute(
        db_path,
        "DELETE FROM wallet_ledger WHERE tournament_id = ?"
        " AND type = 'purse_earning'",
        (tournament_id,),
    )
    return rowcount


# ------------------------------------------------------------------- leaders
async def get_leader(db_path, tournament_id) -> dict | None:
    """Stored lead-change baseline for a tournament (or None)."""
    return await _fetchone(
        db_path, "SELECT * FROM tournament_leaders WHERE tournament_id = ?",
        (tournament_id,),
    )


async def set_leader(db_path, tournament_id, leader_key, leader_sort) -> None:
    await _execute(
        db_path,
        "INSERT INTO tournament_leaders (tournament_id, leader_key, leader_sort)"
        " VALUES (?,?,?)"
        " ON CONFLICT(tournament_id) DO UPDATE SET"
        " leader_key = excluded.leader_key, leader_sort = excluded.leader_sort",
        (tournament_id, leader_key, leader_sort),
    )


# ---------------------------------------------------------------- scorecards
def _merge_hole_times(old_scores: list, old_times: list | None,
                     new_scores: list, now: str) -> list:
    """Per-hole entry timestamps for a scorecard write.

    Each hole is stamped with ``now`` when its incoming score is non-null
    and either has no stamp yet or its score changed; otherwise the
    existing stamp is kept. Final submits therefore preserve live-entry
    times instead of clobbering them.
    """
    n = len(new_scores)
    old_times = list(old_times or [])
    old_times = (old_times + [None] * n)[:n]
    old_scores = list(old_scores or [])
    out = []
    for i, s in enumerate(new_scores):
        if s is not None and (old_times[i] is None
                              or (i < len(old_scores)
                                  and s != old_scores[i])):
            out.append(now)
        else:
            out.append(old_times[i])
    return out


async def upsert_scorecard(db_path, tournament_id, player_id, team_id, tee_time_id,
                           scores: list[int | None], status: str,
                           submitted_by: str | None = None,
                           round_number: int = 1,
                           witness_name: str | None = None,
                           casual_tee_time_id: str | None = None,
                           awaiting_witness: bool = False) -> int:
    """Insert or update a scorecard. scores may contain None for holes not
    yet played (live entry); total covers entered holes only.

    Card identity: best_ball matches per member (player + team); shared team
    formats (alt_shot/scramble) match per team; stroke matches per player.
    Casual cards pass casual_tee_time_id (tournament_id must be None then);
    casual cards are always per-player (team_id None, round 1).
    """
    holes_json = json.dumps(scores)
    total = sum(s for s in scores if s is not None)
    now = utcnow_iso()
    round_number = max(1, min(5, int(round_number or 1)))
    witness_name = (witness_name or "").strip()[:80] or None
    if casual_tee_time_id is not None:
        scope_where = "tournament_id IS NULL AND casual_tee_time_id = ?"
        scope_params: tuple = (casual_tee_time_id,)
    else:
        scope_where = "tournament_id = ? AND casual_tee_time_id IS NULL"
        scope_params = (tournament_id,)
    if team_id is not None and player_id is not None:
        # best_ball: each member has their own card.
        existing = await _fetchone(
            db_path,
            "SELECT id, holes_json, hole_times_json FROM scorecards WHERE " + scope_where +
            " AND player_discord_id = ? AND team_id = ?"
            " AND IFNULL(tee_time_id, -1) = IFNULL(?, -1)"
            " AND round_number = ?"
            " ORDER BY submitted_at DESC LIMIT 1",
            scope_params + (player_id, team_id, tee_time_id, round_number),
        )
    elif team_id is not None:
        existing = await _fetchone(
            db_path,
            "SELECT id, holes_json, hole_times_json FROM scorecards WHERE " + scope_where +
            " AND team_id = ?"
            " AND IFNULL(tee_time_id, -1) = IFNULL(?, -1)"
            " AND round_number = ?"
            " ORDER BY submitted_at DESC LIMIT 1",
            scope_params + (team_id, tee_time_id, round_number),
        )
    else:
        existing = await _fetchone(
            db_path,
            "SELECT id, holes_json, hole_times_json FROM scorecards WHERE " + scope_where +
            " AND player_discord_id = ?"
            " AND IFNULL(tee_time_id, -1) = IFNULL(?, -1)"
            " AND team_id IS NULL AND round_number = ?"
            " ORDER BY submitted_at DESC LIMIT 1",
            scope_params + (player_id, tee_time_id, round_number),
        )
    if existing:
        old_times = (json.loads(existing["hole_times_json"])
                     if existing.get("hole_times_json") else None)
        new_times = _merge_hole_times(json.loads(existing["holes_json"]),
                                      old_times, scores, now)
        await _execute(
            db_path,
            "UPDATE scorecards SET holes_json = ?, total = ?, status = ?,"
            " submitted_at = ?, verified_by = NULL, submitted_by = ?,"
            " witness_name = ?, hole_times_json = ?, awaiting_witness = ?,"
            " witness_discord_id = NULL, witness_submitted_at = NULL"
            " WHERE id = ?",
            (holes_json, total, status, now, submitted_by, witness_name,
             json.dumps(new_times), 1 if awaiting_witness else 0,
             existing["id"]),
        )
        if status in ("pending", "verified"):
            await suppress_imported_score_for_card(
                db_path, tournament_id, round_number, player_id, team_id)
        return existing["id"]
    new_times = [now if s is not None else None for s in scores]
    lastrowid, _ = await _execute(
        db_path,
        "INSERT INTO scorecards (tournament_id, casual_tee_time_id,"
        " round_number, player_discord_id,"
        " team_id, tee_time_id, holes_json, total, status, submitted_at,"
        " submitted_by, witness_name, hole_times_json, awaiting_witness)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (tournament_id, casual_tee_time_id, round_number, player_id, team_id,
         tee_time_id, holes_json, total, status, now, submitted_by,
         witness_name, json.dumps(new_times), 1 if awaiting_witness else 0),
    )
    if status in ("pending", "verified"):
        await suppress_imported_score_for_card(
            db_path, tournament_id, round_number, player_id, team_id)
    return lastrowid


async def save_partial_scorecard(db_path, tournament_id, player_id, team_id,
                                 tee_time_id, scores: list[int | None],
                                 submitted_by: str | None = None,
                                 round_number: int = 1) -> int:
    """Live hole-by-hole save. scores is full-length with None for holes not
    yet played; non-null holes merge over the existing card so partners can
    enter on the same team card (or a player on their own) concurrently.

    The card is (re)created with status 'in_progress' — unless the existing
    card is already complete (pending/verified), in which case its status
    is preserved (crew correcting a submitted card). A no-op merge when
    nothing changed keeps the same row and returns its id.
    """
    round_number = max(1, min(5, int(round_number or 1)))
    holes_count = len(scores)
    now = utcnow_iso()
    # Single-connection transaction: two partners tapping the same shared
    # team card can't interleave a read-modify-write and lose a hole.
    con = await _open(db_path)
    try:
        con.row_factory = aiosqlite.Row
        await con.execute("BEGIN IMMEDIATE")
        if team_id is not None and player_id is not None:
            # best_ball: one card per member.
            q = ("SELECT * FROM scorecards WHERE tournament_id = ?"
                 " AND player_discord_id = ? AND team_id = ?"
                 " AND IFNULL(tee_time_id, -1) = IFNULL(?, -1)"
                 " AND round_number = ? ORDER BY submitted_at DESC LIMIT 1")
            params = (tournament_id, player_id, team_id, tee_time_id,
                      round_number)
        elif team_id is not None:
            q = ("SELECT * FROM scorecards WHERE tournament_id = ?"
                 " AND team_id = ?"
                 " AND IFNULL(tee_time_id, -1) = IFNULL(?, -1)"
                 " AND round_number = ? ORDER BY submitted_at DESC LIMIT 1")
            params = (tournament_id, team_id, tee_time_id, round_number)
        else:
            q = ("SELECT * FROM scorecards WHERE tournament_id = ?"
                 " AND player_discord_id = ?"
                 " AND IFNULL(tee_time_id, -1) = IFNULL(?, -1)"
                 " AND team_id IS NULL AND round_number = ?"
                 " ORDER BY submitted_at DESC LIMIT 1")
            params = (tournament_id, player_id, tee_time_id, round_number)
        cur = await con.execute(q, params)
        existing = await cur.fetchone()
        if existing:
            existing = dict(existing)
            cur_scores = json.loads(existing["holes_json"])
            if len(cur_scores) != holes_count:
                raise ValueError(
                    f"Partial card has {len(cur_scores)} holes,"
                    f" expected {holes_count}."
                )
            merged = [
                new if new is not None else old
                for old, new in zip(cur_scores, scores)
            ]
            old_times = (json.loads(existing["hole_times_json"])
                         if existing.get("hole_times_json") else None)
            merged_times = _merge_hole_times(cur_scores, old_times, scores,
                                             now)
            norm_old_times = ((list(old_times or []) + [None] * holes_count)
                              [:holes_count])
            keep_status = (existing["status"]
                           if existing["status"] != "in_progress"
                           else "in_progress")
            if (merged == cur_scores and merged_times == norm_old_times
                    and existing["status"] == keep_status):
                await con.execute("ROLLBACK")
                return existing["id"]
            total = sum(s for s in merged if s is not None)
            await con.execute(
                "UPDATE scorecards SET holes_json = ?, total = ?, status = ?,"
                " submitted_at = ?, submitted_by = ?, hole_times_json = ?"
                " WHERE id = ?",
                (json.dumps(merged), total, keep_status, now,
                 submitted_by or existing.get("submitted_by"),
                 json.dumps(merged_times), existing["id"]),
            )
            await con.commit()
            return existing["id"]
        total = sum(s for s in scores if s is not None)
        new_times = [now if s is not None else None for s in scores]
        cur = await con.execute(
            "INSERT INTO scorecards (tournament_id, round_number,"
            " player_discord_id, team_id, tee_time_id, holes_json, total,"
            " status, submitted_at, submitted_by, hole_times_json)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (tournament_id, round_number, player_id, team_id, tee_time_id,
             json.dumps(scores), total, "in_progress", now, submitted_by,
             json.dumps(new_times)),
        )
        await con.commit()
        return cur.lastrowid
    except Exception:
        try:
            await con.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        await con.close()


async def update_scorecard_holes(db_path, card_id, scores) -> dict | None:
    """Admin correction of a card's hole scores, in place (Cayden
    2026-12-30): replaces holes_json/total and merges hole times the
    way upsert_scorecard does, but preserves everything else about the
    card — status, submitter, verifier, witness state, submitted_at —
    so a corrected card keeps its place in the submission order and
    its verification standing. Every leaderboard number derives from
    holes/total at read time, so the board follows the correction on
    its next read. Returns the updated card row, or None when the
    card is gone."""
    card = await get_scorecard(db_path, card_id)
    if card is None:
        return None
    try:
        old_scores = json.loads(card["holes_json"])
    except (ValueError, TypeError):
        old_scores = []
    old_times = (json.loads(card["hole_times_json"])
                 if card.get("hole_times_json") else None)
    now = utcnow_iso()
    new_times = _merge_hole_times(old_scores, old_times, scores, now)
    total = sum(s for s in scores if s is not None)
    await _execute(
        db_path,
        "UPDATE scorecards SET holes_json = ?, total = ?,"
        " hole_times_json = ? WHERE id = ?",
        (json.dumps(scores), total, json.dumps(new_times), card_id),
    )
    return await get_scorecard(db_path, card_id)


async def has_completed_round_card(db_path, tournament_id, player_discord_id,
                                   round_number) -> bool:
    """True when the player has a submitted card for the round.

    "Submitted" = status pending or verified — the round was actually
    played. An in-progress (live) card doesn't count: the round isn't
    finished yet. Backs the play-in-order rule.
    """
    row = await _fetchone(
        db_path,
        "SELECT 1 FROM scorecards WHERE tournament_id = ?"
        " AND player_discord_id = ? AND round_number = ?"
        " AND status IN ('pending', 'verified') LIMIT 1",
        (tournament_id, player_discord_id, round_number),
    )
    if row is not None:
        return True
    row = await _fetchone(
        db_path,
        "SELECT 1 FROM imported_scores WHERE tournament_id = ?"
        " AND round_number = ? AND to_par IS NOT NULL AND suppressed = 0"
        " AND (player_discord_id = ? OR (kind = 'team' AND team_id IN"
        " (SELECT team_id FROM team_members WHERE player_discord_id = ?)))"
        " LIMIT 1",
        (tournament_id, round_number, player_discord_id, player_discord_id))
    return row is not None


async def completed_round_numbers(db_path, tournament_id,
                                  player_discord_id) -> list[int]:
    """Sorted round numbers the player has finished in this tournament.

    A round counts as finished with a submitted card (pending or verified —
    same definition as has_completed_round_card): either the player's own
    card, or a team card for any team the player belongs to in this
    tournament (team cards count for every member). In-progress cards don't
    count. Backs the app's tee-time round picker, which hides rounds the
    player can no longer book.
    """
    rows = await _fetchall(
        db_path,
        "SELECT DISTINCT round_number FROM scorecards"
        " WHERE tournament_id = ? AND status IN ('pending', 'verified')"
        " AND (player_discord_id = ? OR team_id IN"
        " (SELECT team_id FROM team_members WHERE player_discord_id = ?))"
        " ORDER BY round_number",
        (tournament_id, player_discord_id, player_discord_id),
    )
    done = {r["round_number"] for r in rows}
    done.update(r["round_number"] for r in await _fetchall(
        db_path,
        "SELECT DISTINCT round_number FROM imported_scores"
        " WHERE tournament_id = ? AND to_par IS NOT NULL AND suppressed = 0"
        " AND (player_discord_id = ? OR (kind = 'team' AND team_id IN"
        " (SELECT team_id FROM team_members WHERE player_discord_id = ?)))",
        (tournament_id, player_discord_id, player_discord_id)))
    return sorted(done)


async def find_scorecard(db_path, tournament_id, *, player_discord_id=None,
                         team_id=None, tee_time_id=None,
                         round_number=1) -> dict | None:
    """Return the card an upsert_scorecard call would overwrite, or None.

    Used to enforce the crew-only edit rule: a submission with no matching
    card is a first submission (open to tee-time members); a matching card
    means an edit, which only crew may perform.
    """
    round_number = max(1, min(5, int(round_number or 1)))
    if team_id is not None and player_discord_id is not None:
        # best_ball: one card per member.
        return await _fetchone(
            db_path,
            "SELECT * FROM scorecards WHERE tournament_id = ?"
            " AND player_discord_id = ? AND team_id = ?"
            " AND IFNULL(tee_time_id, -1) = IFNULL(?, -1)"
            " AND round_number = ? ORDER BY submitted_at DESC LIMIT 1",
            (tournament_id, player_discord_id, team_id, tee_time_id,
             round_number),
        )
    if team_id is not None:
        return await _fetchone(
            db_path,
            "SELECT * FROM scorecards WHERE tournament_id = ? AND team_id = ?"
            " AND IFNULL(tee_time_id, -1) = IFNULL(?, -1)"
            " AND round_number = ? ORDER BY submitted_at DESC LIMIT 1",
            (tournament_id, team_id, tee_time_id, round_number),
        )
    return await _fetchone(
        db_path,
        "SELECT * FROM scorecards WHERE tournament_id = ?"
        " AND player_discord_id = ?"
        " AND IFNULL(tee_time_id, -1) = IFNULL(?, -1)"
        " AND team_id IS NULL AND round_number = ?"
        " ORDER BY submitted_at DESC LIMIT 1",
        (tournament_id, player_discord_id, tee_time_id, round_number),
    )


async def get_scorecard(db_path, card_id) -> dict | None:
    return await _fetchone(db_path, "SELECT * FROM scorecards WHERE id = ?",
                           (card_id,))


async def verify_tee_time_scorecards(db_path, tee_time_id: int,
                                     verified_by: str) -> int:
    """Admin verifies all pending scorecards in a tournament tee time.

    Returns the number of cards verified.
    """
    tt = await get_tee_time(db_path, tee_time_id)
    if tt is None:
        return 0
    cards = await get_scorecards(db_path, tt["tournament_id"])
    count = 0
    for c in cards:
        if (c.get("tee_time_id") == tee_time_id
                and c.get("status") == "pending"):
            # Use the existing verify_scorecard (returns bool).
            if await verify_scorecard(db_path, c["id"], verified_by):
                count += 1
    # Verifying may complete the tee time — archive it if so.
    if count:
        try:
            await archive_tournament_tee_time_if_complete(
                db_path, tee_time_id)
        except Exception:  # noqa: BLE001 - best-effort
            pass
    return count


# ------------------------------------------------------------ hole shots
LIES = ("tee", "fairway", "rough", "sand", "green")


async def set_hole_shots(db_path, scorecard_id: int, hole_number: int,
                         shots: list[dict]) -> int:
    """Replace one hole's tracked shots wholesale.

    Each shot: {x, y, lie, holed, putts}. seq is implied by list order (1-based).
    Returns the number of shots stored.
    """
    async with _connect(db_path) as con:
        await con.execute(
            "DELETE FROM hole_shots WHERE scorecard_id = ? AND hole_number = ?",
            (scorecard_id, hole_number),
        )
        for i, s in enumerate(shots, start=1):
            await con.execute(
                "INSERT INTO hole_shots"
                " (scorecard_id, hole_number, seq, x, y, lie, holed, putts)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (scorecard_id, hole_number, i,
                 float(s["x"]), float(s["y"]), s["lie"],
                 1 if s.get("holed") else 0,
                 int(s.get("putts") or 0)),
            )
        await con.commit()
    return len(shots)


async def get_hole_shots(db_path, scorecard_id: int,
                         hole_number: int) -> list[dict]:
    return await _fetchall(
        db_path,
        "SELECT seq, x, y, lie, holed, putts FROM hole_shots"
        " WHERE scorecard_id = ? AND hole_number = ? ORDER BY seq ASC",
        (scorecard_id, hole_number),
    )


async def get_shots_for_scorecards(db_path,
                                  card_ids: list[int]) -> dict[int, dict]:
    """{scorecard_id: {hole_number: [shot, ...]}} for the given cards."""
    if not card_ids:
        return {}
    placeholders = ",".join("?" for _ in card_ids)
    rows = await _fetchall(
        db_path,
        "SELECT scorecard_id, hole_number, seq, x, y, lie, holed, putts"
        f" FROM hole_shots WHERE scorecard_id IN ({placeholders})"
        " ORDER BY scorecard_id, hole_number, seq",
        tuple(card_ids),
    )
    out: dict[int, dict] = {}
    for r in rows:
        out.setdefault(r["scorecard_id"], {}).setdefault(
            r["hole_number"], []).append(r)
    return out


async def set_stats_private(db_path, discord_id: str, value: bool) -> None:
    await _execute(db_path,
                   "UPDATE players SET stats_private = ? WHERE discord_id = ?",
                   (1 if value else 0, discord_id))


async def get_scorecards(db_path, tournament_id, status=None) -> list[dict]:
    sql = "SELECT * FROM scorecards WHERE tournament_id = ?"
    params: list = [tournament_id]
    if status:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY submitted_at ASC"
    return await _fetchall(db_path, sql, tuple(params))


async def get_casual_scorecards(db_path, casual_tee_time_id,
                               status=None) -> list[dict]:
    """Scorecards for one casual tee time (stroke / best-ball formats)."""
    sql = ("SELECT * FROM scorecards WHERE tournament_id IS NULL"
           " AND casual_tee_time_id = ?")
    params: list = [casual_tee_time_id]
    if status:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY submitted_at ASC"
    return await _fetchall(db_path, sql, tuple(params))


async def find_casual_scorecard(db_path, casual_tee_time_id,
                               player_discord_id) -> dict | None:
    """Latest card for a player on a casual tee time (any status)."""
    return await _fetchone(
        db_path,
        "SELECT * FROM scorecards WHERE tournament_id IS NULL"
        " AND casual_tee_time_id = ? AND player_discord_id = ?"
        " AND team_id IS NULL ORDER BY submitted_at DESC LIMIT 1",
        (casual_tee_time_id, player_discord_id),
    )


async def get_latest_player_card(db_path, tournament_id, discord_id,
                                 round_number: int | None = None) -> dict | None:
    """Latest card for a player in a tournament (optionally one round).

    Matches the player's own cards in any format — including best_ball,
    whose cards carry both player_discord_id and team_id.
    """
    sql = ("SELECT * FROM scorecards WHERE tournament_id = ?"
           " AND player_discord_id = ?")
    params: list = [tournament_id, discord_id]
    if round_number is not None:
        sql += " AND round_number = ?"
        params.append(round_number)
    sql += " ORDER BY submitted_at DESC LIMIT 1"
    return await _fetchone(db_path, sql, tuple(params))


async def get_latest_team_card(db_path, tournament_id, team_id,
                               round_number: int | None = None,
                               *, shared_only: bool = False
                               ) -> dict | None:
    """Latest card filed under a team (optionally one round).

    ``shared_only`` restricts to the team's SHARED card (player NULL) —
    a Mixed tournament's strokeplay rounds file per-member cards under
    the same team_id, and those must never stand in for the shared card.
    """
    sql = ("SELECT * FROM scorecards WHERE tournament_id = ? AND team_id = ?")
    params: list = [tournament_id, team_id]
    if shared_only:
        sql += " AND player_discord_id IS NULL"
    if round_number is not None:
        sql += " AND round_number = ?"
        params.append(round_number)
    sql += " ORDER BY submitted_at DESC LIMIT 1"
    return await _fetchone(db_path, sql, tuple(params))


async def verify_scorecard(db_path, card_id, verified_by) -> bool:
    # Verifying a card that is still awaiting its witness is the crew
    # override for a witness who never co-submitted: the flag clears,
    # and witness_discord_id stays NULL so the record honestly shows no
    # witness co-submit happened.
    _, rowcount = await _execute(
        db_path,
        "UPDATE scorecards SET status = 'verified', verified_by = ?,"
        " awaiting_witness = 0 WHERE id = ?",
        (verified_by, card_id),
    )
    return rowcount > 0


async def correct_scorecard_hole(db_path, card_id, hole_index: int, score: int) -> dict | None:
    """hole_index is 0-based. Returns the updated card dict, or None."""
    card = await get_scorecard(db_path, card_id)
    if card is None:
        return None
    scores = json.loads(card["holes_json"])
    if not 0 <= hole_index < len(scores):
        return None
    scores[hole_index] = score
    await _execute(
        db_path,
        "UPDATE scorecards SET holes_json = ?, total = ? WHERE id = ?",
        (json.dumps(scores), sum(s for s in scores if s is not None), card_id),
    )
    return await get_scorecard(db_path, card_id)


async def delete_scorecard(db_path, card_id) -> bool:
    _, rowcount = await _execute(db_path, "DELETE FROM scorecards WHERE id = ?",
                                 (card_id,))
    return rowcount > 0


async def delete_player_cards(db_path, tournament_id, discord_id) -> int:
    _, rowcount = await _execute(
        db_path,
        "DELETE FROM scorecards WHERE tournament_id = ? AND player_discord_id = ?",
        (tournament_id, discord_id),
    )
    return rowcount


async def get_player_verified_cards(db_path, guild_id,
                                    player_discord_id) -> list[dict]:
    """Verified individual scorecards for a player across a guild's tournaments
    and casual rounds.

    Returns [{"holes_json", "pars", "holes"}]; team cards are excluded so
    personal stats stay personal.
    """
    return await _fetchall(
        db_path,
        "SELECT s.holes_json, COALESCE(r.pars, t.pars) AS pars, t.holes,"
        " s.submitted_at FROM scorecards s"
        " JOIN tournaments t ON t.id = s.tournament_id"
        " LEFT JOIN rounds r ON r.tournament_id = s.tournament_id"
        " AND r.round_number = s.round_number"
        " WHERE t.guild_id = ? AND s.player_discord_id = ?"
        " AND s.team_id IS NULL AND s.status = 'verified'"
        " UNION ALL"
        " SELECT s.holes_json, c.pars, 18, s.submitted_at FROM scorecards s"
        " JOIN casual_tee_times c ON c.id = s.casual_tee_time_id"
        " WHERE s.player_discord_id = ?"
        " AND s.team_id IS NULL AND s.status = 'verified'"
        " ORDER BY submitted_at ASC",
        (guild_id, player_discord_id, player_discord_id),
    )


async def get_player_stat_cards(db_path, guild_id,
                               player_discord_id) -> list[dict]:
    """Verified individual scorecards for shot stats + handicap.

    Same universe as get_player_verified_cards, but also returns the card
    id, total, and submitted_at so shot rows can be joined and handicap
    differentials ordered. Team cards excluded; only 'verified' (completed)
    cards. Casual stroke/best-ball cards are included (their pars come from
    the casual tee time).
    """
    return await _fetchall(
        db_path,
        "SELECT s.id, s.holes_json, s.total, s.submitted_at,"
        " COALESCE(r.pars, t.pars) AS pars, t.holes"
        " FROM scorecards s JOIN tournaments t ON t.id = s.tournament_id"
        " LEFT JOIN rounds r ON r.tournament_id = s.tournament_id"
        " AND r.round_number = s.round_number"
        " WHERE t.guild_id = ? AND s.player_discord_id = ?"
        " AND s.team_id IS NULL AND s.status = 'verified'"
        " UNION ALL"
        " SELECT s.id, s.holes_json, s.total, s.submitted_at, c.pars, 18"
        " FROM scorecards s JOIN casual_tee_times c"
        " ON c.id = s.casual_tee_time_id"
        " WHERE s.player_discord_id = ?"
        " AND s.team_id IS NULL AND s.status = 'verified'"
        " ORDER BY submitted_at ASC",
        (guild_id, player_discord_id, player_discord_id),
    )


async def get_player_round_history(db_path, guild_id,
                                   player_discord_id) -> list[dict]:
    """Completed/submitted individual scorecards for round history.

    Tournament and casual cards unified, newest tee time first (cards
    without a tee-time timestamp sort last). Team cards excluded; only
    non-in_progress cards (pending/verified) — i.e. actually submitted
    rounds, not live partials.
    """
    return await _fetchall(
        db_path,
        "SELECT 'tournament' AS kind, s.id AS scorecard_id,"
        " s.round_number, s.holes_json, s.total, s.status,"
        " s.submitted_at, s.witness_name,"
        " s.witness_discord_id, s.witness_submitted_at,"
        " t.id AS tournament_id, t.name AS tournament_name,"
        " COALESCE(r.course, t.course) AS course,"
        " COALESCE(r.pars, t.pars) AS pars, t.holes AS holes,"
        " tt.starts_at AS starts_at,"
        " NULL AS label, NULL AS format"
        " FROM scorecards s JOIN tournaments t ON t.id = s.tournament_id"
        " LEFT JOIN rounds r ON r.tournament_id = s.tournament_id"
        " AND r.round_number = s.round_number"
        " LEFT JOIN tee_times tt ON tt.id = s.tee_time_id"
        " WHERE t.guild_id = ? AND s.player_discord_id = ?"
        " AND s.team_id IS NULL AND s.status != 'in_progress'"
        " UNION ALL"
        " SELECT 'casual' AS kind, s.id AS scorecard_id,"
        " s.round_number, s.holes_json, s.total, s.status,"
        " s.submitted_at, s.witness_name,"
        " s.witness_discord_id, s.witness_submitted_at,"
        " NULL AS tournament_id, NULL AS tournament_name,"
        " c.course AS course, c.pars AS pars, 18 AS holes,"
        " c.starts_at AS starts_at,"
        " c.label AS label, c.format AS format"
        " FROM scorecards s JOIN casual_tee_times c"
        " ON c.id = s.casual_tee_time_id"
        " WHERE s.player_discord_id = ?"
        " AND s.team_id IS NULL AND s.status != 'in_progress'"
        " ORDER BY starts_at DESC, submitted_at DESC",
        (guild_id, player_discord_id, player_discord_id),
    )


# ------------------------------------------------------------------- matches
async def create_match(db_path, tournament_id, player1, player2, reported_by,
                       winner=None, score_note=None) -> int:
    """winner holds the reporter's *claimed* result while status='pending';
    it becomes official when the match is confirmed."""
    lastrowid, _ = await _execute(
        db_path,
        "INSERT INTO matches (tournament_id, player1, player2, winner, score_note,"
        " status, reported_by, created_at) VALUES (?,?,?,?,?,'pending',?,?)",
        (tournament_id, player1, player2, winner, score_note, reported_by,
         utcnow_iso()),
    )
    return lastrowid


async def get_match(db_path, match_id) -> dict | None:
    return await _fetchone(db_path, "SELECT * FROM matches WHERE id = ?",
                           (match_id,))


async def confirm_match(db_path, match_id, winner) -> bool:
    _, rowcount = await _execute(
        db_path,
        "UPDATE matches SET winner = ?, status = 'confirmed' WHERE id = ?",
        (winner, match_id),
    )
    return rowcount > 0


async def list_matches(db_path, tournament_id, status=None) -> list[dict]:
    sql = "SELECT * FROM matches WHERE tournament_id = ?"
    params: list = [tournament_id]
    if status:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY id DESC"
    return await _fetchall(db_path, sql, tuple(params))


async def list_pending_matches(db_path) -> list[dict]:
    """All guilds — used to re-attach persistent confirm buttons after a restart."""
    return await _fetchall(
        db_path, "SELECT * FROM matches WHERE status = 'pending' ORDER BY id DESC"
    )


async def list_confirmed_matches_for_player(db_path, guild_id,
                                            discord_id) -> list[dict]:
    """Confirmed matches involving a player, across a guild's tournaments."""
    return await _fetchall(
        db_path,
        "SELECT m.* FROM matches m JOIN tournaments t ON t.id = m.tournament_id"
        " WHERE t.guild_id = ? AND m.status = 'confirmed'"
        " AND (m.player1 = ? OR m.player2 = ?)",
        (guild_id, discord_id, discord_id),
    )


# ------------------------------------------------------------------- outbox
# Cross-process work queue: the API (which never touches Discord) enqueues
# events here; the bot drains them on a timer and performs the Discord-side
# effects (persistent views, board refreshes). Rows are deleted only after
# successful handling, so a crash retries them — handlers must be idempotent.
async def enqueue_outbox(db_path, kind: str, payload: dict) -> int:
    lastrowid, _ = await _execute(
        db_path,
        "INSERT INTO outbox (kind, payload, created_at) VALUES (?,?,?)",
        (kind, json.dumps(payload), utcnow_iso()),
    )
    return lastrowid


async def poll_outbox(db_path, limit: int = 25) -> list[dict]:
    rows = await _fetchall(
        db_path, "SELECT * FROM outbox ORDER BY id ASC LIMIT ?", (limit,)
    )
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["payload"] = json.loads(d.get("payload") or "{}")
        except (ValueError, TypeError):
            d["payload"] = {}
        out.append(d)
    return out


async def ack_outbox(db_path, ids: list[int]) -> None:
    if not ids:
        return
    await _execute(
        db_path,
        "DELETE FROM outbox WHERE id IN (%s)" % ",".join("?" for _ in ids),
        tuple(ids),
    )


# ------------------------------------------------------------------- push notifications
PREF_KEYS = ("tournament_starts", "round_starts", "ace", "albatross",
             "top3_changes", "witness_designated")


async def register_device(db_path, discord_id: str, push_token: str,
                          platform: str = "ios") -> None:
    await _execute(
        db_path,
        "INSERT INTO devices (discord_id, push_token, platform, updated_at)"
        " VALUES (?,?,?,?)"
        " ON CONFLICT(discord_id, push_token) DO UPDATE SET"
        " platform=excluded.platform, updated_at=excluded.updated_at",
        (discord_id, push_token, platform, utcnow_iso()),
    )


async def unregister_device(db_path, discord_id: str,
                            push_token: str) -> None:
    await _execute(
        db_path,
        "DELETE FROM devices WHERE discord_id = ? AND push_token = ?",
        (discord_id, push_token),
    )


async def get_notification_prefs(db_path, discord_id: str) -> dict:
    row = await _fetchone(
        db_path,
        "SELECT * FROM notification_prefs WHERE discord_id = ?",
        (discord_id,),
    )
    if row is None:
        return {k: True for k in PREF_KEYS}
    return {k: bool(row[k]) for k in PREF_KEYS}


async def set_notification_prefs(db_path, discord_id: str,
                                 prefs: dict) -> dict:
    clean = {k: (1 if prefs.get(k, True) else 0) for k in PREF_KEYS}
    await _execute(
        db_path,
        "INSERT INTO notification_prefs (discord_id, tournament_starts,"
        " round_starts, ace, albatross, top3_changes, witness_designated,"
        " updated_at)"
        " VALUES (?,?,?,?,?,?,?,?)"
        " ON CONFLICT(discord_id) DO UPDATE SET"
        " tournament_starts=excluded.tournament_starts,"
        " round_starts=excluded.round_starts, ace=excluded.ace,"
        " albatross=excluded.albatross, top3_changes=excluded.top3_changes,"
        " witness_designated=excluded.witness_designated,"
        " updated_at=excluded.updated_at",
        (discord_id, clean["tournament_starts"], clean["round_starts"],
         clean["ace"], clean["albatross"], clean["top3_changes"],
         clean["witness_designated"], utcnow_iso()),
    )
    return await get_notification_prefs(db_path, discord_id)


async def enqueue_push(db_path, discord_id: str, title: str, body: str,
                       data: dict | None = None) -> int:
    """Queue a push notification; returns the outbox row id."""
    lastrowid, _ = await _execute(
        db_path,
        "INSERT INTO push_outbox (discord_id, title, body, data_json,"
        " created_at) VALUES (?,?,?,?,?)",
        (discord_id, title, body, json.dumps(data or {}), utcnow_iso()),
    )
    return lastrowid


async def poll_push_outbox(db_path, limit: int = 50) -> list[dict]:
    rows = await _fetchall(
        db_path,
        "SELECT * FROM push_outbox WHERE sent_at IS NULL"
        " ORDER BY id ASC LIMIT ?",
        (limit,),
    )
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["data"] = json.loads(d.get("data_json") or "{}")
        except (ValueError, TypeError):
            d["data"] = {}
        out.append(d)
    return out


async def ack_push_outbox(db_path, ids: list[int]) -> None:
    if not ids:
        return
    now = utcnow_iso()
    await _execute(
        db_path,
        "UPDATE push_outbox SET sent_at = ? WHERE id IN (%s)"
        % ",".join("?" for _ in ids),
        (now, *ids),
    )


async def push_was_sent(db_path, kind: str, ref_id: str) -> bool:
    row = await _fetchone(
        db_path,
        "SELECT 1 FROM push_sent_log WHERE kind = ? AND ref_id = ?",
        (kind, ref_id),
    )
    return row is not None


async def mark_push_sent(db_path, kind: str, ref_id: str) -> None:
    await _execute(
        db_path,
        "INSERT OR IGNORE INTO push_sent_log (kind, ref_id, created_at)"
        " VALUES (?,?,?)",
        (kind, ref_id, utcnow_iso()),
    )


async def get_leaderboard_snapshot(db_path, tournament_id: str) -> list[str]:
    row = await _fetchone(
        db_path,
        "SELECT top3_json FROM leaderboard_snapshots WHERE tournament_id = ?",
        (tournament_id,),
    )
    if row is None:
        return []
    try:
        return json.loads(row["top3_json"] or "[]")
    except (ValueError, TypeError):
        return []


async def set_leaderboard_snapshot(db_path, tournament_id: str,
                                   top3: list[str]) -> None:
    await _execute(
        db_path,
        "INSERT INTO leaderboard_snapshots (tournament_id, top3_json,"
        " updated_at) VALUES (?,?,?)"
        " ON CONFLICT(tournament_id) DO UPDATE SET"
        " top3_json=excluded.top3_json, updated_at=excluded.updated_at",
        (tournament_id, json.dumps(top3), utcnow_iso()),
    )


async def notify_tournament_players(db_path, tournament_id: str, pref_key: str,
                                    title: str, body: str,
                                    data: dict | None = None,
                                    exclude: set[str] | None = None) -> int:
    """Enqueue a push for every registered player with the pref enabled.

    Returns the number of pushes enqueued.
    """
    rows = await _fetchall(
        db_path,
        "SELECT player_discord_id FROM registrations WHERE tournament_id = ?",
        (tournament_id,),
    )
    exclude = exclude or set()
    n = 0
    for r in rows:
        pid = r["player_discord_id"]
        if pid in exclude:
            continue
        prefs = await get_notification_prefs(db_path, pid)
        if not prefs.get(pref_key, True):
            continue
        dev = await _fetchone(
            db_path, "SELECT 1 FROM devices WHERE discord_id = ?", (pid,))
        if dev is None:
            continue
        await enqueue_push(db_path, pid, title, body, data)
        n += 1
    return n


async def notify_player(db_path, discord_id: str, pref_key: str,
                        title: str, body: str,
                        data: dict | None = None) -> bool:
    """Enqueue a push for ONE player, gated exactly like the tournament
    broadcasts: their pref for `pref_key` is on and they have a
    registered device. Returns True when a push was enqueued."""
    prefs = await get_notification_prefs(db_path, discord_id)
    if not prefs.get(pref_key, True):
        return False
    dev = await _fetchone(
        db_path, "SELECT 1 FROM devices WHERE discord_id = ?", (discord_id,))
    if dev is None:
        return False
    await enqueue_push(db_path, discord_id, title, body, data)
    return True


# ------------------------------------------------------------------- casual tee times
async def create_casual_tee_time(
    db_path, creator_discord_id: str, label: str, course: str, pars: str,
    tee_position: str = "middle", pin_position: str = "white",
    wind_strength: str = "moderate", green_speed: str = "medium",
    starts_at: str = "", max_players: int = 4, notes: str = "",
    format: str = "stroke", matchplay_tee_time_id: str | None = None,
    altshot_tee_time_id: str | None = None,
) -> str:
    import uuid
    if format not in ("stroke", "best_ball", "match_play", "alt_shot"):
        raise ValueError(f"bad casual format: {format}")
    tt_id = uuid.uuid4().hex[:12]
    await _execute(
        db_path,
        "INSERT INTO casual_tee_times (id, creator_discord_id, label, course,"
        " pars, tee_position, pin_position, wind_strength, green_speed,"
        " starts_at, max_players, notes, format, matchplay_tee_time_id,"
        " altshot_tee_time_id, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (tt_id, creator_discord_id, label, course, pars, tee_position,
         pin_position, wind_strength, green_speed, starts_at, max_players,
         notes, format, matchplay_tee_time_id, altshot_tee_time_id,
         utcnow_iso()),
    )
    await _execute(
        db_path,
        "INSERT OR IGNORE INTO casual_tee_time_players"
        " (tee_time_id, discord_id, joined_at) VALUES (?,?,?)",
        (tt_id, creator_discord_id, utcnow_iso()),
    )
    return tt_id


async def list_casual_tee_times(db_path, upcoming_only: bool = True,
                                limit: int = 100) -> list[dict]:
    if upcoming_only:
        rows = await _fetchall(
            db_path,
            "SELECT * FROM casual_tee_times WHERE starts_at >= ?"
            " ORDER BY starts_at ASC LIMIT ?",
            (upcoming_bound_iso(), limit),
        )
    else:
        rows = await _fetchall(
            db_path,
            "SELECT * FROM casual_tee_times ORDER BY starts_at DESC LIMIT ?",
            (limit,),
        )
    out = []
    for r in rows:
        d = dict(r)
        d["players"] = await list_casual_tee_time_players(db_path, d["id"])
        out.append(d)
    return out


async def get_casual_tee_time(db_path, tt_id: str) -> dict | None:
    row = await _fetchone(
        db_path, "SELECT * FROM casual_tee_times WHERE id = ?", (tt_id,))
    if row is None:
        return None
    d = dict(row)
    d["players"] = await list_casual_tee_time_players(db_path, tt_id)
    return d


async def list_casual_tee_time_players(db_path, tt_id: str) -> list[str]:
    rows = await _fetchall(
        db_path,
        "SELECT discord_id FROM casual_tee_time_players"
        " WHERE tee_time_id = ? ORDER BY joined_at ASC",
        (tt_id,),
    )
    return [r["discord_id"] for r in rows]


async def join_casual_tee_time(db_path, tt_id: str,
                               discord_id: str) -> tuple[bool, str]:
    """No membership limits — a player may join any number of casual
    tee times. Returns (ok, reason)."""
    tt = await get_casual_tee_time(db_path, tt_id)
    if tt is None:
        return False, "not_found"
    if discord_id in tt["players"]:
        return True, "already_in"
    if len(tt["players"]) >= (tt["max_players"] or 4):
        return False, "full"
    await _execute(
        db_path,
        "INSERT OR IGNORE INTO casual_tee_time_players"
        " (tee_time_id, discord_id, joined_at) VALUES (?,?,?)",
        (tt_id, discord_id, utcnow_iso()),
    )
    return True, "joined"


async def leave_casual_tee_time(db_path, tt_id: str,
                                discord_id: str) -> None:
    await _execute(
        db_path,
        "DELETE FROM casual_tee_time_players"
        " WHERE tee_time_id = ? AND discord_id = ?",
        (tt_id, discord_id),
    )


async def archive_casual_tee_time_if_complete(db_path, tt_id: str) -> bool:
    """Archive a casual tee time once every player has a verified card.

    Returns True if the tee time was newly archived. Admins then review
    and mark it complete via complete_casual_tee_time.
    """
    tt = await get_casual_tee_time(db_path, tt_id)
    if tt is None or tt.get("archived_at"):
        return False
    players = tt.get("players") or []
    if not players:
        return False
    cards = await get_casual_scorecards(db_path, tt_id)
    verified = {c.get("player_discord_id") for c in cards
                if c.get("status") == "verified"}
    if not all(pid in verified for pid in players):
        return False
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    await _execute(
        db_path,
        "UPDATE casual_tee_times SET archived_at = ? WHERE id = ?",
        (now, tt_id),
    )
    return True


async def complete_casual_tee_time(db_path, tt_id: str,
                                   admin_discord_id: str) -> str:
    """Admin marks an archived casual tee time as reviewed/complete.

    Returns 'ok', 'missing', or 'not_archived'.
    """
    tt = await get_casual_tee_time(db_path, tt_id)
    if tt is None:
        return "missing"
    if not tt.get("archived_at"):
        return "not_archived"
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    await _execute(
        db_path,
        "UPDATE casual_tee_times SET completed_at = ?, completed_by = ?"
        " WHERE id = ?",
        (now, admin_discord_id, tt_id),
    )
    return "ok"


async def update_casual_tee_time(db_path, tt_id: str,
                                 fields: dict) -> bool:
    allowed = {"label", "course", "pars", "tee_position", "pin_position",
               "wind_strength", "green_speed", "starts_at", "max_players",
               "notes", "format", "matchplay_tee_time_id",
               "altshot_tee_time_id"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if not sets:
        return False
    cols = ", ".join(f"{k} = ?" for k in sets)
    _, rowcount = await _execute(
        db_path,
        f"UPDATE casual_tee_times SET {cols} WHERE id = ?",
        (*sets.values(), tt_id),
    )
    return rowcount > 0


async def delete_casual_tee_time(db_path, tt_id: str) -> None:
    tt = await get_casual_tee_time(db_path, tt_id)
    await _execute(db_path,
                   "DELETE FROM casual_tee_time_players WHERE tee_time_id = ?",
                   (tt_id,))
    # Casual scorecards (and their hole_shots via ON DELETE CASCADE).
    await _execute(db_path,
                   "DELETE FROM scorecards WHERE casual_tee_time_id = ?",
                   (tt_id,))
    await _execute(db_path, "DELETE FROM casual_tee_times WHERE id = ?",
                   (tt_id,))
    # Linked match-play / alt-shot games live and die with the casual round.
    if tt:
        if tt.get("matchplay_tee_time_id"):
            await delete_matchplay_tee_time(
                db_path, tt["matchplay_tee_time_id"])
        if tt.get("altshot_tee_time_id"):
            await delete_altshot_tee_time(db_path, tt["altshot_tee_time_id"])


# ------------------------------------------------------------------- alt-shot records
class AltShotError(Exception):
    """Domain errors for alt-shot flows: 'not_found', 'full', 'already_in',
    'no_team', 'not_on_team', 'no_guests', 'need_team', 'needs_players',
    'team_not_full', 'teams_not_full', 'teams_locked', 'too_many',
    'bad_team_size', 'bad_holes'."""


class TeamNameError(Exception):
    """Raised when a team name is taken by / belongs to another crew.
    The API maps this to a 409 with the message as detail."""


def normalize_team_name(name) -> str:
    """Canonical team-name key: strip, collapse internal whitespace,
    casefold. Blank/whitespace-only input normalizes to ''."""
    import re
    return re.sub(r"\s+", " ", (name or "").strip()).casefold()


async def _team_name_row(db_path, norm: str):
    return await _fetchone(
        db_path,
        "SELECT * FROM team_name_registry WHERE team_name = ?",
        (norm,))


async def team_name_claim(db_path, name, member_ids,
                          claim_ref: str) -> tuple:
    """Claim a team name for a roster.

    Returns (True, '') on success, (False, message) when another crew
    owns the name. Blank names never claim: (True, '').
    """
    import json
    norm = normalize_team_name(name)
    if not norm:
        return True, ""
    owners = sorted({str(x) for x in (member_ids or []) if x})
    row = await _team_name_row(db_path, norm)
    if row is None:
        await _execute(
            db_path,
            "INSERT INTO team_name_registry (team_name, display_name,"
            " owner_ids, is_final, pending_claim, created_at)"
            " VALUES (?,?,?,?,?,?)",
            (norm, (name or "").strip(), json.dumps(owners), 0,
             claim_ref, utcnow_iso()),
        )
        return True, ""
    if row["pending_claim"] == claim_ref:
        # Same team re-affirming its own tentative name.
        return True, ""
    if row["is_final"]:
        try:
            registered = set(json.loads(row["owner_ids"] or "[]"))
        except (ValueError, TypeError):
            registered = set()
        if set(owners) <= registered:
            return True, ""
        return False, (f"Team name '{row['display_name']}' belongs to"
                       " another crew.")
    return False, (f"Team name '{row['display_name']}' is taken by"
                   " another crew.")


async def team_name_finalize(db_path, name, claim_ref: str,
                             member_ids) -> None:
    """Lock a tentatively-claimed name to its full roster. Only acts on
    a pending row held by this claim_ref — idempotent otherwise."""
    import json
    norm = normalize_team_name(name)
    if not norm:
        return
    row = await _team_name_row(db_path, norm)
    if row and not row["is_final"] and row["pending_claim"] == claim_ref:
        owners = sorted({str(x) for x in (member_ids or []) if x})
        await _execute(
            db_path,
            "UPDATE team_name_registry SET owner_ids = ?, is_final = 1,"
            " pending_claim = NULL WHERE team_name = ?",
            (json.dumps(owners), norm),
        )


async def team_name_release(db_path, claim_ref: str) -> None:
    """Release every still-pending name claimed by this team/side (used
    when the team is renamed away or deleted)."""
    await _execute(
        db_path,
        "DELETE FROM team_name_registry WHERE pending_claim = ?"
        " AND is_final = 0",
        (claim_ref,),
    )


async def team_name_rename(db_path, old_name, new_name, member_ids,
                           claim_ref: str) -> tuple:
    """Rename a team's name: claim the new name first; only on success
    release the old pending claim. Returns (True, '') or
    (False, message)."""
    if normalize_team_name(new_name) == normalize_team_name(old_name):
        return True, ""
    ok, msg = await team_name_claim(db_path, new_name, member_ids,
                                    claim_ref)
    if not ok:
        return False, msg
    old_norm = normalize_team_name(old_name)
    if old_norm:
        row = await _team_name_row(db_path, old_norm)
        if (row and not row["is_final"]
                and row["pending_claim"] == claim_ref):
            await _execute(
                db_path,
                "DELETE FROM team_name_registry WHERE team_name = ?",
                (old_norm,),
            )
    return True, ""


async def _altshot_members(db_path, team_id: str) -> list[dict]:
    return await _fetchall(
        db_path,
        "SELECT * FROM altshot_team_members WHERE team_id = ?"
        " ORDER BY position, created_at",
        (team_id,))


async def _add_altshot_member(db_path, team_id: str,
                              discord_id: str | None, name: str) -> None:
    import uuid
    members = await _altshot_members(db_path, team_id)
    pos = max([m["position"] for m in members], default=0) + 1
    await _execute(
        db_path,
        "INSERT INTO altshot_team_members (id, team_id, discord_id, name,"
        " position, created_at) VALUES (?,?,?,?,?,?)",
        (uuid.uuid4().hex[:12], team_id, discord_id, (name or "").strip(),
         pos, utcnow_iso()),
    )


async def set_altshot_partner_name(db_path, team_id: str,
                                   discord_id: str, name: str) -> dict:
    """Set/update the manual partner name for a team.

    Only a team member (the captain) may set it. Removes any existing
    manual (discord_id IS NULL) members, then adds the new name.
    Returns the updated tee-time JSON.
    """
    team = await _fetchone(
        db_path, "SELECT * FROM altshot_teams WHERE id = ?", (team_id,))
    if not team:
        raise AltShotError("not_found")
    # Caller must be on the team.
    member = await _fetchone(
        db_path, "SELECT * FROM altshot_team_members"
        " WHERE team_id = ? AND discord_id = ?",
        (team_id, discord_id))
    if not member:
        raise AltShotError("not_member")
    # Remove existing manual names.
    await _execute(
        db_path, "DELETE FROM altshot_team_members"
        " WHERE team_id = ? AND discord_id IS NULL",
        (team_id,))
    if (name or "").strip():
        await _add_altshot_member(db_path, team_id, None, name.strip())
    tt = await _fetchone(
        db_path, "SELECT * FROM altshot_tee_times WHERE id = ?",
        (team["tee_time_id"],))
    return await get_altshot_tee_time(db_path, tt["id"])


async def _altshot_member_names(db_path, members: list[dict]) -> list[str]:
    names = []
    for m in members:
        if m["discord_id"]:
            player = await get_player(db_path, m["discord_id"])
            names.append(display_name_of(player, m["discord_id"]))
        else:
            names.append(m["name"])
    return names


async def create_altshot_tee_time(
    db_path, creator_discord_id: str, label: str, course: str, pars: str,
    tee_position: str = "middle", pin_position: str = "white",
    wind_strength: str = "moderate", green_speed: str = "medium",
    starts_at: str = "", max_teams: int = 2, team_size: int = 2,
    notes: str = "", casual_tee_time_id: str | None = None,
    # No team names in alt-shot: teams are identified by their players.
) -> str:
    import uuid
    if team_size not in (2, 3, 4):
        raise AltShotError("bad_team_size")
    tt_id = uuid.uuid4().hex[:12]
    team1_id = uuid.uuid4().hex[:12]
    team2_id = uuid.uuid4().hex[:12] if max_teams == 2 else None
    await _execute(
        db_path,
        "INSERT INTO altshot_tee_times (id, creator_discord_id, label, course,"
        " pars, tee_position, pin_position, wind_strength, green_speed,"
        " starts_at, max_teams, team_size, notes, casual_tee_time_id,"
        " created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (tt_id, creator_discord_id, label, course, pars, tee_position,
         pin_position, wind_strength, green_speed, starts_at, max_teams,
         team_size, notes, casual_tee_time_id, utcnow_iso()),
    )
    # Team 1 is created right away with the creator as the first roster
    # member. A 2-team tee time also pre-creates team 2 (empty — players
    # pick a team when they join).
    await _create_altshot_team(db_path, tt_id, creator_discord_id,
                               team_number=1,
                               team_id=team1_id)
    if team2_id:
        await _create_altshot_team(db_path, tt_id, None,
                                   team_number=2,
                                   team_id=team2_id)
    return tt_id


async def _create_altshot_team(db_path, tt_id: str, discord_id: str | None,
                               extra_names: list | None = None,
                               team_number: int = 1,
                               team_id: str | None = None) -> str:
    import uuid
    team_id = team_id or uuid.uuid4().hex[:12]
    await _execute(
        db_path,
        "INSERT INTO altshot_teams (id, tee_time_id, team_number,"
        " player1_discord_id, team_name, created_at)"
        " VALUES (?,?,?,?,?,?)",
        (team_id, tt_id, team_number, discord_id, "",
         utcnow_iso()),
    )
    if discord_id:
        player = await get_player(db_path, discord_id)
        await _add_altshot_member(
            db_path, team_id, discord_id,
            display_name_of(player, discord_id))
    for n in extra_names or []:
        if (n or "").strip():
            await _add_altshot_member(db_path, team_id, None, n)
    return team_id


async def _altshot_team_json(db_path, team: dict,
                             tt: dict | None = None) -> dict:
    members = await _altshot_members(db_path, team["id"])
    names = await _altshot_member_names(db_path, members)
    team_number = team.get("team_number") or 1
    two_team = bool(tt and tt.get("max_teams") == 2 and tt.get("team_size"))
    # No team names in alt-shot: two-team sides use the structural label,
    # one-team sides show the player roster.
    if two_team:
        display = f"Team {team_number}"
    else:
        display = " & ".join(names)
    score = await _fetchone(
        db_path, "SELECT * FROM altshot_scores WHERE team_id = ?",
        (team["id"],))
    score_json = None
    if score:
        import json
        score_json = {
            "holes": json.loads(score["holes"]),
            "total": score["total"],
            "submitted_by": score["submitted_by"],
            "submitted_at": score["submitted_at"],
        }
    p1_id = team.get("player1_discord_id")
    player = await get_player(db_path, p1_id) if p1_id else None
    return {
        "id": team["id"],
        "team_number": team_number,
        "player1_discord_id": p1_id or "",
        "player1_name": display_name_of(player, p1_id) if p1_id else "",
        "player_names": names,
        "member_discord_ids": [m["discord_id"] for m in members
                               if m["discord_id"]],
        "team_size": len(names),
        "display_name": display,
        "score": score_json,
    }


async def _altshot_tee_time_json(db_path, row: dict) -> dict:
    teams = await _fetchall(
        db_path,
        "SELECT * FROM altshot_teams WHERE tee_time_id = ?"
        " ORDER BY team_number, created_at",
        (row["id"],))
    return {
        "id": row["id"],
        "creator_discord_id": row["creator_discord_id"],
        "label": row["label"],
        "course": row["course"],
        "pars": row["pars"],
        "tee_position": row["tee_position"],
        "pin_position": row["pin_position"],
        "wind_strength": row["wind_strength"],
        "green_speed": row["green_speed"],
        "starts_at": row["starts_at"],
        "max_teams": row["max_teams"],
        "team_size": row.get("team_size"),
        "notes": row["notes"],
        "created_at": row["created_at"],
        "casual_tee_time_id": row.get("casual_tee_time_id"),
        "teams": [await _altshot_team_json(db_path, t, row) for t in teams],
    }


async def list_altshot_tee_times(db_path, upcoming_only: bool = True,
                                 limit: int = 100) -> list[dict]:
    if upcoming_only:
        rows = await _fetchall(
            db_path,
            "SELECT * FROM altshot_tee_times WHERE starts_at >= ?"
            " AND casual_tee_time_id IS NULL"
            " ORDER BY starts_at ASC LIMIT ?",
            (upcoming_bound_iso(), limit),
        )
    else:
        rows = await _fetchall(
            db_path,
            "SELECT * FROM altshot_tee_times WHERE casual_tee_time_id IS NULL"
            " ORDER BY starts_at DESC LIMIT ?",
            (limit,),
        )
    return [await _altshot_tee_time_json(db_path, r) for r in rows]


async def get_altshot_tee_time(db_path, tt_id: str) -> dict | None:
    row = await _fetchone(
        db_path, "SELECT * FROM altshot_tee_times WHERE id = ?", (tt_id,))
    if not row:
        return None
    return await _altshot_tee_time_json(db_path, row)


async def get_altshot_team(db_path, team_id: str) -> dict | None:
    return await _fetchone(
        db_path, "SELECT * FROM altshot_teams WHERE id = ?", (team_id,))


async def _altshot_member_team(db_path, tt_id: str,
                               discord_id: str) -> dict | None:
    """The team (in this tee time) that has discord_id on its roster."""
    return await _fetchone(
        db_path,
        "SELECT t.* FROM altshot_teams t"
        " JOIN altshot_team_members m ON m.team_id = t.id"
        " WHERE t.tee_time_id = ? AND m.discord_id = ?",
        (tt_id, discord_id),
    )


async def join_altshot_tee_time(db_path, tt_id: str, discord_id: str,
                                extra_names: list | None = None,
                                team_id: str | None = None) -> dict:
    """1-team tee times: the caller joins the single team's roster until it
    is full. 2-team tee times (new model, team_size set): the caller joins
    the team identified by team_id — registered players only, no guest
    names. Legacy 2-team tee times (team_size NULL): the caller's own team
    is created. No cross-tee-time limits."""
    tt = await _fetchone(
        db_path, "SELECT * FROM altshot_tee_times WHERE id = ?", (tt_id,))
    if not tt:
        raise AltShotError("not_found")
    if await _altshot_member_team(db_path, tt_id, discord_id):
        return await _altshot_tee_time_json(db_path, tt)  # already in
    if tt["max_teams"] == 1:
        # Fixed roster: join the one team.
        team = await _fetchone(
            db_path, "SELECT * FROM altshot_teams WHERE tee_time_id = ?",
            (tt_id,))
        if not team:
            await _create_altshot_team(db_path, tt_id, discord_id)
        else:
            members = await _altshot_members(db_path, team["id"])
            if len(members) >= tt["team_size"]:
                raise AltShotError("full")
            player = await get_player(db_path, discord_id)
            await _add_altshot_member(
                db_path, team["id"], discord_id,
                display_name_of(player, discord_id))
        return await get_altshot_tee_time(db_path, tt_id)
    if tt["team_size"]:
        # Fixed two teams: join the chosen team. Captains may add a manual
        # partner name (extra_names) — teams need 1 registered player + the
        # partner name counts toward team_size.
        if not team_id:
            raise AltShotError("need_team")
        team = await _fetchone(
            db_path, "SELECT * FROM altshot_teams WHERE id = ?"
            " AND tee_time_id = ?", (team_id, tt_id))
        if not team:
            raise AltShotError("not_found")
        members = await _altshot_members(db_path, team["id"])
        # Count how many slots are left (registered + manual names count).
        if len(members) >= tt["team_size"]:
            raise AltShotError("full")
        player = await get_player(db_path, discord_id)
        await _add_altshot_member(
            db_path, team["id"], discord_id,
            display_name_of(player, discord_id))
        # Add manual partner name(s) if provided.
        for n in extra_names or []:
            if (n or "").strip():
                members = await _altshot_members(db_path, team["id"])
                if len(members) >= tt["team_size"]:
                    break
                await _add_altshot_member(
                    db_path, team["id"], None, n.strip())
        return await get_altshot_tee_time(db_path, tt_id)
    # Flexible (legacy): the caller starts their own team.
    existing = await _fetchone(
        db_path,
        "SELECT * FROM altshot_teams WHERE tee_time_id = ?"
        " AND player1_discord_id = ?",
        (tt_id, discord_id),
    )
    if existing:
        return await _altshot_tee_time_json(db_path, tt)
    count = await _fetchone(
        db_path,
        "SELECT COUNT(*) AS n FROM altshot_teams WHERE tee_time_id = ?",
        (tt_id,))
    if count and count["n"] >= tt["max_teams"]:
        raise AltShotError("full")
    await _create_altshot_team(db_path, tt_id, discord_id,
                               extra_names=extra_names)
    return await get_altshot_tee_time(db_path, tt_id)


async def _altshot_any_score(db_path, tt_id: str) -> bool:
    """Whether any team in this tee time has submitted a score."""
    row = await _fetchone(
        db_path,
        "SELECT 1 FROM altshot_scores s"
        " JOIN altshot_teams t ON t.id = s.team_id"
        " WHERE t.tee_time_id = ? LIMIT 1",
        (tt_id,))
    return row is not None


async def switch_altshot_team(db_path, tt_id: str, discord_id: str,
                              team_id: str) -> dict:
    """Move the caller to another team of a 2-team (fixed) tee time —
    or join it if they are not on a team yet. Blocked once any score is
    submitted for the tee time (teams lock at scoring)."""
    tt = await _fetchone(
        db_path, "SELECT * FROM altshot_tee_times WHERE id = ?", (tt_id,))
    if not tt:
        raise AltShotError("not_found")
    if not (tt["max_teams"] == 2 and tt["team_size"]):
        raise AltShotError("not_found")
    team = await _fetchone(
        db_path, "SELECT * FROM altshot_teams WHERE id = ?"
        " AND tee_time_id = ?", (team_id, tt_id))
    if not team:
        raise AltShotError("not_found")
    current = await _altshot_member_team(db_path, tt_id, discord_id)
    if current and current["id"] == team["id"]:
        return await get_altshot_tee_time(db_path, tt_id)  # no-op
    if await _altshot_any_score(db_path, tt_id):
        raise AltShotError("teams_locked")
    members = await _altshot_members(db_path, team["id"])
    if len(members) >= tt["team_size"]:
        raise AltShotError("full")
    if current:
        await _execute(
            db_path,
            "DELETE FROM altshot_team_members WHERE team_id = ?"
            " AND discord_id = ?",
            (current["id"], discord_id),
        )
    player = await get_player(db_path, discord_id)
    await _add_altshot_member(
        db_path, team["id"], discord_id,
        display_name_of(player, discord_id))
    return await get_altshot_tee_time(db_path, tt_id)


async def manage_altshot_team(db_path, tt_id: str, team_id: str,
                              move_discord_id: str | None = None,
                              remove_discord_id: str | None = None) -> dict:
    """Organizer/crew management of a 2-team (fixed) tee time's team:
    move a player onto this team from the other team, or remove a player
    from this team. Moves and removals are blocked once any score is
    submitted for the tee time. No team names: teams are "Team 1"/"Team 2"
    identified by their players."""
    tt = await _fetchone(
        db_path, "SELECT * FROM altshot_tee_times WHERE id = ?", (tt_id,))
    if not tt:
        raise AltShotError("not_found")
    if not (tt["max_teams"] == 2 and tt["team_size"]):
        raise AltShotError("not_found")
    team = await _fetchone(
        db_path, "SELECT * FROM altshot_teams WHERE id = ?"
        " AND tee_time_id = ?", (team_id, tt_id))
    if not team:
        raise AltShotError("not_found")
    scored = await _altshot_any_score(db_path, tt_id)
    if move_discord_id:
        if scored:
            raise AltShotError("teams_locked")
        other = await _altshot_member_team(db_path, tt_id, move_discord_id)
        if not other:
            raise AltShotError("not_on_team")
        if other["id"] != team["id"]:
            members = await _altshot_members(db_path, team["id"])
            if len(members) >= tt["team_size"]:
                raise AltShotError("full")
            await _execute(
                db_path,
                "DELETE FROM altshot_team_members WHERE team_id = ?"
                " AND discord_id = ?",
                (other["id"], move_discord_id),
            )
            player = await get_player(db_path, move_discord_id)
            await _add_altshot_member(
                db_path, team["id"], move_discord_id,
                display_name_of(player, move_discord_id))
    if remove_discord_id:
        if scored:
            raise AltShotError("teams_locked")
        row = await _fetchone(
            db_path,
            "SELECT id FROM altshot_team_members WHERE team_id = ?"
            " AND discord_id = ?",
            (team["id"], remove_discord_id))
        if not row:
            raise AltShotError("not_on_team")
        await _execute(
            db_path, "DELETE FROM altshot_team_members WHERE id = ?",
            (row["id"],))
    return await get_altshot_tee_time(db_path, tt_id)


async def leave_altshot_tee_time(db_path, tt_id: str,
                                 discord_id: str) -> dict | None:
    tt = await _fetchone(
        db_path, "SELECT * FROM altshot_tee_times WHERE id = ?", (tt_id,))
    if not tt:
        return None
    if tt["max_teams"] == 1:
        # Fixed roster: just remove the caller's roster spot.
        team = await _altshot_member_team(db_path, tt_id, discord_id)
        if not team:
            return await _altshot_tee_time_json(db_path, tt)
        await _execute(
            db_path,
            "DELETE FROM altshot_team_members WHERE team_id = ?"
            " AND discord_id = ?",
            (team["id"], discord_id),
        )
        remaining = await _altshot_members(db_path, team["id"])
        if not remaining:
            await _execute(db_path,
                           "DELETE FROM altshot_scores WHERE team_id = ?",
                           (team["id"],))
            await _execute(db_path, "DELETE FROM altshot_teams WHERE id = ?",
                           (team["id"],))
        return await get_altshot_tee_time(db_path, tt_id)
    if tt["team_size"]:
        # Fixed two teams: remove the caller's roster spot; the team
        # itself stays (it was pre-created).
        team = await _altshot_member_team(db_path, tt_id, discord_id)
        if not team:
            return await _altshot_tee_time_json(db_path, tt)
        await _execute(
            db_path,
            "DELETE FROM altshot_team_members WHERE team_id = ?"
            " AND discord_id = ?",
            (team["id"], discord_id),
        )
        return await get_altshot_tee_time(db_path, tt_id)
    # Flexible (legacy): leaving removes the caller's whole team.
    team = await _fetchone(
        db_path,
        "SELECT * FROM altshot_teams WHERE tee_time_id = ?"
        " AND player1_discord_id = ?",
        (tt_id, discord_id),
    )
    if not team:
        return await _altshot_tee_time_json(db_path, tt)
    await _execute(db_path, "DELETE FROM altshot_scores WHERE team_id = ?",
                   (team["id"],))
    await _execute(
        db_path, "DELETE FROM altshot_team_members WHERE team_id = ?",
        (team["id"],))
    await _execute(db_path, "DELETE FROM altshot_teams WHERE id = ?",
                   (team["id"],))
    return await get_altshot_tee_time(db_path, tt_id)


async def update_altshot_team(db_path, team_id: str,
                              fields: dict) -> dict | None:
    team = await get_altshot_team(db_path, team_id)
    if not team:
        return None
    # No team names in alt-shot: the "team_name" field is never written.
    if "extra_names" in fields:
        tt = await _fetchone(
            db_path, "SELECT * FROM altshot_tee_times WHERE id = ?",
            (team["tee_time_id"],))
        extras = [(n or "").strip() for n in (fields["extra_names"] or [])]
        extras = [n for n in extras if n]
        if tt and tt["max_teams"] == 2 and tt["team_size"] and extras:
            # Fixed two teams: registered players only — no typed-in
            # guest names.
            raise AltShotError("no_guests")
        cap = tt["team_size"] if tt and tt["team_size"] else 4
        members = await _altshot_members(db_path, team_id)
        registered = [m for m in members if m["discord_id"]]
        if len(registered) + len(extras) > cap:
            raise AltShotError("too_many")
        await _execute(
            db_path,
            "DELETE FROM altshot_team_members WHERE team_id = ?"
            " AND discord_id IS NULL",
            (team_id,),
        )
        for n in extras:
            await _add_altshot_member(db_path, team_id, None, n)
    return await get_altshot_team(db_path, team_id)


async def update_altshot_tee_time(db_path, tt_id: str,
                                  fields: dict) -> dict | None:
    tt = await _fetchone(
        db_path, "SELECT * FROM altshot_tee_times WHERE id = ?", (tt_id,))
    if not tt:
        return None
    allowed = {"label", "course", "tee_position", "pin_position",
               "wind_strength", "green_speed", "starts_at", "max_teams",
               "team_size", "notes", "pars"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    new_size = updates.get("team_size", tt["team_size"])
    if new_size is not None and new_size not in (2, 3, 4):
        raise AltShotError("bad_team_size")
    if new_size is not None:
        # No team may already have more players than the new roster size.
        teams = await _fetchall(
            db_path, "SELECT id FROM altshot_teams WHERE tee_time_id = ?",
            (tt_id,))
        for t in teams:
            if len(await _altshot_members(db_path, t["id"])) > new_size:
                raise AltShotError("too_many")
    if updates:
        sets = [f"{k} = ?" for k in updates]
        await _execute(
            db_path,
            f"UPDATE altshot_tee_times SET {', '.join(sets)} WHERE id = ?",
            tuple(updates[k] for k in updates) + (tt_id,),
        )
    return await get_altshot_tee_time(db_path, tt_id)


async def delete_altshot_tee_time(db_path, tt_id: str) -> None:
    team_ids = await _fetchall(
        db_path, "SELECT id FROM altshot_teams WHERE tee_time_id = ?",
        (tt_id,))
    for t in team_ids:
        await _execute(db_path, "DELETE FROM altshot_scores WHERE team_id = ?",
                       (t["id"],))
        await _execute(db_path,
                       "DELETE FROM altshot_team_members WHERE team_id = ?",
                       (t["id"],))
    await _execute(db_path, "DELETE FROM altshot_teams WHERE tee_time_id = ?",
                   (tt_id,))
    await _execute(db_path, "DELETE FROM altshot_tee_times WHERE id = ?",
                   (tt_id,))


async def submit_altshot_score(db_path, team_id: str, holes: list,
                               submitted_by: str) -> dict:
    """Submit (or re-submit) a team's 18-hole score. Not live — a single
    stored card per team. 1-team tee times need a full roster; 2-team
    (fixed) tee times need both teams full; legacy flexible teams need at
    least 2 players."""
    import json
    team = await get_altshot_team(db_path, team_id)
    if not team:
        raise AltShotError("not_found")
    tt = await _fetchone(
        db_path, "SELECT * FROM altshot_tee_times WHERE id = ?",
        (team["tee_time_id"],))
    roster = await _altshot_members(db_path, team_id)
    if tt and tt["team_size"]:
        if tt["max_teams"] == 2:
            teams = await _fetchall(
                db_path, "SELECT id FROM altshot_teams WHERE tee_time_id = ?",
                (tt["id"],))
            for t in teams:
                if len(await _altshot_members(db_path, t["id"])) \
                        != tt["team_size"]:
                    raise AltShotError("teams_not_full")
        elif len(roster) != tt["team_size"]:
            raise AltShotError("team_not_full")
    elif len(roster) < 2:
        raise AltShotError("needs_players")
    if (not isinstance(holes, list) or len(holes) != 18
            or any(not isinstance(h, int) or h < 1 or h > 20
                   for h in holes)):
        raise AltShotError("bad_holes")
    total = sum(holes)
    now = utcnow_iso()
    await _execute(
        db_path,
        "INSERT INTO altshot_scores (team_id, holes, total, submitted_by,"
        " submitted_at) VALUES (?,?,?,?,?)"
        " ON CONFLICT(team_id) DO UPDATE SET holes = excluded.holes,"
        " total = excluded.total, submitted_by = excluded.submitted_by,"
        " submitted_at = excluded.submitted_at",
        (team_id, json.dumps(holes), total, submitted_by, now),
    )
    return {"team_id": team_id, "holes": holes, "total": total,
            "submitted_by": submitted_by, "submitted_at": now}


async def delete_altshot_score(db_path, team_id: str) -> None:
    await _execute(db_path, "DELETE FROM altshot_scores WHERE team_id = ?",
                   (team_id,))


async def get_altshot_score(db_path, team_id: str) -> dict | None:
    """The submitted score row for a team, or None if not yet submitted."""
    return await _fetchone(
        db_path, "SELECT * FROM altshot_scores WHERE team_id = ?",
        (team_id,))


async def altshot_team_member_ids(db_path, team_id: str) -> list[str]:
    """Registered (Discord) member ids on a team's roster."""
    members = await _altshot_members(db_path, team_id)
    return [m["discord_id"] for m in members if m["discord_id"]]


async def get_altshot_records(db_path, course: str,
                              team_size: int,
                              tee_position: str | None = None,
                              pin_position: str | None = None,
                              wind_strength: str | None = None,
                              green_speed: str | None = None) -> list[dict]:
    """Per-course, per-team-size, per-setup record leaderboard: all submitted
    team scores for that roster size whose tee time matches the given
    setup variables, best first. No notifications are ever sent for
    records."""
    clauses = ["tt.course = ?"]
    params: list = [course]
    for col, val in (("tt.tee_position", tee_position),
                     ("tt.pin_position", pin_position),
                     ("tt.wind_strength", wind_strength),
                     ("tt.green_speed", green_speed)):
        if val:
            clauses.append(f"{col} = ?")
            params.append(val)
    clauses.append(
        "(SELECT COUNT(*) FROM altshot_team_members m"
        " WHERE m.team_id = t.id) = ?")
    params.append(team_size)
    rows = await _fetchall(
        db_path,
        "SELECT s.*, t.player1_discord_id,"
        " tt.course, tt.pars, tt.label AS tt_label,"
        " tt.tee_position, tt.pin_position, tt.wind_strength,"
        " tt.green_speed"
        " FROM altshot_scores s"
        " JOIN altshot_teams t ON t.id = s.team_id"
        " JOIN altshot_tee_times tt ON tt.id = t.tee_time_id"
        f" WHERE {' AND '.join(clauses)}"
        " ORDER BY s.total ASC, s.submitted_at ASC",
        tuple(params),
    )
    records = []
    for r in rows:
        members = await _altshot_members(db_path, r["team_id"])
        names = await _altshot_member_names(db_path, members)
        try:
            pars = [int(x) for x in (r["pars"] or "").split(",") if x]
            to_par = r["total"] - sum(pars) if len(pars) == 18 else None
        except (ValueError, TypeError):
            to_par = None
        records.append({
            "course": r["course"],
            "total": r["total"],
            "to_par": to_par,
            "team_size": team_size,
            # No team names: records are keyed/displayed by player roster.
            "team_display": " & ".join(names),
            "player_names": names,
            "holes": _json_list(r["holes"]),
            "pars": [int(x) for x in (r["pars"] or "").split(",") if x],
            "tee_time_label": r["tt_label"],
            "tee_position": r["tee_position"],
            "pin_position": r["pin_position"],
            "wind_strength": r["wind_strength"],
            "green_speed": r["green_speed"],
            "submitted_at": r["submitted_at"],
        })
    return records


async def get_altshot_records_summary(
        db_path, team_size: int,
        tee_position: str | None = None,
        pin_position: str | None = None,
        wind_strength: str | None = None,
        green_speed: str | None = None) -> dict:
    """Best (lowest-total, earliest-submitted on ties) submitted alt-shot
    score per course for one roster size and setup — a single batched
    lookup for course pickers. Returns {course: record} with total,
    to_par, and the holding team's display name."""
    clauses = []
    params: list = []
    for col, val in (("tt.tee_position", tee_position),
                     ("tt.pin_position", pin_position),
                     ("tt.wind_strength", wind_strength),
                     ("tt.green_speed", green_speed)):
        if val:
            clauses.append(f"{col} = ?")
            params.append(val)
    clauses.append(
        "(SELECT COUNT(*) FROM altshot_team_members m"
        " WHERE m.team_id = t.id) = ?")
    params.append(team_size)
    rows = await _fetchall(
        db_path,
        "SELECT tt.course, s.total, s.team_id, s.submitted_at,"
        " tt.pars"
        " FROM altshot_scores s"
        " JOIN altshot_teams t ON t.id = s.team_id"
        " JOIN altshot_tee_times tt ON tt.id = t.tee_time_id"
        f" WHERE {' AND '.join(clauses)}"
        " ORDER BY tt.course ASC, s.total ASC, s.submitted_at ASC",
        tuple(params),
    )
    best: dict = {}
    for r in rows:
        course = r["course"]
        if course in best:
            continue  # rows are ordered best-first per course
        members = await _altshot_members(db_path, r["team_id"])
        names = await _altshot_member_names(db_path, members)
        try:
            pars = [int(x) for x in (r["pars"] or "").split(",") if x]
            to_par = r["total"] - sum(pars) if len(pars) == 18 else None
        except (ValueError, TypeError):
            to_par = None
        best[course] = {
            "course": course,
            "total": r["total"],
            "to_par": to_par,
            # No team names: the holding team is shown by player roster.
            "team_display": " & ".join(names),
        }
    return best


# ---------------------------------------------------------------- match-play
class MatchPlayError(Exception):
    """Match-play domain errors. str(e) is one of:
    'not_found', 'bad_format', 'bad_team_size', 'bad_side', 'full',
    'already_in', 'sides_not_full', 'bad_results'."""


def matchplay_outcome(hole_results: list) -> dict:
    """Pure match-play result computation from an 18-list of nullable ints
    (1 = side 1 wins the hole, -1 = side 2 wins, 0 = halved).

    lead is side-1's net holes won; remaining = holes not yet played."""
    played = sum(1 for r in hole_results if r is not None)
    lead = sum(r for r in hole_results if r is not None)
    remaining = 18 - played
    base = {"lead": lead, "played": played, "remaining": remaining}
    if remaining > 0:
        if lead > remaining:
            return {**base, "status": "completed", "winner_side": 1,
                    "result_text": f"{lead}&{remaining}"}
        if -lead > remaining:
            return {**base, "status": "completed", "winner_side": 2,
                    "result_text": f"{-lead}&{remaining}"}
    if played == 18:
        if lead > 0:
            return {**base, "status": "completed", "winner_side": 1,
                    "result_text": f"{lead} UP"}
        if lead < 0:
            return {**base, "status": "completed", "winner_side": 2,
                    "result_text": f"{-lead} UP"}
        return {**base, "status": "completed", "winner_side": None,
                "result_text": "All Square"}
    return {**base, "status": "in_progress", "winner_side": None,
            "result_text": ""}


def matchplay_live_text(outcome: dict, side1_name: str,
                        side2_name: str) -> str:
    """Human status line. Completed matches get a result banner
    ('Alumec wins 3&2' / 'All Square'); live matches get the UP / Dormie /
    All Square line."""
    if outcome["status"] == "completed":
        if outcome["winner_side"] == 1:
            return f"{side1_name} wins {outcome['result_text']}"
        if outcome["winner_side"] == 2:
            return f"{side2_name} wins {outcome['result_text']}"
        return "All Square"
    lead, remaining = outcome["lead"], outcome["remaining"]
    if lead == 0:
        return "All Square"
    if remaining > 0 and abs(lead) == remaining:
        return "Dormie"
    if lead > 0:
        return f"{side1_name} {lead} UP"
    return f"{side2_name} {-lead} UP"


async def _matchplay_side_members(db_path, side_id: str) -> list[dict]:
    return await _fetchall(
        db_path,
        "SELECT * FROM matchplay_side_members WHERE side_id = ?"
        " ORDER BY created_at",
        (side_id,))


async def _matchplay_member_names(db_path, members: list[dict]) -> list[str]:
    names = []
    for m in members:
        player = await get_player(db_path, m["discord_id"])
        names.append(display_name_of(player, m["discord_id"]))
    return names


async def _matchplay_side_json(db_path, side: dict) -> dict:
    members = await _matchplay_side_members(db_path, side["id"])
    names = await _matchplay_member_names(db_path, members)
    # Sides are identified purely by their players' names — no team names.
    return {
        "id": side["id"],
        "side_number": side["side_number"],
        "member_discord_ids": [m["discord_id"] for m in members],
        "member_names": names,
        "size": len(names),
        "display_name": " & ".join(names),
    }


async def _matchplay_score_json(db_path, tt: dict,
                                score: dict | None) -> dict | None:
    """Score row enriched with computed outcome fields and the live-text
    banner. None when no score has been saved yet."""
    if not score:
        return None
    import json
    sides = await _fetchall(
        db_path,
        "SELECT * FROM matchplay_sides WHERE tee_time_id = ?"
        " ORDER BY side_number",
        (tt["id"],))
    side_jsons = [await _matchplay_side_json(db_path, s) for s in sides]
    s1 = side_jsons[0]["display_name"] if side_jsons else "Side 1"
    s2 = (side_jsons[1]["display_name"] if len(side_jsons) > 1
          else "Side 2")
    results = json.loads(score["hole_results"])
    outcome = matchplay_outcome(results)
    return {
        "hole_results": results,
        "status": score["status"],
        "winner_side": score["winner_side"],
        "result_text": score["result_text"],
        "lead": outcome["lead"],
        "played": outcome["played"],
        "remaining": outcome["remaining"],
        "live_text": matchplay_live_text(
            {"status": score["status"],
             "winner_side": score["winner_side"],
             "result_text": score["result_text"],
             "lead": outcome["lead"],
             "played": outcome["played"],
             "remaining": outcome["remaining"]},
            s1 or "Side 1", s2 or "Side 2"),
        "submitted_by": score["submitted_by"],
        "submitted_at": score["submitted_at"],
    }


async def _matchplay_tee_time_json(db_path, row: dict) -> dict:
    sides = await _fetchall(
        db_path,
        "SELECT * FROM matchplay_sides WHERE tee_time_id = ?"
        " ORDER BY side_number",
        (row["id"],))
    side_jsons = [await _matchplay_side_json(db_path, s) for s in sides]
    cap = 1 if row["format"] == "single" else (row["team_size"] or 2)
    score = await _fetchone(
        db_path, "SELECT * FROM matchplay_scores WHERE tee_time_id = ?",
        (row["id"],))
    return {
        "id": row["id"],
        "creator_discord_id": row["creator_discord_id"],
        "label": row["label"],
        "course": row["course"],
        "pars": row["pars"],
        "tee_position": row["tee_position"],
        "pin_position": row["pin_position"],
        "wind_strength": row["wind_strength"],
        "green_speed": row["green_speed"],
        "starts_at": row["starts_at"],
        "format": row["format"],
        "team_size": row["team_size"],
        "side_cap": cap,
        "notes": row["notes"],
        "created_at": row["created_at"],
        "casual_tee_time_id": row.get("casual_tee_time_id"),
        "sides": side_jsons,
        "both_full": all(s["size"] >= cap for s in side_jsons)
        and len(side_jsons) == 2,
        "score": await _matchplay_score_json(db_path, row, score),
    }


async def create_matchplay_tee_time(
    db_path, creator_discord_id: str, label: str, course: str, pars: str,
    tee_position: str = "back", pin_position: str = "black",
    wind_strength: str = "moderate", green_speed: str = "pro",
    starts_at: str = "", format: str = "single", team_size: int = 1,
    notes: str = "", casual_tee_time_id: str | None = None,
) -> str:
    import uuid
    if format not in ("single", "bestball"):
        raise MatchPlayError("bad_format")
    if format == "single":
        if team_size not in (1, None):
            raise MatchPlayError("bad_team_size")
        team_size = 1
    elif team_size not in (2, 3, 4):
        raise MatchPlayError("bad_team_size")
    tt_id = uuid.uuid4().hex[:12]
    side1_id = uuid.uuid4().hex[:12]
    side2_id = uuid.uuid4().hex[:12]
    # No team names in matchplay: sides are identified by their players.
    await _execute(
        db_path,
        "INSERT INTO matchplay_tee_times (id, creator_discord_id, label,"
        " course, pars, tee_position, pin_position, wind_strength,"
        " green_speed, starts_at, format, team_size, notes, casual_tee_time_id,"
        " created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (tt_id, creator_discord_id, label, course, pars, tee_position,
         pin_position, wind_strength, green_speed, starts_at, format,
         team_size, notes, casual_tee_time_id, utcnow_iso()),
    )
    for n, side_id in ((1, side1_id), (2, side2_id)):
        await _execute(
            db_path,
            "INSERT INTO matchplay_sides (id, tee_time_id, side_number,"
            " team_name, created_at) VALUES (?,?,?,?,?)",
            (side_id, tt_id, n, "", utcnow_iso()),
        )
        if n == 1:
            # The creator takes side 1's first spot.
            await _execute(
                db_path,
                "INSERT INTO matchplay_side_members (id, side_id,"
                " discord_id, created_at) VALUES (?,?,?,?)",
                (uuid.uuid4().hex[:12], side_id, creator_discord_id,
                 utcnow_iso()),
            )
    return tt_id


async def list_matchplay_tee_times(db_path, upcoming_only: bool = True,
                                   limit: int = 100) -> list[dict]:
    if upcoming_only:
        rows = await _fetchall(
            db_path,
            "SELECT * FROM matchplay_tee_times WHERE starts_at >= ?"
            " AND casual_tee_time_id IS NULL"
            " ORDER BY starts_at ASC LIMIT ?",
            (upcoming_bound_iso(), limit),
        )
    else:
        rows = await _fetchall(
            db_path,
            "SELECT * FROM matchplay_tee_times WHERE casual_tee_time_id IS NULL"
            " ORDER BY starts_at DESC LIMIT ?",
            (limit,),
        )
    return [await _matchplay_tee_time_json(db_path, r) for r in rows]


async def get_matchplay_tee_time(db_path, tt_id: str) -> dict | None:
    row = await _fetchone(
        db_path, "SELECT * FROM matchplay_tee_times WHERE id = ?",
        (tt_id,))
    if not row:
        return None
    return await _matchplay_tee_time_json(db_path, row)


async def _matchplay_member_side(db_path, tt_id: str,
                                 discord_id: str) -> dict | None:
    """The side (in this tee time) that has discord_id on its roster."""
    return await _fetchone(
        db_path,
        "SELECT s.* FROM matchplay_sides s"
        " JOIN matchplay_side_members m ON m.side_id = s.id"
        " WHERE s.tee_time_id = ? AND m.discord_id = ?",
        (tt_id, discord_id),
    )


async def matchplay_member_ids(db_path, tt_id: str) -> list[str]:
    rows = await _fetchall(
        db_path,
        "SELECT m.discord_id FROM matchplay_side_members m"
        " JOIN matchplay_sides s ON s.id = m.side_id"
        " WHERE s.tee_time_id = ?",
        (tt_id,))
    return [r["discord_id"] for r in rows]


async def join_matchplay_tee_time(db_path, tt_id: str, discord_id: str,
                                  side_number: int) -> dict:
    tt = await _fetchone(
        db_path, "SELECT * FROM matchplay_tee_times WHERE id = ?", (tt_id,))
    if not tt:
        raise MatchPlayError("not_found")
    if side_number not in (1, 2):
        raise MatchPlayError("bad_side")
    if await _matchplay_member_side(db_path, tt_id, discord_id):
        raise MatchPlayError("already_in")
    side = await _fetchone(
        db_path,
        "SELECT * FROM matchplay_sides WHERE tee_time_id = ?"
        " AND side_number = ?",
        (tt_id, side_number))
    if not side:
        raise MatchPlayError("not_found")
    members = await _matchplay_side_members(db_path, side["id"])
    cap = 1 if tt["format"] == "single" else (tt["team_size"] or 2)
    if len(members) >= cap:
        raise MatchPlayError("full")
    import uuid
    await _execute(
        db_path,
        "INSERT INTO matchplay_side_members (id, side_id, discord_id,"
        " created_at) VALUES (?,?,?,?)",
        (uuid.uuid4().hex[:12], side["id"], discord_id, utcnow_iso()),
    )
    return await get_matchplay_tee_time(db_path, tt_id)


async def leave_matchplay_tee_time(db_path, tt_id: str,
                                   discord_id: str) -> dict | None:
    tt = await _fetchone(
        db_path, "SELECT * FROM matchplay_tee_times WHERE id = ?", (tt_id,))
    if not tt:
        return None
    side = await _matchplay_member_side(db_path, tt_id, discord_id)
    if not side:
        return await _matchplay_tee_time_json(db_path, tt)
    await _execute(
        db_path,
        "DELETE FROM matchplay_side_members WHERE side_id = ?"
        " AND discord_id = ?",
        (side["id"], discord_id),
    )
    return await get_matchplay_tee_time(db_path, tt_id)


async def update_matchplay_tee_time(db_path, tt_id: str,
                                    fields: dict) -> dict | None:
    tt = await _fetchone(
        db_path, "SELECT * FROM matchplay_tee_times WHERE id = ?", (tt_id,))
    if not tt:
        return None
    allowed = {"label", "course", "pars", "tee_position", "pin_position",
               "wind_strength", "green_speed", "starts_at", "notes"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if updates:
        sets = [f"{k} = ?" for k in updates]
        await _execute(
            db_path,
            f"UPDATE matchplay_tee_times SET {', '.join(sets)} WHERE id = ?",
            tuple(updates[k] for k in updates) + (tt_id,),
        )
    # No team names in matchplay: side names are never renamed.
    return await get_matchplay_tee_time(db_path, tt_id)


async def delete_matchplay_tee_time(db_path, tt_id: str) -> None:
    side_ids = await _fetchall(
        db_path, "SELECT id FROM matchplay_sides WHERE tee_time_id = ?",
        (tt_id,))
    for s in side_ids:
        await _execute(
            db_path, "DELETE FROM matchplay_side_members WHERE side_id = ?",
            (s["id"],))
    await _execute(db_path, "DELETE FROM matchplay_sides WHERE tee_time_id = ?",
                   (tt_id,))
    await _execute(db_path, "DELETE FROM matchplay_scores WHERE tee_time_id = ?",
                   (tt_id,))
    await _execute(db_path, "DELETE FROM matchplay_tee_times WHERE id = ?",
                   (tt_id,))


def _matchplay_validate_results(hole_results) -> list:
    if (not isinstance(hole_results, list) or len(hole_results) != 18
            or any(r is not None and r not in (-1, 0, 1)
                   for r in hole_results)):
        raise MatchPlayError("bad_results")
    return list(hole_results)


async def _matchplay_sides_full(db_path, tt: dict) -> bool:
    sides = await _fetchall(
        db_path,
        "SELECT * FROM matchplay_sides WHERE tee_time_id = ?"
        " ORDER BY side_number",
        (tt["id"],))
    if len(sides) != 2:
        return False
    cap = 1 if tt["format"] == "single" else (tt["team_size"] or 2)
    for s in sides:
        members = await _matchplay_side_members(db_path, s["id"])
        if len(members) < cap:
            return False
    return True


async def _matchplay_apply_records(db_path, tt: dict, winner_side: int | None,
                                   delta: int) -> None:
    """Apply (+1) or un-apply (-1) W-L-T tallies for a completed match.
    Tallies are keyed by the tee time's format ('single' | 'bestball').
    Called with +1 when a match completes and -1 when a previous completion
    is undone (score edited back to in-progress, changed, or cleared)."""
    import uuid
    sides = await _fetchall(
        db_path,
        "SELECT * FROM matchplay_sides WHERE tee_time_id = ?"
        " ORDER BY side_number",
        (tt["id"],))
    if len(sides) != 2:
        return
    rosters = []
    for s in sides:
        members = await _matchplay_side_members(db_path, s["id"])
        rosters.append(members)
    fmt = (tt.get("format") or "single").strip().lower()
    for idx, members in enumerate(rosters):
        side_no = idx + 1
        if winner_side is None:
            col = "ties"
        elif winner_side == side_no:
            col = "wins"
        else:
            col = "losses"
        for m in members:
            player = await get_player(db_path, m["discord_id"])
            name = display_name_of(player, m["discord_id"])
            await _execute(
                db_path,
                "INSERT INTO matchplay_records (id, format, discord_id,"
                " player_name, wins, losses, ties)"
                " VALUES (?,?,?,?,?,?,?)"
                " ON CONFLICT (format, discord_id)"
                " DO UPDATE SET player_name = excluded.player_name,"
                f" {col} = {col} + ?",
                (uuid.uuid4().hex[:12], fmt, m["discord_id"], name,
                 1 if col == "wins" else 0, 1 if col == "losses" else 0,
                 1 if col == "ties" else 0, delta),
            )


async def get_matchplay_score(db_path, tt_id: str) -> dict | None:
    return await _fetchone(
        db_path, "SELECT * FROM matchplay_scores WHERE tee_time_id = ?",
        (tt_id,))


async def matchplay_score_json(db_path, tt_id: str) -> dict | None:
    """The enriched score payload for a tee time (None if never saved)."""
    tt = await _fetchone(
        db_path, "SELECT * FROM matchplay_tee_times WHERE id = ?", (tt_id,))
    if not tt:
        return None
    score = await get_matchplay_score(db_path, tt_id)
    return await _matchplay_score_json(db_path, tt, score)


async def save_matchplay_score(db_path, tt_id: str, hole_results: list,
                               submitted_by: str) -> dict:
    """Save (live) hole results. Both sides must be full. Computes the
    outcome server-side; completing the match applies W-L-T records.
    Re-saving a completed match first un-applies the old result's records
    (the API layer gates that to mod/admin)."""
    import json
    tt = await _fetchone(
        db_path, "SELECT * FROM matchplay_tee_times WHERE id = ?", (tt_id,))
    if not tt:
        raise MatchPlayError("not_found")
    results = _matchplay_validate_results(hole_results)
    if not await _matchplay_sides_full(db_path, tt):
        raise MatchPlayError("sides_not_full")
    outcome = matchplay_outcome(results)
    existing = await get_matchplay_score(db_path, tt_id)
    if existing and existing["status"] == "completed":
        await _matchplay_apply_records(
            db_path, tt, existing["winner_side"], -1)
    now = utcnow_iso()
    await _execute(
        db_path,
        "INSERT INTO matchplay_scores (tee_time_id, hole_results, status,"
        " winner_side, result_text, submitted_by, submitted_at)"
        " VALUES (?,?,?,?,?,?,?)"
        " ON CONFLICT(tee_time_id) DO UPDATE SET"
        " hole_results = excluded.hole_results,"
        " status = excluded.status, winner_side = excluded.winner_side,"
        " result_text = excluded.result_text,"
        " submitted_by = excluded.submitted_by,"
        " submitted_at = excluded.submitted_at",
        (tt_id, json.dumps(results), outcome["status"],
         outcome["winner_side"], outcome["result_text"], submitted_by, now),
    )
    if outcome["status"] == "completed":
        await _matchplay_apply_records(
            db_path, tt, outcome["winner_side"], +1)
    score = await get_matchplay_score(db_path, tt_id)
    return await _matchplay_score_json(db_path, tt, score)


async def delete_matchplay_score(db_path, tt_id: str) -> None:
    """Clear a score back to 18 nulls / in_progress. Un-applies W-L-T
    records when the score had completed the match (the API layer gates
    that case to mod/admin)."""
    import json
    tt = await _fetchone(
        db_path, "SELECT * FROM matchplay_tee_times WHERE id = ?", (tt_id,))
    if not tt:
        raise MatchPlayError("not_found")
    existing = await get_matchplay_score(db_path, tt_id)
    if existing and existing["status"] == "completed":
        await _matchplay_apply_records(
            db_path, tt, existing["winner_side"], -1)
    await _execute(
        db_path,
        "INSERT INTO matchplay_scores (tee_time_id, hole_results, status,"
        " winner_side, result_text, submitted_by, submitted_at)"
        " VALUES (?,?,?,?,?,?,?)"
        " ON CONFLICT(tee_time_id) DO UPDATE SET"
        " hole_results = excluded.hole_results,"
        " status = excluded.status, winner_side = excluded.winner_side,"
        " result_text = excluded.result_text,"
        " submitted_by = excluded.submitted_by,"
        " submitted_at = excluded.submitted_at",
        (tt_id, json.dumps([None] * 18), "in_progress", None, "",
         "", utcnow_iso()),
    )


async def get_matchplay_records(db_path, format: str) -> list[dict]:
    """Per-format ('single' | 'bestball') player W-L-T leaderboard,
    wins first."""
    rows = await _fetchall(
        db_path,
        "SELECT discord_id, player_name, wins, losses, ties"
        " FROM matchplay_records"
        " WHERE format = ?"
        " ORDER BY wins DESC, losses ASC, ties DESC, player_name ASC",
        (format,),
    )
    records = []
    for r in rows:
        records.append({
            "discord_id": r["discord_id"],
            "player_name": r["player_name"],
            "wins": r["wins"],
            "losses": r["losses"],
            "ties": r["ties"],
        })
    return records


# ------------------------------------------ league placeholders / Squabbit
# Cayden, 2026-12-11: Squabbit names that are very close to exactly one
# Golf+ username may take a placeholder automatically. Anything
# ambiguous or merely similar stays a placeholder for an admin. The
# thresholds below are deliberately conservative: punctuation/space
# changes, a short numeric suffix (Bdog420 / Bdog420.2022), a short
# clan prefix (TGC_Mkey44 / Mkey44), or one typo in a longer name can
# auto-match; real names, reordered names, and Hulk31 / Hulk0331 do not.

def normalize_placeholder_name(name) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").strip().lower())


def _edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(cur[-1] + 1, prev[j] + 1,
                           prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def placeholder_name_match(source_name, golfplus_handle) -> dict:
    """One Squabbit-name/Golf+-handle comparison.

    Returns a method and confidence even for a mere suggestion; only
    ``placeholder_auto_candidate`` decides whether it is safe to claim.
    """
    source = (source_name or "").strip()
    handle = (golfplus_handle or "").strip()
    a, b = normalize_placeholder_name(source), normalize_placeholder_name(handle)
    if not a or not b:
        return {"method": "none", "confidence": 0.0}
    if source.lower() == handle.lower():
        return {"method": "exact", "confidence": 1.0}
    if a == b:
        return {"method": "normalized_exact", "confidence": 0.99}
    short, long = sorted((a, b), key=len)
    if (len(short) >= 5 and long.startswith(short)
            and long[len(short):].isdigit()
            and len(long) - len(short) <= 4):
        return {"method": "numeric_suffix",
                "confidence": 0.96 if len(long) - len(short) <= 2 else 0.94}
    if (len(short) >= 5 and long.endswith(short)
            and len(long) - len(short) <= 3
            and long[:len(long) - len(short)].isalpha()):
        return {"method": "short_prefix", "confidence": 0.93}
    distance = _edit_distance(a, b)
    if distance == 1 and min(len(a), len(b)) >= 6:
        return {"method": "one_typo", "confidence": 0.92}
    if distance == 2 and min(len(a), len(b)) >= 11:
        return {"method": "two_typos_long", "confidence": 0.90}
    ratio = SequenceMatcher(None, a, b).ratio()
    # A shared whole token is useful in the admin queue (Andrew Storey /
    # Storey), but never enough to auto-claim.
    a_tokens = {normalize_placeholder_name(x) for x in re.split(r"\W+", source)}
    b_tokens = {normalize_placeholder_name(x) for x in re.split(r"\W+", handle)}
    if (a_tokens & b_tokens) - {""}:
        ratio = max(ratio, 0.68)
    return {"method": "similar", "confidence": round(min(0.84, ratio), 3)}


async def get_league_placeholder(db_path, placeholder_id) -> dict | None:
    return await _fetchone(
        db_path, "SELECT * FROM league_placeholders WHERE id = ?",
        (placeholder_id,))


async def placeholder_match_candidates(db_path, placeholder) -> list[dict]:
    """Ranked app-player suggestions for one placeholder."""
    if isinstance(placeholder, int):
        placeholder = await get_league_placeholder(db_path, placeholder)
    if not placeholder:
        return []
    rejected = {r["discord_id"] for r in await _fetchall(
        db_path,
        "SELECT discord_id FROM placeholder_match_rejections"
        " WHERE placeholder_id = ?", (placeholder["id"],))}
    claimed_elsewhere = {r["claimed_by"] for r in await _fetchall(
        db_path,
        "SELECT claimed_by FROM league_placeholders"
        " WHERE guild_id = ? AND league = ? AND status = 'claimed'"
        " AND id != ? AND claimed_by IS NOT NULL",
        (placeholder["guild_id"], placeholder["league"], placeholder["id"]))}
    players = await _fetchall(
        db_path,
        "SELECT p.*, EXISTS (SELECT 1 FROM gate_profiles gp"
        " WHERE gp.guild_id = ? AND gp.discord_id = p.discord_id"
        " AND TRIM(gp.golf_username) = TRIM(p.golfplus_handle)"
        " COLLATE NOCASE) AS verified FROM players p"
        " WHERE TRIM(COALESCE(p.golfplus_handle,'')) != ''",
        (placeholder["guild_id"],))
    out = []
    for p in players:
        if p["discord_id"] in rejected or p["discord_id"] in claimed_elsewhere:
            continue
        match = placeholder_name_match(
            placeholder["display_name"], p["golfplus_handle"])
        mapped = (placeholder.get("mapped_golfplus_handle") or "").strip()
        if mapped and mapped.lower() == p["golfplus_handle"].strip().lower():
            match = {"method": "admin_mapped_handle", "confidence": 1.0}
        if match["confidence"] >= 0.50:
            out.append({
                "discord_id": p["discord_id"],
                "display_name": p["display_name"],
                "golfplus_handle": p["golfplus_handle"],
                "verified": bool(p.get("verified")),
                **match,
            })
    return sorted(out, key=lambda r: (-r["confidence"], not r["verified"],
                                      r["golfplus_handle"].lower()))[:5]


def placeholder_auto_candidate(candidates: list[dict]) -> dict | None:
    """The sole high-confidence candidate, or None for admin review."""
    if not candidates or candidates[0]["confidence"] < 0.90:
        return None
    top = candidates[0]
    others = []
    for c in candidates[1:]:
        # A gate-verified exact identity beats unverified accounts that
        # merely typed the same Golf+ handle.
        if (top.get("verified") and not c.get("verified")
                and normalize_placeholder_name(c["golfplus_handle"])
                == normalize_placeholder_name(top["golfplus_handle"])):
            continue
        others.append(c)
    if others and others[0]["confidence"] >= 0.85 \
            and top["confidence"] - others[0]["confidence"] < 0.07:
        return None
    return top


async def sync_placeholder_entries(db_path, placeholder_id=None,
                                   tournament_id=None, today=None) -> int:
    """Give solo placeholders their anchor and remaining league events.

    No earlier-event backfill: a tournament must be the anchor itself,
    or start on/after the anchor and still be current/future when the
    entry is first created. Claimed identities keep internal entries so
    an admin undo restores the same placeholder, but only active ones
    are ever displayed as placeholders.
    """
    sql = ("SELECT * FROM league_placeholders WHERE status != 'inactive'"
           " AND league IN ('protour','ggaccessible')")
    params = []
    if placeholder_id is not None:
        sql += " AND id = ?"; params.append(placeholder_id)
    identities = await _fetchall(db_path, sql, tuple(params))
    added = 0
    for ident in identities:
        tournaments = await _fetchall(
            db_path,
            "SELECT * FROM tournaments WHERE guild_id = ? AND league = ?"
            " AND format = 'stroke'"
            + (" AND id = ?" if tournament_id is not None else ""),
            (ident["guild_id"], ident["league"])
            + ((tournament_id,) if tournament_id is not None else ()))
        for t in tournaments:
            anchor = t["id"] == ident.get("anchor_tournament_id")
            eligible = ident.get("eligible_from")
            if not anchor:
                if tournament_is_historical(t, today=today):
                    continue
                if eligible and (t.get("start_date") or "") < eligible:
                    continue
            _, n = await _execute(
                db_path,
                "INSERT OR IGNORE INTO placeholder_entries"
                " (placeholder_id, tournament_id) VALUES (?,?)",
                (ident["id"], t["id"]))
            added += n
    return added


async def _con_placeholder_by_alias(con, guild_id, league, norm):
    if not norm:
        return None
    return await _con_fetchone(
        con,
        "SELECT p.* FROM placeholder_aliases a"
        " JOIN league_placeholders p ON p.id = a.placeholder_id"
        " WHERE a.guild_id = ? AND a.league = ? AND a.normalized_name = ?",
        (str(guild_id), league, norm))


async def add_placeholder_alias(db_path, placeholder, source_name) -> dict:
    """Attach a spelling, returning the identity it actually points to.

    The API and bot share one SQLite file, so another writer may have
    claimed this normalized alias first. INSERT OR IGNORE makes that
    race harmless, but only the refetch tells the caller who won.
    """
    norm = normalize_placeholder_name(source_name)
    if not norm:
        return placeholder
    async with _connect(db_path) as con:
        await con.execute("BEGIN IMMEDIATE")
        try:
            await con.execute(
                "INSERT OR IGNORE INTO placeholder_aliases"
                " (guild_id, league, normalized_name, source_name,"
                " placeholder_id) VALUES (?,?,?,?,?)",
                (placeholder["guild_id"], placeholder["league"], norm,
                 source_name.strip(), placeholder["id"]))
            row = await _con_placeholder_by_alias(
                con, placeholder["guild_id"], placeholder["league"], norm)
            await con.commit()
        except Exception:
            await con.rollback()
            raise
    return row or placeholder


async def ensure_league_placeholder(db_path, guild_id, league, name,
                                    anchor_tournament_id=None,
                                    auto_match=True) -> dict:
    league = validate_league(league)
    name = (name or "").strip()
    if not name:
        raise ValueError("placeholder name required")
    norm = normalize_placeholder_name(name)
    # One immediate transaction for lookup + create + alias. On Render
    # the API and bot both run the startup placeholder sweep against
    # this file: a check-then-insert across separate connections let
    # both see the identity missing and crashed one process on the
    # UNIQUE constraint. BEGIN IMMEDIATE also stops an alias for this
    # spelling appearing between the lookup and the insert (which
    # would leave a duplicate identity); INSERT OR IGNORE + refetch
    # keeps the create itself idempotent as a second line of defense.
    async with _connect(db_path) as con:
        await con.execute("BEGIN IMMEDIATE")
        try:
            row = await _con_placeholder_by_alias(
                con, guild_id, league, norm)
            if row is None:
                row = await _con_fetchone(
                    con,
                    "SELECT * FROM league_placeholders WHERE guild_id = ?"
                    " AND league = ? AND normalized_name = ?",
                    (str(guild_id), league, norm))
            if row is None:
                anchor = (await _con_fetchone(
                    con, "SELECT * FROM tournaments WHERE id = ?",
                    (anchor_tournament_id,))
                    if anchor_tournament_id else None)
                now = utcnow_iso()
                await con.execute(
                    "INSERT OR IGNORE INTO league_placeholders"
                    " (guild_id, league, display_name, normalized_name,"
                    " anchor_tournament_id, eligible_from, created_at,"
                    " updated_at) VALUES (?,?,?,?,?,?,?,?)",
                    (str(guild_id), league, name, norm,
                     anchor_tournament_id,
                     anchor.get("start_date") if anchor else None,
                     now, now))
                row = await _con_fetchone(
                    con,
                    "SELECT * FROM league_placeholders WHERE guild_id = ?"
                    " AND league = ? AND normalized_name = ?",
                    (str(guild_id), league, norm))
                if row is None:  # pragma: no cover - insert was ignored
                    raise RuntimeError("placeholder identity was not created")
            if norm:
                await con.execute(
                    "INSERT OR IGNORE INTO placeholder_aliases"
                    " (guild_id, league, normalized_name, source_name,"
                    " placeholder_id) VALUES (?,?,?,?,?)",
                    (str(guild_id), league, norm, name, row["id"]))
                # The alias is authoritative if it was already present.
                row = (await _con_placeholder_by_alias(
                    con, guild_id, league, norm)) or row
            await con.commit()
        except Exception:
            await con.rollback()
            raise
    await sync_placeholder_entries(db_path, placeholder_id=row["id"])
    if auto_match and row["status"] == "active":
        await auto_claim_league_placeholder(db_path, row["id"])
        row = await get_league_placeholder(db_path, row["id"])
    return row


async def ensure_team_placeholder_identities(db_path) -> int:
    rows = await _fetchall(
        db_path,
        "SELECT DISTINCT tour.guild_id, tp.placeholder_name,"
        " MIN(tour.id) AS anchor_id FROM team_placeholders tp"
        " JOIN teams t ON t.id = tp.team_id"
        " JOIN tournaments tour ON tour.id = t.tournament_id"
        " WHERE tour.league = 'gga_teams'"
        " GROUP BY tour.guild_id, tp.placeholder_name COLLATE NOCASE")
    for r in rows:
        await ensure_league_placeholder(
            db_path, r["guild_id"], "gga_teams", r["placeholder_name"],
            r["anchor_id"], auto_match=False)
    return len(rows)


async def _claim_team_slots_for_placeholder(db_path, placeholder,
                                            discord_id) -> list[dict]:
    rows = await _fetchall(
        db_path,
        "SELECT tp.id, tp.team_id, t.tournament_id, t.name AS team_name"
        " FROM team_placeholders tp JOIN teams t ON t.id = tp.team_id"
        " JOIN tournaments tour ON tour.id = t.tournament_id"
        " WHERE tour.guild_id = ? AND tour.league = 'gga_teams'"
        " AND tp.placeholder_name = ? COLLATE NOCASE"
        " ORDER BY tp.team_id, tp.id",
        (placeholder["guild_id"], placeholder["display_name"]))
    if not rows:
        return []
    team_name = rows[0]["team_name"].strip().lower()
    claimed = []
    for r in rows:
        if r["team_name"].strip().lower() != team_name:
            continue
        await _execute(db_path, "DELETE FROM team_placeholders WHERE id = ?",
                       (r["id"],))
        await add_team_member(db_path, r["team_id"], discord_id)
        await register_player(db_path, r["tournament_id"], discord_id)
        await _execute(
            db_path,
            "INSERT OR IGNORE INTO placeholder_team_claims"
            " (placeholder_id, team_id) VALUES (?,?)",
            (placeholder["id"], r["team_id"]))
        claimed.append(r)
    return claimed


async def claim_league_placeholder(db_path, placeholder_id, discord_id,
                                   method="admin", confidence=1.0) -> dict:
    placeholder = await get_league_placeholder(db_path, placeholder_id)
    if placeholder is None:
        raise ValueError("placeholder_not_found")
    if await get_player(db_path, discord_id) is None:
        raise ValueError("player_not_found")
    other = await _fetchone(
        db_path,
        "SELECT id FROM league_placeholders WHERE guild_id = ?"
        " AND league = ? AND status = 'claimed' AND claimed_by = ?"
        " AND id != ?",
        (placeholder["guild_id"], placeholder["league"], discord_id,
         placeholder_id))
    if other:
        raise ValueError("player_already_claimed_placeholder")
    if placeholder["status"] == "claimed" \
            and placeholder.get("claimed_by") != discord_id:
        raise ValueError("placeholder_already_claimed")
    # A deliberate claim reverses an earlier unlink/rejection of this
    # exact pair, so Cayden's unlink stays manually reversible.
    await _execute(
        db_path,
        "DELETE FROM placeholder_match_rejections"
        " WHERE placeholder_id = ? AND discord_id = ?",
        (placeholder_id, discord_id))
    await _execute(
        db_path,
        "UPDATE league_placeholders SET status = 'claimed', claimed_by = ?,"
        " match_method = ?, match_confidence = ?, updated_at = ? WHERE id = ?",
        (discord_id, method, confidence, utcnow_iso(), placeholder_id))
    await _execute(
        db_path,
        "UPDATE imported_scores SET player_discord_id = ?"
        " WHERE placeholder_id = ?", (discord_id, placeholder_id))
    # Official points physically transfer (so cards/standings see the
    # real player); transferred_to is the receipt an undo reverses.
    for r in await _fetchall(
            db_path,
            "SELECT * FROM placeholder_season_points"
            " WHERE placeholder_id = ? AND transferred_to IS NULL",
            (placeholder_id,)):
        _, n = await _execute(
            db_path,
            "INSERT OR IGNORE INTO season_points"
            " (season_id, tournament_id, player_discord_id, position, points)"
            " VALUES (?,?,?,?,?)",
            (r["season_id"], r["tournament_id"], discord_id,
             r["position"], r["points"]))
        if n:
            await _execute(
                db_path,
                "UPDATE placeholder_season_points SET transferred_to = ?"
                " WHERE season_id = ? AND tournament_id = ?"
                " AND placeholder_id = ?",
                (discord_id, r["season_id"], r["tournament_id"],
                 placeholder_id))
    if placeholder["league"] == "gga_teams":
        await _claim_team_slots_for_placeholder(
            db_path, placeholder, discord_id)
    await sync_automatic_registrations(db_path, discord_id=discord_id)
    return await get_league_placeholder(db_path, placeholder_id)


async def undo_league_placeholder_claim(db_path, placeholder_id,
                                        unlinked_by=None) -> dict:
    placeholder = await get_league_placeholder(db_path, placeholder_id)
    if placeholder is None:
        raise ValueError("placeholder_not_found")
    discord_id = placeholder.get("claimed_by")
    if discord_id:
        # Record the pair as rejected so the next sync/startup sweep
        # cannot silently auto-claim it straight back (an exact-name
        # claim otherwise would). claim_league_placeholder clears
        # this, so a deliberate re-link still works.
        await reject_placeholder_match(db_path, placeholder_id, discord_id,
                                       unlinked_by)
        for r in await _fetchall(
                db_path,
                "SELECT * FROM placeholder_season_points"
                " WHERE placeholder_id = ? AND transferred_to = ?",
                (placeholder_id, discord_id)):
            await _execute(
                db_path,
                "DELETE FROM season_points WHERE season_id = ?"
                " AND tournament_id = ? AND player_discord_id = ?"
                " AND position = ? AND points = ?",
                (r["season_id"], r["tournament_id"], discord_id,
                 r["position"], r["points"]))
        await _execute(
            db_path,
            "UPDATE placeholder_season_points SET transferred_to = NULL"
            " WHERE placeholder_id = ?", (placeholder_id,))
        for r in await _fetchall(
                db_path,
                "SELECT team_id FROM placeholder_team_claims"
                " WHERE placeholder_id = ?", (placeholder_id,)):
            if not await team_has_submitted_cards(db_path, r["team_id"]):
                await remove_team_member(db_path, r["team_id"], discord_id)
                await _execute(
                    db_path,
                    "INSERT OR IGNORE INTO team_placeholders"
                    " (team_id, placeholder_name, created_at) VALUES (?,?,?)",
                    (r["team_id"], placeholder["display_name"], utcnow_iso()))
        await _execute(
            db_path,
            "DELETE FROM placeholder_team_claims WHERE placeholder_id = ?",
            (placeholder_id,))
    await _execute(
        db_path,
        "UPDATE imported_scores SET player_discord_id = NULL"
        " WHERE placeholder_id = ?", (placeholder_id,))
    await _execute(
        db_path,
        "UPDATE league_placeholders SET status = 'active', claimed_by = NULL,"
        " match_method = NULL, match_confidence = NULL, updated_at = ?"
        " WHERE id = ?", (utcnow_iso(), placeholder_id))
    if discord_id:
        await sync_automatic_registrations(db_path, discord_id=discord_id)
    return await get_league_placeholder(db_path, placeholder_id)


async def auto_claim_league_placeholder(db_path, placeholder_id) -> dict | None:
    placeholder = await get_league_placeholder(db_path, placeholder_id)
    if not placeholder or placeholder["status"] != "active":
        return None
    candidate = placeholder_auto_candidate(
        await placeholder_match_candidates(db_path, placeholder))
    if candidate is None:
        return None
    try:
        return await claim_league_placeholder(
            db_path, placeholder_id, candidate["discord_id"],
            candidate["method"], candidate["confidence"])
    except ValueError:
        return None


async def auto_claim_league_placeholders(db_path, discord_id=None) -> list[dict]:
    claimed = []
    for p in await _fetchall(
            db_path,
            "SELECT * FROM league_placeholders WHERE status = 'active'"
            " ORDER BY id"):
        candidate = placeholder_auto_candidate(
            await placeholder_match_candidates(db_path, p))
        if candidate is None:
            continue
        if discord_id is not None and candidate["discord_id"] != discord_id:
            continue
        row = await auto_claim_league_placeholder(db_path, p["id"])
        if row:
            claimed.append(row)
    return claimed


async def list_tournament_placeholders(db_path, tournament_id) -> list[dict]:
    return await _fetchall(
        db_path,
        "SELECT p.* FROM placeholder_entries e"
        " JOIN league_placeholders p ON p.id = e.placeholder_id"
        " WHERE e.tournament_id = ? AND p.status = 'active'"
        " ORDER BY p.display_name COLLATE NOCASE", (tournament_id,))


async def list_league_placeholders(db_path, guild_id, league) -> list[dict]:
    rows = await _fetchall(
        db_path,
        "SELECT p.*, (SELECT COUNT(*) FROM placeholder_entries e"
        " WHERE e.placeholder_id = p.id) AS entry_count"
        " FROM league_placeholders p WHERE guild_id = ? AND league = ?"
        " AND status != 'inactive' ORDER BY status, display_name COLLATE NOCASE",
        (str(guild_id), league))
    for r in rows:
        r["suggestions"] = (await placeholder_match_candidates(db_path, r)
                            if r["status"] == "active" else [])
        r["needs_review"] = r["status"] == "active"
    return rows


async def update_league_placeholder(db_path, placeholder_id, *,
                                    display_name=None,
                                    mapped_golfplus_handle=None,
                                    inactive=None) -> dict:
    p = await get_league_placeholder(db_path, placeholder_id)
    if p is None:
        raise ValueError("placeholder_not_found")
    if display_name:
        # The old Squabbit spelling remains an alias; corrections must
        # not make the next poll invent a second person.
        await add_placeholder_alias(db_path, p, p["display_name"])
        await _execute(
            db_path,
            "UPDATE league_placeholders SET display_name = ?, updated_at = ?"
            " WHERE id = ?", (display_name.strip(), utcnow_iso(), placeholder_id))
        p = await get_league_placeholder(db_path, placeholder_id)
        await add_placeholder_alias(db_path, p, display_name)
    if mapped_golfplus_handle is not None:
        await _execute(
            db_path,
            "UPDATE league_placeholders SET mapped_golfplus_handle = ?,"
            " updated_at = ? WHERE id = ?",
            (mapped_golfplus_handle.strip() or None, utcnow_iso(),
             placeholder_id))
    if inactive is not None:
        await _execute(
            db_path,
            "UPDATE league_placeholders SET status = ?, updated_at = ?"
            " WHERE id = ? AND status != 'claimed'",
            ("inactive" if inactive else "active", utcnow_iso(), placeholder_id))
    p = await get_league_placeholder(db_path, placeholder_id)
    if p["status"] == "active" and mapped_golfplus_handle:
        await auto_claim_league_placeholder(db_path, placeholder_id)
        p = await get_league_placeholder(db_path, placeholder_id)
    return p


async def reject_placeholder_match(db_path, placeholder_id, discord_id,
                                   rejected_by=None) -> None:
    await _execute(
        db_path,
        "INSERT OR IGNORE INTO placeholder_match_rejections"
        " (placeholder_id, discord_id, rejected_by, rejected_at)"
        " VALUES (?,?,?,?)",
        (placeholder_id, discord_id, rejected_by, utcnow_iso()))


async def get_squabbit_source(db_path, tournament_id) -> dict | None:
    row = await _fetchone(
        db_path, "SELECT * FROM squabbit_sources WHERE tournament_id = ?",
        (tournament_id,))
    if row:
        try:
            row["unmatched"] = json.loads(row.get("unmatched_json") or "[]")
        except ValueError:
            row["unmatched"] = []
    return row


async def list_squabbit_sources(db_path, enabled_only=True) -> list[dict]:
    rows = await _fetchall(
        db_path,
        "SELECT s.* FROM squabbit_sources s"
        " JOIN tournaments t ON t.id = s.tournament_id"
        + (" WHERE s.enabled = 1 AND t.status != 'completed'"
           if enabled_only else "")
        + " ORDER BY s.tournament_id")
    for r in rows:
        try:
            r["unmatched"] = json.loads(r.get("unmatched_json") or "[]")
        except ValueError:
            r["unmatched"] = []
    return rows


async def set_squabbit_source(db_path, tournament_id, url, enabled=True):
    await _execute(
        db_path,
        "INSERT INTO squabbit_sources (tournament_id, url, enabled, updated_at)"
        " VALUES (?,?,?,?) ON CONFLICT(tournament_id) DO UPDATE SET"
        " url = excluded.url, enabled = excluded.enabled,"
        " updated_at = excluded.updated_at",
        (tournament_id, url.strip(), 1 if enabled else 0, utcnow_iso()))
    return await get_squabbit_source(db_path, tournament_id)


async def remove_squabbit_source(db_path, tournament_id) -> bool:
    _, n = await _execute(
        db_path, "DELETE FROM squabbit_sources WHERE tournament_id = ?",
        (tournament_id,))
    return n > 0


async def record_squabbit_attempt(db_path, tournament_id, *, error=None,
                                  unmatched=None) -> None:
    now = utcnow_iso()
    if error:
        await _execute(
            db_path,
            "UPDATE squabbit_sources SET last_attempt_at = ?, last_error = ?,"
            " updated_at = ? WHERE tournament_id = ?",
            (now, str(error)[:500], now, tournament_id))
    else:
        await _execute(
            db_path,
            "UPDATE squabbit_sources SET last_attempt_at = ?,"
            " last_success_at = ?, last_error = NULL, unmatched_json = ?,"
            " updated_at = ? WHERE tournament_id = ?",
            (now, now, json.dumps(unmatched or []), now, tournament_id))


async def squabbit_net_official(db_path, tournament) -> bool:
    """True when Squabbit's handicap-adjusted scores are the official
    scores for a tournament (Cayden, 2026-12-11).

    Squabbit applies GGAccessible handicaps itself, while an app card
    is straight strokes, so the two are never comparable: in such an
    event only imported net scores rank or earn points/purse, and an
    app card neither suppresses nor overrides them. Alpenglow will
    apply its own handicaps later; for now Squabbit is the handicapper.

    The mode holds while a Squabbit source is attached (paused or
    not — pausing only stops polling) and, after the link is removed,
    while any imported net score remains: "Remove link" stops the
    sync, it does not delete scores, and silently mixing the leftover
    net scores with gross cards would corrupt the board. An Accessible
    event with no source and no imported scores (never synced, or
    every score cleared by an admin) behaves exactly as before.
    """
    if not tournament or tournament.get("league") != "ggaccessible":
        return False
    if await tournament_scoring_mode(db_path, tournament["id"]) \
            == "alpenglow_handicap":
        # Our own handicap mode (2026-12-13): app gross cards become
        # official net scores; Squabbit's differently-formula'd net
        # imports stay stored but never rank.
        return False
    if await get_squabbit_source(db_path, tournament["id"]) is not None:
        return True
    row = await _fetchone(
        db_path,
        "SELECT 1 FROM imported_scores WHERE tournament_id = ?"
        " AND to_par IS NOT NULL AND suppressed = 0 LIMIT 1",
        (tournament["id"],))
    return row is not None


async def list_imported_scores(db_path, tournament_id) -> list[dict]:
    return await _fetchall(
        db_path,
        "SELECT * FROM imported_scores WHERE tournament_id = ?"
        " ORDER BY round_number, kind, source_name COLLATE NOCASE",
        (tournament_id,))


async def upsert_imported_score(db_path, tournament_id, round_number,
                                slot_key, kind, source_name, to_par, *,
                                placeholder_id=None, player_discord_id=None,
                                team_id=None) -> str:
    """Store one Squabbit final score without defeating corrections.

    A dash/disappearance never erases a known score. Locked admin rows
    and slots an app card has taken over are never overwritten — except
    that app-card suppression means nothing where Squabbit's net score
    is official (GGAccessible), so a row suppressed before that ruling
    is un-suppressed here, its locked value, if any, still kept. The
    check and write share one immediate transaction: the bot's startup
    poll and an API refresh can reach the same new slot at once, and a
    check-then-insert across connections would crash one of them on
    the UNIQUE slot constraint.
    """
    net_official = await squabbit_net_official(
        db_path, await get_tournament(db_path, tournament_id))
    async with _connect(db_path) as con:
        await con.execute("BEGIN IMMEDIATE")
        try:
            existing = await _con_fetchone(
                con,
                "SELECT * FROM imported_scores WHERE tournament_id = ?"
                " AND round_number = ? AND slot_key = ?",
                (tournament_id, round_number, slot_key))
            if existing and existing["suppressed"] and net_official:
                await con.execute(
                    "UPDATE imported_scores SET suppressed = 0 WHERE id = ?",
                    (existing["id"],))
                existing["suppressed"] = 0
            if existing and (existing["locked"] or existing["suppressed"]):
                result = "kept"
            elif to_par is None:
                if existing and existing["to_par"] is not None:
                    await con.execute(
                        "UPDATE imported_scores SET missing = 1 WHERE id = ?",
                        (existing["id"],))
                    result = "missing"
                else:
                    result = "unposted"
            elif existing:
                changed = existing["to_par"] != to_par or existing["missing"]
                await con.execute(
                    "UPDATE imported_scores SET kind = ?, placeholder_id = ?,"
                    " player_discord_id = ?, team_id = ?, source_name = ?,"
                    " to_par = ?, missing = 0, updated_at = ? WHERE id = ?",
                    (kind, placeholder_id, player_discord_id, team_id,
                     source_name, to_par, utcnow_iso(), existing["id"]))
                result = "updated" if changed else "unchanged"
            else:
                await con.execute(
                    "INSERT INTO imported_scores"
                    " (tournament_id, round_number, slot_key, kind,"
                    " placeholder_id, player_discord_id, team_id,"
                    " source_name, to_par, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (tournament_id, round_number, slot_key, kind,
                     placeholder_id, player_discord_id, team_id, source_name,
                     to_par, utcnow_iso()))
                result = "created"
            await con.commit()
        except Exception:
            await con.rollback()
            raise
    return result


async def admin_update_imported_score(db_path, score_id, *, to_par=None,
                                      locked=None, clear=False) -> dict | None:
    row = await _fetchone(db_path, "SELECT * FROM imported_scores WHERE id = ?",
                          (score_id,))
    if row is None:
        return None
    value = None if clear else (row["to_par"] if to_par is None else to_par)
    lock = True if clear else (bool(row["locked"]) if locked is None else locked)
    # Where Squabbit's net is official an app card never owned the
    # slot, so a correction (or a clear, which must not fall back to
    # the gross card) also lifts any legacy suppression.
    net_official = await squabbit_net_official(
        db_path, await get_tournament(db_path, row["tournament_id"]))
    await _execute(
        db_path,
        "UPDATE imported_scores SET to_par = ?, locked = ?,"
        " suppressed = ?, admin_override = 1, missing = 0,"
        " updated_at = ? WHERE id = ?",
        (value, 1 if lock else 0,
         0 if net_official else row["suppressed"], utcnow_iso(), score_id))
    return await _fetchone(db_path, "SELECT * FROM imported_scores WHERE id = ?",
                           (score_id,))


async def suppress_imported_score_for_card(db_path, tournament_id,
                                           round_number, player_id,
                                           team_id) -> None:
    """An app-submitted card wins its slot permanently.

    Not where Squabbit's handicap-adjusted score is official
    (GGAccessible, Cayden 2026-12-11): the card is straight strokes,
    so it is stored but never displaces the net score.
    """
    if tournament_id is None:
        return
    if await squabbit_net_official(
            db_path, await get_tournament(db_path, tournament_id)):
        return
    if player_id is not None:
        await _execute(
            db_path,
            "UPDATE imported_scores SET suppressed = 1"
            " WHERE tournament_id = ? AND round_number = ?"
            " AND player_discord_id = ? AND kind IN ('solo','team_player')",
            (tournament_id, round_number, player_id))
    elif team_id is not None:
        await _execute(
            db_path,
            "UPDATE imported_scores SET suppressed = 1"
            " WHERE tournament_id = ? AND round_number = ?"
            " AND team_id = ? AND kind = 'team'",
            (tournament_id, round_number, team_id))


async def record_final_standings_points(db_path, season_id, tournament_id,
                                        rows: list[dict]) -> int:
    count = 0
    for r in rows:
        if r.get("player_discord_id"):
            count += await record_season_points(
                db_path, season_id, tournament_id,
                [(r["player_discord_id"], r["position"], r["points"])])
        elif r.get("placeholder_id"):
            _, n = await _execute(
                db_path,
                "INSERT OR IGNORE INTO placeholder_season_points"
                " (season_id, tournament_id, placeholder_id, position, points)"
                " VALUES (?,?,?,?,?)",
                (season_id, tournament_id, r["placeholder_id"],
                 r["position"], r["points"]))
            count += n
    return count


# ---------------------------------------------------------------------------
# Alpenglow course-adjusted handicaps (Cayden, 2026-12-13)

SCORING_MODES = ("standard", "alpenglow_handicap")
_ADJUSTED_PARS_CACHE = None


def seeded_adjusted_pars() -> dict:
    """Adjusted pars shipped in code (src/adjusted_pars.json).

    {course: {"tee|pin|wind|green": all-18 adjusted par}} with app
    codes (red/white/black pins, severe = the site's High wind).
    Imported from vrgolfstats.com by tools/import_adjusted_pars.py;
    production gets the data with the deploy, no shell step. A
    missing/unreadable file yields {} -- handicap mode then fails
    safe per round instead of inventing a number.
    """
    global _ADJUSTED_PARS_CACHE
    if _ADJUSTED_PARS_CACHE is None:
        try:
            path = os.path.join(os.path.dirname(__file__),
                                "adjusted_pars.json")
            with open(path, encoding="utf-8") as f:
                _ADJUSTED_PARS_CACHE = json.load(f).get("courses", {})
        except (OSError, ValueError, AttributeError):
            _ADJUSTED_PARS_CACHE = {}
    return _ADJUSTED_PARS_CACHE


async def tournament_scoring_mode(db_path, tournament_id) -> str:
    row = await _fetchone(
        db_path,
        "SELECT mode FROM tournament_scoring_modes WHERE tournament_id = ?",
        (tournament_id,))
    return row["mode"] if row else "standard"


async def set_tournament_scoring_mode(db_path, tournament_id, mode) -> str:
    if mode not in SCORING_MODES:
        raise ValueError(f"Unknown scoring mode '{mode}'")
    await _execute(
        db_path,
        "INSERT INTO tournament_scoring_modes (tournament_id, mode, updated_at)"
        " VALUES (?,?,?) ON CONFLICT(tournament_id) DO UPDATE SET"
        " mode = excluded.mode, updated_at = excluded.updated_at",
        (tournament_id, mode, utcnow_iso()))
    return mode


async def get_adjusted_par(db_path, course, tee, pin, wind, green):
    """(adjusted_par or None, is_admin_override) for one exact setup."""
    row = await _fetchone(
        db_path,
        "SELECT adjusted_par FROM adjusted_par_overrides WHERE course = ?"
        " AND tee_position = ? AND pin_position = ? AND wind_strength = ?"
        " AND green_speed = ?",
        (course, tee, pin, wind, green))
    if row is not None:
        return float(row["adjusted_par"]), True
    value = seeded_adjusted_pars().get(course, {}).get(
        f"{tee}|{pin}|{wind}|{green}")
    return (float(value) if value is not None else None), False


async def set_adjusted_par_override(db_path, course, tee, pin, wind,
                                    green, adjusted_par) -> None:
    await _execute(
        db_path,
        "INSERT INTO adjusted_par_overrides (course, tee_position,"
        " pin_position, wind_strength, green_speed, adjusted_par, updated_at)"
        " VALUES (?,?,?,?,?,?,?) ON CONFLICT(course, tee_position,"
        " pin_position, wind_strength, green_speed) DO UPDATE SET"
        " adjusted_par = excluded.adjusted_par,"
        " updated_at = excluded.updated_at",
        (course, tee, pin, wind, green, float(adjusted_par), utcnow_iso()))


async def clear_adjusted_par_override(db_path, course, tee, pin, wind,
                                      green) -> None:
    await _execute(
        db_path,
        "DELETE FROM adjusted_par_overrides WHERE course = ?"
        " AND tee_position = ? AND pin_position = ? AND wind_strength = ?"
        " AND green_speed = ?",
        (course, tee, pin, wind, green))


async def list_tournament_handicaps(db_path, tournament_id) -> dict:
    """{player_discord_id: row} of handicaps locked for a tournament."""
    rows = await _fetchall(
        db_path,
        "SELECT * FROM tournament_handicaps WHERE tournament_id = ?",
        (tournament_id,))
    return {r["player_discord_id"]: r for r in rows}


async def set_tournament_handicap(db_path, tournament_id, player_id,
                                  handicap, source) -> None:
    now = utcnow_iso()
    await _execute(
        db_path,
        "INSERT INTO tournament_handicaps (tournament_id,"
        " player_discord_id, handicap, source, locked_at, updated_at)"
        " VALUES (?,?,?,?,?,?) ON CONFLICT(tournament_id, player_discord_id)"
        " DO UPDATE SET handicap = excluded.handicap,"
        " source = excluded.source, updated_at = excluded.updated_at",
        (tournament_id, str(player_id), float(handicap), source, now, now))


async def lock_tournament_handicap(db_path, tournament_id, player_id,
                                   handicap, source) -> bool:
    """Lock only when absent (idempotent); True when this call locked it."""
    _, n = await _execute(
        db_path,
        "INSERT OR IGNORE INTO tournament_handicaps (tournament_id,"
        " player_discord_id, handicap, source, locked_at, updated_at)"
        " VALUES (?,?,?,?,?,?)",
        (tournament_id, str(player_id), float(handicap), source,
         utcnow_iso(), utcnow_iso()))
    return bool(n)


async def list_handicap_mode_tournaments(db_path) -> list[dict]:
    return await _fetchall(
        db_path,
        "SELECT t.* FROM tournaments t JOIN tournament_scoring_modes m"
        " ON m.tournament_id = t.id WHERE m.mode = 'alpenglow_handicap'"
        " AND t.league = 'ggaccessible' AND t.status != 'completed'")


# ---------------------------------------------------------------------------
# League handicap shadow trial (Cayden, 2026-12-16)
#
# Squabbit stays official. A season opts in once; each real player is
# seeded once (the API does the Golf+ pull, this layer only stores),
# and the current handicap is derived on read from the seed plus
# verified app rounds in that league's season. Placeholders have no
# Discord identity and no Golf+ number, so they never get one.
# Adjusted pars are read live, not snapshotted per round: an admin
# correction to a setup is meant to recalculate, and the tournament
# lock (not the adjusted par) is what keeps a started event's
# handicaps still.

async def season_handicap_trial(db_path, season_id) -> dict | None:
    return await _fetchone(
        db_path,
        "SELECT * FROM season_handicap_trials WHERE season_id = ?",
        (season_id,))


async def activate_season_handicap_trial(db_path, season_id,
                                         counts_from=None) -> dict:
    """Opt a GGAccessible season in, once. Idempotent: an existing
    trial keeps its original counts_from, so re-running the
    activation can never move the boundary. ``counts_from`` is a
    Pacific date (default today Pacific); tournaments ending
    before it never feed the handicap."""
    season = await get_season(db_path, season_id)
    if season is None or season["league"] != "ggaccessible":
        raise ValueError("League handicaps are for GGAccessible seasons.")
    await _execute(
        db_path,
        "INSERT OR IGNORE INTO season_handicap_trials"
        " (season_id, counts_from, activated_at) VALUES (?,?,?)",
        (season_id,
         str(counts_from or scoring_logic.pacific_today())[:10],
         utcnow_iso()))
    return await season_handicap_trial(db_path, season_id)


async def tournament_handicap_trial(db_path, tournament) -> dict | None:
    """{season, counts_from, ...} when this GGAccessible stroke
    tournament plays in a trial season and ends on/after the
    boundary, else None. Dateless events are outside the trial:
    there is no honest way to say whether they had already ended."""
    t = tournament or {}
    if (t.get("league") != "ggaccessible" or t.get("format") != "stroke"
            or t.get("holes") != 18 or not t.get("end_date")):
        return None
    for season in await get_seasons_for_tournament(
            db_path, t["id"], status=None):
        if season["league"] != "ggaccessible":
            continue
        trial = await season_handicap_trial(db_path, season["id"])
        if trial and str(t["end_date"])[:10] >= trial["counts_from"]:
            return {**trial, "season": season}
    return None


async def get_season_handicap_seed(db_path, season_id, player_id):
    return await _fetchone(
        db_path,
        "SELECT * FROM season_handicap_seeds WHERE season_id = ?"
        " AND player_discord_id = ?",
        (season_id, str(player_id)))


async def list_season_handicap_seeds(db_path, season_id) -> dict:
    rows = await _fetchall(
        db_path,
        "SELECT * FROM season_handicap_seeds WHERE season_id = ?",
        (season_id,))
    return {r["player_discord_id"]: r for r in rows}


async def seed_season_handicap(db_path, season_id, player_id, handicap,
                               source) -> dict:
    """Seed only when absent (pulled once, never re-pulled)."""
    now = utcnow_iso()
    await _execute(
        db_path,
        "INSERT OR IGNORE INTO season_handicap_seeds (season_id,"
        " player_discord_id, seed_handicap, source, seeded_at, updated_at)"
        " VALUES (?,?,?,?,?,?)",
        (season_id, str(player_id), float(handicap), source, now, now))
    return await get_season_handicap_seed(db_path, season_id, player_id)


async def set_season_handicap_seed(db_path, season_id, player_id,
                                   handicap, source="admin") -> dict:
    """Admin correction of the starting number. Future locks derive
    from it; an event already locked keeps its lock until an admin
    edits that lock itself."""
    now = utcnow_iso()
    await _execute(
        db_path,
        "INSERT INTO season_handicap_seeds (season_id, player_discord_id,"
        " seed_handicap, source, seeded_at, updated_at) VALUES (?,?,?,?,?,?)"
        " ON CONFLICT(season_id, player_discord_id) DO UPDATE SET"
        " seed_handicap = excluded.seed_handicap,"
        " source = excluded.source, updated_at = excluded.updated_at",
        (season_id, str(player_id), float(handicap), source, now, now))
    return await get_season_handicap_seed(db_path, season_id, player_id)


def _handicap_pars(text):
    try:
        pars = [int(x) for x in (text or "").split(",")]
    except ValueError:
        return None
    return pars if len(pars) == 18 else None


async def league_handicap_differentials(db_path, season_id, player_id,
                                        today=None) -> list[dict]:
    """Eligible rounds for one player, oldest event first.

    GGAccessible stroke, 18 holes, this season, ending on/after the
    trial boundary, and the tournament has ENDED (completed, or its
    end date fully passed Pacific) -- so the handicap updates after
    a tournament, never between its rounds. Verified app cards
    only: Squabbit gives one net number and no gross, and a gross is
    never estimated back out of a net. Every verified round counts,
    including the single round of an event the player DNF'd, so
    abandoning a bad event protects nothing. A round with no
    adjusted par is skipped, never invented.
    """
    trial = await season_handicap_trial(db_path, season_id)
    if trial is None:
        return []
    out = []
    tournaments = await get_season_tournaments(db_path, season_id)
    tournaments.sort(key=lambda t: (str(t.get("end_date") or ""),
                                    t["id"]))
    for t in tournaments:
        if (t["league"] != "ggaccessible" or t["format"] != "stroke"
                or t["holes"] != 18 or not t.get("end_date")
                or str(t["end_date"])[:10] < trial["counts_from"]
                or not tournament_is_historical(t, today=today)):
            continue
        cards = {}
        for c in await get_scorecards(db_path, t["id"]):
            if (c.get("player_discord_id") == str(player_id)
                    and c.get("team_id") is None
                    and c["status"] == "verified"
                    and not c.get("awaiting_witness")):
                # Submitted order: a later card for the round wins,
                # which is how a corrected score flows through.
                cards[c.get("round_number") or 1] = c
        if not cards:
            continue
        for r in await list_rounds(db_path, t["id"]):
            c = cards.get(r["round_number"])
            pars = _handicap_pars(r.get("pars") or t.get("pars"))
            if c is None or pars is None:
                continue
            try:
                holes = json.loads(c["holes_json"])
            except (ValueError, TypeError):
                continue
            if (not isinstance(holes, list) or len(holes) != 18
                    or any(not isinstance(s, int) or isinstance(s, bool)
                           for s in holes)):
                continue
            adj, _ = await get_adjusted_par(
                db_path, r.get("course") or t["course"],
                r["tee_position"], r["pin_position"], r["wind_strength"],
                t["green_speed"])
            if adj is None:
                continue
            out.append({
                "tournament_id": t["id"],
                "round_number": r["round_number"],
                "differential": scoring_logic.handicap_differential(
                    holes, pars, adj),
            })
    return out


async def current_league_handicap(db_path, season_id, player_id,
                                  today=None) -> dict | None:
    """{handicap, seed, seed_source, rounds} derived on read, or
    None when the player has no seed yet."""
    seed = await get_season_handicap_seed(db_path, season_id, player_id)
    if seed is None:
        return None
    diffs = await league_handicap_differentials(
        db_path, season_id, player_id, today=today)
    return {
        "handicap": scoring_logic.league_handicap(
            seed["seed_handicap"], [d["differential"] for d in diffs]),
        "seed": seed["seed_handicap"],
        "seed_source": seed["source"],
        "rounds": len(diffs),
    }
