// Native GGA Teams boards (Cayden, 2026-12-18): model parsing, the
// under-par-red rule, board rendering, and tap routing — a posted
// score is a live tap target for the card sheet, an unposted one is
// not; real players render through PlayerName (profile), placeholders
// stay plain text.

import 'package:alpenglow_vgc/models/teams_boards.dart';
import 'package:alpenglow_vgc/services/api_client.dart';
import 'package:alpenglow_vgc/widgets/player_name.dart';
import 'package:alpenglow_vgc/widgets/teams_boards.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

ApiClient get _api => ApiClient(baseUrl: 'http://localhost', token: '');

Map<String, dynamic> _payload() => {
      'available': true,
      'season_id': 8,
      'season_name': 'GGA Teams Season 1',
      'week': 3,
      'tournament_id': 57,
      'tournament_name': 'Te Arai North',
      'course': 'Te Arai North',
      'scoreboard': {
        'week': 3,
        'status': 'IN PROGRESS',
        'matchups': [
          {
            'status': 'FINAL',
            'home': {
              'team': 'Cowboys', 'team_id': 5, 'division': 'GNC WEST',
              'record': '1-1-0', 'r1_to_par': -14, 'r2_to_par': 6,
              'total_to_par': -8, 'posted': {'entered': 3, 'size': 3},
              'penalty': null, 'final': true,
            },
            'away': {
              'team': 'Bills', 'team_id': 6, 'division': 'GAC EAST',
              'record': '1-1-0', 'r1_to_par': -15, 'r2_to_par': -1,
              'total_to_par': -16, 'posted': {'entered': 3, 'size': 3},
              'penalty': null, 'final': true,
            },
          },
          {
            'status': '1ST HALF',
            'home': {
              'team': 'Rams', 'team_id': 7, 'division': 'GNC WEST',
              'record': '0-2-0', 'r1_to_par': null, 'r2_to_par': null,
              'total_to_par': null, 'posted': {'entered': 0, 'size': 3},
              'penalty': null, 'final': false,
            },
            'away': {
              'team': 'Bears', 'team_id': 8, 'division': 'GNC NORTH',
              'record': '2-0-0', 'r1_to_par': null, 'r2_to_par': null,
              'total_to_par': null, 'posted': {'entered': 0, 'size': 3},
              'penalty': null, 'final': false,
            },
          },
        ],
      },
      'singles': {
        'week': 3,
        'groups': [
          {
            'team': 'Cowboys', 'team_id': 5,
            'subtotal_to_par': 6, 'posted': {'entered': 3, 'size': 3},
            'penalty': null,
            'players': [
              {
                'display_name': 'Bdog420.2022', 'discord_id': '42',
                'placeholder_id': null, 'is_placeholder': false,
                'to_par': -4, 'thru': 'F', 'penalty': null,
                'posted': true,
              },
              {
                'display_name': 'SKOL', 'discord_id': null,
                'placeholder_id': 137, 'is_placeholder': true,
                'to_par': -2, 'thru': 'F', 'penalty': null,
                'posted': true,
              },
              {
                'display_name': 'Hulk0331', 'discord_id': null,
                'placeholder_id': 138, 'is_placeholder': true,
                'to_par': null, 'thru': '—', 'penalty': null,
                'posted': false,
              },
            ],
          },
        ],
      },
      'standings': {
        'through_week': 3,
        'latest_week_final': false,
        'divisions': [
          {
            'division': 'GNC WEST',
            'teams': [
              {'team': '49ers', 'record': '3-0-0', 'streak': 'W3',
               'season_total_to_par': -40},
              {'team': 'Cowboys', 'record': '1-2-0', 'streak': 'L2',
               'season_total_to_par': -50},
            ],
          },
        ],
      },
    };

Widget _wrap(Widget child) => MaterialApp(home: Scaffold(body: child));

void main() {
  test('payload parses into board models', () {
    final data = TeamsBoardsData.fromJson(_payload());
    expect(data.available, isTrue);
    expect(data.week, 3);
    expect(data.scoreboardStatus, 'IN PROGRESS');
    expect(data.matchups, hasLength(2));
    final first = data.matchups.first;
    expect(first.isFinal, isTrue);
    expect(first.home.team, 'Cowboys');
    expect(first.home.record, '1-1-0');
    expect(first.home.totalToPar, -8);
    expect(first.home.postedEntered, 3);
    expect(data.singlesGroups.single.subtotalToPar, 6);
    final skol = data.singlesGroups.single.players[1];
    expect(skol.isPlaceholder, isTrue);
    expect(skol.placeholderId, 137);
    expect(skol.thru, 'F');
    expect(data.divisions.single.teams.first.streak, 'W3');
    expect(data.latestWeekFinal, isFalse);
  });

  test('standings merge maps order roster cards by team name', () {
    // Phase 2: the Teams tab orders its existing roster cards from
    // these maps and badges each card with the line's record/streak.
    final data = TeamsBoardsData.fromJson(_payload());
    final lines = standingsLinesByTeam(data);
    final order = standingsOrderByTeam(data);
    expect(lines['49ers']!.record, '3-0-0');
    expect(lines['49ers']!.streak, 'W3');
    expect(lines['Cowboys']!.record, '1-2-0');
    expect(order['49ers'], lessThan(order['Cowboys']!));
    // A roster team the standings don't know sorts after every
    // known team (the tab's fallback), never crashes the merge.
    final rosterNames = ['Cowboys', 'New Team', '49ers'];
    rosterNames.sort((a, b) =>
        (order[a] ?? 1 << 30).compareTo(order[b] ?? 1 << 30));
    expect(rosterNames, ['49ers', 'Cowboys', 'New Team']);
  });

  test('unavailable payload parses closed', () {
    final data = TeamsBoardsData.fromJson(
        {'available': false, 'reason': 'no_matchups_for_week'});
    expect(data.available, isFalse);
    expect(data.reason, 'no_matchups_for_week');
    expect(data.matchups, isEmpty);
  });

  test('under-par red applies to scores only', () {
    expect(boardScoreColor(-3), kBoardUnderPar);
    expect(boardScoreColor(0), Colors.white);
    expect(boardScoreColor(4), Colors.white);
    expect(boardScoreColor(null), kBoardMuted);
  });

  testWidgets('scoreboard renders matchups, records, final state',
      (tester) async {
    final data = TeamsBoardsData.fromJson(_payload());
    await tester.pumpWidget(_wrap(TeamsScoreboardView(
        api: _api, tournamentId: '57', data: data)));
    expect(find.text('WEEK 3'), findsOneWidget);
    expect(find.text('FINAL'), findsOneWidget);
    expect(find.text('1ST HALF'), findsOneWidget);
    expect(find.text('COWBOYS'), findsOneWidget);
    expect(find.text('1-1-0'), findsWidgets);
    expect(find.text('-8'), findsOneWidget);
    expect(find.text('-16'), findsOneWidget);
    // Posted team scores are live tap targets (card sheet); the
    // unposted Rams/Bears cells are not.
    final inkWells = tester
        .widgetList<InkWell>(find.byType(InkWell))
        .where((w) => w.onTap != null);
    expect(inkWells.length, 4); // Cowboys R1+R2, Bills R1+R2
  });

  testWidgets('singles groups teammates, thru, and tap routing',
      (tester) async {
    final data = TeamsBoardsData.fromJson(_payload());
    await tester.pumpWidget(_wrap(TeamsSinglesView(
        api: _api, tournamentId: '57', data: data)));
    expect(find.text('SINGLES'), findsOneWidget);
    expect(find.text('COWBOYS'), findsOneWidget);
    expect(find.text('3/3'), findsOneWidget);
    expect(find.text('Placeholder'), findsWidgets);
    // The real player renders through PlayerName (profile pattern);
    // placeholders never do.
    expect(find.byType(PlayerName), findsOneWidget);
    // Posted scores (real + placeholder) are tap targets; the
    // unposted Hulk0331 cell is not.
    final inkWells = tester
        .widgetList<InkWell>(find.byType(InkWell))
        .where((w) => w.onTap != null);
    expect(inkWells.length, 2);
    expect(find.text('F'), findsWidgets);
    expect(find.text('—'), findsOneWidget);
  });

  testWidgets('standings renders divisions, records, streaks',
      (tester) async {
    final data = TeamsBoardsData.fromJson(_payload());
    await tester.pumpWidget(_wrap(TeamsStandingsView(
        api: _api, tournamentId: '57', data: data)));
    expect(find.text('SEASON STANDINGS'), findsOneWidget);
    expect(find.text('GNC WEST'), findsOneWidget);
    expect(find.text('49ERS'), findsOneWidget);
    expect(find.text('3-0-0'), findsOneWidget);
    expect(find.text('W3'), findsOneWidget);
    expect(find.text('L2'), findsOneWidget);
  });
}
