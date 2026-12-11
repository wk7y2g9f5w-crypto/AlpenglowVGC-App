// Player card re-pull (Cayden, 2026-12-10 10:19 / 10:39 MST): a
// player re-pulls their OWN card — fresh Golf+ stats, rarity
// recompute, foil re-roll, same serial, old version saved to
// history. 1 free re-roll per tournament, no stacking. The button
// lives on Profile and, when viewing your own card, on the
// player-profile screen; everyone sees it (not Cayden-only like
// the regen). Tapping it asks for confirmation first (it rewrites
// the card), then re-pulls and reloads.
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
import 'package:shared_preferences/shared_preferences.dart';

/// A 1x1 transparent PNG, for stubbing a generated portrait fetch.
final Uint8List _pngBytes = base64Decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==');

Map<String, dynamic> _cardJson({int freeRepulls = 1, int cost = 0}) => {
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
      'repull_cost_credits': cost,
      'free_repulls_available': freeRepulls,
    };

class _FakeApiClient extends ApiClient {
  _FakeApiClient() : super(baseUrl: 'http://localhost:8420', token: 'x');

  int cardCalls = 0;
  int repullCalls = 0;

  /// The viewer: a regular member by default; tests override.
  PlayerMe me = PlayerMe(
      discordId: '123', displayName: 'Alumec', isCrew: false);

  /// The card the fake serves (free re-pull by default; tests
  /// override for the paid case).
  Map<String, dynamic> servedCard = _cardJson();

  /// The re-pull result the fake returns: a free re-pull, no foil
  /// bonus, unless a test overrides it.
  CardRepullResult repullResult = CardRepullResult(
      card: TradingCard.fromJson(_cardJson()),
      free: true,
      costCharged: 0,
      foilTier: 0,
      portraitBonus: false);

  @override
  Future<TradingCard?> getPlayerCard(String discordId) async {
    cardCalls++;
    return TradingCard.fromJson(servedCard);
  }

  @override
  Future<PlayerMe> getMe() async => me;

  @override
  Future<CardRepullResult> repullMyTradingCard() async {
    repullCalls++;
    return repullResult;
  }

  @override
  Future<Uint8List?> fetchCardPortrait(String avatarUrl,
      {String? version}) async {
    return _pngBytes;
  }
}

void main() {
  group('Re-pull my card button', () {
    Future<void> pumpScreen(
        WidgetTester tester, _FakeApiClient api,
        {String discordId = '123'}) async {
      // The re-pull flow opens the pack (SharedPreferences-backed
      // once-per-serial flag) — mock prefs so the tracker loads.
      SharedPreferences.setMockInitialValues({});
      await tester.pumpWidget(MaterialApp(
        home: PlayerProfileScreen(
            api: api, discordId: discordId, displayName: 'Alumec'),
      ));
      await tester.pump();
      await tester.pump();
    }

    /// Drives the pack opening that follows a successful re-pull:
    /// pick a pack, slice the seal, let the animation finish, Done.
    /// The success snackbar only appears once the pack closes.
    Future<void> closePack(WidgetTester tester) async {
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await tester.tap(find.byKey(const Key('pack-option-0')));
      await tester.pump();
      await tester.drag(
          find.byKey(const Key('pack-slice-zone')), const Offset(300, 0));
      // Flush the slice -> opening transition (the drag's last
      // update lands just before a frame), then run the 1.4s
      // animation.
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 1000));
      await tester.pump(const Duration(milliseconds: 1000));
      await tester.ensureVisible(find.byKey(const Key('pack-done')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('pack-done')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
    }

    testWidgets('own card: button present, confirm dialog says free, '
        'confirming re-pulls and reloads', (tester) async {
      final api = _FakeApiClient();
      await pumpScreen(tester, api);
      // The button lives below the card, so scroll it into view
      // first (the ListView builds lazily).
      await tester.scrollUntilVisible(
          find.text('Re-pull my card'), 200);
      await tester.pump();
      expect(find.text('Re-pull my card'), findsOneWidget);
      expect(find.byType(TradingCardWidget), findsOneWidget);
      expect(api.cardCalls, 1);

      await tester.tap(find.text('Re-pull my card'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      // Confirmation dialog first — nothing re-pulls yet.
      expect(find.text('Re-pull your card?'), findsOneWidget);
      expect(find.textContaining('This re-pull is free'), findsOneWidget);
      expect(find.textContaining('1 free re-roll'), findsOneWidget);
      expect(api.repullCalls, 0);

      await tester.tap(find.widgetWithText(
          FilledButton, 'Re-pull card'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await tester.pump(const Duration(milliseconds: 100));
      expect(api.repullCalls, 1);
      expect(api.cardCalls, greaterThan(1));
      // The re-pull opens the pack first; the snackbar waits until
      // it closes (Cayden, 2026-12-10 18:29 MST).
      await closePack(tester);
      expect(find.text('Card re-pulled.'), findsOneWidget);
    });

    testWidgets('cancelling the confirmation re-pulls nothing',
        (tester) async {
      final api = _FakeApiClient();
      await pumpScreen(tester, api);
      await tester.scrollUntilVisible(
          find.text('Re-pull my card'), 200);
      await tester.pump();
      await tester.tap(find.text('Re-pull my card'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await tester.tap(find.text('Cancel'));
      await tester.pump();
      // Let the dialog's exit animation finish before asserting
      // it is gone.
      await tester.pump(const Duration(milliseconds: 300));
      expect(api.repullCalls, 0);
      expect(find.text('Re-pull your card?'), findsNothing);
    });

    testWidgets('no button when viewing another player\'s card',
        (tester) async {
      final api = _FakeApiClient();
      await pumpScreen(tester, api, discordId: '456');
      // Scroll the whole list through first, so a below-the-fold
      // button would have been built if it existed.
      await tester.drag(find.byType(ListView), const Offset(0, -1000));
      await tester.pump();
      expect(find.text('Re-pull my card'), findsNothing);
      expect(find.byType(TradingCardWidget), findsOneWidget);
    });

    testWidgets('paid re-pull dialog states the cost', (tester) async {
      final api = _FakeApiClient()
        ..servedCard = _cardJson(freeRepulls: 0, cost: 500)
        ..repullResult = CardRepullResult(
            card: TradingCard.fromJson(
                _cardJson(freeRepulls: 0, cost: 500)),
            free: false,
            costCharged: 500,
            foilTier: 0,
            portraitBonus: false);
      await pumpScreen(tester, api);
      await tester.scrollUntilVisible(
          find.text('Re-pull my card'), 200);
      await tester.pump();
      await tester.tap(find.text('Re-pull my card'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.text('Re-pull your card?'), findsOneWidget);
      expect(find.textContaining('costs 500 credits'), findsOneWidget);
      expect(find.textContaining('This re-pull is free'), findsNothing);
    });

    testWidgets('foil bonus re-pull says the portrait is generating',
        (tester) async {
      final api = _FakeApiClient()
        ..repullResult = CardRepullResult(
            card: TradingCard.fromJson(_cardJson()),
            free: true,
            costCharged: 0,
            foilTier: 2,
            portraitBonus: true);
      await pumpScreen(tester, api);
      await tester.scrollUntilVisible(
          find.text('Re-pull my card'), 200);
      await tester.pump();
      await tester.tap(find.text('Re-pull my card'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await tester.tap(find.widgetWithText(
          FilledButton, 'Re-pull card'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await tester.pump(const Duration(milliseconds: 100));
      expect(api.repullCalls, 1);
      // The re-pull opens the pack first; the bonus snackbar waits
      // until it closes (Cayden, 2026-12-10 18:29 MST).
      await closePack(tester);
      expect(find.textContaining('Bonus portrait generating'),
          findsOneWidget);
    });
  });
}
