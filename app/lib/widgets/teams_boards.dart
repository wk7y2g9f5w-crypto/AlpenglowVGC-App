import 'package:flutter/material.dart';

import '../models/models.dart';
import '../models/teams_boards.dart';
import '../services/api_client.dart';
import 'leaderboard_rounds.dart';
import 'player_name.dart';

/// Native GGA Teams boards (Cayden, 2026-12-18): the Discord bot's
/// Scoreboard, Singles, and Standings boards drawn natively in the
/// bot's house style — dark navy, gold accents, under-par scores in
/// red (scores only; records, counts, and thru are never recolored).
///
/// Interactive exactly like the existing boards: a team score tap
/// opens the read-only card sheet by team (R1 = the shared scramble
/// card, R2 = all three singles cards), a Singles player score tap
/// opens that player's own card, and a real player's name/avatar
/// follows the app-wide PlayerName pattern (tap the head or
/// long-press the name for the profile). Placeholder players are
/// plain text with no profile, and a Squabbit-only score opens the
/// sheet's "no hole-by-hole card" note — the leaderboard's behavior,
/// reused through showLeaderboardScorecard rather than a parallel
/// sheet.

const Color kBoardNavyTop = Color(0xFF1E375F);
const Color kBoardNavyBottom = Color(0xFF0D131F);
const Color kBoardCard = Color(0xFF0B1427);
const Color kBoardCardOutline = Color(0xFF2D3C5A);
const Color kBoardGold = Color(0xFFF0B400);
const Color kBoardUnderPar = Color(0xFFE53935);
const Color kBoardMuted = Color(0xFF73829B);
const Color kBoardStatus = Color(0xFFA2B2CC);

/// Red for an under-par score, white otherwise; null (unposted)
/// renders muted. Scores only — never records or counts.
Color boardScoreColor(int? toPar) {
  if (toPar == null) return kBoardMuted;
  return toPar < 0 ? kBoardUnderPar : Colors.white;
}

String _scoreText(int? toPar) => toPar == null
    ? '--'
    : formatLeaderboardToPar(toPar);

BoxDecoration get _boardBackground => const BoxDecoration(
      gradient: LinearGradient(
        begin: Alignment.topCenter,
        end: Alignment.bottomCenter,
        colors: [kBoardNavyTop, kBoardNavyBottom],
      ),
    );

Widget _boardHeader(String title, String subline) {
  return Column(
    children: [
      const Text(
        'GGA TEAMS LEAGUE',
        style: TextStyle(
          color: kBoardGold,
          fontSize: 13,
          fontWeight: FontWeight.w600,
          letterSpacing: 3,
        ),
      ),
      const SizedBox(height: 4),
      Text(
        title,
        textAlign: TextAlign.center,
        style: const TextStyle(
          color: Colors.white,
          fontSize: 30,
          fontWeight: FontWeight.w800,
          letterSpacing: 1.5,
        ),
      ),
      const SizedBox(height: 6),
      Container(width: 180, height: 3, color: kBoardGold),
      const SizedBox(height: 6),
      Text(
        subline,
        textAlign: TextAlign.center,
        style: const TextStyle(color: kBoardMuted, fontSize: 12,
            letterSpacing: 1.5),
      ),
    ],
  );
}

/// Opens the card sheet for a team round score, the same helper and
/// selector the Teams leaderboard rows use.
void openTeamRoundCard(
  BuildContext context, {
  required ApiClient api,
  required String tournamentId,
  required BoardTeamLine line,
  required int roundNumber,
}) {
  if (line.teamId == null) return;
  showLeaderboardScorecard(
    context,
    api: api,
    tournamentId: tournamentId,
    entry: LeaderboardEntry({
      'team_id': line.teamId,
      'team_name': line.team,
    }),
    roundNumber: roundNumber,
  );
}

/// Opens the card sheet for one Singles player's R2 score. A real
/// player resolves by Discord id, a placeholder by its identity —
/// exactly the leaderboard's selector rules.
void openSinglesPlayerCard(
  BuildContext context, {
  required ApiClient api,
  required String tournamentId,
  required SinglesPlayer player,
}) {
  if (!player.posted) return;
  showLeaderboardScorecard(
    context,
    api: api,
    tournamentId: tournamentId,
    entry: LeaderboardEntry({
      if (player.discordId != null) 'discord_id': player.discordId,
      if (player.discordId == null) 'placeholder_id': player.placeholderId,
      'display_name': player.displayName,
      'is_placeholder': player.isPlaceholder,
    }),
    roundNumber: 2,
  );
}

// ---------------------------------------------------------------------------
// Scoreboard
// ---------------------------------------------------------------------------

class TeamsScoreboardView extends StatelessWidget {
  final ApiClient api;
  final String tournamentId;
  final TeamsBoardsData data;

  const TeamsScoreboardView({
    super.key,
    required this.api,
    required this.tournamentId,
    required this.data,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: _boardBackground,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(12, 16, 12, 24),
        children: [
          _boardHeader(
            'WEEK ${data.week ?? ''}',
            '${(data.course ?? data.tournamentName ?? '').toUpperCase()}'
            ' · ${data.scoreboardStatus}',
          ),
          const SizedBox(height: 16),
          for (final matchup in data.matchups) ...[
            _MatchupCard(
              api: api,
              tournamentId: tournamentId,
              matchup: matchup,
            ),
            const SizedBox(height: 12),
          ],
          const Center(
            child: Text(
              '1ST HALF R1 SCRAMBLE · 2ND HALF R2 STROKE PLAY · '
              'LOW SCORE WINS',
              textAlign: TextAlign.center,
              style: TextStyle(color: kBoardMuted, fontSize: 11,
                  letterSpacing: 1),
            ),
          ),
        ],
      ),
    );
  }
}

class _MatchupCard extends StatelessWidget {
  final ApiClient api;
  final String tournamentId;
  final BoardMatchup matchup;

  const _MatchupCard({
    required this.api,
    required this.tournamentId,
    required this.matchup,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: BoxDecoration(
        color: kBoardCard,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: kBoardCardOutline),
      ),
      padding: const EdgeInsets.fromLTRB(14, 10, 14, 12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              const Spacer(),
              Text(
                matchup.status,
                style: TextStyle(
                  color: matchup.isFinal ? kBoardGold : kBoardStatus,
                  fontSize: 12,
                  fontWeight: FontWeight.w700,
                  letterSpacing: 2,
                ),
              ),
              const Spacer(),
            ],
          ),
          const SizedBox(height: 6),
          _scoreHeader(),
          const Divider(color: Color(0xFF42485A), height: 14),
          _TeamScoreRow(
              api: api, tournamentId: tournamentId, line: matchup.home),
          const Divider(color: Color(0xFF42485A), height: 14),
          _TeamScoreRow(
              api: api, tournamentId: tournamentId, line: matchup.away),
        ],
      ),
    );
  }

  Widget _scoreHeader() {
    return Row(
      children: [
        const Expanded(child: SizedBox()),
        for (final label in const ['R1', 'R2', 'TOT'])
          SizedBox(
            width: 52,
            child: Text(
              label,
              textAlign: TextAlign.center,
              style: const TextStyle(color: kBoardMuted, fontSize: 11,
                  fontWeight: FontWeight.w600, letterSpacing: 1),
            ),
          ),
      ],
    );
  }
}

class _TeamScoreRow extends StatelessWidget {
  final ApiClient api;
  final String tournamentId;
  final BoardTeamLine line;

  const _TeamScoreRow({
    required this.api,
    required this.tournamentId,
    required this.line,
  });

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                line.team.toUpperCase(),
                style: const TextStyle(
                  color: Colors.white,
                  fontSize: 19,
                  fontWeight: FontWeight.w700,
                ),
              ),
              if (line.record != null)
                Text(
                  line.record!,
                  style: const TextStyle(color: kBoardGold, fontSize: 13,
                      fontWeight: FontWeight.w600),
                ),
              if (line.division != null)
                Text(
                  line.division!,
                  style: const TextStyle(color: kBoardMuted, fontSize: 11,
                      letterSpacing: 1),
                ),
            ],
          ),
        ),
        _scoreCell(context, line.r1ToPar, 1),
        _scoreCell(context, line.r2ToPar, 2, postedCount: true),
        SizedBox(
          width: 52,
          child: Text(
            _scoreText(line.totalToPar),
            textAlign: TextAlign.center,
            style: TextStyle(
              color: boardScoreColor(line.totalToPar),
              fontSize: 20,
              fontWeight: FontWeight.w800,
            ),
          ),
        ),
      ],
    );
  }

  Widget _scoreCell(BuildContext context, int? toPar, int round,
      {bool postedCount = false}) {
    final cell = SizedBox(
      width: 52,
      child: Column(
        children: [
          Text(
            _scoreText(toPar),
            textAlign: TextAlign.center,
            style: TextStyle(
              color: boardScoreColor(toPar),
              fontSize: 18,
              fontWeight: FontWeight.w600,
            ),
          ),
          if (postedCount && line.postedSize != null)
            Text(
              '${line.postedEntered ?? 0}/${line.postedSize}',
              style: TextStyle(
                color: line.penalty != null
                    ? kBoardUnderPar
                    : (line.isFinal ? kBoardGold : kBoardMuted),
                fontSize: 11,
                fontWeight: FontWeight.w600,
              ),
            ),
        ],
      ),
    );
    if (toPar == null || line.teamId == null) return cell;
    return InkWell(
      onTap: () => openTeamRoundCard(
        context,
        api: api,
        tournamentId: tournamentId,
        line: line,
        roundNumber: round,
      ),
      child: cell,
    );
  }
}

// ---------------------------------------------------------------------------
// Singles
// ---------------------------------------------------------------------------

class TeamsSinglesView extends StatelessWidget {
  final ApiClient api;
  final String tournamentId;
  final TeamsBoardsData data;

  const TeamsSinglesView({
    super.key,
    required this.api,
    required this.tournamentId,
    required this.data,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: _boardBackground,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(12, 16, 12, 24),
        children: [
          _boardHeader(
            'SINGLES',
            'WEEK ${data.week ?? ''} · ROUND 2 STROKE PLAY',
          ),
          const SizedBox(height: 16),
          for (final group in data.singlesGroups) ...[
            _SinglesGroupCard(
              api: api,
              tournamentId: tournamentId,
              group: group,
            ),
            const SizedBox(height: 12),
          ],
        ],
      ),
    );
  }
}

class _SinglesGroupCard extends StatelessWidget {
  final ApiClient api;
  final String tournamentId;
  final SinglesGroup group;

  const _SinglesGroupCard({
    required this.api,
    required this.tournamentId,
    required this.group,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: BoxDecoration(
        color: kBoardCard,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: kBoardCardOutline),
      ),
      padding: const EdgeInsets.fromLTRB(14, 10, 14, 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  group.team.toUpperCase(),
                  style: const TextStyle(
                    color: Colors.white,
                    fontSize: 18,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              if (group.postedSize != null)
                Text(
                  '${group.postedEntered ?? 0}/${group.postedSize}',
                  style: TextStyle(
                    color: group.penalty != null
                        ? kBoardUnderPar
                        : kBoardMuted,
                    fontSize: 13,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              const SizedBox(width: 10),
              Text(
                _scoreText(group.subtotalToPar),
                style: TextStyle(
                  color: boardScoreColor(group.subtotalToPar),
                  fontSize: 20,
                  fontWeight: FontWeight.w800,
                ),
              ),
            ],
          ),
          const Divider(color: Color(0xFF42485A), height: 14),
          for (final player in group.players) ...[
            _SinglesPlayerRow(
              api: api,
              tournamentId: tournamentId,
              player: player,
            ),
            if (player != group.players.last)
              const Divider(color: Color(0xFF232B3D), height: 10),
          ],
        ],
      ),
    );
  }
}

class _SinglesPlayerRow extends StatelessWidget {
  final ApiClient api;
  final String tournamentId;
  final SinglesPlayer player;

  const _SinglesPlayerRow({
    required this.api,
    required this.tournamentId,
    required this.player,
  });

  @override
  Widget build(BuildContext context) {
    final name = player.discordId != null
        ? PlayerName(
            api: api,
            discordId: player.discordId!,
            displayName: player.displayName,
            style: const TextStyle(color: Colors.white, fontSize: 16),
            headSize: 28,
          )
        : Text(
            player.displayName.toUpperCase(),
            style: const TextStyle(color: Colors.white, fontSize: 16),
          );
    final score = InkWell(
      onTap: player.posted
          ? () => openSinglesPlayerCard(
                context,
                api: api,
                tournamentId: tournamentId,
                player: player,
              )
          : null,
      child: SizedBox(
        width: 52,
        child: Text(
          _scoreText(player.toPar),
          textAlign: TextAlign.center,
          style: TextStyle(
            color: boardScoreColor(player.toPar),
            fontSize: 18,
            fontWeight: FontWeight.w700,
          ),
        ),
      ),
    );
    return Row(
      children: [
        Expanded(child: name),
        if (player.isPlaceholder)
          const Padding(
            padding: EdgeInsets.only(right: 8),
            child: Text(
              'Placeholder',
              style: TextStyle(color: kBoardMuted, fontSize: 11),
            ),
          ),
        score,
        SizedBox(
          width: 34,
          child: Text(
            player.thru,
            textAlign: TextAlign.center,
            style: TextStyle(
              color: player.posted ? kBoardGold : kBoardMuted,
              fontSize: 15,
              fontWeight: FontWeight.w600,
            ),
          ),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Standings
// ---------------------------------------------------------------------------

class TeamsStandingsView extends StatelessWidget {
  final ApiClient api;
  final String tournamentId;
  final TeamsBoardsData data;

  const TeamsStandingsView({
    super.key,
    required this.api,
    required this.tournamentId,
    required this.data,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: _boardBackground,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(12, 16, 12, 24),
        children: [
          _boardHeader(
            'SEASON STANDINGS',
            'WEEK ${data.week ?? ''} · '
            '${data.latestWeekFinal ? 'FINAL' : 'IN PROGRESS'}',
          ),
          const SizedBox(height: 16),
          for (final division in data.divisions) ...[
            _DivisionCard(division: division),
            const SizedBox(height: 12),
          ],
          const Center(
            child: Text(
              'SEASON TO DATE · LOW SCORE WINS',
              style: TextStyle(color: kBoardMuted, fontSize: 11,
                  letterSpacing: 1),
            ),
          ),
        ],
      ),
    );
  }
}

class _DivisionCard extends StatelessWidget {
  final StandingsDivision division;

  const _DivisionCard({required this.division});

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: BoxDecoration(
        color: kBoardCard,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: kBoardCardOutline),
      ),
      padding: const EdgeInsets.fromLTRB(14, 10, 14, 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Text(
                division.division,
                style: const TextStyle(
                  color: kBoardGold,
                  fontSize: 15,
                  fontWeight: FontWeight.w700,
                  letterSpacing: 1.5,
                ),
              ),
              const Spacer(),
              const SizedBox(
                width: 74,
                child: Text('W-L-T',
                    textAlign: TextAlign.center,
                    style: TextStyle(color: kBoardMuted, fontSize: 11,
                        fontWeight: FontWeight.w600)),
              ),
              const SizedBox(
                width: 44,
                child: Text('STRK',
                    textAlign: TextAlign.center,
                    style: TextStyle(color: kBoardMuted, fontSize: 11,
                        fontWeight: FontWeight.w600)),
              ),
            ],
          ),
          const Divider(color: Color(0xFF42485A), height: 14),
          for (final team in division.teams) ...[
            Row(
              children: [
                Expanded(
                  child: Text(
                    team.team.toUpperCase(),
                    style: const TextStyle(
                      color: Colors.white,
                      fontSize: 18,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                SizedBox(
                  width: 74,
                  child: Text(
                    team.record,
                    textAlign: TextAlign.center,
                    style: const TextStyle(
                      color: Colors.white,
                      fontSize: 17,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                SizedBox(
                  width: 44,
                  child: Text(
                    team.streak ?? '—',
                    textAlign: TextAlign.center,
                    style: const TextStyle(
                      color: Colors.white,
                      fontSize: 17,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
              ],
            ),
            if (team != division.teams.last)
              const Divider(color: Color(0xFF232B3D), height: 12),
          ],
        ],
      ),
    );
  }
}
