import 'package:flutter/material.dart';

import '../models/models.dart';
import '../services/pack_opening_tracker.dart';
import '../widgets/pack_opening.dart';
import '../widgets/trading_card.dart';

/// True while a pack opening route is on top, so two triggers (e.g.
/// a mint and a card load racing) never stack two packs.
bool _packOpeningShowing = false;

/// The pack opening launched the evening of 2026-12-10 (Cayden,
/// 2026-12-10 20:03 MST — the first pack build shipped then).
/// Cards minted before it show on Profile as today, with no pack:
/// their owners already have their cards. Only cards minted from
/// 2026-12-11 on get the pack on first view. Re-pulls always get a
/// pack — they are new pulls, whatever the card's mint date.
final DateTime _packLaunchCutoff = DateTime.utc(2026, 12, 11);

/// True when this card was minted after the pack opening launched.
/// A missing / unparseable minted date counts as eligible — a new
/// member's pack must never be blocked by a bad timestamp.
bool cardMintedAfterPackLaunch(TradingCard card) {
  final minted = DateTime.tryParse(card.mintedAt ?? '');
  if (minted == null) return true;
  return !minted.isBefore(_packLaunchCutoff);
}

/// Shows the interactive pack opening for [card] (Cayden, 2026-12-10
/// 18:20 + 20:03 MST, pack tiers 2026-12-10 23:01 + 23:04 MST):
/// pick a pack tier (paid re-pulls only — when more than one tier
/// is available), pick one of 5 identical packs of that tier, slice
/// the top seal open, the card slides out card-back first with a
/// glow in its foil tier's colour, then flips to the front.
///
/// [packTier] is the tier to open when there is no picker — new
/// members and free re-pulls always get the free Bunker pack.
/// [availableTiers] lists the tiers the picker offers (paid
/// re-pulls only); one tier means no picker. [rollCard] rolls the
/// card for a re-pull (called with the chosen tier id when the
/// slice completes); null for mint / first-view openings, where the
/// card was already rolled at mint and the reveal is pure ceremony.
///
/// The pack plays ONCE per card serial ([PackOpeningTracker]) unless
/// [force] is true — a re-pull keeps the same serial, so the re-pull
/// path always forces it. Cards minted before the pack feature
/// launched never play it (see [_packLaunchCutoff]). The reveal is
/// marked seen the moment the flip finishes (or the user taps
/// Skip), so backing out with the system back button before the
/// reveal simply shows the pack again next visit — the card itself
/// is never blocked.
///
/// Returns the revealed card when the flip completed, or null when
/// the user skipped / backed out before the reveal (for a re-pull,
/// the roll may still have happened — the caller should reload the
/// card then). No-ops (returning null) when a pack is already
/// showing, when this serial was already opened (and [force] is
/// false), when the card predates the pack feature (and [force] is
/// false), or when the context is gone by the time the tracker
/// loads.
Future<TradingCard?> showCardPackOpening(
  BuildContext context, {
  required TradingCard card,
  required PortraitFetcher? portraitFetcher,
  PackTier packTier = PackTier.bunker,
  List<PackTier> availableTiers = const [],
  int baseCost = 0,
  bool freeOpening = false,
  Future<TradingCard> Function(String tierId)? rollCard,
  bool force = false,
}) async {
  if (_packOpeningShowing) return null;
  final tracker = await PackOpeningTracker.load();
  if (!force && tracker.hasOpened(card.serial)) return null;
  if (!force && !cardMintedAfterPackLaunch(card)) return null;
  if (!context.mounted) return null;
  _packOpeningShowing = true;
  TradingCard? revealed;
  try {
    await Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => PackOpenScreen(
          card: card,
          portraitFetcher: portraitFetcher,
          packTier: packTier,
          availableTiers: availableTiers,
          baseCost: baseCost,
          freeOpening: freeOpening,
          rollCard: rollCard,
          onRevealed: (c) => revealed = c,
          onOpened: () => tracker.markOpened(card.serial),
        ),
      ),
    );
  } finally {
    _packOpeningShowing = false;
  }
  return revealed;
}

/// Full-screen route for the pack opening. [onOpened] is called the
/// moment the reveal completes (or the user taps Skip) — the caller
/// marks the serial seen there, so a system-back before the reveal
/// leaves the pack to play again next visit.
class PackOpenScreen extends StatefulWidget {
  final TradingCard card;
  final PortraitFetcher? portraitFetcher;
  final PackTier packTier;
  final List<PackTier> availableTiers;
  final int baseCost;
  final bool freeOpening;
  final Future<TradingCard> Function(String tierId)? rollCard;

  /// Called once when the flip finishes, with the revealed card.
  final ValueChanged<TradingCard>? onRevealed;

  /// Called once when the pack has been opened (reveal finished) or
  /// the user skips the ceremony.
  final VoidCallback onOpened;

  const PackOpenScreen({
    super.key,
    required this.card,
    this.portraitFetcher,
    this.packTier = PackTier.bunker,
    this.availableTiers = const [],
    this.baseCost = 0,
    this.freeOpening = false,
    this.rollCard,
    this.onRevealed,
    required this.onOpened,
  });

  @override
  State<PackOpenScreen> createState() => _PackOpenScreenState();
}

class _PackOpenScreenState extends State<PackOpenScreen> {
  bool _openedNotified = false;

  void _notifyOpened() {
    if (_openedNotified) return;
    _openedNotified = true;
    widget.onOpened();
  }

  void _notifyRevealed(TradingCard card) {
    _notifyOpened();
    widget.onRevealed?.call(card);
  }

  @override
  Widget build(BuildContext context) {
    // Full-screen dark stage: no scroll view, so drags belong to the
    // pack (carousel swipe, seal tear) instead of fighting a scroller.
    return Scaffold(
      backgroundColor: const Color(0xFF090B12),
      appBar: AppBar(
        title: const Text('Your card pack'),
        backgroundColor: const Color(0xFF090B12),
        foregroundColor: Colors.white,
        elevation: 0,
        scrolledUnderElevation: 0,
      ),
      body: SafeArea(
        top: false,
        child: PackOpening(
          card: widget.card,
          portraitFetcher: widget.portraitFetcher,
          packTier: widget.packTier,
          availableTiers: widget.availableTiers,
          baseCost: widget.baseCost,
          freeOpening: widget.freeOpening,
          rollCard: widget.rollCard,
          onRevealComplete: _notifyRevealed,
          onDone: () {
            _notifyOpened();
            Navigator.of(context).pop();
          },
        ),
      ),
    );
  }
}
