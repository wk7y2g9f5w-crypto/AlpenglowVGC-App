// Player card options (Cayden, 2026-12-19): every trading-card
// setting that used to sit inline on the Profile tab — card photo,
// re-pull, Cayden's regeneration, the mint-by-username form — now
// lives on its own screen behind the one "Player card options"
// button at the top of Profile. Profile keeps only the live card
// display (with its Refresh button). These tests pin the split:
// the button is on Profile, the settings are not; the options
// screen holds them and they still call the same endpoints the
// same way (the re-pull's confirm-then-pack flow included).
//
// Note: TradingCardWidget runs a 16ms auto-spin timer, so tests
// pump with explicit durations instead of pumpAndSettle (which
// never settles while a timer is alive).

import 'dart:convert';
import 'dart:typed_data';

import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/screens/player_card_options_screen.dart';
import 'package:alpenglow_vgc/screens/profile_screen.dart';
import 'package:alpenglow_vgc/services/auth.dart';
import 'package:alpenglow_vgc/services/api_client.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// A 1x1 transparent PNG, for stubbing a generated portrait fetch.
final Uint8List _pngBytes = base64Decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==');

Map<String, dynamic> _cardJson(
        {String discordId = '123',
        String mintedAt = '2026-12-10T08:20:00+00:00'}) => {
      'id': 1,
      'guild_id': '1552784688576466994',
      'discord_id': discordId,
      'golfplus_username': 'Alumec',
      'card_season': 'S1',
      'serial': 'GGA-S1-0001',
      'rarity': 'common',
      'edition': '1/1',
      'minted_at': mintedAt,
      'updated_at': '2026-12-10T08:20:00+00:00',
      'stats': {
        'pro_handicap_display': '+4.69',
        'strokes_gained': 8.26,
        'partial': false,
      },
      'avatar_url': null,
      'portrait_status': 'none',
      'repull_cost_credits': 0,
      'free_repulls_available': 1,
      'foil_tier': 0,
    };

class _FakeApiClient extends ApiClient {
  _FakeApiClient() : super(baseUrl: 'http://localhost:8420', token: 'x');

  int repullCalls = 0;
  int regenCalls = 0;
  String? repulledTier;
  String? mintedUsername;

  /// The viewer: a regular member by default; tests override.
  PlayerMe me =
      PlayerMe(discordId: '123', displayName: 'Alumec', isCrew: false);

  /// The card the fake serves.
  Map<String, dynamic> servedCard = _cardJson();

  /// True when the player has no gate profile: card loads answer
  /// 404 no_gate_profile, like the real API.
  bool noCard = false;

  @override
  Future<PlayerMe> getMe() async => me;

  @override
  Future<TradingCard?> getMyTradingCard() async {
    if (noCard) {
      throw ApiException('no gate profile',
          code: 'no_gate_profile', statusCode: 404);
    }
    return TradingCard.fromJson(servedCard);
  }

  @override
  Future<TradingCard> mintMyTradingCard() async =>
      TradingCard.fromJson(servedCard);

  @override
  Future<TradingCard> mintByUsername(String golfplusUsername) async {
    mintedUsername = golfplusUsername;
    noCard = false;
    return TradingCard.fromJson(servedCard);
  }

  @override
  Future<Map<String, dynamic>> getMyStats() async => {};

  @override
  Future<PlayerShotStats> getPlayerStats(String key) async =>
      throw ApiException('none', statusCode: 404);

  @override
  Future<List<Tournament>> getTournaments({String? league}) async => [];

  @override
  Future<Map<String, PlayerCardAvatar>> getCardAvatars(
          List<String> discordIds) async =>
      {for (final id in discordIds) id: PlayerCardAvatar(discordId: id)};

  @override
  Future<List<PackTier>> getPackTiers() async => const [PackTier.bunker];

  @override
  Future<CardRepullResult> repullMyTradingCard(
      {String packTier = 'bunker'}) async {
    repullCalls++;
    repulledTier = packTier;
    return CardRepullResult(
        card: TradingCard.fromJson(servedCard),
        free: true,
        costCharged: 0,
        foilTier: 0,
        portraitBonus: false);
  }

  @override
  Future<TradingCard> regenerateTradingCard(String discordId) async {
    regenCalls++;
    return TradingCard.fromJson(servedCard);
  }

  @override
  Future<Uint8List?> fetchCardPortrait(String avatarUrl,
      {String? version}) async {
    return _pngBytes;
  }
}

void main() {
  Future<void> pumpProfile(WidgetTester tester, _FakeApiClient api) async {
    SharedPreferences.setMockInitialValues({});
    final prefs = await SharedPreferences.getInstance();
    await tester.pumpWidget(MaterialApp(
      home: ProfileScreen(
        auth: AuthService(const FlutterSecureStorage()),
        settings: SettingsService(prefs),
        api: api,
      ),
    ));
    await tester.pump();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
  }

  Future<void> openOptions(WidgetTester tester) async {
    await tester.tap(find.text('Player card options'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.byType(PlayerCardOptionsScreen), findsOneWidget);
  }

  testWidgets('Profile: options button at the top, card display '
      'stays, no inline card settings', (tester) async {
    final api = _FakeApiClient();
    await pumpProfile(tester, api);

    // The one button, and the card display with its Refresh.
    expect(find.text('Player card options'), findsOneWidget);
    expect(find.text('My trading card'), findsOneWidget);
    expect(find.byTooltip('Refresh card'), findsOneWidget);

    // None of the settings are on Profile any more — not at the
    // top, and not further down the page either.
    expect(find.text('Re-pull my card'), findsNothing);
    expect(find.text('Regenerate card'), findsNothing);
    expect(find.text('Card photo (optional)'), findsNothing);
    await tester.scrollUntilVisible(
        find.text('Make my stats private'), 200,
        scrollable: find.byType(Scrollable).first);
    await tester.pump();
    expect(find.text('Re-pull my card'), findsNothing);
    expect(find.text('Card photo (optional)'), findsNothing);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Options screen holds the moved controls for a '
      'regular player (no Cayden regen)', (tester) async {
    final api = _FakeApiClient();
    await pumpProfile(tester, api);
    await openOptions(tester);

    expect(find.text('Re-pull my card'), findsOneWidget);
    expect(find.text('Card photo (optional)'), findsOneWidget);
    expect(find.text('Take card photo'), findsOneWidget);
    expect(find.text('Use my Golf+ avatar'), findsOneWidget);
    // Regeneration is Cayden-only — not offered here either.
    expect(find.text('Regenerate card'), findsNothing);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Options screen offers Regenerate card to Cayden',
      (tester) async {
    final api = _FakeApiClient()
      ..me = PlayerMe(
          discordId: PlayerMe.caydenDiscordId,
          displayName: 'Alumec',
          isCrew: true)
      ..servedCard = _cardJson(discordId: PlayerMe.caydenDiscordId);
    await pumpProfile(tester, api);
    await openOptions(tester);

    expect(find.text('Regenerate card'), findsOneWidget);
    expect(find.text('Re-pull my card'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Re-pull from the options screen: confirm first, '
      'pack opens, roll happens at the slice', (tester) async {
    final api = _FakeApiClient();
    await pumpProfile(tester, api);
    await openOptions(tester);

    await tester.tap(find.text('Re-pull my card'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    // Same confirmation as before — nothing re-pulls yet.
    expect(find.text('Re-pull your card?'), findsOneWidget);
    expect(api.repullCalls, 0);

    await tester.tap(find.widgetWithText(FilledButton, 'Re-pull card'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    await tester.pump(const Duration(milliseconds: 100));
    // The pack opens first; the roll is at the slice, not here.
    expect(find.byKey(const Key('pack-option-0')), findsOneWidget);
    expect(api.repullCalls, 0);

    await tester.tap(find.byKey(const Key('pack-option-0')));
    await tester.pump();
    await tester.drag(
        find.byKey(const Key('pack-slice-zone')), const Offset(300, 0));
    for (var i = 0; i < 20; i++) {
      await tester.pump(const Duration(milliseconds: 50));
    }
    expect(api.repullCalls, 1);
    expect(api.repulledTier, 'bunker');
    await tester.tap(find.byKey(const Key('pack-reveal-back')));
    for (var i = 0; i < 60; i++) {
      await tester.pump(const Duration(milliseconds: 50));
    }
    await tester.ensureVisible(find.byKey(const Key('pack-done')));
    await tester.pump();
    await tester.tap(find.byKey(const Key('pack-done')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('Card re-pulled.'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('No card yet: mint form lives on the options screen, '
      'Profile only points to it', (tester) async {
    // A fresh mint (after the pack-opening launch cutoff) so the
    // pack announcement plays, like a real first mint.
    final api = _FakeApiClient()
      ..noCard = true
      ..servedCard = _cardJson(mintedAt: '2026-12-19T08:20:00+00:00');
    await pumpProfile(tester, api);

    // Profile shows the pointer tile, not the form.
    expect(find.text('No trading card yet'), findsOneWidget);
    expect(find.text('Get my card'), findsNothing);

    await openOptions(tester);
    expect(find.text('Get my card'), findsOneWidget);
    // The options screen's only TextField is the mint username
    // field (Profile underneath has its own Golf+ handle field).
    await tester.enterText(
        find.descendant(
            of: find.byType(PlayerCardOptionsScreen),
            matching: find.byType(TextField)),
        'Alumec');
    await tester.tap(find.text('Get my card'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(api.mintedUsername, 'Alumec');
    // The pack opening is still the announcement, as before.
    expect(find.byKey(const Key('pack-option-0')), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });
}
