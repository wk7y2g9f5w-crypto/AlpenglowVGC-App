// Interactive pack opening tests (Cayden, 2026-12-10 18:20 + 20:03
// MST, pack tiers 2026-12-10 23:01 + 23:04 MST): tier picker, the
// 5-identical-pack carousel, slice-to-open, the Rips-style back-first
// reveal (tap to speed up, flip to the front), tier glow colours, no
// glow for no foil, and the PackOpenScreen used for mint + re-pull
// reveals.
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

TradingCard _testCard({int foilTier = 0, String? mintedAt}) =>
    TradingCard.fromJson({
      'id': 1,
      'guild_id': '1552784688576466994',
      'discord_id': '777',
      'golfplus_username': 'Alumec',
      'card_season': 'S1',
      'serial': 'GGA-S1-0001',
      'rarity': 'rare',
      'edition': '1/1',
      'minted_at': mintedAt ?? '2026-12-09T08:20:00+00:00',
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

const _bunker = PackTier.bunker;
const _ace = PackTier(
  id: 'ace',
  name: 'Ace',
  colour: 0xFFA855F7,
  costCredits: 500,
  oddsMultiplier: 20.25,
);

Widget _pumpPackOpening(WidgetTester tester, TradingCard card,
    {List<PackTier> availableTiers = const [],
    int baseCost = 0,
    Future<TradingCard> Function(String tierId)? rollCard,
    ValueChanged<TradingCard>? onRevealComplete,
    VoidCallback? onDone}) {
  // Mirrors PackOpenScreen: a full-screen stage, no scroll view.
  return MaterialApp(
    home: Scaffold(
      body: PackOpening(
        card: card,
        packTier: _bunker,
        availableTiers: availableTiers,
        baseCost: baseCost,
        rollCard: rollCard,
        onRevealComplete: onRevealComplete,
        onDone: onDone,
      ),
    ),
  );
}

/// Pumps [ms] of animation time in small frames (the reveal clock
/// advances per frame and clamps big hitches, like a real device).
Future<void> _pumpFor(WidgetTester tester, int ms) async {
  for (var i = 0; i < ms ~/ 50; i++) {
    await tester.pump(const Duration(milliseconds: 50));
  }
}

/// Swipes the carousel one pack to the left.
Future<void> _swipeCarousel(WidgetTester tester) async {
  await tester.drag(find.byKey(const Key('pack-carousel')), const Offset(-200, 0));
  await tester.pump();
  await _pumpFor(tester, 600);
}

/// Drives one full pack opening in a test: tap a pack, slice across
/// the seal, let the pack open and the card back emerge, tap to speed
/// up, flip, and let the interactive card take over.
Future<void> _openPack(WidgetTester tester, {int packIndex = 0}) async {
  await tester.tap(find.byKey(Key('pack-option-$packIndex')));
  await tester.pump();
  expect(find.byKey(const Key('pack-slice-zone')), findsOneWidget);
  await tester.drag(
      find.byKey(const Key('pack-slice-zone')), const Offset(300, 0));
  await tester.pump();
  // Seal lifts away; the card back starts emerging.
  await _pumpFor(tester, 1000);
  await tester.tap(find.byKey(const Key('pack-reveal-back')));
  await _pumpFor(tester, 3000);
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

  group('PackTier model', () {
    test('bunker is the free pack', () {
      expect(PackTier.bunker.id, 'bunker');
      expect(PackTier.bunker.costCredits, 0);
      expect(PackTier.bunker.oddsMultiplier, 1.0);
      expect(PackTier.bunker.oddsLabel, 'Regular odds');
      expect(PackTier.bunker.isOpenable, isTrue);
    });

    test('odds labels show the multiplier', () {
      expect(_ace.oddsLabel, '20.25× better foil odds');
      expect(
          const PackTier(
                  id: 'green',
                  name: 'Green',
                  colour: 0xFF0EA5E9,
                  costCredits: 0,
                  oddsMultiplier: 6.75)
              .oddsLabel,
          '6.75× better foil odds');
      expect(
          const PackTier(
                  id: 'rough',
                  name: 'Rough',
                  colour: 0xFFCA8A04,
                  costCredits: 0,
                  oddsMultiplier: 1.5)
              .oddsLabel,
          '1.5× better foil odds');
    });

    test('an unpriced tier is not openable; Bunker always is', () {
      const unpriced = PackTier(
          id: 'green',
          name: 'Green',
          colour: 0xFF0EA5E9,
          costCredits: 0,
          oddsMultiplier: 6.75);
      expect(unpriced.isOpenable, isFalse);
      expect(_ace.isOpenable, isTrue);
    });

    test('fromJson parses the server shape', () {
      final tier = PackTier.fromJson({
        'id': 'fairway',
        'name': 'Fairway',
        'colour': 0xFF22C55E,
        'cost_credits': 250,
        'odds_multiplier': 2.25,
      });
      expect(tier.id, 'fairway');
      expect(tier.colour, 0xFF22C55E);
      expect(tier.costCredits, 250);
      expect(tier.oddsMultiplier, 2.25);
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

  group('cardMintedAfterPackLaunch', () {
    test('cards minted before the launch get no pack', () {
      expect(cardMintedAfterPackLaunch(_testCard()), isFalse);
      expect(
          cardMintedAfterPackLaunch(
              _testCard(mintedAt: '2026-12-10T23:59:00+00:00')),
          isFalse);
    });

    test('cards minted from 2026-12-11 on get the pack', () {
      expect(
          cardMintedAfterPackLaunch(
              _testCard(mintedAt: '2026-12-11T00:00:00+00:00')),
          isTrue);
      expect(
          cardMintedAfterPackLaunch(
              _testCard(mintedAt: '2026-12-12T08:20:00+00:00')),
          isTrue);
    });
  });

  group('PackOpening widget', () {
    testWidgets('shows five IDENTICAL packs to choose from',
        (tester) async {
      await tester.pumpWidget(_pumpPackOpening(tester, _testCard()));
      // Only packs near the centre are built; the rest as you swipe.
      expect(find.byKey(const Key('pack-option-0')), findsOneWidget);
      expect(find.byKey(const Key('pack-option-1')), findsOneWidget);
      expect(find.text('BUNKER'), findsWidgets);
      expect(find.text('Pack 1 of 5'), findsOneWidget);
      expect(find.byKey(const Key('pack-skip')), findsOneWidget);
      expect(find.text('Pick a pack'), findsOneWidget);
      // Swipe through: every page is the same Bunker pack.
      for (var page = 2; page <= 5; page++) {
        await _swipeCarousel(tester);
        expect(find.text('Pack $page of 5'), findsOneWidget);
        expect(find.text('BUNKER'), findsWidgets);
      }
    });

    testWidgets('tapping a pack shows the slice zone', (tester) async {
      await tester.pumpWidget(_pumpPackOpening(tester, _testCard()));
      await tester.tap(find.byKey(const Key('pack-option-0')));
      await tester.pump();
      expect(find.byKey(const Key('pack-slice-zone')), findsOneWidget);
      expect(find.text('Slice it open'), findsOneWidget);
      expect(find.byKey(const Key('pack-back-to-packs')), findsOneWidget);
    });

    testWidgets('back to packs returns to the five packs',
        (tester) async {
      await tester.pumpWidget(_pumpPackOpening(tester, _testCard()));
      await tester.tap(find.byKey(const Key('pack-option-0')));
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

    testWidgets('tier picker shows when more than one tier is available',
        (tester) async {
      await tester.pumpWidget(_pumpPackOpening(tester, _testCard(),
          availableTiers: [_bunker, _ace], baseCost: 0));
      expect(find.text('Choose your pack'), findsOneWidget);
      expect(find.byKey(const Key('pack-tier-bunker')), findsOneWidget);
      expect(find.byKey(const Key('pack-tier-ace')), findsOneWidget);
      expect(find.text('Free'), findsOneWidget);
      expect(find.text('500 credits'), findsOneWidget);
      expect(find.text('20.25× better foil odds'), findsOneWidget);
      // Picking Ace goes to the carousel of identical Ace packs.
      await tester.tap(find.byKey(const Key('pack-tier-ace')));
      await tester.pump();
      expect(find.text('ACE'), findsWidgets);
      expect(find.text('Pack 1 of 5'), findsOneWidget);
      // Swipe to the last pack — still Ace.
      for (var page = 2; page <= 5; page++) {
        await _swipeCarousel(tester);
      }
      expect(find.text('Pack 5 of 5'), findsOneWidget);
      expect(find.text('ACE'), findsWidgets);
      // Back to the picker.
      await tester.tap(find.byKey(const Key('pack-back-to-tiers')));
      await tester.pump();
      expect(find.text('Choose your pack'), findsOneWidget);
    });

    testWidgets('one tier means no picker — straight to the carousel',
        (tester) async {
      await tester.pumpWidget(_pumpPackOpening(tester, _testCard(),
          availableTiers: [_bunker]));
      expect(find.text('Choose your pack'), findsNothing);
      expect(find.text('Pick a pack'), findsOneWidget);
      expect(find.byKey(const Key('pack-option-0')), findsOneWidget);
    });

    testWidgets('slice opens the pack and reveals the card',
        (tester) async {
      TradingCard? revealed;
      await tester.pumpWidget(_pumpPackOpening(tester, _testCard(),
          onRevealComplete: (c) => revealed = c));
      await _openPack(tester);
      expect(revealed, isNotNull);
      expect(revealed!.serial, 'GGA-S1-0001');
      expect(find.byKey(const Key('pack-card')), findsOneWidget);
      expect(find.byType(TradingCardWidget), findsOneWidget);
      expect(find.byKey(const Key('pack-done')), findsOneWidget);
    });

    testWidgets('the card comes out back-first, then flips to the front',
        (tester) async {
      await tester.pumpWidget(_pumpPackOpening(tester, _testCard()));
      await tester.tap(find.byKey(const Key('pack-option-0')));
      await tester.pump();
      await tester.drag(
          find.byKey(const Key('pack-slice-zone')), const Offset(300, 0));
      await tester.pump();
      await _pumpFor(tester, 1900);
      // Back first: the back's stat sections show, the front's
      // stat boxes do not, and the speed-up hint is up.
      expect(find.text('PERSONAL BESTS'), findsOneWidget);
      expect(find.text('PRO HCP'), findsNothing);
      expect(find.text('Tap to speed up'), findsOneWidget);
      // Tap to speed up -> flip -> front.
      await tester.tap(find.byKey(const Key('pack-reveal-back')));
      await _pumpFor(tester, 3000);
      expect(find.text('PRO HCP'), findsOneWidget);
      expect(find.byKey(const Key('pack-done')), findsOneWidget);
    });

    testWidgets('without a tap the back flips on its own after the hold',
        (tester) async {
      await tester.pumpWidget(_pumpPackOpening(tester, _testCard()));
      await tester.tap(find.byKey(const Key('pack-option-0')));
      await tester.pump();
      await tester.drag(
          find.byKey(const Key('pack-slice-zone')), const Offset(300, 0));
      await tester.pump();
      await _pumpFor(tester, 1000);
      expect(find.text('Tap to speed up'), findsOneWidget);
      // No tap: the hold ends and the flip runs on its own.
      await _pumpFor(tester, 4500);
      expect(find.text('PRO HCP'), findsOneWidget);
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
      expect(find.text('Tier 1 · Glossy Shine'), findsOneWidget);
    });

    testWidgets('tier 2 glows blue', (tester) async {
      await tester
          .pumpWidget(_pumpPackOpening(tester, _testCard(foilTier: 2)));
      await _openPack(tester);
      final glow = tester.widget<PackGlow>(find.byType(PackGlow));
      expect(glow.color, const Color(0xFF3B82F6));
      expect(find.text('Tier 2 · Golf Ball Border'), findsOneWidget);
    });

    testWidgets('tier 3 glows purple', (tester) async {
      await tester
          .pumpWidget(_pumpPackOpening(tester, _testCard(foilTier: 3)));
      await _openPack(tester);
      final glow = tester.widget<PackGlow>(find.byType(PackGlow));
      expect(glow.color, const Color(0xFFA855F7));
      expect(find.text('Tier 3 · Full Art Rainbow Foil'), findsOneWidget);
    });

    testWidgets('tier 4 glows gold', (tester) async {
      await tester
          .pumpWidget(_pumpPackOpening(tester, _testCard(foilTier: 4)));
      await _openPack(tester);
      final glow = tester.widget<PackGlow>(find.byType(PackGlow));
      expect(glow.color, const Color(0xFFEAB308));
      expect(find.text('Tier 4 · Purple & Gold Foil'), findsOneWidget);
    });

    testWidgets('re-pull roll runs at slice time with the chosen tier',
        (tester) async {
      var rolledTier = '';
      var rollCalls = 0;
      Future<TradingCard> roll(String tierId) async {
        rollCalls++;
        rolledTier = tierId;
        return _testCard(foilTier: 2);
      }

      TradingCard? revealed;
      await tester.pumpWidget(_pumpPackOpening(tester, _testCard(),
          rollCard: roll,
          onRevealComplete: (c) => revealed = c));
      await tester.tap(find.byKey(const Key('pack-option-0')));
      await tester.pump();
      // No roll before the slice.
      expect(rollCalls, 0);
      await tester.drag(
          find.byKey(const Key('pack-slice-zone')), const Offset(300, 0));
      await tester.pump();
      expect(rollCalls, 1);
      expect(rolledTier, 'bunker');
      await _pumpFor(tester, 1000);
      await tester.tap(find.byKey(const Key('pack-reveal-back')));
      await _pumpFor(tester, 3000);
      // The reveal shows the ROLLED card (tier 2, blue glow).
      expect(revealed, isNotNull);
      expect(revealed!.foilTier, 2);
      final glow = tester.widget<PackGlow>(find.byType(PackGlow));
      expect(glow.color, const Color(0xFF3B82F6));
    });

    testWidgets('a short slice near an edge does not roll', (tester) async {
      var rollCalls = 0;
      await tester.pumpWidget(_pumpPackOpening(tester, _testCard(),
          rollCard: (tierId) async {
        rollCalls++;
        return _testCard();
      }));
      await tester.tap(find.byKey(const Key('pack-option-0')));
      await tester.pump();
      final zone = tester.getRect(find.byKey(const Key('pack-slice-zone')));
      await tester.dragFrom(
          Offset(zone.right - 5, zone.center.dy), const Offset(30, 0));
      await tester.pump();
      expect(rollCalls, 0);
      expect(find.byKey(const Key('pack-slice-zone')), findsOneWidget);
    });

    testWidgets('a failed roll shows the error and lets you retry',
        (tester) async {
      Future<TradingCard> roll(String tierId) async {
        throw Exception('Golf+ is down');
      }

      await tester.pumpWidget(
          _pumpPackOpening(tester, _testCard(), rollCard: roll));
      await tester.tap(find.byKey(const Key('pack-option-0')));
      await tester.pump();
      await tester.drag(
          find.byKey(const Key('pack-slice-zone')), const Offset(300, 0));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.text('Could not open the pack — try again.'),
          findsOneWidget);
      expect(find.byKey(const Key('pack-retry')), findsOneWidget);
      // Retry goes back to the slice zone — nothing was consumed.
      await tester.tap(find.byKey(const Key('pack-retry')));
      await tester.pump();
      expect(find.byKey(const Key('pack-slice-zone')), findsOneWidget);
    });
  });

  group('PackOpenScreen (mint + re-pull reveal)', () {
    testWidgets('reveal calls onOpened; Done pops the screen',
        (tester) async {
      SharedPreferences.setMockInitialValues({});
      TradingCard? revealed;
      await tester.pumpWidget(MaterialApp(
        home: Builder(
          builder: (context) => ElevatedButton(
            onPressed: () => Navigator.of(context).push(MaterialPageRoute(
              builder: (_) => PackOpenScreen(
                card: _testCard(foilTier: 2),
                onRevealed: (c) => revealed = c,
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
      expect(revealed, isNotNull);
      expect(revealed!.foilTier, 2);
      expect(find.text('Tier 2 · Golf Ball Border'), findsOneWidget);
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

  group('showCardPackOpening gating', () {
    testWidgets('a card minted before the launch gets no pack',
        (tester) async {
      SharedPreferences.setMockInitialValues({});
      await tester.pumpWidget(MaterialApp(
        home: Builder(
          builder: (context) => ElevatedButton(
            onPressed: () => showCardPackOpening(context,
                card: _testCard(), portraitFetcher: null),
            child: const Text('open pack'),
          ),
        ),
      ));
      await tester.tap(find.text('open pack'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.byType(PackOpening), findsNothing);
    });

    testWidgets('a card minted after the launch gets the pack',
        (tester) async {
      SharedPreferences.setMockInitialValues({});
      await tester.pumpWidget(MaterialApp(
        home: Builder(
          builder: (context) => ElevatedButton(
            onPressed: () => showCardPackOpening(context,
                card: _testCard(
                    mintedAt: '2026-12-12T08:20:00+00:00'),
                portraitFetcher: null),
            child: const Text('open pack'),
          ),
        ),
      ));
      await tester.tap(find.text('open pack'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.byType(PackOpening), findsOneWidget);
      // Pop it (Skip) so the module-level showing guard resets
      // for later tests.
      await tester.ensureVisible(find.byKey(const Key('pack-skip')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('pack-skip')));
      await tester.pump();
      for (var i = 0; i < 6; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
      expect(find.byType(PackOpening), findsNothing);
    });
  });
}
