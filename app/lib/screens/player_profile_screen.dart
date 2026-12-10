import 'package:flutter/material.dart';

import '../models/models.dart';
import '../services/api_client.dart';
import '../widgets/trading_card.dart';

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

  /// Crew viewing someone else's card (never their own -- the own
  /// profile screen is where a player manages their portrait).
  bool get _isCrewViewingOther =>
      _me != null &&
      _me!.isCrew &&
      _me!.discordId != widget.discordId;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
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
              const Text('Trading card',
                  style:
                      TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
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
            ],
          ],
        ),
      ),
    );
  }
}
