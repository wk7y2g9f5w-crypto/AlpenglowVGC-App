// Mini trading cards beside player names (Cayden, 2026-12-11): the
// actual displayed card front tiny and upright, tap for the full
// card over a dimmed screen (drag spins, tap flips, tap outside
// closes, no buttons), long-press the name for the full profile, a
// neutral outline when there is no card, and plain text for names
// with no player behind them. The card comes from the existing
// GET /api/players/{id}/card, so a selected Vault snapshot and
// hidden back stats arrive exactly as the profile sees them.
//
// TradingCardWidget (the overlay) runs a 16ms timer, so tests pump
// explicit durations instead of pumpAndSettle.

import 'dart:convert';
import 'dart:typed_data';

import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/screens/player_profile_screen.dart';
import 'package:alpenglow_vgc/services/api_client.dart';
import 'package:alpenglow_vgc/widgets/mini_player_card.dart';
import 'package:alpenglow_vgc/widgets/player_name.dart';
import 'package:alpenglow_vgc/widgets/trading_card.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

final Uint8List _pngBytes = base64Decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==');

Map<String, dynamic> _cardJson({
  String discordId = '123',
  String rarity = 'rare',
  int foilTier = 2,
  bool isVaultCard = false,
  bool statsHidden = false,
  String? avatarUrl,
  String portraitStatus = 'none',
}) =>
    {
      'id': 1,
      'guild_id': '1552784688576466994',
      'discord_id': discordId,
      'golfplus_username': 'Alumec',
      'card_season': 'S1',
      'serial': 'GGA-S1-0001',
      'rarity': rarity,
      'edition': '1/1',
      'minted_at': '2026-12-10T08:20:00+00:00',
      'updated_at': '2026-12-10T08:20:00+00:00',
      'stats': statsHidden
          ? null
          : {
              'pro_handicap_display': '+4.69',
              'strokes_gained': 8.26,
              'partial': false,
            },
      'avatar_url': avatarUrl,
      'portrait_status': portraitStatus,
      'foil_tier': foilTier,
      'stats_hidden': statsHidden,
      'is_vault_card': isVaultCard,
      'vault_entry_id': isVaultCard ? 7 : null,
      'displayed_vault_id': isVaultCard ? 7 : null,
    };

class _FakeApi extends ApiClient {
  _FakeApi() : super(baseUrl: 'http://localhost:8420', token: 'x');

  final Map<String, Map<String, dynamic>?> cards = {};
  final List<String> cardCalls = [];
  final List<String> portraitCalls = [];
  bool failCards = false;

  @override
  Future<TradingCard?> getPlayerCard(String discordId) async {
    cardCalls.add(discordId);
    if (failCards) throw ApiException('down', statusCode: 503);
    final json = cards[discordId];
    return json == null ? null : TradingCard.fromJson(json);
  }

  @override
  Future<Uint8List?> fetchCardPortrait(String avatarUrl,
      {String? version}) async {
    portraitCalls.add(avatarUrl);
    return _pngBytes;
  }

  @override
  Future<PlayerMe> getMe() async =>
      PlayerMe(discordId: '999', displayName: 'Me', isCrew: false);
}

Future<void> _pump(WidgetTester tester, Widget child) async {
  await tester.pumpWidget(MaterialApp(
      home: Scaffold(body: Align(alignment: Alignment.topLeft, child: child))));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 100));
}

void main() {
  setUp(() {
    PlayerCardCache.clear();
    GeneratedPortraitCache.clearForTest();
  });

  testWidgets('the mini is the actual card front, tiny and upright',
      (tester) async {
    final api = _FakeApi()
      ..cards['123'] = _cardJson(
          avatarUrl: '/api/players/123/card/portrait', portraitStatus: 'ready');
    await _pump(
        tester,
        ListTile(
            title:
                PlayerName(api: api, discordId: '123', displayName: 'Alumec')));
    await tester.pump(const Duration(milliseconds: 100));

    // The real face, not a circle or an icon: rarity, foil border and
    // dimpled golf-ball ring, serial, and the fetched portrait.
    expect(find.byType(StaticCardFace), findsOneWidget);
    expect(find.byType(CircleAvatar), findsNothing);
    expect(find.text('RARE'), findsOneWidget);
    expect(find.byKey(const Key('foil-border')), findsOneWidget);
    expect(find.byKey(const Key('foil-golf-ball-border')), findsOneWidget);
    expect(find.text('GGA-S1-0001'), findsOneWidget);
    expect(api.portraitCalls, ['/api/players/123/card/portrait']);
    expect(find.byWidgetPredicate((w) => w is Image && w.image is MemoryImage),
        findsOneWidget);
    // Upright 2:3, left of the name, no overflow (an overflow fails).
    final mini = tester.getRect(find.byKey(const Key('mini-player-card')));
    expect(mini.width, 26);
    expect(mini.height, 39);
    expect(mini.right, lessThan(tester.getRect(find.text('Alumec')).left));
    // Static: no spin controls under a mini.
    expect(find.byType(TextButton), findsNothing);
  });

  testWidgets('one request per player, cached, then refreshed after the TTL',
      (tester) async {
    final api = _FakeApi()..cards['123'] = _cardJson();
    Widget rows(String tag) => Column(
          key: ValueKey(tag),
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            for (var i = 0; i < 3; i++)
              PlayerName(api: api, discordId: '123', displayName: 'Alumec'),
          ],
        );
    await _pump(tester, rows('a'));
    expect(api.cardCalls, ['123']);
    // A remount (another screen, a scroll back) reuses the cache.
    await _pump(tester, rows('b'));
    expect(api.cardCalls, ['123']);
    // Past the TTL a rebuild asks again — never stale all session.
    final realClock = PlayerCardCache.clock;
    final later = DateTime.now().add(PlayerCardCache.ttl);
    PlayerCardCache.clock = () => later.add(const Duration(seconds: 1));
    addTearDown(() => PlayerCardCache.clock = realClock);
    await _pump(tester, rows('b'));
    expect(api.cardCalls, ['123', '123']);
  });

  testWidgets(
      'tap the mini: full card over the screen, flip, drag, tap outside',
      (tester) async {
    final api = _FakeApi()..cards['123'] = _cardJson();
    final controller = ScrollController();
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        body: ListView(controller: controller, children: [
          for (var i = 0; i < 4; i++)
            SizedBox(height: 60, child: Text('row $i')),
          ListTile(
              title: PlayerName(
                  api: api, discordId: '123', displayName: 'Alumec')),
          for (var i = 0; i < 20; i++)
            SizedBox(height: 60, child: Text('below $i')),
        ]),
      ),
    ));
    await tester.pump();
    controller.jumpTo(120);
    await tester.pump();

    await tester.tap(find.byKey(const Key('mini-player-card')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));

    // The card alone, centred, front first — no buttons, no hints.
    expect(find.byKey(const Key('card-overlay-card')), findsOneWidget);
    expect(find.byType(TextButton), findsNothing);
    expect(find.text('Drag to spin • Tap card to flip'), findsNothing);
    expect(find.text('+4.69'), findsWidgets);

    // Tap the card flips it to the back; it does not dismiss.
    await tester.tap(find.byKey(const Key('card-overlay-card')));
    await tester.pump(const Duration(seconds: 1));
    expect(find.byKey(const Key('card-overlay-card')), findsOneWidget);
    expect(find.textContaining('PLAYER STATS'), findsOneWidget);

    // A spin drag that ends well off the card never dismisses either.
    await tester.drag(
        find.byKey(const Key('card-overlay-card')), const Offset(500, 40));
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.byKey(const Key('card-overlay-card')), findsOneWidget);

    // Tap outside closes; the list underneath never moved.
    await tester.tapAt(const Offset(8, 8));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.byKey(const Key('card-overlay-card')), findsNothing);
    expect(controller.offset, 120);
    expect(find.byKey(const Key('mini-player-card')), findsOneWidget);
  });

  testWidgets('a displayed Vault card with hidden stats stays hidden',
      (tester) async {
    // What GET /api/players/{id}/card answers for a Vault selection
    // whose owner hid their stats: the frozen foil snapshot, back
    // stats withheld by the server.
    final api = _FakeApi()
      ..cards['123'] = _cardJson(
          isVaultCard: true,
          statsHidden: true,
          foilTier: 4,
          avatarUrl: '/api/players/123/card/vault/7/portrait',
          portraitStatus: 'ready');
    await _pump(
        tester, PlayerName(api: api, discordId: '123', displayName: 'Alumec'));
    expect(find.byKey(const Key('foil-dimples')), findsOneWidget);
    expect(api.portraitCalls, ['/api/players/123/card/vault/7/portrait']);

    await tester.tap(find.byKey(const Key('mini-player-card')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    await tester.tap(find.byKey(const Key('card-overlay-card')));
    await tester.pump(const Duration(seconds: 1));
    expect(find.text('Stats hidden by this player'), findsOneWidget);
    expect(find.textContaining('PLAYER STATS'), findsNothing);
  });

  testWidgets('the overlay fits a small phone', (tester) async {
    tester.view.physicalSize = const Size(320, 480);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final api = _FakeApi()..cards['123'] = _cardJson();
    await _pump(
        tester, PlayerName(api: api, discordId: '123', displayName: 'Alumec'));
    await tester.tap(find.byKey(const Key('mini-player-card')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    final rect = tester.getRect(find.byKey(const Key('card-overlay-card')));
    expect(rect.width, lessThanOrEqualTo(288));
    expect(rect.height, lessThanOrEqualTo(432));
    expect(rect.left, greaterThanOrEqualTo(0));
    expect(rect.top, greaterThanOrEqualTo(0));
  });

  testWidgets('no card and a failed request are the same neutral outline',
      (tester) async {
    final api = _FakeApi();
    await _pump(tester,
        PlayerName(api: api, discordId: '404', displayName: 'Newcomer'));
    var rect = tester.getRect(find.byKey(const Key('mini-card-outline')));
    expect(rect.width, 26);
    expect(rect.height, 39);
    expect(find.byType(CircleAvatar), findsNothing);
    // Tapping the outline opens nothing.
    await tester.tap(find.byKey(const Key('mini-card-outline')));
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.byKey(const Key('card-overlay-card')), findsNothing);

    PlayerCardCache.clear();
    api.failCards = true;
    await _pump(
        tester,
        PlayerName(
            key: const ValueKey('failed'),
            api: api,
            discordId: '500',
            displayName: 'Unreachable'));
    rect = tester.getRect(find.byKey(const Key('mini-card-outline')));
    expect(rect.width, 26);
    expect(rect.height, 39);
  });

  testWidgets('a placeholder or typed name is plain text, no request',
      (tester) async {
    final api = _FakeApi();
    await _pump(tester,
        PlayerName(api: api, discordId: '', displayName: 'Invited Guest'));
    expect(find.text('Invited Guest'), findsOneWidget);
    expect(find.byKey(const Key('mini-player-card')), findsNothing);
    expect(find.byKey(const Key('mini-card-outline')), findsNothing);
    expect(api.cardCalls, isEmpty);
  });

  testWidgets('long-press the name still opens the full profile',
      (tester) async {
    final api = _FakeApi()..cards['123'] = _cardJson();
    await _pump(
        tester, PlayerName(api: api, discordId: '123', displayName: 'Alumec'));
    await tester.longPress(find.text('Alumec'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    await tester.pump();
    expect(find.byType(PlayerProfileScreen), findsOneWidget);
  });
}
