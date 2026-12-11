import 'package:flutter/material.dart';

/// Confirmation for a player re-pulling their own trading card.
///
/// Shared by Profile and the player's own public-profile view so the
/// rules cannot drift between the two entry points. The copy reflects
/// the rarity/foil blend (Cayden, 2026-12-10 23:49 MST): results set
/// the base rarity, the foil tier lifts the displayed rarity by that
/// many rungs, and Mythic is the cap.
Future<bool?> showRepullCardDialog(
  BuildContext context, {
  required int freeCount,
  required int cost,
  bool canChooseAllPacks = false,
}) {
  final String packText;
  if (canChooseAllPacks && freeCount > 0) {
    packText =
        'This re-pull is free — you have $freeCount free '
        're-roll${freeCount == 1 ? '' : 's'} left '
        '(1 per tournament you\'re in). You can choose any of the '
        'five packs, and the pack you pick uses its actual foil odds.';
  } else if (canChooseAllPacks && cost == 0) {
    packText =
        'This re-pull costs 0 credits for now. You can choose any '
        'of the five packs, and the pack you pick uses its actual '
        'foil odds.';
  } else if (canChooseAllPacks) {
    packText =
        'This re-pull starts at $cost credits. You can choose any '
        'of the five packs, and the pack you pick uses its actual '
        'foil odds; higher tiers may cost more.';
  } else if (freeCount > 0) {
    packText =
        'This re-pull is free — you have $freeCount free '
        're-roll${freeCount == 1 ? '' : 's'} left '
        '(1 per tournament you\'re in). You\'ll open a Bunker pack '
        'at regular foil odds.';
  } else if (cost == 0) {
    packText =
        'This re-pull costs 0 credits for now. You\'ll open a '
        'Bunker pack at regular foil odds.';
  } else {
    packText =
        'This re-pull starts at $cost credits. You\'ll open a '
        'pack to reveal the new card; if higher pack tiers are '
        'available, they improve your foil odds and may cost more.';
  }

  return showDialog<bool>(
    context: context,
    builder: (context) => AlertDialog(
      title: const Text('Re-pull your card?'),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              'This pulls fresh Golf+ stats, recalculates your base '
              'rarity from your Alpenglow results, and re-rolls your '
              'foil, replacing what the card shows now. Your old card '
              'is saved to history.',
            ),
            const SizedBox(height: 12),
            const Text(
              'Your displayed rarity is your base rarity plus your '
              'foil tier, up to Mythic. No foil leaves your base '
              'rarity unchanged.',
            ),
            const SizedBox(height: 12),
            const Text('Tier 1 · Glossy shine'),
            const Text('Tier 2 · Glossy shine with a white golf-ball border'),
            const Text('Tier 3 · Full-art rainbow foil'),
            const Text('Tier 4 · Full-art textured gold dimpled border '
                'with purple-and-gold foil'),
            const SizedBox(height: 12),
            Text(packText),
            const SizedBox(height: 12),
            const Text(
              'Nothing is used or charged before you slice the pack '
              'open. If you land a foil, there\'s a 1-in-5 chance '
              'your portrait regenerates as a full-body shot at a '
              'championship venue.',
            ),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(false),
          child: const Text('Cancel'),
        ),
        FilledButton(
          onPressed: () => Navigator.of(context).pop(true),
          child: const Text('Re-pull card'),
        ),
      ],
    ),
  );
}
