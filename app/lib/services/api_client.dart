import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;
import 'package:http_parser/http_parser.dart';

import '../models/models.dart';
import '../models/teams_boards.dart';
import 'auth.dart';

/// Error thrown for non-2xx API responses. [code] is the backend's
/// machine-readable error code (e.g. "timezone_required"), when present.
class ApiException implements Exception {
  final String message;
  final String? code;
  final int statusCode;

  ApiException(this.message, {this.code, required this.statusCode});

  @override
  String toString() => message;
}

/// Thrown when a player's shot stats are private to everyone but them.
/// Maps the backend's 403 {"code": "stats_private"}.
class StatsPrivateException implements Exception {
  final String playerKey;

  StatsPrivateException(this.playerKey);

  @override
  String toString() => 'Stats are private';
}

/// Friendly message mapping for known backend error codes.
String friendlyApiMessage(ApiException e) {
  switch (e.code) {
    case 'timezone_required':
      return 'Set your timezone in Profile first.';
    case 'registration_closed':
      return 'Registration is closed for this tournament.';
    case 'request_pending':
      return 'You already have a pending join request.';
    case 'tee_time_not_passed':
      return 'Scores can only be entered after the tee time.';
    case 'already_registered':
      return 'You are already registered.';
    case 'already_on_team':
      return "You're already on a team for this event.";
    case 'already_waitlisted':
      return "You're already on the Join Teams waitlist.";
    case 'teams_admin_only':
      return 'Teams for this event are set by an admin — join the '
          'waitlist from the Teams tab.';
    case 'not_in_tee_time':
      return "You're not in this tee time — join it first, then enter scores.";
    case 'player_not_in_tee_time':
      return "That player isn't in this tee time.";
    case 'scorecard_locked':
      return 'That scorecard is already submitted — only crew (admins, mods, tournament directors) can change it.';
    case 'round_not_started':
      return 'That round hasn\'t started yet — wait for its window to open.';
    case 'round_ended':
      return 'That round has closed — scores are locked. Ask a crew member if a card still needs to go in.';
    case 'round_conflict':
      return 'You\'re already in another tee time for that round — leave it first to join this one.';
    case 'round_already_submitted':
      return 'A card for that round was already submitted — one scorecard per round per player.';
    case 'previous_round_incomplete':
      // The server names the blocking round; surface it as-is.
      return e.message;
    case 'active_season_exists':
      return 'A season is already active — end it before starting a new one.';
    case 'not_guild_member':
      return 'You need to be a member of the Alpenglow Discord server to get a card.';
    case 'golfplus_user_not_found':
      return 'No Golf+ player has that exact username — check the spelling.';
    case 'portrait_locked':
      // The server composes the dated lock message;
      // surface it as-is.
      return e.message;
    case 'insufficient_credits':
      // The server composes the cost/balance message;
      // surface it as-is.
      return e.message;
    case 'golfplus_username_taken':
      return 'That Golf+ username is already linked to another Discord account.';
    case 'guild_check_unavailable':
      return 'Couldn\'t check Discord membership — try again shortly.';
    default:
      return e.message;
  }
}

/// Thin HTTP wrapper for the Alpenglow VGC backend.
///
/// Every request sends `Authorization: Bearer <token>` — either the Discord
/// OAuth access token or a JWT from the local email login.
/// [baseUrl] defaults to http://localhost:8420 and is configurable.
class ApiClient {
  final String baseUrl;
  final String token;

  ApiClient({required this.baseUrl, required this.token});

  /// Session-renewal hooks, wired once in main(). Statics so the many
  /// ApiClient construction sites (each snapshotting the token when a
  /// screen builds) need no changes: requests prefer the LIVE token over
  /// the snapshot, and a definitive 401 (the backend answers 401 only
  /// when the token is truly dead — a couldn't-verify failure is a 503)
  /// triggers one silent renewal and a retry with the fresh token. If
  /// renewal is impossible, [onSessionExpired] fires and the app shows
  /// the login overlay; screens and in-progress score entries are never
  /// torn down from here.
  static String? Function()? liveToken;
  static Future<RefreshOutcome> Function()? sessionRefresher;
  static void Function()? onSessionExpired;

  Uri _uri(String path, [Map<String, String>? query]) {
    final base = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    return Uri.parse('$base$path').replace(queryParameters: query);
  }

  Map<String, String> _headersFor(String tok) => {
        'Authorization': 'Bearer $tok',
        'Content-Type': 'application/json',
        'Accept': 'application/json',
      };

  /// Runs one request and returns the raw response; on a definitive
  /// 401, renews the session once and retries with the fresh token
  /// before returning. [_send] decodes the response; byte endpoints
  /// (portraits) use this directly so image bytes are never run
  /// through the JSON decoder.
  Future<http.Response> _sendRaw(
      Future<http.Response> Function(String tok) make) async {
    var tok = token;
    final live = liveToken?.call();
    if (live != null && live.isNotEmpty) tok = live;
    var res = await make(tok);
    if (res.statusCode == 401 && tok.isNotEmpty) {
      final refresher = sessionRefresher;
      if (refresher != null) {
        final outcome = await refresher();
        if (outcome == RefreshOutcome.refreshed) {
          res = await make(liveToken?.call() ?? tok);
          if (res.statusCode == 401) onSessionExpired?.call();
        } else if (outcome == RefreshOutcome.rejected ||
            outcome == RefreshOutcome.notApplicable) {
          onSessionExpired?.call();
        }
        // unavailable: renewal couldn't run (Discord/server hiccup) —
        // the session is left alone and this request's error surfaces.
      }
    }
    return res;
  }

  /// Runs one request; on a definitive 401, renews the session once and
  /// retries with the fresh token before decoding the response.
  Future<dynamic> _send(
      Future<http.Response> Function(String tok) make) async {
    return _decode(await _sendRaw(make));
  }

  dynamic _decode(http.Response res) {
    dynamic body;
    if (res.body.isNotEmpty) {
      try {
        body = jsonDecode(res.body);
      } catch (_) {
        body = res.body;
      }
    }
    if (res.statusCode >= 200 && res.statusCode < 300) return body;
    String message = 'Request failed (${res.statusCode})';
    String? code;
    if (body is Map<String, dynamic>) {
      code = body['code']?.toString() ?? body['error_code']?.toString();
      final detail = body['detail'] ?? body['message'] ?? body['error'];
      if (detail != null) message = detail.toString();
      if (code != null && message.startsWith('Request failed')) {
        message = 'Request failed: $code';
      }
    }
    throw ApiException(message, code: code, statusCode: res.statusCode);
  }

  Future<dynamic> _get(String path, [Map<String, String>? query]) =>
      _send((tok) => http.get(_uri(path, query), headers: _headersFor(tok)));

  Future<dynamic> _post(String path, [Map<String, dynamic>? json]) =>
      _send((tok) => http.post(_uri(path),
          headers: _headersFor(tok),
          body: json == null ? null : jsonEncode(json)));

  Future<dynamic> _put(String path, Map<String, dynamic> json) =>
      _send((tok) => http.put(_uri(path),
          headers: _headersFor(tok), body: jsonEncode(json)));

  Future<dynamic> _patch(String path, Map<String, dynamic> json) =>
      _send((tok) => http.patch(_uri(path),
          headers: _headersFor(tok), body: jsonEncode(json)));

  Future<dynamic> _delete(String path, [Map<String, String>? query]) =>
      _send((tok) =>
          http.delete(_uri(path, query), headers: _headersFor(tok)));

  // --- Tournaments ---------------------------------------------------------

  Future<List<Tournament>> getTournaments({String? league}) async {
    final body = await _get(
        league == null ? '/api/tournaments' : '/api/tournaments?league=$league');
    final list = body is List ? body : (body['tournaments'] as List? ?? []);
    return list
        .map((e) => Tournament.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<Tournament> createTournament({
    required String name,
    required String format,
    required String league,
    required int holes,
    required String course,
    required String startDate,
    required String endDate,
    String teePosition = 'middle',
    String pinPosition = 'white',
    String windStrength = 'moderate',
    String greenSpeed = 'pro',
    String? description,
    List<Map<String, String>>? rounds,
    int? seasonId,
    // Team-scoring choice for GGA Teams events ('cumulative'); the
    // per-round formats ride in the rounds payload (each round map may
    // carry a 'format' key for Mixed tournaments).
    String? teamScoring,
    // Purse in credits (Cayden 2026-12-09): split by finishing position
    // at completion. Null = no purse.
    int? purse,
  }) async {
    final payload = <String, dynamic>{
      'name': name,
      'format': format,
      'league': league,
      'holes': holes,
      'course': course,
      'start_date': startDate,
      'end_date': endDate,
      'tee_position': teePosition,
      'pin_position': pinPosition,
      'wind_strength': windStrength,
      'green_speed': greenSpeed,
      if (description != null && description.isNotEmpty)
        'description': description,
      if (seasonId != null) 'season_id': seasonId,
      if (teamScoring != null) 'team_scoring': teamScoring,
      if (purse != null) 'purse': purse,
    };
    if (rounds != null) payload['rounds'] = rounds;
    final body = await _post('/api/tournaments', payload);
    return Tournament.fromJson(body as Map<String, dynamic>);
  }

  Future<List<GolfCourse>> getCourses() async {
    final body = await _get('/api/courses');
    final list = body as List? ?? [];
    return list
        .map((e) => GolfCourse.fromJson(e as Map<String, dynamic>))
        .toList();
  }


  /// Edit tournament details (crew). Only include keys that changed.
  Future<Tournament> editTournament(
      String tournamentId, Map<String, dynamic> fields) async {
    final body =
        await _patch('/api/tournaments/$tournamentId', fields) as Map<String, dynamic>;
    return Tournament.fromJson(body);
  }

  /// Finalize a tournament: posts final standings + awards season points (crew).
  Future<void> completeTournament(String tournamentId) async {
    await _post('/api/tournaments/$tournamentId/complete');
  }

  // --- Wallet (Cayden 2026-12-09): in-app credits -------------------------
  // The wallet belongs to the logged-in player: current balance +
  // recent ledger entries, and per-tournament earnings.

  Future<Map<String, dynamic>> getWallet() async {
    final body = await _get('/api/wallet/me');
    return (body as Map<String, dynamic>? ?? {});
  }

  Future<List<Map<String, dynamic>>> getWalletEarnings() async {
    final body = await _get('/api/wallet/me/earnings');
    final list = body is Map
        ? (body['earnings'] as List? ?? [])
        : (body as List? ?? []);
    return list
        .map((e) => (e as Map<String, dynamic>? ?? {}))
        .toList(growable: false);
  }

  /// Close a tournament immediately, no standings or points (crew).
  Future<void> endTournament(String tournamentId) async {
    await _post('/api/tournaments/$tournamentId/end');
  }

  /// Permanently delete a tournament and everything under it (admins only).
  Future<void> deleteTournament(String tournamentId) async {
    await _delete('/api/tournaments/$tournamentId');
  }

  Future<List<TeeTime>> getTeeTimes(String tournamentId) async {
    final body = await _get('/api/tournaments/$tournamentId/tee-times');
    final list = body is List ? body : (body['tee_times'] as List? ?? []);
    return list.map((e) => TeeTime.fromJson(e as Map<String, dynamic>)).toList();
  }

  Future<TeeTime> createTeeTime(String tournamentId,
      {required String label,
      required String date,
      required String time,
      required int maxPlayers,
      int roundNumber = 1,
      int? teamId}) async {
    final payload = <String, dynamic>{
      'label': label,
      'date': date,
      'time': time,
      'max_players': maxPlayers,
      'round_number': roundNumber,
    };
    if (teamId != null) payload['team_id'] = teamId;
    final body =
        await _post('/api/tournaments/$tournamentId/tee-times', payload);
    final m = (body is Map && body['tee_time'] is Map)
        ? body['tee_time'] as Map<String, dynamic>
        : (body as Map<String, dynamic>);
    return TeeTime.fromJson(m);
  }

  /// Join a tournament tee time. For alt-shot, pass the team being repped.
  Future<Map<String, dynamic>> joinTeeTime(String teeTimeId,
      {int? teamId}) async {
    final payload = <String, dynamic>{};
    if (teamId != null) payload['team_id'] = teamId;
    final body = await _post('/api/tee-times/$teeTimeId/join', payload);
    return (body as Map<String, dynamic>?) ?? {};
  }

  // --- Tournament teams (alt-shot / best ball / scramble) -------------------

  Future<List<Map<String, dynamic>>> getTeams(String tournamentId) async {
    final body = await _get('/api/tournaments/$tournamentId/teams');
    final list = (body as Map<String, dynamic>)['teams'] as List?;
    return (list ?? []).whereType<Map<String, dynamic>>().toList();
  }

  /// Form a 2-player team. Exactly one of partnerDiscordId (registered
  /// player) or partnerName (typed name) is required. playerDiscordId is
  /// Player 1 (admins forming a team for two other players); Player 1
  /// becomes the team's creator and its only tee-sheet rep.
  Future<Map<String, dynamic>> createTeam(String tournamentId,
      {String? partnerDiscordId,
      String? partnerName,
      String? playerDiscordId}) async {
    final payload = <String, dynamic>{};
    if (partnerDiscordId != null) {
      payload['partner_discord_id'] = partnerDiscordId;
    }
    if (partnerName != null) payload['partner_name'] = partnerName;
    if (playerDiscordId != null) {
      payload['player_discord_id'] = playerDiscordId;
    }
    final body =
        await _post('/api/tournaments/$tournamentId/teams', payload);
    return (body as Map<String, dynamic>?) ?? {};
  }

  Future<void> deleteTeam(String tournamentId, int teamId) async {
    await _delete('/api/tournaments/$tournamentId/teams/$teamId');
  }

  /// Add a registered player to a team (GGA Teams squads need a 3rd
  /// member — team creation only picks one partner). The team creator
  /// or an admin may add; the server enforces the per-format cap.
  Future<Map<String, dynamic>> addTeamMember(
      String tournamentId, int teamId, String playerDiscordId) async {
    final body = await _post(
        '/api/tournaments/$tournamentId/teams/$teamId/members',
        {'player_discord_id': playerDiscordId});
    return (body as Map<String, dynamic>?) ?? {};
  }

  // --- GGA Teams: placeholders + waitlist (Cayden 2026-12-10) -----------
  // GGA Teams squads are admin-managed. Placeholders are Golf+ names
  // (not real players): a member row with a null discord_id and
  // is_placeholder true. The waitlist is where unteamed players wait
  // for an admin to place them.

  /// Add a player by Golf+ name (real member if already in the app,
  /// otherwise a placeholder) to a team (admin only). Returns the
  /// updated team JSON.
  Future<Map<String, dynamic>> addTeamPlaceholder(
      String tournamentId, int teamId, String placeholderName) async {
    final body = await _post(
        '/api/tournaments/$tournamentId/teams/$teamId/placeholders',
        {'placeholder_name': placeholderName});
    return (body as Map<String, dynamic>?) ?? {};
  }

  /// Remove a placeholder from a team (admin only). Returns
  /// the updated team JSON.
  Future<Map<String, dynamic>> removeTeamPlaceholder(
      String tournamentId, int teamId, String placeholderName) async {
    final body = await _delete(
        '/api/tournaments/$tournamentId/teams/$teamId/placeholders/${Uri.encodeComponent(placeholderName)}');
    return (body as Map<String, dynamic>?) ?? {};
  }

  /// Remove a real member from a team (team creator or admin). Returns
  /// the updated team JSON.
  Future<Map<String, dynamic>> removeTeamMember(
      String tournamentId, int teamId, String discordId) async {
    final body = await _delete(
        '/api/tournaments/$tournamentId/teams/$teamId/members/${Uri.encodeComponent(discordId)}');
    return (body as Map<String, dynamic>?) ?? {};
  }

  /// Admin Manage roster data for a GGA Teams team: season scope,
  /// submitted-card warning, every app player, and move destinations.
  Future<Map<String, dynamic>> getGgaRosterAdmin(
      String tournamentId, int teamId) async {
    final body =
        await _get('/api/tournaments/$tournamentId/teams/$teamId/roster-admin');
    return (body as Map<String, dynamic>?) ?? {};
  }

  /// One admin roster correction across every event in the season.
  Future<Map<String, dynamic>> changeGgaRoster(
      String tournamentId, int teamId, Map<String, dynamic> change) async {
    final body = await _post(
        '/api/tournaments/$tournamentId/teams/$teamId/roster-admin', change);
    return (body as Map<String, dynamic>?) ?? {};
  }

  /// Join the GGA Teams waitlist. 409 already_on_team /
  /// already_waitlisted when the caller is already placed / waiting
  /// (surfaced as ApiException with that code).
  Future<Map<String, dynamic>> joinTeamsWaitlist() async {
    final body = await _post('/api/teams/waitlist');
    return (body as Map<String, dynamic>?) ?? {};
  }

  /// The Join Teams waitlist (admin/crew only).
  Future<List<Map<String, dynamic>>> getTeamsWaitlist() async {
    final body = await _get('/api/teams/waitlist');
    final list = (body as Map<String, dynamic>?)?['entries'] as List? ?? [];
    return list.whereType<Map<String, dynamic>>().toList();
  }

  /// Leave the waitlist (self). Returns {"removed": bool}.
  Future<Map<String, dynamic>> leaveTeamsWaitlist() async {
    final body = await _delete('/api/teams/waitlist/me');
    return (body as Map<String, dynamic>?) ?? {};
  }

  /// Remove one player from the waitlist (admin). Returns
  /// {"removed": bool}.
  Future<Map<String, dynamic>> removeWaitlistEntry(
      String discordId) async {
    final body =
        await _delete('/api/teams/waitlist/${Uri.encodeComponent(discordId)}');
    return (body as Map<String, dynamic>?) ?? {};
  }

  /// Edit a tee time (creator or crew). Only include keys that changed:
  /// label, date (YYYY-MM-DD), time (HH:MM 24h), round_number.
  Future<TeeTime> editTeeTime(
      String teeTimeId, Map<String, dynamic> fields) async {
    final body =
        await _patch('/api/tee-times/$teeTimeId', fields) as Map<String, dynamic>;
    final m = (body['tee_time'] is Map)
        ? body['tee_time'] as Map<String, dynamic>
        : body;
    return TeeTime.fromJson(m);
  }

  /// Delete a tee time (creator or crew). Refused when scores exist.
  Future<void> deleteTeeTime(String teeTimeId) async {
    await _delete('/api/tee-times/$teeTimeId');
  }

  Future<Map<String, dynamic>> startTeeTime(String teeTimeId) async {
    final r = await _post('/api/tee-times/$teeTimeId/start');
    return r as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> getArchiveTournamentTeeTimes() async {
    final r = await _get('/api/admin/archive/tournament-tee-times');
    return r as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> getArchiveCasualTeeTimes() async {
    final r = await _get('/api/admin/archive/casual-tee-times');
    return r as Map<String, dynamic>;
  }

  Future<void> completeCasualTeeTime(String ttId) async {
    await _post('/api/admin/casual-tee-times/$ttId/complete');
  }

  Future<void> verifyScorecard(int cardId) async {
    await _post('/api/admin/scorecards/$cardId/verify');
  }

  Future<Map<String, dynamic>> verifyTeeTime(String teeTimeId) async {
    final r = await _post('/api/admin/tee-times/$teeTimeId/verify');
    return r as Map<String, dynamic>;
  }

  Future<void> leaveTeeTime(String teeTimeId) async {
    await _post('/api/tee-times/$teeTimeId/leave');
  }

  /// Join a solo tournament tee time as its witness (self only — the
  /// creator can never assign a witness; admins use [adminAddWitness]).
  Future<void> joinAsWitness(String teeTimeId) async {
    await _post('/api/tee-times/$teeTimeId/witness');
  }

  Future<void> leaveAsWitness(String teeTimeId) async {
    await _delete('/api/tee-times/$teeTimeId/witness');
  }

  Future<void> adminAddWitness(String teeTimeId, String playerId) async {
    await _post('/api/tee-times/$teeTimeId/witnesses/$playerId');
  }

  Future<void> adminRemoveWitness(String teeTimeId, String playerId) async {
    await _delete('/api/tee-times/$teeTimeId/witnesses/$playerId');
  }

  /// The witness co-submits a solo scorecard that is waiting on them.
  Future<Scorecard> witnessSubmitScorecard(int cardId) async {
    final body = await _post('/api/scorecards/$cardId/witness-submit');
    return Scorecard.fromJson(
        (body as Map<String, dynamic>)['card'] as Map<String, dynamic>);
  }

  Future<void> requestTeeTime(String teeTimeId, {int? teamId}) async {
    final payload = <String, dynamic>{};
    if (teamId != null) payload['team_id'] = teamId;
    await _post('/api/tee-times/$teeTimeId/request', payload);
  }

  Future<List<TeeTimeRequest>> getTeeTimeRequests(String teeTimeId) async {
    final body = await _get('/api/tee-times/$teeTimeId/requests');
    final list = body is List ? body : (body['requests'] as List? ?? []);
    return list
        .map((e) => TeeTimeRequest.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<void> approveRequest(String teeTimeId, String requestId) async {
    await _post('/api/tee-times/$teeTimeId/requests/$requestId/approve');
  }

  Future<void> declineRequest(String teeTimeId, String requestId) async {
    await _post('/api/tee-times/$teeTimeId/requests/$requestId/decline');
  }

  Future<Scorecard?> getScorecard(String teeTimeId,
      {int? roundNumber, String? playerDiscordId, int? teamId}) async {
    final params = <String>[];
    if (roundNumber != null) params.add('round_number=$roundNumber');
    if (playerDiscordId != null) {
      params.add('player_discord_id=$playerDiscordId');
    }
    if (teamId != null) params.add('team_id=$teamId');
    final path = params.isEmpty
        ? '/api/tee-times/$teeTimeId/scorecard'
        : '/api/tee-times/$teeTimeId/scorecard?${params.join('&')}';
    final body = await _get(path);
    if (body is! Map<String, dynamic>) return null;
    final card = body['card'];
    if (card == null) return null;
    return Scorecard.fromJson(card as Map<String, dynamic>);
  }

  Future<Scorecard> submitScorecard(
      String teeTimeId, String? playerDiscordId, List<int?> scores,
      {int roundNumber = 1,
      String? witnessName,
      bool complete = false,
      int? teamId}) async {
    final payload = <String, dynamic>{
      'scores': scores,
      'round_number': roundNumber,
      'complete': complete,
    };
    if (playerDiscordId != null) {
      payload['player_discord_id'] = playerDiscordId;
    }
    if (teamId != null) payload['team_id'] = teamId;
    if (witnessName != null && witnessName.trim().isNotEmpty) {
      payload['witness_name'] = witnessName.trim();
    }
    final body =
        await _put('/api/tee-times/$teeTimeId/scorecard', payload);
    return Scorecard.fromJson(
        (body as Map<String, dynamic>)['card'] as Map<String, dynamic>);
  }

  // --- Shot-by-shot tracking (opt-in) --------------------------------------

  /// Shots tracked on one hole of a scorecard, in seq order.
  Future<List<Shot>> getHoleShots(int cardId, int hole) async {
    final body =
        await _get('/api/scorecards/$cardId/holes/$hole/shots');
    final list = (body as Map<String, dynamic>?)?['shots'] as List? ?? [];
    return list
        .map((e) => Shot.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  /// Replace the tracked shots for one hole (empty list clears them).
  /// Returns the saved shot count.
  Future<int> putHoleShots(
      int cardId, int hole, List<Shot> shots) async {
    final body = await _put('/api/scorecards/$cardId/holes/$hole/shots', {
      'shots': shots.map((s) => s.toJson()).toList(),
    });
    return ((body as Map<String, dynamic>?)?['shots'] as num?)?.toInt() ??
        shots.length;
  }

  /// Patch one round's Golf+ settings and/or date window (crew).
  Future<Tournament> editRound(String tournamentId, int roundNumber,
      Map<String, dynamic> fields) async {
    final body = await _patch(
            '/api/tournaments/$tournamentId/rounds/$roundNumber', fields)
        as Map<String, dynamic>;
    return Tournament.fromJson(body);
  }

  /// The native GGA Teams boards (Scoreboard / Singles / Standings)
  /// for a Teams tournament; an unavailable payload (not in a Teams
  /// season, no saved matchups for the week) parses to
  /// TeamsBoardsData.available == false.
  Future<TeamsBoardsData> getTeamsBoards(String tournamentId) async {
    final body = await _get('/api/tournaments/$tournamentId/teams-boards');
    if (body is! Map<String, dynamic>) {
      return const TeamsBoardsData(available: false);
    }
    return TeamsBoardsData.fromJson(body);
  }

  Future<LeaderboardData> getLeaderboard(String tournamentId) async {
    final body = await _get('/api/tournaments/$tournamentId/leaderboard');
    if (body is! Map<String, dynamic>) {
      return const LeaderboardData(entries: [], dnf: []);
    }
    // Ranked standings first, then pending (unverified solo) cards.
    final standings = (body['standings'] as List? ?? []);
    final pending = (body['pending'] as List? ?? []);
    final dnf = (body['dnf'] as List? ?? []);
    return LeaderboardData(
      entries: [...standings, ...pending]
          .map((e) => LeaderboardEntry(e as Map<String, dynamic>))
          .toList(),
      dnf: dnf
          .map((e) => LeaderboardEntry(e as Map<String, dynamic>))
          .toList(),
      scoringMode: (body['scoring_mode'] ?? 'standard').toString(),
      comparison: body['comparison'] == true,
      numRounds: (body['num_rounds'] as num?)?.toInt(),
      format: (body['format'] ?? 'stroke').toString(),
    );
  }

  /// The read-only scorecard behind one leaderboard round score
  /// (Cayden 2026-12-14), fetched lazily on tap so holes never ride
  /// the leaderboard poll. Exactly one selector, matching the row.
  Future<Map<String, dynamic>> getLeaderboardCard(
    String tournamentId,
    int roundNumber, {
    String? discordId,
    int? placeholderId,
    int? teamId,
  }) async {
    final body = await _get(
      '/api/tournaments/$tournamentId/rounds/$roundNumber'
      '/leaderboard-card',
      {
        'discord_id': ?discordId,
        if (placeholderId != null) 'placeholder_id': '$placeholderId',
        if (teamId != null) 'team_id': '$teamId',
      },
    );
    return (body as Map<String, dynamic>? ?? {});
  }

  /// Admin correction of one app card behind a leaderboard score
  /// (Cayden 2026-12-30): the same selectors as the read, the card's
  /// index within the sheet (a Teams singles sheet shows several),
  /// the new hole scores, and the scores the sheet showed when the
  /// editor opened — the server refuses a stale edit rather than
  /// landing it on a changed card. Returns the fresh sheet payload.
  /// Admin-only server-side; a non-admin caller gets a 403.
  Future<Map<String, dynamic>> updateLeaderboardCard(
    String tournamentId,
    int roundNumber, {
    String? discordId,
    int? placeholderId,
    int? teamId,
    required int cardIndex,
    required List<int?> scores,
    List<int?>? expectedScores,
  }) async {
    final body = await _put(
      '/api/tournaments/$tournamentId/rounds/$roundNumber'
      '/leaderboard-card',
      {
        'discord_id': ?discordId,
        if (placeholderId != null) 'placeholder_id': placeholderId,
        if (teamId != null) 'team_id': teamId,
        'card_index': cardIndex,
        'scores': scores,
        if (expectedScores != null) 'expected_scores': expectedScores,
      },
    );
    return (body as Map<String, dynamic>? ?? {});
  }

  /// Tournament players list: every account with a Golf+ username, each
  /// flagged registered or not for the tournament (registered first).
  Future<List<TournamentPlayer>> getTournamentPlayers(
      String tournamentId) async {
    final body = await _get('/api/tournaments/$tournamentId/players');
    if (body is! Map<String, dynamic>) return const [];
    final players = body['players'];
    if (players is! List) return const [];
    return players
        .whereType<Map<String, dynamic>>()
        .map(TournamentPlayer.fromJson)
        .toList();
  }

  Future<Map<String, dynamic>> getSquabbitAdmin(String tournamentId) async =>
      (await _get('/api/tournaments/$tournamentId/squabbit-admin')
              as Map<String, dynamic>? ??
          {});

  Future<Map<String, dynamic>> squabbitAction(
      String method, String path, [Map<String, dynamic>? body]) async {
    final dynamic result = switch (method) {
      'PUT' => await _put(path, body ?? {}),
      'PATCH' => await _patch(path, body ?? {}),
      'DELETE' => await _delete(path),
      _ => await _post(path, body),
    };
    return (result as Map<String, dynamic>? ?? {});
  }

  /// Alpenglow handicap admin (GGAccessible stroke events): the
  /// scoring mode, each round's adjusted par, and every player's
  /// locked handicap. Every edit below returns this same payload, so
  /// the screen just swaps in what the server sends back.
  Future<Map<String, dynamic>> getHandicapAdmin(String tournamentId) async =>
      (await _get('/api/tournaments/$tournamentId/handicap-admin')
              as Map<String, dynamic>? ??
          {});

  /// Switch the official scoring: 'standard' (Squabbit / standard)
  /// or 'alpenglow_handicap' (app cards only). The server refuses a
  /// completed tournament or an event handicaps don't apply to, and
  /// its message is what the screen shows.
  Future<Map<String, dynamic>> setScoringMode(
          String tournamentId, String mode) async =>
      (await _put('/api/tournaments/$tournamentId/scoring-mode',
              {'mode': mode}) as Map<String, dynamic>? ??
          {});

  /// Correct one player's locked handicap for this tournament.
  /// Stored sign: negative = a plus handicap (+6 is sent as -6).
  Future<Map<String, dynamic>> setTournamentHandicap(
          String tournamentId, String playerId, double handicap) async =>
      (await _put(
              '/api/tournaments/$tournamentId/handicaps/'
              '${Uri.encodeComponent(playerId)}',
              {'handicap': handicap}) as Map<String, dynamic>? ??
          {});

  /// Correct a player's season starting handicap in the league
  /// shadow trial. Future locks derive from it; a started event
  /// keeps its lock until that lock itself is edited.
  Future<Map<String, dynamic>> setHandicapSeed(
          String tournamentId, String playerId, double handicap) async =>
      (await _put(
              '/api/tournaments/$tournamentId/handicap-seeds/'
              '${Uri.encodeComponent(playerId)}',
              {'handicap': handicap}) as Map<String, dynamic>? ??
          {});

  /// Set one round's adjusted par by hand; null clears the override
  /// and goes back to the seeded value, if there is one.
  Future<Map<String, dynamic>> setAdjustedPar(
          String tournamentId, int roundNumber, double? adjustedPar) async =>
      (await _put('/api/tournaments/$tournamentId/adjusted-par', {
        'round_number': roundNumber,
        'adjusted_par': adjustedPar,
      }) as Map<String, dynamic>? ??
          {});

  Future<Map<String, dynamic>> getSeasonStandings() async {
    final body = await _get('/api/seasons/standings');
    return (body as Map<String, dynamic>? ?? {});
  }

  /// All seasons, newest first (pickers, Seasons screen, standings
  /// switcher). Pass [league] to narrow to one league's seasons.
  Future<List<Season>> listSeasons({String? league}) async {
    final body = await _get(
        league == null ? '/api/seasons' : '/api/seasons?league=$league');
    final map = body as Map<String, dynamic>? ?? {};
    final items = (map['seasons'] as List? ?? []);
    return items
        .whereType<Map<String, dynamic>>()
        .map(Season.fromJson)
        .toList(growable: false);
  }

  /// Set which season a tournament counts toward (crew). Null = none.
  /// Points move with the assignment server-side.
  Future<void> setTournamentSeason(String tournamentId, int? seasonId) async {
    await _put('/api/tournaments/$tournamentId/season',
        {'season_id': seasonId});
  }

  /// Typed season points standings. Returns [SeasonStandings.empty] when
  /// there is no active season (API 404 no_active_season) instead of
  /// throwing, so the UI can show a friendly empty state.
  Future<SeasonStandings> seasonStandings({int? seasonId}) async {
    try {
      final body = await _get(seasonId == null
          ? '/api/seasons/standings'
          : '/api/seasons/standings?season_id=$seasonId');
      final map = body as Map<String, dynamic>? ?? {};
      final season = map['season'] as Map<String, dynamic>?;
      final items = (map['standings'] as List? ?? []);
      return SeasonStandings(
        seasonId: (season?['id'] as num?)?.toInt(),
        seasonName: (season?['name'] ?? '').toString(),
        seasonStartDate: season?['start_date']?.toString(),
        seasonEndDate: season?['end_date']?.toString(),
        entries: items
            .whereType<Map<String, dynamic>>()
            .map(SeasonStandingEntry.fromJson)
            .toList(growable: false),
      );
    } on ApiException catch (e) {
      if (e.statusCode == 404) return const SeasonStandings.empty();
      rethrow;
    }
  }

  Future<Map<String, dynamic>> createSeason({
    required String name,
    required String league,
    String? startDate,
    String? endDate,
  }) async {
    final payload = <String, dynamic>{'name': name, 'league': league};
    if (startDate != null) payload['start_date'] = startDate;
    if (endDate != null) payload['end_date'] = endDate;
    final body = await _post('/api/seasons', payload);
    return (body as Map<String, dynamic>?) ?? {};
  }

  Future<Map<String, dynamic>> completeSeason(int seasonId) async {
    final body = await _post('/api/seasons/$seasonId/complete');
    return (body as Map<String, dynamic>?) ?? {};
  }

  /// Adjust the active season's date window. Null clears that end.
  Future<Map<String, dynamic>> updateSeasonDates(
    int seasonId, {
    String? startDate,
    String? endDate,
    String? league,
  }) async {
    final body = await _patch('/api/seasons/$seasonId', {
      'start_date': startDate,
      'end_date': endDate,
      if (league != null) 'league': league,
    });
    return (body as Map<String, dynamic>?) ?? {};
  }

  // --- Players -------------------------------------------------------------

  Future<PlayerMe> getMe() async {
    final body = await _get('/api/players/me');
    return PlayerMe.fromJson(body as Map<String, dynamic>);
  }

  Future<void> updateMe(
      {String? timezone, String? golfplusHandle, bool? statsPrivate}) async {
    final payload = <String, dynamic>{};
    if (timezone != null) payload['timezone'] = timezone;
    if (golfplusHandle != null) payload['golfplus_handle'] = golfplusHandle;
    if (statsPrivate != null) payload['stats_private'] = statsPrivate;
    await _patch('/api/players/me', payload);
  }

  Future<Map<String, dynamic>> getMyStats() async {
    final body = await _get('/api/players/me/stats');
    return (body as Map<String, dynamic>? ?? {});
  }

  // --- Trading card ------------------------------------------------------

  /// The caller's trading card. Returns null on 404 (no card yet —
  /// GET never auto-mints).
  Future<TradingCard?> getMyTradingCard() async {
    try {
      final body = await _get('/api/players/me/card');
      final card = (body as Map<String, dynamic>?)?['card'];
      if (card is! Map<String, dynamic>) return null;
      return TradingCard.fromJson(card);
    } on ApiException catch (e) {
      if (e.statusCode == 404) return null;
      rethrow;
    }
  }

  /// Mint the caller's card (idempotent — minting twice returns the
  /// same serial; a later call fills a partial stats snapshot).
  /// Throws ApiException with code "no_gate_profile" when the user
  /// hasn't verified Golf+ in Discord.
  Future<TradingCard> mintMyTradingCard() async {
    final body = await _post('/api/players/me/card/mint');
    final card = (body as Map<String, dynamic>?)?['card'];
    if (card is! Map<String, dynamic>) {
      throw ApiException('Card mint returned no card', statusCode: 200);
    }
    return TradingCard.fromJson(card);
  }

  /// Crew: refresh one member's card in place (POST
  /// /api/players/{discordId}/card/refresh) — the crew-side twin of
  /// the member's own Refresh card (Cayden, 2026-12-10): fills a
  /// partial/faulty stats snapshot and starts a pending portrait
  /// generation when eligible; complete season stats stay locked. Throws ApiException with
  /// code "card_not_found" when the member has no card yet.
  Future<TradingCard> refreshTradingCard(String discordId) async {
    final body = await _post('/api/players/$discordId/card/refresh');
    final card = (body as Map<String, dynamic>?)?['card'];
    if (card is! Map<String, dynamic>) {
      throw ApiException('Card refresh returned no card',
          statusCode: 200);
    }
    return TradingCard.fromJson(card);
  }

  /// Cayden only: regenerate one member's card in place
  /// (POST /api/players/{discordId}/card/regenerate) — rarity, foil
  /// and pull artwork only, same serial; complete stats stay locked
  /// to the season mint snapshot. The server returns 403 for anyone
  /// but Cayden. Throws ApiException with code
  /// "card_not_found" when the member has no card yet.
  Future<TradingCard> regenerateTradingCard(String discordId) async {
    final body = await _post('/api/players/$discordId/card/regenerate');
    final card = (body as Map<String, dynamic>?)?['card'];
    if (card is! Map<String, dynamic>) {
      throw ApiException('Card regeneration returned no card',
          statusCode: 200);
    }
    return TradingCard.fromJson(card);
  }

  /// Re-pull the caller's OWN card in place (POST
  /// /api/players/me/card/repull, Cayden 2026-12-10 10:19 MST):
  /// results rarity, foil and pull artwork, locked season stats,
  /// same serial — the old version is saved to history first. 1 free
  /// re-roll per tournament the player is registered in, no
  /// stacking; extra re-pulls cost the server-driven price (0 for
  /// now). A foil re-pull has a 1-in-5 chance of championship
  /// artwork; otherwise Tier 3/4 gets an assigned full-art scene
  /// (generation scheduled in the
  /// background — the response never waits for it). [packTier] is
  /// the pack to open the re-pull from (Cayden, 2026-12-10 23:01
  /// MST; multipliers Cayden, 2026-12-11) — Bunker 1x, Rough
  /// 1.5x, Fairway 2.25x, Green 6.75x, Ace 20.25x (no pack
  /// guarantees a foil); a free re-pull is always Bunker, and a
  /// 0-cost tier is Bunker regardless of what is asked for. Throws
  /// ApiException with code "card_not_found" (no card yet),
  /// "insufficient_credits" (402, paid re-pull unaffordable) or
  /// "golfplus_unavailable" (503, Golf+ unreachable — nothing
  /// consumed).
  Future<CardRepullResult> repullMyTradingCard(
      {String packTier = 'bunker'}) async {
    final body = await _post('/api/players/me/card/repull',
        {'pack_tier': packTier});
    if (body is! Map<String, dynamic>) {
      throw ApiException('Card re-pull returned no card',
          statusCode: 200);
    }
    return CardRepullResult.fromJson(body);
  }

  /// The pack tiers a re-pull can open (GET /api/cards/pack-tiers,
  /// Cayden 2026-12-10 23:01 MST) — Bunker / Rough / Fairway /
  /// Green / Ace, each with its colour, cost and odds multiplier.
  /// Server-driven so the app never hard-codes the tiers.
  Future<List<PackTier>> getPackTiers() async {
    final body = await _get('/api/cards/pack-tiers');
    final list = (body as Map<String, dynamic>?)?['pack_tiers'];
    if (list is! List) return const [];
    return list
        .whereType<Map<String, dynamic>>()
        .map(PackTier.fromJson)
        .toList();
  }

  /// Mint the caller's card from a Golf+ username typed in the app
  /// (POST /api/players/me/card/mint-by-username). Cayden
  /// (2026-12-09): being in the Discord server plus a Golf+ username
  /// is enough for a card — Discord verification is not required.
  /// Throws ApiException with code "not_guild_member" (not in the
  /// server), "golfplus_user_not_found" (no exact Golf+ match) or
  /// "golfplus_username_taken" (linked to another Discord account).
  Future<TradingCard> mintByUsername(String golfplusUsername) async {
    final body = await _post('/api/players/me/card/mint-by-username',
        {'golfplus_username': golfplusUsername});
    final card = (body as Map<String, dynamic>?)?['card'];
    if (card is! Map<String, dynamic>) {
      throw ApiException('Card mint returned no card', statusCode: 200);
    }
    return TradingCard.fromJson(card);
  }

  /// Upload the caller's card photo (POST /api/players/me/card/photo).
  ///
  /// Opt-in only: the photo is a likeness reference for generating
  /// the card portrait and is NEVER shown on the card (the card
  /// always shows the generated dimpled golf-ball head). JPEG / PNG /
  /// WebP, 5 MB max — the API rejects anything else.
  Future<Map<String, dynamic>> uploadCardPhoto({
    required List<int> bytes,
    required String filename,
    required String contentType,
  }) async {
    final body = await _sendMultipart((tok) {
      final req = http.MultipartRequest(
          'POST', _uri('/api/players/me/card/photo'))
        ..headers['Authorization'] = 'Bearer $tok'
        ..headers['Accept'] = 'application/json'
        ..files.add(http.MultipartFile.fromBytes('photo', bytes,
            filename: filename,
            contentType: MediaType.parse(contentType)));
      return req;
    });
    return (body as Map<String, dynamic>? ?? {});
  }

  /// Remove the caller's card photo (opt-out). Their portrait then
  /// falls back to the random features stored on their card.
  Future<void> deleteCardPhoto() async {
    await _delete('/api/players/me/card/photo');
  }

  /// Use the caller's Golf+ avatar photo as the likeness reference
  /// (POST /api/players/me/card/golfplus-avatar).
  ///
  /// Pulls profileImageUrl from the player's own verified Golf+
  /// account — that is what makes it "of them" (Cayden, 2026-12-09)
  /// — and stores a downloaded copy. Replaces an uploaded photo:
  /// one likeness reference per player, latest choice wins. The
  /// avatar image is NEVER shown on the card.
  Future<Map<String, dynamic>> useGolfplusAvatar() async {
    final body = await _post('/api/players/me/card/golfplus-avatar');
    return (body as Map<String, dynamic>? ?? {});
  }

  /// Remove the Golf+ avatar reference (DELETE
  /// /api/players/me/card/golfplus-avatar). Only removes it when
  /// that is what is on file — an uploaded photo is left untouched.
  Future<void> removeGolfplusAvatar() async {
    await _delete('/api/players/me/card/golfplus-avatar');
  }

  /// Another player's trading card (GET
  /// /api/players/{discord_id}/card). Public to any authenticated
  /// member (Cayden, 2026-12-09) — long-press a name anywhere to
  /// see their profile. Returns null on 404 (no card yet). When
  /// the owner hid their stats, the back-stats fields come back
  /// null and `statsHidden` is true; the front is always present.
  Future<TradingCard?> getPlayerCard(String discordId) async {
    try {
      final body = await _get('/api/players/$discordId/card');
      final card = (body as Map<String, dynamic>?)?['card'];
      if (card is! Map<String, dynamic>) return null;
      return TradingCard.fromJson(card);
    } on ApiException catch (e) {
      if (e.statusCode == 404) return null;
      rethrow;
    }
  }

  /// Fetch the generated card portrait bytes (GET the card JSON's
  /// `avatar_url`, e.g. `/api/players/<discord_id>/card/portrait`).
  ///
  /// The portrait endpoint is authenticated like any other card read,
  /// so this goes through [_sendRaw] for the 401-renew-once behaviour.
  /// The portrait is front art — visible under the same rules as the
  /// card front (always visible; hide_stats only hides the back).
  /// [version] is an optional cache-buster (the card's `updated_at`):
  /// appended as `?v=...` so a regenerated portrait is never served
  /// stale from an HTTP cache, without busting on every build. The
  /// caller caches the bytes per URL + status + version and only
  /// re-fetches when one of those changes. Returns null on 404 (no
  /// portrait yet) so the caller falls back to the stash avatar /
  /// placeholder; other errors throw ApiException.
  Future<Uint8List?> fetchCardPortrait(String avatarUrl,
      {String? version}) async {
    final url = avatarUrl.trim();
    if (url.isEmpty) return null;
    var uri = url.startsWith('http://') || url.startsWith('https://')
        ? Uri.parse(url)
        : _uri(url);
    final v = version?.trim();
    if (v != null && v.isNotEmpty) {
      uri = uri.replace(
          queryParameters: {...uri.queryParameters, 'v': v});
    }
    final res = await _sendRaw(
        (tok) => http.get(uri, headers: _headersFor(tok)));
    if (res.statusCode == 404) return null;
    if (res.statusCode < 200 || res.statusCode >= 300) {
      // Throws the mapped ApiException for the status.
      _decode(res);
    }
    return res.bodyBytes;
  }

  /// Hide (or show) the BACK of the caller's card from other
  /// players (POST /api/players/me/card/privacy). The front —
  /// avatar, wins, handicap, rarity, the card itself — is always
  /// visible (Cayden, 2026-12-09).
  Future<TradingCard> setCardPrivacy(bool hideStats) async {
    final body = await _post('/api/players/me/card/privacy',
        {'hide_stats': hideStats});
    final card = (body as Map<String, dynamic>?)?['card'];
    if (card is! Map<String, dynamic>) {
      throw ApiException('Privacy update returned no card',
          statusCode: 200);
    }
    return TradingCard.fromJson(card);
  }

  /// Avatar heads for many players at once (POST
  /// /api/cards/avatars, Cayden 2026-12-11): one small answer per
  /// id — bundled asset or portrait URL, version, artwork kind —
  /// instead of a full card per row. Ids with no card come back
  /// `has_card: false`. The caller (PlayerAvatarCache) dedupes,
  /// coalesces a frame's rows and chunks to at most 100 ids.
  Future<Map<String, PlayerCardAvatar>> getCardAvatars(
      List<String> discordIds) async {
    final body =
        await _post('/api/cards/avatars', {'discord_ids': discordIds});
    final raw = (body as Map<String, dynamic>?)?['avatars'];
    if (raw is! Map<String, dynamic>) return const {};
    return {
      for (final e in raw.entries)
        if (e.value is Map<String, dynamic>)
          e.key: PlayerCardAvatar.fromJson(e.value as Map<String, dynamic>),
    };
  }

  /// The portrait work queue (GET /api/cards/portrait-queue,
  /// crew-only): players with a likeness on file but no generated
  /// portrait yet, oldest first. Placed-portrait players never
  /// appear. Returns an empty list when the queue is empty.
  /// The crew portrait queue from GET /api/cards/portrait-queue:
  /// waiting players plus the Golf+ avatars crew set aside as not
  /// human-like (Cayden, 2026-12-09 -- portrait rules).
  Future<PortraitQueueData> getPortraitQueue() async {
    final body = await _get('/api/cards/portrait-queue');
    if (body is! Map<String, dynamic>) return const PortraitQueueData();
    return PortraitQueueData.fromJson(body);
  }

  /// Crew: fetch one queued player's stored Golf+ avatar image, so
  /// crew can judge whether it is human-like before it generates.
  /// Null when the player has no Golf+ avatar on file (404) -- the
  /// server NEVER serves an uploaded photo.
  Future<Uint8List?> fetchQueueGolfplusAvatar(String discordId) async {
    final res = await _sendRaw((tok) => http.get(
        _uri('/api/cards/portrait-queue/$discordId/golfplus-avatar'),
        headers: _headersFor(tok)));
    if (res.statusCode == 404) return null;
    if (res.statusCode < 200 || res.statusCode >= 300) {
      // Throws the mapped ApiException for the status.
      _decode(res);
    }
    return res.bodyBytes;
  }

  /// Crew: block (or unblock) a player's Golf+ avatar as a
  /// portrait likeness -- the "Keep stash" / "Allow Golf+ portrait"
  /// action in the portrait queue. Unblocking is the correction
  /// path: the likeness stays on file, so the player returns to
  /// the queue.
  Future<void> setGolfplusPortraitBlocked(
      String discordId, bool blocked) async {
    await _post(
        '/api/players/$discordId/card/golfplus-block',
        {'blocked': blocked});
  }

  /// Crew: (re)generate one player's portrait -- the per-player
  /// retry / regenerate. The portrait rules apply: a time-locked
  /// portrait is a 429 (ApiException code 'portrait_locked' with
  /// the unlock date), a blocked Golf+ avatar or a 3-strike
  /// failure is a 409.
  Future<void> regeneratePortrait(String discordId) async {
    await _post(
        '/api/players/$discordId/card/portrait/regenerate', {});
  }

  /// Crew: void a generated portrait that came out wrong
  /// (Cayden, 2026-12-09 -- Baron + Goodknight: the model pasted
  /// the photo's human face onto the ball). The bad generation is
  /// voided from history, so it costs the player nothing, and the
  /// player re-enters the queue for a remake with the fixed
  /// prompt.
  Future<void> voidPortrait(String discordId) async {
    await _post('/api/players/$discordId/card/portrait/void', {});
  }

  /// Generate every waiting portrait (POST
  /// /api/cards/portrait-queue/process, crew-only). Returns the
  /// server's {scheduled, players} — generations run sequentially
  /// in the background, so this returns immediately and the
  /// portraits appear on cards as they finish.
  Future<Map<String, dynamic>> processPortraitQueue() async {
    final body = await _post('/api/cards/portrait-queue/process');
    return (body as Map<String, dynamic>? ?? {});
  }

  /// Multipart variant of [_send]: same 401-renew-once behaviour,
  /// adapted for [http.MultipartRequest] (which answers with a
  /// StreamedResponse instead of a Response).
  Future<dynamic> _sendMultipart(
      http.MultipartRequest Function(String tok) make) async {
    var tok = token;
    final live = liveToken?.call();
    if (live != null && live.isNotEmpty) tok = live;
    Future<http.Response> run(String t) async {
      final streamed = await make(t).send();
      return http.Response.fromStream(streamed);
    }

    var res = await run(tok);
    if (res.statusCode == 401 && tok.isNotEmpty) {
      final refresher = sessionRefresher;
      if (refresher != null) {
        final outcome = await refresher();
        if (outcome == RefreshOutcome.refreshed) {
          res = await run(liveToken?.call() ?? tok);
          if (res.statusCode == 401) onSessionExpired?.call();
        } else if (outcome == RefreshOutcome.rejected ||
            outcome == RefreshOutcome.notApplicable) {
          onSessionExpired?.call();
        }
      }
    }
    return _decode(res);
  }

  /// Shot-tracking stats + WHS-lite handicap for any player. [key] is a
  /// discord id, a `local:<hex>` key, or "me". Throws [StatsPrivateException]
  /// when the player's stats are private to everyone but them.
  Future<PlayerShotStats> getPlayerStats(String key) async {
    try {
      final body = await _get('/api/players/$key/stats');
      return PlayerShotStats.fromJson(body as Map<String, dynamic>);
    } on ApiException catch (e) {
      if (e.statusCode == 403 && e.code == 'stats_private') {
        throw StatsPrivateException(key);
      }
      rethrow;
    }
  }

  /// Round history: the player's completed/submitted rounds (tournament +
  /// casual), newest tee time first. [key] is a discord id, a `local:<hex>`
  /// key, or "me".
  Future<List<RoundSummary>> getRoundHistory(String key) async {
    final body = await _get('/api/players/$key/rounds');
    final rounds = (body as Map<String, dynamic>)['rounds'];
    if (rounds is! List) return const [];
    return rounds
        .whereType<Map<String, dynamic>>()
        .map(RoundSummary.fromJson)
        .toList();
  }

  /// Permanently delete the caller's own player record (auth required).
  /// Returns the raw response body (e.g. {"deleted": true, "discord_id": ...}).
  Future<Map<String, dynamic>> deleteAccount() async {
    final body = await _delete('/api/players/me');
    return (body as Map<String, dynamic>? ?? {});
  }

  // --- Local email auth (public; no token needed) ------------------------------

  /// Create an email+password account. Returns {token, player}.
  Future<Map<String, dynamic>> localSignup({
    required String email,
    required String password,
    required String displayName,
  }) async {
    final body = await _post('/api/auth/signup', {
      'email': email,
      'password': password,
      'display_name': displayName,
    });
    return (body as Map<String, dynamic>? ?? {});
  }

  /// Email+password sign in. Returns {token, player}.
  Future<Map<String, dynamic>> localLogin({
    required String email,
    required String password,
  }) async {
    final body = await _post('/api/auth/login', {
      'email': email,
      'password': password,
    });
    return (body as Map<String, dynamic>? ?? {});
  }

  // --- Admin -----------------------------------------------------------------

  /// List all players with their crew roles (admin only).
  Future<List<CrewPlayer>> getCrewPlayers() async {
    final body = await _get('/api/admin/players');
    final list = (body as Map<String, dynamic>?)?['players'] as List? ?? [];
    return list
        .map((e) => CrewPlayer.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  /// Grant or revoke a crew role on a player (admin only).
  /// [role] is "Mod" or "Tournament Director"; [action] is "grant" or "revoke".
  Future<Map<String, dynamic>> setCrewRole({
    required String discordId,
    required String role,
    required String action,
  }) async {
    final body = await _post('/api/admin/crew/roles', {
      'discord_id': discordId,
      'role': role,
      'action': action,
    });
    return (body as Map<String, dynamic>? ?? {});
  }

  /// Grant or revoke the admin flag on a local (email) account (admin only).
  Future<Map<String, dynamic>> setLocalAdmin({
    required String playerKey,
    required bool isAdmin,
  }) async {
    final body = await _post('/api/admin/users/$playerKey/admin', {
      'is_admin': isAdmin,
    });
    return (body as Map<String, dynamic>? ?? {});
  }

  /// Generate a one-time temporary password for a local account (admin only).
  /// Returns the temp password string.
  Future<String> resetLocalPassword({required String playerKey}) async {
    final body = await _post('/api/admin/users/$playerKey/reset-password');
    return (body as Map<String, dynamic>?)?['temp_password']?.toString() ?? '';
  }

  // --- Push notifications --------------------------------------------------

  Future<void> registerDevice(String pushToken) async {
    await _post('/api/devices/register',
        {'push_token': pushToken, 'platform': 'ios'});
  }

  Future<void> unregisterDevice(String pushToken) async {
    await _delete('/api/devices', {'push_token': pushToken});
  }

  Future<Map<String, bool>> getNotificationPrefs() async {
    final body = await _get('/api/notifications/prefs');
    final map = body as Map<String, dynamic>? ?? {};
    return {
      for (final k in [
        'tournament_starts',
        'round_starts',
        'ace',
        'albatross',
        'top3_changes'
      ])
        k: map[k] == true,
    };
  }

  Future<Map<String, bool>> updateNotificationPrefs(
      Map<String, bool> prefs) async {
    final body = await _put('/api/notifications/prefs', prefs);
    final map = body as Map<String, dynamic>? ?? {};
    return {
      for (final k in prefs.keys) k: map[k] == true,
    };
  }

  // --- Casual tee times ----------------------------------------------------

  Future<List<CasualTeeTime>> getCasualTeeTimes() async {
    final body = await _get('/api/casual-tee-times');
    final list = (body as Map<String, dynamic>)['tee_times'] as List? ?? [];
    return list
        .map((e) => CasualTeeTime.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<CasualTeeTime> getCasualTeeTime(String id) async {
    final body = await _get('/api/casual-tee-times/$id');
    return CasualTeeTime.fromJson(body as Map<String, dynamic>);
  }

  Future<CasualTeeTime> createCasualTeeTime(Map<String, dynamic> payload) async {
    final body = await _post('/api/casual-tee-times', payload);
    return CasualTeeTime.fromJson(body as Map<String, dynamic>);
  }

  Future<CasualTeeTime> updateCasualTeeTime(
      String id, Map<String, dynamic> payload) async {
    final body = await _put('/api/casual-tee-times/$id', payload);
    return CasualTeeTime.fromJson(body as Map<String, dynamic>);
  }

  Future<void> deleteCasualTeeTime(String id) async {
    await _delete('/api/casual-tee-times/$id');
  }

  Future<CasualTeeTime> joinCasualTeeTime(String id) async {
    final body = await _post('/api/casual-tee-times/$id/join');
    return CasualTeeTime.fromJson(body as Map<String, dynamic>);
  }

  Future<CasualTeeTime> leaveCasualTeeTime(String id) async {
    final body = await _post('/api/casual-tee-times/$id/leave');
    return CasualTeeTime.fromJson(body as Map<String, dynamic>);
  }

  /// Casual scorecards (stroke / best-ball formats only).
  Future<List<Scorecard>> getCasualScorecards(String id) async {
    final body = await _get('/api/casual-tee-times/$id/scorecards');
    final list = (body as Map<String, dynamic>)['scorecards'] as List? ?? [];
    return list
        .map((e) => Scorecard.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<Scorecard?> getCasualScorecard(String id,
      {String? playerDiscordId}) async {
    var path = '/api/casual-tee-times/$id/scorecard';
    if (playerDiscordId != null) {
      path += '?player_discord_id=${Uri.encodeComponent(playerDiscordId)}';
    }
    final body = await _get(path);
    final card = (body as Map<String, dynamic>)['card'];
    return card == null
        ? null
        : Scorecard.fromJson(card as Map<String, dynamic>);
  }

  Future<Scorecard> submitCasualScorecard(
      String id, String playerDiscordId, List<int?> scores,
      {bool complete = false, String? witnessName}) async {
    final body = await _put('/api/casual-tee-times/$id/scorecard', {
      'player_discord_id': playerDiscordId,
      'scores': scores,
      'complete': complete,
      if (witnessName != null && witnessName.isNotEmpty)
        'witness_name': witnessName,
    });
    return Scorecard.fromJson(
        (body as Map<String, dynamic>)['card'] as Map<String, dynamic>);
  }

  Future<Map<String, dynamic>> getCasualLeaderboard(String id) async {
    final body = await _get('/api/casual-tee-times/$id/leaderboard');
    return body as Map<String, dynamic>;
  }

  // ------------------------------------------------------------- alt-shot
  Future<List<AltShotTeeTime>> listAltShotTeeTimes() async {
    final body = await _get('/api/altshot-tee-times');
    final items = (body as Map<String, dynamic>)['tee_times'] as List;
    return items
        .map((e) => AltShotTeeTime.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<AltShotTeeTime> getAltShotTeeTime(String id) async {
    final body = await _get('/api/altshot-tee-times/$id');
    return AltShotTeeTime.fromJson(body as Map<String, dynamic>);
  }

  Future<AltShotTeeTime> createAltShotTeeTime(
      Map<String, dynamic> payload) async {
    final body = await _post('/api/altshot-tee-times', payload);
    return AltShotTeeTime.fromJson(body as Map<String, dynamic>);
  }

  Future<AltShotTeeTime> updateAltShotTeeTime(
      String id, Map<String, dynamic> payload) async {
    final body = await _patch('/api/altshot-tee-times/$id', payload);
    return AltShotTeeTime.fromJson(body as Map<String, dynamic>);
  }

  Future<void> deleteAltShotTeeTime(String id) async {
    await _delete('/api/altshot-tee-times/$id');
  }

  Future<AltShotTeeTime> joinAltShotTeeTime(String id,
      {List<String> extraNames = const [], String? teamId}) async {
    final body = await _post('/api/altshot-tee-times/$id/join', {
      'extra_names': extraNames,
      if (teamId case final tid) 'team_id': tid,
    });
    return AltShotTeeTime.fromJson(body as Map<String, dynamic>);
  }

  /// Move to another team of a fixed 2-team tee time (before scoring).
  Future<AltShotTeeTime> switchAltShotTeam(String id, String teamId) async {
    final body = await _post(
        '/api/altshot-tee-times/$id/switch-team', {'team_id': teamId});
    return AltShotTeeTime.fromJson(body as Map<String, dynamic>);
  }

  Future<AltShotTeeTime> leaveAltShotTeeTime(String id) async {
    final body = await _post('/api/altshot-tee-times/$id/leave');
    return AltShotTeeTime.fromJson(body as Map<String, dynamic>);
  }

  /// Set the manual partner name for a team (captain sets Player 2's name).
  Future<AltShotTeeTime> setAltShotPartnerName(
      String teeTimeId, String teamId, String partnerName) async {
    final body = await _post(
        '/api/altshot-tee-times/$teeTimeId/teams/$teamId/partner',
        {'partner_name': partnerName});
    return AltShotTeeTime.fromJson(body as Map<String, dynamic>);
  }

  Future<AltShotTeam> updateAltShotTeam(
      String ttId, String teamId, Map<String, dynamic> payload) async {
    final body = await _patch(
        '/api/altshot-tee-times/$ttId/teams/$teamId', payload);
    return AltShotTeam.fromJson(body as Map<String, dynamic>);
  }

  /// Organizer/crew management of a fixed 2-team tee time's team: rename,
  /// move a player, or remove a player. Returns the full tee time since
  /// moves affect both teams.
  Future<AltShotTeeTime> manageAltShotTeam(
      String ttId, String teamId, Map<String, dynamic> payload) async {
    final body = await _patch(
        '/api/altshot-tee-times/$ttId/teams/$teamId', payload);
    return AltShotTeeTime.fromJson(body as Map<String, dynamic>);
  }

  Future<Map<String, dynamic>> submitAltShotScore(
      String ttId, String teamId, List<int> holes) async {
    final body = await _post(
        '/api/altshot-tee-times/$ttId/teams/$teamId/score', {'holes': holes});
    return body as Map<String, dynamic>;
  }

  Future<void> deleteAltShotScore(String ttId, String teamId) async {
    await _delete('/api/altshot-tee-times/$ttId/teams/$teamId/score');
  }

  Future<List<AltShotRecord>> getAltShotRecords(String course, int teamSize,
      {String teePosition = 'back',
      String pinPosition = 'black',
      String windStrength = 'moderate',
      String greenSpeed = 'pro'}) async {
    final body = await _get('/api/altshot-records', {
      'course': course,
      'team_size': teamSize.toString(),
      'tee_position': teePosition,
      'pin_position': pinPosition,
      'wind_strength': windStrength,
      'green_speed': greenSpeed,
    });
    final items = (body as Map<String, dynamic>)['records'] as List;
    return items
        .map((e) => AltShotRecord.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  /// Batched best-record-per-course lookup for the tee-time course picker:
  /// {course name: record}. One call, keyed by roster size and setup.
  Future<Map<String, AltShotCourseRecord>> getAltShotRecordsSummary(
      int teamSize,
      {String teePosition = 'back',
      String pinPosition = 'black',
      String windStrength = 'moderate',
      String greenSpeed = 'pro'}) async {
    final body = await _get('/api/altshot-records/summary', {
      'team_size': teamSize.toString(),
      'tee_position': teePosition,
      'pin_position': pinPosition,
      'wind_strength': windStrength,
      'green_speed': greenSpeed,
    });
    final recs = (body as Map<String, dynamic>)['records'] as Map;
    return {
      for (final e in recs.entries)
        e.key.toString(): AltShotCourseRecord.fromJson(
            e.value as Map<String, dynamic>)
    };
  }

  // ------------------------------------------------------------ match-play
  Future<List<MatchPlayTeeTime>> listMatchPlayTeeTimes() async {
    final body = await _get('/api/matchplay/tee-times');
    final items = (body as Map<String, dynamic>)['tee_times'] as List;
    return items
        .map((e) => MatchPlayTeeTime.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<MatchPlayTeeTime> getMatchPlayTeeTime(String id) async {
    final body = await _get('/api/matchplay/tee-times/$id');
    return MatchPlayTeeTime.fromJson(body as Map<String, dynamic>);
  }

  Future<MatchPlayTeeTime> createMatchPlayTeeTime(
      Map<String, dynamic> payload) async {
    final body = await _post('/api/matchplay/tee-times', payload);
    return MatchPlayTeeTime.fromJson(body as Map<String, dynamic>);
  }

  Future<MatchPlayTeeTime> updateMatchPlayTeeTime(
      String id, Map<String, dynamic> payload) async {
    final body = await _patch('/api/matchplay/tee-times/$id', payload);
    return MatchPlayTeeTime.fromJson(body as Map<String, dynamic>);
  }

  Future<void> deleteMatchPlayTeeTime(String id) async {
    await _delete('/api/matchplay/tee-times/$id');
  }

  Future<MatchPlayTeeTime> joinMatchPlayTeeTime(String id,
      {int sideNumber = 1}) async {
    final body = await _post('/api/matchplay/tee-times/$id/join',
        {'side_number': sideNumber});
    return MatchPlayTeeTime.fromJson(body as Map<String, dynamic>);
  }

  Future<MatchPlayTeeTime> leaveMatchPlayTeeTime(String id) async {
    final body = await _post('/api/matchplay/tee-times/$id/leave');
    return MatchPlayTeeTime.fromJson(body as Map<String, dynamic>);
  }

  Future<MatchPlayScore?> getMatchPlayScore(String id) async {
    final body = await _get('/api/matchplay/tee-times/$id/score');
    final s = (body as Map<String, dynamic>)['score'];
    return s == null
        ? null
        : MatchPlayScore.fromJson(s as Map<String, dynamic>);
  }

  /// Live-save the 18 hole results (+1 / -1 / 0 / null). The server
  /// recomputes lead, status, and result text on every save.
  Future<MatchPlayScore> saveMatchPlayScore(
      String id, List<int?> holeResults) async {
    final body = await _put('/api/matchplay/tee-times/$id/score',
        {'hole_results': holeResults});
    return MatchPlayScore.fromJson(
        (body as Map<String, dynamic>)['score'] as Map<String, dynamic>);
  }

  Future<void> deleteMatchPlayScore(String id) async {
    await _delete('/api/matchplay/tee-times/$id/score');
  }

  Future<List<MatchPlayRecord>> getMatchPlayRecords(String format) async {
    final body = await _get('/api/matchplay/records', {
      'format': format,
    });
    final items = (body as Map<String, dynamic>)['records'] as List;
    return items
        .map((e) => MatchPlayRecord.fromJson(e as Map<String, dynamic>))
        .toList();
  }
}
