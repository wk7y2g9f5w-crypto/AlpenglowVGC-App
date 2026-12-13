import 'package:flutter/material.dart';

import '../models/models.dart';
import 'common.dart';
import 'course_art.dart';

/// Difficulty colors for the LIVE card's round setup (Cayden
/// 2026-12-13): hard black, middle white, easy red, green speed
/// green. Red and green are the bright shades so they read over the
/// dark cover-photo gradient.
const liveSettingHardColor = Colors.black;
const liveSettingMiddleColor = Colors.white;
const liveSettingEasyColor = Color(0xFFFF5252);
const liveSettingGreensColor = Color(0xFF00E676);

/// One tournament on Home: course art, name, course and dates, with
/// the date-driven position (NOT OPEN / OPEN / LIVE / PAST) overlaid
/// at the top right (Cayden 2026-12-12).
///
/// A NOT OPEN card is dimmed, carries no chevron, and tapping it does
/// nothing for non-admins — it unlocks the day before the tournament
/// starts. Admins can always open it.
///
/// A LIVE card is about twice as tall and carries the current
/// round's setup under the dates (Cayden 2026-12-13), each setting
/// bold and colored by difficulty, so it is obvious which event is
/// being played and how to set the round up. No strip behind the
/// settings — black gets a white halo instead, because dark grey
/// would disappear even worse on a dark cover.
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

  /// Height of the big LIVE cover: about twice a normal card.
  static const double liveHeight = 260;

  static TextStyle _settingStyle(Color color) => TextStyle(
        color: color,
        fontSize: 14,
        fontWeight: FontWeight.w800,
        shadows: color == liveSettingHardColor
            ? const [
                // White halo: true black stays black, but reads on
                // dark trees and the dark bottom of the gradient.
                Shadow(color: Colors.white, blurRadius: 2),
                Shadow(color: Colors.white, blurRadius: 4),
                Shadow(color: Colors.white, blurRadius: 7),
                Shadow(color: Colors.white70, blurRadius: 12),
              ]
            : const [
                Shadow(
                    color: Colors.black, blurRadius: 4, offset: Offset(0, 1)),
                Shadow(color: Colors.black54, blurRadius: 8),
              ],
      );

  /// The current round's setup line, e.g.
  /// "Round 2 · Back tees · Black pins · Low wind · Pro greens".
  /// Settings are the round's stored ones; green speed is
  /// tournament-wide, Pro unless the tournament says Very Fast.
  Widget _liveSettings(Tournament t, TournamentRound? round) {
    final tee = (round?.teePosition ?? t.teePosition ?? '').toLowerCase();
    final pin = (round?.pinPosition ?? t.pinPosition ?? '').toLowerCase();
    final wind = (round?.windStrength ?? t.windStrength ?? '').toLowerCase();
    final greens = (t.greenSpeed ?? 'pro').toLowerCase();

    Color difficulty(String value, String hard, String middle) =>
        value == hard
            ? liveSettingHardColor
            : value == middle
                ? liveSettingMiddleColor
                : liveSettingEasyColor;
    String cap(String s) =>
        s.isEmpty ? s : s[0].toUpperCase() + s.substring(1);

    final parts = <(String, Color)>[
      if (tee.isNotEmpty)
        ('${cap(tee)} tees', difficulty(tee, 'back', 'middle')),
      if (pin.isNotEmpty)
        ('${cap(pin)} pins', difficulty(pin, 'black', 'white')),
      if (wind.isNotEmpty)
        ('${cap(wind)} wind', difficulty(wind, 'severe', 'moderate')),
      (
        greens == 'veryfast' ? 'Very Fast greens' : 'Pro greens',
        liveSettingGreensColor
      ),
    ];
    final spans = <TextSpan>[
      TextSpan(
        text: 'Round ${round?.roundNumber ?? 1}',
        style: _settingStyle(Colors.white),
      ),
    ];
    for (final (label, color) in parts) {
      spans.add(const TextSpan(
        text: ' · ',
        style: TextStyle(
          color: Colors.white70,
          fontSize: 14,
          fontWeight: FontWeight.w800,
          shadows: [Shadow(color: Colors.black, blurRadius: 4)],
        ),
      ));
      spans.add(TextSpan(text: label, style: _settingStyle(color)));
    }
    return Text.rich(TextSpan(children: spans));
  }

  @override
  Widget build(BuildContext context) {
    final t = tournament;
    final today = todayKey ?? pacificTodayKey();
    final position = t.positionOn(today);
    final canOpen = isAdmin || position != TournamentPosition.notOpen;
    final isLive = position == TournamentPosition.live;
    final round = isLive ? t.currentRoundOn(today) : null;
    // Rounds may play different courses: the live cover is the
    // course being played right now.
    final course = round?.course ?? t.course;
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
              height: isLive ? liveHeight : null,
              decoration: courseArtDecoration(course),
              child: Container(
                decoration: const BoxDecoration(gradient: courseArtOverlay),
                padding: const EdgeInsets.all(16),
                child: Row(
                  crossAxisAlignment:
                      isLive ? CrossAxisAlignment.end : CrossAxisAlignment.center,
                  children: [
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        mainAxisAlignment: isLive
                            ? MainAxisAlignment.end
                            : MainAxisAlignment.center,
                        children: [
                          // Keep the name clear of the overlaid badge.
                          Padding(
                            padding:
                                EdgeInsets.only(right: isLive ? 0 : 104),
                            child: Text(t.name,
                                style: TextStyle(
                                    fontWeight: FontWeight.bold,
                                    fontSize: isLive ? 20 : 17,
                                    color: Colors.white)),
                          ),
                          const SizedBox(height: 4),
                          Text.rich(
                            TextSpan(
                              style: const TextStyle(
                                  color: Colors.white70, fontSize: 13),
                              children: [
                                TextSpan(text: '${course ?? 'Course TBD'} · '),
                                TextSpan(
                                  text: formatDateRange(
                                      t.startDate, t.endDate),
                                  style: courseArtDateStyle(13),
                                ),
                              ],
                            ),
                          ),
                          if (isLive) ...[
                            const SizedBox(height: 8),
                            _liveSettings(t, round),
                          ],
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
