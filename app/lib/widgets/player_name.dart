import 'package:flutter/material.dart';

import '../services/api_client.dart';
import '../screens/player_profile_screen.dart';
import 'avatar_head.dart';

/// A real player in a row: their avatar head (Cayden, 2026-12-11
/// — the mini cards are gone; tap the head for that player's
/// profile, no overlay) just left of their name, and the name
/// itself opens their full public profile on long-press
/// (2026-12-09). A plain Text when there is no Discord id to
/// open — placeholders, typed partner names, team names — so a
/// name with no player behind it never grows a head.
class PlayerName extends StatelessWidget {
  final ApiClient api;
  final String discordId;
  final String displayName;
  final TextStyle? style;
  final int? maxLines;
  final TextOverflow? overflow;

  /// Avatar head diameter. The default suits list rows; dense
  /// spots (a round breakdown, a scorecard column header) pass a
  /// smaller one.
  final double headSize;

  const PlayerName({
    super.key,
    required this.api,
    required this.discordId,
    required this.displayName,
    this.style,
    this.maxLines,
    this.overflow,
    this.headSize = 32,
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
    final name = GestureDetector(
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
    final head = PlayerAvatarHead(
      api: api,
      discordId: discordId,
      displayName: displayName,
      size: headSize,
    );
    return LayoutBuilder(
      builder: (context, constraints) {
        // Bounded (a list tile, a flexible slot): the name takes what
        // is left and ellipsises. Unbounded (inside another Row): size
        // to the name — a Flexible there would be a layout error.
        if (!constraints.hasBoundedWidth) {
          return Row(
            mainAxisSize: MainAxisSize.min,
            children: [head, const SizedBox(width: 6), name],
          );
        }
        return Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            head,
            const SizedBox(width: 6),
            Flexible(child: name),
          ],
        );
      },
    );
  }
}
