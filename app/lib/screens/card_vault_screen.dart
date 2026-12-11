import 'package:flutter/material.dart';

import '../models/models.dart';
import '../services/api_client.dart';
import '../widgets/card_vault_indicator.dart';
import '../widgets/common.dart';
import '../widgets/mini_player_card.dart';
import '../widgets/trading_card.dart';

/// The owner's Card Vault.
///
/// Foil cards land here automatically; the live non-foil card can be
/// saved manually. Any Vault snapshot can be used on the profile
/// (own and public) while the live card keeps changing underneath,
/// and "Use current card" switches back. There is deliberately no
/// delete: a Vault card is a kept pull, not a draft.
///
/// Pops with the latest displayed [TradingCard] when the selection
/// changed, so Profile can update without showing a stale card;
/// pops with null when nothing about the display changed.
///
/// The list uses static card faces, built lazily: dozens of
/// interactive cards would mean dozens of auto-spin timers. Tapping
/// a preview opens the full interactive card.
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
    setState(() => _busy = 'save');
    try {
      final result = await widget.api.saveCurrentCardToVault();
      if (!mounted) return;
      // Show the saved entry even if the follow-up refresh hiccups;
      // a successful refresh then replaces this with server truth.
      final data = _data;
      if (data != null && !data.entries.any((e) => e.id == result.entry.id)) {
        setState(() {
          _data = CardVaultData(
            entries: [result.entry, ...data.entries],
            displayedVaultId: data.displayedVaultId,
            currentCard: data.currentCard,
          );
        });
      }
      showSnack(
        context,
        result.created
            ? 'Current card saved to your Vault.'
            : 'Your current card is already in your Vault.',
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
                CardVaultEntry(
                  id: entry.id,
                  source: entry.source,
                  packTier: entry.packTier,
                  savedAt: entry.savedAt,
                  isDisplayed: entry.id == result.displayedVaultId,
                  card: entry.card,
                ),
            ],
            displayedVaultId: result.displayedVaultId,
            currentCard: data.currentCard,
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

    // Header/current, Vault heading, then one lazy row per entry
    // (or the empty state). Entries stay in the API's order.
    final entryRows = data.entries.isEmpty ? 1 : data.entries.length;
    return Column(
      children: [
        if (_busy != null) const LinearProgressIndicator(),
        Expanded(
          child: RefreshIndicator(
            onRefresh: _load,
            child: ListView.builder(
              physics: const AlwaysScrollableScrollPhysics(),
              padding: const EdgeInsets.all(16),
              itemCount: 2 + entryRows,
              itemBuilder: (context, index) {
                if (index == 0) return _buildCurrent(data);
                if (index == 1) {
                  return const Padding(
                    padding: EdgeInsets.only(top: 24, bottom: 8),
                    child: Text(
                      'In your Vault',
                      style: TextStyle(
                        fontSize: 16,
                        fontWeight: FontWeight.bold,
                      ),
                    ),
                  );
                }
                if (data.entries.isEmpty) return _buildEmpty();
                return Padding(
                  padding: const EdgeInsets.only(bottom: 12),
                  child: _buildEntry(data, data.entries[index - 2]),
                );
              },
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildCurrent(CardVaultData data) {
    final card = data.currentCard;
    final currentDisplayed = data.displayedVaultId == null;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Text(
          'Foil cards are saved here automatically. Save a non-foil '
          'card yourself, then use any Vault card on your profile — '
          'your live card keeps changing underneath it.',
          style: TextStyle(color: Colors.grey),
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
                      if (currentDisplayed)
                        'Currently displayed on your profile'
                      else
                        'Live card — a Vault card is displayed instead',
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
                      const SizedBox(height: 4),
                      Text(
                        currentDisplayed
                            ? 'This live card is on your profile.'
                            : 'Your live card. A Vault card is on your '
                                  'profile instead.',
                        style: const TextStyle(color: Colors.grey),
                      ),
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
                        onPressed: _busy != null ? null : _saveCurrent,
                        icon: const Icon(Icons.lock_outline, size: 18),
                        label: const Text('Save current card'),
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
          'Foil pulls will be saved here automatically, or save your '
          'current card above.',
        ),
      ),
    );
  }

  Widget _buildEntry(CardVaultData data, CardVaultEntry entry) {
    final card = entry.card;
    final displayed = entry.isDisplayed || entry.id == data.displayedVaultId;
    final provenance = cardVaultProvenance(
      source: entry.source ?? card.vaultSource,
      packTier: entry.packTier ?? card.vaultPackTier,
      savedAt: entry.savedAt ?? card.vaultSavedAt,
    );
    return Card(
      margin: EdgeInsets.zero,
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            _preview(
              key: Key('vault-preview-${entry.id}'),
              card: card,
              label: 'View Vault card',
              onTap: () => _openDetail(
                title: 'Vault card',
                card: card,
                lines: [
                  _rarityLine(card),
                  provenance,
                  if (displayed) 'Currently displayed on your profile',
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
                  const SizedBox(height: 4),
                  Text(provenance, style: const TextStyle(color: Colors.grey)),
                  if (card.serial.isNotEmpty) ...[
                    const SizedBox(height: 4),
                    Text(
                      '${card.seasonLabel} · ${card.serial}',
                      style: const TextStyle(color: Colors.grey),
                    ),
                  ],
                  const SizedBox(height: 12),
                  FilledButton.icon(
                    key: Key('vault-use-${entry.id}'),
                    onPressed: _busy != null || displayed
                        ? null
                        : () => _display(entry.id),
                    icon: Icon(
                      displayed ? Icons.check : Icons.person_outline,
                      size: 18,
                    ),
                    label: Text(
                      displayed ? 'Currently displayed' : 'Use on profile',
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  /// Static front at list size. The face is laid out at its design
  /// size and scaled down, because the card's own type scale stops
  /// well before list-preview width.
  Widget _preview({
    required Key key,
    required TradingCard card,
    required String label,
    required VoidCallback onTap,
  }) {
    return Semantics(
      button: true,
      label: label,
      child: InkWell(
        key: key,
        onTap: onTap,
        borderRadius: BorderRadius.circular(12),
        child: SizedBox(
          width: 128,
          height: 192,
          child: FittedBox(
            fit: BoxFit.contain,
            child: StaticCardFace(
              card: card,
              front: true,
              width: 320,
              height: 480,
              portraitFetcher: widget.api.fetchCardPortrait,
            ),
          ),
        ),
      ),
    );
  }
}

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
