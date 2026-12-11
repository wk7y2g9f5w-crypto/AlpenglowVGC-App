import 'package:flutter/material.dart';

import '../models/models.dart';
import '../services/pack_opening_tracker.dart';
import '../widgets/pack_opening.dart';
import '../widgets/trading_card.dart';

/// True while a pack opening route is on top, so two triggers (e.g.
/// a mint and a card load racing) never stack two packs.
bool _packOpeningShowing = false;

/// Shows the interactive pack opening for [card] (Cayden, 2026-12-10
/// 18:20 MST): pick one of 5 packs, slice the top seal open, the
/// card slides out with a glow in its foil tier's colour.
///
/// The pack plays ONCE per card serial ([PackOpeningTracker]) unless
/// [force] is true — a re-pull keeps the same serial, so the re-pull
/// path always forces it. The reveal is marked seen the moment the
/// opening animation finishes (or the user taps Skip), so backing
/// out with the system back button before the reveal simply shows
/// the pack again next visit — the card itself is never blocked.
///
/// No-ops when a pack is already showing, when this serial was
/// already opened (and [force] is false), or when the context is
/// gone by the time the tracker loads.
Future<void> showCardPackOpening(
  BuildContext context, {
  required TradingCard card,
  required PortraitFetcher? portraitFetcher,
  bool force = false,
}) async {
  if (_packOpeningShowing) return;
  final tracker = await PackOpeningTracker.load();
  if (!force && tracker.hasOpened(card.serial)) return;
  if (!context.mounted) return;
  _packOpeningShowing = true;
  try {
    await Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => PackOpenScreen(
          card: card,
          portraitFetcher: portraitFetcher,
          onOpened: () => tracker.markOpened(card.serial),
        ),
      ),
    );
  } finally {
    _packOpeningShowing = false;
  }
}

/// Full-screen route for the pack opening. [onOpened] is called the
/// moment the reveal completes (or the user taps Skip) — the caller
/// marks the serial seen there, so a system-back before the reveal
/// leaves the pack to play again next visit.
class PackOpenScreen extends StatefulWidget {
  final TradingCard card;
  final PortraitFetcher? portraitFetcher;

  /// Called once when the pack has been opened (reveal finished) or
  /// the user skips the ceremony.
  final VoidCallback onOpened;

  const PackOpenScreen({
    super.key,
    required this.card,
    this.portraitFetcher,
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

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Your card pack'),
      ),
      body: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 24),
        child: PackOpening(
          card: widget.card,
          portraitFetcher: widget.portraitFetcher,
          onRevealComplete: _notifyOpened,
          onDone: () {
            _notifyOpened();
            Navigator.of(context).pop();
          },
        ),
      ),
    );
  }
}
