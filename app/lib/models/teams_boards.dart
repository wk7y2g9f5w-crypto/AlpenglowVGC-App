/// Native GGA Teams boards (Cayden, 2026-12-18): the Discord bot's
/// Scoreboard / Singles / Standings boards, drawn natively from
/// GET /api/tournaments/{id}/teams-boards. The server computes them
/// from the app's own scores with the bot's rules (final-only
/// records, Week 1 Bills penalty, seeded Week 1 finals), so these
/// models are plain mirrors of that payload — no board math lives
/// here.

int? _asInt(dynamic v) => (v as num?)?.toInt();

class TeamsBoardsData {
  final bool available;
  final String? reason;
  final int? week;
  final String? seasonName;
  final String? tournamentName;
  final String? course;
  final List<BoardMatchup> matchups;
  final String scoreboardStatus;
  final List<SinglesGroup> singlesGroups;
  final List<StandingsDivision> divisions;
  final bool latestWeekFinal;

  const TeamsBoardsData({
    required this.available,
    this.reason,
    this.week,
    this.seasonName,
    this.tournamentName,
    this.course,
    this.matchups = const [],
    this.scoreboardStatus = 'IN PROGRESS',
    this.singlesGroups = const [],
    this.divisions = const [],
    this.latestWeekFinal = false,
  });

  factory TeamsBoardsData.fromJson(Map<String, dynamic> json) {
    if (json['available'] != true) {
      return TeamsBoardsData(
        available: false,
        reason: json['reason']?.toString(),
        week: _asInt(json['week']),
      );
    }
    final scoreboard =
        (json['scoreboard'] as Map?)?.cast<String, dynamic>() ?? const {};
    final singles =
        (json['singles'] as Map?)?.cast<String, dynamic>() ?? const {};
    final standings =
        (json['standings'] as Map?)?.cast<String, dynamic>() ?? const {};
    return TeamsBoardsData(
      available: true,
      week: _asInt(json['week']),
      seasonName: json['season_name']?.toString(),
      tournamentName: json['tournament_name']?.toString(),
      course: json['course']?.toString(),
      matchups: ((scoreboard['matchups'] as List?) ?? [])
          .whereType<Map>()
          .map((m) => BoardMatchup.fromJson(m.cast<String, dynamic>()))
          .toList(growable: false),
      scoreboardStatus: scoreboard['status']?.toString() ?? 'IN PROGRESS',
      singlesGroups: ((singles['groups'] as List?) ?? [])
          .whereType<Map>()
          .map((g) => SinglesGroup.fromJson(g.cast<String, dynamic>()))
          .toList(growable: false),
      divisions: ((standings['divisions'] as List?) ?? [])
          .whereType<Map>()
          .map((d) => StandingsDivision.fromJson(d.cast<String, dynamic>()))
          .toList(growable: false),
      latestWeekFinal: standings['latest_week_final'] == true,
    );
  }
}

/// One team's line on the scoreboard: scores are to-par ints, null
/// until posted. [teamId] is the tap selector for the card sheet.
class BoardTeamLine {
  final String team;
  final int? teamId;
  final String? division;
  final String? record;
  final int? r1ToPar;
  final int? r2ToPar;
  final int? totalToPar;
  final int? postedEntered;
  final int? postedSize;
  final int? penalty;
  final bool isFinal;

  const BoardTeamLine({
    required this.team,
    this.teamId,
    this.division,
    this.record,
    this.r1ToPar,
    this.r2ToPar,
    this.totalToPar,
    this.postedEntered,
    this.postedSize,
    this.penalty,
    this.isFinal = false,
  });

  factory BoardTeamLine.fromJson(Map<String, dynamic> json) {
    final posted = (json['posted'] as Map?)?.cast<String, dynamic>();
    return BoardTeamLine(
      team: (json['team'] ?? '?').toString(),
      teamId: _asInt(json['team_id']),
      division: json['division']?.toString(),
      record: json['record']?.toString(),
      r1ToPar: _asInt(json['r1_to_par']),
      r2ToPar: _asInt(json['r2_to_par']),
      totalToPar: _asInt(json['total_to_par']),
      postedEntered: _asInt(posted?['entered']),
      postedSize: _asInt(posted?['size']),
      penalty: _asInt(json['penalty']),
      isFinal: json['final'] == true,
    );
  }
}

class BoardMatchup {
  final String status; // FINAL / 2ND HALF / HALFTIME / 1ST HALF
  final BoardTeamLine home;
  final BoardTeamLine away;

  const BoardMatchup({
    required this.status,
    required this.home,
    required this.away,
  });

  factory BoardMatchup.fromJson(Map<String, dynamic> json) {
    return BoardMatchup(
      status: (json['status'] ?? '1ST HALF').toString(),
      home: BoardTeamLine.fromJson(
          ((json['home'] as Map?) ?? const {}).cast<String, dynamic>()),
      away: BoardTeamLine.fromJson(
          ((json['away'] as Map?) ?? const {}).cast<String, dynamic>()),
    );
  }

  bool get isFinal => status == 'FINAL';
}

/// One player on the Singles board. Exactly one of [discordId] /
/// [placeholderId] is set for a scored row's card tap; a placeholder
/// follows the leaderboard's Squabbit-only behavior.
class SinglesPlayer {
  final String displayName;
  final String? discordId;
  final int? placeholderId;
  final bool isPlaceholder;
  final int? toPar;
  final String thru; // F once posted, — until then
  final int? penalty;

  const SinglesPlayer({
    required this.displayName,
    this.discordId,
    this.placeholderId,
    this.isPlaceholder = false,
    this.toPar,
    this.thru = '—',
    this.penalty,
  });

  factory SinglesPlayer.fromJson(Map<String, dynamic> json) {
    final id = (json['discord_id'] ?? '').toString().trim();
    return SinglesPlayer(
      displayName: (json['display_name'] ?? '?').toString(),
      discordId: id.isEmpty ? null : id,
      placeholderId: _asInt(json['placeholder_id']),
      isPlaceholder: json['is_placeholder'] == true,
      toPar: _asInt(json['to_par']),
      thru: (json['thru'] ?? '—').toString(),
      penalty: _asInt(json['penalty']),
    );
  }

  bool get posted => toPar != null;
}

class SinglesGroup {
  final String team;
  final int? teamId;
  final String? division;
  final int? subtotalToPar;
  final int? postedEntered;
  final int? postedSize;
  final int? penalty;
  final List<SinglesPlayer> players;

  const SinglesGroup({
    required this.team,
    this.teamId,
    this.division,
    this.subtotalToPar,
    this.postedEntered,
    this.postedSize,
    this.penalty,
    this.players = const [],
  });

  factory SinglesGroup.fromJson(Map<String, dynamic> json) {
    final posted = (json['posted'] as Map?)?.cast<String, dynamic>();
    return SinglesGroup(
      team: (json['team'] ?? '?').toString(),
      teamId: _asInt(json['team_id']),
      division: json['division']?.toString(),
      subtotalToPar: _asInt(json['subtotal_to_par']),
      postedEntered: _asInt(posted?['entered']),
      postedSize: _asInt(posted?['size']),
      penalty: _asInt(json['penalty']),
      players: ((json['players'] as List?) ?? [])
          .whereType<Map>()
          .map((p) => SinglesPlayer.fromJson(p.cast<String, dynamic>()))
          .toList(growable: false),
    );
  }
}

class StandingsTeamLine {
  final String team;
  final String record;
  final String? streak;
  final int? seasonTotalToPar;

  const StandingsTeamLine({
    required this.team,
    required this.record,
    this.streak,
    this.seasonTotalToPar,
  });

  factory StandingsTeamLine.fromJson(Map<String, dynamic> json) {
    return StandingsTeamLine(
      team: (json['team'] ?? '?').toString(),
      record: (json['record'] ?? '0-0-0').toString(),
      streak: json['streak']?.toString(),
      seasonTotalToPar: _asInt(json['season_total_to_par']),
    );
  }
}

class StandingsDivision {
  final String division;
  final List<StandingsTeamLine> teams;

  const StandingsDivision({
    required this.division,
    this.teams = const [],
  });

  factory StandingsDivision.fromJson(Map<String, dynamic> json) {
    return StandingsDivision(
      division: (json['division'] ?? '').toString(),
      teams: ((json['teams'] as List?) ?? [])
          .whereType<Map>()
          .map((t) => StandingsTeamLine.fromJson(t.cast<String, dynamic>()))
          .toList(growable: false),
    );
  }
}

/// The Teams tab's standings merge (phase 2): the season standings
/// flattened division by division, in board order, keyed by team
/// name — the tab's roster cards (from the per-tournament teams
/// endpoint) are ordered and badged from these two maps, so no
/// second roster system exists.
Map<String, StandingsTeamLine> standingsLinesByTeam(TeamsBoardsData data) {
  return {
    for (final division in data.divisions)
      for (final line in division.teams) line.team: line,
  };
}

Map<String, int> standingsOrderByTeam(TeamsBoardsData data) {
  final order = <String, int>{};
  var i = 0;
  for (final division in data.divisions) {
    for (final line in division.teams) {
      order[line.team] = i++;
    }
  }
  return order;
}
