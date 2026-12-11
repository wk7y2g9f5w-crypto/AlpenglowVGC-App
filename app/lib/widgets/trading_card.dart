import 'dart:async';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../models/models.dart';

/// Fetches generated portrait bytes for a card's `avatar_url`
/// (authenticated GET — see ApiClient.fetchCardPortrait). [version]
/// is the cache-buster (the card's `updated_at`). Injected so the
/// widget stays testable without a network and so both card screens
/// (own + public profile) supply the same fetch.
typedef PortraitFetcher = Future<Uint8List?> Function(
  String avatarUrl, {
  String? version,
});

/// GGA trading card, top of the Profile tab.
///
/// Front matches the v4 prototype (header + rarity badge, avatar art,
/// name plate, three stat boxes, win banner, serial footer); back
/// matches back-v1 (strokes-gained breakdown, personal bests, round
/// stats, scoring totals, same footer). Built from the card API data,
/// never a static picture.
///
/// Interaction (same as the 3D prototype): drag left/right spins the
/// card on its Y axis (Matrix4 rotationY, built-in transforms only),
/// tap flips front <-> back, and it slow auto-spins when idle — the
/// toggle below the card turns auto-spin off. Any interaction pauses
/// auto-spin for a few seconds so the user can look at a face.
class TradingCardWidget extends StatefulWidget {
  final TradingCard card;

  /// True when this response had the back-stats omitted — you're
  /// viewing someone else's card and they hid their stats (Cayden,
  /// 2026-12-09). The front is always shown; the back face becomes
  /// a "Stats hidden by this player" message instead of the stats.
  final bool statsHidden;

  /// Fetches the generated portrait bytes for the card's `avatar_url`
  /// (see [PortraitFetcher]). Null when the caller can't fetch — the
  /// card then shows the stash avatar / placeholder for generated
  /// portraits, exactly as before this feature existed.
  final PortraitFetcher? portraitFetcher;

  /// False for the tap-a-mini-card overlay: the card alone, with no
  /// buttons or hint text under it. Drag-to-spin and tap-to-flip
  /// still work exactly as on a profile.
  final bool showControls;

  /// Whether the card slow auto-spins when idle. The overlay starts
  /// still, front facing the viewer, so the first thing seen is the
  /// same front the mini showed.
  final bool autoSpin;

  const TradingCardWidget({
    super.key,
    required this.card,
    this.statsHidden = false,
    this.portraitFetcher,
    this.showControls = true,
    this.autoSpin = true,
  });

  @override
  State<TradingCardWidget> createState() => _TradingCardWidgetState();
}

class _TradingCardWidgetState extends State<TradingCardWidget> {
  /// Current Y rotation in radians. 0 = front facing the viewer.
  double _angle = 0;

  /// While set, the card eases toward this angle (tap-to-flip).
  double? _flipTarget;

  /// Inertia after a drag ends, radians per tick.
  double _velocity = 0;

  bool _dragging = false;
  late bool _autoSpin = widget.autoSpin;

  /// Auto-spin stays paused until this time (set on every interaction).
  DateTime _resumeAutoSpinAt = DateTime.fromMillisecondsSinceEpoch(0);

  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _timer = Timer.periodic(const Duration(milliseconds: 16), (_) {
      if (!mounted) return;
      setState(() {
        if (_dragging) return;
        final target = _flipTarget;
        if (target != null) {
          // Ease toward the flip target; snap when close.
          _angle += (target - _angle) * 0.22;
          if ((_flipTarget! - _angle).abs() < 0.01) {
            _angle = _flipTarget!;
            _flipTarget = null;
          }
          return;
        }
        if (_velocity.abs() > 0.0004) {
          _angle += _velocity;
          _velocity *= 0.93;
          return;
        }
        _velocity = 0;
        if (_autoSpin && DateTime.now().isAfter(_resumeAutoSpinAt)) {
          // Same direction as a rightward drag (see the drag handler).
          _angle -= 0.0045; // ~one full turn in ~23s.
        }
      });
    });
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  void _pauseAutoSpin(Duration forHowLong) {
    _resumeAutoSpinAt = DateTime.now().add(forHowLong);
  }

  void _flip() {
    // Flip the same way a rightward drag turns the card (see below).
    _flipTarget = _angle - math.pi;
    _velocity = 0;
    _pauseAutoSpin(const Duration(seconds: 6));
  }

  bool get _showingFront {
    final a = _angle % (2 * math.pi);
    return a < math.pi / 2 || a > 3 * math.pi / 2;
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        LayoutBuilder(
          builder: (context, constraints) {
            final width = math.min(constraints.maxWidth, 380.0);
            // 2.5" x 3.5" card ratio is 5:7; the prototypes run a touch
            // taller (2:3) so the back's stat rows fit without shrinking.
            final height = width * 1.5;
            // Foil shimmer position (Cayden, 2026-12-10): 0..1
            // across one full spin — the foil layer's
            // gradient rotates with it, so the sheen sweeps the
            // card as it turns.
            final shimmer = (_angle % (2 * math.pi)) / (2 * math.pi);
            return SizedBox(
              width: width,
              height: height,
              child: GestureDetector(
                onTap: _flip,
                onHorizontalDragStart: (_) {
                  _dragging = true;
                  _flipTarget = null;
                  _velocity = 0;
                  _pauseAutoSpin(const Duration(seconds: 4));
                },
                onHorizontalDragUpdate: (details) {
                  // A rightward drag must turn the card to the right.
                  // Flutter's rotationY is positive toward the left in
                  // screen terms (y points down), so a positive dx has to
                  // DECREASE the angle — adding it made the card spin
                  // the opposite way to the swipe.
                  final delta = details.delta.dx * 0.008;
                  _angle -= delta;
                  _velocity = -delta;
                },
                onHorizontalDragEnd: (_) {
                  _dragging = false;
                  _pauseAutoSpin(const Duration(seconds: 4));
                },
                onHorizontalDragCancel: () => _dragging = false,
                child: Stack(
                  children: [
                    // Front face, visible while its normal faces the viewer.
                    _FaceTransform(
                      angle: _angle,
                      visible: _showingFront,
                      child: _CardFace(
                        card: widget.card,
                        front: true,
                        width: width,
                        height: height,
                        foilShimmer: shimmer,
                        portraitFetcher: widget.portraitFetcher,
                      ),
                    ),
                    // Back face, rotated 180 so it reads correctly after
                    // a half turn.
                    _FaceTransform(
                      angle: _angle + math.pi,
                      visible: !_showingFront,
                      child: _CardFace(
                        card: widget.card,
                        front: false,
                        width: width,
                        height: height,
                        foilShimmer: shimmer,
                        statsHidden: widget.statsHidden,
                      ),
                    ),
                  ],
                ),
              ),
            );
          },
        ),
        if (widget.showControls) ...[
          const SizedBox(height: 6),
          Wrap(
            alignment: WrapAlignment.center,
            children: [
              TextButton.icon(
                onPressed: _flip,
                icon: const Icon(Icons.flip, size: 18),
                label: Text(_showingFront ? 'Show back' : 'Show front'),
              ),
              TextButton.icon(
                onPressed: () => setState(() => _autoSpin = !_autoSpin),
                icon: Icon(
                  _autoSpin
                      ? Icons.pause_circle_outline
                      : Icons.play_circle_outline,
                  size: 18,
                ),
                label: Text(_autoSpin ? 'Stop spin' : 'Auto-spin'),
              ),
            ],
          ),
          const Text(
            'Drag to spin • Tap card to flip',
            style: TextStyle(color: Colors.grey, fontSize: 12),
          ),
          // The portrait is still being generated server-side: the card
          // keeps showing the stash avatar / placeholder meanwhile —
          // no spinner over the art, just this quiet note.
          if (widget.card.portraitPending)
            const Padding(
              padding: EdgeInsets.only(top: 2),
              child: Text(
                'Portrait generating…',
                style: TextStyle(color: Colors.grey, fontSize: 12),
              ),
            ),
        ],
      ],
    );
  }
}

/// One card face, rendered statically (no spin, no flip, no
/// buttons below it).
///
/// Used by the pack opening's Rips-style reveal (Cayden, 2026-12-10
/// 20:03 MST): the card slides out card-BACK first, then flips to
/// the front. The interactive TradingCardWidget owns the spin/flip
/// once the reveal is done; this is just one face at a fixed size.
class StaticCardFace extends StatelessWidget {
  final TradingCard card;
  final bool front;
  final double width;
  final double height;
  final bool statsHidden;
  final PortraitFetcher? portraitFetcher;

  const StaticCardFace({
    super.key,
    required this.card,
    required this.front,
    required this.width,
    required this.height,
    this.statsHidden = false,
    this.portraitFetcher,
  });

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      width: width,
      height: height,
      child: _CardFace(
        card: card,
        front: front,
        width: width,
        height: height,
        statsHidden: statsHidden,
        portraitFetcher: portraitFetcher,
      ),
    );
  }
}

/// One face of the card under a Y rotation. The hidden face is kept out
/// of the tree (Opacity 0 still paints) so the two faces never bleed
/// through each other mid-turn.
class _FaceTransform extends StatelessWidget {
  final double angle;
  final bool visible;
  final Widget child;

  const _FaceTransform({
    required this.angle,
    required this.visible,
    required this.child,
  });

  @override
  Widget build(BuildContext context) {
    if (!visible) return const SizedBox.shrink();
    return Transform(
      alignment: Alignment.center,
      transform: Matrix4.identity()
        ..setEntry(3, 2, 0.0012)
        ..rotateY(angle),
      child: child,
    );
  }
}

/// Foil gradients (Cayden, 2026-12-10 14:41 MST — tiers;
/// restyled 2026-12-11): the basic foil is just a glossy shine —
/// neutral greys and white, no rainbow at all, because the clean
/// rainbow was too good looking to be the basic. That clean
/// rainbow moved up to Tier 3 (full art, saturated a touch
/// stronger than the old basic pastel); Tier 4 keeps its premium
/// gold border (dimpled, see [_FoilDimples]) and a
/// purple-and-gold foil (Cayden, 2026-12-11 — no silver). Each border is a
/// closed loop, so the gradient wraps seamlessly.
///
/// Tier 1 glossy edge: pure neutral greys (red = green = blue in
/// every stop), light enough to read as a clear-coated edge on
/// the dark card without looking like metal foil.
const List<Color> _foilGlossyBorder = [
  Color(0xFF8A8A8A),
  Color(0xFFF2F2F2),
  Color(0xFFB8B8B8),
  Color(0xFFE6E6E6),
  Color(0xFF8A8A8A),
];

/// Tier 1 glossy nameplate: the plain light plate with a white
/// sheen band through it. Neutral greys only, so the black name
/// stays readable and nothing tints it.
const List<Color> _foilGlossyNameplate = [
  Color(0xFFD9D9D9),
  Color(0xFFFFFFFF),
  Color(0xFFCFCFCF),
  Color(0xFFF2F2F2),
  Color(0xFFD9D9D9),
];

/// Tier 2 golf-ball border (Cayden, 2026-12-11): the SAME
/// glossy foil as Tier 1, plus a white dimpled ring like a golf
/// ball. Off-white neutral greys (never metallic or gold), light
/// enough to read white against the dark card and at Vault
/// preview size, without a hard bright frame.
const List<Color> _foilGolfBallBorder = [
  Color(0xFFD9D9D9),
  Color(0xFFFFFFFF),
  Color(0xFFE4E4E4),
  Color(0xFFF8F8F8),
  Color(0xFFD9D9D9),
];

/// The clean rainbow Cayden liked as the old basic foil, now
/// Tier 3's border (2026-12-11).
const List<Color> _foilRainbow = [
  Color(0xFFEF4444),
  Color(0xFFF59E0B),
  Color(0xFF22C55E),
  Color(0xFF3B82F6),
  Color(0xFFA855F7),
  Color(0xFFEF4444),
];

/// Tier 3 nameplate: the same spectrum in pastel, so the black
/// name stays readable on it.
const List<Color> _foilRainbowNameplate = [
  Color(0xFFFFB3D9),
  Color(0xFFFFE08A),
  Color(0xFFA8E6A3),
  Color(0xFFA8C8FF),
  Color(0xFFD9B3FF),
];

const List<Color> _foilGold = [
  Color(0xFFB8860B),
  Color(0xFFFFD700),
  Color(0xFFFFF3A3),
  Color(0xFFDAA520),
  Color(0xFFB8860B),
];

/// Tier 4 nameplate: purple into gold and back, light enough
/// at every stop that the black name stays readable.
const List<Color> _foilPurpleGoldNameplate = [
  Color(0xFFC084FC),
  Color(0xFFE9D5FF),
  Color(0xFFFFF3A3),
  Color(0xFFFFD700),
  Color(0xFFC084FC),
];

/// Shine bands per tier — the translucent layer that sweeps
/// across the card as it spins.
///
/// Tier 1 is one narrow white specular sweep and nothing else:
/// clear everywhere except a soft band through the middle
/// (8% white shoulders, a 25% white peak), like light catching
/// a glossy clear coat. No hue anywhere in it.
const List<Color> _foilShineGlossy = [
  Color(0x00FFFFFF),
  Color(0x00FFFFFF),
  Color(0x14FFFFFF),
  Color(0x40FFFFFF),
  Color(0x14FFFFFF),
  Color(0x00FFFFFF),
  Color(0x00FFFFFF),
];

const List<double> _foilShineGlossyStops = [
  0.0,
  0.34,
  0.44,
  0.50,
  0.56,
  0.66,
  1.0,
];

/// Tier 3: the clean rainbow across the whole face. The old
/// basic shimmer was pastel at 25%; Tier 3 uses the border's
/// saturated hues at 30%, so the rainbow is unmistakable without
/// washing the text under it out.
const List<Color> _foilShimmerRainbow = [
  Color(0x00FFFFFF),
  Color(0x4DEF4444),
  Color(0x4DF59E0B),
  Color(0x4D22C55E),
  Color(0x4D3B82F6),
  Color(0x4DA855F7),
  Color(0x00FFFFFF),
];

/// Tier 4 purple-and-gold foil (Cayden, 2026-12-11, supersedes
/// silver): one wide sweep — deep purple shoulders (22% of
/// 0x9333EA), brighter purple (30% of 0xA855F7) and a gold
/// peak (35% of 0xFFD700) through the middle. No silver and no
/// separate tint overlay; the band is the foil, and it is
/// pinned so the text outside it stays clean.
const List<Color> _foilShinePurpleGold = [
  Color(0x00FFFFFF),
  Color(0x00FFFFFF),
  Color(0x389333EA),
  Color(0x4DA855F7),
  Color(0x59FFD700),
  Color(0x4DA855F7),
  Color(0x389333EA),
  Color(0x00FFFFFF),
  Color(0x00FFFFFF),
];

const List<double> _foilShinePurpleGoldStops = [
  0.0,
  0.24,
  0.36,
  0.44,
  0.50,
  0.56,
  0.64,
  0.76,
  1.0,
];

/// Shine/shimmer layer for foil cards (Cayden, 2026-12-10):
/// a translucent band whose gradient rotates with [position]
/// (0..1 across one full spin), so the sheen sweeps across the
/// card as it turns. Purely visual — it sits over the face at low
/// opacity and never changes stats or serial. [colors] is the
/// tier's band (see the `_foilShine*` / `_foilShimmer*` lists
/// above); [stops] pins a narrow specular band when the tier
/// has one, otherwise the colours spread evenly.
class _FoilShimmer extends StatelessWidget {
  final double position;
  final List<Color> colors;
  final List<double>? stops;

  const _FoilShimmer({
    super.key,
    required this.position,
    required this.colors,
    this.stops,
  });

  @override
  Widget build(BuildContext context) {
    final stops = this.stops ??
        List<double>.generate(colors.length, (i) => i / (colors.length - 1));
    return Container(
      decoration: BoxDecoration(
        gradient: LinearGradient(
          colors: colors,
          stops: stops,
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          transform: GradientRotation(position * 2 * math.pi),
        ),
      ),
    );
  }
}

/// Dimple texture for a dimpled border ring: Tier 2's white
/// golf-ball border (Cayden, 2026-12-11) and Tier 4's gold one
/// (2026-12-10 14:41 MST). Small shaded dots centred in the
/// ring all the way round, each with a tiny offset highlight so
/// it reads as a dimple, not a polka dot. (Tier 4's original
/// full-card grid sat inside the border's padding, where the
/// face covered it entirely — the dimples never showed.)
class _FoilDimples extends StatelessWidget {
  final Color dimpleColor;
  final Color highlightColor;
  final double borderWidth;
  const _FoilDimples({
    super.key,
    required this.dimpleColor,
    required this.highlightColor,
    required this.borderWidth,
  });

  @override
  Widget build(BuildContext context) {
    return CustomPaint(
      painter: _FoilDimplesPainter(dimpleColor, highlightColor, borderWidth),
    );
  }
}

class _FoilDimplesPainter extends CustomPainter {
  final Color dimpleColor;
  final Color highlightColor;
  final double borderWidth;
  const _FoilDimplesPainter(
    this.dimpleColor,
    this.highlightColor,
    this.borderWidth,
  );

  @override
  void paint(Canvas canvas, Size size) {
    final shade = Paint()..color = dimpleColor;
    final light = Paint()..color = highlightColor;
    final inset = borderWidth / 2;
    const spacing = 9.0;
    final radius = borderWidth * 0.30;
    void dimple(Offset c) {
      canvas.drawCircle(c, radius, shade);
      canvas.drawCircle(
        c + Offset(-radius * 0.35, -radius * 0.35),
        radius * 0.45,
        light,
      );
    }

    for (var x = 12.0; x < size.width - 8; x += spacing) {
      dimple(Offset(x, inset));
      dimple(Offset(x, size.height - inset));
    }
    for (var y = 12.0; y < size.height - 8; y += spacing) {
      dimple(Offset(inset, y));
      dimple(Offset(size.width - inset, y));
    }
  }

  @override
  bool shouldRepaint(covariant _FoilDimplesPainter old) =>
      old.dimpleColor != dimpleColor ||
      old.highlightColor != highlightColor ||
      old.borderWidth != borderWidth;
}

/// Rarity badge colours, one per tier (gold for Rare, as in the mock).
/// Mythic (Cayden, 2026-12-10 23:49 MST) is the top rung above
/// Legendary — a vivid red, the warmest step past Legendary orange.
Color _rarityColor(String rarity) {
  switch (rarity.toLowerCase()) {
    case 'uncommon':
      return const Color(0xFF4ADE80);
    case 'rare':
      return const Color(0xFFE8B93C);
    case 'epic':
      return const Color(0xFFC084FC);
    case 'legendary':
      return const Color(0xFFF97316);
    case 'mythic':
      return const Color(0xFFEF4444);
    case 'common':
    default:
      return const Color(0xFF9CA3AF);
  }
}

String _fmtSigned(double? value, {int decimals = 2}) {
  if (value == null) return '—';
  final sign = value >= 0 ? '+' : '';
  return '$sign${value.abs().toStringAsFixed(decimals)}';
}

String _fmtPct(double? value) {
  if (value == null) return '—';
  final rounded = value.roundToDouble();
  return value == rounded
      ? '${rounded.toInt()}%'
      : '${value.toStringAsFixed(1)}%';
}

String _fmtInt(int? value) => value == null ? '—' : '$value';

String _fmtYards(double? value) =>
    value == null ? '—' : '${value.toStringAsFixed(1)} YDS';

/// "2026-12-09" (or an ISO datetime) -> "Dec 9, 2026"; unparseable
/// input passes through unchanged.
String _fmtDate(String? raw) {
  if (raw == null || raw.isEmpty) return '—';
  final dt = DateTime.tryParse(raw);
  if (dt == null) return raw;
  return DateFormat('MMM d, yyyy').format(dt);
}

/// "2026-11-14" -> "NOV 14".
String _fmtMonthDay(String? raw) {
  if (raw == null || raw.isEmpty) return '';
  final dt = DateTime.tryParse(raw);
  if (dt == null) return raw.toUpperCase();
  return DateFormat('MMM d').format(dt).toUpperCase();
}

/// "The Cliffs" -> "CLIFFS" (the v4 box drops the leading "The").
String _shortCourse(String? course) {
  final c = (course ?? '').trim();
  if (c.isEmpty) return '';
  final stripped = c.replaceFirst(RegExp(r'^the\s+', caseSensitive: false), '');
  return stripped.toUpperCase();
}

/// One card face. Both faces are exactly the same size (the flip needs
/// that), and every size on a face scales with the card width —
/// [_d] — so the dense back face fits on narrow phones too instead of
/// overflowing.
class _CardFace extends StatelessWidget {
  final TradingCard card;
  final bool front;
  final double width;
  final double height;

  /// True when the back face must hide the stats (see
  /// TradingCardWidget.statsHidden).
  final bool statsHidden;

  /// Fetches the generated portrait bytes (see [PortraitFetcher]) —
  /// only the front face uses it.
  final PortraitFetcher? portraitFetcher;

  /// Foil shine position, 0..1 across one full spin
  /// (Cayden, 2026-12-10 — foil): drives the shimmer layer's
  /// gradient rotation so the sheen moves as the card spins.
  /// Only used when [TradingCard.foilTier] is 1 or higher.
  final double foilShimmer;

  const _CardFace({
    required this.card,
    required this.front,
    required this.width,
    required this.height,
    this.statsHidden = false,
    this.portraitFetcher,
    this.foilShimmer = 0,
  });

  /// Scale factor for every size on the face: 1.0 at the 360px design
  /// width, smaller on narrow screens, never below 0.72.
  double get _s => (width / 360).clamp(0.72, 1.0);

  double _d(double v) => v * _s;

  /// Foil tier helpers (Cayden, 2026-12-10 14:41 MST; restyled
  /// 2026-12-11): 0 = no foil, 1 = glossy shine only, 2 = the
  /// same glossy foil plus a white golf-ball border, 3 =
  /// full-art rainbow foil, 4 = full art with a gold dimpled
  /// border and purple-and-gold foil. Full
  /// art starts at Tier 3 — Tiers 1 and 2 keep the normal
  /// portrait-box layout.
  bool get _isFoil => card.foilTier >= 1;
  bool get _isFullArt => card.foilTier >= 3;

  /// Border thickness: the dimpled rings are thicker so the
  /// dimples read (Tier 2 white golf ball 12px, Tier 4 gold
  /// 10px — both doubled, Cayden, 2026-12-11); the plain
  /// glossy/rainbow edges stay 2px.
  double get _foilBorderWidth => switch (card.foilTier) {
        2 => 12,
        4 => 10,
        _ => 2,
      };

  List<Color> get _foilBorderColors {
    switch (card.foilTier) {
      case 4:
        return _foilGold;
      case 3:
        return _foilRainbow;
      case 2:
        return _foilGolfBallBorder;
      default:
        return _foilGlossyBorder;
    }
  }

  List<Color> get _foilShimmerColors {
    switch (card.foilTier) {
      case 4:
        return _foilShinePurpleGold;
      case 3:
        return _foilShimmerRainbow;
      default:
        return _foilShineGlossy;
    }
  }

  /// Gradient stops for the shine: the glossy and purple-gold
  /// sweeps are narrow bands pinned through the middle; the
  /// Tier 3 rainbow spreads evenly across the whole face.
  List<double>? get _foilShimmerStops {
    switch (card.foilTier) {
      case 4:
        return _foilShinePurpleGoldStops;
      case 3:
        return null;
      default:
        return _foilShineGlossyStops;
    }
  }

  /// Nameplate gradient per tier: neutral glossy (T1/T2 — Tier 2's
  /// foil is Tier 1's exactly), pastel
  /// rainbow (T3), purple-gold (T4). The black name stays readable
  /// on all of them.
  List<Color> get _foilNameplateColors {
    switch (card.foilTier) {
      case 4:
        return _foilPurpleGoldNameplate;
      case 3:
        return _foilRainbowNameplate;
      default:
        return _foilGlossyNameplate;
    }
  }

  @override
  Widget build(BuildContext context) {
    final content = Padding(
      padding: EdgeInsets.fromLTRB(_d(14), _d(12), _d(14), _d(10)),
      child: front ? _buildFront() : _buildBackScaled(),
    );
    final double innerRadius = _isFoil ? 16 - _foilBorderWidth : 16;
    final face = Container(
      width: width,
      height: height,
      decoration: BoxDecoration(
        color: const Color(0xFF101114),
        borderRadius: BorderRadius.circular(innerRadius),
        border: _isFoil
            ? null
            : Border.all(color: Colors.white.withAlpha(90), width: 1),
        boxShadow: _isFoil
            ? null
            : [
                BoxShadow(
                  color: Colors.black.withAlpha(70),
                  blurRadius: 12,
                  offset: const Offset(0, 4),
                ),
              ],
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(innerRadius),
        child: _isFullArt && front
            // Full art (Tier 3+, Cayden 2026-12-11):
            // the portrait — a full-body image on a course scene
            // — fills the whole front face, with a readability
            // scrim and the text overlaid on top.
            ? Stack(
                children: [
                  Positioned.fill(child: _fullArtBackground()),
                  Positioned.fill(child: _fullArtScrim()),
                  content,
                ],
              )
            : content,
      ),
    );
    if (!_isFoil) return face;
    // Foil tiers (Cayden, 2026-12-10 14:41 MST; restyled
    // 2026-12-11): a gradient edge around the card (neutral
    // glossy / clean rainbow / gold with dimples), plus a shine
    // layer over the face that moves as the card spins (see [_FoilShimmer]). Purely visual — it
    // never changes stats or serial. The inner face drops its own
    // border/shadow; the gradient edge is the border.
    return Stack(
      children: [
        Container(
          key: const Key('foil-border'),
          width: width,
          height: height,
          decoration: BoxDecoration(
            borderRadius: const BorderRadius.all(Radius.circular(16)),
            gradient: LinearGradient(
              colors: _foilBorderColors,
              begin: Alignment.topLeft,
              end: Alignment.bottomRight,
            ),
            boxShadow: const [
              BoxShadow(
                color: Colors.black87,
                blurRadius: 12,
                offset: Offset(0, 4),
              ),
            ],
          ),
        ),
        // Dimpled rings (Tier 2 white golf ball, Tier 4 gold):
        // the texture sits over the border gradient and UNDER
        // the face, so only the ring shows it — both faces, and
        // it spins with the card like everything else here.
        if (card.foilTier == 2 || card.foilTier == 4)
          Positioned.fill(
            child: ClipRRect(
              borderRadius: const BorderRadius.all(Radius.circular(16)),
              child: card.foilTier == 2
                  ? _FoilDimples(
                      key: const Key('foil-golf-ball-border'),
                      // Neutral grey shade (71% alpha) + white
                      // highlight on the off-white ring.
                      dimpleColor: const Color(0xFF9E9E9E).withAlpha(180),
                      highlightColor: Colors.white.withAlpha(200),
                      borderWidth: _foilBorderWidth,
                    )
                  : _FoilDimples(
                      key: const Key('foil-dimples'),
                      dimpleColor: const Color(0xFF8B6914).withAlpha(160),
                      highlightColor: const Color(0xFFFFF3A3).withAlpha(180),
                      borderWidth: _foilBorderWidth,
                    ),
            ),
          ),
        Padding(padding: EdgeInsets.all(_foilBorderWidth), child: face),
        Positioned.fill(
          child: IgnorePointer(
            child: ClipRRect(
              borderRadius: BorderRadius.circular(16),
              child: _FoilShimmer(
                key: const Key('foil-shimmer'),
                position: foilShimmer,
                colors: _foilShimmerColors,
                stops: _foilShimmerStops,
              ),
            ),
          ),
        ),
      ],
    );
  }

  /// Back face with a shrink-to-fit safety net: the stat rows are
  /// sized to fit at the 360px design width, but on a narrow phone —
  /// or with an unusually wide font — the whole face scales down a
  /// touch instead of overflowing. The UnconstrainedBox lets the
  /// Column report its natural height (a Column under a tight height
  /// would flag an overflow instead); the FittedBox then scales it
  /// to the card. At the design width the scale is 1.0.
  ///
  /// When the owner hid their stats, the back is a message instead
  /// of the stat rows (Cayden, 2026-12-09) — the front, rarity and
  /// card itself are always visible.
  Widget _buildBackScaled() {
    if (statsHidden) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          _header(),
          SizedBox(height: _d(4)),
          _namePlate(),
          SizedBox(height: _d(4)),
          const Expanded(
            child: Center(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(
                    Icons.visibility_off_outlined,
                    color: Colors.grey,
                    size: 32,
                  ),
                  SizedBox(height: 8),
                  Text(
                    'Stats hidden by this player',
                    textAlign: TextAlign.center,
                    style: TextStyle(
                      color: Colors.white,
                      fontSize: 15,
                      fontWeight: FontWeight.bold,
                    ),
                  ),
                  SizedBox(height: 4),
                  Text(
                    'The front of the card is always visible — '
                    'only the stats on the back are hidden.',
                    textAlign: TextAlign.center,
                    style: TextStyle(color: Colors.grey, fontSize: 12),
                  ),
                ],
              ),
            ),
          ),
          _footerBox(),
          SizedBox(height: _d(5)),
          _finePrint(),
        ],
      );
    }
    final contentWidth = width - _d(28);
    return FittedBox(
      fit: BoxFit.scaleDown,
      alignment: Alignment.topCenter,
      child: UnconstrainedBox(
        child: SizedBox(width: contentWidth, child: _buildBack()),
      ),
    );
  }

  Widget _header() {
    return Row(
      children: [
        Expanded(
          child: Text(
            'GGA TEAMS • ${card.seasonLabel}',
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(
              color: Colors.white,
              fontSize: _d(15),
              fontWeight: FontWeight.bold,
              letterSpacing: 0.5,
            ),
          ),
        ),
        Text(
          card.rarityLabel,
          style: TextStyle(
            color: _rarityColor(card.rarity),
            fontSize: _d(15),
            fontWeight: FontWeight.bold,
            letterSpacing: 1,
          ),
        ),
      ],
    );
  }

  Widget _namePlate() {
    return Container(
      key: _isFoil ? const Key('foil-nameplate') : null,
      width: double.infinity,
      padding: EdgeInsets.symmetric(vertical: _d(4)),
      // Foil tiers (Cayden, 2026-12-10 14:41 MST; restyled
      // 2026-12-11): the nameplate is foil too — neutral glossy
      // (T1/T2), pastel rainbow (T3) or
      // purple-gold (T4) — so the black
      // name stays readable.
      // Non-foil cards keep the plain light plate.
      decoration: _isFoil
          ? BoxDecoration(
              gradient: LinearGradient(colors: _foilNameplateColors),
            )
          : const BoxDecoration(color: Color(0xFFE8EAED)),
      child: Text(
        card.golfplusUsername.toUpperCase(),
        textAlign: TextAlign.center,
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: TextStyle(
          color: Colors.black,
          fontSize: _d(18),
          fontWeight: FontWeight.w900,
          letterSpacing: 1,
        ),
      ),
    );
  }

  Widget _footerBox() {
    return Container(
      padding: EdgeInsets.symmetric(horizontal: _d(12), vertical: _d(5)),
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: Colors.white.withAlpha(70)),
      ),
      child: Column(
        children: [
          Row(
            children: [
              Expanded(child: _footerCell('SERIAL', card.serial)),
              Expanded(child: _footerCell('EDITION', card.edition)),
            ],
          ),
          SizedBox(height: _d(4)),
          Row(
            children: [
              Expanded(child: _footerCell('MINTED', _fmtDate(card.mintedAt))),
              Expanded(
                child: _footerCell(
                  'OWNER',
                  card.golfplusUsername.toUpperCase(),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _footerCell(String label, String value) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          label,
          style: TextStyle(color: Colors.grey, fontSize: _d(9)),
        ),
        Text(
          value,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(
            color: Colors.white,
            fontSize: _d(12.5),
            fontWeight: FontWeight.bold,
          ),
        ),
      ],
    );
  }

  Widget _finePrint() {
    final stats = card.stats;
    final asOf = stats?.statsAsOf;
    final text = asOf != null && asOf.isNotEmpty
        ? 'Stats as of ${_fmtDate(asOf)} • Source: Golf+'
        : card.isPartial
            ? 'Partial stats — refresh your card to fill in • Source: Golf+'
            : 'Source: Golf+';
    return Text(
      text,
      textAlign: TextAlign.center,
      maxLines: 1,
      overflow: TextOverflow.ellipsis,
      style: TextStyle(color: Colors.grey, fontSize: _d(11)),
    );
  }

  Widget _statBox(String value, String label) {
    return Expanded(
      child: Container(
        padding: EdgeInsets.symmetric(vertical: _d(5), horizontal: _d(4)),
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(10),
          border: Border.all(color: Colors.white.withAlpha(70)),
        ),
        child: Column(
          children: [
            FittedBox(
              fit: BoxFit.scaleDown,
              child: Text(
                value,
                textAlign: TextAlign.center,
                style: TextStyle(
                  color: Colors.white,
                  fontSize: _d(16),
                  fontWeight: FontWeight.bold,
                ),
              ),
            ),
            SizedBox(height: _d(2)),
            Text(
              label,
              textAlign: TextAlign.center,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(color: Colors.grey, fontSize: _d(9.5)),
            ),
          ],
        ),
      ),
    );
  }

  /// The portrait art for the front face: placed portrait, then
  /// generated portrait, then stash avatar, then the trait-drawn
  /// placeholder. Shared by the normal front (avatar box) and the
  /// full-art front (full-bleed background).
  Widget _avatarArt() {
    return _AvatarArt(
      // Placeholder face (only when no portrait exists) draws
      // from the RANDOM features stored at mint — the seeded
      // traits are legacy for faces (Cayden, 2026-12-09).
      traits: card.avatarFeatures ?? card.avatarTraits,
      initials: _initials(card.golfplusUsername),
      avatarAsset: card.avatarAsset,
      // Generated portrait (portrait automation, 2026-12-09):
      // shown only when the card carries no placed portrait —
      // placed portraits (incl. stash avatars) always win.
      avatarUrl: card.avatarUrl,
      portraitStatus: card.portraitStatus,
      // The portrait's own version (generated_portraits.
      // updated_at) — a void/regenerate moves it even though
      // the card's updated_at does not (Baron, 2026-12-10);
      // falls back to the card's updated_at when there is no
      // generated portrait (placed/stash/placeholder).
      portraitVersion: card.portraitVersion ?? card.updatedAt,
      portraitFetcher: portraitFetcher,
    );
  }

  /// Full-art background (Tier 3+, Cayden 2026-12-11):
  /// the portrait — a full-body image on a course scene — fills
  /// the whole front face, with the text overlaid on top.
  Widget _fullArtBackground() {
    return Container(
      key: const Key('foil-full-art'),
      color: const Color(0xFF101114),
      child: _avatarArt(),
    );
  }

  /// Readability scrim over the full-art background: dark at the
  /// top (header) and bottom (nameplate/stats), clear in the
  /// middle so the artwork shows through.
  Widget _fullArtScrim() {
    return Container(
      decoration: BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [
            Colors.black.withAlpha(150),
            Colors.black.withAlpha(0),
            Colors.black.withAlpha(0),
            Colors.black.withAlpha(170),
          ],
          stops: const [0.0, 0.28, 0.55, 1.0],
        ),
      ),
    );
  }

  Widget _buildFront() {
    final stats = card.stats;
    final featured = card.featured;
    final String thirdValue;
    final String thirdLabel;
    if (featured != null) {
      thirdValue = featured.toParLabel;
      thirdLabel =
          '${_shortCourse(featured.course)} • ${_fmtMonthDay(featured.date)}';
    } else if (stats?.bestRoundScore != null) {
      thirdValue = '${stats!.bestRoundScore}';
      thirdLabel = _shortCourse(stats.bestRoundCourse);
    } else {
      thirdValue = '—';
      thirdLabel = 'BEST ROUND';
    }

    // Everything below the avatar is identical on the normal and
    // full-art fronts; only the avatar's placement changes.
    final tail = <Widget>[
      _namePlate(),
      SizedBox(height: _d(6)),
      Text(
        'GOLF+ VR • PRO DIFFICULTY',
        textAlign: TextAlign.center,
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: TextStyle(
          color: Colors.grey,
          fontSize: _d(12.5),
          fontWeight: FontWeight.w600,
          letterSpacing: 1,
        ),
      ),
      SizedBox(height: _d(8)),
      Row(
        children: [
          _statBox(stats?.proHandicapDisplay ?? '—', 'PRO HCP'),
          SizedBox(width: _d(8)),
          _statBox(_fmtSigned(stats?.strokesGained), 'STROKES GAINED'),
          SizedBox(width: _d(8)),
          _statBox(thirdValue, thirdLabel),
        ],
      ),
      if (featured != null) ...[
        SizedBox(height: _d(8)),
        Center(
          child: Text(
            '${featured.label.toUpperCase()} — '
            '${featured.course.toUpperCase()} • '
            '${featured.scoreLine} • '
            '${_fmtDate(featured.date).toUpperCase()}',
            textAlign: TextAlign.center,
            style: TextStyle(
              color: const Color(0xFFE8B93C),
              fontSize: _d(11.5),
              fontWeight: FontWeight.bold,
            ),
          ),
        ),
      ],
      SizedBox(height: _d(8)),
      _footerBox(),
      SizedBox(height: _d(5)),
      _finePrint(),
    ];

    // Full art (Tier 3+): the avatar is the background (see
    // build), so the text hangs from the header with a Spacer
    // where the avatar box would be.
    if (_isFullArt) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [_header(), const Spacer(), ...tail],
      );
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _header(),
        SizedBox(height: _d(10)),
        // The avatar takes whatever height is left after the fixed
        // rows, so the face always fills the card exactly — no
        // height arithmetic to drift out of sync with the text.
        Expanded(child: _avatarArt()),
        SizedBox(height: _d(10)),
        ...tail,
      ],
    );
  }

  Widget _sectionLabel(String text) {
    return Text(
      text,
      style: TextStyle(
        color: Colors.grey,
        fontSize: _d(11),
        fontWeight: FontWeight.bold,
      ),
    );
  }

  Widget _divider() => const Divider(color: Colors.white24, height: 1);

  Widget _buildBack() {
    final stats = card.stats;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _header(),
        SizedBox(height: _d(4)),
        _namePlate(),
        SizedBox(height: _d(4)),
        Text(
          'PLAYER STATS • GOLF+ VR • PRO DIFFICULTY',
          textAlign: TextAlign.center,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(
            color: Colors.grey,
            fontSize: _d(11.5),
            fontWeight: FontWeight.w600,
            letterSpacing: 0.5,
          ),
        ),
        SizedBox(height: _d(4)),
        _sectionLabel('STROKES GAINED'),
        SizedBox(height: _d(1)),
        Row(
          crossAxisAlignment: CrossAxisAlignment.baseline,
          textBaseline: TextBaseline.alphabetic,
          children: [
            Text(
              _fmtSigned(stats?.strokesGained),
              style: TextStyle(
                color: Colors.white,
                fontSize: _d(20),
                fontWeight: FontWeight.bold,
              ),
            ),
            SizedBox(width: _d(10)),
            Expanded(
              child: Text(
                stats?.strokesGainedRank != null
                    ? 'Rank ${stats!.strokesGainedRank} • vs average Golf+ player'
                    : 'vs average Golf+ player',
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(color: Colors.grey, fontSize: _d(11)),
              ),
            ),
          ],
        ),
        SizedBox(height: _d(4)),
        Row(
          children: [
            _statBox(_fmtSigned(stats?.strokesGainedTee), 'TEE'),
            SizedBox(width: _d(6)),
            _statBox(_fmtSigned(stats?.strokesGainedApproach), 'APPROACH'),
            SizedBox(width: _d(6)),
            _statBox(_fmtSigned(stats?.strokesGainedGreenside), 'GREENSIDE'),
            SizedBox(width: _d(6)),
            _statBox(_fmtSigned(stats?.strokesGainedPutting), 'PUTTING'),
          ],
        ),
        SizedBox(height: _d(4)),
        _divider(),
        SizedBox(height: _d(3)),
        _sectionLabel('PERSONAL BESTS'),
        _bestRow(
          'Best 18 Hole Round',
          stats?.bestRoundCourse,
          _fmtInt(stats?.bestRoundScore),
        ),
        _bestRow(
          'Longest Drive',
          _courseHole(stats?.longestDriveCourse, stats?.longestDriveHole),
          _fmtYards(stats?.longestDriveYards),
        ),
        _bestRow(
          'Longest Hole Out',
          _courseHole(stats?.longestHoleOutCourse, stats?.longestHoleOutHole),
          _fmtYards(stats?.longestHoleOutYards),
        ),
        SizedBox(height: _d(3)),
        _divider(),
        SizedBox(height: _d(3)),
        _sectionLabel('ROUND STATS'),
        SizedBox(height: _d(2)),
        Row(
          children: [
            _statBox(_fmtPct(stats?.fairwaysHitPct), 'FAIRWAYS HIT'),
            SizedBox(width: _d(8)),
            _statBox(_fmtPct(stats?.greensInRegPct), 'GREENS IN REG'),
          ],
        ),
        SizedBox(height: _d(3)),
        _divider(),
        SizedBox(height: _d(3)),
        _sectionLabel('SCORING TOTALS'),
        SizedBox(height: _d(2)),
        Row(
          children: [
            _statBox(_fmtInt(stats?.birdies), 'BIRDIES'),
            SizedBox(width: _d(6)),
            _statBox(_fmtInt(stats?.eagles), 'EAGLES'),
            SizedBox(width: _d(6)),
            _statBox(_fmtInt(stats?.albatrosses), 'ALBATROSS'),
            SizedBox(width: _d(6)),
            _statBox(_fmtInt(stats?.condors), 'CONDORS'),
            SizedBox(width: _d(6)),
            _statBox(_fmtInt(stats?.holeInOnes), 'HOLE-IN-1'),
          ],
        ),
        SizedBox(height: _d(4)),
        _footerBox(),
        SizedBox(height: _d(5)),
        _finePrint(),
      ],
    );
  }

  String? _courseHole(String? course, int? hole) {
    if (course == null && hole == null) return null;
    final parts = <String>[];
    if (course != null && course.isNotEmpty) parts.add(course);
    if (hole != null) parts.add('Hole $hole');
    return parts.join('  |  ');
  }

  /// One line per best ("Best 18 Hole Round · Wolf Creek" — value
  /// right). Ellipsised on narrow cards rather than wrapping into a
  /// second line that would push the back face over budget.
  Widget _bestRow(String label, String? sub, String value) {
    final text = sub != null && sub.isNotEmpty ? '$label · $sub' : label;
    return Padding(
      padding: EdgeInsets.symmetric(vertical: _d(1)),
      child: Row(
        children: [
          Expanded(
            child: Text(
              text,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(color: Colors.white, fontSize: _d(12)),
            ),
          ),
          SizedBox(width: _d(8)),
          Text(
            value,
            style: TextStyle(
              color: Colors.white,
              fontSize: _d(14),
              fontWeight: FontWeight.bold,
            ),
          ),
        ],
      ),
    );
  }
}

String _initials(String name) {
  final clean = name.replaceAll(RegExp(r'[^A-Za-z0-9]'), '');
  if (clean.isEmpty) return '?';
  return clean.substring(0, math.min(2, clean.length)).toUpperCase();
}

/// Avatar art on the front face.
///
/// Precedence (portrait automation, 2026-12-09): a placed portrait
/// ([avatarAsset] — a bundled generated portrait or a stash avatar)
/// wins, then the server-generated portrait at [avatarUrl] when the
/// card says it is ready, then the trait-drawn golf-ball head below
/// (only for players with no portrait yet). A generated portrait
/// that fails to load — fetch error, 404, bad bytes — falls back to
/// the placeholder too, never a broken image. While the portrait is
/// still generating ("pending") the placeholder shows and no fetch
/// is attempted; the "Portrait generating…" note under the card says
/// so (see TradingCardWidget).
/// In-memory cache of fetched generated-portrait bytes, keyed by
/// the portrait cache key (avatar_url|portrait_status|
/// portrait_version).
///
/// Why: the hidden face leaves the widget tree entirely when the
/// card passes 90 degrees (_FaceTransform returns
/// SizedBox.shrink()), so _AvatarArtState is disposed and its
/// fetched bytes are lost -- every spin/flip re-fetched the
/// portrait and the trait-drawn placeholder flashed on the front
/// (Goodknight, 2026-12-09). A remount with the same key now
/// serves the bytes synchronously: no refetch, no flash. The cache
/// is static so it covers every card in the app (the Profile
/// screen and the player-profile screen share it -- both render
/// TradingCardWidget with the same portraitFetcher).
///
/// In-flight fetches are deduplicated: one network call per key
/// even if two faces mount at once. A new version/status refetches
/// exactly once (the key changes), so a regenerated portrait
/// appears after a void/regenerate. A failed fetch is never
/// cached -- the placeholder shows instead, and the next mount
/// retries. No prefetching: bytes land here only when a card
/// actually displays them.
class GeneratedPortraitCache {
  /// A Vault can hold as many manual saves as the owner wants, so
  /// the bytes cache is bounded: the most recently used portraits
  /// stay (a grid scroll back up is still instant) and older ones
  /// simply refetch if they come back on screen.
  static const maxEntries = 48;

  static final Map<String, Uint8List> _bytes = {};
  static final Map<String, Future<Uint8List?>> _inFlight = {};

  static Uint8List? bytesFor(String key) {
    final bytes = _bytes.remove(key);
    if (bytes != null) _bytes[key] = bytes; // most recently used
    return bytes;
  }

  static Future<Uint8List?> fetch(
    String key,
    Future<Uint8List?> Function() load,
  ) {
    final cached = bytesFor(key);
    if (cached != null) return Future.value(cached);
    final pending = _inFlight[key];
    if (pending != null) return pending;
    final future = load().then(
      (bytes) {
        _inFlight.remove(key);
        if (bytes != null && bytes.isNotEmpty) {
          _bytes[key] = bytes;
          while (_bytes.length > maxEntries) {
            _bytes.remove(_bytes.keys.first);
          }
        }
        return bytes;
      },
      onError: (Object e) {
        _inFlight.remove(key);
        throw e;
      },
    );
    _inFlight[key] = future;
    return future;
  }

  /// Test-only: drop everything, for a fresh state per test.
  /// Public (not private) so widget tests can reset it between
  /// tests -- the cache is static, so without this one test's
  /// fetch would satisfy the next test's.
  static void clearForTest() {
    _bytes.clear();
    _inFlight.clear();
  }
}

class _AvatarArt extends StatefulWidget {
  final AvatarTraits traits;
  final String initials;
  final String? avatarAsset;

  /// Generated portrait URL from the card JSON (`avatar_url`).
  final String? avatarUrl;

  /// Portrait generation state (`portrait_status`):
  /// "pending" | "ready" | "failed" | "none" | null.
  final String? portraitStatus;

  /// Cache-buster for the generated portrait: the portrait's own
  /// version (`portrait_version` from the card JSON — the generated
  /// portrait row's updated_at), falling back to the card's
  /// `updated_at` when there is no generated portrait. A
  /// void/regenerate moves the portrait version even though the
  /// card's updated_at does not (Baron, 2026-12-10).
  final String? portraitVersion;

  /// Fetches the portrait bytes (see [PortraitFetcher]).
  final PortraitFetcher? portraitFetcher;

  const _AvatarArt({
    required this.traits,
    required this.initials,
    this.avatarAsset,
    this.avatarUrl,
    this.portraitStatus,
    this.portraitVersion,
    this.portraitFetcher,
  });

  @override
  State<_AvatarArt> createState() => _AvatarArtState();
}

class _AvatarArtState extends State<_AvatarArt> {
  /// Fetched portrait bytes, or null while loading / on failure /
  /// when no generated portrait applies (the placeholder shows).
  Uint8List? _bytes;

  /// Cache key of the portrait the current [_bytes] belong to (or
  /// null when no fetch is in flight / applies).
  String? _loadedKey;

  /// Cache key for the generated portrait: URL + status + version.
  /// The fetch re-runs only when one of those changes — never on
  /// every build (the card's 16ms spin timer rebuilds constantly).
  /// A regenerated portrait is picked up via the pending → ready
  /// transition or the portrait-version bump — the card's
  /// `updated_at` never moves on a regenerate (Baron, 2026-12-10).
  String? get _cacheKey {
    final url = widget.avatarUrl;
    if (url == null || url.isEmpty) return null;
    return '$url|${widget.portraitStatus}|${widget.portraitVersion}';
  }

  /// True when the generated portrait is the face to show: no placed
  /// portrait (placed portraits and stash avatars always win) and the
  /// server says a portrait is ready at this URL.
  bool get _generatedApplies =>
      (widget.avatarAsset == null || widget.avatarAsset!.isEmpty) &&
      widget.portraitStatus == 'ready' &&
      widget.avatarUrl != null &&
      widget.avatarUrl!.isNotEmpty;

  @override
  void initState() {
    super.initState();
    _maybeLoad();
  }

  @override
  void didUpdateWidget(covariant _AvatarArt oldWidget) {
    super.didUpdateWidget(oldWidget);
    _maybeLoad();
  }

  void _maybeLoad() {
    final key = _generatedApplies ? _cacheKey : null;
    if (key == _loadedKey) return;
    // New key (or no portrait any more): the cached bytes for it
    // (if any) serve synchronously -- a remount after a spin/flip
    // shows the portrait at once instead of flashing the
    // placeholder while it re-downloads. Direct assignment (no
    // setState): initState / didUpdateWidget already build after
    // this, and the fetch completion below calls setState.
    _loadedKey = key;
    _bytes = key == null ? null : GeneratedPortraitCache.bytesFor(key);
    final fetcher = widget.portraitFetcher;
    final url = widget.avatarUrl;
    if (key == null || fetcher == null || url == null) return;
    // Already cached: nothing to fetch.
    if (_bytes != null) return;
    GeneratedPortraitCache.fetch(key, () {
      return fetcher(url, version: widget.portraitVersion);
    }).then((bytes) {
      if (!mounted || _loadedKey != key) return;
      setState(() {
        // Null / empty = 404 or no portrait yet: fall back silently.
        _bytes = (bytes != null && bytes.isNotEmpty) ? bytes : null;
      });
    }).catchError((_) {
      if (!mounted || _loadedKey != key) return;
      // Fetch failed: stay on the placeholder, never a broken image.
      setState(() => _bytes = null);
    });
  }

  @override
  Widget build(BuildContext context) {
    final asset = widget.avatarAsset;
    if (asset != null && asset.isNotEmpty) {
      return ClipRRect(
        borderRadius: BorderRadius.circular(12),
        child: Image.asset(
          asset,
          fit: BoxFit.cover,
          // The portrait is a square head-and-shoulders shot; anchor
          // on the top so the cap and face are never cropped out.
          alignment: Alignment.topCenter,
          width: double.infinity,
          height: double.infinity,
          errorBuilder: (context, error, stackTrace) => _buildPlaceholder(),
        ),
      );
    }
    final bytes = _bytes;
    if (bytes != null) {
      return ClipRRect(
        borderRadius: BorderRadius.circular(12),
        child: Image.memory(
          bytes,
          fit: BoxFit.cover,
          // Same framing as the placed portrait.
          alignment: Alignment.topCenter,
          width: double.infinity,
          height: double.infinity,
          // The spin timer rebuilds every 16ms; don't flash the
          // placeholder on rebuilds while the bytes are in hand.
          gaplessPlayback: true,
          errorBuilder: (context, error, stackTrace) => _buildPlaceholder(),
        ),
      );
    }
    return _buildPlaceholder();
  }

  Widget _buildPlaceholder() {
    return LayoutBuilder(
      builder: (context, constraints) {
        final w = constraints.maxWidth;
        final h = constraints.maxHeight;
        final headD = h * 0.62;
        final headR = headD / 2;
        // Shoulders sit at the bottom; the head overlaps them.
        final shoulderH = h * 0.30;
        final jersey = _traitColor(widget.traits.jerseyColour, _fallbackJersey);
        final cap = _traitColor(widget.traits.capColour, _fallbackCap);
        final initialsColor =
            jersey.computeLuminance() > 0.6 ? Colors.black87 : Colors.white;
        return Container(
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(12),
            gradient: _backgroundGradient(widget.traits.background),
          ),
          clipBehavior: Clip.antiAlias,
          child: Stack(
            clipBehavior: Clip.none,
            children: [
              ..._backgroundLights(widget.traits.background, w, h),
              // Shoulders / jersey.
              Positioned(
                left: w * 0.08,
                right: w * 0.08,
                bottom: -2,
                height: shoulderH,
                child: Container(
                  decoration: BoxDecoration(
                    color: jersey,
                    borderRadius: const BorderRadius.vertical(
                      top: Radius.elliptical(120, 46),
                    ),
                  ),
                  alignment: Alignment.center,
                  child: Text(
                    widget.initials,
                    style: TextStyle(
                      color: initialsColor,
                      fontSize: 18,
                      fontWeight: FontWeight.w900,
                      letterSpacing: 1,
                    ),
                  ),
                ),
              ),
              // Club over the shoulder / in hand (trait poses that
              // carry one); arms-crossed / pointing carry none.
              if (widget.traits.pose == 'club over shoulder' ||
                  widget.traits.pose == 'club in hand')
                Positioned(
                  right: w * 0.06,
                  top: widget.traits.pose == 'club over shoulder'
                      ? h * 0.08
                      : h * 0.30,
                  child: Transform.rotate(
                    angle: widget.traits.pose == 'club over shoulder'
                        ? -0.5
                        : 0.12,
                    child: _ClubMark(height: h * 0.52),
                  ),
                ),
              // Golf-ball head.
              Positioned(
                left: (w - headD) / 2,
                top: (h - shoulderH - headD) * 0.55,
                width: headD,
                height: headD,
                child: CustomPaint(
                  painter: _BallFacePainter(
                    facialHair: widget.traits.facialHair,
                    expression: widget.traits.expression,
                  ),
                ),
              ),
              // Cap dome + brim.
              Positioned(
                left: (w - headD) / 2 - 2,
                top: (h - shoulderH - headD) * 0.55 - headR * 0.06,
                width: headD + 4,
                height: headR * 0.92,
                child: _CapMark(
                  color: cap,
                  backwards: widget.traits.capStyle == 'backwards',
                ),
              ),
            ],
          ),
        );
      },
    );
  }
}

const Color _fallbackCap = Color(0xFF1B2A6B);
const Color _fallbackJersey = Color(0xFF1A1A1A);

Color _traitColor(String name, Color fallback) {
  switch (name.toLowerCase()) {
    case 'navy':
      return const Color(0xFF1B2A6B);
    case 'black':
      return const Color(0xFF1A1A1A);
    case 'teal':
      return const Color(0xFF0E7C7B);
    case 'green':
      return const Color(0xFF1E7A34);
    case 'red':
      return const Color(0xFFB42318);
    case 'white':
      return const Color(0xFFF5F5F5);
    case 'royal':
      return const Color(0xFF2545D3);
    case 'gold':
      return const Color(0xFFC9A227);
    case 'grey':
      return const Color(0xFF6B7280);
    default:
      return fallback;
  }
}

LinearGradient _backgroundGradient(String background) {
  switch (background.toLowerCase()) {
    case 'golf course':
      return const LinearGradient(
        begin: Alignment.topCenter,
        end: Alignment.bottomCenter,
        colors: [Color(0xFF14532D), Color(0xFF166534)],
      );
    case 'night sky':
      return const LinearGradient(
        begin: Alignment.topCenter,
        end: Alignment.bottomCenter,
        colors: [Color(0xFF0F172A), Color(0xFF1E293B)],
      );
    case 'sunset':
      return const LinearGradient(
        begin: Alignment.topCenter,
        end: Alignment.bottomCenter,
        colors: [Color(0xFF7C2D12), Color(0xFFC2410C), Color(0xFFF59E0B)],
      );
    case 'clubhouse':
      return const LinearGradient(
        begin: Alignment.topCenter,
        end: Alignment.bottomCenter,
        colors: [Color(0xFF3F2D20), Color(0xFF57534E)],
      );
    case 'stadium lights':
    default:
      return const LinearGradient(
        begin: Alignment.topCenter,
        end: Alignment.bottomCenter,
        colors: [Color(0xFF0B0F1A), Color(0xFF1C2733)],
      );
  }
}

/// Little light dots for the stadium / night backgrounds.
List<Widget> _backgroundLights(String background, double w, double h) {
  if (background.toLowerCase() != 'stadium lights' &&
      background.toLowerCase() != 'night sky') {
    return const [];
  }
  const spots = [
    (0.10, 0.10, 5.0),
    (0.20, 0.06, 4.0),
    (0.82, 0.08, 5.0),
    (0.90, 0.16, 4.0),
    (0.70, 0.05, 3.0),
  ];
  return [
    for (final (fx, fy, r) in spots)
      Positioned(
        left: w * fx,
        top: h * fy,
        child: Container(
          width: r * 2,
          height: r * 2,
          decoration: BoxDecoration(
            color: Colors.white.withAlpha(200),
            shape: BoxShape.circle,
            boxShadow: [
              BoxShadow(
                color: Colors.white.withAlpha(120),
                blurRadius: 8,
                spreadRadius: 2,
              ),
            ],
          ),
        ),
      ),
  ];
}

/// Cap dome with a brim: forwards = brim on the viewer's left,
/// backwards = brim on the viewer's right.
class _CapMark extends StatelessWidget {
  final Color color;
  final bool backwards;

  const _CapMark({required this.color, required this.backwards});

  @override
  Widget build(BuildContext context) {
    return Stack(
      clipBehavior: Clip.none,
      children: [
        Container(
          decoration: BoxDecoration(
            color: color,
            borderRadius: const BorderRadius.vertical(
              top: Radius.elliptical(200, 160),
            ),
            border: Border.all(color: Colors.black.withAlpha(60)),
          ),
        ),
        Positioned(
          bottom: 0,
          left: backwards ? null : -14,
          right: backwards ? -14 : null,
          child: Container(
            width: 26,
            height: 8,
            decoration: BoxDecoration(
              color: color,
              borderRadius: BorderRadius.circular(4),
              border: Border.all(color: Colors.black.withAlpha(60)),
            ),
          ),
        ),
      ],
    );
  }
}

/// Minimal golf club: shaft + head, drawn as plain boxes.
class _ClubMark extends StatelessWidget {
  final double height;

  const _ClubMark({required this.height});

  @override
  Widget build(BuildContext context) {
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        Container(
          width: 14,
          height: 12,
          decoration: BoxDecoration(
            color: const Color(0xFFC0C0C0),
            borderRadius: BorderRadius.circular(3),
            border: Border.all(color: Colors.black54),
          ),
        ),
        Container(
          width: 3,
          height: height - 12,
          color: const Color(0xFF9CA3AF),
        ),
      ],
    );
  }
}

/// Dimpled golf-ball head with eyes, mouth and facial hair per traits.
/// Drawn in a square canvas; the head is the inscribed circle.
class _BallFacePainter extends CustomPainter {
  final String facialHair;
  final String expression;

  _BallFacePainter({required this.facialHair, required this.expression});

  @override
  void paint(Canvas canvas, Size size) {
    final center = Offset(size.width / 2, size.height / 2);
    final r = size.width / 2;

    // Ball.
    final ballPaint = Paint()..color = const Color(0xFFF4F4F2);
    canvas.drawCircle(center, r, ballPaint);
    // Soft edge shading.
    final edgePaint = Paint()
      ..color = Colors.black.withAlpha(24)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.5;
    canvas.drawCircle(center, r - 1, edgePaint);

    // Dimples: staggered grid clipped to the ball.
    canvas.save();
    canvas.clipPath(
      Path()..addOval(Rect.fromCircle(center: center, radius: r)),
    );
    final dimplePaint = Paint()..color = Colors.black.withAlpha(16);
    final step = r * 0.32;
    var row = 0;
    for (var y = -r; y <= r; y += step, row++) {
      final xOffset = row.isEven ? 0.0 : step / 2;
      for (var x = -r + xOffset; x <= r; x += step) {
        canvas.drawCircle(center + Offset(x, y), r * 0.075, dimplePaint);
      }
    }
    canvas.restore();

    final dark = Paint()
      ..color = const Color(0xFF1F1F1F)
      ..style = PaintingStyle.fill;

    // Eyes.
    final eyeY = center.dy - r * 0.08;
    final eyeDX = r * 0.34;
    final eyeR = r * 0.11;
    if (expression.toLowerCase() == 'wink') {
      // Left eye open, right eye a line.
      canvas.drawCircle(Offset(center.dx - eyeDX, eyeY), eyeR, dark);
      final linePaint = Paint()
        ..color = const Color(0xFF1F1F1F)
        ..strokeWidth = r * 0.05
        ..strokeCap = StrokeCap.round;
      canvas.drawLine(
        Offset(center.dx + eyeDX - eyeR, eyeY),
        Offset(center.dx + eyeDX + eyeR, eyeY),
        linePaint,
      );
    } else {
      canvas.drawCircle(Offset(center.dx - eyeDX, eyeY), eyeR, dark);
      canvas.drawCircle(Offset(center.dx + eyeDX, eyeY), eyeR, dark);
    }
    // Eye highlights.
    final hiPaint = Paint()..color = Colors.white;
    canvas.drawCircle(
      Offset(center.dx - eyeDX + eyeR * 0.3, eyeY - eyeR * 0.3),
      eyeR * 0.3,
      hiPaint,
    );
    if (expression.toLowerCase() != 'wink') {
      canvas.drawCircle(
        Offset(center.dx + eyeDX + eyeR * 0.3, eyeY - eyeR * 0.3),
        eyeR * 0.3,
        hiPaint,
      );
    }

    final mouthY = center.dy + r * 0.32;
    final mouthPaint = Paint()
      ..color = const Color(0xFF1F1F1F)
      ..style = PaintingStyle.stroke
      ..strokeWidth = r * 0.06
      ..strokeCap = StrokeCap.round;
    switch (expression.toLowerCase()) {
      case 'focused':
        canvas.drawLine(
          Offset(center.dx - r * 0.22, mouthY),
          Offset(center.dx + r * 0.22, mouthY),
          mouthPaint,
        );
      case 'grin':
        canvas.drawArc(
          Rect.fromCircle(
            center: Offset(center.dx, mouthY - r * 0.08),
            radius: r * 0.34,
          ),
          0.15 * math.pi,
          0.7 * math.pi,
          false,
          mouthPaint,
        );
      case 'smile':
      default:
        canvas.drawArc(
          Rect.fromCircle(
            center: Offset(center.dx, mouthY - r * 0.12),
            radius: r * 0.3,
          ),
          0.2 * math.pi,
          0.6 * math.pi,
          false,
          mouthPaint,
        );
    }

    // Facial hair.
    final hair = Paint()..color = const Color(0xFF1F1F1F);
    final whiteMouth = Paint()
      ..color = Colors.white
      ..style = PaintingStyle.stroke
      ..strokeWidth = r * 0.06
      ..strokeCap = StrokeCap.round;
    switch (facialHair.toLowerCase()) {
      case 'mustache':
        canvas.drawRRect(
          RRect.fromRectAndRadius(
            Rect.fromCenter(
              center: Offset(center.dx, mouthY - r * 0.22),
              width: r * 0.62,
              height: r * 0.14,
            ),
            Radius.circular(r * 0.07),
          ),
          hair,
        );
      case 'goatee':
        canvas.drawCircle(Offset(center.dx, mouthY + r * 0.28), r * 0.30, hair);
        // Re-draw the mouth over the goatee so it stays visible.
        canvas.drawArc(
          Rect.fromCircle(
            center: Offset(center.dx, mouthY - r * 0.12),
            radius: r * 0.3,
          ),
          0.2 * math.pi,
          0.6 * math.pi,
          false,
          whiteMouth,
        );
      case 'full beard':
        final beardPath = Path()
          ..moveTo(center.dx - r * 0.78, center.dy + r * 0.05)
          ..quadraticBezierTo(
            center.dx - r * 0.9,
            center.dy + r * 0.85,
            center.dx,
            center.dy + r * 0.95,
          )
          ..quadraticBezierTo(
            center.dx + r * 0.9,
            center.dy + r * 0.85,
            center.dx + r * 0.78,
            center.dy + r * 0.05,
          )
          ..quadraticBezierTo(
            center.dx + r * 0.4,
            center.dy + r * 0.42,
            center.dx,
            center.dy + r * 0.42,
          )
          ..quadraticBezierTo(
            center.dx - r * 0.4,
            center.dy + r * 0.42,
            center.dx - r * 0.78,
            center.dy + r * 0.05,
          )
          ..close();
        canvas.drawPath(beardPath, hair);
        canvas.drawArc(
          Rect.fromCircle(
            center: Offset(center.dx, mouthY - r * 0.12),
            radius: r * 0.3,
          ),
          0.2 * math.pi,
          0.6 * math.pi,
          false,
          whiteMouth,
        );
      case 'clean shaven':
      default:
        break;
    }
  }

  @override
  bool shouldRepaint(covariant _BallFacePainter old) =>
      old.facialHair != facialHair || old.expression != expression;
}
