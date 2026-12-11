import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../models/models.dart';

/// "Dec 11, 2026" for a Vault saved-at timestamp, in the viewer's
/// local timezone. Null when there is nothing parseable to show.
String? cardVaultDateLabel(String? raw) {
  final value = (raw ?? '').trim();
  if (value.isEmpty) return null;
  final parsed = DateTime.tryParse(value);
  if (parsed == null) return null;
  return DateFormat('MMM d, yyyy').format(parsed.toLocal());
}

/// One-line Vault provenance: source, pack (when known), saved date.
/// For example "Foil re-pull · Ace pack · Saved Dec 11, 2026".
String cardVaultProvenance({
  String? source,
  String? packTier,
  String? savedAt,
}) {
  final parts = <String>[cardVaultSourceLabel(source)];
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

  const CardVaultIndicator({super.key, required this.card});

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
