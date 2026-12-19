// Player card re-pull (Cayden, 2026-12-10 10:19 / 10:39 MST): a
// player re-pulls their OWN card — results rarity, foil and
// pull artwork, locked season stats, same serial, old version saved to
// history. 1 free re-roll per tournament, no stacking. The button
// lives on the Player card options screen (behind the button at
// the top of Profile, Cayden 2026-12-19) and, when viewing your
// own card, on the player-profile screen; everyone sees it (not
// Cayden-only like the regen). Tapping it asks for confirmation first (it rewrites
// the card), then the pack flow runs: the roll happens when the
// slice completes (backing out before the slice consumes nothing),
// the card comes out back-first, flips, Done, and only then the
// snackbar. A free re-pull is always the Bunker pack (no picker);
// a paid re-pull offers the priced tiers (2026-12-10 23:04 MST).
//
// Note: TradingCardWidget runs a 16ms auto-spin timer, so tests pump
// with explicit durations instead of pumpAndSettle (which never
// settles while a timer is alive).

import 'dart:convert';
import 'dart:typed_data';

import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/screens/player_profile_screen.dart';
import 'package:alpenglow_vgc/screens/profile_screen.dart';
import 'package:alpenglow_vgc/services/auth.dart';
import 'package:alpenglow_vgc/services/api_client.dart';
import 'package:alpenglow_vgc/widgets/repull_card_dialog.dart';
import 'package:alpenglow_vgc/widgets/trading_card.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// A 1x1 transparent PNG, for stubbing a generated portrait fetch.
final Uint8List _pngBytes = base64Decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==');

Map<String, dynamic> _cardJson(
        {int freeRepulls = 1,
        int cost = 0,
        String discordId = '123',
        int foilTier = 0,
        String rarity = 'common',
        String? artworkKind,
        String? artworkScene}) => {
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
      'stats': {
        'pro_handicap_display': '+4.69',
        'strokes_gained': 8.26,
        'partial': false,
      },
      'avatar_url': null,
      'portrait_status': 'none',
      'repull_cost_credits': cost,
      'free_repulls_available': freeRepulls,
      'foil_tier': foilTier,
      'artwork_kind': artworkKind,
      'artwork_scene': artworkScene,
    };

const _allPacks = <PackTier>[
  PackTier.bunker,
  PackTier(
      id: 'rough',
      name: 'Rough',
      colour: 0xFFCA8A04,
      costCredits: 0,
      oddsMultiplier: 1.5),
  PackTier(
      id: 'fairway',
      name: 'Fairway',
      colour: 0xFF22C55E,
      costCredits: 0,
      oddsMultiplier: 2.25),
  PackTier(
      id: 'green',
      name: 'Green',
      colour: 0xFF0EA5E9,
      costCredits: 0,
      oddsMultiplier: 6.75),
  PackTier(
      id: 'ace',
      name: 'Ace',
      colour: 0xFFA855F7,
      costCredits: 0,
      oddsMultiplier: 20.25),
];

const _pricedAce = PackTier(
  id: 'ace',
  name: 'Ace',
  colour: 0xFFA855F7,
  costCredits: 500,
  oddsMultiplier: 20.25,
);

class _FakeApiClient extends ApiClient {
  _FakeApiClient() : super(baseUrl: 'http://localhost:8420', token: 'x');

  int cardCalls = 0;
  int repullCalls = 0;
  int tierCalls = 0;

  /// The pack tier the last re-pull was rolled with.
  String? repulledTier;

  /// The viewer: a regular member by default; tests override.
  PlayerMe me = PlayerMe(
      discordId: '123', displayName: 'Alumec', isCrew: false);

  /// The card the fake serves (free re-pull by default; tests
  /// override for the paid case).
  Map<String, dynamic> servedCard = _cardJson();

  /// The tiers the fake serves (Bunker only by default; the paid
  /// test serves a priced Ace too).
  List<PackTier> servedTiers = const [PackTier.bunker];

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
  Future<List<PackTier>> getPackTiers() async {
    tierCalls++;
    return servedTiers;
  }

  // Profile-screen loads (the foil two-step runs there too).
  @override
  Future<TradingCard?> getMyTradingCard() async =>
      TradingCard.fromJson(servedCard);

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
  Future<CardRepullResult> repullMyTradingCard(
      {String packTier = 'bunker'}) async {
    repullCalls++;
    repulledTier = packTier;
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
    /// optionally pick a pack tier, tap a pack, slice the seal
    /// (this is when the roll happens — nothing is consumed
    /// before it), tap to speed up the back-first reveal, flip,
    /// Done. The success snackbar only appears once the pack
    /// closes.
    Future<void> closePack(WidgetTester tester,
        {String? pickTier}) async {
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      if (pickTier != null) {
        await tester.tap(find.byKey(Key('pack-tier-$pickTier')));
        await tester.pump();
      }
      await tester.tap(find.byKey(const Key('pack-option-0')));
      await tester.pump();
      await tester.drag(
          find.byKey(const Key('pack-slice-zone')), const Offset(300, 0));
      // Run the open animation and the roll wait in small steps
      // (the slice completes during the drag).
      for (var i = 0; i < 20; i++) {
        await tester.pump(const Duration(milliseconds: 50));
      }
      await tester.tap(find.byKey(const Key('pack-reveal-back')));
      for (var i = 0; i < 60; i++) {
        await tester.pump(const Duration(milliseconds: 50));
      }
      await tester.ensureVisible(find.byKey(const Key('pack-done')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('pack-done')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
    }

    testWidgets('own card: button present, confirm dialog says free, '
        'confirming opens the pack and rolls at the slice',
        (tester) async {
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
      expect(
          find.textContaining(
              'base rarity plus your foil tier, up to Mythic'),
          findsOneWidget);
      expect(find.text('Tier 1 · Glossy shine'), findsOneWidget);
      expect(
          find.text(
              'Tier 2 · Glossy shine with a white golf-ball border'),
          findsOneWidget);
      expect(find.text('Tier 3 · Full-art rainbow foil'), findsOneWidget);
      expect(
          find.textContaining('Tier 4 · Full-art textured gold'),
          findsOneWidget);
      expect(find.textContaining('Bunker pack at regular foil odds'),
          findsOneWidget);
      expect(
          find.textContaining(
              'Nothing is used or charged before you slice'),
          findsOneWidget);
      expect(find.textContaining('complete stats stay locked'),
          findsOneWidget);
      // The Vault is rolled back (2026-12-11): no 118, no first
      // copy, no manual extras — and history is not a way back.
      expect(find.textContaining('118'), findsNothing);
      expect(find.textContaining('Vault'), findsNothing);
      expect(find.textContaining('first copy'), findsNothing);
      expect(find.textContaining('unlimited extras'), findsNothing);
      expect(find.textContaining('no switching back'), findsOneWidget);
      expect(find.textContaining('1-in-5 chance of championship'),
          findsOneWidget);
      expect(find.textContaining('assigned full-art scene'),
          findsOneWidget);
      expect(find.textContaining('fresh Golf+ stats'), findsNothing);
      expect(api.repullCalls, 0);

      await tester.tap(find.widgetWithText(
          FilledButton, 'Re-pull card'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await tester.pump(const Duration(milliseconds: 100));
      // The pack opens first; the roll happens at the slice, not
      // at the confirm — so nothing is consumed yet.
      expect(api.repullCalls, 0);
      expect(find.byKey(const Key('pack-option-0')), findsOneWidget);
      // A free re-pull is always Bunker — no tier picker.
      expect(find.text('Choose your pack'), findsNothing);
      expect(find.text('BUNKER'), findsWidgets);
      // The re-pull opens the pack first; the snackbar waits until
      // it closes (Cayden, 2026-12-10 18:29 MST).
      await closePack(tester);
      expect(api.repullCalls, 1);
      expect(api.repulledTier, 'bunker');
      // The revealed card is used directly — no reload needed.
      expect(api.cardCalls, 1);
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
      expect(find.textContaining('starts at 500 credits'), findsOneWidget);
      expect(find.textContaining('higher pack tiers are available'),
          findsOneWidget);
      expect(find.textContaining('This re-pull is free'), findsNothing);
    });

    testWidgets('paid re-pull: picking the priced Ace tier rolls at '
        '20.25x', (tester) async {
      final api = _FakeApiClient()
        ..servedCard = _cardJson(freeRepulls: 0, cost: 500)
        ..servedTiers = [PackTier.bunker, _pricedAce]
        ..repullResult = CardRepullResult(
            card: TradingCard.fromJson(
                _cardJson(freeRepulls: 0, cost: 500)),
            free: false,
            costCharged: 1000,
            foilTier: 0,
            portraitBonus: false);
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
      // The picker appears for a paid re-pull with a priced tier.
      expect(find.text('Choose your pack'), findsOneWidget);
      expect(find.text('500 credits'), findsOneWidget);
      expect(api.repullCalls, 0);
      await closePack(tester, pickTier: 'ace');
      expect(api.repullCalls, 1);
      expect(api.repulledTier, 'ace');
      expect(find.text('Card re-pulled.'), findsOneWidget);
    });

    testWidgets('Cayden free re-pull can pick any of five packs',
        (tester) async {
      final api = _FakeApiClient()
        ..me = PlayerMe(
            discordId: PlayerMe.caydenDiscordId,
            displayName: 'Alumec',
            isCrew: true)
        ..servedCard =
            _cardJson(discordId: PlayerMe.caydenDiscordId)
        ..servedTiers = _allPacks
        ..repullResult = CardRepullResult(
            card: TradingCard.fromJson(
                _cardJson(discordId: PlayerMe.caydenDiscordId)),
            free: true,
            costCharged: 0,
            foilTier: 0,
            portraitBonus: false);
      await pumpScreen(tester, api,
          discordId: PlayerMe.caydenDiscordId);
      await tester.scrollUntilVisible(
          find.text('Re-pull my card'), 200);
      await tester.pump();
      await tester.tap(find.text('Re-pull my card'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.textContaining('choose any of the five packs'),
          findsOneWidget);
      expect(find.textContaining('actual foil odds'), findsOneWidget);
      expect(find.textContaining('Bunker pack at regular foil odds'),
          findsNothing);
      await tester.tap(find.widgetWithText(
          FilledButton, 'Re-pull card'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.text('Choose your pack'), findsOneWidget);
      expect(find.text('Higher tiers give you better foil odds.'),
          findsOneWidget);
      for (final tier in _allPacks) {
        expect(find.byKey(Key('pack-tier-${tier.id}')), findsOneWidget);
        expect(find.text(tier.name), findsOneWidget);
      }
      expect(find.text('Free'), findsNWidgets(5));
      // Server-driven multipliers (Cayden, 2026-12-11): Green
      // 6.75x, Ace 20.25x — and no pack guarantees a foil.
      expect(find.text('6.75× better foil odds'), findsOneWidget);
      expect(find.text('20.25× better foil odds'), findsOneWidget);
      expect(find.textContaining('Guaranteed'), findsNothing);
      expect(api.repullCalls, 0);
      await closePack(tester, pickTier: 'ace');
      expect(api.repullCalls, 1);
      expect(api.repulledTier, 'ace');
    });

    testWidgets('Cayden 0-credit re-pull still sees all packs',
        (tester) async {
      final api = _FakeApiClient()
        ..me = PlayerMe(
            discordId: PlayerMe.caydenDiscordId,
            displayName: 'Alumec',
            isCrew: true)
        ..servedCard = _cardJson(
            freeRepulls: 0, discordId: PlayerMe.caydenDiscordId)
        ..servedTiers = _allPacks;
      await pumpScreen(tester, api,
          discordId: PlayerMe.caydenDiscordId);
      await tester.scrollUntilVisible(
          find.text('Re-pull my card'), 200);
      await tester.pump();
      await tester.tap(find.text('Re-pull my card'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.textContaining('costs 0 credits for now'),
          findsOneWidget);
      expect(find.textContaining('choose any of the five packs'),
          findsOneWidget);
      await tester.tap(find.widgetWithText(
          FilledButton, 'Re-pull card'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.text('Choose your pack'), findsOneWidget);
      expect(find.byKey(const Key('pack-tier-green')), findsOneWidget);
      expect(find.byKey(const Key('pack-tier-ace')), findsOneWidget);
      expect(api.repullCalls, 0);
      await tester.ensureVisible(find.byKey(const Key('pack-skip')));
      await tester.tap(find.byKey(const Key('pack-skip')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(api.repullCalls, 0);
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
      expect(api.repullCalls, 0);
      // The re-pull opens the pack first; the bonus snackbar waits
      // until it closes (Cayden, 2026-12-10 18:29 MST).
      await closePack(tester);
      expect(api.repullCalls, 1);
      expect(find.textContaining('Bonus portrait generating'),
          findsOneWidget);
    });


    // Foil two-step (Cayden, 2026-12-11): "I want to make it a 2
    // step to re roll a foiled card. I don't want people
    // accidentally re rolling a foiled card."
    Map<String, dynamic> foilCard() => _cardJson(
        foilTier: 3,
        rarity: 'epic',
        artworkKind: 'full_art',
        artworkScene: 'mountain ranges');

    Future<void> toWarning(WidgetTester tester) async {
      final button = find.text('Re-pull my card');
      if (button.evaluate().isEmpty) {
        await tester.scrollUntilVisible(button, 200);
      } else {
        await tester.ensureVisible(button.first);
      }
      await tester.pump();
      await tester.tap(find.text('Re-pull my card').first);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.text('Re-pull your card?'), findsOneWidget);
      await tester.tap(find.widgetWithText(FilledButton, 'Re-pull card'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      // Step two, before any pack: exactly what is being given up.
      expect(find.byKey(const Key('foil-reroll-warning')), findsOneWidget);
      expect(find.text('Re-roll your Tier 3 foil?'), findsOneWidget);
      expect(find.textContaining('Tier 3 foil, Epic'), findsOneWidget);
      expect(find.textContaining('Full art · mountain ranges'),
          findsOneWidget);
      expect(find.textContaining('lower foil tier or no foil at all'),
          findsOneWidget);
      expect(find.textContaining('no switching back'), findsOneWidget);
      expect(find.text('Yes, re-roll my foil'), findsOneWidget);
      expect(find.byKey(const Key('pack-option-0')), findsNothing);
    }

    testWidgets('foiled, own player profile: cancel step two, '
        'nothing consumed', (tester) async {
      final api = _FakeApiClient()..servedCard = foilCard();
      await pumpScreen(tester, api);
      await toWarning(tester);
      await tester.tap(find.text('Cancel'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.byKey(const Key('foil-reroll-warning')), findsNothing);
      expect(find.byKey(const Key('pack-option-0')), findsNothing);
      expect(api.repullCalls, 0);
      expect(api.tierCalls, 0);
    });

    testWidgets('foiled, own player profile: exact button opens '
        'the pack, roll still at the slice', (tester) async {
      final api = _FakeApiClient()..servedCard = foilCard();
      await pumpScreen(tester, api);
      await toWarning(tester);
      await tester.tap(
          find.widgetWithText(FilledButton, 'Yes, re-roll my foil'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.byKey(const Key('pack-option-0')), findsOneWidget);
      expect(api.repullCalls, 0); // nothing before the slice
      await closePack(tester);
      expect(api.repullCalls, 1);
    });

    testWidgets('foiled, Profile: same two steps, no Vault UI, '
        'backing out consumes nothing', (tester) async {
      SharedPreferences.setMockInitialValues({});
      final prefs = await SharedPreferences.getInstance();
      final api = _FakeApiClient()..servedCard = foilCard();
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
      // Vault screen, indicator, 118 copy and Use-current are gone.
      expect(find.textContaining('Vault'), findsNothing);
      expect(find.textContaining('118'), findsNothing);
      expect(find.text('Use current card'), findsNothing);
      expect(find.byKey(const Key('profile-card-vault')), findsNothing);
      // Card settings moved behind the Player card options button
      // (Cayden, 2026-12-19): the re-pull lives on that screen now.
      expect(find.text('Re-pull my card'), findsNothing);
      await tester.tap(find.text('Player card options'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      await tester.pump();
      await toWarning(tester);
      // Tap outside the warning: backed out, nothing consumed.
      await tester.tapAt(const Offset(8, 8));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.byKey(const Key('foil-reroll-warning')), findsNothing);
      expect(find.byKey(const Key('pack-option-0')), findsNothing);
      expect(api.repullCalls, 0);
      expect(api.tierCalls, 0);
      // And the exact button is the way through on Profile too.
      await toWarning(tester);
      await tester.tap(
          find.widgetWithText(FilledButton, 'Yes, re-roll my foil'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.byKey(const Key('pack-option-0')), findsOneWidget);
      expect(api.repullCalls, 0);
      await tester.ensureVisible(find.byKey(const Key('pack-skip')));
      await tester.tap(find.byKey(const Key('pack-skip')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(api.repullCalls, 0);
    });

    testWidgets('non-foil stays one step straight to the pack',
        (tester) async {
      final api = _FakeApiClient();
      await pumpScreen(tester, api);
      await tester.scrollUntilVisible(find.text('Re-pull my card'), 200);
      await tester.pump();
      await tester.tap(find.text('Re-pull my card'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await tester.tap(find.widgetWithText(FilledButton, 'Re-pull card'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.byKey(const Key('foil-reroll-warning')), findsNothing);
      expect(find.byKey(const Key('pack-option-0')), findsOneWidget);
      expect(api.repullCalls, 0);
      await tester.ensureVisible(find.byKey(const Key('pack-skip')));
      await tester.tap(find.byKey(const Key('pack-skip')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
    });

    testWidgets('shared Cayden regen dialog locks stats, own and player',
        (tester) async {
      for (final own in [true, false]) {
        await tester.pumpWidget(MaterialApp(
          home: Builder(
            builder: (context) => Scaffold(
              body: FilledButton(
                onPressed: () => showRegenerateCardDialog(context,
                    ownCard: own, cost: 250),
                child: const Text('Open regen'),
              ),
            ),
          ),
        ));
        await tester.tap(find.text('Open regen'));
        await tester.pump();
        expect(
            find.text(own ? 'Regenerate your card?' : 'Regenerate this card?'),
            findsOneWidget);
        expect(find.textContaining('Cayden-only'), findsOneWidget);
        expect(find.textContaining('foil and pull artwork only'),
            findsOneWidget);
        expect(find.textContaining('complete stats stay locked'),
            findsOneWidget);
        expect(find.textContaining('mint snapshot'), findsOneWidget);
        expect(find.textContaining('no switching back'), findsOneWidget);
        expect(find.textContaining('250 credits each'), findsOneWidget);
        expect(find.textContaining('fresh Golf+ stats'), findsNothing);
        await tester.tap(find.text('Cancel'));
        await tester.pump(const Duration(milliseconds: 300));
      }
    });
  });
}
