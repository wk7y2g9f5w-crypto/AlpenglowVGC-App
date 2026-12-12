// Cayden, 2026-12-11: the leaderboard tab of any tournament should
// fill at least 3/4 of the screen. The course header above the tabs
// collapses while Leaderboard is selected and returns on other tabs.

import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/screens/tournament_detail_screen.dart';
import 'package:alpenglow_vgc/services/auth.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  for (final screen in const [Size(390, 844), Size(360, 640)]) {
    testWidgets('leaderboard tab fills at least 3/4 of $screen', (
      tester,
    ) async {
      tester.view.physicalSize = screen;
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);

      SharedPreferences.setMockInitialValues({});
      final settings = await SettingsService.load();
      final auth = AuthService(const FlutterSecureStorage());
      // A multi-round event has the tallest header (a line per round),
      // so it is the worst case for leaderboard space.
      final tournament = Tournament(
        id: '39',
        name: 'Players @ Sawgrass',
        format: 'stroke',
        league: 'protour',
        holes: 18,
        course: 'Test Course',
        status: 'in_progress',
        startDate: '2026-12-06',
        endDate: '2026-12-14',
        purse: 100000,
        registered: true,
        numRounds: 3,
        rounds: [
          for (var n = 1; n <= 3; n++)
            TournamentRound(
              roundNumber: n,
              teePosition: 'back',
              pinPosition: 'black',
              windStrength: 'moderate',
              startDate: '2026-12-0${n + 5}',
              endDate: '2026-12-0${n + 7}',
              format: 'strokeplay',
            ),
        ],
      );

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
      expect(find.text('Test Course'), findsOneWidget);

      await tester.tap(find.text('Leaderboard'));
      await tester.pumpAndSettle();

      expect(find.text('Test Course'), findsNothing);
      final height = tester.getSize(find.byType(TabBarView)).height;
      expect(
        height,
        greaterThanOrEqualTo(screen.height * 0.75),
        reason: 'leaderboard was $height of ${screen.height}',
      );

      // The header comes back on the other tabs.
      await tester.tap(find.text('Tee Times'));
      await tester.pumpAndSettle();
      expect(find.text('Test Course'), findsOneWidget);

      // Dispose the screen so the leaderboard poll timer is cancelled.
      await tester.pumpWidget(const SizedBox());
    });
  }
}
