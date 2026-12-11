// Card Vault: first copies of 118 season combinations are kept
// automatically, repeats are not auto-duplicated, manual extras
// are unlimited including the same combination, and any snapshot
// can be used on the profile. Covers the API contract (real HTTP),
// progress, sorted/filterable lazy grid, legacy unknown artwork,
// own/public indicator, live controls, and a re-pull pack while a
// Vault card is displayed.
//
// Note: TradingCardWidget runs a 16ms auto-spin timer, so widget
// tests pump explicit durations instead of pumpAndSettle. The Vault
// grid itself uses static faces and has no such timer.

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
  List<String>? vaultRetentionReasons,
  bool vaultIsManual = false,
  String? artworkKind,
  String? artworkScene,
  String? combinationKey,
  String? vaultArtworkKind,
  String? vaultArtworkScene,
  String? vaultCombinationKey,
  String? vaultPulledAt,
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
  'vault_retention_reasons': vaultRetentionReasons,
  'vault_is_manual': vaultIsManual,
  'artwork_kind': artworkKind,
  'artwork_scene': artworkScene,
  'combination_key': combinationKey,
  'vault_artwork_kind': vaultArtworkKind,
  'vault_artwork_scene': vaultArtworkScene,
  'vault_combination_key': vaultCombinationKey,
  'vault_pulled_at': vaultPulledAt,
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
  List<String> retentionReasons = const ['collection'],
  bool isManual = false,
  String? artworkKind = 'championship',
  String? artworkScene = 'Augusta National',
  String? combinationKey = 'combo-augusta',
}) => _cardJson(
  rarity: 'rare',
  foilTier: 2,
  portraitStatus: portraitStatus,
  livePortraitStatus: livePortraitStatus,
  isVaultCard: true,
  vaultEntryId: id,
  vaultSource: 'repull',
  vaultRetentionReasons: retentionReasons,
  vaultIsManual: isManual,
  vaultArtworkKind: artworkKind,
  vaultArtworkScene: artworkScene,
  vaultCombinationKey: combinationKey,
  vaultPulledAt: '2026-12-09T12:00:00+00:00',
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
  List<String> retentionReasons = const [],
  bool isManual = false,
  String? artworkKind,
  String? artworkScene,
  String? combinationKey,
  String? pulledAt,
  String? savedAt = '2026-12-11T12:00:00+00:00',
  Map<String, dynamic>? card,
}) => {
  'id': id,
  'source': source,
  'retention_reasons': retentionReasons,
  'is_manual': isManual,
  'artwork_kind': artworkKind,
  'artwork_scene': artworkScene,
  'combination_key': combinationKey,
  'pack_tier': packTier,
  'saved_at': savedAt,
  'pulled_at': pulledAt,
  'is_displayed': displayed,
  'card': card ?? _vaultCardJson(id: id),
};

CardVaultData _vaultData({
  int? displayedVaultId,
  bool empty = false,
  int? currentVaultEntryId,
  bool currentManualSaved = false,
  Map<String, dynamic>? currentCard,
}) =>
    CardVaultData.fromJson({
      'entries': empty
          ? <dynamic>[]
          : [
              _entryJson(
                id: 7,
                source: 'repull',
                packTier: 'ace',
                displayed: displayedVaultId == 7,
                retentionReasons: ['collection'],
                artworkKind: 'championship',
                artworkScene: 'Augusta National',
                combinationKey: 'combo-augusta',
              ),
              _entryJson(
                id: 6,
                source: 'manual',
                displayed: displayedVaultId == 6,
                retentionReasons: ['manual'],
                isManual: true,
                card: _cardJson(
                  isVaultCard: true,
                  vaultEntryId: 6,
                  vaultSource: 'manual',
                  vaultRetentionReasons: ['manual'],
                  vaultIsManual: true,
                  vaultSavedAt: '2026-12-10T12:00:00+00:00',
                  displayedVaultId: displayedVaultId,
                ),
              ),
            ],
      'displayed_vault_id': displayedVaultId,
      'current_card':
          currentCard ?? _cardJson(displayedVaultId: displayedVaultId),
      'current_vault_entry_id': currentVaultEntryId,
      'current_manual_saved': currentManualSaved,
      'collection_count': empty ? 0 : 1,
      'collection_total': 118,
    });


/// A mixed Vault in no useful server order: every rarity rung,
/// foil ties, championship/full-art/normal scenes, a manual extra
/// of a collection combination, and one legacy undated card.
List<CardVaultEntry> _gridEntries() {
  CardVaultEntry entry({
    required int id,
    required String rarity,
    required int foilTier,
    required List<String> reasons,
    String? kind,
    String? scene,
    String? combo,
    String? pack,
    String? pulledAt,
  }) => CardVaultEntry.fromJson(
    _entryJson(
      id: id,
      source: reasons.contains('manual') && reasons.length == 1
          ? 'manual'
          : 'repull',
      packTier: pack,
      retentionReasons: reasons,
      isManual: reasons.contains('manual'),
      artworkKind: kind,
      artworkScene: scene,
      combinationKey: combo,
      pulledAt: pulledAt,
      savedAt: pulledAt,
      card: _cardJson(
        rarity: rarity,
        foilTier: foilTier,
        isVaultCard: true,
        vaultEntryId: id,
        vaultRetentionReasons: reasons,
        vaultIsManual: reasons.contains('manual'),
        vaultArtworkKind: kind,
        vaultArtworkScene: scene,
        vaultCombinationKey: combo,
        vaultPulledAt: pulledAt,
        vaultPackTier: pack,
        vaultSavedAt: pulledAt,
      ),
    ),
  );
  String day(int d) => '2026-12-0${d}T12:00:00+00:00';
  return [
    entry(id: 1, rarity: 'common', foilTier: 0, reasons: ['manual'],
        kind: 'normal', combo: 'common-normal', pack: 'bunker',
        pulledAt: day(1)),
    entry(id: 4, rarity: 'rare', foilTier: 2,
        reasons: ['collection', 'manual'], kind: 'championship',
        scene: 'Augusta National', combo: 'rare-augusta', pack: 'ace',
        pulledAt: day(6)),
    // Legacy manual: artwork genuinely unknown and undated.
    entry(id: 7, rarity: 'uncommon', foilTier: 0, reasons: ['manual']),
    entry(id: 2, rarity: 'mythic', foilTier: 1, reasons: ['collection'],
        kind: 'normal', combo: 'mythic-normal', pulledAt: day(2)),
    // Manual extra of exactly card 3's combination.
    entry(id: 6, rarity: 'rare', foilTier: 4, reasons: ['manual'],
        kind: 'full_art', scene: 'mountain ranges', combo: 'rare-mountains',
        pulledAt: day(7)),
    entry(id: 8, rarity: 'legendary', foilTier: 2,
        reasons: ['collection'], kind: 'normal', combo: 'legendary-normal',
        pulledAt: day(4)),
    entry(id: 3, rarity: 'rare', foilTier: 4, reasons: ['collection'],
        kind: 'full_art', scene: 'mountain ranges', combo: 'rare-mountains',
        pack: 'ace', pulledAt: day(5)),
    entry(id: 5, rarity: 'epic', foilTier: 3, reasons: ['collection'],
        kind: 'full_art', scene: 'forest trees', combo: 'epic-forest',
        pack: 'eagle', pulledAt: day(3)),
  ];
}

CardVaultData _gridData() => CardVaultData(
  entries: _gridEntries(),
  currentCard: TradingCard.fromJson(_cardJson(artworkKind: 'normal')),
  collectionCount: 5,
);

class _FakeApiClient extends ApiClient {
  _FakeApiClient() : super(baseUrl: 'http://localhost:8420', token: 'x');

  CardVaultData vault = _vaultData();
  int vaultLoads = 0;
  int vaultLoadFailures = 0;
  int saveCalls = 0;
  bool saveCreated = true;
  CardVaultEntry? saveEntryOverride;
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
    final entry =
        saveEntryOverride ??
        CardVaultEntry.fromJson(
          _entryJson(
            id: 8,
            source: 'manual',
            retentionReasons: ['manual'],
            isManual: true,
            card: _cardJson(
              isVaultCard: true,
              vaultEntryId: 8,
              vaultSource: 'manual',
              vaultRetentionReasons: ['manual'],
              vaultIsManual: true,
              vaultSavedAt: '2026-12-11T12:00:00+00:00',
            ),
          ),
        );
    // Same id replaced; a new id is a manual extra.
    vault = CardVaultData(
      entries: vault.entries.any((e) => e.id == entry.id)
          ? [
              for (final e in vault.entries)
                if (e.id == entry.id) entry else e,
            ]
          : [entry, ...vault.entries],
      displayedVaultId: vault.displayedVaultId,
      currentCard: vault.currentCard,
      currentVaultEntryId: entry.id,
      currentManualSaved: true,
      collectionCount: vault.collectionCount,
      collectionTotal: vault.collectionTotal,
    );
    return CardVaultSaveResult(entry: entry, created: saveCreated);
  }

  @override
  Future<CardVaultDisplayResult> setDisplayedVaultCard(int? vaultId) async {
    displayRequests.add(vaultId);
    vault = CardVaultData(
      entries: [
        for (final entry in vault.entries)
          entry.copyWith(isDisplayed: entry.id == vaultId),
      ],
      displayedVaultId: vaultId,
      currentCard: vault.currentCard,
      currentVaultEntryId: vault.currentVaultEntryId,
      currentManualSaved: vault.currentManualSaved,
      collectionCount: vault.collectionCount,
      collectionTotal: vault.collectionTotal,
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
                retentionReasons: ['collection'],
                artworkKind: 'championship',
                artworkScene: 'Augusta National',
                combinationKey: 'combo-augusta',
                pulledAt: '2026-12-09T12:00:00+00:00',
              ),
            ],
            'displayed_vault_id': 7,
            'current_card': _cardJson(
              displayedVaultId: 7,
              livePortraitStatus: 'pending',
              artworkKind: 'full_art',
              artworkScene: 'flat horizons',
              combinationKey: 'combo-live',
            ),
            'current_vault_entry_id': 7,
            'current_manual_saved': false,
            'collection_count': 17,
            'collection_total': 118,
          },
          '/api/players/me/card/vault/save-current' => {
            'entry': _entryJson(
              id: 8,
              source: 'manual',
              retentionReasons: ['manual'],
              isManual: true,
              card: _cardJson(
                isVaultCard: true,
                vaultEntryId: 8,
                vaultSource: 'manual',
                vaultRetentionReasons: ['manual'],
                vaultIsManual: true,
              ),
            ),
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
      expect(vault.currentVaultEntryId, 7);
      expect(vault.currentManualSaved, isFalse);
      expect(vault.collectionCount, 17);
      expect(vault.collectionTotal, 118);
      expect(vault.currentCard.artworkKind, 'full_art');
      expect(vault.currentCard.artworkScene, 'flat horizons');
      expect(vault.currentCard.combinationKey, 'combo-live');
      expect(vault.currentCard.isVaultCard, isFalse);
      expect(vault.currentCard.livePortraitPending, isTrue);
      final entry = vault.entries.single;
      expect(entry.id, 7);
      expect(entry.source, 'repull');
      expect(entry.packTier, 'ace');
      expect(entry.isDisplayed, isTrue);
      expect(entry.retentionReasons, ['collection']);
      expect(entry.isManual, isFalse);
      expect(entry.retentionLabels, ['Collection']);
      expect(entry.card.vaultRetentionReasons, ['collection']);
      expect(entry.card.vaultIsManual, isFalse);
      expect(entry.artworkKind, 'championship');
      expect(entry.artworkScene, 'Augusta National');
      expect(entry.combinationKey, 'combo-augusta');
      expect(entry.card.vaultArtworkKind, 'championship');
      expect(entry.card.vaultArtworkScene, 'Augusta National');
      expect(entry.card.vaultCombinationKey, 'combo-augusta');
      expect(entry.card.vaultPulledAt, '2026-12-09T12:00:00+00:00');
      expect(entry.pulledAt, '2026-12-09T12:00:00+00:00');
      expect(
        entry.sortDate,
        DateTime.parse('2026-12-09T12:00:00+00:00'),
        reason: 'pulled_at wins over saved_at for sorting',
      );
      expect(entry.card.isVaultCard, isTrue);
      expect(entry.card.vaultEntryId, 7);
      expect(entry.card.vaultSource, 'repull');
      expect(entry.card.vaultPackTier, 'ace');
      expect(entry.card.vaultSavedAt, '2026-12-11T12:00:00+00:00');
      expect(entry.card.avatarUrl, '/api/players/123/card/vault/7/portrait');

      final saved = await api.saveCurrentCardToVault();
      expect(saved.entry.id, 8);
      expect(saved.created, isFalse);
      expect(saved.entry.retentionReasons, ['manual']);
      expect(saved.entry.isManual, isTrue);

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
    test('retention parsing is canonical and older servers default', () {
      final shuffled = CardVaultEntry.fromJson(
        _entryJson(id: 7, source: 'repull', isManual: true)
          ..['retention_reasons'] = [
            'manual',
            'bogus',
            'top_rarity',
            'manual',
            7,
            ' PULL_ART ',
            ' COLLECTION ',
          ],
      );
      expect(shuffled.retentionReasons, ['collection', 'manual'],
          reason: 'retired reasons are dropped, not relabelled');
      expect(shuffled.isManual, isTrue);
      expect(shuffled.retentionLabels, ['Collection', 'Saved by you']);

      // The snapshot's copies fill in when the entry left them out.
      final fromCard = CardVaultEntry.fromJson(
        _entryJson(
          id: 6,
          source: 'manual',
          card: _cardJson(
            isVaultCard: true,
            vaultEntryId: 6,
            vaultRetentionReasons: ['manual'],
            vaultIsManual: true,
          ),
        ),
      );
      expect(fromCard.retentionReasons, ['manual']);
      expect(fromCard.isManual, isTrue);

      // A manual flag without reasons still labels the save.
      final flagOnly = CardVaultEntry.fromJson(
        _entryJson(
          id: 6,
          source: 'manual',
          isManual: true,
          card: _cardJson(isVaultCard: true, vaultEntryId: 6),
        ),
      );
      expect(flagOnly.retentionLabels, ['Saved by you']);

      // Older server: no retention keys anywhere, malformed lists
      // ignored, and the current-card fields default off.
      final oldEntry = _entryJson(
        id: 7,
        source: 'repull',
        card: _cardJson(isVaultCard: true, vaultEntryId: 7)
          ..remove('vault_retention_reasons')
          ..remove('vault_is_manual'),
      )
        ..remove('retention_reasons')
        ..remove('is_manual');
      final old = CardVaultData.fromJson({
        'entries': [
          oldEntry,
          _entryJson(
            id: 6,
            source: 'manual',
            card: _cardJson(isVaultCard: true, vaultEntryId: 6),
          )..['retention_reasons'] = 'manual',
        ],
        'displayed_vault_id': null,
        'current_card': _cardJson(),
      });
      expect(old.currentVaultEntryId, isNull);
      expect(old.currentManualSaved, isFalse);
      for (final entry in old.entries) {
        expect(entry.retentionReasons, isEmpty);
        expect(entry.isManual, isFalse);
        expect(entry.retentionLabels, isEmpty);
        expect(entry.card.vaultRetentionReasons, isEmpty);
        expect(entry.card.vaultIsManual, isFalse);
        expect(entry.artworkKind, isNull);
        expect(entry.pulledAt, isNull);
      }
      // An unknown art kind is no kind, and a missing pulled_at
      // falls back to the saved date.
      final odd = CardVaultEntry.fromJson(
        _entryJson(
          id: 7,
          source: 'repull',
          card: _cardJson(isVaultCard: true, vaultEntryId: 7),
        )
          ..['artwork_kind'] = 'hologram'
          ..['artwork_scene'] = 7
          ..['combination_key'] = ''
          ..['pulled_at'] = 'not a date',
      );
      expect(odd.artworkKind, isNull);
      expect(odd.artworkScene, isNull);
      expect(odd.combinationKey, isNull);
      expect(old.collectionTotal, 118);
      expect(old.collectionCount, 0);
      expect(odd.sortDate, DateTime.parse('2026-12-11T12:00:00+00:00'));
    });

    test('provenance labels and retention copy tell the truth', () {
      expect(
        cardVaultProvenance(
          source: 'repull',
          retentionReasons: ['collection', 'manual'],
          isManual: true,
          artworkKind: 'championship',
          artworkScene: 'Pinehurst No. 2',
          packTier: 'ace',
          savedAt: '2026-12-11T12:00:00+00:00',
        ),
        'Collection · Saved by you · Championship · Pinehurst No. 2 · '
        'Ace pack · Saved Dec 11, 2026',
      );
      expect(
        cardVaultProvenance(
          source: 'manual',
          retentionReasons: ['manual'],
          isManual: true,
          ownCard: false,
        ),
        'Saved manually',
        reason: 'legacy unknown artwork invents no label',
      );
      expect(cardArtworkLabel('normal', null), 'Normal artwork');
      expect(cardArtworkLabel('full_art', 'forest trees'),
          'Full art · forest trees');
      expect(cardArtworkLabel(null, null), isNull);
      expect(cardArtworkLabel(null, null, showUnknown: true),
          'Artwork unknown');
      expect(cardVaultProvenance(source: 'repull', packTier: 'ace'),
          'Re-pull · Ace pack');

      expect(cardVaultRetentionExplanation, contains('118 card'));
      expect(cardVaultRetentionExplanation, contains('first copy'));
      expect(cardVaultRetentionExplanation,
          contains('repeats are not added automatically'));
      expect(cardVaultRetentionExplanation, contains('unlimited extras'));
      expect(cardVaultRetentionExplanation,
          contains('including the same combination'));
      expect(cardVaultRetentionExplanation, isNot(contains('top 3')));
      expect(cardVaultRetentionExplanation, isNot(contains('latest 3')));
    });
    test('grid sorts by rarity, foil and date, and filters every pick', () {
      final entries = _gridEntries();
      List<int> ids({
        CardVaultFilters filters = const CardVaultFilters(),
        CardVaultSort sort = CardVaultSort.rarity,
      }) => [
        for (final e in visibleCardVaultEntries(
          entries,
          filters: filters,
          sort: sort,
        ))
          e.id,
      ];

      // Mythic over Legendary, rare Tier 4s newest first, then the
      // rare Tier 2, uncommon, common — whatever order arrived.
      expect(ids(), [2, 8, 5, 6, 3, 4, 7, 1]);
      expect(ids(sort: CardVaultSort.newest), [6, 4, 3, 8, 5, 2, 1, 7]);
      expect(
        ids(sort: CardVaultSort.oldest),
        [1, 2, 5, 8, 3, 4, 6, 7],
        reason: 'the undated card is last either way',
      );

      expect(ids(filters: const CardVaultFilters(rarity: 'rare')), [6, 3, 4]);
      expect(ids(filters: const CardVaultFilters(foilTier: 0)), [7, 1]);
      expect(ids(filters: const CardVaultFilters(foilTier: 4)), [6, 3]);
      expect(ids(filters: const CardVaultFilters(artwork: 'normal')),
          [2, 8, 1]);
      expect(
        ids(filters: const CardVaultFilters(artwork: 'championship')),
        [4],
      );
      expect(ids(filters: const CardVaultFilters(artwork: 'full_art')),
          [5, 6, 3]);
      expect(ids(filters: const CardVaultFilters(artwork: 'unknown')), [7]);
      expect(
        ids(filters: const CardVaultFilters(scene: 'mountain ranges')),
        [6, 3],
        reason: 'collection copy and manual extra share the scene',
      );
      expect(
        ids(filters: const CardVaultFilters(scene: 'Augusta National')),
        [4],
      );
      expect(
        ids(filters: const CardVaultFilters(savedType: 'collection')),
        [2, 8, 5, 3, 4],
      );
      expect(
        ids(filters: const CardVaultFilters(savedType: 'manual')),
        [6, 4, 7, 1],
      );
      expect(ids(filters: const CardVaultFilters(packTier: 'ace')), [3, 4]);
      expect(
        ids(
          filters: const CardVaultFilters(
            rarity: 'rare',
            artwork: 'full_art',
            savedType: 'collection',
          ),
        ),
        [3],
      );
      expect(
        ids(
          filters: const CardVaultFilters(
            rarity: 'mythic',
            artwork: 'championship',
          ),
        ),
        isEmpty,
      );
      expect(
        const CardVaultFilters(rarity: 'rare', foilTier: 0, scene: 'x')
            .activeCount,
        3,
      );
    });
    test('portrait cache stays bounded however large the Vault', () async {
      GeneratedPortraitCache.clearForTest();
      addTearDown(GeneratedPortraitCache.clearForTest);
      for (var i = 0; i < GeneratedPortraitCache.maxEntries + 12; i++) {
        await GeneratedPortraitCache.fetch('card-$i', () async => _pngBytes);
      }
      expect(GeneratedPortraitCache.bytesFor('card-0'), isNull,
          reason: 'the oldest portraits make room');
      expect(
        GeneratedPortraitCache.bytesFor(
          'card-${GeneratedPortraitCache.maxEntries + 11}',
        ),
        isNotNull,
      );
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


    /// Pick [label] from the dropdown at [key].
    Future<void> pick(WidgetTester tester, String key, String label) async {
      await tester.ensureVisible(find.byKey(Key(key), skipOffstage: false));
      await tester.pump();
      await tester.tap(find.byKey(Key(key)));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 350));
      await tester.tap(find.text(label).last);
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

      expect(find.text(cardVaultRetentionExplanation), findsOneWidget);
      expect(find.text('1/118'), findsOneWidget);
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
      expect(find.byKey(const Key('vault-grid')), findsOneWidget);
      expect(find.text('RARE · Tier 2'), findsOneWidget);
      expect(find.text('Collection'), findsWidgets);
      expect(
        find.text('Championship · Augusta National · Ace pack · '
            'Dec 11, 2026'),
        findsOneWidget,
      );
      // Two across on a phone: the manual common sits beside it.
      expect(find.byKey(const Key('vault-use-6')), findsOneWidget);
      expect(find.text('Saved by you'), findsOneWidget);
      expect(
        tester.getCenter(find.byKey(const Key('vault-preview-7'))).dx,
        lessThan(
          tester.getCenter(find.byKey(const Key('vault-preview-6'))).dx,
        ),
        reason: 'rarity order puts the rare first',
      );
      expect(find.text('Use on profile'), findsWidgets);
      // Static grid faces only — no spinning card timers in the grid.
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
      await tester.drag(find.byType(ListView).last, const Offset(0, -400));
      await tester.pump();
      expect(
        find.text('Collection · Championship · Augusta National · Ace pack · '
            'Saved Dec 11, 2026'),
        findsOneWidget,
      );
      expect(
        find.text('RARE · Tier 2 glossy shine, white golf-ball border'),
        findsOneWidget,
        reason: 'the detail keeps the full provenance',
      );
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
      expect(find.text('On profile'), findsOneWidget);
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
      expect(
        find.textContaining('first copy of each of the 118 combinations'),
        findsOneWidget,
      );
      await tester.ensureVisible(find.byKey(const Key('vault-save-current')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('vault-save-current')));
      await tester.pump();
      await tester.pump();
      expect(api.saveCalls, 1);
      expect(
        find.text('Current card saved to your Vault.'),
        findsWidgets,
      );
      await tester.scrollUntilVisible(
        find.byKey(const Key('vault-use-8')),
        200,
      );
      await tester.pump();
      expect(find.textContaining('Saved by you'), findsWidgets);
      expect(find.text('Your Vault is empty'), findsNothing);
    });


    testWidgets('saving a collection current card marks it manual in '
        'place, even when the refresh fails', (tester) async {
      final api = _FakeApiClient()
        ..vault = _vaultData(
          currentVaultEntryId: 7,
          currentCard: _cardJson(rarity: 'rare', foilTier: 2),
        )
        ..saveCreated = false
        ..saveEntryOverride = CardVaultEntry.fromJson(
          _entryJson(
            id: 7,
            source: 'repull',
            packTier: 'ace',
            retentionReasons: ['collection', 'manual'],
            isManual: true,
          ),
        );
      await pumpVault(tester, api);

      expect(
        find.textContaining('collection copy'),
        findsOneWidget,
      );
      expect(
        tester
            .widget<OutlinedButton>(
              find.byKey(const Key('vault-save-current')),
            )
            .onPressed,
        isNotNull,
        reason: 'a collection copy can also be saved by hand',
      );
      // The refresh after the save fails, so what is on screen is
      // the screen's own updated copy, not a reload.
      api.vaultLoadFailures = 1;
      await tester.ensureVisible(find.byKey(const Key('vault-save-current')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('vault-save-current')));
      await tester.pump();
      await tester.pump();

      expect(api.saveCalls, 1);
      expect(
        find.text(
          'Current card saved by you in your Vault.',
        ),
        findsWidgets,
        reason: 'created=false still records the manual save',
      );
      expect(
        tester
            .widget<OutlinedButton>(
              find.byKey(const Key('vault-save-current')),
            )
            .onPressed,
        isNull,
      );
      expect(
        find.textContaining('Saved by you in your Vault.'),
        findsOneWidget,
      );
      await tester.scrollUntilVisible(
        find.byKey(const Key('vault-use-7')),
        200,
      );
      await tester.pump();
      expect(find.byKey(const Key('vault-use-7')), findsOneWidget);
      expect(
        find.text('Collection · Saved by you'),
        findsOneWidget,
        reason: 'same exact entry, both reasons',
      );
    });

    testWidgets('an already manually saved current card reads as '
        'manual, with nothing to save', (tester) async {
      final api = _FakeApiClient()
        ..vault = _vaultData(
          currentVaultEntryId: 6,
          currentManualSaved: true,
        );
      await pumpVault(tester, api);

      expect(
        find.textContaining('Saved by you in your Vault.'),
        findsOneWidget,
      );
      expect(
        tester
            .widget<OutlinedButton>(
              find.byKey(const Key('vault-save-current')),
            )
            .onPressed,
        isNull,
      );
      expect(
        find.descendant(
          of: find.byKey(const Key('vault-save-current')),
          matching: find.text('Saved by you'),
        ),
        findsOneWidget,
      );
      await tester.ensureVisible(find.byKey(const Key('vault-save-current')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('vault-save-current')));
      await tester.pump();
      expect(api.saveCalls, 0);
    });

    testWidgets('a display change keeps retention and the manual '
        'current card when the refresh fails', (tester) async {
      final api = _FakeApiClient()
        ..vault = _vaultData(
          displayedVaultId: 7,
          currentVaultEntryId: 6,
          currentManualSaved: true,
        );
      await pumpVault(tester, api);

      api.vaultLoadFailures = 1;
      await tester.tap(find.byKey(const Key('vault-use-current')));
      await tester.pump();
      await tester.pump();
      expect(api.displayRequests, [null]);
      expect(
        tester
            .widget<OutlinedButton>(
              find.byKey(const Key('vault-save-current')),
            )
            .onPressed,
        isNull,
        reason: 'the current card is still manual after the switch',
      );
      expect(
        find.textContaining('Saved by you in your Vault.'),
        findsOneWidget,
      );
      await tester.scrollUntilVisible(
        find.byKey(const Key('vault-use-7')),
        200,
      );
      await tester.pump();
      expect(find.textContaining('Championship · Augusta National'),
          findsOneWidget);
    });


    testWidgets('grid defaults to rarity order and re-sorts by date', (
      tester,
    ) async {
      final api = _FakeApiClient()..vault = _gridData();
      await pumpVault(tester, api);

      await tester.scrollUntilVisible(find.byKey(const Key('vault-sort')), 200);
      await tester.pump();
      expect(find.text('8 cards'), findsOneWidget);
      expect(find.text('Rarity'), findsOneWidget, reason: 'the default sort');
      await tester.scrollUntilVisible(
        find.byKey(const Key('vault-preview-2')),
        200,
      );
      await tester.pump();
      // Mythic first, Legendary beside it, two across on a phone.
      final mythic = tester.getCenter(find.byKey(const Key('vault-preview-2')));
      final legendary =
          tester.getCenter(find.byKey(const Key('vault-preview-8')));
      expect(mythic.dx, lessThan(legendary.dx));
      expect(mythic.dy, closeTo(legendary.dy, 1));
      expect(find.text('MYTHIC · Tier 1'), findsOneWidget);

      await pick(tester, 'vault-sort', 'Newest');
      await tester.scrollUntilVisible(
        find.byKey(const Key('vault-preview-6')),
        200,
      );
      await tester.pump();
      // The Dec 7 rare leads now, the Dec 6 championship beside it.
      final newest = tester.getCenter(find.byKey(const Key('vault-preview-6')));
      final next = tester.getCenter(find.byKey(const Key('vault-preview-4')));
      expect(newest.dx, lessThan(next.dx));
      expect(newest.dy, closeTo(next.dy, 1));
      expect(find.textContaining('Championship · Augusta National'), findsOneWidget);
    });

    testWidgets('filters narrow the grid, clear, and say when nothing '
        'matches', (tester) async {
      final api = _FakeApiClient()..vault = _gridData();
      await pumpVault(tester, api);

      await tester.scrollUntilVisible(
        find.byKey(const Key('vault-filters-toggle')),
        200,
      );
      await tester.pump();
      expect(find.byKey(const Key('vault-filter-rarity')), findsNothing,
          reason: 'filters start tucked away');
      await tester.tap(find.byKey(const Key('vault-filters-toggle')));
      await tester.pump();

      await pick(tester, 'vault-filter-rarity', 'Rare');
      expect(find.text('3 of 8 cards'), findsOneWidget);
      expect(find.text('Filters · 1'), findsOneWidget);
      // Championship by kind, then its exact scene.
      await pick(tester, 'vault-filter-artwork', 'Championship');
      expect(find.text('1 of 8 cards'), findsOneWidget);
      await pick(tester, 'vault-filter-scene', 'Augusta National');
      expect(find.text('Filters · 3'), findsOneWidget);
      await pick(tester, 'vault-filter-saved', 'Collection');
      expect(find.text('1 of 8 cards'), findsOneWidget);
      await tester.scrollUntilVisible(
        find.byKey(const Key('vault-preview-4')),
        200,
      );
      await tester.pump();
      expect(find.byKey(const Key('vault-preview-4')), findsOneWidget);
      expect(find.byKey(const Key('vault-preview-3')), findsNothing);

      await tester.ensureVisible(find.byKey(const Key('vault-clear-filters')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('vault-clear-filters')));
      await tester.pump();
      expect(find.text('8 cards'), findsOneWidget);
      expect(find.text('All rarities'), findsOneWidget,
          reason: 'clearing shows up in the dropdowns at once');

      await pick(tester, 'vault-filter-rarity', 'Mythic');
      await pick(tester, 'vault-filter-artwork', 'Championship');
      await tester.scrollUntilVisible(
        find.text('No cards match these filters'),
        200,
      );
      await tester.pump();
      expect(find.text('0 of 8 cards'), findsOneWidget);
      await tester.tap(find.byKey(const Key('vault-clear-filters-empty')));
      await tester.pump();
      expect(find.text('8 cards'), findsOneWidget);
      expect(find.text('No cards match these filters'), findsNothing);
    });

    testWidgets('manual extra of a collection combination can be used',
        (tester) async {
      final entries = _gridEntries()
          .where((e) => e.id == 3 || e.id == 6)
          .toList();
      expect(entries.map((e) => e.combinationKey).toSet(),
          {'rare-mountains'});
      final api = _FakeApiClient()
        ..vault = CardVaultData(
          entries: entries,
          currentCard: TradingCard.fromJson(_cardJson()),
          collectionCount: 1,
        );
      await pumpVault(tester, api);
      expect(find.text('1/118'), findsOneWidget,
          reason: 'the extra does not inflate collection progress');
      await tester.scrollUntilVisible(
          find.byKey(const Key('vault-use-6')), 200);
      await tester.pump();
      expect(find.textContaining('mountain ranges'), findsWidgets);
      await tester.tap(find.byKey(const Key('vault-use-6')));
      await tester.pump();
      await tester.pump();
      expect(api.displayRequests, [6]);
    });

    testWidgets('legacy unknown manual displays and filters safely',
        (tester) async {
      final api = _FakeApiClient()
        ..vault = CardVaultData(
          entries: [_gridEntries().firstWhere((e) => e.id == 7)],
          currentCard: TradingCard.fromJson(_cardJson()),
        );
      await pumpVault(tester, api);
      await tester.scrollUntilVisible(
          find.byKey(const Key('vault-filters-toggle')), 200);
      await tester.pump();
      await tester.tap(find.byKey(const Key('vault-filters-toggle')));
      await tester.pump();
      await pick(tester, 'vault-filter-artwork', 'Artwork unknown');
      expect(find.text('1 card'), findsOneWidget);
      await tester.scrollUntilVisible(
          find.byKey(const Key('vault-use-7')), 200);
      await tester.pump();
      expect(find.text('Saved by you'), findsOneWidget);
      expect(find.textContaining('Normal artwork'), findsNothing);
    });

    testWidgets('a large Vault builds only the tiles near the screen', (
      tester,
    ) async {
      final api = _FakeApiClient()
        ..vault = CardVaultData(
          entries: [
            for (var id = 100; id < 148; id++)
              CardVaultEntry.fromJson(
                _entryJson(
                  id: id,
                  source: 'manual',
                  retentionReasons: ['manual'],
                  isManual: true,
                  card: _cardJson(
                    isVaultCard: true,
                    vaultEntryId: id,
                    vaultSource: 'manual',
                    vaultRetentionReasons: ['manual'],
                    vaultIsManual: true,
                  ),
                ),
              ),
          ],
          currentCard: TradingCard.fromJson(_cardJson()),
        );
      await pumpVault(tester, api);

      expect(
        find.byType(StaticCardFace).evaluate().length,
        lessThan(12),
        reason: '48 manual saves, only the visible tiles built',
      );
      expect(find.byType(TradingCardWidget), findsNothing);
      await tester.scrollUntilVisible(
        find.byKey(const Key('vault-use-100')),
        600,
      );
      await tester.pump();
      expect(find.byKey(const Key('vault-use-100')), findsOneWidget,
          reason: 'the last card is reachable and usable');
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
        find.text('Collection · Championship · Augusta National · Ace pack · '
            'Saved Dec 11, 2026'),
        findsOneWidget,
      );

      // A manual save reads "Saved by you" only to its owner.
      final manual = TradingCard.fromJson(
        _vaultCardJson(retentionReasons: ['manual'], isManual: true),
      );
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(body: CardVaultIndicator(card: manual)),
        ),
      );
      expect(find.textContaining('Saved manually'), findsOneWidget);
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: CardVaultIndicator(card: manual, ownCard: true),
          ),
        ),
      );
      expect(find.textContaining('Saved by you'), findsOneWidget);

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
