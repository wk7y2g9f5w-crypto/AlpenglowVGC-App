import 'package:flutter/material.dart';

import '../services/api_client.dart';
import '../screens/player_profile_screen.dart';

/// A player name that opens their public profile (trading card) on
/// long-press (Cayden, 2026-12-09: long-press a name anywhere to see
/// that player's profile). A plain Text when there is no Discord id
/// to open (local accounts, typed partner names, team names).
class PlayerName extends StatelessWidget {
  final ApiClient api;
  final String discordId;
  final String displayName;
  final TextStyle? style;
  final int? maxLines;
  final TextOverflow? overflow;

  const PlayerName({
    super.key,
    required this.api,
    required this.discordId,
    required this.displayName,
    this.style,
    this.maxLines,
    this.overflow,
  });

  @override
  Widget build(BuildContext context) {
    final label = Text(
      displayName,
      style: style,
      maxLines: maxLines,
      overflow: overflow,
    );
    if (discordId.isEmpty) return label;
    return GestureDetector(
      onLongPress: () => Navigator.of(context).push(
        MaterialPageRoute(
          builder: (_) => PlayerProfileScreen(
            api: api,
            discordId: discordId,
            displayName: displayName,
          ),
        ),
      ),
      child: label,
    );
  }
}
