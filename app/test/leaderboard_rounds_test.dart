// Cayden, 2026-12-14: every tournament leaderboard carries
// R1/R2/R3… + TOT columns, and tapping a round score opens that
// round's read-only card. The main risk is width — these pin every
// mode at a 360px phone with names that do not fit, plus the sheets
// behind the taps.
import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/screens/admin_scorecard_edit_screen.dart';
import 'package:alpenglow_vgc/services/api_client.dart';
import 'package:alpenglow_vgc/widgets/avatar_head.dart';
import 'package:alpenglow_vgc/widgets/leaderboard_rounds.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

class _FakeApi extends ApiClient {
  _FakeApi() : super(baseUrl: 'http://localhost', token: 'x');

  Map<String, dynamic> cardResponse = {};
  String? fetchedTournament;
  int? fetchedRound;
  String? fetchedDiscord;
  int? fetchedPlaceholder;
  int? fetchedTeam;
  int fetchCount = 0;

  // Set to have a save swap in a fresh sheet payload, like the
  // server's post-edit response + refetch would show.
  Map<String, dynamic>? afterEdit;
  int? editedCardIndex;
  List<int?>? editedScores;
  List<int?>? editedExpected;

  @override
  Future<Map<String, PlayerCardAvatar>> getCardAvatars(
    List<String> discordIds,
  ) async => const {};

  @override
  Future<Map<String, dynamic>> getLeaderboardCard(
    String tournamentId,
    int roundNumber, {
    String? discordId,
    int? placeholderId,
    int? teamId,
  }) async {
    fetchCount++;
    fetchedTournament = tournamentId;
    fetchedRound = roundNumber;
    fetchedDiscord = discordId;
    fetchedPlaceholder = placeholderId;
    fetchedTeam = teamId;
    return cardResponse;
  }

  @override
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
    editedCardIndex = cardIndex;
    editedScores = scores;
    editedExpected = expectedScores;
    if (afterEdit != null) cardResponse = afterEdit!;
    return cardResponse;
  }
}

Map<String, dynamic> _cell(
  int n,
  int? toPar, {
  String status = 'verified',
  int? thru,
  bool partial = false,
  int? posted,
  int? roster,
}) => {
  'round_number': n,
  'total': toPar == null ? null : 72 + toPar,
  'to_par': toPar,
  'status': toPar == null ? 'not_started' : status,
  'thru': thru ?? (toPar == null ? 0 : 18),
  if (partial) 'partial': true,
  'posted': ?posted,
  'roster_size': ?roster,
};

LeaderboardEntry _player(
  String id,
  String handle,
  List<Map<String, dynamic>> rounds, {
  int? toPar,
  int? total,
  Map<String, dynamic> extra = const {},
}) => LeaderboardEntry({
  'discord_id': id,
  'display_name': 'Real $id',
  'golfplus_handle': handle,
  'rounds': rounds,
  'to_par': toPar,
  'total': total,
  ...extra,
});

Future<_FakeApi> _pumpTable(
  WidgetTester tester,
  LeaderboardData data, {
  void Function(LeaderboardEntry, int)? onTap,
  Size size = const Size(360, 900),
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  PlayerAvatarCache.clear();
  final api = _FakeApi();
  await tester.pumpWidget(
    MaterialApp(
      home: Scaffold(
        body: ListView(
          children: [
            TournamentLeaderboardTable(
              api: api,
              data: data,
              onRoundTap: onTap ?? (_, _) {},
            ),
          ],
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
  expect(tester.takeException(), isNull, reason: 'overflow at $size');
  return api;
}

Future<void> _pumpSheet(WidgetTester tester, Map<String, dynamic> card) async {
  tester.view.physicalSize = const Size(360, 1200);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    MaterialApp(
      home: Scaffold(
        body: SingleChildScrollView(
          child: LeaderboardScorecardSheet(card: card),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
  expect(tester.takeException(), isNull, reason: 'sheet overflow at 360');
}

Map<String, dynamic> _sheet({
  required List<Map<String, dynamic>> cards,
  Map<String, dynamic> official = const {
    'total': 70,
    'to_par': -2,
    'status': 'verified',
    'thru': 18,
    'source': 'Alpenglow',
  },
  String name = 'AlphaAce',
  String format = 'stroke',
  int round = 1,
}) => {
  'tournament_name': 'Players @ Sawgrass',
  'round_number': round,
  'format': format,
  'course': 'TPC Sawgrass',
  'holes': 18,
  'pars': List.filled(18, 4),
  'setup': {'label': 'Back tees • Black pins • Severe wind • Pro greens'},
  'subject': {'display_name': name, 'golfplus_handle': name},
  'official': official,
  'cards': cards,
};

Map<String, dynamic> _appCard({
  String name = 'AlphaAce',
  String status = 'verified',
  List<int?>? scores,
  Map<String, dynamic> extra = const {},
}) {
  final holes =
      scores ?? [3, 4, 4, 5, 4, 4, 3, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 3];
  final entered = holes.whereType<int>().toList();
  return {
    'kind': 'app',
    'display_name': name,
    'golfplus_handle': name,
    'status': status,
    'scores': holes,
    'thru': entered.length,
    'total': entered.fold<int>(0, (a, b) => a + b),
    'to_par': entered.fold<int>(0, (a, b) => a + b) - 4 * entered.length,
    'out_total': holes.take(9).whereType<int>().fold<int>(0, (a, b) => a + b),
    'in_total': holes.skip(9).whereType<int>().isEmpty
        ? null
        : holes.skip(9).whereType<int>().fold<int>(0, (a, b) => a + b),
    ...extra,
  };
}

void main() {
  testWidgets('solo 3 rounds at 360: columns, dash, live, tap', (tester) async {
    final taps = <String>[];
    await _pumpTable(
      tester,
      LeaderboardData(
        numRounds: 3,
        entries: [
          _player(
            '10',
            'AVeryLongGolfPlusHandleThatWillNotFitAnywhere',
            [_cell(1, -2), _cell(2, 0, status: 'pending'), _cell(3, null)],
            toPar: -2,
            total: 142,
          ),
          _player(
            '11',
            'LiveLou',
            [
              _cell(1, -1, status: 'in_progress', thru: 7),
              _cell(2, null),
              _cell(3, null),
            ],
            toPar: -1,
            total: 27,
            extra: {'on_course': true, 'thru': 7},
          ),
          LeaderboardEntry({
            'discord_id': null,
            'placeholder_id': 44,
            'is_placeholder': true,
            'display_name': 'Unknown Ace With A Long Squabbit Name',
            'rounds': [_cell(1, 12), _cell(2, null), _cell(3, null)],
            'to_par': 12,
            'total': 84,
          }),
        ],
        dnf: const [],
      ),
      onTap: (e, n) => taps.add('${e.discordId ?? e.placeholderId}:$n'),
    );

    for (final label in ['R1', 'R2', 'R3', 'TOT', 'Player']) {
      expect(find.text(label), findsOneWidget, reason: label);
    }
    expect(find.text('thru 7'), findsOneWidget);
    expect(find.text('⏳ awaiting verification'), findsOneWidget);
    expect(find.text('Placeholder'), findsOneWidget);
    expect(find.text('+12'), findsNWidgets(2)); // round and TOT

    await tester.tap(find.byKey(const ValueKey('round-cell-10-1')));
    await tester.tap(find.byKey(const ValueKey('round-cell-11-1')));
    await tester.tap(find.byKey(const ValueKey('round-cell-44-1')));
    expect(taps, ['10:1', '11:1', '44:1']);
    // An unplayed round is a dash, never a tap target.
    expect(find.byKey(const ValueKey('round-cell-10-3')), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets('GGAccessible comparison at 360: Our net under TOT', (
    tester,
  ) async {
    await _pumpTable(
      tester,
      LeaderboardData(
        numRounds: 2,
        comparison: true,
        entries: [
          _player(
            '10',
            'NetNinaWithAReallyLongHandle',
            [_cell(1, 3), _cell(2, -1)],
            toPar: 2,
            total: 146,
            extra: {'comparison_net_to_par': -2, 'comparison_rounds': 2},
          ),
          _player(
            '11',
            'SquabbitOnlySam',
            [_cell(1, 5), _cell(2, null)],
            toPar: 5,
            total: 77,
          ),
        ],
        dnf: const [],
      ),
    );
    expect(find.textContaining('Squabbit is official'), findsOneWidget);
    expect(find.textContaining('small number under TOT'), findsOneWidget);
    expect(find.text('Our -2'), findsOneWidget);
    expect(find.text('2 rounds'), findsOneWidget);
    expect(find.text('Our –'), findsOneWidget); // no app card, no estimate
    expect(find.text('R2'), findsOneWidget);
    expect(find.text('R3'), findsNothing);
  });

  testWidgets('Alpenglow handicap at 360: net columns, gross under TOT', (
    tester,
  ) async {
    await _pumpTable(
      tester,
      LeaderboardData(
        numRounds: 2,
        scoringMode: 'alpenglow_handicap',
        entries: [
          _player(
            '10',
            'HandicapHankWithALongName',
            [_cell(1, -8), _cell(2, null)],
            toPar: -8,
            total: 63,
            extra: {'gross_total': 80, 'handicap': 10.0},
          ),
        ],
        dnf: const [],
      ),
    );
    expect(find.textContaining('net is official'), findsOneWidget);
    expect(find.text('Gross 80'), findsOneWidget);
    expect(find.text('Hcp 10'), findsOneWidget);
    expect(find.text('-8'), findsNWidgets(2));
  });

  testWidgets('Teams at 360: members, partial singles, team tap', (
    tester,
  ) async {
    final taps = <String>[];
    await _pumpTable(
      tester,
      LeaderboardData(
        numRounds: 2,
        format: 'mixed',
        entries: [
          LeaderboardEntry({
            'team_id': 7,
            'team_name': 'Raiders',
            'members': [
              {
                'discord_id': '10',
                'display_name': 'A',
                'golfplus_handle': 'AlphaWithALongHandle',
              },
              {
                'discord_id': '11',
                'display_name': 'B',
                'golfplus_handle': 'BravoWithALongHandle',
              },
              {
                'discord_id': null,
                'display_name': 'Placeholder Pete',
                'golfplus_handle': 'Placeholder Pete',
                'is_placeholder': true,
              },
            ],
            'rounds': [
              _cell(1, -12),
              _cell(2, 4, partial: true, posted: 2, roster: 3),
            ],
            'to_par': -8,
            'total': 208,
          }),
        ],
        dnf: const [],
      ),
      onTap: (e, n) => taps.add('${e.teamId}:$n'),
    );
    expect(find.text('Team'), findsOneWidget);
    expect(find.text('Raiders'), findsOneWidget);
    expect(find.text('2/3'), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('round-cell-7-2')));
    expect(taps, ['7:2']);
    expect(tester.takeException(), isNull);
  });

  testWidgets('DNF at 360 keeps and opens the round played', (tester) async {
    final taps = <String>[];
    await _pumpTable(
      tester,
      LeaderboardData(
        numRounds: 3,
        entries: [
          _player(
            '10',
            'FinishedFran',
            [_cell(1, 0), _cell(2, 0), _cell(3, null)],
            toPar: 0,
            total: 144,
          ),
        ],
        dnf: [
          _player(
            '11',
            'DnfDanWithALongHandleToo',
            [_cell(1, -1), _cell(2, null), _cell(3, null)],
            toPar: -1,
            total: 71,
            extra: {'status': 'dnf', 'missed_round': 2},
          ),
        ],
      ),
      onTap: (e, n) => taps.add('${e.discordId}:$n'),
    );
    expect(find.text('Did not finish'), findsOneWidget);
    expect(find.text('DNF'), findsOneWidget);
    expect(find.text('Missed Round 2'), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('round-cell-11-1')));
    expect(taps, ['11:1']);
    expect(find.byKey(const ValueKey('round-cell-11-2')), findsNothing);
  });

  testWidgets('five rounds scroll as one table instead of crushing', (
    tester,
  ) async {
    await _pumpTable(
      tester,
      LeaderboardData(
        numRounds: 5,
        entries: [
          _player(
            '10',
            'FiveRoundFredWithALongHandle',
            [for (var n = 1; n <= 5; n++) _cell(n, n - 3)],
            toPar: 0,
            total: 360,
          ),
        ],
        dnf: const [],
      ),
    );
    final scroll = tester.widgetList<SingleChildScrollView>(
      find.byType(SingleChildScrollView),
    );
    expect(scroll.any((s) => s.scrollDirection == Axis.horizontal), isTrue);
    expect(find.text('R5'), findsOneWidget);
    expect(find.text('TOT'), findsOneWidget);
  });

  testWidgets('four rounds fit 360; an empty live card shows no total', (
    tester,
  ) async {
    await _pumpTable(
      tester,
      LeaderboardData(
        numRounds: 4,
        entries: [
          _player(
            '10',
            'FourRoundFranWithALongHandle',
            [for (var n = 1; n <= 4; n++) _cell(n, -1)],
            toPar: -4,
            total: 284,
          ),
          // The pending list's empty in-progress card: raw total 0
          // against par must never read as -72.
          _player(
            '11',
            'EmptyCardEd',
            const [],
            toPar: -72,
            total: 0,
            extra: {'status': 'in_progress'},
          ),
        ],
        dnf: const [],
      ),
    );
    final scroll = tester.widgetList<SingleChildScrollView>(
      find.byType(SingleChildScrollView),
    );
    expect(scroll.any((s) => s.scrollDirection == Axis.horizontal), isFalse);
    expect(find.text('-72'), findsNothing);
    expect(find.byKey(const ValueKey('round-cell-11-1')), findsNothing);
  });

  testWidgets('match play keeps plain W-L-T rows', (tester) async {
    await _pumpTable(
      tester,
      LeaderboardData(
        numRounds: 1,
        format: 'match',
        entries: [
          _player(
            '10',
            'MatchMia',
            const [],
            extra: {'wins': 2, 'losses': 1, 'ties': 0},
          ),
        ],
        dnf: const [],
      ),
    );
    expect(find.text('2W 1L 0T'), findsOneWidget);
    expect(find.text('TOT'), findsNothing);
  });

  testWidgets('sheet: verified card, setup, out/in at 360', (tester) async {
    await _pumpSheet(tester, _sheet(cards: [_appCard()]));
    expect(find.text('AlphaAce · Round 1'), findsOneWidget);
    expect(find.text('TPC Sawgrass'), findsOneWidget);
    expect(find.textContaining('Back tees • Black pins'), findsOneWidget);
    expect(find.text('Official -2 · 70'), findsOneWidget);
    expect(find.text('Verified'), findsOneWidget);
    expect(find.text('OUT'), findsNWidgets(2)); // row tag and its total
    expect(find.text('35'), findsNWidgets(2));
  });

  testWidgets('sheet: live, awaiting witness, Squabbit, handicap', (
    tester,
  ) async {
    await _pumpSheet(
      tester,
      _sheet(
        official: const {
          'total': 27,
          'to_par': -1,
          'status': 'in_progress',
          'thru': 7,
          'source': 'Alpenglow',
        },
        cards: [
          _appCard(
            status: 'in_progress',
            scores: [3, 4, 5, 4, 4, 3, 4, ...List<int?>.filled(11, null)],
          ),
        ],
      ),
    );
    expect(find.text('Live -1 thru 7 · 27'), findsOneWidget);
    expect(find.text('Live thru 7'), findsOneWidget);

    await _pumpSheet(
      tester,
      _sheet(cards: [_appCard(status: 'awaiting_witness')]),
    );
    expect(find.text('Awaiting witness'), findsOneWidget);

    await _pumpSheet(
      tester,
      _sheet(
        official: const {
          'total': 69,
          'to_par': -3,
          'status': 'squabbit',
          'thru': 18,
          'source': 'Squabbit',
        },
        cards: const [
          {
            'kind': 'squabbit',
            'display_name': 'AlphaAce',
            'golfplus_handle': 'AlphaAce',
            'status': 'squabbit',
            'total': 69,
            'to_par': -3,
            'note': 'Squabbit score, no hole-by-hole card in the app',
          },
        ],
      ),
    );
    expect(
      find.text('Squabbit score, no hole-by-hole card in the app'),
      findsOneWidget,
    );
    expect(find.text('OUT'), findsNothing); // no invented holes

    await _pumpSheet(
      tester,
      _sheet(
        official: const {
          'total': 63,
          'to_par': -8,
          'status': 'verified',
          'thru': 18,
          'source': 'Alpenglow',
          'gross_total': 80,
        },
        cards: [
          _appCard(
            scores: [...List.filled(8, 5), ...List.filled(10, 4)],
            extra: {
              'handicap': {
                'gross_total': 80,
                'strokes': 17,
                'net_total': 63,
                'net_to_par': -8,
                'handicap': 10.0,
                'adjusted_par': 77.5,
              },
            },
          ),
        ],
      ),
    );
    expect(find.text('Official net -8 · 63'), findsOneWidget);
    expect(
      find.text(
        'Gross 80 − 17 handicap strokes = Net 63 (-8) · Adjusted par 77.5',
      ),
      findsOneWidget,
    );
  });

  testWidgets('sheet: app card labelled beside official Squabbit net', (
    tester,
  ) async {
    await _pumpSheet(
      tester,
      _sheet(
        official: const {
          'total': 75,
          'to_par': 3,
          'status': 'squabbit',
          'thru': 18,
          'source': 'Squabbit',
        },
        cards: [
          _appCard(
            scores: [...List.filled(8, 5), ...List.filled(10, 4)],
            extra: {'label': "Player's app card"},
          ),
        ],
      ),
    );
    expect(find.text('Official Squabbit net +3 · 75'), findsOneWidget);
    expect(find.textContaining("Player's app card"), findsOneWidget);
  });

  testWidgets('sheet: Teams singles together, missing dashed', (tester) async {
    await _pumpSheet(
      tester,
      _sheet(
        name: 'Raiders',
        format: 'strokeplay',
        round: 2,
        official: const {
          'total': 148,
          'to_par': 4,
          'status': 'verified',
          'thru': 18,
          'partial': true,
          'posted': 2,
          'roster_size': 3,
        },
        cards: [
          _appCard(name: 'AlphaWithALongHandle'),
          const {
            'kind': 'squabbit',
            'display_name': 'Squabbit Sue',
            'golfplus_handle': 'Squabbit Sue',
            'is_placeholder': true,
            'status': 'squabbit',
            'total': 76,
            'to_par': 4,
            'note': 'Squabbit score, no hole-by-hole card in the app',
          },
          const {
            'kind': 'missing',
            'display_name': 'MissingMoe',
            'golfplus_handle': 'MissingMoe',
          },
        ],
      ),
    );
    expect(find.text('Raiders · Round 2'), findsOneWidget);
    expect(find.textContaining('Singles'), findsOneWidget);
    expect(find.textContaining('2/3 posted'), findsOneWidget);
    expect(find.textContaining('AlphaWithALongHandle'), findsOneWidget);
    expect(find.textContaining('Squabbit Sue · Placeholder'), findsOneWidget);
    expect(find.text('–  No score posted'), findsOneWidget);
  });

  testWidgets('tap fetches lazily with the row selector and opens read-only', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(360, 900);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    PlayerAvatarCache.clear();
    final api = _FakeApi()..cardResponse = _sheet(cards: [_appCard()]);
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: Builder(
            builder: (context) => TournamentLeaderboardTable(
              api: api,
              data: LeaderboardData(
                numRounds: 3,
                entries: [
                  _player(
                    '10',
                    'AlphaAce',
                    [_cell(1, -2), _cell(2, null), _cell(3, null)],
                    toPar: -2,
                    total: 70,
                  ),
                ],
                dnf: const [],
              ),
              onRoundTap: (entry, n) => showLeaderboardScorecard(
                context,
                api: api,
                tournamentId: '39',
                entry: entry,
                roundNumber: n,
              ),
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(api.fetchedRound, isNull); // nothing fetched until the tap
    await tester.tap(find.byKey(const ValueKey('round-cell-10-1')));
    await tester.pumpAndSettle();
    expect(
      (api.fetchedTournament, api.fetchedRound, api.fetchedDiscord),
      ('39', 1, '10'),
    );
    expect(find.text('AlphaAce · Round 1'), findsOneWidget);
    expect(find.textContaining('Enter'), findsNothing); // never score entry
    expect(tester.takeException(), isNull);
  });

  // Cayden, 2026-12-30: admins can correct a card from the sheet.
  Future<_FakeApi> pumpTappableSheet(
    WidgetTester tester,
    Map<String, dynamic> sheet,
  ) async {
    tester.view.physicalSize = const Size(360, 1200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    PlayerAvatarCache.clear();
    final api = _FakeApi()..cardResponse = sheet;
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: Builder(
            builder: (context) => TournamentLeaderboardTable(
              api: api,
              data: LeaderboardData(
                numRounds: 3,
                entries: [
                  _player(
                    '10',
                    'AlphaAce',
                    [_cell(1, -2), _cell(2, null), _cell(3, null)],
                    toPar: -2,
                    total: 70,
                  ),
                ],
                dnf: const [],
              ),
              onRoundTap: (entry, n) => showLeaderboardScorecard(
                context,
                api: api,
                tournamentId: '39',
                entry: entry,
                roundNumber: n,
              ),
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('round-cell-10-1')));
    await tester.pumpAndSettle();
    expect(find.text('AlphaAce · Round 1'), findsOneWidget);
    return api;
  }

  testWidgets('non-admin sheet offers no editor', (tester) async {
    await pumpTappableSheet(tester, _sheet(cards: [_appCard()]));
    expect(find.text('Edit scores'), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets('admin on a live tournament edits directly and saves', (
    tester,
  ) async {
    final api = await pumpTappableSheet(tester, {
      ..._sheet(cards: [_appCard()]),
      'can_edit': true,
      'tournament_finished': false,
    });
    api.afterEdit = {
      ..._sheet(
        cards: [
          _appCard(scores: [5, 4, 4, 5, 4, 4, 3, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 3]),
        ],
      ),
      'can_edit': true,
      'tournament_finished': false,
    };
    await tester.tap(find.widgetWithText(TextButton, 'Edit scores'));
    await tester.pumpAndSettle();
    // No confirmation on a live tournament — straight to the editor.
    expect(find.text('This tournament is finished'), findsNothing);
    expect(find.byType(AdminScorecardEditScreen), findsOneWidget);
    await tester.tap(find.widgetWithText(FilledButton, 'Save'));
    await tester.pumpAndSettle();
    expect(api.editedCardIndex, 0);
    expect(api.editedExpected, _appCard()['scores']);
    expect(find.byType(AdminScorecardEditScreen), findsNothing);
    // The sheet refetched and shows the corrected card.
    expect(api.fetchCount, 2);
    expect(find.text('AlphaAce · Round 1'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('admin on a finished tournament confirms before editing', (
    tester,
  ) async {
    await pumpTappableSheet(tester, {
      ..._sheet(cards: [_appCard()]),
      'can_edit': true,
      'tournament_finished': true,
    });
    await tester.tap(find.widgetWithText(TextButton, 'Edit scores'));
    await tester.pumpAndSettle();
    expect(find.text('This tournament is finished'), findsOneWidget);
    expect(
      find.textContaining('Season points and purse stay as awarded'),
      findsOneWidget,
    );
    expect(find.byType(AdminScorecardEditScreen), findsNothing);
    // Cancel backs out — still on the sheet, no editor.
    await tester.tap(find.widgetWithText(TextButton, 'Cancel'));
    await tester.pumpAndSettle();
    expect(find.text('This tournament is finished'), findsNothing);
    expect(find.byType(AdminScorecardEditScreen), findsNothing);
    // Confirming opens the editor.
    await tester.tap(find.widgetWithText(TextButton, 'Edit scores'));
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(FilledButton, 'Edit scores'));
    await tester.pumpAndSettle();
    expect(find.byType(AdminScorecardEditScreen), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  // Cayden, 2026-12-15: the past Cliffs board, opened "to eyeball
  // the scores and dates" — the header collapses on this tab, so the
  // dates ride on the leaderboard itself.
  testWidgets('dates line at 360: range plus round windows', (tester) async {
    tester.view.physicalSize = const Size(360, 900);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: TournamentDatesLine(
            tournament: Tournament(
              id: '56',
              name: 'Cliffs',
              league: 'gga_teams',
              status: 'registration_open',
              startDate: '2026-12-05',
              endDate: '2026-12-10',
              registered: true,
              numRounds: 2,
              rounds: [
                TournamentRound(
                  roundNumber: 1,
                  startDate: '2026-12-05',
                  endDate: '2026-12-07',
                ),
                TournamentRound(
                  roundNumber: 2,
                  startDate: '2026-12-08',
                  endDate: '2026-12-10',
                ),
              ],
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull, reason: 'overflow at 360');
    expect(
      find.text(
        '2026-12-05 → 2026-12-10 · R1 Dec 5 – Dec 7 · R2 Dec 8 – Dec 10',
      ),
      findsOneWidget,
    );
  });
}
