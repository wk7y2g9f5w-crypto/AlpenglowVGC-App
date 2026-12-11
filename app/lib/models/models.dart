// ignore_for_file: dangling_library_doc_comments
/// Shared data models for the Alpenglow VGC companion app.
///
/// Field names mirror the FastAPI backend's JSON keys. Nullable where the
/// backend may omit them.

/// Display rule (Cayden): everywhere the app shows a player to other
/// people, show ONLY their Golf+ username. Falls back to the display name
/// when no handle is set. Pure Dart so models can use it too.
String golferDisplayName(String displayName, String? golfplusHandle) {
  final handle = (golfplusHandle ?? '').trim();
  return handle.isNotEmpty ? handle : displayName;
}

/// One rostered player with an optional Golf+ handle, as sent by the API's
/// app-only enrichment (api/main.py `_player_with_handle`).
class RosterMember {
  final String? discordId;
  final String displayName;
  final String? golfplusHandle;

  const RosterMember({this.discordId, required this.displayName, this.golfplusHandle});

  factory RosterMember.fromJson(Map<String, dynamic> j) => RosterMember(
        discordId: j['discord_id']?.toString(),
        displayName: (j['display_name'] ?? j['discord_id'] ?? '?').toString(),
        golfplusHandle: j['golfplus_handle']?.toString(),
      );

  String get handleName => golferDisplayName(displayName, golfplusHandle);
}

/// Parse hole scores/pars from the API: either a JSON list of ints or a
/// comma-separated string. Tolerant of whitespace and missing values.
List<int> _csvInts(dynamic v) {
  if (v == null) return const [];
  if (v is List) {
    return v
        .map((e) => e is int ? e : int.tryParse(e.toString().trim()))
        .whereType<int>()
        .toList();
  }
  return v
      .toString()
      .split(',')
      .map((s) => int.tryParse(s.trim()))
      .whereType<int>()
      .toList();
}

/// Today's date (YYYY-MM-DD) in America/Los_Angeles.
///
/// Round end dates are Pacific dates (Cayden 2026-10-21): a round stays
/// open through the end of its end date Pacific time, whatever the
/// phone's own timezone is — this mirrors the server's cutoff. US Pacific
/// DST: PDT (UTC-7) runs from the second Sunday of March at 10:00 UTC to
/// the first Sunday of November at 09:00 UTC; PST (UTC-8) otherwise.
String pacificTodayKey() {
  final nowUtc = DateTime.now().toUtc();
  int nthSunday(int year, int month, int n) {
    final firstWeekday = DateTime.utc(year, month, 1).weekday; // Mon 1..Sun 7
    return 1 + (7 - firstWeekday) % 7 + 7 * (n - 1);
  }

  final dstStart =
      DateTime.utc(nowUtc.year, 3, nthSunday(nowUtc.year, 3, 2), 10);
  final dstEnd =
      DateTime.utc(nowUtc.year, 11, nthSunday(nowUtc.year, 11, 1), 9);
  final inDst = !nowUtc.isBefore(dstStart) && nowUtc.isBefore(dstEnd);
  final pacific = nowUtc.add(Duration(hours: inDst ? -7 : -8));
  String two(int v) => v.toString().padLeft(2, '0');
  return '${pacific.year.toString().padLeft(4, '0')}-${two(pacific.month)}-${two(pacific.day)}';
}

/// One round of a multi-round tournament: its own course (which may
/// differ per round) with its own pars, plus its own tee/pin/wind
/// settings. Green speed is tournament-wide. The API sends the round's
/// effective course/pars (already resolved against the tournament's),
/// so [course]/[pars] are null only for payloads from older servers.
class TournamentRound {
  final int roundNumber;
  final String? teePosition;
  final String? pinPosition;
  final String? windStrength;
  final String? startDate;
  final String? endDate;
  final String? course;
  final List<int>? pars;

  /// Scoring format for this round ('scramble' | 'strokeplay'). The API
  /// sends the EFFECTIVE format — the round's own when set (Mixed
  /// tournaments), else the tournament's — so this is never null for
  /// rounds that came from the API.
  final String? format;

  TournamentRound({
    required this.roundNumber,
    this.teePosition,
    this.pinPosition,
    this.windStrength,
    this.startDate,
    this.endDate,
    this.course,
    this.pars,
    this.format,
  });

  factory TournamentRound.fromJson(Map<String, dynamic> j) => TournamentRound(
        roundNumber: (j['round_number'] as num?)?.toInt() ?? 1,
        teePosition: j['tee_position']?.toString(),
        pinPosition: j['pin_position']?.toString(),
        windStrength: j['wind_strength']?.toString(),
        startDate: j['start_date']?.toString(),
        endDate: j['end_date']?.toString(),
        course: j['course']?.toString(),
        pars: (j['pars'] as List?)
            ?.map((e) => (e as num).toInt())
            .toList(growable: false),
        format: j['format']?.toString(),
      );

  /// Display label for this round's scoring format (null when unset).
  String? get formatLabel =>
      format == null ? null : (roundFormatLabels[format] ?? format);

  /// True when the round's window has opened (or no window is set).
  bool get hasStarted {
    if (startDate == null || startDate!.isEmpty) return true;
    final today = DateTime.now();
    final todayKey =
        '${today.year.toString().padLeft(4, '0')}-${today.month.toString().padLeft(2, '0')}-${today.day.toString().padLeft(2, '0')}';
    return todayKey.compareTo(startDate!) >= 0;
  }

  /// True when the round's window has closed (hard cutoff for non-crew).
  /// The end date is a Pacific date — the round closes at Pacific
  /// midnight, not the phone's local midnight (see [pacificTodayKey]).
  bool get hasEnded {
    if (endDate == null || endDate!.isEmpty) return false;
    return pacificTodayKey().compareTo(endDate!) > 0;
  }

  String get settingsSummary {
    final parts = <String>[];
    if (teePosition != null) parts.add('${_cap(teePosition!)} tees');
    if (pinPosition != null) parts.add('${_cap(pinPosition!)} pins');
    if (windStrength != null) parts.add('${_cap(windStrength!)} wind');
    return parts.join(' · ');
  }

  String get datesSummary {
    if (startDate == null && endDate == null) return '';
    if (startDate != null && startDate == endDate) return _fmtDate(startDate!);
    return '${startDate != null ? _fmtDate(startDate!) : '…'}'
        ' – ${endDate != null ? _fmtDate(endDate!) : '…'}';
  }

  static String _fmtDate(String iso) {
    final d = DateTime.tryParse(iso);
    if (d == null) return iso;
    const months = [
      'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
      'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'
    ];
    return '${months[d.month - 1]} ${d.day}';
  }

  static String _cap(String s) =>
      s.isEmpty ? s : s[0].toUpperCase() + s.substring(1);
}

/// Per-round formats (GGA Teams Mixed tournaments, Cayden 2026-12-01):
/// scramble = the team shares one card; strokeplay = each member plays
/// their own card and the round's team score is the sum.
const Map<String, String> roundFormatLabels = {
  'scramble': 'Scramble',
  'strokeplay': 'Strokeplay',
};
const List<String> roundFormatCodes = ['scramble', 'strokeplay'];

/// Team-scoring modes (GGA Teams only). 'cumulative' is the only mode
/// for now — the team total is the sum of the round team scores. Stored
/// as a real field so best-ball and other modes can be added later.
const Map<String, String> teamScoringLabels = {
  'cumulative': 'Cumulative',
};
const List<String> teamScoringCodes = ['cumulative'];

/// Leagues (Cayden 2026-12-01): ProTour / GGAccessible / GGA Teams.
/// Stored as lowercase codes; display labels for pickers and switchers.
const Map<String, String> leagueLabels = {
  'protour': 'ProTour',
  'ggaccessible': 'GGAccessible',
  'gga_teams': 'GGA Teams',
};
const List<String> leagueCodes = ['protour', 'ggaccessible', 'gga_teams'];

class Tournament {
  final String id;
  final String name;
  final String? format;
  final String league;

  /// Team-scoring choice ('cumulative'), GGA Teams only; null = no
  /// choice made (or not a team-scoring event).
  final String? teamScoring;
  final int? holes;
  final String? course;
  final String status;
  final String? startDate;
  final String? endDate;
  final String? teePosition;
  final String? pinPosition;
  final String? windStrength;
  final String? greenSpeed;

  /// Purse in credits (Cayden 2026-12-09): split by finishing position
  /// at completion (PGA percentages, top 20). Null = no purse.
  final int? purse;
  final bool registered;
  final List<int>? pars;
  final int numRounds;
  final List<TournamentRound> rounds;

  /// Rounds the signed-in user has already finished in this tournament
  /// (submitted own or team card), from the API. The tee-time round
  /// picker hides them — a finished round can't be booked again.
  final List<int> myCompletedRounds;

  /// Season(s) this tournament counts toward (by design exactly one,
  /// or none). Empty = its standings go nowhere.
  final List<Season> seasons;

  Tournament({
    required this.id,
    required this.name,
    this.format,
    this.league = 'protour',
    this.teamScoring,
    this.holes,
    this.course,
    required this.status,
    this.startDate,
    this.endDate,
    this.teePosition,
    this.pinPosition,
    this.windStrength,
    this.greenSpeed,
    this.purse,
    required this.registered,
    this.pars,
    this.numRounds = 1,
    this.rounds = const [],
    this.myCompletedRounds = const [],
    this.seasons = const [],
  });

  factory Tournament.fromJson(Map<String, dynamic> j) => Tournament(
        id: j['id'].toString(),
        name: (j['name'] ?? 'Tournament').toString(),
        format: j['format']?.toString(),
        league: (j['league'] ?? 'protour').toString(),
        teamScoring: j['team_scoring']?.toString(),
        holes: (j['holes'] as num?)?.toInt(),
        course: j['course']?.toString(),
        status: (j['status'] ?? 'unknown').toString(),
        startDate: j['start_date']?.toString(),
        endDate: j['end_date']?.toString(),
        teePosition: j['tee_position']?.toString(),
        pinPosition: j['pin_position']?.toString(),
        windStrength: j['wind_strength']?.toString(),
        greenSpeed: j['green_speed']?.toString(),
        purse: (j['purse'] as num?)?.toInt(),
        registered: j['registered'] == true,
        pars: (j['pars'] as List?)
            ?.map((e) => (e as num).toInt())
            .toList(growable: false),
        numRounds: (j['num_rounds'] as num?)?.toInt() ?? 1,
        rounds: ((j['rounds'] as List?) ?? [])
            .map((e) => TournamentRound.fromJson(e as Map<String, dynamic>))
            .toList(growable: false),
        myCompletedRounds: ((j['my_completed_rounds'] as List?) ?? [])
            .map((e) => (e as num).toInt())
            .toList(growable: false),
        seasons: ((j['seasons'] as List?) ?? [])
            .whereType<Map<String, dynamic>>()
            .map(Season.fromJson)
            .toList(growable: false),
      );

  /// The season this tournament counts toward, or null for none.
  Season? get season => seasons.isEmpty ? null : seasons.first;

  /// The round with this number, when the payload carries it.
  TournamentRound? roundByNumber(int n) {
    for (final r in rounds) {
      if (r.roundNumber == n) return r;
    }
    return null;
  }

  /// Effective course for a round: the round's own course (rounds may
  /// play different courses), else the tournament course.
  String? courseForRound(int n) => roundByNumber(n)?.course ?? course;

  /// Effective pars for a round: the round's own pars, else the
  /// tournament's.
  List<int>? parsForRound(int n) => roundByNumber(n)?.pars ?? pars;

  /// Effective scoring format for a round: the round's own format, else
  /// the tournament's (the API already sends the effective value per
  /// round, so this is a safe fallback for locally-built tournaments).
  String? roundFormat(int n) => roundByNumber(n)?.format ?? format;

  /// True for a Mixed tournament — every round carries its own format.
  bool get isMixed => format == 'mixed';

  /// Display label for the team-scoring choice (null when unset).
  String? get teamScoringLabel => teamScoring == null
      ? null
      : (teamScoringLabels[teamScoring] ?? teamScoring);

  /// True when the tournament has more than one round configured.
  bool get isMultiRound => numRounds > 1 || rounds.length > 1;

  String get settingsSummary {
    final parts = <String>[];
    if (teePosition != null) parts.add('Tees: $teePosition');
    if (pinPosition != null) parts.add('Pins: $pinPosition');
    if (windStrength != null) parts.add('Wind: $windStrength');
    if (greenSpeed != null) parts.add('Greens: $greenSpeed');
    return parts.join(' · ');
  }
}

class TeeTimePlayer {
  final String discordId;
  final String displayName;
  final String? golfplusHandle;
  final int? teamId;
  final String? teamName;

  TeeTimePlayer({
    required this.discordId,
    required this.displayName,
    this.golfplusHandle,
    this.teamId,
    this.teamName,
  });

  factory TeeTimePlayer.fromJson(Map<String, dynamic> j) => TeeTimePlayer(
        discordId: j['discord_id'].toString(),
        displayName: (j['display_name'] ?? j['discord_id']).toString(),
        golfplusHandle: j['golfplus_handle']?.toString(),
        teamId: (j['team_id'] as num?)?.toInt(),
        teamName: j['team_name']?.toString(),
      );
}

/// A witness on a tournament tee time (solo-round witness rule,
/// 2026-10-17). Witnesses join themselves or are added by an admin;
/// [joinedAtUtc] is when they attached to the tee time.
class TeeTimeWitness {
  /// Reserved ID of the built-in Viewer stand-in witness (Cayden
  /// 2026-10-27): crew/admin can add him; he has no login and never
  /// co-submits.
  static const String viewerId = 'viewer';

  final String discordId;
  final String displayName;
  final String? golfplusHandle;
  final DateTime? joinedAtUtc;
  final String? addedBy;
  final bool isViewer;

  TeeTimeWitness({
    required this.discordId,
    required this.displayName,
    this.golfplusHandle,
    this.joinedAtUtc,
    this.addedBy,
    this.isViewer = false,
  });

  factory TeeTimeWitness.fromJson(Map<String, dynamic> j) =>
      TeeTimeWitness(
        discordId: j['discord_id'].toString(),
        displayName: (j['display_name'] ?? j['discord_id']).toString(),
        golfplusHandle: j['golfplus_handle']?.toString(),
        joinedAtUtc: TeeTime._parseOpt(j['joined_at']),
        addedBy: j['added_by']?.toString(),
        isViewer: j['is_viewer'] == true ||
            j['discord_id'].toString() == viewerId,
      );

  String get handleName => golferDisplayName(displayName, golfplusHandle);
}

class TeeTime {
  final String id;
  final String label;
  final DateTime startsAtUtc;
  final int maxPlayers;
  final String createdBy;
  final int roundNumber;
  final List<TeeTimePlayer> players;
  final DateTime? startedAtUtc;
  final DateTime? archivedAtUtc;

  /// True for tee times created under the solo-witness rule
  /// (2026-10-17). Grandfathered tee times report false.
  final bool witnessRule;
  final List<TeeTimeWitness> witnesses;

  /// The tee time's round's effective course/pars (per-round course
  /// selection), as resolved by the API. Null on older payloads.
  final String? course;
  final List<int>? pars;

  TeeTime({
    required this.id,
    required this.label,
    required this.startsAtUtc,
    required this.maxPlayers,
    required this.createdBy,
    this.roundNumber = 1,
    required this.players,
    this.startedAtUtc,
    this.archivedAtUtc,
    this.witnessRule = false,
    this.witnesses = const [],
    this.course,
    this.pars,
  });

  static DateTime? _parseOpt(dynamic v) {
    if (v == null) return null;
    try {
      return DateTime.parse(v.toString()).toUtc();
    } catch (_) {
      return null;
    }
  }

  factory TeeTime.fromJson(Map<String, dynamic> j) {
    DateTime parsed;
    try {
      parsed = DateTime.parse(j['starts_at'].toString()).toUtc();
    } catch (_) {
      parsed = DateTime.now().toUtc();
    }
    return TeeTime(
      id: j['id'].toString(),
      label: (j['label'] ?? 'Tee time').toString(),
      startsAtUtc: parsed,
      maxPlayers: (j['max_players'] as num?)?.toInt() ?? 4,
      createdBy: j['created_by'].toString(),
      roundNumber: (j['round_number'] as num?)?.toInt() ?? 1,
      players: ((j['players'] as List?) ?? [])
          .map((e) => TeeTimePlayer.fromJson(e as Map<String, dynamic>))
          .toList(),
      startedAtUtc: _parseOpt(j['started_at']),
      archivedAtUtc: _parseOpt(j['archived_at']),
      witnessRule: j['witness_rule'] == true,
      witnesses: ((j['witnesses'] as List?) ?? [])
          .map((e) => TeeTimeWitness.fromJson(e as Map<String, dynamic>))
          .toList(),
      course: j['course']?.toString(),
      pars: (j['pars'] as List?)
          ?.map((e) => (e as num).toInt())
          .toList(growable: false),
    );
  }

  DateTime get startsAtLocal => startsAtUtc.toLocal();
  DateTime? get startedAtLocal => startedAtUtc?.toLocal();
  int get spotsFilled => players.length;
  bool get isFull => spotsFilled >= maxPlayers;
  bool get isStarted => startedAtUtc != null;
  bool get isArchived => archivedAtUtc != null;

  /// Solo sheet: one player (stroke/best-ball) or one team rep
  /// (team formats) — the case the witness rule exists for.
  bool get isSolo => players.length < 2;

  /// A witness must join before this tee time can start.
  bool get witnessNeeded => witnessRule && isSolo && witnesses.isEmpty;

  /// The Viewer stand-in is attached as witness: the round may start,
  /// and its submit skips the co-submit wait (he has no login).
  bool get hasViewerWitness => witnesses.any((w) => w.isViewer);
  bool hasPassed(DateTime now) => !startsAtUtc.isAfter(now);
}

class TeeTimeRequest {
  final String id;
  final String playerDiscordId;
  final String displayName;
  final String? golfplusHandle;
  final String status;

  TeeTimeRequest({
    required this.id,
    required this.playerDiscordId,
    required this.displayName,
    this.golfplusHandle,
    required this.status,
  });

  factory TeeTimeRequest.fromJson(Map<String, dynamic> j) => TeeTimeRequest(
        id: j['id'].toString(),
        playerDiscordId: j['player_discord_id'].toString(),
        displayName: (j['display_name'] ?? j['player_discord_id']).toString(),
        golfplusHandle: j['golfplus_handle']?.toString(),
        status: (j['status'] ?? 'pending').toString(),
      );

  String get handleName => golferDisplayName(displayName, golfplusHandle);
}

class Scorecard {
  final int? id;
  final String playerDiscordId;
  final List<int?> scores;
  final int? total;
  final int? toPar;
  final int? thru;
  final String? status;
  final String? submittedBy;
  final int roundNumber;
  final String? witnessName;

  /// When the player submitted the card (ISO-8601 UTC string).
  final String? submittedAt;

  /// Witness co-submit (2026-10-17): true while a solo card on a
  /// witness-rule tee time waits for its witness to co-submit.
  final bool awaitingWitness;
  final String? witnessDiscordId;

  /// When the witness co-submitted (ISO-8601 UTC string).
  final String? witnessSubmittedAt;

  /// Per-hole entry timestamps (ISO-8601 UTC), parallel to [scores].
  /// Null entries = hole scored before time tracking existed.
  final List<String?> holeTimes;

  Scorecard({
    this.id,
    required this.playerDiscordId,
    required this.scores,
    this.total,
    this.toPar,
    this.thru,
    this.status,
    this.submittedBy,
    this.roundNumber = 1,
    this.witnessName,
    this.submittedAt,
    this.awaitingWitness = false,
    this.witnessDiscordId,
    this.witnessSubmittedAt,
    this.holeTimes = const [],
  });

  /// True while the card is still being entered hole by hole.
  bool get isLive => status == 'in_progress';

  factory Scorecard.fromJson(Map<String, dynamic> j) => Scorecard(
        id: (j['id'] as num?)?.toInt(),
        playerDiscordId: j['player_discord_id'].toString(),
        scores: ((j['scores'] as List?) ?? [])
            .map((e) => e == null ? null : (e as num).toInt())
            .toList(),
        total: (j['total'] as num?)?.toInt(),
        toPar: (j['to_par'] as num?)?.toInt(),
        thru: (j['thru'] as num?)?.toInt(),
        status: j['status']?.toString(),
        submittedBy: j['submitted_by']?.toString(),
        roundNumber: (j['round_number'] as num?)?.toInt() ?? 1,
        witnessName: j['witness_name']?.toString(),
        submittedAt: j['submitted_at']?.toString(),
        awaitingWitness: j['awaiting_witness'] == true,
        witnessDiscordId: j['witness_discord_id']?.toString(),
        witnessSubmittedAt: j['witness_submitted_at']?.toString(),
        holeTimes: ((j['hole_times'] as List?) ?? [])
            .map((e) => e?.toString())
            .toList(),
      );
}

/// One tracked golf shot: a landing spot on the hole schematic plus the lie
/// it came to rest in. [seq] is 1-based and assigned by the server;
/// [holed] may only be true on the final shot of the hole.
class Shot {
  final int? seq;
  final double x;
  final double y;
  final String lie;
  final bool holed;

  /// Putt count recorded on a green shot. Legacy: the tracker used to
  /// record one tap plus a count instead of one point per putt. The app
  /// now records every putt as its own point (putts stays 0); a nonzero
  /// value here only appears on older saved holes, where the shot is
  /// always the hole's last shot and holed is true. 0 means "not a
  /// putt-counted shot".
  final int putts;

  const Shot({
    this.seq,
    required this.x,
    required this.y,
    required this.lie,
    this.holed = false,
    this.putts = 0,
  });

  factory Shot.fromJson(Map<String, dynamic> j) => Shot(
        seq: (j['seq'] as num?)?.toInt(),
        x: (j['x'] as num).toDouble(),
        y: (j['y'] as num).toDouble(),
        lie: (j['lie'] ?? 'rough').toString(),
        holed: j['holed'] == true,
        putts: (j['putts'] as num?)?.toInt() ?? 0,
      );

  /// Payload for PUT /api/scorecards/{id}/holes/{hole}/shots — the server
  /// assigns seq on read.
  Map<String, dynamic> toJson() => {
        'x': x,
        'y': y,
        'lie': lie,
        'holed': holed,
        'putts': putts,
      };

  Shot copyWith({double? x, double? y, String? lie, bool? holed, int? putts}) =>
      Shot(
        seq: seq,
        x: x ?? this.x,
        y: y ?? this.y,
        lie: lie ?? this.lie,
        holed: holed ?? this.holed,
        putts: putts ?? this.putts,
      );

  /// Value equality on the tracked content. `seq` is deliberately excluded:
  /// the server assigns it on read, so two shots differing only in seq are
  /// the same tracked shot. Used for dirty-tracking in the shot tracker.
  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is Shot &&
          x == other.x &&
          y == other.y &&
          lie == other.lie &&
          holed == other.holed &&
          putts == other.putts;

  @override
  int get hashCode => Object.hash(x, y, lie, holed, putts);
}

/// Honest shot-tracking stats for one player, from
/// GET /api/players/{key}/stats. Percentages are 0–100 (1 decimal), or null
/// when there is no data behind them; [handicapIndex] is null with fewer
/// than 3 completed rounds.
class PlayerShotStats {
  final String playerDiscordId;
  final String displayName;
  final String? golfplusHandle;
  final int roundsTracked;
  final int roundsFullyTracked;
  final double? fairwaysHitPct;
  final double? girPct;
  final double? puttsPerRound;
  final double? puttsPerGir;
  final double? upDownPct;
  final double? sandSavePct;
  final double? handicapIndex;

  const PlayerShotStats({
    required this.playerDiscordId,
    required this.displayName,
    this.golfplusHandle,
    this.roundsTracked = 0,
    this.roundsFullyTracked = 0,
    this.fairwaysHitPct,
    this.girPct,
    this.puttsPerRound,
    this.puttsPerGir,
    this.upDownPct,
    this.sandSavePct,
    this.handicapIndex,
  });

  static double? _num(Map<String, dynamic> j, String key) {
    final v = j[key];
    return v == null ? null : (v as num).toDouble();
  }

  factory PlayerShotStats.fromJson(Map<String, dynamic> j) {
    final p = (j['player'] as Map<String, dynamic>?) ?? const {};
    return PlayerShotStats(
      playerDiscordId: (p['discord_id'] ?? j['discord_id'] ?? '').toString(),
      displayName:
          (p['display_name'] ?? j['display_name'] ?? '?').toString(),
      golfplusHandle: p['golfplus_handle']?.toString(),
      roundsTracked: (j['rounds_tracked'] as num?)?.toInt() ?? 0,
      roundsFullyTracked: (j['rounds_fully_tracked'] as num?)?.toInt() ?? 0,
      fairwaysHitPct: _num(j, 'fairways_hit_pct'),
      girPct: _num(j, 'gir_pct'),
      puttsPerRound: _num(j, 'putts_per_round'),
      puttsPerGir: _num(j, 'putts_per_gir'),
      upDownPct: _num(j, 'up_down_pct'),
      sandSavePct: _num(j, 'sand_save_pct'),
      handicapIndex: _num(j, 'handicap_index'),
    );
  }

  /// Handle-first display rule for showing this player to others.
  String get handleName => golferDisplayName(displayName, golfplusHandle);

  /// True when the player has tracked at least one hole of shot data.
  bool get hasAnyData =>
      roundsTracked > 0 ||
      fairwaysHitPct != null ||
      girPct != null ||
      handicapIndex != null;
}

/// One completed/submitted round in a player's round history —
/// either a tournament round or a casual round. Timestamps come from the
/// tee time; pars may be null when the course's pars are unknown.
class RoundSummary {
  final int scorecardId;
  final String kind; // 'tournament' | 'casual'
  final int? tournamentId;
  final String? tournamentName;
  final int roundNumber;
  final String? label; // casual tee-time label
  final String course;
  final String? format; // casual format, e.g. 'stroke'
  final String? startsAt; // tee-time timestamp (ISO)
  final String? submittedAt;
  final String status;
  final String? witnessName;
  final int holes;
  final List<int?> scores;
  final List<int>? pars;
  final int total;
  final int? toPar;

  const RoundSummary({
    required this.scorecardId,
    required this.kind,
    this.tournamentId,
    this.tournamentName,
    this.roundNumber = 1,
    this.label,
    required this.course,
    this.format,
    this.startsAt,
    this.submittedAt,
    required this.status,
    this.witnessName,
    required this.holes,
    required this.scores,
    this.pars,
    required this.total,
    this.toPar,
  });

  static List<int?> _scores(dynamic v) {
    if (v is! List) return const [];
    return v.map((s) => (s as num?)?.toInt()).toList();
  }

  static List<int>? _ints(dynamic v) {
    if (v is! List) return null;
    final out = <int>[];
    for (final e in v) {
      final n = (e as num?)?.toInt();
      if (n == null) return null;
      out.add(n);
    }
    return out;
  }

  factory RoundSummary.fromJson(Map<String, dynamic> j) => RoundSummary(
        scorecardId: (j['scorecard_id'] as num).toInt(),
        kind: (j['kind'] ?? 'tournament').toString(),
        tournamentId: (j['tournament_id'] as num?)?.toInt(),
        tournamentName: j['tournament_name']?.toString(),
        roundNumber: (j['round_number'] as num?)?.toInt() ?? 1,
        label: j['label']?.toString(),
        course: (j['course'] ?? '').toString(),
        format: j['format']?.toString(),
        startsAt: j['starts_at']?.toString(),
        submittedAt: j['submitted_at']?.toString(),
        status: (j['status'] ?? '').toString(),
        witnessName: j['witness_name']?.toString(),
        holes: (j['holes'] as num?)?.toInt() ?? 18,
        scores: _scores(j['scores']),
        pars: _ints(j['pars']),
        total: (j['total'] as num?)?.toInt() ?? 0,
        toPar: (j['to_par'] as num?)?.toInt(),
      );

  bool get isTournament => kind == 'tournament';

  /// Display title: tournament name + round, or the casual label/course.
  String get title {
    if (isTournament) {
      final name = tournamentName ?? 'Tournament';
      return roundNumber > 1 ? '$name · Round $roundNumber' : name;
    }
    if (label != null && label!.isNotEmpty) return label!;
    return course.isNotEmpty ? course : 'Casual round';
  }

  /// Subtitle line: kind badge text + format for casual rounds.
  String get kindLabel {
    if (isTournament) return 'Tournament';
    final fmt = format;
    if (fmt != null && fmt.isNotEmpty && fmt != 'stroke') {
      return 'Casual · ${_formatName(fmt)}';
    }
    return 'Casual';
  }

  static String _formatName(String fmt) {
    switch (fmt) {
      case 'best_ball':
        return 'Best ball';
      case 'match_play':
        return 'Match play';
      case 'alt_shot':
        return 'Alt shot';
      default:
        return fmt;
    }
  }

  /// Holes actually played (non-null scores).
  int get thru => scores.where((s) => s != null).length;
}

/// One row of the tournament players list: an account with a Golf+
/// username, flagged registered or not for the tournament.
class TournamentPlayer {
  final String discordId;
  final String displayName;
  final String golfplusHandle;
  final bool registered;
  final String? registeredAt;

  const TournamentPlayer({
    required this.discordId,
    required this.displayName,
    required this.golfplusHandle,
    required this.registered,
    this.registeredAt,
  });

  factory TournamentPlayer.fromJson(Map<String, dynamic> j) =>
      TournamentPlayer(
        discordId: (j['discord_id'] ?? '').toString(),
        displayName: (j['display_name'] ?? '').toString(),
        golfplusHandle: (j['golfplus_handle'] ?? '').toString(),
        registered: j['registered'] == true,
        registeredAt: j['registered_at']?.toString(),
      );
}

class LeaderboardEntry {
  final Map<String, dynamic> raw;

  LeaderboardEntry(this.raw);

  dynamic operator [](String key) => raw[key];

  String get name {
    // Team formats: the team name (already handle-derived server-side).
    final teamName = (raw['team_name']?.toString() ?? '').trim();
    if (teamName.isNotEmpty) return teamName;
    // Handle-first display rule: Golf+ username only, never real names.
    final handle = (raw['golfplus_handle']?.toString() ?? '').trim();
    if (handle.isNotEmpty) return handle;
    return (raw['display_name'] ?? raw['name'] ?? raw['player'] ?? '?')
        .toString();
  }

  /// Discord id for a solo entry, or null for team entries (the
  /// name is a team name, not a player) and for entries without one
  /// — long-press profiles only open for real players.
  String? get discordId {
    final teamName = (raw['team_name']?.toString() ?? '').trim();
    if (teamName.isNotEmpty) return null;
    final id = (raw['discord_id'] ?? raw['player_discord_id'] ?? '')
        .toString()
        .trim();
    return id.isEmpty ? null : id;
  }

  /// Team members for team-format entries (handles), empty otherwise.
  List<String> get teamMembers {
    final members = raw['members'];
    if (members is! List) return const [];
    return members
        .whereType<Map<String, dynamic>>()
        .map((m) => ((m['golfplus_handle']?.toString() ?? '').trim().isNotEmpty
                ? m['golfplus_handle'].toString()
                : (m['display_name']?.toString() ?? '?').trim()))
        .toList();
  }
  String? get rank => raw['rank']?.toString();
  String? get total => raw['total']?.toString();
  String? get toPar => raw['to_par']?.toString() ?? raw['toPar']?.toString();

  /// Multi-round fields: how many rounds this entry has completed, out of
  /// the tournament's round count, plus the per-round breakdown.
  int? get roundsPlayed => (raw['rounds_played'] as num?)?.toInt();
  int? get numRounds => (raw['num_rounds'] as num?)?.toInt();
  List<Map<String, dynamic>> get roundBreakdown =>
      ((raw['rounds'] as List?) ?? [])
          .whereType<Map<String, dynamic>>()
          .toList(growable: false);

  /// Live scoring: the player/team is mid-round, with this many holes entered.
  bool get onCourse => raw['on_course'] == true;
  int? get thru => (raw['thru'] as num?)?.toInt();

  /// Card status: verified / pending / in_progress (may be absent on
  /// aggregate rows).
  String? get status => raw['status']?.toString();
  bool get isPending => status == 'pending';
}

/// Tournament leaderboard payload: ranked entries plus the DNF section
/// (players who missed a closed round).
class LeaderboardData {
  final List<LeaderboardEntry> entries;
  final List<LeaderboardEntry> dnf;

  const LeaderboardData({required this.entries, required this.dnf});
}

/// One row of the season points standings
/// (GET /api/seasons/standings -> standings[]).
class SeasonStandingEntry {
  final String discordId;
  final String displayName;
  final String? golfplusHandle;
  final int totalPoints;
  final int tournamentsPlayed;

  const SeasonStandingEntry({
    required this.discordId,
    required this.displayName,
    this.golfplusHandle,
    required this.totalPoints,
    required this.tournamentsPlayed,
  });

  factory SeasonStandingEntry.fromJson(Map<String, dynamic> json) {
    return SeasonStandingEntry(
      discordId: (json['discord_id'] ?? '').toString(),
      displayName:
          (json['display_name'] ?? json['name'] ?? '?').toString(),
      golfplusHandle: json['golfplus_handle']?.toString(),
      totalPoints: (json['total_points'] as num?)?.toInt() ?? 0,
      tournamentsPlayed:
          (json['tournaments_played'] as num?)?.toInt() ?? 0,
    );
  }
}

/// One season. Seasons run side by side; a tournament counts toward
/// exactly one (or none).
class Season {
  final int id;
  final String name;
  final String league;
  final String status; // 'active' | 'completed'
  final String? startDate; // YYYY-MM-DD or null
  final String? endDate; // YYYY-MM-DD or null
  final int tournamentCount;

  const Season({
    required this.id,
    required this.name,
    this.league = 'protour',
    required this.status,
    this.startDate,
    this.endDate,
    this.tournamentCount = 0,
  });

  bool get isActive => status == 'active';

  factory Season.fromJson(Map<String, dynamic> j) => Season(
        id: (j['id'] as num?)?.toInt() ?? 0,
        name: (j['name'] ?? 'Season').toString(),
        league: (j['league'] ?? 'protour').toString(),
        status: (j['status'] ?? 'active').toString(),
        startDate: j['start_date']?.toString(),
        endDate: j['end_date']?.toString(),
        tournamentCount: (j['tournament_count'] as num?)?.toInt() ?? 0,
      );
}

/// Season points standings: the active season's name plus ranked entries.
/// [SeasonStandings.empty] represents "no active season / no standings".
class SeasonStandings {
  final int? seasonId;
  final String seasonName;
  final String? seasonStartDate; // YYYY-MM-DD or null
  final String? seasonEndDate; // YYYY-MM-DD or null
  final List<SeasonStandingEntry> entries;

  const SeasonStandings({
    this.seasonId,
    required this.seasonName,
    required this.entries,
    this.seasonStartDate,
    this.seasonEndDate,
  });

  const SeasonStandings.empty()
      : seasonId = null,
        seasonName = '',
        seasonStartDate = null,
        seasonEndDate = null,
        entries = const [];
}

class PlayerMe {
  /// Cayden (Alumec) — the only person who may fully regenerate a
  /// trading card's rarity, foil and artwork (first regen
  /// each season free, additional ones charged, no cap — 2026-12-10
  /// 13:15 MST). The card is otherwise locked after mint, so the
  /// "Regenerate card" button is shown only when the viewer is him.
  static const String caydenDiscordId = '636300639814549513';

  final String discordId;
  final String displayName;
  final String? golfplusHandle;
  final String? timezone;
  final bool isCrew;
  final bool isAdmin;
  final bool canManageScores;

  /// Holds the Discord "Solo" role: may input their own witness for a
  /// solo tournament tee time (the witness must be crew).
  final bool isSolo;
  final bool statsPrivate;

  PlayerMe({
    required this.discordId,
    required this.displayName,
    this.golfplusHandle,
    this.timezone,
    this.isCrew = false,
    this.isAdmin = false,
    this.canManageScores = false,
    this.isSolo = false,
    this.statsPrivate = false,
  });

  factory PlayerMe.fromJson(Map<String, dynamic> j) => PlayerMe(
        discordId: j['discord_id'].toString(),
        displayName: (j['display_name'] ?? j['discord_id']).toString(),
        golfplusHandle: j['golfplus_handle']?.toString(),
        timezone: j['timezone']?.toString(),
        isCrew: j['is_crew'] == true,
        isAdmin: j['is_admin'] == true,
        canManageScores: j['can_manage_scores'] == true,
        isSolo: j['is_solo'] == true,
        statsPrivate: j['stats_private'] == true,
      );
}

/// A player row for the crew management admin list, from GET /api/admin/players.
class CrewPlayer {
  final String discordId;
  final String displayName;
  final String? golfplusHandle;
  final List<String> roles;
  final bool isLocal;
  final String? email;

  CrewPlayer({
    required this.discordId,
    required this.displayName,
    this.golfplusHandle,
    List<String>? roles,
    this.isLocal = false,
    this.email,
  }) : roles = roles ?? [];

  bool hasRole(String role) =>
      roles.any((r) => r.toLowerCase() == role.toLowerCase());

  factory CrewPlayer.fromJson(Map<String, dynamic> j) {
    final id = j['discord_id'].toString();
    return CrewPlayer(
      discordId: id,
      displayName: (j['display_name'] ?? j['discord_id']).toString(),
      golfplusHandle: j['golfplus_handle']?.toString(),
      roles: (j['roles'] as List? ?? [])
          .map((r) => r.toString())
          .toList(growable: false),
      isLocal: (j['is_local'] == true) || id.startsWith('local:'),
      email: j['email']?.toString(),
    );
  }
}

/// A Golf+ course with official hole-by-hole pars, from /api/courses.
class GolfCourse {
  final String name;
  final List<int> pars;

  GolfCourse({required this.name, required this.pars});

  int get parTotal => pars.fold(0, (a, b) => a + b);

  factory GolfCourse.fromJson(Map<String, dynamic> j) => GolfCourse(
        name: j['name'].toString(),
        pars: ((j['pars'] as List?) ?? [])
            .map((e) => (e as num).toInt())
            .toList(growable: false),
      );
}

/// A casual (non-tournament) tee time. Anyone can create one; anyone can
/// join any number of them — no one-round-per-player rule here.
class CasualTeeTime {
  final String id;
  final String creatorDiscordId;
  final String label;
  final String course;
  final String teePosition;
  final String pinPosition;
  final String windStrength;
  final String greenSpeed;
  final String startsAt;
  final int maxPlayers;
  final String notes;
  final String format; // stroke | best_ball | match_play | alt_shot
  final String? matchplayTeeTimeId;
  final String? altshotTeeTimeId;
  final List<int>? pars;
  final List<CasualPlayer> players;

  CasualTeeTime({
    required this.id,
    required this.creatorDiscordId,
    required this.label,
    required this.course,
    required this.teePosition,
    required this.pinPosition,
    required this.windStrength,
    required this.greenSpeed,
    required this.startsAt,
    required this.maxPlayers,
    required this.notes,
    this.format = 'stroke',
    this.matchplayTeeTimeId,
    this.altshotTeeTimeId,
    this.pars,
    required this.players,
  });

  factory CasualTeeTime.fromJson(Map<String, dynamic> j) => CasualTeeTime(
        id: j['id'].toString(),
        creatorDiscordId: (j['creator_discord_id'] ?? '').toString(),
        label: (j['label'] ?? '').toString(),
        course: (j['course'] ?? '').toString(),
        teePosition: (j['tee_position'] ?? 'middle').toString(),
        pinPosition: (j['pin_position'] ?? 'white').toString(),
        windStrength: (j['wind_strength'] ?? 'moderate').toString(),
        greenSpeed: (j['green_speed'] ?? 'pro').toString(),
        startsAt: (j['starts_at'] ?? '').toString(),
        maxPlayers: (j['max_players'] as num?)?.toInt() ?? 4,
        notes: (j['notes'] ?? '').toString(),
        format: (j['format'] ?? 'stroke').toString(),
        matchplayTeeTimeId: j['matchplay_tee_time_id']?.toString(),
        altshotTeeTimeId: j['altshot_tee_time_id']?.toString(),
        pars: (j['pars'] as String?)
            ?.split(',')
            .map((e) => int.tryParse(e.trim()))
            .whereType<int>()
            .toList(),
        players: ((j['players'] as List?) ?? [])
            .map((e) => CasualPlayer.fromJson(e as Map<String, dynamic>))
            .toList(),
      );

  bool isIn(String discordId) =>
      players.any((p) => p.discordId == discordId);

  bool get isFull => players.length >= maxPlayers;

  bool get isMatchPlay => format == 'match_play';
  bool get isAltShot => format == 'alt_shot';
  bool get usesScorecards => format == 'stroke' || format == 'best_ball';

  String get formatLabel {
    switch (format) {
      case 'best_ball':
        return 'Best Ball';
      case 'match_play':
        return 'Match Play';
      case 'alt_shot':
        return 'Alt-Shot';
      default:
        return 'Stroke';
    }
  }

  String get settingsSummary {
    final parts = <String>[
      '${_capWord(teePosition)} tees',
      '${_capWord(pinPosition)} pins',
      '${_capWord(windStrength)} wind',
      greenSpeed == 'veryfast' ? 'Very fast greens' : 'Pro greens',
    ];
    return parts.join(' · ');
  }
}

class CasualPlayer {
  final String discordId;
  final String displayName;
  final String? golfplusHandle;

  CasualPlayer(
      {required this.discordId, required this.displayName, this.golfplusHandle});

  factory CasualPlayer.fromJson(Map<String, dynamic> j) => CasualPlayer(
        discordId: j['discord_id'].toString(),
        displayName: (j['display_name'] ?? j['discord_id']).toString(),
        golfplusHandle: j['golfplus_handle']?.toString(),
      );

  String get handleName => golferDisplayName(displayName, golfplusHandle);
}

String _capWord(String s) =>
    s.isEmpty ? s : s[0].toUpperCase() + s.substring(1);

/// Match-play: 2-sided tee times, single (1v1) or best-ball (2-4 per side).
/// Scoring is hole-by-hole: +1 = side 1 wins the hole, -1 = side 2 wins,
/// 0 = halved, null = unplayed. The server computes lead/played/remaining
/// and the result text ("3&2", "Dormie", "All Square", "2 UP").
class MatchPlayScore {
  final List<int?> holeResults;
  final int lead;
  final int played;
  final int remaining;
  final String status; // in_progress | completed
  final int? winnerSide;
  final String? resultText;
  final String liveText;
  final String submittedBy;
  final String submittedAt;

  MatchPlayScore({
    required this.holeResults,
    required this.lead,
    required this.played,
    required this.remaining,
    required this.status,
    this.winnerSide,
    this.resultText,
    required this.liveText,
    required this.submittedBy,
    required this.submittedAt,
  });

  factory MatchPlayScore.fromJson(Map<String, dynamic> j) =>
      MatchPlayScore(
        holeResults: ((j['hole_results'] as List?) ?? [])
            .map((e) => e == null ? null : (e as num).toInt())
            .toList(),
        lead: (j['lead'] as num?)?.toInt() ?? 0,
        played: (j['played'] as num?)?.toInt() ?? 0,
        remaining: (j['remaining'] as num?)?.toInt() ?? 18,
        status: (j['status'] ?? 'in_progress').toString(),
        winnerSide: (j['winner_side'] as num?)?.toInt(),
        resultText: j['result_text']?.toString(),
        liveText: (j['live_text'] ?? '').toString(),
        submittedBy: (j['submitted_by'] ?? '').toString(),
        submittedAt: (j['submitted_at'] ?? '').toString(),
      );

  bool get isCompleted => status == 'completed';

  String get thruLine => played == 0 ? '' : 'thru $played';
}

class MatchPlaySide {
  final String id;
  final int sideNumber;
  final List<String> memberDiscordIds;
  final List<String> memberNames;
  final List<RosterMember> members;
  final int size;
  final String displayName;

  MatchPlaySide({
    required this.id,
    required this.sideNumber,
    required this.memberDiscordIds,
    required this.memberNames,
    required this.members,
    required this.size,
    required this.displayName,
  });

  factory MatchPlaySide.fromJson(Map<String, dynamic> j) => MatchPlaySide(
        id: j['id'].toString(),
        sideNumber: (j['side_number'] as num?)?.toInt() ?? 1,
        memberDiscordIds: ((j['member_discord_ids'] as List?) ?? [])
            .map((e) => e.toString())
            .toList(),
        memberNames: ((j['member_names'] as List?) ?? [])
            .map((e) => e.toString())
            .toList(),
        members: ((j['members'] as List?) ?? [])
            .whereType<Map<String, dynamic>>()
            .map(RosterMember.fromJson)
            .toList(),
        size: (j['size'] as num?)?.toInt() ?? 0,
        displayName: (j['display_name'] ?? '').toString(),
      );

  bool isMember(String discordId) => memberDiscordIds.contains(discordId);

  /// Side label recomposed from Golf+ handles (handle-first display rule).
  /// Falls back to the server-composed label when structured members are
  /// absent (older servers).
  String get handleLabel => members.isEmpty
      ? displayName
      : members.map((m) => m.handleName).join(' & ');
}

class MatchPlayTeeTime {
  final String id;
  final String creatorDiscordId;
  final String label;
  final String course;
  final List<int> pars;
  final String teePosition;
  final String pinPosition;
  final String windStrength;
  final String greenSpeed;
  final String startsAt;
  final String format; // single | bestball
  final int teamSize;
  final int sideCap;
  final String notes;
  final String createdAt;
  final List<MatchPlaySide> sides;
  final bool bothFull;
  final MatchPlayScore? score;

  MatchPlayTeeTime({
    required this.id,
    required this.creatorDiscordId,
    required this.label,
    required this.course,
    required this.pars,
    required this.teePosition,
    required this.pinPosition,
    required this.windStrength,
    required this.greenSpeed,
    required this.startsAt,
    required this.format,
    required this.teamSize,
    required this.sideCap,
    required this.notes,
    required this.createdAt,
    required this.sides,
    required this.bothFull,
    this.score,
  });

  factory MatchPlayTeeTime.fromJson(Map<String, dynamic> j) =>
      MatchPlayTeeTime(
        id: j['id'].toString(),
        creatorDiscordId: (j['creator_discord_id'] ?? '').toString(),
        label: (j['label'] ?? '').toString(),
        course: (j['course'] ?? '').toString(),
        pars: ((j['pars'] ?? '').toString().split(','))
            .map((e) => int.tryParse(e.trim()) ?? 4)
            .toList(),
        teePosition: (j['tee_position'] ?? 'back').toString(),
        pinPosition: (j['pin_position'] ?? 'black').toString(),
        windStrength: (j['wind_strength'] ?? 'moderate').toString(),
        greenSpeed: (j['green_speed'] ?? 'pro').toString(),
        startsAt: (j['starts_at'] ?? '').toString(),
        format: (j['format'] ?? 'single').toString(),
        teamSize: (j['team_size'] as num?)?.toInt() ?? 1,
        sideCap: (j['side_cap'] as num?)?.toInt() ?? 1,
        notes: (j['notes'] ?? '').toString(),
        createdAt: (j['created_at'] ?? '').toString(),
        sides: ((j['sides'] as List?) ?? [])
            .map((e) => MatchPlaySide.fromJson(e as Map<String, dynamic>))
            .toList(),
        bothFull: j['both_full'] == true,
        score: j['score'] == null
            ? null
            : MatchPlayScore.fromJson(j['score'] as Map<String, dynamic>),
      );

  bool get isSingle => format == 'single';

  MatchPlaySide? mySide(String discordId) {
    for (final s in sides) {
      if (s.isMember(discordId)) return s;
    }
    return null;
  }

  bool get canScore => bothFull;

  String get settingsSummary {
    final parts = <String>[
      '${_capWord(teePosition)} tees',
      '${_capWord(pinPosition)} pins',
      '${_capWord(windStrength)} wind',
      greenSpeed == 'veryfast' ? 'Very fast greens' : 'Pro greens',
    ];
    return parts.join(' · ');
  }

  String get formatSummary =>
      isSingle ? 'Single match play' : 'Best-ball · $teamSize per side';
}

/// Per-player match-play record: wins, losses, ties for one course + setup.
class MatchPlayRecord {
  final String discordId;
  final String playerName;
  final String? golfplusHandle;
  final int wins;
  final int losses;
  final int ties;

  MatchPlayRecord({
    required this.discordId,
    required this.playerName,
    this.golfplusHandle,
    required this.wins,
    required this.losses,
    required this.ties,
  });

  factory MatchPlayRecord.fromJson(Map<String, dynamic> j) =>
      MatchPlayRecord(
        discordId: j['discord_id'].toString(),
        playerName: (j['player_name'] ?? j['discord_id']).toString(),
        golfplusHandle: j['golfplus_handle']?.toString(),
        wins: (j['wins'] as num?)?.toInt() ?? 0,
        losses: (j['losses'] as num?)?.toInt() ?? 0,
        ties: (j['ties'] as num?)?.toInt() ?? 0,
      );

  String get handleName => golferDisplayName(playerName, golfplusHandle);

  String get recordLine => '$wins–$losses–$ties';

  int get played => wins + losses + ties;

  double get winPct => played == 0 ? 0.0 : wins / played;

  String get winPctLine => '${(winPct * 100).toStringAsFixed(1)}%';
}

/// each team is one registered player plus an optional partner name. Scores
/// are submitted once per team (not live); a team needs both players attached
/// to submit to the per-course record leaderboard.
class AltShotScore {
  final List<int> holes;
  final int total;
  final String submittedAt;

  AltShotScore(
      {required this.holes, required this.total, required this.submittedAt});

  factory AltShotScore.fromJson(Map<String, dynamic> j) => AltShotScore(
        holes: ((j['holes'] as List?) ?? [])
            .map((e) => (e as num).toInt())
            .toList(),
        total: (j['total'] as num).toInt(),
        submittedAt: (j['submitted_at'] ?? '').toString(),
      );
}

class AltShotTeam {
  final String id;
  final String player1DiscordId;
  final String player1Name;
  final List<String> playerNames;
  final List<String> memberDiscordIds;
  final List<RosterMember> members;
  final int teamSize;
  final String displayName;
  final int teamNumber;
  final AltShotScore? score;

  AltShotTeam({
    required this.id,
    required this.player1DiscordId,
    required this.player1Name,
    required this.playerNames,
    required this.memberDiscordIds,
    required this.members,
    required this.teamSize,
    required this.displayName,
    this.teamNumber = 1,
    this.score,
  });

  factory AltShotTeam.fromJson(Map<String, dynamic> j) => AltShotTeam(
        id: j['id'].toString(),
        player1DiscordId: (j['player1_discord_id'] ?? '').toString(),
        player1Name: (j['player1_name'] ?? '').toString(),
        playerNames: ((j['player_names'] as List?) ?? [])
            .map((e) => e.toString())
            .toList(),
        memberDiscordIds: ((j['member_discord_ids'] as List?) ?? [])
            .map((e) => e.toString())
            .toList(),
        members: ((j['members'] as List?) ?? [])
            .whereType<Map<String, dynamic>>()
            .map(RosterMember.fromJson)
            .toList(),
        teamSize: (j['team_size'] as num?)?.toInt() ?? 1,
        displayName: (j['display_name'] ?? '').toString(),
        teamNumber: (j['team_number'] as num?)?.toInt() ?? 1,
        score: j['score'] == null
            ? null
            : AltShotScore.fromJson(j['score'] as Map<String, dynamic>),
      );

  /// A team needs at least 2 players to submit a score to the records.
  bool get canSubmit => teamSize >= 2;

  bool isMember(String discordId) => memberDiscordIds.contains(discordId);

  /// Display names with the handle-first rule: registered members show
  /// their Golf+ username; typed-in extras (1-team legacy) show as-is.
  /// The first memberDiscordIds.length entries of playerNames correspond
  /// to members in order.
  List<String> get handleNames {
    final out = <String>[];
    for (var i = 0; i < playerNames.length; i++) {
      out.add(i < members.length ? members[i].handleName : playerNames[i]);
    }
    return out;
  }

  /// Subtitle line: every player on the team.
  String get playersLine => handleNames.join(' · ');
}

class AltShotTeeTime {
  final String id;
  final String creatorDiscordId;
  final String label;
  final String course;
  final List<int> pars;
  final String teePosition;
  final String pinPosition;
  final String windStrength;
  final String greenSpeed;
  final String startsAt;
  final int maxTeams;
  final int? teamSize;
  final String notes;
  final List<AltShotTeam> teams;

  AltShotTeeTime({
    required this.id,
    required this.creatorDiscordId,
    required this.label,
    required this.course,
    required this.pars,
    required this.teePosition,
    required this.pinPosition,
    required this.windStrength,
    required this.greenSpeed,
    required this.startsAt,
    required this.maxTeams,
    this.teamSize,
    required this.notes,
    required this.teams,
  });

  factory AltShotTeeTime.fromJson(Map<String, dynamic> j) => AltShotTeeTime(
        id: j['id'].toString(),
        creatorDiscordId: (j['creator_discord_id'] ?? '').toString(),
        label: (j['label'] ?? '').toString(),
        course: (j['course'] ?? '').toString(),
        pars: ((j['pars'] ?? '').toString().split(','))
            .map((e) => int.tryParse(e.trim()) ?? 4)
            .toList(),
        teePosition: (j['tee_position'] ?? 'middle').toString(),
        pinPosition: (j['pin_position'] ?? 'white').toString(),
        windStrength: (j['wind_strength'] ?? 'moderate').toString(),
        greenSpeed: (j['green_speed'] ?? 'pro').toString(),
        startsAt: (j['starts_at'] ?? '').toString(),
        maxTeams: (j['max_teams'] as num?)?.toInt() ?? 2,
        teamSize: (j['team_size'] as num?)?.toInt(),
        notes: (j['notes'] ?? '').toString(),
        teams: ((j['teams'] as List?) ?? [])
            .map((e) => AltShotTeam.fromJson(e as Map<String, dynamic>))
            .toList(),
      );

  bool get isFull {
    if (isOneTeam) {
      return teams.isNotEmpty && teams.first.teamSize >= (teamSize ?? 99);
    }
    if (isFixedTwoTeam) {
      return teams.length == 2 &&
          teams.every((t) => t.teamSize >= (teamSize ?? 99));
    }
    return teams.length >= maxTeams;
  }

  /// 1-team fixed-roster mode: the single team has a set roster size.
  bool get isOneTeam => maxTeams == 1 && teamSize != null;

  /// Fixed 2-team mode: two pre-created teams with the same roster size;
  /// registered players only, creator starts on Team 1.
  bool get isFixedTwoTeam => maxTeams == 2 && teamSize != null;

  /// Legacy 2-team tee times created before team_size became mandatory:
  /// joining creates your own team.
  bool get isLegacyFlexible => maxTeams == 2 && teamSize == null;

  /// Old name for 1-team mode, kept for existing call sites.
  bool get isFixedRoster => isOneTeam;

  /// Whether [team]'s score may be submitted: 1-team mode needs the single
  /// roster full; fixed 2-team mode needs BOTH teams full; legacy flexible
  /// teams need at least 2 players.
  bool canSubmitScore(AltShotTeam team) {
    if (isOneTeam) return team.teamSize == teamSize;
    if (isFixedTwoTeam) {
      return teams.length == 2 &&
          teams.every((t) => t.teamSize == teamSize);
    }
    return team.canSubmit;
  }

  /// Any submitted score in this tee time (locks team membership).
  bool get anyScoreSubmitted => teams.any((t) => t.score != null);

  AltShotTeam? teamByNumber(int n) {
    for (final t in teams) {
      if (t.teamNumber == n) return t;
    }
    return null;
  }

  AltShotTeam? myTeam(String discordId) {
    for (final t in teams) {
      if (t.memberDiscordIds.contains(discordId)) return t;
    }
    return null;
  }

  String get settingsSummary {
    final parts = <String>[
      '${_capWord(teePosition)} tees',
      '${_capWord(pinPosition)} pins',
      '${_capWord(windStrength)} wind',
      greenSpeed == 'veryfast' ? 'Very fast greens' : 'Pro greens',
    ];
    return parts.join(' · ');
  }
}

class AltShotRecord {
  final String teamDisplay;
  final List<String> playerNames;
  final List<RosterMember> players;
  final int teamSize;
  final int total;
  final int? toPar;
  final List<int> holes;
  final List<int> pars;
  final String teeTimeLabel;
  final String teePosition;
  final String pinPosition;
  final String windStrength;
  final String greenSpeed;
  final String submittedAt;

  AltShotRecord({
    required this.teamDisplay,
    required this.playerNames,
    required this.players,
    required this.teamSize,
    required this.total,
    this.toPar,
    required this.holes,
    required this.pars,
    required this.teeTimeLabel,
    required this.teePosition,
    required this.pinPosition,
    required this.windStrength,
    required this.greenSpeed,
    required this.submittedAt,
  });

  factory AltShotRecord.fromJson(Map<String, dynamic> j) => AltShotRecord(
        teamDisplay: (j['team_display'] ?? '').toString(),
        playerNames: ((j['player_names'] as List?) ?? [])
            .map((e) => e.toString())
            .toList(),
        players: ((j['players'] as List?) ?? [])
            .whereType<Map<String, dynamic>>()
            .map(RosterMember.fromJson)
            .toList(),
        teamSize: (j['team_size'] as num?)?.toInt() ?? 2,
        total: (j['total'] as num).toInt(),
        toPar: (j['to_par'] as num?)?.toInt(),
        holes: _csvInts(j['holes']),
        pars: _csvInts(j['pars']),
        teeTimeLabel: (j['tee_time_label'] ?? '').toString(),
        teePosition: (j['tee_position'] ?? '').toString(),
        pinPosition: (j['pin_position'] ?? '').toString(),
        windStrength: (j['wind_strength'] ?? '').toString(),
        greenSpeed: (j['green_speed'] ?? '').toString(),
        submittedAt: (j['submitted_at'] ?? '').toString(),
      );

  /// Subtitle: every player on the team, Golf+ usernames first.
  String get playersLine => (players.isNotEmpty
          ? players.map((p) => p.handleName)
          : playerNames)
      .join(' · ');

  /// Title: roster recomposed from Golf+ usernames (' & ' separated,
  /// matching the old teamDisplay shape).
  String get handleTitle => (players.isNotEmpty
          ? players.map((p) => p.handleName)
          : playerNames)
      .join(' & ');

  String get settingsSummary {
    final parts = <String>[
      '${_capWord(teePosition)} tees',
      '${_capWord(pinPosition)} pins',
      '${_capWord(windStrength)} wind',
      greenSpeed == 'veryfast' ? 'Very fast greens' : 'Pro greens',
    ];
    return parts.join(' · ');
  }

  String get scoreLine {
    if (toPar == null) return '$total';
    if (toPar == 0) return '$total (E)';
    return '$total (${toPar! > 0 ? '+' : ''}$toPar)';
  }
}

/// Best submitted alt-shot record for one course, from the batched
/// /api/altshot-records/summary lookup used by the tee-time course picker.
class AltShotCourseRecord {
  final String course;
  final int total;
  final int? toPar;
  final String teamDisplay;
  final List<RosterMember> players;

  AltShotCourseRecord({
    required this.course,
    required this.total,
    this.toPar,
    required this.teamDisplay,
    required this.players,
  });

  factory AltShotCourseRecord.fromJson(Map<String, dynamic> j) =>
      AltShotCourseRecord(
        course: (j['course'] ?? '').toString(),
        total: (j['total'] as num).toInt(),
        toPar: (j['to_par'] as num?)?.toInt(),
        teamDisplay: (j['team_display'] ?? '').toString(),
        players: ((j['players'] as List?) ?? [])
            .whereType<Map<String, dynamic>>()
            .map(RosterMember.fromJson)
            .toList(),
      );

  /// Record holders recomposed from Golf+ usernames.
  String get holderLine => players.isNotEmpty
      ? players.map((p) => p.handleName).join(' & ')
      : teamDisplay;

  /// "68 (-4) · Aces" — same score formatting as [AltShotRecord.scoreLine].
  String get recordLine {
    final score = toPar == null
        ? '$total'
        : (toPar == 0
            ? '$total (E)'
            : '$total (${toPar! > 0 ? '+' : ''}$toPar)');
    return '$score · $holderLine';
  }
}

/// GGA trading card (Cayden, 2026-12-09) — one per player per card-season,
/// minted from the gate profile, stats snapshotted from Golf+ at mint time.
/// JSON shape is the API's `card_to_json` row: stats / featured /
/// avatar_traits are the decoded JSON columns. Every stats field may be
/// null, especially on partial snapshots (Golf+ unreachable at mint time),
/// so parsing here is fully defensive — a missing field is null, never a
/// crash.
class TradingCard {
  final int? id;
  final String guildId;
  final String discordId;
  final String golfplusUsername;
  final String cardSeason;
  final String serial;
  final String rarity;

  /// Base rarity from results (Common/Uncommon/Rare/Epic/Legendary),
  /// before the foil blend. [rarity] is the DISPLAYED (blended)
  /// rarity — base + foil tier, capped at Mythic (Cayden,
  /// 2026-12-10 23:49 MST). Defaults to [rarity] when the server
  /// does not send base_rarity.
  final String baseRarity;
  final String edition;
  final String? mintedAt;
  final String? updatedAt;
  final CardStats? stats;
  final FeaturedRound? featured;
  final AvatarTraits avatarTraits;

  /// Portrait feature set chosen AT RANDOM at mint time (hair, cap,
  /// jersey, facial hair, expression, background, pose) — the face
  /// source when the player opted out of a card photo. Null on cards
  /// minted before it existed. The seeded avatar_traits are legacy
  /// for faces (Cayden, 2026-12-09) and no longer drive the avatar.
  final AvatarTraits? avatarFeatures;

  /// True when the player has a card photo on file (likeness
  /// reference only — the photo itself is never shown on the card).
  final bool hasCardPhoto;

  /// Where the likeness reference on file came from: 'upload' (the
  /// player took a photo) or 'golfplus' (their Golf+ avatar photo,
  /// pulled from their verified Golf+ account — that is what makes
  /// it "of them", Cayden 2026-12-09). Null when no reference is on
  /// file. The reference itself is never shown on the card.
  final String? avatarSource;

  /// Bundled generated portrait asset (e.g.
  /// `assets/avatars/777.webp`), or null when the
  /// player has no portrait yet — then the card shows the
  /// trait-drawn placeholder instead. Set by the API
  /// (`avatar_asset` on the card JSON, see bot/src/cards.py).
  /// A placed portrait ALWAYS wins over a generated one (below).
  final String? avatarAsset;

  /// URL path to the server-generated portrait (e.g.
  /// `/api/players/<discord_id>/card/portrait`), or null when no
  /// generated portrait exists. Fetched with auth (see
  /// ApiClient.fetchCardPortrait) — never hotlinked raw, and never
  /// shown when a placed portrait ([avatarAsset]) exists.
  final String? avatarUrl;

  /// True when the card's portrait is a placed bundled asset
  /// (Cayden, 2026-12-09): it is never
  /// regenerated, and a saved likeness never generates for this
  /// player. The Profile photo section shows the placed note
  /// when this is true and a photo is on file.
  final bool placed;

  /// Portrait generation state from the card JSON
  /// (`portrait_status`): "pending" | "ready" | "failed" | "none".
  /// Null on older API responses that predate portrait automation.
  final String? portraitStatus;

  /// Version of the server-generated portrait, from the card JSON
  /// (`portrait_version`, Cayden 2026-12-10 — Baron): the generated
  /// portrait row's `updated_at`, so a void/regenerate moves it even
  /// though the card's `updated_at` does not. The widget uses this as
  /// its portrait cache-buster, falling back to [updatedAt] when
  /// there is no generated portrait (placed/stash/placeholder).
  /// Null when no generated portrait is ready.
  final String? portraitVersion;

  /// When a new portrait is next allowed, from the card JSON
  /// (`next_portrait_eligible_at`, Cayden 2026-12-09 — portrait
  /// rules): an ISO datetime when the portrait is time-locked
  /// (grace regens used / 8-month cooldown), else null. The
  /// Profile photo section shows "Your portrait is set until
  /// `<date>`" when this is set.
  final DateTime? nextPortraitEligibleAt;

  /// Why a new portrait is currently locked, from the card JSON
  /// (`portrait_lock_reason`): 'grace_regens_used' | 'cooldown' |
  /// 'needs_new_photo' | 'golfplus_blocked' | 'placed_portrait' |
  /// null when a generation is allowed now.
  final String? portraitLockReason;

  /// Cost of a Cayden-only full card regeneration, in Wallet
  /// credits, from the card JSON (`regen_cost_credits`, Cayden
  /// 2026-12-10 12:07 MST): 0 for now — free — server-driven so
  /// raising it later is one constant on the server. Shown in the
  /// regen confirmation dialog; defaults to 0 on older responses.
  final int regenCostCredits;

  /// Cost of a player card re-pull, in Wallet credits, from the
  /// card JSON (`repull_cost_credits`, Cayden 2026-12-10 10:19
  /// MST): 0 for now — free — server-driven so raising it later is
  /// one constant on the server. Shown in the re-pull confirmation
  /// dialog; defaults to 0 on older responses. A different cost
  /// from the Cayden-only regen.
  final int repullCostCredits;

  /// Free card re-pulls remaining, from the card JSON
  /// (`free_repulls_available`, Cayden 2026-12-10 10:39 MST): 1
  /// free re-roll per tournament the player is registered in,
  /// no stacking — an unused grant expires when its tournament
  /// ends. The Profile dialog says "free" when this is above 0,
  /// otherwise it shows the re-pull cost. Defaults to 0 on older
  /// responses (and on other players' cards, where it is not
  /// shown).
  final int freeRepullsAvailable;

  /// Foil tier (Cayden, 2026-12-10 14:41 MST; restyled
  /// 2026-12-11): 0 = no foil, 1 = neutral glossy shine
  /// (headshot), 2 = the same glossy foil plus a white
  /// golf-ball border (headshot, no full art), 3 = full-art
  /// rainbow foil, 4 = full art with full textures, a gold
  /// dimpled border and purple-and-gold foil.
  /// Uncommon cards never foil. Purely visual: the widget adds
  /// the shine, border and nameplate (and the full-art layout
  /// at Tier 3+); it never changes stats or serial, and
  /// existing portraits are not regenerated for a restyle.
  /// Defaults to 0 on older responses.
  final int foilTier;

  /// Hide-my-stats (Cayden, 2026-12-09): true when the owner hid
  /// the BACK of their card from other players. The front — avatar,
  /// wins, handicap, rarity, the card itself — is always visible.
  /// This is the owner's own flag (only meaningful on your own card).
  final bool hideStats;

  /// True when THIS response had the back-stats omitted — i.e. you
  /// are viewing someone else's card and they hid their stats.
  /// The front is always present; the back shows a hidden message.
  final bool statsHidden;

  /// True when this JSON is a frozen Card Vault snapshot chosen for
  /// display, rather than the live card underneath it. The card art,
  /// stats, rarity, foil and [portraitStatus] are then the snapshot's;
  /// account controls (costs, free re-pulls, privacy, portrait rules)
  /// are overlaid from the live card by the server.
  final bool isVaultCard;

  /// Vault entry this snapshot came from, when [isVaultCard].
  final int? vaultEntryId;

  /// How the displayed snapshot entered the Vault (for example a
  /// manual save or a re-pull), when [isVaultCard]. Retention
  /// labels come from [vaultRetentionReasons] when the server
  /// sends them; this is the older-server fallback.
  final String? vaultSource;

  /// Why the Vault keeps the displayed snapshot: `collection`
  /// and/or `manual`, in that order. Empty on older responses
  /// and on live cards. Retired reasons are dropped rather than
  /// shown as labels that are no longer true.
  final List<String> vaultRetentionReasons;

  /// True when the owner saved the displayed snapshot themselves.
  /// False on older responses.
  final bool vaultIsManual;

  /// Pull artwork on the LIVE card, when known: `normal`,
  /// `full_art` or `championship`. Null when unknown (including
  /// older responses); a normal photo portrait by itself never
  /// invents a collection combination here.
  final String? artworkKind;

  /// Exact full-art or championship scene on the live card, when
  /// it has one.
  final String? artworkScene;

  /// Server key for the live card's collection combination, when
  /// known.
  final String? combinationKey;

  /// Artwork kind frozen on the displayed Vault snapshot. Null is
  /// a legacy unknown, not normal artwork.
  final String? vaultArtworkKind;

  /// Exact scene frozen on the displayed Vault snapshot, if any.
  final String? vaultArtworkScene;

  /// Collection combination frozen on the displayed snapshot, if
  /// known.
  final String? vaultCombinationKey;

  /// When the displayed snapshot was pulled (ISO string), when
  /// the server knows. Null on older responses.
  final String? vaultPulledAt;

  /// Pack tier that produced the displayed snapshot, when known.
  final String? vaultPackTier;

  /// When the displayed snapshot was saved to the Vault (ISO string).
  final String? vaultSavedAt;

  /// The owner's selected Vault entry, or null when their live card
  /// is displayed. This can also be present on a live-card response
  /// (for example a re-pull reveal) to say a selection is preserved.
  final int? displayedVaultId;

  /// Portrait state of the LIVE card underneath a displayed Vault
  /// snapshot. Controls and polling use this when present; the card
  /// widget itself keeps using the displayed [portraitStatus], so a
  /// frozen portrait never changes just because the live one is
  /// generating.
  final String? livePortraitStatus;

  const TradingCard({
    this.id,
    required this.guildId,
    required this.discordId,
    required this.golfplusUsername,
    required this.cardSeason,
    required this.serial,
    required this.rarity,
    String? baseRarity,
    required this.edition,
    this.mintedAt,
    this.updatedAt,
    this.stats,
    this.featured,
    required this.avatarTraits,
    this.avatarAsset,
    this.placed = false,
    this.avatarUrl,
    this.portraitStatus,
    this.portraitVersion,
    this.nextPortraitEligibleAt,
    this.portraitLockReason,
    this.avatarFeatures,
    this.hasCardPhoto = false,
    this.avatarSource,
    this.regenCostCredits = 0,
    this.repullCostCredits = 0,
    this.freeRepullsAvailable = 0,
    this.foilTier = 0,
    this.hideStats = false,
    this.statsHidden = false,
    this.isVaultCard = false,
    this.vaultEntryId,
    this.vaultSource,
    this.vaultRetentionReasons = const [],
    this.vaultIsManual = false,
    this.artworkKind,
    this.artworkScene,
    this.combinationKey,
    this.vaultArtworkKind,
    this.vaultArtworkScene,
    this.vaultCombinationKey,
    this.vaultPulledAt,
    this.vaultPackTier,
    this.vaultSavedAt,
    this.displayedVaultId,
    this.livePortraitStatus,
  }) : baseRarity = baseRarity ?? rarity;

  factory TradingCard.fromJson(Map<String, dynamic> j) {
    final statsRaw = j['stats'];
    final featuredRaw = j['featured'];
    final traitsRaw = j['avatar_traits'];
    final featuresRaw = j['avatar_features'];
    return TradingCard(
      id: (j['id'] as num?)?.toInt(),
      guildId: (j['guild_id'] ?? '').toString(),
      discordId: (j['discord_id'] ?? '').toString(),
      golfplusUsername: (j['golfplus_username'] ?? '').toString(),
      cardSeason: (j['card_season'] ?? 'S1').toString(),
      serial: (j['serial'] ?? '').toString(),
      rarity: (j['rarity'] ?? 'common').toString().toLowerCase(),
      baseRarity: (j['base_rarity'] as String?)?.toLowerCase(),
      edition: (j['edition'] ?? '1/1').toString(),
      mintedAt: j['minted_at']?.toString(),
      updatedAt: j['updated_at']?.toString(),
      stats: statsRaw is Map<String, dynamic>
          ? CardStats.fromJson(statsRaw)
          : null,
      featured: featuredRaw is Map<String, dynamic>
          ? FeaturedRound.fromJson(featuredRaw)
          : null,
      avatarTraits: traitsRaw is Map<String, dynamic>
          ? AvatarTraits.fromJson(traitsRaw)
          : const AvatarTraits(),
      avatarAsset: (j['avatar_asset'] as String?)?.trim().isNotEmpty == true
          ? (j['avatar_asset'] as String).trim()
          : null,
      placed: j['placed'] == true,
      avatarUrl: (j['avatar_url'] as String?)?.trim().isNotEmpty == true
          ? (j['avatar_url'] as String).trim()
          : null,
      portraitStatus:
          (j['portrait_status'] as String?)?.trim().isNotEmpty == true
              ? (j['portrait_status'] as String).trim().toLowerCase()
              : null,
      portraitVersion:
          (j['portrait_version'] as String?)?.trim().isNotEmpty == true
              ? (j['portrait_version'] as String).trim()
              : null,
      nextPortraitEligibleAt:
          DateTime.tryParse(j['next_portrait_eligible_at']?.toString() ?? ''),
      portraitLockReason:
          (j['portrait_lock_reason'] as String?)?.trim().isNotEmpty == true
              ? (j['portrait_lock_reason'] as String).trim().toLowerCase()
              : null,
      avatarFeatures: featuresRaw is Map<String, dynamic>
          ? AvatarTraits.fromJson(featuresRaw)
          : null,
      hasCardPhoto: j['has_card_photo'] == true,
      avatarSource:
          (j['avatar_source'] as String?)?.trim().isNotEmpty == true
              ? (j['avatar_source'] as String).trim()
              : null,
      regenCostCredits: (j['regen_cost_credits'] as num?)?.toInt() ?? 0,
      repullCostCredits: (j['repull_cost_credits'] as num?)?.toInt() ?? 0,
      freeRepullsAvailable:
          (j['free_repulls_available'] as num?)?.toInt() ?? 0,
      foilTier: (j['foil_tier'] as num?)?.toInt() ?? 0,
      hideStats: j['hide_stats'] == true,
      statsHidden: j['stats_hidden'] == true,
      isVaultCard: j['is_vault_card'] == true,
      vaultEntryId: (j['vault_entry_id'] as num?)?.toInt(),
      vaultSource: (j['vault_source'] as String?)?.trim().isNotEmpty == true
          ? (j['vault_source'] as String).trim()
          : null,
      vaultRetentionReasons:
          parseCardVaultRetentionReasons(j['vault_retention_reasons']),
      vaultIsManual: j['vault_is_manual'] == true,
      artworkKind: parseCardArtworkKind(j['artwork_kind']),
      artworkScene: _nonEmptyString(j['artwork_scene']),
      combinationKey: _nonEmptyString(j['combination_key']),
      vaultArtworkKind: parseCardArtworkKind(j['vault_artwork_kind']),
      vaultArtworkScene: _nonEmptyString(j['vault_artwork_scene']),
      vaultCombinationKey: _nonEmptyString(j['vault_combination_key']),
      vaultPulledAt: j['vault_pulled_at']?.toString(),
      vaultPackTier:
          (j['vault_pack_tier'] as String?)?.trim().isNotEmpty == true
              ? (j['vault_pack_tier'] as String).trim().toLowerCase()
              : null,
      vaultSavedAt: j['vault_saved_at']?.toString(),
      displayedVaultId: (j['displayed_vault_id'] as num?)?.toInt(),
      livePortraitStatus:
          (j['live_portrait_status'] as String?)?.trim().isNotEmpty == true
              ? (j['live_portrait_status'] as String).trim().toLowerCase()
              : null,
    );
  }

  /// "S1" -> "SEASON 1"; anything unparseable falls back to the raw value.
  String get seasonLabel {
    final m = RegExp(r'^S(\d+)$').firstMatch(cardSeason.trim());
    if (m != null) return 'SEASON ${m.group(1)}';
    return cardSeason.toUpperCase();
  }

  /// Uppercase rarity label for the badge: "RARE".
  String get rarityLabel => rarity.toUpperCase();

  bool get isPartial => stats?.partial ?? true;

  /// True when a generated portrait is ready to show: the server has
  /// a portrait at [avatarUrl] and says it is ready. A placed
  /// portrait ([avatarAsset]) still wins — the widget checks that
  /// first, so this getter alone never overrides one.
  bool get portraitReady =>
      avatarUrl != null && portraitStatus == 'ready';

  /// True while the server is still generating the portrait — the
  /// card keeps showing the stash avatar / placeholder meanwhile.
  bool get portraitPending => portraitStatus == 'pending';

  /// Portrait status for live-card controls: the live card's status
  /// when the server sent one, otherwise this card's own status
  /// (older responses, and ordinary live cards).
  String? get controlPortraitStatus => livePortraitStatus ?? portraitStatus;

  /// True while the LIVE portrait is generating, even when a frozen
  /// Vault card is on display. Screens poll on this, not
  /// [portraitPending].
  bool get livePortraitPending => controlPortraitStatus == 'pending';

  /// True when the LIVE portrait is ready (crew void visibility),
  /// regardless of the frozen displayed snapshot's portrait.
  bool get livePortraitReady => controlPortraitStatus == 'ready';

  /// True when a new portrait is time-locked (grace regens used /
  /// 8-month cooldown): the next one is allowed at
  /// [nextPortraitEligibleAt]. The Profile photo section shows
  /// 'Your portrait is set until' plus the date in this state.
  bool get portraitLocked => nextPortraitEligibleAt != null;
}

/// Every retention reason the server can send, in display order:
/// the automatic collection copy first, then the owner's own save.
const cardVaultRetentionOrder = ['collection', 'manual'];

/// Combinations in one season's collection.
const cardVaultCollectionTotal = 118;

String? _nonEmptyString(Object? raw) {
  if (raw is! String) return null;
  final value = raw.trim();
  return value.isEmpty ? null : value;
}

/// Parse a `retention_reasons` list defensively: only the current
/// reasons survive, each once, in [cardVaultRetentionOrder].
/// Retired `top_rarity` / `pull_art` values and malformed or
/// missing values never become labels.
List<String> parseCardVaultRetentionReasons(Object? raw) {
  if (raw is! List) return const [];
  final sent = {
    for (final value in raw)
      if (value is String) value.trim().toLowerCase(),
  };
  return [
    for (final reason in cardVaultRetentionOrder)
      if (sent.contains(reason)) reason,
  ];
}

/// Friendly retention labels — "Collection", "Saved by you" — in
/// display order. [isManual] adds the manual label even when the
/// reasons list left it out. On someone else's profile ([ownCard]
/// false) it reads "Saved manually".
List<String> cardVaultRetentionLabels(
  List<String> reasons, {
  bool isManual = false,
  bool ownCard = true,
}) {
  final kept = {...reasons, if (isManual) 'manual'};
  return [
    if (kept.contains('collection')) 'Collection',
    if (kept.contains('manual')) ownCard ? 'Saved by you' : 'Saved manually',
  ];
}

/// Parse pull artwork defensively. Unknown and legacy values stay
/// null; they are never guessed to be normal.
String? parseCardArtworkKind(Object? raw) {
  final kind = raw is String ? raw.trim().toLowerCase() : '';
  return const {'normal', 'full_art', 'championship'}.contains(kind)
      ? kind
      : null;
}

/// "Normal artwork", "Full art · mountain ranges" or
/// "Championship · Augusta National". The scene is shown exactly
/// as the server sent it. Null for a legacy unknown unless
/// [showUnknown] asks for that wording.
String? cardArtworkLabel(
  String? kind,
  String? scene, {
  bool showUnknown = false,
}) {
  final exactScene = _nonEmptyString(scene);
  return switch (kind) {
    'normal' => 'Normal artwork',
    'full_art' => exactScene == null ? 'Full art' : 'Full art · $exactScene',
    'championship' =>
      exactScene == null ? 'Championship' : 'Championship · $exactScene',
    _ => showUnknown ? 'Artwork unknown' : null,
  };
}

/// Displayed-rarity ladder for sorting, best first: Mythic sits
/// above Legendary. Unknown rarities sort below Common.
const cardRarityOrder = [
  'mythic',
  'legendary',
  'epic',
  'rare',
  'uncommon',
  'common',
];

/// Higher is rarer, by [cardRarityOrder]; unknown rarities are 0.
int cardRarityRank(String rarity) {
  final index = cardRarityOrder.indexOf(rarity.trim().toLowerCase());
  return index < 0 ? 0 : cardRarityOrder.length - index;
}

/// Friendly label for a Card Vault source string. The server owns
/// the vocabulary, so unknown values are humanized rather than hidden:
/// `foil_repull` reads "Re-pull", `manual` reads "Saved manually".
/// Source wording stays neutral about foil and retention.
String cardVaultSourceLabel(String? source) {
  final raw = (source ?? '').trim().toLowerCase();
  if (raw.isEmpty) return 'Vault save';
  switch (raw) {
    case 'manual':
    case 'manual_save':
    case 'saved_manually':
      return 'Saved manually';
    case 'auto':
    case 'automatic':
    case 'auto_foil':
    case 'foil_auto':
    case 'automatic_foil':
      return 'Vault save';
    case 'mint':
    case 'foil_mint':
      return 'Mint';
    case 'repull':
    case 'foil_repull':
    case 're_pull':
    case 'foil_re_pull':
      return 'Re-pull';
    case 'regenerate':
    case 'regen':
    case 'foil_regenerate':
    case 'foil_regen':
      return 'Regeneration';
    case 'refresh':
    case 'foil_refresh':
      return 'Refresh';
    case 'rarity_upgrade':
      return 'Rarity upgrade';
    case 'existing':
      return 'Existing card';
    case 'history':
      return 'Earlier pull';
  }
  final words = raw
      .replaceAll(RegExp(r'[_\-]+'), ' ')
      .split(' ')
      .where((w) => w.isNotEmpty)
      .toList();
  if (words.isEmpty) return 'Vault save';
  words[0] = '${words[0][0].toUpperCase()}${words[0].substring(1)}';
  return words.join(' ');
}

/// "ace" -> "Ace pack"; null / empty stays null so callers can omit it.
String? cardVaultPackLabel(String? packTier) {
  final raw = (packTier ?? '').trim();
  if (raw.isEmpty) return null;
  final name = raw
      .replaceAll(RegExp(r'[_\-]+'), ' ')
      .split(' ')
      .where((w) => w.isNotEmpty)
      .map((w) => '${w[0].toUpperCase()}${w.substring(1).toLowerCase()}')
      .join(' ');
  return name.isEmpty ? null : '$name pack';
}

/// One frozen card in the owner's Card Vault. The first copy of
/// each of a season's 118 combinations is kept automatically;
/// repeats are not duplicated automatically, while manual extras
/// are unlimited, including the same combination. [card] is the
/// full snapshot JSON, including its authenticated Vault portrait
/// URL when it has a generated portrait.
class CardVaultEntry {
  final int id;
  final String? source;

  /// Why this entry is kept: `collection` and/or `manual`.
  final List<String> retentionReasons;

  /// True when the owner saved this card themselves.
  final bool isManual;

  /// `normal`, `full_art` or `championship`; null only when a
  /// legacy card's artwork is unknown.
  final String? artworkKind;

  /// Exact full-art / championship scene, when there is one.
  final String? artworkScene;

  /// Server key for this card's collection combination, if known.
  final String? combinationKey;
  final String? packTier;
  final String? savedAt;

  /// When this card was pulled (ISO string), when known.
  final String? pulledAt;
  final bool isDisplayed;
  final TradingCard card;

  const CardVaultEntry({
    required this.id,
    this.source,
    this.retentionReasons = const [],
    this.isManual = false,
    this.artworkKind,
    this.artworkScene,
    this.combinationKey,
    this.packTier,
    this.savedAt,
    this.pulledAt,
    this.isDisplayed = false,
    required this.card,
  });

  factory CardVaultEntry.fromJson(Map<String, dynamic> j) {
    final cardRaw = j['card'];
    final card = cardRaw is Map<String, dynamic>
        ? TradingCard.fromJson(cardRaw)
        : TradingCard.fromJson(<String, dynamic>{});
    final reasons = parseCardVaultRetentionReasons(j['retention_reasons']);
    return CardVaultEntry(
      id: (j['id'] as num?)?.toInt() ?? 0,
      source: (j['source'] as String?)?.trim().isNotEmpty == true
          ? (j['source'] as String).trim()
          : null,
      // The entry's own fields win; the snapshot's copies fill in
      // when the entry did not carry them.
      retentionReasons:
          reasons.isNotEmpty ? reasons : card.vaultRetentionReasons,
      isManual: j['is_manual'] == true || card.vaultIsManual,
      artworkKind: parseCardArtworkKind(j['artwork_kind']) ??
          card.vaultArtworkKind,
      artworkScene:
          _nonEmptyString(j['artwork_scene']) ?? card.vaultArtworkScene,
      combinationKey: _nonEmptyString(j['combination_key']) ??
          card.vaultCombinationKey,
      packTier: (j['pack_tier'] as String?)?.trim().isNotEmpty == true
          ? (j['pack_tier'] as String).trim().toLowerCase()
          : null,
      savedAt: j['saved_at']?.toString(),
      pulledAt: j['pulled_at']?.toString() ?? card.vaultPulledAt,
      isDisplayed: j['is_displayed'] == true,
      card: card,
    );
  }

  /// This entry with a few fields replaced — display and save
  /// actions rebuild entries through here so retention (and
  /// everything else) is never dropped on the way.
  CardVaultEntry copyWith({
    List<String>? retentionReasons,
    bool? isManual,
    bool? isDisplayed,
  }) =>
      CardVaultEntry(
        id: id,
        source: source,
        retentionReasons: retentionReasons ?? this.retentionReasons,
        isManual: isManual ?? this.isManual,
        artworkKind: artworkKind,
        artworkScene: artworkScene,
        combinationKey: combinationKey,
        packTier: packTier,
        savedAt: savedAt,
        pulledAt: pulledAt,
        isDisplayed: isDisplayed ?? this.isDisplayed,
        card: card,
      );

  String get sourceLabel => cardVaultSourceLabel(source ?? card.vaultSource);

  /// "Collection" / "Saved by you", every reason this entry is
  /// kept for. Empty on older responses.
  List<String> get retentionLabels =>
      cardVaultRetentionLabels(retentionReasons, isManual: isManual);

  String? get packLabel =>
      cardVaultPackLabel(packTier ?? card.vaultPackTier);

  /// The date sorting uses: when the card was pulled, falling
  /// back to when the Vault saved it. Null when neither parses.
  DateTime? get sortDate =>
      DateTime.tryParse(pulledAt ?? '') ??
      DateTime.tryParse(savedAt ?? card.vaultSavedAt ?? '');
}

/// GET /api/players/me/card/vault: collection first copies plus
/// unlimited manual extras, collection progress, the selected
/// entry (if any), and the live current card underneath any
/// selection. The screen sorts and filters.
class CardVaultData {
  final List<CardVaultEntry> entries;
  final int? displayedVaultId;
  final TradingCard currentCard;

  /// The Vault entry holding the live current card, when it is in
  /// the Vault at all. Null when it is
  /// not, and on older responses.
  final int? currentVaultEntryId;

  /// True when the owner already saved this exact live current
  /// card themselves. Other pulls of the same combination can
  /// still be saved as extras.
  final bool currentManualSaved;

  /// Distinct collection combinations owned this season.
  final int collectionCount;

  /// Combinations in the season (118; server-driven when sent).
  final int collectionTotal;

  const CardVaultData({
    this.entries = const [],
    this.displayedVaultId,
    required this.currentCard,
    this.currentVaultEntryId,
    this.currentManualSaved = false,
    this.collectionCount = 0,
    this.collectionTotal = cardVaultCollectionTotal,
  });

  factory CardVaultData.fromJson(Map<String, dynamic> j) {
    final entriesRaw = j['entries'];
    final currentRaw = j['current_card'];
    final entries = entriesRaw is List
        ? entriesRaw
            .whereType<Map<String, dynamic>>()
            .map(CardVaultEntry.fromJson)
            .toList(growable: false)
        : const <CardVaultEntry>[];
    final sentTotal = (j['collection_total'] as num?)?.toInt() ?? 0;
    final total = sentTotal > 0 ? sentTotal : cardVaultCollectionTotal;
    // Older responses carry no progress: count collection entries
    // that are actually here, never manual extras or retired labels.
    final derived = entries
        .where((e) => e.retentionReasons.contains('collection'))
        .length;
    final sentCount = (j['collection_count'] as num?)?.toInt();
    return CardVaultData(
      entries: entries,
      displayedVaultId: (j['displayed_vault_id'] as num?)?.toInt(),
      currentCard: currentRaw is Map<String, dynamic>
          ? TradingCard.fromJson(currentRaw)
          : TradingCard.fromJson(<String, dynamic>{}),
      currentVaultEntryId: (j['current_vault_entry_id'] as num?)?.toInt(),
      currentManualSaved: j['current_manual_saved'] == true,
      collectionCount: (sentCount ?? derived).clamp(0, total),
      collectionTotal: total,
    );
  }
}

/// POST /api/players/me/card/vault/save-current. The entry comes
/// back manual. [created] is false when this exact current card
/// already had a Vault entry; a different pull of the same
/// combination is still a new manual extra.
class CardVaultSaveResult {
  final CardVaultEntry entry;
  final bool created;

  const CardVaultSaveResult({required this.entry, required this.created});

  factory CardVaultSaveResult.fromJson(Map<String, dynamic> j) {
    final entryRaw = j['entry'];
    return CardVaultSaveResult(
      entry: entryRaw is Map<String, dynamic>
          ? CardVaultEntry.fromJson(entryRaw)
          : CardVaultEntry.fromJson(<String, dynamic>{}),
      created: j['created'] == true,
    );
  }
}

/// POST /api/players/me/card/vault/display: the card now displayed
/// (a Vault snapshot plus live controls, or the live card when the
/// selection was cleared) and the selected Vault id, if any.
class CardVaultDisplayResult {
  final TradingCard card;
  final int? displayedVaultId;

  const CardVaultDisplayResult({
    required this.card,
    this.displayedVaultId,
  });

  factory CardVaultDisplayResult.fromJson(Map<String, dynamic> j) {
    final cardRaw = j['card'];
    return CardVaultDisplayResult(
      card: cardRaw is Map<String, dynamic>
          ? TradingCard.fromJson(cardRaw)
          : TradingCard.fromJson(<String, dynamic>{}),
      displayedVaultId: (j['displayed_vault_id'] as num?)?.toInt(),
    );
  }
}

/// Result of re-pulling your own card (POST
/// /api/players/me/card/repull, Cayden 2026-12-10 10:19 MST):
/// the re-pulled card, whether it used a free grant, what it cost,
/// the foil tier it landed, and whether a foil portrait bonus was
/// scheduled (avatar on a green at a championship venue — the
/// portrait itself arrives later, via the pending-portrait poll).
class CardRepullResult {
  final TradingCard card;
  final bool free;
  final int costCharged;
  final int foilTier;
  final bool portraitBonus;

  /// The pack tier the re-pull actually opened (Cayden, 2026-12-10
  /// 23:01 + 23:04 MST): the EFFECTIVE tier — a free re-pull is
  /// always Bunker, and a 0-cost tier is Bunker regardless of what
  /// was asked for. Defaults to Bunker on older responses.
  final String packTier;

  const CardRepullResult({
    required this.card,
    required this.free,
    required this.costCharged,
    required this.foilTier,
    required this.portraitBonus,
    this.packTier = 'bunker',
  });

  factory CardRepullResult.fromJson(Map<String, dynamic> j) {
    final cardRaw = j['card'];
    return CardRepullResult(
      card: cardRaw is Map<String, dynamic>
          ? TradingCard.fromJson(cardRaw)
          : TradingCard.fromJson(<String, dynamic>{}),
      free: j['free'] == true,
      costCharged: (j['cost_charged'] as num?)?.toInt() ?? 0,
      foilTier: (j['foil_tier'] as num?)?.toInt() ?? 0,
      portraitBonus: j['portrait_bonus'] == true,
      packTier: (j['pack_tier'] as String?)?.trim().isNotEmpty == true
          ? (j['pack_tier'] as String).trim().toLowerCase()
          : 'bunker',
    );
  }
}

/// One pack tier from GET /api/cards/pack-tiers (Cayden, 2026-12-10
/// 23:01 MST): Bunker / Rough / Fairway / Green / Ace, low to high.
/// The odds multipliers (Cayden, 2026-12-11) are Bunker 1x,
/// Rough 1.5x, Fairway 2.25x, Green 6.75x, Ace 20.25x — all
/// server-side; the app only displays what the API sends, and no
/// pack guarantees a foil. `costCredits`
/// is the tier's own price on top of the re-pull price (all 0 for
/// now — free, set later); a tier is only openable once it is
/// priced. `colour` is the tier's pack colour as a 0xFFRRGGBB int.
class PackTier {
  final String id;
  final String name;
  final int colour;
  final int costCredits;
  final double oddsMultiplier;

  const PackTier({
    required this.id,
    required this.name,
    required this.colour,
    required this.costCredits,
    required this.oddsMultiplier,
  });

  /// The free pack (Cayden, 2026-12-10 23:04 MST): any free pack
  /// is a Bunker pack — new members and free re-pulls always open
  /// Bunker. Fallback when the tier list cannot be fetched.
  static const PackTier bunker = PackTier(
    id: 'bunker',
    name: 'Bunker',
    colour: 0xFFF97316,
    costCredits: 0,
    oddsMultiplier: 1.0,
  );

  factory PackTier.fromJson(Map<String, dynamic> j) {
    return PackTier(
      id: (j['id'] as String?)?.trim().toLowerCase() ?? 'bunker',
      name: (j['name'] as String?)?.trim().isNotEmpty == true
          ? (j['name'] as String).trim()
          : 'Bunker',
      colour: (j['colour'] as num?)?.toInt() ?? 0xFFF97316,
      costCredits: (j['cost_credits'] as num?)?.toInt() ?? 0,
      oddsMultiplier:
          (j['odds_multiplier'] as num?)?.toDouble() ?? 1.0,
    );
  }

  /// A tier is openable when it is Bunker (the free pack) or it has
  /// been priced — until Cayden sets prices, only Bunker is
  /// available (Cayden, 2026-12-10 23:04 MST).
  bool get isOpenable => id == 'bunker' || costCredits > 0;

  /// "1.5× better foil odds" — the multiplier as the picker shows
  /// it. Bunker is the baseline ("Regular odds").
  String get oddsLabel {
    if (oddsMultiplier <= 1.0) return 'Regular odds';
    var s = oddsMultiplier.toStringAsFixed(4);
    while (s.endsWith('0')) {
      s = s.substring(0, s.length - 1);
    }
    if (s.endsWith('.')) s = s.substring(0, s.length - 1);
    return '$s× better foil odds';
  }
}

/// The crew portrait queue from GET /api/cards/portrait-queue:
/// players waiting for a portrait, plus the crew-blocked Golf+
/// avatars. [queue] is the work list (oldest likeness first);
/// [blocked] holds the Golf+ avatars crew set aside as not
/// human-like — they never generate until crew unblocks them.
class PortraitQueueData {
  final List<PortraitQueueEntry> queue;
  final List<PortraitQueueEntry> blocked;

  const PortraitQueueData({this.queue = const [], this.blocked = const []});

  factory PortraitQueueData.fromJson(Map<String, dynamic> j) {
    List<PortraitQueueEntry> parseList(Object? raw, {bool blocked = false}) {
      if (raw is! List) return const [];
      return raw
          .whereType<Map<String, dynamic>>()
          .map((e) => PortraitQueueEntry.fromJson(e, blocked: blocked))
          .toList(growable: false);
    }

    return PortraitQueueData(
      queue: parseList(j['queue']),
      blocked: parseList(j['blocked'], blocked: true),
    );
  }

  /// Everyone waiting, blocked or not.
  int get total => queue.length + blocked.length;
}

/// One waiting player from GET /api/cards/portrait-queue (crew-only):
/// a likeness is on file but no generated portrait is ready yet,
/// oldest likeness first. Placed-portrait players never appear.
class PortraitQueueEntry {
  final String discordId;
  final String? golfplusUsername;
  final String? source;
  final String portraitStatus;
  final String? likenessUploadedAt;

  /// True when the last generation failed 3 times in a row -- the
  /// player must upload a new photo before anyone can try again
  /// (Cayden, 2026-12-09 -- portrait rules).
  final bool needsNewPhoto;

  /// True for entries from the queue's blocked list: crew set this
  /// player's Golf+ avatar aside as not human-like (logo, animal,
  /// text). They keep their stash avatar until crew unblocks them.
  final bool blocked;

  const PortraitQueueEntry({
    required this.discordId,
    this.golfplusUsername,
    this.source,
    this.portraitStatus = 'none',
    this.likenessUploadedAt,
    this.needsNewPhoto = false,
    this.blocked = false,
  });

  factory PortraitQueueEntry.fromJson(Map<String, dynamic> j,
          {bool blocked = false}) =>
      PortraitQueueEntry(
        discordId: (j['discord_id'] ?? '').toString(),
        golfplusUsername: (j['golfplus_username'] as String?)
            ?.trim()
            .isNotEmpty == true
            ? (j['golfplus_username'] as String).trim()
            : null,
        source: (j['source'] as String?)?.trim().isNotEmpty == true
            ? (j['source'] as String).trim()
            : null,
        portraitStatus: (j['portrait_status'] as String?)
                ?.trim()
                .isNotEmpty == true
            ? (j['portrait_status'] as String).trim().toLowerCase()
            : 'none',
        likenessUploadedAt: j['likeness_uploaded_at']?.toString(),
        needsNewPhoto: j['needs_new_photo'] == true,
        blocked: blocked || j['golfplus_blocked'] == true,
      );

  /// Display name in the queue: Golf+ username, else the Discord id.
  String get displayName => golfplusUsername ?? discordId;
}

/// Frozen Golf+ stats snapshot on a card. Rounds / holes / shots are
/// deliberately NOT on the card (Cayden, 2026-12-09).
class CardStats {
  final String? proHandicapDisplay;
  final double? strokesGained;
  final double? strokesGainedTee;
  final double? strokesGainedApproach;
  final double? strokesGainedGreenside;
  final double? strokesGainedPutting;
  final String? strokesGainedRank;
  final int? bestRoundScore;
  final String? bestRoundCourse;
  final double? longestDriveYards;
  final String? longestDriveCourse;
  final int? longestDriveHole;
  final double? longestHoleOutYards;
  final String? longestHoleOutCourse;
  final int? longestHoleOutHole;
  final double? fairwaysHitPct;
  final double? greensInRegPct;
  final int? birdies;
  final int? eagles;
  final int? albatrosses;
  final int? condors;
  final int? holeInOnes;
  final String? statsAsOf;
  final bool partial;

  const CardStats({
    this.proHandicapDisplay,
    this.strokesGained,
    this.strokesGainedTee,
    this.strokesGainedApproach,
    this.strokesGainedGreenside,
    this.strokesGainedPutting,
    this.strokesGainedRank,
    this.bestRoundScore,
    this.bestRoundCourse,
    this.longestDriveYards,
    this.longestDriveCourse,
    this.longestDriveHole,
    this.longestHoleOutYards,
    this.longestHoleOutCourse,
    this.longestHoleOutHole,
    this.fairwaysHitPct,
    this.greensInRegPct,
    this.birdies,
    this.eagles,
    this.albatrosses,
    this.condors,
    this.holeInOnes,
    this.statsAsOf,
    this.partial = false,
  });

  static double? _num(Map<String, dynamic> j, String key) {
    final v = j[key];
    if (v == null) return null;
    if (v is num) return v.toDouble();
    return double.tryParse(v.toString());
  }

  static int? _int(Map<String, dynamic> j, String key) {
    final v = j[key];
    if (v == null) return null;
    if (v is num) return v.toInt();
    return int.tryParse(v.toString());
  }

  static String? _str(Map<String, dynamic> j, String key) =>
      j[key]?.toString();

  /// A nested {score, course} object (best_round) or a flat
  /// {yards, course, hole} object (longest_drive / longest_hole_out).
  static Map<String, dynamic>? _nested(
      Map<String, dynamic> j, String key) {
    final v = j[key];
    return v is Map<String, dynamic> ? v : null;
  }

  factory CardStats.fromJson(Map<String, dynamic> j) {
    final best = _nested(j, 'best_round');
    final drive = _nested(j, 'longest_drive');
    final holeOut = _nested(j, 'longest_hole_out');
    return CardStats(
      proHandicapDisplay: _str(j, 'pro_handicap_display'),
      strokesGained: _num(j, 'strokes_gained'),
      strokesGainedTee: _num(j, 'strokes_gained_tee'),
      strokesGainedApproach: _num(j, 'strokes_gained_approach'),
      strokesGainedGreenside: _num(j, 'strokes_gained_greenside'),
      strokesGainedPutting: _num(j, 'strokes_gained_putting'),
      strokesGainedRank: _str(j, 'strokes_gained_rank'),
      bestRoundScore: best == null ? null : _int(best, 'score'),
      bestRoundCourse: best == null ? null : _str(best, 'course'),
      longestDriveYards: drive == null ? null : _num(drive, 'yards'),
      longestDriveCourse: drive == null ? null : _str(drive, 'course'),
      longestDriveHole: drive == null ? null : _int(drive, 'hole'),
      longestHoleOutYards:
          holeOut == null ? null : _num(holeOut, 'yards'),
      longestHoleOutCourse:
          holeOut == null ? null : _str(holeOut, 'course'),
      longestHoleOutHole: holeOut == null ? null : _int(holeOut, 'hole'),
      fairwaysHitPct: _num(j, 'fairways_hit_pct'),
      greensInRegPct: _num(j, 'greens_in_reg_pct'),
      birdies: _int(j, 'birdies'),
      eagles: _int(j, 'eagles'),
      albatrosses: _int(j, 'albatrosses'),
      condors: _int(j, 'condors'),
      holeInOnes: _int(j, 'hole_in_ones'),
      statsAsOf: _str(j, 'stats_as_of'),
      partial: j['partial'] == true,
    );
  }
}

/// Optional featured round — user-stated (crew-set), never invented by
/// the system. Alumec's only: The Cliffs, 58 (-13), 2026-11-14.
class FeaturedRound {
  final String course;
  final int score;
  final int toPar;
  final String date;
  final String label;

  const FeaturedRound({
    required this.course,
    required this.score,
    required this.toPar,
    required this.date,
    required this.label,
  });

  factory FeaturedRound.fromJson(Map<String, dynamic> j) => FeaturedRound(
        course: (j['course'] ?? '').toString(),
        score: (j['score'] as num?)?.toInt() ?? 0,
        toPar: (j['to_par'] as num?)?.toInt() ?? 0,
        date: (j['date'] ?? '').toString(),
        label: (j['label'] ?? '').toString(),
      );

  /// "-13" / "E" / "+4".
  String get toParLabel =>
      toPar == 0 ? 'E' : (toPar > 0 ? '+$toPar' : '$toPar');

  /// "58 (-13)".
  String get scoreLine => '$score ($toParLabel)';
}

/// Seeded avatar traits — data only, no image is served by the API.
/// Same Discord id always yields the same traits.
///
/// LEGACY for faces (Cayden, 2026-12-09): the seeded traits no longer
/// drive the avatar — the face comes from the random feature set
/// stored at mint (avatar_features, same shape plus `hair`) or from
/// the player's card photo. This class is reused for both shapes.
class AvatarTraits {
  final String hair;
  final String capColour;
  final String capStyle;
  final String jerseyColour;
  final String facialHair;
  final String expression;
  final String background;
  final String pose;

  const AvatarTraits({
    this.hair = '',
    this.capColour = '',
    this.capStyle = '',
    this.jerseyColour = '',
    this.facialHair = '',
    this.expression = '',
    this.background = '',
    this.pose = '',
  });

  factory AvatarTraits.fromJson(Map<String, dynamic> j) => AvatarTraits(
        hair: (j['hair'] ?? '').toString(),
        capColour: (j['cap_colour'] ?? '').toString(),
        capStyle: (j['cap_style'] ?? '').toString(),
        jerseyColour: (j['jersey_colour'] ?? '').toString(),
        facialHair: (j['facial_hair'] ?? '').toString(),
        expression: (j['expression'] ?? '').toString(),
        background: (j['background'] ?? '').toString(),
        pose: (j['pose'] ?? '').toString(),
      );
}
