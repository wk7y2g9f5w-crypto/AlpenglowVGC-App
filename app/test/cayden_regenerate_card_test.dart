// Cayden-only "Regenerate card" button (Cayden, 2026-12-10): a
// complete season stats are LOCKED; rarity / foil / artwork
// regeneration belongs to Cayden alone. On the
// player-profile screen only he sees the button; everyone else —
// crew included — never does. Tapping it asks for confirmation
// first (it rewrites the card), then regenerates and reloads.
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
  int regenerateCalls = 0;

  /// The viewer: Cayden by default; tests override.
  PlayerMe me = PlayerMe(
      discordId: PlayerMe.caydenDiscordId,
      displayName: 'Cayden',
      isCrew: true);

  @override
  Future<TradingCard?> getPlayerCard(String discordId) async {
    cardCalls++;
    return TradingCard.fromJson(_cardJson());
  }

  @override
  Future<PlayerMe> getMe() async => me;

  @override
  Future<TradingCard> regenerateTradingCard(String discordId) async {
    regenerateCalls++;
    return TradingCard.fromJson(_cardJson());
  }

  @override
  Future<Uint8List?> fetchCardPortrait(String avatarUrl,
      {String? version}) async {
    return _pngBytes;
  }
}

void main() {
  group('Cayden-only regenerate card button', () {
    Future<void> pumpScreen(
        WidgetTester tester, _FakeApiClient api,
        {String discordId = '123'}) async {
      await tester.pumpWidget(MaterialApp(
        home: PlayerProfileScreen(
            api: api, discordId: discordId, displayName: 'Alumec'),
      ));
      await tester.pump();
      await tester.pump();
    }

    testWidgets('Cayden sees the button, confirms, and the card '
        'regenerates and reloads', (tester) async {
      final api = _FakeApiClient();
      await pumpScreen(tester, api);
      // The button lives below the card, so scroll it into view
      // first (the ListView builds lazily).
      await tester.scrollUntilVisible(
          find.text('Regenerate card'), 200);
      await tester.pump();
      final button = find.text('Regenerate card');
      expect(button, findsOneWidget);
      expect(find.byType(TradingCardWidget), findsOneWidget);
      expect(api.cardCalls, 1);

      await tester.tap(button);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      // Confirmation dialog first — nothing regenerates yet.
      expect(find.text('Regenerate this card?'), findsOneWidget);
      expect(find.textContaining('complete stats stay locked'),
          findsWidgets);
      expect(find.textContaining('fresh Golf+ stats'), findsNothing);
      expect(api.regenerateCalls, 0);

      await tester.tap(find.widgetWithText(
          FilledButton, 'Regenerate card'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await tester.pump(const Duration(milliseconds: 100));
      expect(api.regenerateCalls, 1);
      expect(api.cardCalls, greaterThan(1));
      expect(find.text('Card regenerated.'), findsOneWidget);
    });

    testWidgets('cancelling the confirmation regenerates nothing',
        (tester) async {
      final api = _FakeApiClient();
      await pumpScreen(tester, api);
      await tester.scrollUntilVisible(
          find.text('Regenerate card'), 200);
      await tester.pump();
      await tester.tap(find.text('Regenerate card'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await tester.tap(find.text('Cancel'));
      await tester.pump();
      // Let the dialog's exit animation finish before asserting
      // it is gone.
      await tester.pump(const Duration(milliseconds: 300));
      expect(api.regenerateCalls, 0);
      expect(find.text('Regenerate this card?'), findsNothing);
    });

    testWidgets('no button for a crew member who is not Cayden',
        (tester) async {
      final api = _FakeApiClient()
        ..me = PlayerMe(
            discordId: '456', displayName: 'Crew', isCrew: true);
      await pumpScreen(tester, api);
      // Scroll the whole list through first, so a below-the-fold
      // button would have been built if it existed.
      await tester.drag(find.byType(ListView), const Offset(0, -1000));
      await tester.pump();
      expect(find.text('Regenerate card'), findsNothing);
      expect(find.byType(TradingCardWidget), findsOneWidget);
    });

    testWidgets('no button for a regular member', (tester) async {
      final api = _FakeApiClient()
        ..me = PlayerMe(
            discordId: '789', displayName: 'Member', isCrew: false);
      await pumpScreen(tester, api);
      await tester.drag(find.byType(ListView), const Offset(0, -1000));
      await tester.pump();
      expect(find.text('Regenerate card'), findsNothing);
      expect(find.byType(TradingCardWidget), findsOneWidget);
    });

    testWidgets('Cayden still sees it when viewing his own card '
        'through this screen', (tester) async {
      final api = _FakeApiClient();
      await pumpScreen(tester, api,
          discordId: PlayerMe.caydenDiscordId);
      await tester.scrollUntilVisible(
          find.text('Regenerate card'), 200);
      await tester.pump();
      expect(find.text('Regenerate card'), findsOneWidget);
    });
  });
}
