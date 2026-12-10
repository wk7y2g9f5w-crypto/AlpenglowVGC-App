// Poll-while-pending tests (Cayden, 2026-12-10 — auto queue and run):
// while a portrait is 'pending', the player-profile screen re-fetches
// the card every few seconds so the finished portrait appears without
// a manual refresh; polling stops once the status leaves 'pending'.
// The profile screen shares the same poll helper shape (same 5s
// interval, same stop conditions) but is not pumped here —
// PlayerProfileScreen takes an injectable ApiClient, ProfileScreen
// builds its own from AuthService/SettingsService.
//
// Note: TradingCardWidget runs a 16ms auto-spin timer, so tests pump
// with explicit durations instead of pumpAndSettle (which never
// settles while a timer is alive).

import 'dart:convert';
import 'dart:typed_data';

import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/screens/player_profile_screen.dart';
import 'package:alpenglow_vgc/services/api_client.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

/// A 1x1 transparent PNG, for stubbing a generated portrait fetch.
final Uint8List _pngBytes = base64Decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==');

Map<String, dynamic> _cardJson(String status) => {
      'id': 1,
      'guild_id': '1552784688576466994',
      'discord_id': '123',
      'golfplus_username': 'Alumec',
      'card_season': 'S1',
      'serial': 'GGA-S1-0006',
      'rarity': 'common',
      'edition': '1/1',
      'minted_at': '2026-12-10T08:20:00+00:00',
      'updated_at': '2026-12-10T08:20:00+00:00',
      'stats': {
        'pro_handicap_display': '+3.45',
        'strokes_gained': 7.83,
        'partial': false,
      },
      'avatar_url':
          status == 'ready' ? '/api/players/123/card/portrait' : null,
      'portrait_status': status,
    };

class _FakeApiClient extends ApiClient {
  _FakeApiClient() : super(baseUrl: 'http://localhost:8420', token: 'x');

  int cardCalls = 0;
  int portraitFetches = 0;

  /// Statuses returned by successive getPlayerCard calls; the last
  /// one repeats once the list is exhausted.
  List<String> statuses = const ['pending'];

  @override
  Future<TradingCard?> getPlayerCard(String discordId) async {
    cardCalls++;
    final status =
        statuses[(cardCalls - 1).clamp(0, statuses.length - 1)];
    return TradingCard.fromJson(_cardJson(status));
  }

  @override
  Future<PlayerMe> getMe() async =>
      PlayerMe(discordId: '999', displayName: 'Me');

  @override
  Future<Uint8List?> fetchCardPortrait(String avatarUrl,
      {String? version}) async {
    portraitFetches++;
    return _pngBytes;
  }
}

void main() {
  group('portrait pending poll', () {
    Future<void> pumpScreen(
        WidgetTester tester, _FakeApiClient api) async {
      await tester.pumpWidget(MaterialApp(
        home: PlayerProfileScreen(
            api: api, discordId: '123', displayName: 'Alumec'),
      ));
      await tester.pump();
      await tester.pump();
    }

    testWidgets('polls every 5s while pending, stops when ready',
        (tester) async {
      final api = _FakeApiClient()
        ..statuses = const ['pending', 'pending', 'ready'];
      await pumpScreen(tester, api);
      expect(api.cardCalls, 1);

      await tester.pump(const Duration(seconds: 5));
      await tester.pump();
      expect(api.cardCalls, 2);

      await tester.pump(const Duration(seconds: 5));
      await tester.pump();
      expect(api.cardCalls, 3);

      // Ready now — the timer is cancelled: 30 more seconds and
      // no further card fetches.
      await tester.pump(const Duration(seconds: 30));
      await tester.pump();
      expect(api.cardCalls, 3);
      // The finished portrait was fetched by the widget.
      expect(api.portraitFetches, greaterThan(0));
    });

    testWidgets('does not poll when the portrait is already ready',
        (tester) async {
      final api = _FakeApiClient()..statuses = const ['ready'];
      await pumpScreen(tester, api);
      expect(api.cardCalls, 1);
      await tester.pump(const Duration(seconds: 30));
      await tester.pump();
      expect(api.cardCalls, 1);
    });

    testWidgets('does not poll when there is no portrait at all',
        (tester) async {
      final api = _FakeApiClient()..statuses = const ['none'];
      await pumpScreen(tester, api);
      expect(api.cardCalls, 1);
      await tester.pump(const Duration(seconds: 30));
      await tester.pump();
      expect(api.cardCalls, 1);
    });
  });
}
