import 'package:flutter/material.dart';

import '../models/models.dart';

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
              'season\'s mint snapshot. Your old card goes to '
              'history — there is no switching back to it.',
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
          'goes to history — there is no switching back to it. The '
          'first regeneration each season is '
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

/// The whole own-card re-pull confirmation, shared by Profile and
/// the player's own player-profile view so neither surface can
/// skip a step (Cayden, 2026-12-11: "I want to make it a 2 step
/// to re roll a foiled card. I don't want people accidentally re
/// rolling a foiled card").
///
/// Step one is the normal re-pull dialog. When the current card
/// is foiled, a separate explicit warning follows it — before
/// any pack screen, tier fetch or roll, so cancelling or backing
/// out of either step consumes and charges nothing. A non-foil
/// card stays one step. Cayden-only regeneration is a different
/// dialog and is unchanged.
Future<bool> confirmRepullCard(
  BuildContext context, {
  required TradingCard card,
  required int freeCount,
  required int cost,
  bool canChooseAllPacks = false,
}) async {
  final confirmed = await showRepullCardDialog(
    context,
    freeCount: freeCount,
    cost: cost,
    canChooseAllPacks: canChooseAllPacks,
  );
  if (confirmed != true) return false;
  if (card.foilTier <= 0) return true;
  if (!context.mounted) return false;
  final warned = await showFoilRerollWarning(context, card: card);
  return warned == true;
}

/// Step two for a foiled card: names exactly what is being given
/// up — foil tier, displayed rarity, artwork and scene when the
/// card carries them — and that the new pull may come back lower
/// or with no foil at all. Only the exact "Yes, re-roll my foil"
/// button goes through; Cancel and tapping outside both stop.
Future<bool?> showFoilRerollWarning(
  BuildContext context, {
  required TradingCard card,
}) {
  final rarity = card.rarity.isEmpty
      ? card.rarity
      : '${card.rarity[0].toUpperCase()}${card.rarity.substring(1)}';
  final artwork = cardArtworkLabel(card.artworkKind, card.artworkScene);
  return showDialog<bool>(
    context: context,
    builder: (context) => AlertDialog(
      key: const Key('foil-reroll-warning'),
      title: Text('Re-roll your Tier ${card.foilTier} foil?'),
      content: Text(
          'Your current card is a Tier ${card.foilTier} foil, '
          '$rarity${artwork == null ? '' : ' — $artwork'}. '
          'Re-rolling replaces it: the new pull may come back '
          'with a lower foil tier or no foil at all, and your '
          'displayed rarity can drop with it. There is no '
          'switching back to this card.\n\n'
          'Cancelling now uses and charges nothing.'),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(false),
          child: const Text('Cancel'),
        ),
        FilledButton(
          onPressed: () => Navigator.of(context).pop(true),
          child: const Text('Yes, re-roll my foil'),
        ),
      ],
    ),
  );
}
