// Cayden 2026-12-13: live events sit at the top of the tournament
// page with a cover about twice as tall, past events filter to the
// bottom, and the live cover carries the current round's setup —
// each setting bold and colored by difficulty (hard black, middle
// white, easy red, green speed green), with no strip behind it.

import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/widgets/tournament_card.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

const _today = '2026-12-13';

Tournament _t(
  String id,
  String name, {
  String status = 'registration_open',
  String? start,
  String? end,
  String? greenSpeed,
  List<TournamentRound> rounds = const [],
}) =>
    Tournament(
      id: id,
      name: name,
      course: 'TPC Southwind',
      status: status,
      startDate: start,
      endDate: end,
      greenSpeed: greenSpeed,
      registered: true,
      rounds: rounds,
    );

Tournament _live({String? greenSpeed, List<TournamentRound>? rounds}) => _t(
      '57',
      'Te Arai North',
      status: 'in_progress',
      start: '2026-12-12',
      end: '2026-12-17',
      greenSpeed: greenSpeed,
      rounds: rounds ??
          [
            TournamentRound(
              roundNumber: 1,
              teePosition: 'middle',
              pinPosition: 'red',
              windStrength: 'moderate',
              startDate: '2026-12-12',
              endDate: '2026-12-14',
            ),
            TournamentRound(
              roundNumber: 2,
              teePosition: 'back',
              pinPosition: 'black',
              windStrength: 'low',
              startDate: '2026-12-15',
              endDate: '2026-12-17',
            ),
          ],
    );

/// Every (text, style) span in the settings line.
List<(String, TextStyle?)> _spans(WidgetTester tester) {
  final out = <(String, TextStyle?)>[];
  for (final w in tester.widgetList<Text>(find.byType(Text))) {
    final span = w.textSpan;
    if (span == null) continue;
    span.visitChildren((s) {
      if (s is TextSpan && s.text != null) out.add((s.text!, s.style));
      return true;
    });
  }
  return out;
}

TextStyle _styleOf(WidgetTester tester, String label) =>
    _spans(tester).firstWhere((e) => e.$1 == label).$2!;

Future<void> _pump(WidgetTester tester, Tournament t, {String? today}) =>
    tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          // ListView like the real Home page: cards size to content.
          body: ListView(children: [
            TournamentCard(
              tournament: t,
              isAdmin: false,
              todayKey: today ?? _today,
              onOpen: () {},
            ),
          ]),
        ),
      ),
    );

void main() {
  group('sectionTournaments ordering', () {
    test('live first, upcoming by date, past newest first, completed last',
        () {
      final s = sectionTournaments([
        _t('1', 'Past old', start: '2026-11-09', end: '2026-11-14'),
        _t('2', 'Later', start: '2027-01-04', end: '2027-01-09'),
        _t('3', 'Live B',
            status: 'in_progress', start: '2026-12-12', end: '2026-12-17'),
        _t('4', 'Done',
            status: 'completed', start: '2026-12-07', end: '2026-12-12'),
        _t('5', 'Next up', start: '2026-12-14', end: '2026-12-19'),
        _t('6', 'Past new', start: '2026-11-30', end: '2026-12-05'),
        _t('7', 'Live A',
            status: 'in_progress', start: '2026-12-06', end: '2026-12-14'),
        _t('8', 'Dateless running', status: 'in_progress'),
        _t('9', 'Dateless undated'),
      ], _today);
      expect(s.live.map((t) => t.name),
          ['Live A', 'Live B', 'Dateless running']);
      // Dec 14 start is OPEN today; it still sorts by date with the
      // rest of upcoming, and the undated legacy row goes last.
      expect(s.upcoming.map((t) => t.name),
          ['Next up', 'Later', 'Dateless undated']);
      expect(s.past.map((t) => t.name), ['Past new', 'Past old']);
      expect(s.completed.map((t) => t.name), ['Done']);
    });
  });

  group('currentRoundOn', () {
    test('the round being played today, end date included', () {
      expect(_live().currentRoundOn('2026-12-13')!.roundNumber, 1);
      expect(_live().currentRoundOn('2026-12-14')!.roundNumber, 1);
      expect(_live().currentRoundOn('2026-12-15')!.roundNumber, 2);
    });

    test('between rounds shows the next round up', () {
      final t = _live(rounds: [
        TournamentRound(
            roundNumber: 1, startDate: '2026-12-12', endDate: '2026-12-13'),
        TournamentRound(
            roundNumber: 2, startDate: '2026-12-16', endDate: '2026-12-17'),
      ]);
      expect(t.currentRoundOn('2026-12-14')!.roundNumber, 2);
      expect(t.currentRoundOn('2026-12-15')!.roundNumber, 2);
    });

    test('missing dates fall back sensibly', () {
      // Dateless rounds: the first round, not nothing.
      final dateless = _live(rounds: [
        TournamentRound(roundNumber: 1),
        TournamentRound(roundNumber: 2),
      ]);
      expect(dateless.currentRoundOn(_today)!.roundNumber, 1);
      // After every dated round: the last round.
      expect(_live().currentRoundOn('2027-01-01')!.roundNumber, 2);
      // Before the first round: the first round up.
      expect(_live().currentRoundOn('2026-12-01')!.roundNumber, 1);
      // No rounds in the payload at all.
      expect(_live(rounds: []).currentRoundOn(_today), isNull);
    });
  });

  group('LIVE card', () {
    testWidgets('about twice as tall as a normal card', (tester) async {
      await _pump(tester,
          _t('2', 'Later', start: '2027-01-04', end: '2027-01-09'));
      final normal = tester.getSize(find.byType(Card)).height;
      await _pump(tester, _live());
      final live = tester.getSize(find.byType(Card)).height;
      expect(live, greaterThanOrEqualTo(TournamentCard.liveHeight));
      expect(live / normal, greaterThan(1.7),
          reason: 'live $live vs normal $normal');
    });

    testWidgets('current round setup, bold difficulty colors, Pro greens',
        (tester) async {
      await _pump(tester, _live(), today: '2026-12-16');
      expect(find.textContaining('Round 2'), findsOneWidget);
      expect(_styleOf(tester, 'Back tees').color, liveSettingHardColor);
      expect(_styleOf(tester, 'Black pins').color, liveSettingHardColor);
      expect(_styleOf(tester, 'Low wind').color, liveSettingEasyColor);
      expect(_styleOf(tester, 'Pro greens').color, liveSettingGreensColor);
      for (final label in ['Back tees', 'Black pins', 'Low wind', 'Pro greens']) {
        expect(_styleOf(tester, label).fontWeight, FontWeight.w800,
            reason: label);
      }
      // True black with a white halo, no strip behind it.
      expect(
          _styleOf(tester, 'Back tees')
              .shadows!
              .every((s) => s.color == Colors.white || s.color == Colors.white70),
          isTrue);
    });

    testWidgets('middle and easy settings, Very Fast greens',
        (tester) async {
      await _pump(tester, _live(greenSpeed: 'veryfast'));
      expect(find.textContaining('Round 1'), findsOneWidget);
      expect(_styleOf(tester, 'Middle tees').color, liveSettingMiddleColor);
      expect(_styleOf(tester, 'Red pins').color, liveSettingEasyColor);
      expect(
          _styleOf(tester, 'Moderate wind').color, liveSettingMiddleColor);
      expect(_styleOf(tester, 'Very Fast greens').color,
          liveSettingGreensColor);
    });

    testWidgets('severe wind is black; non-live cards carry no setup',
        (tester) async {
      await _pump(
          tester,
          _live(rounds: [
            TournamentRound(
              roundNumber: 1,
              teePosition: 'front',
              pinPosition: 'white',
              windStrength: 'severe',
              startDate: '2026-12-12',
              endDate: '2026-12-17',
            ),
          ]));
      expect(_styleOf(tester, 'Front tees').color, liveSettingEasyColor);
      expect(_styleOf(tester, 'White pins').color, liveSettingMiddleColor);
      expect(_styleOf(tester, 'Severe wind').color, liveSettingHardColor);

      await _pump(tester,
          _t('2', 'Later', start: '2027-01-04', end: '2027-01-09'));
      expect(find.textContaining('greens'), findsNothing);
      expect(find.textContaining('Round '), findsNothing);
    });
  });
}
