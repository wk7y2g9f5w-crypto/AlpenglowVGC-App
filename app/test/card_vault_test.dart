// Card Vault: foil cards are vaulted automatically, the live
// non-foil card can be saved manually, and any Vault snapshot can
// be used on the profile while the live card keeps changing
// underneath. These tests cover the fixed API contract (real HTTP
// against a local server), the phone Vault screen, the own/public
// "Vault card displayed" indicator, live-portrait controls, and a
// re-pull pack while a Vault card is displayed.
//
// Note: TradingCardWidget runs a 16ms auto-spin timer, so widget
// tests pump explicit durations instead of pumpAndSettle. The Vault
// list itself uses static faces and has no such timer.

import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/screens/card_vault_screen.dart';
import 'package:alpenglow_vgc/screens/player_profile_screen.dart';
import 'package:alpenglow_vgc/services/api_client.dart';
import 'package:alpenglow_vgc/widgets/card_vault_indicator.dart';
import 'package:alpenglow_vgc/widgets/trading_card.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

final Uint8List _pngBytes = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
);

Map<String, dynamic> _cardJson({
  String rarity = 'common',
  int foilTier = 0,
  String portraitStatus = 'none',
  String? livePortraitStatus,
  bool isVaultCard = false,
  int? vaultEntryId,
  String? vaultSource,
  String? vaultPackTier,
  String? vaultSavedAt,
  int? displayedVaultId,
  int freeRepulls = 0,
  int repullCost = 0,
  bool statsHidden = false,
  String? avatarUrl,
}) => {
  'id': 1,
  'guild_id': '1552784688576466994',
  'discord_id': '123',
  'golfplus_username': 'Alumec',
  'card_season': 'S1',
  'serial': 'GGA-S1-0001',
  'rarity': rarity,
  'base_rarity': rarity,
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
  'free_repulls_available': freeRepulls,
  'repull_cost_credits': repullCost,
  'stats_hidden': statsHidden,
  'is_vault_card': isVaultCard,
  'vault_entry_id': vaultEntryId,
  'vault_source': vaultSource,
  'vault_pack_tier': vaultPackTier,
  'vault_saved_at': vaultSavedAt,
  'displayed_vault_id': displayedVaultId,
  'live_portrait_status': livePortraitStatus,
};

Map<String, dynamic> _vaultCardJson({
  int id = 7,
  int freeRepulls = 0,
  bool statsHidden = false,
  String portraitStatus = 'ready',
  String? livePortraitStatus = 'none',
}) => _cardJson(
  rarity: 'rare',
  foilTier: 2,
  portraitStatus: portraitStatus,
  livePortraitStatus: livePortraitStatus,
  isVaultCard: true,
  vaultEntryId: id,
  vaultSource: 'repull',
  vaultPackTier: 'ace',
  vaultSavedAt: '2026-12-11T12:00:00+00:00',
  displayedVaultId: id,
  freeRepulls: freeRepulls,
  statsHidden: statsHidden,
  avatarUrl: portraitStatus == 'ready'
      ? '/api/players/123/card/vault/$id/portrait'
      : null,
);

Map<String, dynamic> _entryJson({
  required int id,
  required String source,
  String? packTier,
  bool displayed = false,
  Map<String, dynamic>? card,
}) => {
  'id': id,
  'source': source,
  'pack_tier': packTier,
  'saved_at': '2026-12-11T12:00:00+00:00',
  'is_displayed': displayed,
  'card': card ?? _vaultCardJson(id: id),
};

CardVaultData _vaultData({int? displayedVaultId, bool empty = false}) =>
    CardVaultData.fromJson({
      'entries': empty
          ? <dynamic>[]
          : [
              _entryJson(
                id: 7,
                source: 'repull',
                packTier: 'ace',
                displayed: displayedVaultId == 7,
              ),
              _entryJson(
                id: 6,
                source: 'manual',
                displayed: displayedVaultId == 6,
                card: _cardJson(
                  isVaultCard: true,
                  vaultEntryId: 6,
                  vaultSource: 'manual',
                  vaultSavedAt: '2026-12-10T12:00:00+00:00',
                  displayedVaultId: displayedVaultId,
                ),
              ),
            ],
      'displayed_vault_id': displayedVaultId,
      'current_card': _cardJson(displayedVaultId: displayedVaultId),
    });

class _FakeApiClient extends ApiClient {
  _FakeApiClient() : super(baseUrl: 'http://localhost:8420', token: 'x');

  CardVaultData vault = _vaultData();
  int vaultLoads = 0;
  int vaultLoadFailures = 0;
  int saveCalls = 0;
  bool saveCreated = true;
  final List<int?> displayRequests = [];

  PlayerMe me = PlayerMe(discordId: '999', displayName: 'Me', isCrew: false);
  int playerCardCalls = 0;
  List<Map<String, dynamic>> playerCards = [_cardJson()];
  int repullCalls = 0;
  CardRepullResult? repullResult;

  @override
  Future<CardVaultData> getCardVault() async {
    vaultLoads++;
    if (vaultLoadFailures > 0) {
      vaultLoadFailures--;
      throw ApiException('Vault unavailable', statusCode: 503);
    }
    return vault;
  }

  @override
  Future<CardVaultSaveResult> saveCurrentCardToVault() async {
    saveCalls++;
    final entry = CardVaultEntry.fromJson(
      _entryJson(
        id: 8,
        source: 'manual',
        card: _cardJson(
          isVaultCard: true,
          vaultEntryId: 8,
          vaultSource: 'manual',
          vaultSavedAt: '2026-12-11T12:00:00+00:00',
        ),
      ),
    );
    if (!vault.entries.any((e) => e.id == entry.id)) {
      vault = CardVaultData(
        entries: [entry, ...vault.entries],
        displayedVaultId: vault.displayedVaultId,
        currentCard: vault.currentCard,
      );
    }
    return CardVaultSaveResult(entry: entry, created: saveCreated);
  }

  @override
  Future<CardVaultDisplayResult> setDisplayedVaultCard(int? vaultId) async {
    displayRequests.add(vaultId);
    vault = CardVaultData(
      entries: [
        for (final entry in vault.entries)
          CardVaultEntry(
            id: entry.id,
            source: entry.source,
            packTier: entry.packTier,
            savedAt: entry.savedAt,
            isDisplayed: entry.id == vaultId,
            card: entry.card,
          ),
      ],
      displayedVaultId: vaultId,
      currentCard: vault.currentCard,
    );
    final card = vaultId == null
        ? TradingCard.fromJson(_cardJson())
        : vault.entries.firstWhere((e) => e.id == vaultId).card;
    return CardVaultDisplayResult(card: card, displayedVaultId: vaultId);
  }

  @override
  Future<TradingCard?> getPlayerCard(String discordId) async {
    playerCardCalls++;
    final index = (playerCardCalls - 1).clamp(0, playerCards.length - 1);
    return TradingCard.fromJson(playerCards[index]);
  }

  @override
  Future<PlayerMe> getMe() async => me;

  @override
  Future<List<PackTier>> getPackTiers() async => const [PackTier.bunker];

  @override
  Future<CardRepullResult> repullMyTradingCard({
    String packTier = 'bunker',
  }) async {
    repullCalls++;
    return repullResult!;
  }

  @override
  Future<Uint8List?> fetchCardPortrait(
    String avatarUrl, {
    String? version,
  }) async => _pngBytes;
}

void main() {
  group('Card Vault API contract', () {
    test('parses card extras and calls the three Vault endpoints', () async {
      // The widget binding fakes every HttpClient with a 400; this
      // one test wants the real client, against loopback only.
      final previousOverrides = HttpOverrides.current;
      HttpOverrides.global = null;
      addTearDown(() => HttpOverrides.global = previousOverrides);
      final requests = <(String, String, String)>[];
      final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      addTearDown(() => server.close(force: true));
      server.listen((request) async {
        final body = await utf8.decoder.bind(request).join();
        requests.add((request.method, request.uri.path, body));
        final Object payload = switch (request.uri.path) {
          '/api/players/me/card/vault' => {
            'entries': [
              _entryJson(
                id: 7,
                source: 'repull',
                packTier: 'ace',
                displayed: true,
              ),
            ],
            'displayed_vault_id': 7,
            'current_card': _cardJson(
              displayedVaultId: 7,
              livePortraitStatus: 'pending',
            ),
          },
          '/api/players/me/card/vault/save-current' => {
            'entry': _entryJson(id: 8, source: 'manual'),
            'created': false,
          },
          '/api/players/me/card/vault/display' => {
            'card': body.contains('null')
                ? _cardJson()
                : _vaultCardJson(freeRepulls: 2),
            'displayed_vault_id': body.contains('null') ? null : 7,
          },
          _ => {'detail': 'not found'},
        };
        request.response
          ..headers.contentType = ContentType.json
          ..write(jsonEncode(payload));
        await request.response.close();
      });
      final api = ApiClient(
        baseUrl: 'http://127.0.0.1:${server.port}',
        token: 'x',
      );

      final vault = await api.getCardVault();
      expect(vault.displayedVaultId, 7);
      expect(vault.currentCard.isVaultCard, isFalse);
      expect(vault.currentCard.livePortraitPending, isTrue);
      final entry = vault.entries.single;
      expect(entry.id, 7);
      expect(entry.source, 'repull');
      expect(entry.packTier, 'ace');
      expect(entry.isDisplayed, isTrue);
      expect(entry.card.isVaultCard, isTrue);
      expect(entry.card.vaultEntryId, 7);
      expect(entry.card.vaultSource, 'repull');
      expect(entry.card.vaultPackTier, 'ace');
      expect(entry.card.vaultSavedAt, '2026-12-11T12:00:00+00:00');
      expect(entry.card.avatarUrl, '/api/players/123/card/vault/7/portrait');

      final saved = await api.saveCurrentCardToVault();
      expect(saved.entry.id, 8);
      expect(saved.created, isFalse);

      final displayed = await api.setDisplayedVaultCard(7);
      expect(displayed.displayedVaultId, 7);
      expect(displayed.card.isVaultCard, isTrue);
      // Live controls ride on the displayed snapshot.
      expect(displayed.card.freeRepullsAvailable, 2);

      final current = await api.setDisplayedVaultCard(null);
      expect(current.displayedVaultId, isNull);
      expect(current.card.isVaultCard, isFalse);

      expect(requests, [
        ('GET', '/api/players/me/card/vault', ''),
        ('POST', '/api/players/me/card/vault/save-current', ''),
        ('POST', '/api/players/me/card/vault/display', '{"vault_id":7}'),
        ('POST', '/api/players/me/card/vault/display', '{"vault_id":null}'),
      ]);
    });

    test('live portrait status wins for controls, frozen stays displayed', () {
      final frozenReadyLivePending = TradingCard.fromJson(
        _vaultCardJson(portraitStatus: 'ready', livePortraitStatus: 'pending'),
      );
      expect(frozenReadyLivePending.portraitPending, isFalse);
      expect(frozenReadyLivePending.livePortraitPending, isTrue);
      expect(frozenReadyLivePending.livePortraitReady, isFalse);

      final frozenPendingLiveReady = TradingCard.fromJson(
        _vaultCardJson(portraitStatus: 'pending', livePortraitStatus: 'ready'),
      );
      // The widget's pending note is about the displayed snapshot.
      expect(frozenPendingLiveReady.portraitPending, isTrue);
      expect(frozenPendingLiveReady.livePortraitPending, isFalse);
      expect(frozenPendingLiveReady.livePortraitReady, isTrue);

      // Older responses without the extra fall back to their own status.
      final old = TradingCard.fromJson(
        _cardJson(portraitStatus: 'pending')..remove('live_portrait_status'),
      );
      expect(old.livePortraitPending, isTrue);
    });
  });

  group('Card Vault screen', () {
    Future<void> pumpVault(
      WidgetTester tester,
      _FakeApiClient api, {
      void Function(TradingCard?)? onReturn,
    }) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        MaterialApp(
          home: Builder(
            builder: (context) => Scaffold(
              body: Center(
                child: FilledButton(
                  onPressed: () async {
                    final result = await Navigator.of(context)
                        .push<TradingCard>(
                          MaterialPageRoute(
                            builder: (_) => CardVaultScreen(api: api),
                          ),
                        );
                    onReturn?.call(result);
                  },
                  child: const Text('Open Vault'),
                ),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('Open Vault'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 350));
      await tester.pump();
    }

    testWidgets('entries, labels, detail, use on profile, changed card '
        'returns to Profile', (tester) async {
      final api = _FakeApiClient();
      TradingCard? returned;
      var returnedCalled = false;
      await pumpVault(
        tester,
        api,
        onReturn: (card) {
          returned = card;
          returnedCalled = true;
        },
      );

      expect(find.text('Current card'), findsOneWidget);
      expect(find.text('Save current card'), findsOneWidget);
      expect(
        tester
            .widget<FilledButton>(find.byKey(const Key('vault-use-current')))
            .onPressed,
        isNull,
        reason: 'the live card is already displayed',
      );
      await tester.scrollUntilVisible(
        find.byKey(const Key('vault-use-7')),
        200,
      );
      await tester.pump();
      expect(find.text('RARE · Tier 2 glossy shine, white golf-ball border'), findsOneWidget);
      expect(
        find.textContaining('Foil re-pull · Ace pack · Saved Dec 11, 2026'),
        findsOneWidget,
      );
      expect(find.text('Use on profile'), findsWidgets);
      // Static list faces only — no spinning card timers in the list.
      expect(find.byType(TradingCardWidget), findsNothing);
      expect(find.byType(StaticCardFace), findsWidgets);

      // Tap a preview for the full interactive card.
      await tester.ensureVisible(find.byKey(const Key('vault-preview-7')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('vault-preview-7')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 350));
      expect(find.byType(TradingCardWidget), findsOneWidget);
      expect(find.text('Vault card'), findsOneWidget);
      // The Vault route underneath has a back button too.
      await tester.tap(find.byTooltip('Back').last);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 600));
      await tester.pump();

      await tester.ensureVisible(find.byKey(const Key('vault-use-7')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('vault-use-7')));
      await tester.pump();
      await tester.pump();
      expect(api.displayRequests, [7]);
      expect(
        api.vaultLoads,
        greaterThan(1),
        reason: 'the Vault refreshes after an action',
      );
      expect(
        tester
            .widget<FilledButton>(find.byKey(const Key('vault-use-7')))
            .onPressed,
        isNull,
      );
      expect(find.text('Currently displayed'), findsOneWidget);
      expect(find.text('Vault card is on your profile.'), findsWidgets);

      await tester.pageBack();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 350));
      expect(returnedCalled, isTrue);
      expect(returned?.isVaultCard, isTrue);
      expect(returned?.vaultEntryId, 7);
    });

    testWidgets('use current card switches back from a Vault selection', (
      tester,
    ) async {
      final api = _FakeApiClient()..vault = _vaultData(displayedVaultId: 7);
      TradingCard? returned;
      await pumpVault(tester, api, onReturn: (card) => returned = card);

      expect(find.text('Use current card'), findsOneWidget);
      await tester.tap(find.byKey(const Key('vault-use-current')));
      await tester.pump();
      await tester.pump();
      expect(api.displayRequests, [null]);
      expect(
        tester
            .widget<FilledButton>(find.byKey(const Key('vault-use-current')))
            .onPressed,
        isNull,
      );
      expect(find.text('Your current card is on your profile.'), findsWidgets);

      await tester.pageBack();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 350));
      expect(returned, isNotNull);
      expect(returned!.isVaultCard, isFalse);
    });

    testWidgets('empty state and manual save of the current card', (
      tester,
    ) async {
      final api = _FakeApiClient()..vault = _vaultData(empty: true);
      await pumpVault(tester, api);

      await tester.scrollUntilVisible(find.text('Your Vault is empty'), 200);
      await tester.pump();
      expect(find.text('Your Vault is empty'), findsOneWidget);
      await tester.ensureVisible(find.byKey(const Key('vault-save-current')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('vault-save-current')));
      await tester.pump();
      await tester.pump();
      expect(api.saveCalls, 1);
      expect(find.text('Current card saved to your Vault.'), findsWidgets);
      await tester.scrollUntilVisible(
        find.byKey(const Key('vault-use-8')),
        200,
      );
      await tester.pump();
      expect(find.textContaining('Saved manually'), findsOneWidget);
      expect(find.text('Your Vault is empty'), findsNothing);
    });

    testWidgets('load error offers retry', (tester) async {
      final api = _FakeApiClient()..vaultLoadFailures = 1;
      await pumpVault(tester, api);

      expect(
        find.text('Your Card Vault couldn\'t load right now.'),
        findsOneWidget,
      );
      await tester.tap(find.byKey(const Key('vault-retry')));
      await tester.pump();
      await tester.pump();
      expect(find.text('Current card'), findsOneWidget);
      expect(api.vaultLoads, 2);
    });
  });

  group('displayed Vault card on profiles', () {
    Future<void> pumpPlayer(WidgetTester tester, _FakeApiClient api) async {
      SharedPreferences.setMockInitialValues({});
      await tester.pumpWidget(
        MaterialApp(
          home: PlayerProfileScreen(
            api: api,
            discordId: '123',
            displayName: 'Alumec',
          ),
        ),
      );
      await tester.pump();
      await tester.pump();
    }

    testWidgets('indicator names the snapshot and its provenance', (
      tester,
    ) async {
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: CardVaultIndicator(
              card: TradingCard.fromJson(_vaultCardJson()),
            ),
          ),
        ),
      );
      expect(find.text('Vault card displayed'), findsOneWidget);
      expect(
        find.text('Foil re-pull · Ace pack · Saved Dec 11, 2026'),
        findsOneWidget,
      );

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: CardVaultIndicator(card: TradingCard.fromJson(_cardJson())),
          ),
        ),
      );
      expect(find.text('Vault card displayed'), findsNothing);
    });

    testWidgets('public profile shows the Vault card, indicator, and '
        'hide-stats still hides the back', (tester) async {
      final api = _FakeApiClient()
        ..playerCards = [_vaultCardJson(statsHidden: true)];
      await pumpPlayer(tester, api);

      final cardWidget = tester.widget<TradingCardWidget>(
        find.byType(TradingCardWidget),
      );
      expect(cardWidget.card.isVaultCard, isTrue);
      expect(cardWidget.statsHidden, isTrue);
      await tester.scrollUntilVisible(find.text('Vault card displayed'), 200);
      await tester.pump();
      expect(find.text('Vault card displayed'), findsOneWidget);
    });

    testWidgets('polling follows the live portrait, not the frozen one', (
      tester,
    ) async {
      final api = _FakeApiClient()
        ..playerCards = [
          _vaultCardJson(
            portraitStatus: 'ready',
            livePortraitStatus: 'pending',
          ),
          _vaultCardJson(portraitStatus: 'ready', livePortraitStatus: 'ready'),
        ];
      await pumpPlayer(tester, api);
      expect(api.playerCardCalls, 1);
      await tester.pump(const Duration(seconds: 5));
      await tester.pump();
      expect(api.playerCardCalls, 2);
      await tester.pump(const Duration(seconds: 30));
      await tester.pump();
      expect(
        api.playerCardCalls,
        2,
        reason: 'live portrait ready stops the poll',
      );
    });

    testWidgets('crew void follows the live portrait', (tester) async {
      final api = _FakeApiClient()
        ..me = PlayerMe(discordId: '999', displayName: 'Crew', isCrew: true)
        ..playerCards = [
          _vaultCardJson(portraitStatus: 'none', livePortraitStatus: 'ready'),
        ];
      await pumpPlayer(tester, api);
      await tester.scrollUntilVisible(
        find.text('Void portrait (bad result)'),
        200,
      );
      await tester.pump();
      expect(find.text('Void portrait (bad result)'), findsOneWidget);
    });

    testWidgets('no crew void when only the frozen portrait is ready', (
      tester,
    ) async {
      final api = _FakeApiClient()
        ..me = PlayerMe(discordId: '999', displayName: 'Crew', isCrew: true)
        ..playerCards = [
          _vaultCardJson(portraitStatus: 'ready', livePortraitStatus: 'none'),
        ];
      await pumpPlayer(tester, api);
      await tester.scrollUntilVisible(find.text('Regenerate portrait'), 200);
      await tester.pump();
      expect(find.text('Void portrait (bad result)'), findsNothing);
    });

    testWidgets('re-pull while a Vault card is displayed reveals the new '
        'live card, then the Vault selection is back', (tester) async {
      final api = _FakeApiClient()
        ..me = PlayerMe(discordId: '123', displayName: 'Alumec')
        ..playerCards = [
          // Frozen rare snapshot; the free re-pull is a live control.
          _vaultCardJson(freeRepulls: 1),
          // Reload after the pack: same selection, fresh controls.
          _vaultCardJson(freeRepulls: 0),
        ]
        ..repullResult = CardRepullResult(
          card: TradingCard.fromJson(
            _cardJson(rarity: 'epic', foilTier: 1, displayedVaultId: 7),
          ),
          free: true,
          costCharged: 0,
          foilTier: 1,
          portraitBonus: false,
        );
      await pumpPlayer(tester, api);

      await tester.scrollUntilVisible(find.text('Re-pull my card'), 200);
      await tester.pump();
      expect(find.textContaining('1 free card re-roll'), findsOneWidget);
      await tester.tap(find.text('Re-pull my card'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.textContaining('This re-pull is free'), findsOneWidget);
      await tester.tap(find.widgetWithText(FilledButton, 'Re-pull card'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await tester.pump(const Duration(milliseconds: 100));

      // Drive the pack: pick a pack, slice (the roll), reveal.
      await tester.tap(find.byKey(const Key('pack-option-0')));
      await tester.pump();
      await tester.pump();
      await tester.drag(
        find.byKey(const Key('pack-slice-zone')),
        const Offset(300, 0),
      );
      for (var i = 0; i < 20; i++) {
        await tester.pump(const Duration(milliseconds: 50));
      }
      await tester.tap(find.byKey(const Key('pack-reveal-back')));
      for (var i = 0; i < 60; i++) {
        await tester.pump(const Duration(milliseconds: 50));
      }
      // The ceremony shows the new live pull, not the frozen rare.
      expect(api.repullCalls, 1);
      expect(find.textContaining('EPIC'), findsWidgets);
      await tester.ensureVisible(find.byKey(const Key('pack-done')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('pack-done')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      await tester.pump();

      expect(
        api.playerCardCalls,
        2,
        reason: 'the displayed card is reloaded after the reveal',
      );
      final cardWidget = tester.widget<TradingCardWidget>(
        find.descendant(
          of: find.byType(PlayerProfileScreen),
          matching: find.byType(TradingCardWidget),
        ),
      );
      expect(cardWidget.card.isVaultCard, isTrue);
      expect(cardWidget.card.rarity, 'rare');
      expect(
        find.text('Card re-pulled. Your Vault card is still on your profile.'),
        findsOneWidget,
      );
    });
  });
}
