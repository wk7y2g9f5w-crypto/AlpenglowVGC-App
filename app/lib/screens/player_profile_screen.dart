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
  bool _loading = true;
  bool _error = false;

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
      if (!mounted) return;
      setState(() {
        _card = card;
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
            ],
          ],
        ),
      ),
    );
  }
}
