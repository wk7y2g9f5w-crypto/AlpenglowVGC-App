// Interactive pack opening tests (Cayden, 2026-12-10 18:20 MST):
// 5 packs, slice-to-open gesture, tier glow colours, no glow for
// no foil, and the PackOpenScreen used for mint + re-pull reveals.
//
// Note: TradingCardWidget runs a 16ms auto-spin timer once the card
// is mounted, so after the opening starts tests pump with explicit
// durations instead of pumpAndSettle (which never settles while the
// timer is alive).

import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/screens/pack_open_screen.dart';
import 'package:alpenglow_vgc/services/pack_opening_tracker.dart';
import 'package:alpenglow_vgc/widgets/pack_opening.dart';
import 'package:alpenglow_vgc/widgets/trading_card.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

TradingCard _testCard({int foilTier = 0}) => TradingCard.fromJson({
      'id': 1,
      'guild_id': '1552784688576466994',
      'discord_id': '777',
      'golfplus_username': 'Alumec',
      'card_season': 'S1',
      'serial': 'GGA-S1-0001',
      'rarity': 'rare',
      'edition': '1/1',
      'minted_at': '2026-12-09T08:20:00+00:00',
      'updated_at': '2026-12-09T08:20:00+00:00',
      'foil_tier': foilTier,
      'stats': {
        'pro_handicap_display': '+4.687',
        'strokes_gained': 8.26,
        'strokes_gained_tee': 0.4,
        'strokes_gained_approach': 2.69,
        'strokes_gained_greenside': 0.29,
        'strokes_gained_putting': 4.89,
        'strokes_gained_rank': '1257th',
        'best_round': {'score': 57, 'course': 'Wolf Creek'},
        'longest_drive': {'yards': 509.4, 'course': 'Canyons', 'hole': 17},
        'longest_hole_out': {
          'yards': 225.7,
          'course': 'Wolf Creek',
          'hole': 1
        },
        'fairways_hit_pct': 38.0,
        'greens_in_reg_pct': 59.0,
        'birdies': 3496,
        'eagles': 280,
        'albatrosses': 3,
        'condors': 0,
        'hole_in_ones': 6,
        'stats_as_of': '2026-12-09',
      },
    });

Widget _pumpPackOpening(WidgetTester tester, TradingCard card,
    {VoidCallback? onRevealComplete, VoidCallback? onDone}) {
  // Mirrors PackOpenScreen: the opening scrolls, so the five-pack
  // grid never overflows a short surface.
  return MaterialApp(
    home: Scaffold(
      body: SingleChildScrollView(
        child: PackOpening(
          card: card,
          onRevealComplete: onRevealComplete,
          onDone: onDone,
        ),
      ),
    ),
  );
}

/// Drives one full pack opening in a test: tap a pack, slice across
/// the seal, let the 1.4s animation finish.
Future<void> _openPack(WidgetTester tester, {int packIndex = 0}) async {
  await tester.tap(find.byKey(Key('pack-option-$packIndex')));
  await tester.pump();
  expect(find.byKey(const Key('pack-slice-zone')), findsOneWidget);
  await tester.drag(
      find.byKey(const Key('pack-slice-zone')), const Offset(300, 0));
  // Flush the slice -> opening transition (the drag's last update
  // lands just before a frame), then run the 1.4s animation.
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 1000));
  await tester.pump(const Duration(milliseconds: 1000));
}

void main() {
  group('packOpeningGlowColor', () {
    test('no foil has no glow', () {
      expect(packOpeningGlowColor(0), isNull);
    });

    test('tiers glow green, blue, purple, gold', () {
      expect(packOpeningGlowColor(1), const Color(0xFF22C55E));
      expect(packOpeningGlowColor(2), const Color(0xFF3B82F6));
      expect(packOpeningGlowColor(3), const Color(0xFFA855F7));
      expect(packOpeningGlowColor(4), const Color(0xFFEAB308));
    });

    test('unknown tiers have no glow', () {
      expect(packOpeningGlowColor(-1), isNull);
      expect(packOpeningGlowColor(5), isNull);
    });
  });

  group('PackOpeningTracker', () {
    test('marks a serial seen, per serial only', () async {
      SharedPreferences.setMockInitialValues({});
      final tracker = await PackOpeningTracker.load();
      expect(tracker.hasOpened('GGA-S1-0001'), isFalse);
      await tracker.markOpened('GGA-S1-0001');
      expect(tracker.hasOpened('GGA-S1-0001'), isTrue);
      expect(tracker.hasOpened('GGA-S1-0002'), isFalse);
    });
  });

  group('PackOpening widget', () {
    testWidgets('shows five packs to choose from', (tester) async {
      await tester.pumpWidget(_pumpPackOpening(tester, _testCard()));
      for (var i = 0; i < 5; i++) {
        expect(find.byKey(Key('pack-option-$i')), findsOneWidget);
      }
      expect(find.byKey(const Key('pack-skip')), findsOneWidget);
      expect(find.text('Pick a pack'), findsOneWidget);
    });

    testWidgets('tapping a pack shows the slice zone', (tester) async {
      await tester.pumpWidget(_pumpPackOpening(tester, _testCard()));
      await tester.tap(find.byKey(const Key('pack-option-2')));
      await tester.pump();
      expect(find.byKey(const Key('pack-slice-zone')), findsOneWidget);
      expect(find.text('Slice it open'), findsOneWidget);
      expect(find.byKey(const Key('pack-back-to-packs')), findsOneWidget);
    });

    testWidgets('back to packs returns to the five packs',
        (tester) async {
      await tester.pumpWidget(_pumpPackOpening(tester, _testCard()));
      await tester.tap(find.byKey(const Key('pack-option-1')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('pack-back-to-packs')));
      await tester.pump();
      expect(find.byKey(const Key('pack-option-0')), findsOneWidget);
    });

    testWidgets('skip calls onDone', (tester) async {
      var done = false;
      await tester.pumpWidget(_pumpPackOpening(tester, _testCard(),
          onDone: () => done = true));
      await tester.ensureVisible(find.byKey(const Key('pack-skip')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('pack-skip')));
      await tester.pump();
      expect(done, isTrue);
    });

    testWidgets('slice opens the pack and reveals the card',
        (tester) async {
      var revealed = false;
      await tester.pumpWidget(_pumpPackOpening(tester, _testCard(),
          onRevealComplete: () => revealed = true));
      await _openPack(tester);
      expect(revealed, isTrue);
      expect(find.byKey(const Key('pack-card')), findsOneWidget);
      expect(find.byType(TradingCardWidget), findsOneWidget);
      expect(find.byKey(const Key('pack-done')), findsOneWidget);
    });

    testWidgets('done calls onDone after the reveal', (tester) async {
      var done = false;
      await tester.pumpWidget(_pumpPackOpening(tester, _testCard(),
          onDone: () => done = true));
      await _openPack(tester);
      await tester.ensureVisible(find.byKey(const Key('pack-done')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('pack-done')));
      await tester.pump();
      expect(done, isTrue);
    });

    testWidgets('no foil: no glow on the reveal', (tester) async {
      await tester.pumpWidget(_pumpPackOpening(tester, _testCard()));
      await _openPack(tester);
      expect(find.byType(PackGlow), findsNothing);
      expect(find.byKey(const Key('pack-done')), findsOneWidget);
    });

    testWidgets('tier 1 glows green', (tester) async {
      await tester
          .pumpWidget(_pumpPackOpening(tester, _testCard(foilTier: 1)));
      await _openPack(tester);
      final glow = tester.widget<PackGlow>(find.byType(PackGlow));
      expect(glow.color, const Color(0xFF22C55E));
    });

    testWidgets('tier 2 glows blue', (tester) async {
      await tester
          .pumpWidget(_pumpPackOpening(tester, _testCard(foilTier: 2)));
      await _openPack(tester);
      final glow = tester.widget<PackGlow>(find.byType(PackGlow));
      expect(glow.color, const Color(0xFF3B82F6));
      expect(find.text('Tier 2 · Full Art Holo'), findsOneWidget);
    });

    testWidgets('tier 3 glows purple', (tester) async {
      await tester
          .pumpWidget(_pumpPackOpening(tester, _testCard(foilTier: 3)));
      await _openPack(tester);
      final glow = tester.widget<PackGlow>(find.byType(PackGlow));
      expect(glow.color, const Color(0xFFA855F7));
    });

    testWidgets('tier 4 glows gold', (tester) async {
      await tester
          .pumpWidget(_pumpPackOpening(tester, _testCard(foilTier: 4)));
      await _openPack(tester);
      final glow = tester.widget<PackGlow>(find.byType(PackGlow));
      expect(glow.color, const Color(0xFFEAB308));
      expect(find.text('Tier 4 · Gold Foil'), findsOneWidget);
    });
  });

  group('PackOpenScreen (mint + re-pull reveal)', () {
    testWidgets('reveal calls onOpened; Done pops the screen',
        (tester) async {
      SharedPreferences.setMockInitialValues({});
      var opened = false;
      await tester.pumpWidget(MaterialApp(
        home: Builder(
          builder: (context) => ElevatedButton(
            onPressed: () => Navigator.of(context).push(MaterialPageRoute(
              builder: (_) => PackOpenScreen(
                card: _testCard(foilTier: 2),
                onOpened: () => opened = true,
              ),
            )),
            child: const Text('open pack'),
          ),
        ),
      ));
      await tester.tap(find.text('open pack'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await _openPack(tester);
      expect(opened, isTrue);
      expect(find.text('Tier 2 · Full Art Holo'), findsOneWidget);
      await tester.ensureVisible(find.byKey(const Key('pack-done')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('pack-done')));
      // The pop transition's removal lands on a later frame, so
      // drive it out with several small pumps rather than one big
      // one (a single large pump leaves the popping route in the
      // tree in tests; the real app's 60fps frames don't have this
      // quirk).
      for (var i = 0; i < 6; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
      expect(find.text('open pack'), findsOneWidget);
      expect(find.byType(PackOpening), findsNothing);
    });

    testWidgets('re-pull reveal: a re-pulled foil card glows blue',
        (tester) async {
      // The re-pull path shows this same screen with the new card
      // (same serial, new foil tier) — the glow is the new tier's.
      SharedPreferences.setMockInitialValues({});
      await tester.pumpWidget(MaterialApp(
        home: Builder(
          builder: (context) => ElevatedButton(
            onPressed: () => Navigator.of(context).push(MaterialPageRoute(
              builder: (_) => PackOpenScreen(
                card: _testCard(foilTier: 2),
                onOpened: () {},
              ),
            )),
            child: const Text('open pack'),
          ),
        ),
      ));
      await tester.tap(find.text('open pack'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await _openPack(tester);
      final glow = tester.widget<PackGlow>(find.byType(PackGlow));
      expect(glow.color, const Color(0xFF3B82F6));
      expect(find.byKey(const Key('pack-card')), findsOneWidget);
    });

    testWidgets('skip calls onOpened and pops', (tester) async {
      SharedPreferences.setMockInitialValues({});
      var opened = false;
      await tester.pumpWidget(MaterialApp(
        home: Builder(
          builder: (context) => ElevatedButton(
            onPressed: () => Navigator.of(context).push(MaterialPageRoute(
              builder: (_) => PackOpenScreen(
                card: _testCard(),
                onOpened: () => opened = true,
              ),
            )),
            child: const Text('open pack'),
          ),
        ),
      ));
      await tester.tap(find.text('open pack'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await tester.ensureVisible(find.byKey(const Key('pack-skip')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('pack-skip')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(opened, isTrue);
      expect(find.text('open pack'), findsOneWidget);
    });
  });
}
