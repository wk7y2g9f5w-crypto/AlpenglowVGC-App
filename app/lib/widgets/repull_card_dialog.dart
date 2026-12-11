import 'package:flutter/material.dart';

/// Confirmation for a player re-pulling their own trading card.
///
/// Shared by Profile and the player's own public-profile view so the
/// rules cannot drift between the two entry points. Results set the
/// base rarity, foil lifts the displayed rarity up to Mythic, and
/// the pull assigns artwork; complete season stats stay locked to
/// the mint snapshot.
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
              'This recalculates your base rarity from your Alpenglow '
              'results, re-rolls your foil, and assigns the pull '
              'artwork. Your complete stats stay locked to this '
              'season\'s mint snapshot. Your old card is saved to '
              'history.',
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
              'open. A foil re-pull has a 1-in-5 chance of '
              'championship artwork. Otherwise Tier 3 and Tier 4 get '
              'an assigned full-art scene, and the other pulls use '
              'normal artwork.',
            ),
            const SizedBox(height: 12),
            const Text(
              'There are 118 combinations to collect this season. '
              'The first copy of a combination is saved to your Vault '
              'automatically. Repeats are not added automatically, '
              'but you can save unlimited extras yourself, including '
              'the same combination.',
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

/// Confirmation for Cayden's own-card and player-profile regeneration
/// entry points, shared so the season stats lock cannot drift.
Future<bool?> showRegenerateCardDialog(
  BuildContext context, {
  required bool ownCard,
  required int cost,
}) {
  final who = ownCard ? 'your' : 'the player\'s';
  return showDialog<bool>(
    context: context,
    builder: (context) => AlertDialog(
      title: Text(ownCard ? 'Regenerate your card?' : 'Regenerate this card?'),
      content: Text(
          'This Cayden-only regeneration recalculates $who base '
          'rarity from ${ownCard ? 'your' : 'their'} Alpenglow results '
          'and re-rolls the foil and pull artwork only. '
          '${ownCard ? 'Your' : 'Their'} complete stats stay locked to '
          'this season\'s mint snapshot. The displayed rarity is the '
          'base rarity plus the foil tier, up to Mythic. The old card '
          'is saved to history. The first regeneration each season is '
          'free; additional regenerations cost '
          '${cost == 0 ? '0 credits for now' : '$cost credits each'}.'),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(false),
          child: const Text('Cancel'),
        ),
        FilledButton(
          onPressed: () => Navigator.of(context).pop(true),
          child: const Text('Regenerate card'),
        ),
      ],
    ),
  );
}
