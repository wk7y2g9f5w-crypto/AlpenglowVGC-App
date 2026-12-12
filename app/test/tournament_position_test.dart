// Cayden 2026-12-12: no "registration open" anywhere (registration
// is automatic), future tournaments can't be opened until the day
// before they start, and every card overlays its current position —
// NOT OPEN / OPEN / LIVE / PAST. Admins can always get in.

import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/widgets/tournament_card.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

Tournament _t({
  String status = 'registration_open',
  String? start = '2026-12-16',
  String? end = '2026-12-20',
  bool registered = true,
}) =>
    Tournament(
      id: '1',
      name: 'Muirfield The Masters',
      course: 'Muirfield Village',
      status: status,
      startDate: start,
      endDate: end,
      registered: registered,
    );

void main() {
  group('TournamentPosition boundaries (Pacific dates)', () {
    test('two days before the start is NOT OPEN', () {
      expect(_t().positionOn('2026-12-14'), TournamentPosition.notOpen);
    });

    test('the day before the start is OPEN', () {
      expect(_t().positionOn('2026-12-15'), TournamentPosition.open);
    });

    test('start and end dates are LIVE', () {
      expect(_t().positionOn('2026-12-16'), TournamentPosition.live);
      expect(_t().positionOn('2026-12-20'), TournamentPosition.live);
    });

    test('the day after the end is PAST, even if status lags', () {
      expect(_t(status: 'in_progress').positionOn('2026-12-21'),
          TournamentPosition.past);
    });

    test('completed is PAST whatever the dates say', () {
      expect(_t(status: 'completed').positionOn('2026-12-15'),
          TournamentPosition.past);
    });

    test('dates beat a lagging in_progress status', () {
      expect(_t(status: 'in_progress').positionOn('2026-12-14'),
          TournamentPosition.notOpen);
    });

    test('month and year boundaries unlock correctly', () {
      final t = _t(start: '2027-01-01', end: '2027-01-03');
      expect(t.positionOn('2026-12-30'), TournamentPosition.notOpen);
      expect(t.positionOn('2026-12-31'), TournamentPosition.open);
    });

    test('legacy dateless rows', () {
      // Already running: never lock it.
      expect(
          _t(status: 'in_progress', start: null, end: null)
              .positionOn('2026-12-12'),
          TournamentPosition.live);
      // No dates and not running: not open until an admin dates it.
      expect(_t(start: null, end: null).positionOn('2026-12-12'),
          TournamentPosition.notOpen);
      expect(_t(start: 'TBD', end: null).positionOn('2026-12-12'),
          TournamentPosition.notOpen);
      // Started with no end date: live until completed.
      expect(_t(end: null).positionOn('2027-06-01'),
          TournamentPosition.live);
    });

    test('only NOT OPEN locks, and never an admin', () {
      expect(_t().canOpen(isAdmin: false, todayKey: '2026-12-14'), isFalse);
      expect(_t().canOpen(isAdmin: true, todayKey: '2026-12-14'), isTrue);
      expect(_t().canOpen(isAdmin: false, todayKey: '2026-12-15'), isTrue);
      expect(_t().canOpen(isAdmin: false, todayKey: '2026-12-21'), isTrue);
    });
  });

  group('TournamentCard', () {
    testWidgets('locked card shows NOT OPEN and a tap does nothing',
        (tester) async {
      var opens = 0;
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: TournamentCard(
              tournament: _t(),
              isAdmin: false,
              todayKey: '2026-12-14',
              onOpen: () => opens++,
            ),
          ),
        ),
      );
      expect(find.text('NOT OPEN'), findsOneWidget);
      expect(find.text('REGISTRATION OPEN'), findsNothing);
      expect(find.byIcon(Icons.lock_outline), findsOneWidget);
      expect(find.byIcon(Icons.chevron_right), findsNothing);
      // Course and dates stay visible on a locked card.
      expect(find.textContaining('Muirfield Village'), findsOneWidget);
      expect(find.textContaining('2026-12-16'), findsOneWidget);

      await tester.tap(find.byType(TournamentCard));
      await tester.pump();
      expect(opens, 0);
    });

    testWidgets('an admin can open a NOT OPEN card', (tester) async {
      var opens = 0;
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: TournamentCard(
              tournament: _t(),
              isAdmin: true,
              todayKey: '2026-12-14',
              onOpen: () => opens++,
            ),
          ),
        ),
      );
      expect(find.text('NOT OPEN'), findsOneWidget);
      await tester.tap(find.byType(TournamentCard));
      await tester.pump();
      expect(opens, 1);
    });

    testWidgets('OPEN, LIVE and PAST overlays, all openable',
        (tester) async {
      for (final (today, label) in [
        ('2026-12-15', 'OPEN'),
        ('2026-12-18', 'LIVE'),
        ('2026-12-21', 'PAST'),
      ]) {
        var opens = 0;
        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: TournamentCard(
                tournament: _t(),
                isAdmin: false,
                todayKey: today,
                onOpen: () => opens++,
              ),
            ),
          ),
        );
        expect(find.text(label), findsOneWidget, reason: today);
        expect(find.text('REGISTRATION OPEN'), findsNothing);
        expect(find.byIcon(Icons.chevron_right), findsOneWidget);
        await tester.tap(find.byType(TournamentCard));
        await tester.pump();
        expect(opens, 1, reason: today);
      }
    });
  });
}
