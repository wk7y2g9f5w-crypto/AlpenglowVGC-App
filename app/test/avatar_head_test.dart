// Avatar heads beside player names (Cayden, 2026-12-11): "For
// the mini cards, let's just swap it to the avatars head. And
// clicking the head just takes you to that players profile. No
// overlay." Rows mounting together coalesce into one batched
// POST /api/cards/avatars (chunks of 100, deduped, TTL-cached,
// failures uncached) instead of a full card per player; the head
// is a small circular top-centred crop — mild for headshots,
// tighter for full-body full_art/championship art — and a neutral
// person when there is no card or image, still tappable. Plain
// text for names with no player behind them.
//
// TradingCardWidget (on the profile a tap opens) runs a 16ms
// timer, so tests pump explicit durations instead of
// pumpAndSettle.

import 'dart:convert';
import 'dart:typed_data';

import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/screens/player_profile_screen.dart';
import 'package:alpenglow_vgc/services/api_client.dart';
import 'package:alpenglow_vgc/widgets/avatar_head.dart';
import 'package:alpenglow_vgc/widgets/player_name.dart';
import 'package:alpenglow_vgc/widgets/trading_card.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

final Uint8List _pngBytes = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
);

Map<String, dynamic> _cardJson(String discordId) => {
  'id': 1,
  'guild_id': '1552784688576466994',
  'discord_id': discordId,
  'golfplus_username': 'Alumec',
  'card_season': 'S1',
  'serial': 'GGA-S1-0001',
  'rarity': 'rare',
  'edition': '1/1',
  'stats': {'pro_handicap_display': '+4.69', 'partial': false},
  'portrait_status': 'none',
  'foil_tier': 2,
};

class _FakeApi extends ApiClient {
  _FakeApi() : super(baseUrl: 'http://localhost:8420', token: 'x');

  final Map<String, PlayerCardAvatar> avatars = {};
  final List<List<String>> batches = [];
  final List<String> portraitCalls = [];
  final List<String> cardCalls = [];
  bool failBatches = false;
  bool hasProfileCard = true;

  @override
  Future<Map<String, PlayerCardAvatar>> getCardAvatars(
    List<String> discordIds,
  ) async {
    batches.add(List.of(discordIds));
    if (failBatches) throw ApiException('down', statusCode: 503);
    return {
      for (final id in discordIds)
        id: avatars[id] ?? PlayerCardAvatar(discordId: id),
    };
  }

  @override
  Future<Uint8List?> fetchCardPortrait(
    String avatarUrl, {
    String? version,
  }) async {
    portraitCalls.add('$avatarUrl|$version');
    return _pngBytes;
  }

  @override
  Future<TradingCard?> getPlayerCard(String discordId) async {
    cardCalls.add(discordId);
    return hasProfileCard ? TradingCard.fromJson(_cardJson(discordId)) : null;
  }

  @override
  Future<PlayerMe> getMe() async =>
      PlayerMe(discordId: '999', displayName: 'Me', isCrew: false);
}

PlayerCardAvatar _portrait(
  String id, {
  String kind = 'normal',
  String? asset,
}) => PlayerCardAvatar(
  discordId: id,
  hasCard: true,
  avatarUrl: asset == null ? '/api/players/$id/card/portrait' : null,
  avatarAsset: asset,
  portraitVersion: 'v1',
  artworkKind: kind,
);

Future<void> _pump(WidgetTester tester, Widget child) async {
  await tester.pumpWidget(
    MaterialApp(
      home: Scaffold(
        body: Align(alignment: Alignment.topLeft, child: child),
      ),
    ),
  );
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 100));
}

void main() {
  setUp(() {
    PlayerAvatarCache.clear();
    GeneratedPortraitCache.clearForTest();
  });

  test('the avatars contract parses, no-card included', () {
    final a = PlayerCardAvatar.fromJson({
      'discord_id': '123',
      'has_card': true,
      'avatar_url': '/api/players/123/card/portrait',
      'avatar_asset': null,
      'portrait_version': '2026-12-11T10:00:00+00:00',
      'artwork_kind': 'full_art',
    });
    expect(a.hasCard, isTrue);
    expect(a.avatarUrl, '/api/players/123/card/portrait');
    expect(a.artworkKind, 'full_art');
    final none = PlayerCardAvatar.fromJson({
      'discord_id': '404',
      'has_card': false,
      'avatar_url': null,
      'avatar_asset': null,
      'portrait_version': null,
      'artwork_kind': null,
    });
    expect(none.hasCard, isFalse);
    expect(none.avatarUrl, isNull);
    expect(none.avatarAsset, isNull);
  });

  test('rows mounting together coalesce, deduped, then cache', () async {
    final api = _FakeApi();
    final loads = [
      PlayerAvatarCache.load(api, '1'),
      PlayerAvatarCache.load(api, '2'),
      PlayerAvatarCache.load(api, '1'), // same player, another row
      PlayerAvatarCache.load(api, '3'),
    ];
    await Future.wait(loads);
    expect(api.batches, [
      ['1', '2', '3'],
    ]);
    // Fresh answers (no-card included) cost nothing.
    await PlayerAvatarCache.load(api, '2');
    expect(api.batches.length, 1);
    // Past the TTL the next ask goes out again.
    final realClock = PlayerAvatarCache.clock;
    final later = DateTime.now().add(PlayerAvatarCache.ttl);
    PlayerAvatarCache.clock = () => later.add(const Duration(seconds: 1));
    addTearDown(() => PlayerAvatarCache.clock = realClock);
    await PlayerAvatarCache.load(api, '2');
    expect(api.batches.length, 2);
    expect(api.batches.last, ['2']);
  });

  test('batches chunk at 100 and failures are not cached', () async {
    final api = _FakeApi();
    await Future.wait([
      for (var i = 0; i < 150; i++) PlayerAvatarCache.load(api, '$i'),
    ]);
    expect(api.batches.map((b) => b.length), [100, 50]);

    PlayerAvatarCache.clear();
    api.failBatches = true;
    await expectLater(
      PlayerAvatarCache.load(api, '1'),
      throwsA(isA<ApiException>()),
    );
    api.failBatches = false;
    // Not cached: the retry actually asks.
    final before = api.batches.length;
    await PlayerAvatarCache.load(api, '1');
    expect(api.batches.length, before + 1);
  });

  testWidgets('a stash head: small circle, headshot crop, no card', (
    tester,
  ) async {
    final api = _FakeApi()
      ..avatars['123'] = _portrait(
        '123',
        kind: 'full_art',
        asset: 'assets/avatars/stash/stash-01.webp',
      );
    await _pump(
      tester,
      ListTile(
        title: PlayerName(api: api, discordId: '123', displayName: 'Alumec'),
      ),
    );
    expect(api.batches, [
      ['123'],
    ]);
    expect(api.cardCalls, isEmpty); // never a full card per row
    expect(api.portraitCalls, isEmpty); // bundled, no download
    expect(find.byType(StaticCardFace), findsNothing);
    expect(find.byType(TradingCardWidget), findsNothing);
    expect(find.byKey(const Key('avatar-head-image')), findsOneWidget);
    // Bundled art is a headshot even when the pull is full art.
    final crop = tester.widget<Transform>(
      find.byKey(const Key('avatar-head-crop-headshot')),
    );
    expect(
      crop.transform.storage[0],
      closeTo(PlayerAvatarHead.headshotScale, 0.001),
    );
    expect(crop.alignment, Alignment.topCenter);
    final head = tester.getRect(find.byKey(const Key('player-avatar-head')));
    expect(head.width, 32);
    expect(head.height, 32);
    expect(head.right, lessThan(tester.getRect(find.text('Alumec')).left));
  });

  testWidgets('full-body art crops tighter, portrait bytes shared', (
    tester,
  ) async {
    final api = _FakeApi()
      ..avatars['123'] = _portrait('123', kind: 'championship')
      ..avatars['456'] = _portrait('456', kind: 'full_art');
    await _pump(
      tester,
      Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          PlayerName(api: api, discordId: '123', displayName: 'Alumec'),
          PlayerName(api: api, discordId: '123', displayName: 'Alumec'),
          PlayerName(api: api, discordId: '456', displayName: 'Other'),
        ],
      ),
    );
    // One batch for the frame, one portrait download per player.
    expect(api.batches, [
      ['123', '456'],
    ]);
    expect(api.portraitCalls, [
      '/api/players/123/card/portrait|v1',
      '/api/players/456/card/portrait|v1',
    ]);
    for (final kind in ['championship', 'full_art']) {
      final crop = tester.widget<Transform>(
        find.byKey(Key('avatar-head-crop-$kind')).first,
      );
      expect(
        crop.transform.storage[0],
        closeTo(PlayerAvatarHead.fullBodyScale, 0.001),
      );
      expect(crop.alignment, Alignment.topCenter);
    }
  });

  testWidgets('tap the head: straight to the profile, no overlay', (
    tester,
  ) async {
    final api = _FakeApi()..avatars['123'] = _portrait('123');
    await _pump(
      tester,
      PlayerName(api: api, discordId: '123', displayName: 'Alumec'),
    );
    await tester.tap(find.byKey(const Key('player-avatar-head')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    await tester.pump();
    expect(find.byType(PlayerProfileScreen), findsOneWidget);
    expect(find.byType(Dialog), findsNothing);
    expect(find.byKey(const Key('card-overlay-card')), findsNothing);
    expect(find.text('Alumec'), findsWidgets); // profile title
    // No Vault anywhere on the profile either.
    expect(find.textContaining('Vault'), findsNothing);
  });

  testWidgets('no card: neutral person, same size, still tappable', (
    tester,
  ) async {
    final api = _FakeApi()..hasProfileCard = false;
    await _pump(
      tester,
      PlayerName(api: api, discordId: '404', displayName: 'Newcomer'),
    );
    expect(find.byKey(const Key('avatar-head-placeholder')), findsOneWidget);
    final head = tester.getRect(find.byKey(const Key('player-avatar-head')));
    expect(head.width, 32);
    expect(head.height, 32);
    await tester.tap(find.byKey(const Key('player-avatar-head')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    await tester.pump();
    expect(find.byType(PlayerProfileScreen), findsOneWidget);
    expect(find.text('No trading card yet'), findsOneWidget);
  });

  testWidgets('a failed batch is the neutral person, dense size holds', (
    tester,
  ) async {
    final api = _FakeApi()..failBatches = true;
    await _pump(
      tester,
      PlayerName(api: api, discordId: '500', displayName: 'Down', headSize: 24),
    );
    expect(find.byKey(const Key('avatar-head-placeholder')), findsOneWidget);
    expect(
      tester.getRect(find.byKey(const Key('player-avatar-head'))).width,
      24,
    );
  });

  testWidgets('a placeholder or typed name is plain text, no request', (
    tester,
  ) async {
    final api = _FakeApi();
    await _pump(
      tester,
      PlayerName(api: api, discordId: '', displayName: 'Invited Guest'),
    );
    expect(find.text('Invited Guest'), findsOneWidget);
    expect(find.byKey(const Key('player-avatar-head')), findsNothing);
    expect(api.batches, isEmpty);
  });

  testWidgets('long-press the name still opens the full profile', (
    tester,
  ) async {
    final api = _FakeApi()..avatars['123'] = _portrait('123');
    await _pump(
      tester,
      PlayerName(api: api, discordId: '123', displayName: 'Alumec'),
    );
    await tester.longPress(find.text('Alumec'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    await tester.pump();
    expect(find.byType(PlayerProfileScreen), findsOneWidget);
  });
}
