// Trading-card widget tests: front/back content, tap-to-flip, and
// narrow-screen fit (a RenderFlex overflow fails the test).
//
// Note: TradingCardWidget runs a 16ms auto-spin timer, so tests pump
// with explicit durations instead of pumpAndSettle (which never
// settles while the timer is alive).

import 'dart:convert';
import 'dart:typed_data';

import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/widgets/trading_card.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

/// A 1x1 transparent PNG, for stubbing a generated portrait fetch.
final Uint8List _pngBytes = base64Decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==');

/// True when the widget tree holds an [Image] backed by [T].
bool _hasImageOf<T extends ImageProvider>(WidgetTester tester) =>
    find
        .byWidgetPredicate((w) => w is Image && w.image is T)
        .evaluate()
        .isNotEmpty;

Map<String, dynamic> _alumecCardJson() => {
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
        'partial': false,
      },
      'featured': {
        'course': 'The Cliffs',
        'score': 58,
        'to_par': -13,
        'date': '2026-11-14',
        'label': 'Tournament Win',
      },
      'avatar_traits': {
        'cap_colour': 'navy',
        'cap_style': 'backwards',
        'jersey_colour': 'black',
        'facial_hair': 'goatee',
        'expression': 'smile',
        'background': 'stadium lights',
        'pose': 'club over shoulder',
      },
    };

Future<void> _pumpCard(WidgetTester tester, TradingCard card,
    {double width = 360,
    Key? key,
    bool statsHidden = false,
    PortraitFetcher? portraitFetcher}) async {
  await tester.pumpWidget(
    MaterialApp(
      home: Scaffold(
        // Scrollable so the card + controls never overflow the 600px
        // test viewport; the real Profile tab is a ListView anyway.
        body: SingleChildScrollView(
          child: Center(
            child: SizedBox(
                width: width,
                child: TradingCardWidget(
                    key: key,
                    card: card,
                    statsHidden: statsHidden,
                    portraitFetcher: portraitFetcher)),
          ),
        ),
      ),
    ),
  );
  await tester.pump();
}

/// Pump enough frames for a portrait fetch future + image decode to
/// land (the fetch resolves on a microtask, the decode is async).
Future<void> _settlePortrait(WidgetTester tester) async {
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 100));
  await tester.pump(const Duration(milliseconds: 100));
}

/// Advance the auto-spin/flip timer by [ticks] 16ms steps.
Future<void> _tick(WidgetTester tester, [int ticks = 1]) async {
  for (var i = 0; i < ticks; i++) {
    await tester.pump(const Duration(milliseconds: 16));
  }
}

/// Gradient colours of the [Container] with the given key — for
/// telling the foil tiers apart (border and nameplate gradients
/// differ per tier).
List<Color> _gradientColors(WidgetTester tester, String key) {
  final container =
      tester.widget<Container>(find.byKey(Key(key)));
  final decoration = container.decoration as BoxDecoration;
  final gradient = decoration.gradient as LinearGradient;
  return gradient.colors;
}

/// The foil shine layer's gradient — the [Container] inside the
/// keyed shimmer widget.
LinearGradient _shineGradient(WidgetTester tester) {
  final container = tester.widget<Container>(find.descendant(
      of: find.byKey(const Key('foil-shimmer')),
      matching: find.byType(Container)));
  return (container.decoration as BoxDecoration).gradient
      as LinearGradient;
}

/// True when [c] carries no hue at all (red = green = blue) —
/// the basic glossy foil must be neutral in every stop.
bool _isNeutral(Color c) {
  final v = c.toARGB32();
  return ((v >> 16) & 0xFF) == ((v >> 8) & 0xFF) &&
      ((v >> 8) & 0xFF) == (v & 0xFF);
}

void main() {
  // The generated-portrait cache is static: reset it per test so
  // one test's fetch never satisfies the next test's.
  setUp(() => GeneratedPortraitCache.clearForTest());

  testWidgets('front shows the v4 layout for a full card',
      (WidgetTester tester) async {
    final card = TradingCard.fromJson(_alumecCardJson());
    await _pumpCard(tester, card);

    expect(find.text('GGA TEAMS • SEASON 1'), findsOneWidget);
    expect(find.text('RARE'), findsOneWidget);
    // Twice: name plate + footer OWNER.
    expect(find.text('ALUMEC'), findsNWidgets(2));
    expect(find.text('+4.687'), findsOneWidget);
    expect(find.text('+8.26'), findsOneWidget);
    expect(find.text('-13'), findsOneWidget);
    expect(find.text('CLIFFS • NOV 14'), findsOneWidget);
    expect(
        find.text('TOURNAMENT WIN — THE CLIFFS • 58 (-13) • NOV 14, 2026'),
        findsOneWidget);
    expect(find.text('GGA-S1-0001'), findsOneWidget);
    expect(find.text('Stats as of Dec 9, 2026 • Source: Golf+'),
        findsOneWidget);
    // Back-only content stays hidden on the front.
    expect(find.text('PERSONAL BESTS'), findsNothing);
  });

  testWidgets('mythic card shows the MYTHIC badge in the top colour',
      (WidgetTester tester) async {
    // Rarity/foil blend (Cayden, 2026-12-10 23:49 MST): a
    // Legendary base + Tier 2 foil displays as Mythic — the new
    // top rung above Legendary. The JSON carries both the blended
    // rarity and the base.
    final json = _alumecCardJson()
      ..['rarity'] = 'mythic'
      ..['base_rarity'] = 'legendary'
      ..['foil_tier'] = 2;
    final card = TradingCard.fromJson(json);
    expect(card.rarity, 'mythic');
    expect(card.rarityLabel, 'MYTHIC');
    expect(card.baseRarity, 'legendary');
    await _pumpCard(tester, card);

    expect(find.text('MYTHIC'), findsOneWidget);
    expect(find.text('RARE'), findsNothing);
  });

  testWidgets('tap flips to the back with the full stat breakdown',
      (WidgetTester tester) async {
    final card = TradingCard.fromJson(_alumecCardJson());
    await _pumpCard(tester, card);

    await tester.tap(find.byType(TradingCardWidget));
    await _tick(tester, 40); // let the flip animation finish

    expect(find.text('STROKES GAINED'), findsOneWidget);
    expect(find.text('+8.26'), findsOneWidget);
    expect(find.text('+0.40'), findsOneWidget);
    expect(find.text('+2.69'), findsOneWidget);
    expect(find.text('+4.89'), findsOneWidget);
    expect(find.text('PERSONAL BESTS'), findsOneWidget);
    expect(find.text('509.4 YDS'), findsOneWidget);
    expect(find.text('225.7 YDS'), findsOneWidget);
    expect(find.text('SCORING TOTALS'), findsOneWidget);
    expect(find.text('3496'), findsOneWidget);
    expect(find.text('GGA-S1-0001'), findsOneWidget);
    // Front-only content is gone.
    expect(find.text('TOURNAMENT WIN — THE CLIFFS • 58 (-13) • NOV 14, 2026'),
        findsNothing);
  });

  testWidgets('drag spins without crashing', (WidgetTester tester) async {
    final card = TradingCard.fromJson(_alumecCardJson());
    await _pumpCard(tester, card);

    await tester.drag(find.byType(TradingCardWidget), const Offset(200, 0));
    await _tick(tester, 10);
    // Either face may be showing after a long drag; the widget must
    // still be alive and showing card content.
    expect(
        find.text('GGA TEAMS • SEASON 1').evaluate().isNotEmpty ||
            find.text('PERSONAL BESTS').evaluate().isNotEmpty,
        isTrue);
  });

  testWidgets('narrow widths fit both faces without overflow',
      (WidgetTester tester) async {
    final card = TradingCard.fromJson(_alumecCardJson());
    for (final width in [300.0, 280.0]) {
      // Fresh key per width: without one the framework reuses the
      // previous pump's State, so the second width would start on
      // the back face the first width's tap left it on.
      await _pumpCard(tester, card, width: width, key: ValueKey(width));
      await _tick(tester, 5);
      // Twice: name plate + footer OWNER.
      expect(find.text('ALUMEC'), findsNWidgets(2));
      await tester.tap(find.byType(TradingCardWidget));
      await _tick(tester, 40);
      expect(find.text('SCORING TOTALS'), findsOneWidget);
    }
  });

  testWidgets('partial card without a featured round degrades gracefully',
      (WidgetTester tester) async {
    final json = _alumecCardJson()
      ..['stats'] = {
        'pro_handicap_display': '+4.687',
        'partial': true,
      }
      ..['featured'] = null
      ..['rarity'] = 'common';
    final card = TradingCard.fromJson(json);
    await _pumpCard(tester, card);

    expect(find.text('COMMON'), findsOneWidget);
    expect(find.text('+4.687'), findsOneWidget);
    // No featured round: third box falls back to the best round, and
    // with no best round either it shows a dash.
    expect(find.text('—'), findsWidgets);
    expect(
        find.text(
            'Partial stats — refresh your card to fill in • Source: Golf+'),
        findsOneWidget);
    // Back: every missing stat is a dash, not a crash.
    await tester.tap(find.byType(TradingCardWidget));
    await _tick(tester, 40);
    expect(find.text('STROKES GAINED'), findsOneWidget);
  });

  testWidgets('portrait shown when the card carries an avatar asset',
      (WidgetTester tester) async {
    // A real bundled asset: the test-only placed id 777 has no file
    // (no placed portraits exist since Alumec's Josh was un-placed
    // 2026-12-10), and Image.asset for a missing file falls back to
    // the placeholder initials — so the render half of this test
    // uses a stash asset, which the widget renders identically.
    final json = _alumecCardJson()
      ..['avatar_asset'] = 'assets/avatars/stash/stash-07.webp';
    final card = TradingCard.fromJson(json);
    expect(card.avatarAsset,
        'assets/avatars/stash/stash-07.webp');
    await _pumpCard(tester, card);
    await _tick(tester, 5);

    // The avatar asset is an Image; the placeholder's
    // initials are not drawn on top of it.
    expect(find.byType(Image), findsOneWidget);
    expect(find.text('AL'), findsNothing);
  });

  testWidgets('hidden stats show a message on the back, front stays visible',
      (WidgetTester tester) async {
    // Hide-my-stats (Cayden, 2026-12-09): the back hides, the front
    // — avatar, wins, handicap, rarity — is always visible.
    final card = TradingCard.fromJson(_alumecCardJson());
    await _pumpCard(tester, card, statsHidden: true);

    expect(find.text('ALUMEC'), findsNWidgets(2));
    expect(find.text('+4.687'), findsOneWidget);
    expect(find.text('RARE'), findsOneWidget);
    await tester.tap(find.byType(TradingCardWidget));
    await _tick(tester, 40);
    expect(find.text('Stats hidden by this player'), findsOneWidget);
    expect(find.text('PERSONAL BESTS'), findsNothing);
    expect(find.text('SCORING TOTALS'), findsNothing);
  });

  testWidgets('placeholder only when the card has no avatar asset',
      (WidgetTester tester) async {
    final card = TradingCard.fromJson(_alumecCardJson());
    expect(card.avatarAsset, isNull);
    await _pumpCard(tester, card);
    await _tick(tester, 5);

    expect(find.byType(Image), findsNothing);
    // Placeholder shoulders carry the player's initials.
    expect(find.text('AL'), findsOneWidget);
  });

  test('model parsing is defensive on empty payloads', () {
    final card = TradingCard.fromJson({});
    expect(card.rarity, 'common');
    // base_rarity defaults to the displayed rarity when absent.
    expect(card.baseRarity, 'common');
    expect(card.seasonLabel, 'SEASON 1');
    expect(card.stats, isNull);
    expect(card.featured, isNull);
    expect(card.isPartial, isTrue);

    final partial = TradingCard.fromJson({
      'golfplus_username': 'Bob',
      'card_season': 'S2',
      'serial': 'GGA-S2-0007',
      'rarity': 'EPIC',
      'stats': {'partial': true},
    });
    expect(partial.seasonLabel, 'SEASON 2');
    expect(partial.rarityLabel, 'EPIC');
    expect(partial.stats!.partial, isTrue);

    // Random features stored at mint + photo flag (Cayden, 2026-12-09).
    final withFeatures = TradingCard.fromJson({
      'golfplus_username': 'Bob',
      'discord_id': '999',
      'card_season': 'S1',
      'serial': 'GGA-S1-0009',
      'rarity': 'common',
      'avatar_traits': {'cap_colour': 'navy'},
      'avatar_features': {
        'hair': 'curly',
        'cap_colour': 'teal',
        'cap_style': 'backwards',
        'jersey_colour': 'black',
        'facial_hair': 'goatee',
        'expression': 'grin',
        'background': 'sunset',
        'pose': 'pointing',
      },
      'has_card_photo': true,
    });
    expect(withFeatures.avatarFeatures?.hair, 'curly');
    expect(withFeatures.avatarFeatures?.capColour, 'teal');
    expect(withFeatures.hasCardPhoto, isTrue);
    expect(withFeatures.avatarAsset, isNull);
    // No features / no photo on older cards: null + false, never a crash.
    expect(partial.avatarFeatures, isNull);
    expect(partial.hasCardPhoto, isFalse);
  });

  test('avatar_source tracks where the likeness reference came from',
      () {
    // Golf+ avatar reference (Cayden, 2026-12-09).
    final golfplus = TradingCard.fromJson({
      'golfplus_username': 'Alumec',
      'discord_id': '777',
      'card_season': 'S1',
      'serial': 'GGA-S1-0001',
      'rarity': 'common',
      'has_card_photo': true,
      'avatar_source': 'golfplus',
    });
    expect(golfplus.hasCardPhoto, isTrue);
    expect(golfplus.avatarSource, 'golfplus');

    // Uploaded photo.
    final upload = TradingCard.fromJson({
      'golfplus_username': 'Bob',
      'discord_id': '999',
      'card_season': 'S1',
      'serial': 'GGA-S1-0009',
      'rarity': 'common',
      'has_card_photo': true,
      'avatar_source': 'upload',
    });
    expect(upload.avatarSource, 'upload');

    // No reference on file, and older payloads without the field:
    // null, never a crash.
    final none = TradingCard.fromJson({
      'golfplus_username': 'Bob',
      'discord_id': '999',
      'card_season': 'S1',
      'serial': 'GGA-S1-0010',
      'rarity': 'common',
      'has_card_photo': false,
    });
    expect(none.avatarSource, isNull);
    final blank = TradingCard.fromJson({
      'golfplus_username': 'Bob',
      'discord_id': '999',
      'card_season': 'S1',
      'serial': 'GGA-S1-0011',
      'rarity': 'common',
      'has_card_photo': true,
      'avatar_source': '  ',
    });
    expect(blank.avatarSource, isNull);
  });

  test('stash avatar asset and hide-stats flags parse', () {
    // Stash auto-assign (Cayden, 2026-12-09): the avatar asset is a
    // stash path, parsed like any placed portrait.
    final stash = TradingCard.fromJson({
      'golfplus_username': 'Bob',
      'discord_id': '999',
      'card_season': 'S1',
      'serial': 'GGA-S1-0009',
      'rarity': 'common',
      'avatar_asset': 'assets/avatars/stash/stash-07.webp',
    });
    expect(stash.avatarAsset, 'assets/avatars/stash/stash-07.webp');

    // Hide-my-stats (Cayden, 2026-12-09): hide_stats is the owner's
    // own flag; stats_hidden marks a response with the back omitted.
    final hidden = TradingCard.fromJson({
      'golfplus_username': 'Bob',
      'discord_id': '999',
      'card_season': 'S1',
      'serial': 'GGA-S1-0009',
      'rarity': 'common',
      'hide_stats': true,
      'stats_hidden': true,
    });
    expect(hidden.hideStats, isTrue);
    expect(hidden.statsHidden, isTrue);

    // Defaults: visible, never a crash on older payloads.
    final plain = TradingCard.fromJson({
      'golfplus_username': 'Bob',
      'discord_id': '999',
      'card_season': 'S1',
      'serial': 'GGA-S1-0010',
      'rarity': 'common',
    });
    expect(plain.hideStats, isFalse);
    expect(plain.statsHidden, isFalse);
  });

  test('generated portrait fields parse, missing tolerated', () {
    // Portrait automation (2026-12-09): card JSON gains avatar_url +
    // portrait_status. Older payloads without them parse to null.
    final ready = TradingCard.fromJson({
      'golfplus_username': 'Bob',
      'discord_id': '999',
      'card_season': 'S1',
      'serial': 'GGA-S1-0009',
      'rarity': 'common',
      'avatar_url': '/api/players/999/card/portrait',
      'portrait_status': 'ready',
    });
    expect(ready.avatarUrl, '/api/players/999/card/portrait');
    expect(ready.portraitStatus, 'ready');
    expect(ready.portraitReady, isTrue);
    expect(ready.portraitPending, isFalse);

    final pending = TradingCard.fromJson({
      'golfplus_username': 'Bob',
      'discord_id': '999',
      'card_season': 'S1',
      'serial': 'GGA-S1-0009',
      'rarity': 'common',
      'avatar_url': '/api/players/999/card/portrait',
      'portrait_status': 'pending',
    });
    expect(pending.portraitReady, isFalse);
    expect(pending.portraitPending, isTrue);

    // Ready without a URL is not showable; failed is not ready.
    final noUrl = TradingCard.fromJson({
      'golfplus_username': 'Bob',
      'discord_id': '999',
      'card_season': 'S1',
      'serial': 'GGA-S1-0009',
      'rarity': 'common',
      'portrait_status': 'ready',
    });
    expect(noUrl.avatarUrl, isNull);
    expect(noUrl.portraitReady, isFalse);
    final failed = TradingCard.fromJson({
      'golfplus_username': 'Bob',
      'discord_id': '999',
      'card_season': 'S1',
      'serial': 'GGA-S1-0009',
      'rarity': 'common',
      'avatar_url': '/api/players/999/card/portrait',
      'portrait_status': 'failed',
    });
    expect(failed.portraitReady, isFalse);
    expect(failed.portraitPending, isFalse);

    // Blank URL / status and older payloads: null, never a crash.
    final blank = TradingCard.fromJson({
      'golfplus_username': 'Bob',
      'discord_id': '999',
      'card_season': 'S1',
      'serial': 'GGA-S1-0009',
      'rarity': 'common',
      'avatar_url': '   ',
      'portrait_status': '  ',
    });
    expect(blank.avatarUrl, isNull);
    expect(blank.portraitStatus, isNull);
    expect(blank.portraitReady, isFalse);
    final old = TradingCard.fromJson({
      'golfplus_username': 'Bob',
      'discord_id': '999',
      'card_season': 'S1',
      'serial': 'GGA-S1-0009',
      'rarity': 'common',
    });
    expect(old.avatarUrl, isNull);
    expect(old.portraitStatus, isNull);
    expect(old.portraitReady, isFalse);
    expect(old.portraitPending, isFalse);
  });

  testWidgets('generated portrait shown when avatar_url + ready',
      (WidgetTester tester) async {
    final json = _alumecCardJson()
      ..['avatar_url'] = '/api/players/777/card/portrait'
      ..['portrait_status'] = 'ready';
    final card = TradingCard.fromJson(json);
    expect(card.portraitReady, isTrue);
    await _pumpCard(tester, card,
        portraitFetcher: (url, {version}) async => _pngBytes);
    await _settlePortrait(tester);

    // The fetched bytes are the art — a memory image, not the
    // placeholder's initials.
    expect(_hasImageOf<MemoryImage>(tester), isTrue);
    expect(find.text('AL'), findsNothing);
  });

  testWidgets('placed portrait still wins over avatar_url',
      (WidgetTester tester) async {
    final json = _alumecCardJson()
      ..['avatar_asset'] = 'assets/avatars/777.webp'
      ..['avatar_url'] = '/api/players/777/card/portrait'
      ..['portrait_status'] = 'ready';
    final card = TradingCard.fromJson(json);
    var calls = 0;
    await _pumpCard(tester, card, portraitFetcher: (url, {version}) async {
      calls++;
      return _pngBytes;
    });
    await _settlePortrait(tester);
    await _tick(tester, 10);

    // The bundled portrait is the art and the generated one is never
    // even fetched.
    expect(calls, 0);
    expect(_hasImageOf<AssetImage>(tester), isTrue);
    expect(_hasImageOf<MemoryImage>(tester), isFalse);
  });

  testWidgets('pending portrait falls back to placeholder, no fetch',
      (WidgetTester tester) async {
    final json = _alumecCardJson()
      ..['avatar_url'] = '/api/players/777/card/portrait'
      ..['portrait_status'] = 'pending';
    final card = TradingCard.fromJson(json);
    var calls = 0;
    await _pumpCard(tester, card, portraitFetcher: (url, {version}) async {
      calls++;
      return _pngBytes;
    });
    await _settlePortrait(tester);

    // Still generating: stash/placeholder art, no fetch, no spinner
    // over the art — just the quiet note under the card.
    expect(calls, 0);
    expect(_hasImageOf<MemoryImage>(tester), isFalse);
    expect(find.text('AL'), findsOneWidget);
    expect(find.text('Portrait generating…'), findsOneWidget);
  });

  testWidgets('failed portrait falls back silently, no note',
      (WidgetTester tester) async {
    final json = _alumecCardJson()
      ..['avatar_url'] = '/api/players/777/card/portrait'
      ..['portrait_status'] = 'failed';
    final card = TradingCard.fromJson(json);
    var calls = 0;
    await _pumpCard(tester, card, portraitFetcher: (url, {version}) async {
      calls++;
      return _pngBytes;
    });
    await _settlePortrait(tester);

    expect(calls, 0);
    expect(_hasImageOf<MemoryImage>(tester), isFalse);
    expect(find.text('AL'), findsOneWidget);
    // No error banner on the card for a failed generation.
    expect(find.text('Portrait generating…'), findsNothing);
  });

  testWidgets('portrait fetch error or 404 falls back to placeholder',
      (WidgetTester tester) async {
    final json = _alumecCardJson()
      ..['avatar_url'] = '/api/players/777/card/portrait'
      ..['portrait_status'] = 'ready';
    final card = TradingCard.fromJson(json);

    // Network/auth error while fetching.
    await _pumpCard(tester, card, portraitFetcher: (url, {version}) async {
      throw StateError('boom');
    });
    await _settlePortrait(tester);
    expect(_hasImageOf<MemoryImage>(tester), isFalse);
    expect(find.text('AL'), findsOneWidget);

    // 404 (fetcher returns null): same fallback, no crash.
    await _pumpCard(tester, card,
        key: const ValueKey('null-fetch'),
        portraitFetcher: (url, {version}) async => null);
    await _settlePortrait(tester);
    expect(_hasImageOf<MemoryImage>(tester), isFalse);
    expect(find.text('AL'), findsOneWidget);
  });

  testWidgets('portrait fetched once per version, refetched on change',
      (WidgetTester tester) async {
    var calls = 0;
    String? lastVersion;
    Future<Uint8List?> countingFetch(String url, {String? version}) async {
      calls++;
      lastVersion = version;
      return _pngBytes;
    }

    final json = _alumecCardJson()
      ..['avatar_url'] = '/api/players/777/card/portrait'
      ..['portrait_status'] = 'ready';
    final card = TradingCard.fromJson(json);
    await _pumpCard(tester, card, portraitFetcher: countingFetch);
    await _settlePortrait(tester);
    // The spin timer rebuilds every 16ms — none of those rebuilds
    // re-fetches.
    await _tick(tester, 20);
    expect(calls, 1);
    expect(lastVersion, '2026-12-09T08:20:00+00:00');
    expect(_hasImageOf<MemoryImage>(tester), isTrue);

    // Same URL, new updated_at (portrait regenerated): one refetch.
    final refreshed = TradingCard.fromJson(json
      ..['updated_at'] = '2026-12-09T19:00:00+00:00');
    await _pumpCard(tester, refreshed, portraitFetcher: countingFetch);
    await _settlePortrait(tester);
    expect(calls, 2);
    expect(lastVersion, '2026-12-09T19:00:00+00:00');
    expect(_hasImageOf<MemoryImage>(tester), isTrue);

    // Same updated_at, new portrait_version (void/regenerate —
    // Baron, 2026-12-10): the card's updated_at never moves on a
    // regenerate, so the portrait version is the cache-buster.
    // One refetch, with the new version.
    final regenerated = TradingCard.fromJson(json
      ..['portrait_version'] = '2026-12-09T20:00:00+00:00');
    await _pumpCard(tester, regenerated, portraitFetcher: countingFetch);
    await _settlePortrait(tester);
    expect(calls, 3);
    expect(lastVersion, '2026-12-09T20:00:00+00:00');
    expect(_hasImageOf<MemoryImage>(tester), isTrue);
  });
  testWidgets('flipping front-back-front keeps the portrait, no refetch',
      (WidgetTester tester) async {
    // Placeholder flash (Goodknight, 2026-12-09): the hidden face
    // leaves the tree past 90 degrees, disposing _AvatarArtState
    // and its fetched bytes -- every spin/flip re-fetched the
    // portrait and the trait-drawn placeholder flashed. The
    // in-memory cache serves a remount synchronously instead.
    final json = _alumecCardJson()
      ..['avatar_url'] = '/api/players/777/card/portrait'
      ..['portrait_status'] = 'ready';
    final card = TradingCard.fromJson(json);
    var calls = 0;
    await _pumpCard(tester, card, portraitFetcher: (url, {version}) async {
      calls++;
      return _pngBytes;
    });
    await _settlePortrait(tester);
    expect(calls, 1);
    expect(_hasImageOf<MemoryImage>(tester), isTrue);
    expect(find.text('AL'), findsNothing);

    // Flip to the back: the front face (and its _AvatarArtState)
    // leaves the tree entirely.
    await tester.tap(find.byType(TradingCardWidget));
    await _tick(tester, 40);
    expect(find.text('PERSONAL BESTS'), findsOneWidget);

    // Flip back to the front: the portrait is there at once -- no
    // second fetch, and the placeholder never reappears.
    await tester.tap(find.byType(TradingCardWidget));
    await _tick(tester, 40);
    expect(_hasImageOf<MemoryImage>(tester), isTrue);
    expect(find.text('AL'), findsNothing);
    expect(calls, 1);
  });

  testWidgets('version bump refetches exactly once after a flip',
      (WidgetTester tester) async {
    // A regenerated portrait (void/regenerate) must still appear:
    // a new version/status refetches once, even with the cache.
    final json = _alumecCardJson()
      ..['avatar_url'] = '/api/players/777/card/portrait'
      ..['portrait_status'] = 'ready';
    final card = TradingCard.fromJson(json);
    var calls = 0;
    Future<Uint8List?> countingFetch(String url, {String? version}) async {
      calls++;
      return _pngBytes;
    }

    await _pumpCard(tester, card, portraitFetcher: countingFetch);
    await _settlePortrait(tester);
    expect(calls, 1);
    await tester.tap(find.byType(TradingCardWidget));
    await _tick(tester, 40);
    await tester.tap(find.byType(TradingCardWidget));
    await _tick(tester, 40);
    expect(calls, 1);

    // Same URL, new updated_at: the flip back refetches once.
    final refreshed = TradingCard.fromJson(json
      ..['updated_at'] = '2026-12-09T19:00:00+00:00');
    await _pumpCard(tester, refreshed,
        key: const ValueKey('refreshed'), portraitFetcher: countingFetch);
    await _settlePortrait(tester);
    expect(calls, 2);
    expect(_hasImageOf<MemoryImage>(tester), isTrue);
  });

  test('portrait lock + placed flags parse', () {
    // Portrait rules (Cayden, 2026-12-09): the card JSON carries
    // the lock state and the placed flag for the Profile photo
    // section.
    final locked = TradingCard.fromJson({
      'golfplus_username': 'Bob',
      'discord_id': '999',
      'card_season': 'S1',
      'serial': 'GGA-S1-0009',
      'rarity': 'common',
      'portrait_status': 'ready',
      'portrait_version': '2026-12-09T19:30:00+00:00',
      'next_portrait_eligible_at': '2027-08-10T12:00:00+00:00',
      'portrait_lock_reason': 'grace_regens_used',
    });
    expect(locked.portraitLocked, isTrue);
    expect(locked.portraitLockReason, 'grace_regens_used');
    expect(locked.portraitVersion, '2026-12-09T19:30:00+00:00');
    expect(locked.nextPortraitEligibleAt,
        DateTime.parse('2027-08-10T12:00:00+00:00'));

    final placed = TradingCard.fromJson({
      'golfplus_username': 'Alumec',
      'discord_id': '777',
      'card_season': 'S1',
      'serial': 'GGA-S1-0001',
      'rarity': 'common',
      'avatar_asset': 'assets/avatars/777.webp',
      'placed': true,
      'has_card_photo': true,
    });
    expect(placed.placed, isTrue);
    expect(placed.hasCardPhoto, isTrue);

    final plain = TradingCard.fromJson({
      'golfplus_username': 'Bob',
      'discord_id': '999',
      'card_season': 'S1',
      'serial': 'GGA-S1-0010',
      'rarity': 'common',
    });
    expect(plain.portraitLocked, isFalse);
    expect(plain.placed, isFalse);
    expect(plain.nextPortraitEligibleAt, isNull);
    expect(plain.portraitLockReason, isNull);
  });

  test('foil tier parses, defaults to 0', () {
    // Foil tiers (Cayden, 2026-12-10 14:41 MST): the card JSON
    // carries `foil_tier` (0-4); older responses without it read
    // as no foil.
    final tier3 = TradingCard.fromJson(
        _alumecCardJson()..['foil_tier'] = 3);
    expect(tier3.foilTier, 3);
    final plain = TradingCard.fromJson(_alumecCardJson());
    expect(plain.foilTier, 0);
    final explicit = TradingCard.fromJson(
        _alumecCardJson()..['foil_tier'] = 0);
    expect(explicit.foilTier, 0);
  });

  testWidgets('tier 1 card is just a glossy shine, no rainbow',
      (WidgetTester tester) async {
    // Tier 1 restyled (Cayden, 2026-12-11): the clean rainbow
    // was too good looking to be the basic, so the basic foil is
    // one neutral white specular sweep — grey edge, grey
    // nameplate, clear/white shine, no hue anywhere. Headshot
    // layout, no full art.
    final card = TradingCard.fromJson(
        _alumecCardJson()..['foil_tier'] = 1);
    await _pumpCard(tester, card);

    expect(find.byKey(const Key('foil-border')), findsOneWidget);
    expect(find.byKey(const Key('foil-shimmer')), findsOneWidget);
    expect(find.byKey(const Key('foil-nameplate')), findsOneWidget);
    expect(find.byKey(const Key('foil-full-art')), findsNothing);
    expect(find.byKey(const Key('foil-dimples')), findsNothing);
    expect(find.byKey(const Key('foil-golf-ball-border')),
        findsNothing);
    expect(_gradientColors(tester, 'foil-border'), const [
      Color(0xFF8A8A8A),
      Color(0xFFF2F2F2),
      Color(0xFFB8B8B8),
      Color(0xFFE6E6E6),
      Color(0xFF8A8A8A),
    ]);
    expect(_gradientColors(tester, 'foil-nameplate').first,
        const Color(0xFFD9D9D9));
    // The shine is a narrow white band: clear at both ends, 8%
    // shoulders, a 25% peak pinned through the middle.
    final shine = _shineGradient(tester);
    expect(shine.colors, const [
      Color(0x00FFFFFF),
      Color(0x00FFFFFF),
      Color(0x14FFFFFF),
      Color(0x40FFFFFF),
      Color(0x14FFFFFF),
      Color(0x00FFFFFF),
      Color(0x00FFFFFF),
    ]);
    expect(shine.stops, [0.0, 0.34, 0.44, 0.50, 0.56, 0.66, 1.0]);
    // No rainbow anywhere in the basic treatment.
    for (final c in [
      ..._gradientColors(tester, 'foil-border'),
      ..._gradientColors(tester, 'foil-nameplate'),
      ...shine.colors,
    ]) {
      expect(_isNeutral(c), isTrue, reason: '$c carries a hue');
    }
    expect(find.text('GGA-S1-0001'), findsOneWidget);

    // Flip to the back: the glossy treatment rides along — the
    // card is foil on both faces.
    await tester.tap(find.byType(TradingCardWidget));
    await _tick(tester, 40);
    expect(find.text('PERSONAL BESTS'), findsOneWidget);
    expect(find.byKey(const Key('foil-border')), findsOneWidget);
    expect(find.byKey(const Key('foil-shimmer')), findsOneWidget);
    expect(find.byKey(const Key('foil-nameplate')), findsOneWidget);
    expect(_shineGradient(tester).colors, shine.colors);
  });

  testWidgets('tier 2 is tier 1 glossy plus a golf-ball border',
      (WidgetTester tester) async {
    // Tier 2 (Cayden, 2026-12-11): the SAME foil as Tier 1 —
    // identical neutral shine and nameplate, headshot layout,
    // no full art — plus a white dimpled golf-ball border.
    final card = TradingCard.fromJson(
        _alumecCardJson()..['foil_tier'] = 2);
    await _pumpCard(tester, card);

    expect(find.byKey(const Key('foil-full-art')), findsNothing);
    expect(find.byKey(const Key('foil-border')), findsOneWidget);
    expect(find.byKey(const Key('foil-golf-ball-border')),
        findsOneWidget);
    expect(find.byKey(const Key('foil-dimples')), findsNothing);
    expect(find.byKey(const Key('foil-shimmer')), findsOneWidget);
    expect(find.byKey(const Key('foil-nameplate')), findsOneWidget);
    // Off-white neutral ring, doubled to 12px (Cayden, 2026-12-11).
    expect(_gradientColors(tester, 'foil-border'), const [
      Color(0xFFD9D9D9),
      Color(0xFFFFFFFF),
      Color(0xFFE4E4E4),
      Color(0xFFF8F8F8),
      Color(0xFFD9D9D9),
    ]);
    expect(
        tester
            .widgetList<Padding>(find.byType(Padding))
            .any((w) => w.padding == const EdgeInsets.all(12)),
        isTrue);
    // Foil identical to Tier 1: same shine, stops, nameplate.
    final shine = _shineGradient(tester);
    expect(shine.colors, const [
      Color(0x00FFFFFF),
      Color(0x00FFFFFF),
      Color(0x14FFFFFF),
      Color(0x40FFFFFF),
      Color(0x14FFFFFF),
      Color(0x00FFFFFF),
      Color(0x00FFFFFF),
    ]);
    expect(shine.stops, [0.0, 0.34, 0.44, 0.50, 0.56, 0.66, 1.0]);
    expect(_gradientColors(tester, 'foil-nameplate'), const [
      Color(0xFFD9D9D9),
      Color(0xFFFFFFFF),
      Color(0xFFCFCFCF),
      Color(0xFFF2F2F2),
      Color(0xFFD9D9D9),
    ]);
    for (final c in [
      ..._gradientColors(tester, 'foil-border'),
      ..._gradientColors(tester, 'foil-nameplate'),
      ...shine.colors,
    ]) {
      expect(_isNeutral(c), isTrue, reason: '$c carries a hue');
    }
    expect(find.text('GGA-S1-0001'), findsOneWidget);

    // The golf-ball ring rides to the back too.
    await tester.tap(find.byType(TradingCardWidget));
    await _tick(tester, 40);
    expect(find.text('PERSONAL BESTS'), findsOneWidget);
    expect(find.byKey(const Key('foil-golf-ball-border')),
        findsOneWidget);
    expect(_shineGradient(tester).colors, shine.colors);
  });

  testWidgets('tier 3 card is full art with the clean rainbow',
      (WidgetTester tester) async {
    // Tier 3 (Cayden, 2026-12-11): full art starts here, and
    // the clean rainbow that used to be the basic foil moved up
    // to this tier — saturated border hues, the same hues at
    // 30% across the face, pastel rainbow nameplate.
    final card = TradingCard.fromJson(
        _alumecCardJson()..['foil_tier'] = 3);
    await _pumpCard(tester, card);

    expect(find.byKey(const Key('foil-full-art')), findsOneWidget);
    expect(find.byKey(const Key('foil-border')), findsOneWidget);
    expect(find.byKey(const Key('foil-shimmer')), findsOneWidget);
    expect(find.byKey(const Key('foil-nameplate')), findsOneWidget);
    expect(find.byKey(const Key('foil-dimples')), findsNothing);
    expect(_gradientColors(tester, 'foil-border'), const [
      Color(0xFFEF4444),
      Color(0xFFF59E0B),
      Color(0xFF22C55E),
      Color(0xFF3B82F6),
      Color(0xFFA855F7),
      Color(0xFFEF4444),
    ]);
    expect(_shineGradient(tester).colors, const [
      Color(0x00FFFFFF),
      Color(0x4DEF4444),
      Color(0x4DF59E0B),
      Color(0x4D22C55E),
      Color(0x4D3B82F6),
      Color(0x4DA855F7),
      Color(0x00FFFFFF),
    ]);
    expect(_gradientColors(tester, 'foil-nameplate').first,
        const Color(0xFFFFB3D9));
    expect(find.text('GGA-S1-0001'), findsOneWidget);
  });

  testWidgets('tier 4 card is full art with gold dimpled border',
      (WidgetTester tester) async {
    // Tier 4: full art, a gold border textured with dimples like
    // a golf ball, and purple-and-gold foil — no silver
    // (Cayden, 2026-12-11).
    final card = TradingCard.fromJson(
        _alumecCardJson()..['foil_tier'] = 4);
    await _pumpCard(tester, card);

    expect(find.byKey(const Key('foil-full-art')), findsOneWidget);
    expect(find.byKey(const Key('foil-border')), findsOneWidget);
    expect(find.byKey(const Key('foil-dimples')), findsOneWidget);
    expect(find.byKey(const Key('foil-shimmer')), findsOneWidget);
    expect(find.byKey(const Key('foil-nameplate')), findsOneWidget);
    // Gold border doubled to 10px (Cayden, 2026-12-11),
    // purple-and-gold nameplate.
    expect(
        tester
            .widgetList<Padding>(find.byType(Padding))
            .any((w) => w.padding == const EdgeInsets.all(10)),
        isTrue);
    expect(_gradientColors(tester, 'foil-border'), const [
      Color(0xFFB8860B),
      Color(0xFFFFD700),
      Color(0xFFFFF3A3),
      Color(0xFFDAA520),
      Color(0xFFB8860B),
    ]);
    expect(_gradientColors(tester, 'foil-nameplate'), const [
      Color(0xFFC084FC),
      Color(0xFFE9D5FF),
      Color(0xFFFFF3A3),
      Color(0xFFFFD700),
      Color(0xFFC084FC),
    ]);
    // The foil sweep: clear, 22% deep purple, 30% purple, a
    // 35% gold peak — pinned to a band, no silver anywhere.
    final shine = _shineGradient(tester);
    expect(shine.colors, const [
      Color(0x00FFFFFF),
      Color(0x00FFFFFF),
      Color(0x389333EA),
      Color(0x4DA855F7),
      Color(0x59FFD700),
      Color(0x4DA855F7),
      Color(0x389333EA),
      Color(0x00FFFFFF),
      Color(0x00FFFFFF),
    ]);
    expect(shine.stops,
        [0.0, 0.24, 0.36, 0.44, 0.50, 0.56, 0.64, 0.76, 1.0]);
    expect(find.text('GGA-S1-0001'), findsOneWidget);
    // Same gold dimples and purple-gold foil on the back.
    await tester.tap(find.byType(TradingCardWidget));
    await _tick(tester, 40);
    expect(find.text('PERSONAL BESTS'), findsOneWidget);
    expect(find.byKey(const Key('foil-dimples')), findsOneWidget);
    expect(_shineGradient(tester).colors, shine.colors);
  });

  testWidgets('non-foil card shows no foil treatment',
      (WidgetTester tester) async {
    final card = TradingCard.fromJson(_alumecCardJson());
    await _pumpCard(tester, card);

    expect(find.byKey(const Key('foil-border')), findsNothing);
    expect(find.byKey(const Key('foil-shimmer')), findsNothing);
    expect(find.byKey(const Key('foil-nameplate')), findsNothing);
    expect(find.byKey(const Key('foil-full-art')), findsNothing);
    expect(find.byKey(const Key('foil-dimples')), findsNothing);
    expect(find.text('GGA-S1-0001'), findsOneWidget);
  });
}
