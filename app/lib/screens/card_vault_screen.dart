import 'package:flutter/material.dart';

import '../models/models.dart';
import '../services/api_client.dart';
import '../widgets/card_vault_indicator.dart';
import '../widgets/common.dart';
import '../widgets/mini_player_card.dart';
import '../widgets/trading_card.dart';

/// The owner's Card Vault.
///
/// A season has 118 specific combinations. The server keeps the
/// first copy of each automatically and never duplicates a repeat
/// automatically; the owner can save unlimited manual extras,
/// including the same combination. The grid shows collection
/// progress, sorts by rarity first, and filters by rarity, foil,
/// artwork, exact scene, saved type and pack. Any snapshot can be
/// used on the profile while the live card keeps changing
/// underneath, and "Use current card" switches back. There is
/// deliberately no delete: a Vault card is a kept pull, not a draft.
///
/// Pops with the latest displayed [TradingCard] when the selection
/// changed, so Profile can update without showing a stale card;
/// pops with null when nothing about the display changed.
///
/// The grid uses static card faces, built lazily however large
/// the Vault grows: interactive cards would mean an auto-spin
/// timer each, and portraits come through the bounded shared
/// portrait cache. Tapping a preview opens the full interactive
/// card.
class CardVaultScreen extends StatefulWidget {
  final ApiClient api;

  const CardVaultScreen({super.key, required this.api});

  @override
  State<CardVaultScreen> createState() => _CardVaultScreenState();
}

class _CardVaultScreenState extends State<CardVaultScreen> {
  CardVaultData? _data;
  bool _loading = true;
  bool _error = false;

  /// Key of the action in flight ('save', 'current', 'vault-5'), so
  /// every Vault action disables while one is running.
  String? _busy;

  /// Latest displayed card returned by a display change, handed
  /// back to Profile on the way out.
  TradingCard? _changedCard;

  /// Grid order and filters. Rarity first by default; the filter
  /// panel starts closed so the cards are what you see.
  CardVaultSort _sort = CardVaultSort.rarity;
  bool _filtersOpen = false;
  String? _rarityFilter;
  int? _foilFilter;
  String? _artworkFilter;
  String? _sceneFilter;
  String? _savedFilter;
  String? _packFilter;

  void _clearFilters() => setState(() {
    _rarityFilter = null;
    _foilFilter = null;
    _artworkFilter = null;
    _sceneFilter = null;
    _savedFilter = null;
    _packFilter = null;
  });

  @override
  void initState() {
    super.initState();
    _load();
  }

  /// (Re)load the Vault. A failed refresh keeps the data already on
  /// screen; only a failed first load becomes the error state.
  Future<bool> _load({bool showLoading = false}) async {
    if (showLoading && mounted) {
      setState(() {
        _loading = true;
        _error = false;
      });
    }
    try {
      final data = await widget.api.getCardVault();
      if (!mounted) return false;
      setState(() {
        _data = data;
        _loading = false;
        _error = false;
      });
      return true;
    } catch (_) {
      if (!mounted) return false;
      setState(() {
        _loading = false;
        _error = _data == null;
      });
      return false;
    }
  }

  String _errorMessage(Object e, String fallback) =>
      e is ApiException ? friendlyApiMessage(e) : fallback;

  Future<void> _saveCurrent() async {
    if (_busy != null) return;
    // What the screen knew before the save: `created` alone cannot
    // say whether this exact card was already saved by the owner.
    final wasManualSaved = _data?.currentManualSaved ?? false;
    setState(() => _busy = 'save');
    try {
      final result = await widget.api.saveCurrentCardToVault();
      if (!mounted) return;
      // Show the manual entry even if the follow-up refresh
      // hiccups; a successful refresh then replaces this with
      // server truth. The same entry id is replaced in place; a
      // new id is an extra, even for the same combination.
      final data = _data;
      if (data != null) {
        final saved = _manual(result.entry);
        final exists = data.entries.any((e) => e.id == saved.id);
        setState(() {
          _data = CardVaultData(
            entries: exists
                ? [
                    for (final entry in data.entries)
                      if (entry.id == saved.id)
                        saved.copyWith(
                          isDisplayed:
                              entry.isDisplayed ||
                              saved.isDisplayed ||
                              entry.id == data.displayedVaultId,
                        )
                      else
                        entry,
                  ]
                : [saved, ...data.entries],
            displayedVaultId: data.displayedVaultId,
            currentCard: data.currentCard,
            currentVaultEntryId: saved.id,
            currentManualSaved: true,
            collectionCount: data.collectionCount,
            collectionTotal: data.collectionTotal,
          );
        });
      }
      showSnack(
        context,
        wasManualSaved
            ? 'Your current card is already saved by you in your Vault.'
            : result.created
            ? 'Current card saved to your Vault.'
            : 'Current card saved by you in your Vault.',
      );
      await _load();
    } catch (e) {
      if (mounted) {
        showSnack(
          context,
          _errorMessage(e, 'Could not save the current card — try again.'),
          error: true,
        );
      }
    } finally {
      if (mounted) setState(() => _busy = null);
    }
  }

  Future<void> _display(int? vaultId) async {
    if (_busy != null) return;
    setState(() => _busy = vaultId == null ? 'current' : 'vault-$vaultId');
    try {
      final result = await widget.api.setDisplayedVaultCard(vaultId);
      PlayerCardCache.clear(); // minis show the new displayed card
      if (!mounted) return;
      _changedCard = result.card;
      // Reflect the server's selection immediately, then refresh:
      // the display change already succeeded, so a failed GET must
      // not leave the old selection on screen.
      final data = _data;
      if (data != null) {
        setState(() {
          _data = CardVaultData(
            entries: [
              for (final entry in data.entries)
                entry.copyWith(
                  isDisplayed: entry.id == result.displayedVaultId,
                ),
            ],
            displayedVaultId: result.displayedVaultId,
            currentCard: data.currentCard,
            currentVaultEntryId: data.currentVaultEntryId,
            currentManualSaved: data.currentManualSaved,
            collectionCount: data.collectionCount,
            collectionTotal: data.collectionTotal,
          );
        });
      }
      showSnack(
        context,
        vaultId == null
            ? 'Your current card is on your profile.'
            : 'Vault card is on your profile.',
      );
      await _load();
    } catch (e) {
      if (mounted) {
        showSnack(
          context,
          _errorMessage(e, 'Could not change the displayed card — try again.'),
          error: true,
        );
      }
    } finally {
      if (mounted) setState(() => _busy = null);
    }
  }

  void _openDetail({
    required String title,
    required TradingCard card,
    required List<String> lines,
  }) {
    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => _CardVaultDetailScreen(
          title: title,
          card: card,
          lines: lines,
          portraitFetcher: widget.api.fetchCardPortrait,
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return PopScope<TradingCard?>(
      canPop: false,
      onPopInvokedWithResult: (didPop, result) {
        if (!didPop) Navigator.of(context).pop(_changedCard);
      },
      child: Scaffold(
        appBar: AppBar(title: const Text('Card Vault')),
        body: _buildBody(),
      ),
    );
  }

  Widget _buildBody() {
    if (_loading && _data == null) {
      return const Center(child: CircularProgressIndicator());
    }
    final data = _data;
    if (_error || data == null) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(Icons.lock_outline, size: 48, color: Colors.grey),
              const SizedBox(height: 12),
              const Text(
                'Your Card Vault couldn\'t load right now.',
                textAlign: TextAlign.center,
              ),
              const SizedBox(height: 12),
              FilledButton(
                key: const Key('vault-retry'),
                onPressed: () => _load(showLoading: true),
                child: const Text('Retry'),
              ),
            ],
          ),
        ),
      );
    }

    // Filter options come from what is actually in the Vault
    // (rarity, foil, pack), and a pick that a refresh removed
    // quietly stops applying instead of stranding the dropdown.
    final rarities = [
      for (final rarity in cardRarityOrder)
        if (data.entries.any((e) => e.card.rarity == rarity)) rarity,
      ...{
        for (final e in data.entries)
          if (!cardRarityOrder.contains(e.card.rarity)) e.card.rarity,
      },
    ];
    final foilTiers = {for (final e in data.entries) e.card.foilTier}.toList()
      ..sort();
    final packs = {
      for (final e in data.entries)
        if ((e.packTier ?? e.card.vaultPackTier) != null)
          (e.packTier ?? e.card.vaultPackTier)!,
    }.toList()..sort();
    final scenes = {
      for (final e in data.entries)
        if ((e.artworkKind == 'full_art' ||
                e.artworkKind == 'championship') &&
            e.artworkScene != null)
          e.artworkScene!,
    }.toList()..sort();
    final hasUnknownArtwork =
        data.entries.any((e) => e.artworkKind == null);
    final filters = CardVaultFilters(
      rarity: rarities.contains(_rarityFilter) ? _rarityFilter : null,
      foilTier: foilTiers.contains(_foilFilter) ? _foilFilter : null,
      artwork: _artworkFilter == 'unknown' && !hasUnknownArtwork
          ? null
          : _artworkFilter,
      scene: scenes.contains(_sceneFilter) ? _sceneFilter : null,
      savedType: _savedFilter,
      packTier: packs.contains(_packFilter) ? _packFilter : null,
    );
    final visible = visibleCardVaultEntries(
      data.entries,
      filters: filters,
      sort: _sort,
    );

    // Current card, heading/sort/filters, then the lazy grid.
    return Column(
      children: [
        if (_busy != null) const LinearProgressIndicator(),
        Expanded(
          child: LayoutBuilder(
            builder: (context, constraints) {
              final contentWidth = constraints.maxWidth - 32;
              return RefreshIndicator(
                onRefresh: _load,
                child: CustomScrollView(
                  physics: const AlwaysScrollableScrollPhysics(),
                  slivers: [
                    SliverPadding(
                      padding: const EdgeInsets.fromLTRB(16, 16, 16, 0),
                      sliver: SliverToBoxAdapter(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            _buildCurrent(data),
                            const SizedBox(height: 24),
                            if (data.entries.isEmpty) ...[
                              const Text(
                                'In your Vault',
                                style: TextStyle(
                                  fontSize: 16,
                                  fontWeight: FontWeight.bold,
                                ),
                              ),
                              const SizedBox(height: 8),
                              _buildEmpty(),
                            ] else
                              _buildToolbar(
                                contentWidth: contentWidth,
                                total: data.entries.length,
                                shown: visible.length,
                                filters: filters,
                                rarities: rarities,
                                foilTiers: foilTiers,
                                packs: packs,
                                scenes: scenes,
                                hasUnknownArtwork: hasUnknownArtwork,
                              ),
                          ],
                        ),
                      ),
                    ),
                    if (data.entries.isNotEmpty && visible.isEmpty)
                      SliverPadding(
                        padding: const EdgeInsets.fromLTRB(16, 12, 16, 16),
                        sliver: SliverToBoxAdapter(child: _buildNoMatches()),
                      )
                    else if (visible.isNotEmpty)
                      _buildGrid(data, visible, contentWidth),
                    const SliverToBoxAdapter(child: SizedBox(height: 16)),
                  ],
                ),
              );
            },
          ),
        ),
      ],
    );
  }

  /// Responsive lazy grid: two cards across on a phone, more as
  /// the window widens, and only the tiles near the screen are
  /// ever built, however many cards the Vault holds.
  Widget _buildGrid(
    CardVaultData data,
    List<CardVaultEntry> visible,
    double contentWidth,
  ) {
    const spacing = 12.0;
    final columns = (contentWidth / 185).floor().clamp(2, 6);
    final tileWidth = (contentWidth - spacing * (columns - 1)) / columns;
    // Tile padding, the 2:3 preview, then the text and button
    // block under it (see _buildEntry), grown with the reader's
    // text size so large type never clips.
    final scale = _textScale(context);
    final tileHeight = (tileWidth - 20) * 1.5 + 80 + 88 * scale;
    return SliverPadding(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 0),
      sliver: SliverGrid.builder(
        key: const Key('vault-grid'),
        gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
          crossAxisCount: columns,
          crossAxisSpacing: spacing,
          mainAxisSpacing: spacing,
          mainAxisExtent: tileHeight,
        ),
        itemCount: visible.length,
        itemBuilder: (context, index) => _buildEntry(data, visible[index]),
      ),
    );
  }

  /// Heading and count, the sort pick, and the filters behind one
  /// button so the grid stays clean until they are wanted.
  Widget _buildToolbar({
    required double contentWidth,
    required int total,
    required int shown,
    required CardVaultFilters filters,
    required List<String> rarities,
    required List<int> foilTiers,
    required List<String> packs,
    required List<String> scenes,
    required bool hasUnknownArtwork,
  }) {
    final active = filters.activeCount;
    final half = contentWidth >= 340 ? (contentWidth - 12) / 2 : contentWidth;
    Widget field(Widget child) => SizedBox(width: half, child: child);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            const Expanded(
              child: Text(
                'In your Vault',
                style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold),
              ),
            ),
            Text(
              shown == total
                  ? '$total ${total == 1 ? 'card' : 'cards'}'
                  : '$shown of $total cards',
              style: const TextStyle(color: Colors.grey),
            ),
          ],
        ),
        const SizedBox(height: 8),
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Expanded(
              child: _dropdown(
                key: const Key('vault-sort'),
                label: 'Sort by',
                value: _sort.name,
                options: const {
                  'rarity': 'Rarity',
                  'newest': 'Newest',
                  'oldest': 'Oldest',
                },
                onChanged: (value) =>
                    setState(() => _sort = CardVaultSort.values.byName(value)),
              ),
            ),
            const SizedBox(width: 8),
            OutlinedButton.icon(
              key: const Key('vault-filters-toggle'),
              onPressed: () => setState(() => _filtersOpen = !_filtersOpen),
              icon: const Icon(Icons.tune, size: 18),
              label: Text(active == 0 ? 'Filters' : 'Filters · $active'),
            ),
          ],
        ),
        if (_filtersOpen) ...[
          const SizedBox(height: 12),
          Wrap(
            spacing: 12,
            runSpacing: 12,
            children: [
              field(
                _dropdown(
                  key: const Key('vault-filter-rarity'),
                  label: 'Rarity',
                  value: filters.rarity ?? 'all',
                  options: {
                    'all': 'All rarities',
                    for (final rarity in rarities) rarity: _titleCase(rarity),
                  },
                  onChanged: (value) => setState(
                    () => _rarityFilter = value == 'all' ? null : value,
                  ),
                ),
              ),
              field(
                _dropdown(
                  key: const Key('vault-filter-foil'),
                  label: 'Foil',
                  value: filters.foilTier?.toString() ?? 'all',
                  options: {
                    'all': 'All foil',
                    for (final tier in foilTiers)
                      '$tier': tier == 0 ? 'No foil' : 'Tier $tier',
                  },
                  onChanged: (value) => setState(
                    () =>
                        _foilFilter = value == 'all' ? null : int.parse(value),
                  ),
                ),
              ),
              field(
                _dropdown(
                  key: const Key('vault-filter-artwork'),
                  label: 'Artwork',
                  value: filters.artwork ?? 'all',
                  options: {
                    'all': 'All artwork',
                    'normal': 'Normal artwork',
                    'full_art': 'Full art',
                    'championship': 'Championship',
                    if (hasUnknownArtwork) 'unknown': 'Artwork unknown',
                  },
                  onChanged: (value) => setState(
                    () => _artworkFilter = value == 'all' ? null : value,
                  ),
                ),
              ),
              if (scenes.isNotEmpty)
                field(
                  _dropdown(
                    key: const Key('vault-filter-scene'),
                    label: 'Scene',
                    value: filters.scene ?? 'all',
                    options: {
                      'all': 'All scenes',
                      for (final scene in scenes) scene: scene,
                    },
                    onChanged: (value) => setState(
                      () => _sceneFilter = value == 'all' ? null : value,
                    ),
                  ),
                ),
              field(
                _dropdown(
                  key: const Key('vault-filter-saved'),
                  label: 'Saved',
                  value: filters.savedType ?? 'all',
                  options: const {
                    'all': 'All cards',
                    'collection': 'Collection',
                    'manual': 'Saved by you',
                  },
                  onChanged: (value) => setState(
                    () => _savedFilter = value == 'all' ? null : value,
                  ),
                ),
              ),
              if (packs.isNotEmpty)
                field(
                  _dropdown(
                    key: const Key('vault-filter-pack'),
                    label: 'Pack',
                    value: filters.packTier ?? 'all',
                    options: {
                      'all': 'All packs',
                      for (final pack in packs)
                        pack: cardVaultPackLabel(pack) ?? pack,
                    },
                    onChanged: (value) => setState(
                      () => _packFilter = value == 'all' ? null : value,
                    ),
                  ),
                ),
            ],
          ),
          if (active > 0) ...[
            const SizedBox(height: 4),
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton.icon(
                key: const Key('vault-clear-filters'),
                onPressed: _clearFilters,
                icon: const Icon(Icons.clear, size: 18),
                label: const Text('Clear filters'),
              ),
            ),
          ],
        ],
      ],
    );
  }

  /// One controlled dropdown: the value always comes from state,
  /// so clearing the filters shows up here at once.
  Widget _dropdown({
    required Key key,
    required String label,
    required String value,
    required Map<String, String> options,
    required ValueChanged<String> onChanged,
  }) {
    return InputDecorator(
      decoration: InputDecoration(
        labelText: label,
        border: const OutlineInputBorder(),
        isDense: true,
        contentPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      ),
      child: DropdownButtonHideUnderline(
        child: DropdownButton<String>(
          key: key,
          value: options.containsKey(value) ? value : options.keys.first,
          isExpanded: true,
          isDense: true,
          items: [
            for (final option in options.entries)
              DropdownMenuItem(
                value: option.key,
                child: Text(option.value, overflow: TextOverflow.ellipsis),
              ),
          ],
          onChanged: (picked) {
            if (picked != null) onChanged(picked);
          },
        ),
      ),
    );
  }

  Widget _buildNoMatches() {
    return Card(
      margin: EdgeInsets.zero,
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          children: [
            const Icon(Icons.search_off, color: Colors.grey),
            const SizedBox(height: 8),
            const Text(
              'No cards match these filters',
              style: TextStyle(fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 4),
            const Text(
              'Try a different rarity, foil, artwork or saved type.',
              textAlign: TextAlign.center,
              style: TextStyle(color: Colors.grey),
            ),
            const SizedBox(height: 8),
            OutlinedButton.icon(
              key: const Key('vault-clear-filters-empty'),
              onPressed: _clearFilters,
              icon: const Icon(Icons.clear, size: 18),
              label: const Text('Clear filters'),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildCurrent(CardVaultData data) {
    final card = data.currentCard;
    final currentDisplayed = data.displayedVaultId == null;
    // Only this exact card already being manual leaves nothing to
    // save; a collection copy or a repeat combination can be saved.
    // No note when the current card has no entry — an older server
    // does not say either way, so the screen never claims it is out.
    final retentionNote = data.currentManualSaved
        ? 'Saved by you in your Vault.'
        : data.currentVaultEntryId != null
        ? 'In your Vault as a collection copy. You can also save '
              'this card yourself.'
        : null;
    final artwork = cardArtworkLabel(card.artworkKind, card.artworkScene);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Text(
          cardVaultRetentionExplanation,
          style: TextStyle(color: Colors.grey),
        ),
        const SizedBox(height: 16),
        Row(
          children: [
            const Expanded(
              child: Text(
                'Collection',
                style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold),
              ),
            ),
            Text(
              '${data.collectionCount}/${data.collectionTotal}',
              key: const Key('vault-collection-progress'),
              style: const TextStyle(fontWeight: FontWeight.bold),
            ),
          ],
        ),
        const SizedBox(height: 8),
        LinearProgressIndicator(
          value: data.collectionTotal == 0
              ? 0
              : data.collectionCount / data.collectionTotal,
        ),
        const SizedBox(height: 16),
        const Text(
          'Current card',
          style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold),
        ),
        const SizedBox(height: 8),
        Card(
          margin: EdgeInsets.zero,
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                _preview(
                  key: const Key('vault-preview-current'),
                  card: card,
                  label: 'View current card',
                  onTap: () => _openDetail(
                    title: 'Current card',
                    card: card,
                    lines: [
                      _rarityLine(card),
                      ?artwork,
                      if (currentDisplayed)
                        'Currently displayed on your profile'
                      else
                        'Live card — a Vault card is displayed instead',
                      ?retentionNote,
                    ],
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Text(
                        _rarityLine(card),
                        style: const TextStyle(fontWeight: FontWeight.bold),
                      ),
                      if (artwork != null) ...[
                        const SizedBox(height: 4),
                        Text(
                          artwork,
                          style: const TextStyle(color: Colors.grey),
                        ),
                      ],
                      const SizedBox(height: 4),
                      Text(
                        currentDisplayed
                            ? 'This live card is on your profile.'
                            : 'Your live card. A Vault card is on your '
                                  'profile instead.',
                        style: const TextStyle(color: Colors.grey),
                      ),
                      if (retentionNote != null) ...[
                        const SizedBox(height: 4),
                        Text(
                          retentionNote,
                          style: const TextStyle(color: Colors.grey),
                        ),
                      ],
                      const SizedBox(height: 12),
                      FilledButton.icon(
                        key: const Key('vault-use-current'),
                        onPressed: _busy != null || currentDisplayed
                            ? null
                            : () => _display(null),
                        icon: const Icon(Icons.person_outline, size: 18),
                        label: Text(
                          currentDisplayed
                              ? 'Currently displayed'
                              : 'Use current card',
                        ),
                      ),
                      const SizedBox(height: 8),
                      OutlinedButton.icon(
                        key: const Key('vault-save-current'),
                        onPressed: _busy != null || data.currentManualSaved
                            ? null
                            : _saveCurrent,
                        icon: Icon(
                          data.currentManualSaved
                              ? Icons.check
                              : Icons.lock_outline,
                          size: 18,
                        ),
                        label: Text(
                          data.currentManualSaved
                              ? 'Saved by you'
                              : 'Save current card',
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildEmpty() {
    return const Card(
      margin: EdgeInsets.zero,
      child: ListTile(
        leading: Icon(Icons.lock_outline),
        title: Text('Your Vault is empty'),
        subtitle: Text(
          'The first copy of each of the 118 combinations will '
          'be kept here automatically, or save your current card '
          'above.',
        ),
      ),
    );
  }

  /// One grid tile: the card itself, why it is kept, and the
  /// profile action. The full provenance lives in the detail.
  Widget _buildEntry(CardVaultData data, CardVaultEntry entry) {
    final card = entry.card;
    final displayed = entry.isDisplayed || entry.id == data.displayedVaultId;
    final provenance = cardVaultProvenance(
      source: entry.source ?? card.vaultSource,
      retentionReasons: entry.retentionReasons,
      isManual: entry.isManual,
      artworkKind: entry.artworkKind,
      artworkScene: entry.artworkScene,
      packTier: entry.packTier ?? card.vaultPackTier,
      savedAt: entry.savedAt ?? card.vaultSavedAt,
    );
    final scale = _textScale(context);
    final labels = entry.retentionLabels;
    final artwork = cardArtworkLabel(entry.artworkKind, entry.artworkScene);
    final meta = [
      ?artwork,
      if (entry.packLabel != null) entry.packLabel!,
      if (cardVaultDateLabel(entry.savedAt ?? card.vaultSavedAt) != null)
        cardVaultDateLabel(entry.savedAt ?? card.vaultSavedAt)!,
    ].join(' · ');
    return Card(
      margin: EdgeInsets.zero,
      child: Padding(
        padding: const EdgeInsets.all(10),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            _preview(
              key: Key('vault-preview-${entry.id}'),
              card: card,
              label: 'View Vault card',
              fill: true,
              onTap: () => _openDetail(
                title: 'Vault card',
                card: card,
                lines: [
                  _rarityLine(card),
                  provenance,
                  if (entry.artworkKind == null) 'Artwork unknown',
                  if (card.serial.isNotEmpty)
                    '${card.seasonLabel} · ${card.serial}',
                  if (displayed) 'Currently displayed on your profile',
                ],
              ),
            ),
            const SizedBox(height: 8),
            SizedBox(
              height: 20 * scale,
              child: Text(
                '${card.rarityLabel} · '
                '${card.foilTier == 0 ? 'No foil' : 'Tier ${card.foilTier}'}',
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontWeight: FontWeight.bold),
              ),
            ),
            SizedBox(
              height: 34 * scale,
              child: Text(
                labels.isEmpty ? entry.sourceLabel : labels.join(' · '),
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(color: Colors.grey, fontSize: 13),
              ),
            ),
            SizedBox(
              height: 34 * scale,
              child: Text(
                meta,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(color: Colors.grey, fontSize: 13),
              ),
            ),
            const SizedBox(height: 4),
            SizedBox(
              height: 40,
              child: FilledButton.icon(
                key: Key('vault-use-${entry.id}'),
                onPressed: _busy != null || displayed
                    ? null
                    : () => _display(entry.id),
                style: FilledButton.styleFrom(
                  padding: const EdgeInsets.symmetric(horizontal: 8),
                  textStyle: const TextStyle(fontSize: 13),
                ),
                icon: Icon(
                  displayed ? Icons.check : Icons.person_outline,
                  size: 16,
                ),
                label: Text(
                  displayed ? 'On profile' : 'Use on profile',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  /// Static front at preview size. The face is laid out at its
  /// design size and scaled down, because the card's own type
  /// scale stops well before preview width. Grid tiles [fill]
  /// their width at the card's 2:3 shape; the current card keeps
  /// its fixed size.
  Widget _preview({
    required Key key,
    required TradingCard card,
    required String label,
    required VoidCallback onTap,
    bool fill = false,
  }) {
    final face = FittedBox(
      fit: BoxFit.contain,
      child: StaticCardFace(
        card: card,
        front: true,
        width: 320,
        height: 480,
        portraitFetcher: widget.api.fetchCardPortrait,
      ),
    );
    return Semantics(
      button: true,
      label: label,
      child: InkWell(
        key: key,
        onTap: onTap,
        borderRadius: BorderRadius.circular(12),
        child: fill
            ? AspectRatio(aspectRatio: 2 / 3, child: face)
            : SizedBox(width: 128, height: 192, child: face),
      ),
    );
  }
}

/// The reader's text size as a multiplier, for grid tiles whose
/// height the grid fixes up front.
double _textScale(BuildContext context) =>
    (MediaQuery.textScalerOf(context).scale(14) / 14).clamp(1.0, 1.8);

/// How the Vault grid is ordered.
enum CardVaultSort { rarity, newest, oldest }

/// The Vault grid's filters; null means "all" for that pick.
/// [artwork] is `normal`, `full_art`, `championship` or `unknown`;
/// [scene] is the exact server scene string; [savedType] is
/// `collection` or `manual`. A manual extra can share a combination
/// and scene with the collection copy and still match separately.
class CardVaultFilters {
  final String? rarity;
  final int? foilTier;
  final String? artwork;
  final String? scene;
  final String? savedType;
  final String? packTier;

  const CardVaultFilters({
    this.rarity,
    this.foilTier,
    this.artwork,
    this.scene,
    this.savedType,
    this.packTier,
  });

  int get activeCount => [
    rarity,
    foilTier,
    artwork,
    scene,
    savedType,
    packTier,
  ].where((pick) => pick != null).length;

  bool matches(CardVaultEntry entry) {
    if (rarity != null && entry.card.rarity != rarity) return false;
    if (foilTier != null && entry.card.foilTier != foilTier) return false;
    if (artwork == 'unknown' && entry.artworkKind != null) return false;
    if (artwork != null &&
        artwork != 'unknown' &&
        entry.artworkKind != artwork) {
      return false;
    }
    if (scene != null &&
        ((entry.artworkKind != 'full_art' &&
                entry.artworkKind != 'championship') ||
            entry.artworkScene != scene)) {
      return false;
    }
    final reasons = entry.retentionReasons;
    final savedOk = switch (savedType) {
      'collection' => reasons.contains('collection'),
      'manual' => entry.isManual || reasons.contains('manual'),
      _ => true,
    };
    if (!savedOk) return false;
    if (packTier != null &&
        (entry.packTier ?? entry.card.vaultPackTier) != packTier) {
      return false;
    }
    return true;
  }
}

/// The entries the grid shows, filtered and ordered. Rarity order
/// is displayed rarity first, then foil tier, then newest; the
/// date orders use when the card was pulled (or saved), with
/// undated cards last. Every order ends on the entry id, so the
/// grid never shuffles between refreshes.
List<CardVaultEntry> visibleCardVaultEntries(
  List<CardVaultEntry> entries, {
  CardVaultFilters filters = const CardVaultFilters(),
  CardVaultSort sort = CardVaultSort.rarity,
}) {
  int byRarity(CardVaultEntry a, CardVaultEntry b) {
    final rarity = cardRarityRank(b.card.rarity)
        .compareTo(cardRarityRank(a.card.rarity));
    if (rarity != 0) return rarity;
    return b.card.foilTier.compareTo(a.card.foilTier);
  }

  int byDate(CardVaultEntry a, CardVaultEntry b, {required bool newest}) {
    final aDate = a.sortDate;
    final bDate = b.sortDate;
    if (aDate == null || bDate == null) {
      if (aDate == null && bDate == null) return 0;
      return aDate == null ? 1 : -1; // undated last either way
    }
    return newest ? bDate.compareTo(aDate) : aDate.compareTo(bDate);
  }

  final visible = entries.where(filters.matches).toList();
  visible.sort((a, b) {
    final primary = switch (sort) {
      CardVaultSort.rarity => byRarity(a, b),
      CardVaultSort.newest => byDate(a, b, newest: true),
      CardVaultSort.oldest => byDate(a, b, newest: false),
    };
    if (primary != 0) return primary;
    final secondary = sort == CardVaultSort.rarity
        ? byDate(a, b, newest: true)
        : byRarity(a, b);
    if (secondary != 0) return secondary;
    return sort == CardVaultSort.oldest
        ? a.id.compareTo(b.id)
        : b.id.compareTo(a.id);
  });
  return visible;
}

String _titleCase(String value) => value.isEmpty
    ? value
    : '${value[0].toUpperCase()}${value.substring(1).toLowerCase()}';

/// A just-saved entry, manual no matter what the response carried,
/// so the local copy says so even if an older server left the
/// retention fields out.
CardVaultEntry _manual(CardVaultEntry entry) => entry.copyWith(
  retentionReasons: parseCardVaultRetentionReasons([
    ...entry.retentionReasons,
    'manual',
  ]),
  isManual: true,
);

String _foilLabel(int tier) => switch (tier) {
  1 => 'Tier 1 glossy shine',
  2 => 'Tier 2 glossy shine, white golf-ball border',
  3 => 'Tier 3 full-art rainbow foil',
  4 => 'Tier 4 gold dimpled, purple-and-gold foil',
  _ => tier > 4 ? 'Tier $tier foil' : 'No foil',
};

String _rarityLine(TradingCard card) =>
    '${card.rarityLabel} · ${_foilLabel(card.foilTier)}';

/// Full interactive card for one Vault entry (or the live card).
/// Only this screen runs the spinning [TradingCardWidget].
class _CardVaultDetailScreen extends StatelessWidget {
  final String title;
  final TradingCard card;
  final List<String> lines;
  final PortraitFetcher portraitFetcher;

  const _CardVaultDetailScreen({
    required this.title,
    required this.card,
    required this.lines,
    required this.portraitFetcher,
  });

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text(title)),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          TradingCardWidget(card: card, portraitFetcher: portraitFetcher),
          const SizedBox(height: 16),
          for (final line in lines)
            Padding(
              padding: const EdgeInsets.only(bottom: 4),
              child: Text(line, style: const TextStyle(color: Colors.grey)),
            ),
        ],
      ),
    );
  }
}
