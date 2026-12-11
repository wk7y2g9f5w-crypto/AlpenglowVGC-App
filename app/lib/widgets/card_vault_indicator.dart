import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../models/models.dart';

/// What the Vault keeps, said the same way on Profile and in the
/// Vault itself: the first copy of each of 118 season combinations,
/// plus unlimited manual extras.
const cardVaultRetentionExplanation =
    'There are 118 card combinations to collect each season. '
    'The first copy of each is saved to your Vault automatically; '
    'repeats are not added automatically, but you can save '
    'unlimited extras yourself, including the same combination. '
    'Use any Vault card on your profile while your live card '
    'keeps changing underneath it.';
/// "Dec 11, 2026" for a Vault saved-at timestamp, in the viewer's
/// local timezone. Null when there is nothing parseable to show.
String? cardVaultDateLabel(String? raw) {
  final value = (raw ?? '').trim();
  if (value.isEmpty) return null;
  final parsed = DateTime.tryParse(value);
  if (parsed == null) return null;
  return DateFormat('MMM d, yyyy').format(parsed.toLocal());
}

/// One-line Vault provenance: why the card is kept, artwork and
/// exact scene (when known), pack, saved date. For example
/// "Collection · Championship · Augusta National · Ace pack".
/// Retention labels replace the source when sent; older responses
/// keep a neutral source line, never a retired label.
String cardVaultProvenance({
  String? source,
  List<String> retentionReasons = const [],
  bool isManual = false,
  bool ownCard = true,
  String? artworkKind,
  String? artworkScene,
  String? packTier,
  String? savedAt,
}) {
  final labels = cardVaultRetentionLabels(
    retentionReasons,
    isManual: isManual,
    ownCard: ownCard,
  );
  final parts = <String>[
    if (labels.isNotEmpty) ...labels else cardVaultSourceLabel(source),
  ];
  final artwork = cardArtworkLabel(artworkKind, artworkScene);
  if (artwork != null) parts.add(artwork);
  final pack = cardVaultPackLabel(packTier);
  if (pack != null) parts.add(pack);
  final date = cardVaultDateLabel(savedAt);
  if (date != null) parts.add('Saved $date');
  return parts.join(' · ');
}

/// Says plainly that the card on screen is a frozen Vault snapshot,
/// not the live card underneath it. Used on the owner's Profile and
/// on the public player profile; renders nothing for a live card.
class CardVaultIndicator extends StatelessWidget {
  final TradingCard card;

  /// True on the owner's own profile, where a manual save reads
  /// "Saved by you"; other viewers read "Saved manually".
  final bool ownCard;

  const CardVaultIndicator({
    super.key,
    required this.card,
    this.ownCard = false,
  });

  @override
  Widget build(BuildContext context) {
    if (!card.isVaultCard) return const SizedBox.shrink();
    final scheme = Theme.of(context).colorScheme;
    return Container(
      key: const Key('vault-card-displayed'),
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: scheme.secondaryContainer.withValues(alpha: 0.55),
        border: Border.all(color: scheme.outlineVariant),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(
            Icons.lock_outline,
            size: 20,
            color: scheme.onSecondaryContainer,
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  'Vault card displayed',
                  style: TextStyle(fontWeight: FontWeight.bold),
                ),
                const SizedBox(height: 2),
                Text(
                  cardVaultProvenance(
                    source: card.vaultSource,
                    retentionReasons: card.vaultRetentionReasons,
                    isManual: card.vaultIsManual,
                    ownCard: ownCard,
                    artworkKind: card.vaultArtworkKind,
                    artworkScene: card.vaultArtworkScene,
                    packTier: card.vaultPackTier,
                    savedAt: card.vaultSavedAt,
                  ),
                  style: const TextStyle(color: Colors.grey),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
