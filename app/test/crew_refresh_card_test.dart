// Crew "Refresh card" button above a member's card (Cayden,
// 2026-12-10): on the player-profile screen, crew viewing another
// member's card get a refresh button in the heading row, doing for
// that member exactly what the member's own Refresh card does.
//
// Note: TradingCardWidget runs a 16ms auto-spin timer, so tests pump
// with explicit durations instead of pumpAndSettle (which never
// settles while a timer is alive).

import 'dart:convert';
import 'dart:typed_data';

import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/screens/player_profile_screen.dart';
import 'package:alpenglow_vgc/services/api_client.dart';
import 'package:alpenglow_vgc/widgets/trading_card.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

/// A 1x1 transparent PNG, for stubbing a generated portrait fetch.
final Uint8List _pngBytes = base64Decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==');

Map<String, dynamic> _cardJson() => {
      'id': 1,
      'guild_id': '1552784688576466994',
      'discord_id': '123',
      'golfplus_username': 'Alumec',
      'card_season': 'S1',
      'serial': 'GGA-S1-0001',
      'rarity': 'common',
      'edition': '1/1',
      'minted_at': '2026-12-10T08:20:00+00:00',
      'updated_at': '2026-12-10T08:20:00+00:00',
      'stats': {
        'pro_handicap_display': '+4.69',
        'strokes_gained': 8.26,
        'partial': false,
      },
      'avatar_url': null,
      'portrait_status': 'none',
    };

class _FakeApiClient extends ApiClient {
  _FakeApiClient() : super(baseUrl: 'http://localhost:8420', token: 'x');

  int cardCalls = 0;
  int refreshCalls = 0;

  /// The viewer: crew '456' by default; tests override.
  PlayerMe me = PlayerMe(
      discordId: '456', displayName: 'Crew', isCrew: true);

  @override
  Future<TradingCard?> getPlayerCard(String discordId) async {
    cardCalls++;
    return TradingCard.fromJson(_cardJson());
  }

  @override
  Future<PlayerMe> getMe() async => me;

  @override
  Future<TradingCard> refreshTradingCard(String discordId) async {
    refreshCalls++;
    return TradingCard.fromJson(_cardJson());
  }

  @override
  Future<Uint8List?> fetchCardPortrait(String avatarUrl,
      {String? version}) async {
    return _pngBytes;
  }
}

void main() {
  group('crew refresh card button', () {
    Future<void> pumpScreen(
        WidgetTester tester, _FakeApiClient api) async {
      await tester.pumpWidget(MaterialApp(
        home: PlayerProfileScreen(
            api: api, discordId: '123', displayName: 'Alumec'),
      ));
      await tester.pump();
      await tester.pump();
    }

    testWidgets('crew viewing another member sees the button above '
        'the card, and tapping it refreshes and reloads',
        (tester) async {
      final api = _FakeApiClient();
      await pumpScreen(tester, api);
      final button = find.byTooltip('Refresh card');
      expect(button, findsOneWidget);
      // Above the card: the button sits higher on screen than the
      // card widget itself.
      expect(
          tester.getTopLeft(button).dy <
              tester.getTopLeft(find.byType(TradingCardWidget)).dy,
          isTrue);
      expect(api.cardCalls, 1);

      await tester.tap(button);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await tester.pump(const Duration(milliseconds: 100));
      expect(api.refreshCalls, 1);
      expect(api.cardCalls, greaterThan(1));
      expect(find.text('Card refreshed.'), findsOneWidget);
    });

    testWidgets('no button for a non-crew viewer', (tester) async {
      final api = _FakeApiClient()
        ..me = PlayerMe(
            discordId: '456', displayName: 'Member', isCrew: false);
      await pumpScreen(tester, api);
      expect(find.byTooltip('Refresh card'), findsNothing);
      expect(find.byType(TradingCardWidget), findsOneWidget);
    });

    testWidgets('no button when crew views their own card',
        (tester) async {
      final api = _FakeApiClient()
        ..me = PlayerMe(
            discordId: '123', displayName: 'Alumec', isCrew: true);
      await pumpScreen(tester, api);
      expect(find.byTooltip('Refresh card'), findsNothing);
      expect(find.byType(TradingCardWidget), findsOneWidget);
    });
  });
}
