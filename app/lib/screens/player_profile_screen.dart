import 'dart:async';

import 'package:flutter/material.dart';

import '../models/models.dart';
import '../services/api_client.dart';
import '../widgets/trading_card.dart';
import 'pack_open_screen.dart';

/// Another player's public profile: their trading card, read-only
/// (Cayden, 2026-12-09). Reached by long-pressing a player name
/// anywhere in the app. The front is always visible; the back shows
/// the stats unless the player hid them, in which case the card
/// itself says the stats are hidden.
class PlayerProfileScreen extends StatefulWidget {
  final ApiClient api;
  final String discordId;
  final String displayName;

  const PlayerProfileScreen({
    super.key,
    required this.api,
    required this.discordId,
    required this.displayName,
  });

  @override
  State<PlayerProfileScreen> createState() => _PlayerProfileScreenState();
}

class _PlayerProfileScreenState extends State<PlayerProfileScreen> {
  TradingCard? _card;
  PlayerMe? _me;
  bool _loading = true;
  bool _error = false;
  bool _actionBusy = false;

  /// Poll timer while the player's portrait is generating:
  /// re-fetches the card every few seconds so the finished portrait
  /// appears without a manual refresh (Cayden, 2026-12-10 — auto
  /// queue and run). Only runs while portrait_status is 'pending'.
  Timer? _portraitPoll;

  /// Crew viewing someone else's card (never their own -- the own
  /// profile screen is where a player manages their portrait).
  bool get _isCrewViewingOther =>
      _me != null &&
      _me!.isCrew &&
      _me!.discordId != widget.discordId;

  /// Cayden only (Cayden, 2026-12-10): a minted card is LOCKED, so
  /// the full stats + rarity regeneration belongs to him alone —
  /// crew included, nobody else sees it. First regen each season
  /// free, additional ones charged, no cap (2026-12-10 13:15 MST).
  bool get _isCayden =>
      _me != null && _me!.discordId == PlayerMe.caydenDiscordId;

  /// The viewer looking at their OWN card through this screen
  /// (long-pressed their own name): the re-pull lives here as well
  /// as on Profile — it is the player's own card, so the same
  /// rules apply (1 free re-roll per tournament, no stacking).
  bool get _isOwnCard =>
      _me != null && _me!.discordId == widget.discordId;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _stopPortraitPoll();
    super.dispose();
  }

  /// Start polling the card while its portrait is 'pending', so a
  /// background generation shows up on its own (Cayden, 2026-12-10
  /// — no manual refresh). Silent: never shows a spinner, never
  /// touches the card state on a failed tick. Stops the moment the
  /// status leaves 'pending' (ready / failed / none).
  void _maybeStartPortraitPoll() {
    if (_card?.portraitPending != true || _portraitPoll != null) return;
    _portraitPoll = Timer.periodic(const Duration(seconds: 5), (_) async {
      if (!mounted) return;
      try {
        final card = await widget.api.getPlayerCard(widget.discordId);
        if (!mounted) return;
        if (card == null) {
          _stopPortraitPoll();
          return;
        }
        setState(() => _card = card);
        if (!card.portraitPending) _stopPortraitPoll();
      } catch (_) {
        // Transient — keep polling; the next tick retries.
      }
    });
  }

  void _stopPortraitPoll() {
    _portraitPoll?.cancel();
    _portraitPoll = null;
  }

  Future<void> _load() async {
    _stopPortraitPoll();
    setState(() {
      _loading = true;
      _error = false;
    });
    try {
      final card = await widget.api.getPlayerCard(widget.discordId);
      PlayerMe? me;
      try {
        me = await widget.api.getMe();
      } catch (_) {
        me = null;
      }
      if (!mounted) return;
      setState(() {
        _card = card;
        _me = me;
        _loading = false;
      });
      _maybeStartPortraitPoll();
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = true;
      });
    }
  }

  Future<void> _regenerate() async {
    setState(() => _actionBusy = true);
    try {
      await widget.api.regeneratePortrait(widget.discordId);
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
            content: Text('Regenerating portrait — it will appear '
                'on the card when ready.')),
      );
      await _load();
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
            content: Text(e is ApiException
                ? friendlyApiMessage(e)
                : 'Could not regenerate the portrait — try again.')),
      );
    } finally {
      if (mounted) setState(() => _actionBusy = false);
    }
  }

  /// Crew refresh (Cayden, 2026-12-10): re-pull the member's Golf+
  /// stats, recompute rarity, and start a pending portrait
  /// generation — exactly what the member's own Refresh card does.
  Future<void> _refreshCard() async {
    setState(() => _actionBusy = true);
    try {
      await widget.api.refreshTradingCard(widget.discordId);
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Card refreshed.')),
      );
      await _load();
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
            content: Text(e is ApiException
                ? friendlyApiMessage(e)
                : 'Could not refresh the card — try again.')),
      );
    } finally {
      if (mounted) setState(() => _actionBusy = false);
    }
  }

  /// Cayden-only full card regeneration (Cayden, 2026-12-10): a
  /// deliberate re-roll — re-pulls the member's Golf+ stats and
  /// recomputes rarity, same serial. The first regeneration each
  /// season is free; additional ones cost the server-driven price,
  /// no cap (2026-12-10 13:15 MST). The portrait is untouched.
  /// Confirmation first: this rewrites the card.
  Future<void> _regenerateCard() async {
    final cost = _card?.regenCostCredits ?? 0;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Regenerate this card?'),
        content: Text(
            'This re-pulls the player\'s Golf+ stats and recomputes '
            'rarity, replacing what the card shows now. The first '
            'regeneration each season is free; additional '
            'regenerations cost ${cost == 0 ? '0 credits for now' : '$cost credits each'}. '
            'The portrait is not touched.'),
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
    if (confirmed != true) return;
    setState(() => _actionBusy = true);
    try {
      await widget.api.regenerateTradingCard(widget.discordId);
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Card regenerated.')),
      );
      await _load();
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
            content: Text(e is ApiException
                ? friendlyApiMessage(e)
                : 'Could not regenerate the card — try again.')),
      );
    } finally {
      if (mounted) setState(() => _actionBusy = false);
    }
  }

  /// Player card re-pull (Cayden, 2026-12-10 10:19 MST) — only
  /// when viewing your OWN card through this screen: fresh Golf+
  /// stats, rarity recompute, foil re-roll, same serial, old
  /// version saved to history first. 1 free re-roll per tournament
  /// you are registered in, no stacking (2026-12-10 10:39 MST);
  /// extra re-pulls cost the server-driven price (0 for now). A
  /// foil pull gets a 1-in-5 shot at a bonus portrait regeneration
  /// at a championship venue. Confirmation first: this rewrites
  /// the card.
  Future<void> _repullCard() async {
    final card = _card;
    if (card == null) return;
    final freeCount = card.freeRepullsAvailable;
    final cost = card.repullCostCredits;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Re-pull your card?'),
        content: Text(
            'This re-pulls your Golf+ stats, recomputes rarity and '
            're-rolls the foil, replacing what the card shows now. '
            'Your old card is saved to history. '
            '${freeCount > 0 ? 'This re-pull is free — you have $freeCount free re-roll${freeCount == 1 ? '' : 's'} left (1 per tournament you\'re in).' : 'This re-pull costs ${cost == 0 ? '0 credits for now' : '$cost credits'}.'} '
            'You\'ll open a pack to reveal the new card. '
            'If it lands a foil, there\'s a 1-in-5 chance your '
            'portrait regenerates at a championship venue.'),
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
    if (confirmed != true) return;
    setState(() => _actionBusy = true);
    try {
      // Pack tiers (Cayden, 2026-12-10 23:01 + 23:04 MST): a free
      // re-pull is always the free Bunker pack (no picker); a paid
      // re-pull offers the priced tiers too — until Cayden sets
      // prices, only Bunker is openable and the picker never
      // appears. A failed tier fetch falls back to Bunker only.
      final isFree = freeCount > 0;
      List<PackTier> available = const [PackTier.bunker];
      if (!isFree) {
        try {
          final tiers = await widget.api.getPackTiers();
          final openable = tiers.where((t) => t.isOpenable).toList();
          if (openable.isNotEmpty) available = openable;
        } catch (_) {
          available = const [PackTier.bunker];
        }
      }
      if (!mounted) return;
      // A re-pull gets the pack opening too (Cayden, 2026-12-10
      // 18:29 MST) — forced, because a re-pull keeps the same
      // serial and the once-per-serial flag would otherwise
      // suppress it. The roll happens when the slice completes,
      // inside the pack flow — backing out before the slice
      // consumes nothing.
      CardRepullResult? repullResult;
      final revealed = await showCardPackOpening(context,
          card: card,
          portraitFetcher: widget.api.fetchCardPortrait,
          packTier: PackTier.bunker,
          availableTiers: available,
          baseCost: cost,
          rollCard: (tierId) async {
            repullResult =
                await widget.api.repullMyTradingCard(packTier: tierId);
            return repullResult!.card;
          },
          force: true);
      if (!mounted) return;
      if (revealed != null) {
        setState(() => _card = revealed);
      } else if (repullResult != null) {
        // Backed out after the roll: the card changed server-side,
        // so reload it plainly (no pack — the ceremony already
        // happened).
        await _load();
        if (!mounted) return;
      } else {
        return;
      }
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
            content: Text(repullResult?.portraitBonus == true
                ? 'Card re-pulled. Bonus portrait generating — it will '
                    'appear on the card when ready.'
                : 'Card re-pulled.')),
      );
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
            content: Text(e is ApiException
                ? friendlyApiMessage(e)
                : 'Could not re-pull the card — try again.')),
      );
    } finally {
      if (mounted) setState(() => _actionBusy = false);
    }
  }

  Future<void> _voidPortrait() async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Void this portrait?'),
        content: const Text(
            'The generated portrait is deleted and its generation '
            'is voided from history, so it costs the player '
            'nothing — a bad result is a failure, not a portrait '
            'change. The card falls back to the stash avatar until '
            'it is regenerated.'),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(context).pop(true),
            child: const Text('Void portrait'),
          ),
        ],
      ),
    );
    if (confirmed != true) return;
    setState(() => _actionBusy = true);
    try {
      await widget.api.voidPortrait(widget.discordId);
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
            content: Text('Portrait voided — regenerate it from the '
                'queue or here when ready.')),
      );
      await _load();
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
            content: Text(e is ApiException
                ? friendlyApiMessage(e)
                : 'Could not void the portrait — try again.')),
      );
    } finally {
      if (mounted) setState(() => _actionBusy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text(widget.displayName)),
      body: RefreshIndicator(
        onRefresh: _load,
        child: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            if (_loading)
              const SizedBox(
                height: 200,
                child: Center(child: CircularProgressIndicator()),
              )
            else if (_error)
              Card(
                margin: EdgeInsets.zero,
                child: ListTile(
                  leading: const Icon(Icons.style_outlined),
                  title: const Text('Card unavailable'),
                  subtitle: const Text(
                      'This card couldn\'t load right now.'),
                  trailing: TextButton(
                    onPressed: _load,
                    child: const Text('Retry'),
                  ),
                ),
              )
            else if (_card == null)
              Card(
                margin: EdgeInsets.zero,
                child: ListTile(
                  leading: const Icon(Icons.style_outlined),
                  title: const Text('No trading card yet'),
                  subtitle: Text(
                      '${widget.displayName} doesn\'t have a trading '
                      'card yet.'),
                ),
              )
            else ...[
              Row(
                children: [
                  const Text('Trading card',
                      style: TextStyle(
                          fontSize: 16, fontWeight: FontWeight.bold)),
                  const Spacer(),
                  if (_isCrewViewingOther)
                    IconButton(
                      icon: _actionBusy
                          ? const SizedBox(
                              width: 18,
                              height: 18,
                              child: CircularProgressIndicator(
                                  strokeWidth: 2))
                          : const Icon(Icons.refresh),
                      tooltip: 'Refresh card',
                      onPressed: _actionBusy ? null : _refreshCard,
                    ),
                ],
              ),
              const SizedBox(height: 8),
              TradingCardWidget(
                card: _card!,
                statsHidden: _card!.statsHidden,
                portraitFetcher: widget.api.fetchCardPortrait,
              ),
              if (_isCrewViewingOther) ...[
                const SizedBox(height: 16),
                const Text('Crew portrait actions',
                    style: TextStyle(
                        fontSize: 16, fontWeight: FontWeight.bold)),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    OutlinedButton.icon(
                      onPressed: _actionBusy ? null : _regenerate,
                      icon: const Icon(Icons.refresh, size: 18),
                      label: const Text('Regenerate portrait'),
                    ),
                    if (_card!.portraitStatus == 'ready')
                      OutlinedButton.icon(
                        onPressed: _actionBusy ? null : _voidPortrait,
                        icon:
                            const Icon(Icons.delete_outline, size: 18),
                        label: const Text('Void portrait (bad result)'),
                      ),
                  ],
                ),
              ],
              if (_isOwnCard) ...[
                const SizedBox(height: 16),
                const Text('Card re-pull',
                    style: TextStyle(
                        fontSize: 16, fontWeight: FontWeight.bold)),
                const SizedBox(height: 8),
                Text(
                    _card!.freeRepullsAvailable > 0
                        ? 'You have ${_card!.freeRepullsAvailable} free '
                            'card re-roll${_card!.freeRepullsAvailable == 1 ? '' : 's'} '
                            'left — 1 per tournament you\'re in.'
                        : 'Re-pull your card for ${_card!.repullCostCredits == 0 ? '0 credits for now' : '${_card!.repullCostCredits} credits'}.',
                    style: const TextStyle(color: Colors.grey)),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    OutlinedButton.icon(
                      onPressed: _actionBusy ? null : _repullCard,
                      icon: const Icon(Icons.casino, size: 18),
                      label: const Text('Re-pull my card'),
                    ),
                  ],
                ),
              ],
              if (_isCayden) ...[
                const SizedBox(height: 16),
                const Text('Card regeneration',
                    style: TextStyle(
                        fontSize: 16, fontWeight: FontWeight.bold)),
                const SizedBox(height: 8),
                const Text(
                    'First regeneration each season is free — rewrites '
                    'this card\'s stats and rarity from Golf+. The '
                    'portrait is not touched.',
                    style: TextStyle(color: Colors.grey)),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    OutlinedButton.icon(
                      onPressed: _actionBusy ? null : _regenerateCard,
                      icon: const Icon(Icons.autorenew, size: 18),
                      label: const Text('Regenerate card'),
                    ),
                  ],
                ),
              ],
            ],
          ],
        ),
      ),
    );
  }
}
