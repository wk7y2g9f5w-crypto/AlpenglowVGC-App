import 'package:flutter/material.dart';

import '../models/models.dart';
import 'common.dart';
import 'course_art.dart';

/// One tournament on Home: course art, name, course and dates, with
/// the date-driven position (NOT OPEN / OPEN / LIVE / PAST) overlaid
/// at the top right (Cayden 2026-12-12).
///
/// A NOT OPEN card is dimmed, carries no chevron, and tapping it does
/// nothing for non-admins — it unlocks the day before the tournament
/// starts. Admins can always open it.
class TournamentCard extends StatelessWidget {
  final Tournament tournament;
  final bool isAdmin;
  final VoidCallback onOpen;

  /// Pacific date override (`YYYY-MM-DD`) for tests; null = today.
  final String? todayKey;

  const TournamentCard({
    super.key,
    required this.tournament,
    required this.isAdmin,
    required this.onOpen,
    this.todayKey,
  });

  @override
  Widget build(BuildContext context) {
    final t = tournament;
    final position = t.positionOn(todayKey ?? pacificTodayKey());
    final canOpen = isAdmin || position != TournamentPosition.notOpen;
    return Card(
      margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        // Locked: no handler at all, so a tap does nothing — no
        // navigation, no ripple, no message.
        onTap: canOpen ? onOpen : null,
        child: Stack(
          children: [
            Container(
              decoration: courseArtDecoration(t.course),
              child: Container(
                decoration: const BoxDecoration(gradient: courseArtOverlay),
                padding: const EdgeInsets.all(16),
                child: Row(
                  children: [
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          // Keep the name clear of the overlaid badge.
                          Padding(
                            padding: const EdgeInsets.only(right: 104),
                            child: Text(t.name,
                                style: const TextStyle(
                                    fontWeight: FontWeight.bold,
                                    fontSize: 17,
                                    color: Colors.white)),
                          ),
                          const SizedBox(height: 4),
                          Text.rich(
                            TextSpan(
                              style: const TextStyle(
                                  color: Colors.white70, fontSize: 13),
                              children: [
                                TextSpan(
                                    text: '${t.course ?? 'Course TBD'} · '),
                                TextSpan(
                                  text: formatDateRange(
                                      t.startDate, t.endDate),
                                  style: courseArtDateStyle(13),
                                ),
                              ],
                            ),
                          ),
                          if (t.registered) ...[
                            const SizedBox(height: 8),
                            const Chip(
                              label: Text("YOU'RE IN",
                                  style: TextStyle(
                                      fontSize: 11,
                                      fontWeight: FontWeight.bold,
                                      color: Colors.white)),
                              backgroundColor: Colors.transparent,
                              side: BorderSide(color: Colors.green),
                              visualDensity: VisualDensity.compact,
                              padding: EdgeInsets.zero,
                              avatar: Icon(Icons.check,
                                  size: 14, color: Colors.green),
                            ),
                          ],
                        ],
                      ),
                    ),
                    if (canOpen)
                      const Icon(Icons.chevron_right, color: Colors.white70),
                  ],
                ),
              ),
            ),
            if (position == TournamentPosition.notOpen)
              const Positioned.fill(
                child: ColoredBox(color: Color.fromRGBO(0, 0, 0, 0.32)),
              ),
            Positioned(
              top: 10,
              right: 10,
              child: TournamentPositionBadge(position: position),
            ),
          ],
        ),
      ),
    );
  }
}
