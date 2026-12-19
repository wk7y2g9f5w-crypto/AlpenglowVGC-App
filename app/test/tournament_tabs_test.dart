// Cayden, 2026-12-12: no Players tab in ProTour or GGAccessible —
// the leaderboard is exactly that. GGA Teams keeps Players and its
// Teams roster tab, and the leaderboard still fills the screen.

import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/screens/tournament_detail_screen.dart';
import 'package:alpenglow_vgc/services/auth.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  Future<void> pump(WidgetTester tester, Tournament tournament) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    SharedPreferences.setMockInitialValues({});
    final settings = await SettingsService.load();
    final auth = AuthService(const FlutterSecureStorage());
    await tester.pumpWidget(
      MaterialApp(
        home: TournamentDetailScreen(
          auth: auth,
          settings: settings,
          tournament: tournament,
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  Tournament event(String league, {String format = 'stroke'}) => Tournament(
        id: '39',
        name: 'Sawgrass',
        format: format,
        league: league,
        holes: 18,
        course: 'Test Course',
        status: 'in_progress',
        startDate: '2026-12-06',
        endDate: '2026-12-14',
        registered: true,
        numRounds: 2,
        rounds: [
          for (var n = 1; n <= 2; n++)
            TournamentRound(
              roundNumber: n,
              teePosition: 'back',
              pinPosition: 'black',
              windStrength: 'moderate',
              startDate: '2026-12-0${n + 5}',
              endDate: '2026-12-0${n + 7}',
              format: league == 'gga_teams' && n == 1
                  ? 'scramble'
                  : 'strokeplay',
            ),
        ],
      );

  for (final league in const ['protour', 'ggaccessible']) {
    testWidgets('$league has no Players tab, leaderboard fills screen',
        (tester) async {
      await pump(tester, event(league));
      expect(find.text('Tee Times'), findsOneWidget);
      expect(find.text('Leaderboard'), findsOneWidget);
      expect(find.text('Players'), findsNothing);
      expect(find.text('Teams'), findsNothing);

      await tester.tap(find.text('Leaderboard'));
      await tester.pumpAndSettle();
      expect(find.text('Test Course'), findsNothing);
      expect(tester.getSize(find.byType(TabBarView)).height,
          greaterThanOrEqualTo(844 * 0.75));

      // Non-Teams keeps the Season view in the switcher, exactly
      // Tournament + Season and nothing else.
      final button = tester.widget<DropdownButton<int>>(
          find.byType(DropdownButton<int>));
      expect(button.items!.map((i) => i.value), [0, 1]);
      await tester.tap(find.byType(DropdownButtonFormField<int>));
      await tester.pumpAndSettle();
      expect(find.text('Season'), findsOneWidget);
      await tester.tap(find.text('Tournament').last);
      await tester.pumpAndSettle();
      await tester.pumpWidget(const SizedBox());
    });
  }

  testWidgets('GGA Teams keeps Players and its standings tab',
      (tester) async {
    await pump(tester, event('gga_teams', format: 'mixed'));
    expect(find.text('Tee Times'), findsOneWidget);
    expect(find.text('Leaderboard'), findsOneWidget);
    expect(find.text('Players'), findsOneWidget);
    // The Teams tab is the Standings page now (Cayden, 2026-12-18).
    expect(find.text('Standings'), findsOneWidget);
    expect(find.text('Teams'), findsNothing);

    await tester.tap(find.text('Leaderboard'));
    await tester.pumpAndSettle();
    expect(find.text('Test Course'), findsNothing);
    expect(tester.getSize(find.byType(TabBarView)).height,
        greaterThanOrEqualTo(844 * 0.75));

    // The leaderboard's board switcher offers the native boards —
    // and no Season item: the Standings board replaces it on GGA
    // Teams (Cayden, 2026-12-19).
    final button = tester.widget<DropdownButton<int>>(
        find.byType(DropdownButton<int>));
    expect(button.items!.map((i) => i.value), [0, 2, 3, 4]);
    await tester.tap(find.byType(DropdownButtonFormField<int>));
    await tester.pumpAndSettle();
    expect(find.text('Season'), findsNothing);
    expect(find.text('Scoreboard'), findsOneWidget);
    expect(find.text('Singles'), findsOneWidget);
    await tester.tap(find.text('Tournament').last);
    await tester.pumpAndSettle();

    // Header returns on the standings/roster tab. (The dropdown's
    // own "Standings" item also matches the text, so tap the Tab.)
    await tester.tap(find.widgetWithText(Tab, 'Standings'));
    await tester.pumpAndSettle();
    expect(find.text('Test Course'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });
}
