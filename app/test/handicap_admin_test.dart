import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/screens/handicap_admin_screen.dart';
import 'package:alpenglow_vgc/services/api_client.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

class _FakeApi extends ApiClient {
  _FakeApi() : super(baseUrl: 'http://localhost', token: 'x');

  String? savedMode;
  double? savedHandicap;
  double? savedAdjustedPar;
  double? savedSeed;

  final Map<String, dynamic> data = {
    'tournament_id': 41,
    'league': 'ggaccessible',
    'status': 'in_progress',
    'mode': 'standard',
    'squabbit_imports': 3,
    'rounds': [
      {
        'round_number': 1,
        'course': 'TPC Southwind',
        'tee_position': 'white',
        'pin_position': 'red',
        'wind_strength': 'moderate',
        'green_speed': 'pro',
        'par': 72,
        'adjusted_par': 68.4,
        'adjusted_par_override': false,
      },
      {
        'round_number': 2,
        'course': 'TPC Southwind',
        'tee_position': 'back',
        'pin_position': 'black',
        'wind_strength': 'low',
        'green_speed': 'pro',
        'par': 72,
        'adjusted_par': null,
        'adjusted_par_override': false,
      },
    ],
    'players': [
      {
        'discord_id': '1',
        'display_name': 'Real Name',
        'golfplus_handle': 'PlusPlayer',
        'handicap': -6.0,
        'handicap_source': 'golfplus',
      },
      {
        'discord_id': '2',
        'display_name': 'Other Name',
        'golfplus_handle': 'NoHandicapYet',
        'handicap': null,
        'handicap_source': null,
      },
    ],
  };

  @override
  Future<Map<String, dynamic>> getHandicapAdmin(String tournamentId) async =>
      data;

  @override
  Future<Map<String, dynamic>> setScoringMode(
      String tournamentId, String mode) async {
    savedMode = mode;
    data['mode'] = mode;
    return data;
  }

  @override
  Future<Map<String, dynamic>> setTournamentHandicap(
      String tournamentId, String playerId, double handicap) async {
    savedHandicap = handicap;
    return data;
  }

  @override
  Future<Map<String, dynamic>> setHandicapSeed(
      String tournamentId, String playerId, double handicap) async {
    savedSeed = handicap;
    return data;
  }

  @override
  Future<Map<String, dynamic>> setAdjustedPar(
      String tournamentId, int roundNumber, double? adjustedPar) async {
    savedAdjustedPar = adjustedPar;
    return data;
  }
}

void main() {
  test('handicap sign: stored -6 is a plus 6, 10 stays 10', () {
    expect(formatHandicap(-6), '+6');
    expect(formatHandicap(10), '10');
    expect(formatHandicap(6.5), '6.5');
    expect(formatHandicap(-6.25), '+6.25');
    expect(formatHandicap(0), '0');
  });

  test('leaderboard handicap fields parse, standard is the default', () {
    const plain = LeaderboardData(entries: [], dnf: []);
    expect(plain.scoringMode, 'standard');
    expect(plain.comparison, isFalse);
    expect(plain.isAlpenglowHandicap, isFalse);

    final row = LeaderboardEntry({
      'gross_total': 142,
      'handicap': -6.0,
      'comparison_net_to_par': -2,
      'comparison_rounds': 2,
    });
    expect(row.grossTotal, 142);
    expect(row.handicap, -6);
    expect(row.comparisonNetToPar, -2);
    expect(row.comparisonRounds, 2);
  });

  testWidgets(
      'admin screen warns before Squabbit scores stop counting, '
      'flags a missing adjusted par, and stores +6 as -6',
      (tester) async {
    tester.view.physicalSize = const Size(360, 2800);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final api = _FakeApi();
    await tester.pumpWidget(MaterialApp(
      home: HandicapAdminScreen(
        api: api,
        tournamentId: '41',
        tournamentName: 'Southwind',
      ),
    ));
    await tester.pumpAndSettle();

    expect(find.textContaining('Squabbit / standard scoring is official'),
        findsOneWidget);
    expect(find.text('Par 72 · Adjusted par missing'), findsOneWidget);
    expect(find.text('Enter adjusted par'), findsOneWidget);
    expect(find.text('+6'), findsOneWidget);
    expect(find.text('No handicap — not ranked'), findsOneWidget);

    // Imported Squabbit scores exist, so turning Alpenglow on warns
    // first — and cancelling changes nothing.
    await tester.tap(find.byType(Switch));
    await tester.pumpAndSettle();
    expect(find.textContaining('will not count or rank'), findsOneWidget);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(api.savedMode, isNull);

    await tester.tap(find.byType(Switch));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Use Alpenglow'));
    await tester.pumpAndSettle();
    expect(api.savedMode, 'alpenglow_handicap');
    expect(find.textContaining('Alpenglow handicaps are official'),
        findsOneWidget);

    await tester.pump(const Duration(seconds: 5));

    // A plus handicap typed the golf way reaches the API negative.
    await tester.ensureVisible(find.text('NoHandicapYet'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('NoHandicapYet'));
    await tester.pumpAndSettle();
    expect(find.textContaining('Enter +6 for a plus 6'), findsOneWidget);
    await tester.enterText(find.byType(TextField), '+6');
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();
    expect(api.savedHandicap, -6);

    await tester.pump(const Duration(seconds: 5));

    // The missing round can be given an adjusted par by hand.
    await tester.ensureVisible(find.text('Enter adjusted par'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Enter adjusted par'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), '69.1');
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();
    expect(api.savedAdjustedPar, 69.1);

    expect(tester.takeException(), isNull);
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('shadow trial shows league number and edits the seed',
      (tester) async {
    tester.view.physicalSize = const Size(360, 2800);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final api = _FakeApi();
    api.data['league_handicap_trial'] = {
      'season_id': 7,
      'season_name': 'Accessible S2',
      'counts_from': '2026-12-16',
    };
    (api.data['players'] as List).first.addAll({
      'league_handicap': -5.25,
      'league_seed': -6.0,
      'league_seed_source': 'golfplus',
      'league_rounds': 2,
    });
    await tester.pumpWidget(MaterialApp(
      home: HandicapAdminScreen(
        api: api,
        tournamentId: '41',
        tournamentName: 'Fazio Canyon',
      ),
    ));
    await tester.pumpAndSettle();
    expect(find.text('League handicap shadow trial'), findsOneWidget);
    expect(find.textContaining('Squabbit stays official'), findsOneWidget);
    expect(find.text('League +5.25 · started +6 · 2 counted rounds'),
        findsOneWidget);
    await tester.ensureVisible(find.text('Edit starting handicap'));
    await tester.tap(find.text('Edit starting handicap'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), '+5');
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();
    expect(api.savedSeed, -5);
    expect(tester.takeException(), isNull);
    await tester.pump(const Duration(seconds: 10));
  });
}
