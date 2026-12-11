import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/physics.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart';

import '../models/models.dart';
import '../services/api_client.dart' show ApiException, friendlyApiMessage;
import 'trading_card.dart';

/// The glow colour a foil tier bursts with when a pack opens
/// (Cayden, 2026-12-10 18:20 MST): no glow for no foil, then green,
/// blue, purple and gold going up the tiers. Null = tier 0 (no foil),
/// no glow at all — the reveal is deliberately plain.
///
/// The glow is the early tell: it washes over the pack as the card
/// slides out, before the card face is readable, so you know what
/// you pulled from the colour alone.
Color? packOpeningGlowColor(int foilTier) {
  switch (foilTier) {
    case 1:
      return const Color(0xFF22C55E); // Tier 1 — green
    case 2:
      return const Color(0xFF3B82F6); // Tier 2 golf-ball border — blue
    case 3:
      return const Color(0xFFA855F7); // Tier 3 rainbow — purple
    case 4:
      return const Color(0xFFEAB308); // Tier 4 gold — gold
    default:
      return null;
  }
}

/// Tier name shown under the revealed card. Empty for tier 0 — a
/// no-foil pull gets no label, just the card.
String packOpeningTierLabel(int foilTier) {
  switch (foilTier) {
    case 1:
      return 'Tier 1 · Glossy Shine';
    case 2:
      return 'Tier 2 · Golf Ball Border';
    case 3:
      return 'Tier 3 · Full Art Rainbow Foil';
    case 4:
      return 'Tier 4 · Purple & Gold Foil';
    default:
      return '';
  }
}

/// One pack's artwork: gradient body, seal strip across the top,
/// icon + name. The seal strip is where the slice happens (see
/// [PackOpening]). The design is derived from the pack tier's
/// colour (Cayden, 2026-12-10 23:01 MST) — the server owns the
/// tier colours, the app just darkens one end of the gradient.
class _PackDesign {
  final String name;
  final List<Color> gradient;
  final IconData icon;

  const _PackDesign(this.name, this.gradient, this.icon);
}

Color _darken(Color c, double amount) {
  final hsl = HSLColor.fromColor(c);
  return hsl
      .withLightness((hsl.lightness - amount).clamp(0.0, 1.0))
      .toColor();
}

IconData _iconForTier(String id) {
  switch (id) {
    case 'rough':
      return Icons.terrain;
    case 'fairway':
      return Icons.flag;
    case 'green':
      return Icons.sports_golf;
    case 'ace':
      return Icons.emoji_events;
    case 'bunker':
    default:
      return Icons.wb_sunny;
  }
}

_PackDesign _designForTier(PackTier tier) {
  final colour = Color(tier.colour);
  return _PackDesign(
      tier.name, [_darken(colour, 0.28), colour], _iconForTier(tier.id));
}

/// The coloured glow that bursts around the pack as the card comes
/// out. Public so widget tests can find it by type and assert the
/// colour matches the card's foil tier.
class PackGlow extends StatelessWidget {
  final Color color;
  final double opacity;

  const PackGlow({super.key, required this.color, required this.opacity});

  @override
  Widget build(BuildContext context) {
    return IgnorePointer(
      child: Opacity(
        opacity: opacity.clamp(0.0, 1.0),
        child: Container(
          decoration: BoxDecoration(
            gradient: RadialGradient(
              center: Alignment.center,
              radius: 0.5,
              colors: [
                color.withAlpha(200),
                color.withAlpha(70),
                Colors.transparent,
              ],
              stops: const [0.0, 0.45, 1.0],
            ),
          ),
        ),
      ),
    );
  }
}

/// Design size of one pack. Everything pack-related is drawn in these
/// coordinates and scaled to the stage, so the art, the torn edge and
/// the slit always line up.
const double _dw = 300;
const double _dh = 380;
const double _seal = 56;

const List<double> _jag = [0, 2.2, -1.6, 1.4, -2.4, 0.8, -0.6, 2.0, -1.2, 1.6];

double _tornY(int i) => _seal + _jag[i % _jag.length];

/// Clips the pack at the torn seal line: [top] keeps the seal piece,
/// otherwise the wrapper body.
class _TornClipper extends CustomClipper<Path> {
  final bool top;
  const _TornClipper(this.top);

  @override
  Path getClip(Size size) {
    const n = 20;
    final p = Path();
    if (top) {
      p.moveTo(0, -40);
      p.lineTo(_dw, -40);
      for (var i = n; i >= 0; i--) {
        p.lineTo(_dw * i / n, _tornY(i));
      }
    } else {
      p.moveTo(0, _tornY(0));
      for (var i = 1; i <= n; i++) {
        p.lineTo(_dw * i / n, _tornY(i));
      }
      p.lineTo(_dw, _dh + 40);
      p.lineTo(0, _dh + 40);
    }
    p.close();
    return p;
  }

  @override
  bool shouldReclip(covariant _TornClipper old) => old.top != top;
}

/// One pack's artwork at design size: gradient body, seal strip across
/// the top, icon + name. The drop shadow is drawn separately (a clip
/// would cut it off). [dim] darkens neighbours in the carousel.
class _PackArt extends StatelessWidget {
  final _PackDesign design;
  final double dim;
  final double hint;

  const _PackArt({required this.design, this.dim = 0, this.hint = 0});

  @override
  Widget build(BuildContext context) {
    return Container(
      width: _dw,
      height: _dh,
      foregroundDecoration: dim <= 0
          ? null
          : BoxDecoration(
              borderRadius: BorderRadius.circular(14),
              color: Colors.black.withAlpha((dim * 255).round().clamp(0, 255)),
            ),
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(14),
        gradient: LinearGradient(
          colors: design.gradient,
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
        ),
        border: Border.all(color: Colors.white.withAlpha(110), width: 1),
      ),
      child: Column(
        children: [
          Container(
            height: _seal,
            decoration: BoxDecoration(
              color: Colors.black.withAlpha(70),
              borderRadius: const BorderRadius.only(
                topLeft: Radius.circular(14),
                topRight: Radius.circular(14),
              ),
            ),
            child: Row(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                const Icon(Icons.content_cut, color: Colors.white70, size: 20),
                if (hint > 0.01) ...[
                  const SizedBox(width: 6),
                  Opacity(
                    opacity: hint.clamp(0.0, 1.0),
                    child: const Text(
                      'Swipe across to open',
                      style: TextStyle(
                          color: Colors.white,
                          fontWeight: FontWeight.bold,
                          fontSize: 13),
                    ),
                  ),
                ],
              ],
            ),
          ),
          Expanded(
            child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                Icon(design.icon, color: Colors.white, size: 44),
                const SizedBox(height: 8),
                const Text(
                  'GGA',
                  style: TextStyle(
                    color: Colors.white,
                    fontSize: 26,
                    fontWeight: FontWeight.w900,
                    letterSpacing: 4,
                    shadows: [
                      Shadow(
                          color: Colors.black54,
                          blurRadius: 4,
                          offset: Offset(0, 2)),
                    ],
                  ),
                ),
                const SizedBox(height: 4),
                Text(
                  design.name.toUpperCase(),
                  style: const TextStyle(
                    color: Colors.white,
                    fontSize: 13,
                    fontWeight: FontWeight.bold,
                    letterSpacing: 2,
                  ),
                ),
                const SizedBox(height: 4),
                const Text(
                  '1 CARD INSIDE',
                  style: TextStyle(color: Colors.white70, fontSize: 10),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// The bright cut edge that grows with the finger. [p] 0..1 is how
/// much of the seal is torn, [dir] the drag direction (+1 = from the
/// left edge).
class _SlitPainter extends CustomPainter {
  final double p;
  final int dir;
  const _SlitPainter(this.p, this.dir);

  @override
  void paint(Canvas canvas, Size size) {
    if (p <= 0.002) return;
    final x0 = dir >= 0 ? 0.0 : _dw;
    final sgn = dir >= 0 ? 1.0 : -1.0;
    final head = x0 + sgn * p * _dw;
    final path = Path()..moveTo(x0, _seal);
    final steps = (p * 30).ceil().clamp(1, 30);
    for (var i = 1; i <= steps; i++) {
      final x = x0 + sgn * p * _dw * i / steps;
      final y = _seal + (i == steps ? 0 : _jag[i % _jag.length] * 0.8);
      path.lineTo(x, y);
    }
    final gap = 2.5 + 5 * p;
    canvas.drawPath(
        path,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = gap + 8
          ..color = Colors.white.withAlpha(120)
          ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 6));
    canvas.drawPath(
        path,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = gap
          ..color = Colors.black.withAlpha(170));
    canvas.drawPath(
        path,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 1.6
          ..strokeCap = StrokeCap.round
          ..color = Colors.white);
    canvas.drawCircle(
        Offset(head, _seal),
        16,
        Paint()
          ..shader = RadialGradient(colors: [
            Colors.white,
            Colors.white.withAlpha(0),
          ]).createShader(Rect.fromCircle(center: Offset(head, _seal), radius: 16)));
  }

  @override
  bool shouldRepaint(covariant _SlitPainter old) =>
      old.p != p || old.dir != dir;
}

/// The opened mouth of the wrapper: a dark cavity with a light slit
/// that breathes while the roll is pending.
class _MouthPainter extends CustomPainter {
  final double open; // 0..1
  final double breath; // 0..1
  final Color tint;
  const _MouthPainter(this.open, this.breath, this.tint);

  @override
  void paint(Canvas canvas, Size size) {
    if (open <= 0.001) return;
    const y = _seal;
    final h = 18 * open;
    final cavity = Path()
      ..moveTo(10, y + 2)
      ..quadraticBezierTo(_dw / 2, y - h * 2, _dw - 10, y + 2)
      ..close();
    canvas.drawPath(
        cavity,
        Paint()
          ..shader = LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: [
              const Color(0xFF05060A),
              Color.lerp(const Color(0xFF05060A), tint, 0.55)!,
            ],
          ).createShader(Rect.fromLTWH(0, y - h, _dw, h + 4)));
    final a = open * (0.55 + 0.45 * breath);
    final cone = Rect.fromLTWH(14, y - 70 * open, _dw - 28, 70 * open);
    canvas.drawRect(
        cone,
        Paint()
          ..shader = LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: [
              tint.withAlpha(0),
              Colors.white.withAlpha((90 * a).round()),
            ],
          ).createShader(cone));
    canvas.drawLine(
        const Offset(12, y + 1),
        const Offset(_dw - 12, y + 1),
        Paint()
          ..strokeWidth = 4
          ..color = Colors.white.withAlpha((255 * a).round())
          ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 4));
  }

  @override
  bool shouldRepaint(covariant _MouthPainter old) =>
      old.open != open || old.breath != breath || old.tint != tint;
}

/// A few slow twinkles around a high-tier card (Tiers 3 and 4 only).
class _SparklePainter extends CustomPainter {
  final Color color;
  final int count;
  final double t; // 0..1 loop
  final double strength;
  const _SparklePainter(this.color, this.count, this.t, this.strength);

  @override
  void paint(Canvas canvas, Size size) {
    if (strength <= 0.01) return;
    for (var i = 0; i < count; i++) {
      final r = math.Random(i * 97 + 13);
      final side = r.nextInt(4);
      final u = r.nextDouble();
      final off = 0.02 + r.nextDouble() * 0.1;
      double x, y;
      switch (side) {
        case 0:
          x = u * size.width;
          y = -off * size.height;
        case 1:
          x = u * size.width;
          y = (1 + off) * size.height;
        case 2:
          x = -off * size.width;
          y = u * size.height;
        default:
          x = (1 + off) * size.width;
          y = u * size.height;
      }
      final phase = (t + r.nextDouble()) % 1.0;
      final a = math.max(0.0, math.sin(phase * math.pi)) * strength;
      if (a < 0.02) continue;
      final s = 3 + 5 * r.nextDouble();
      final paint = Paint()
        ..color = Color.lerp(color, Colors.white, 0.6)!
            .withAlpha((220 * a).round())
        ..strokeWidth = 1.4
        ..strokeCap = StrokeCap.round;
      canvas.drawLine(Offset(x - s, y), Offset(x + s, y), paint);
      canvas.drawLine(Offset(x, y - s), Offset(x, y + s), paint);
    }
  }

  @override
  bool shouldRepaint(covariant _SparklePainter old) =>
      old.t != t || old.strength != strength || old.color != color;
}

/// Stage geometry: one set of coordinates for every phase.
class _Geo {
  final double w, h, topH, bottomH, cardW, cardH, cx, cy, k;
  const _Geo._(this.w, this.h, this.topH, this.bottomH, this.cardW,
      this.cardH, this.cx, this.cy, this.k);

  factory _Geo(double w, double h) {
    final topH = h < 620 ? 64.0 : 84.0;
    final bottomH = h < 620 ? 120.0 : 156.0;
    final avail = h - topH - bottomH;
    final cardW =
        math.max(140.0, math.min(300.0, math.min(w - 48, avail / 1.5)));
    final packW = math.min(cardW, w * 0.72);
    return _Geo._(w, h, topH, bottomH, cardW, cardW * 1.5, w / 2,
        topH + avail / 2, packW / _dw);
  }
}

Matrix4 _pose(double dx, double dy, double rot, double scale) =>
    Matrix4.translationValues(dx, dy, 0)
      ..multiply(Matrix4.rotationZ(rot))
      ..multiply(Matrix4.diagonal3Values(scale, scale, 1));

void _haptic(Future<void> Function() f) {
  try {
    unawaited(f().catchError((_) {}));
  } catch (_) {}
}

/// Overall reveal timeline, in seconds of "reveal clock".
const double _emergeEnd = 1.15;
const double _holdEnd = 2.55;
const double _flipEnd = 3.45;

/// Slight overshoot, soft settle.
const Curve _emergeCurve = Cubic(0.45, 0.0, 0.25, 1.1);

double _smooth(double v) {
  final t = v.clamp(0.0, 1.0);
  return t * t * (3 - 2 * t);
}

enum _PackPhase {
  pickTier,
  carousel,
  slicing,
  rolling,
  rollFailed,
  reveal,
  revealed,
}

/// One continuous stage (see the polish pass, 2026-12-11): the pack,
/// the tear, the roll wait, the card emerging, the flip and the final
/// interactive card all share one coordinate system, so nothing
/// teleports between phases.
///
/// Interactive pack opening (Cayden, 2026-12-10 18:20 + 20:03 MST,
/// pack tiers 2026-12-10 23:01 + 23:04 MST).
///
/// Flow: [pickTier] (paid re-pulls only — when more than one tier is
/// available) -> [carousel]: five IDENTICAL packs of the chosen tier,
/// swipe through and tap one -> [slicing]: drag a finger across the
/// TOP of the pack (the seal) to slice it open -> [rolling]: the
/// re-pull is rolled server-side with the pack tier's odds
/// multiplier (mint openings skip this — the card was already rolled
/// at mint) -> [revealBack]: the card slides out card-BACK first
/// with a glow in the foil tier's colour, tap to speed up -> [flip]:
/// the card flips to the front -> [revealed]: the full card with a
/// Done button.
///
/// The glow is the early tell (green / blue / purple / gold for
/// Tiers 1–4; no glow for no foil) — it washes over the pack as the
/// card comes out, before the card face is readable. The pack choice
/// is COSMETIC ONLY: every pack in the carousel is the same tier and
/// reveals the same card — picking one never changes the odds.
///
/// New members and free re-pulls always open the free BUNKER pack
/// (regular odds, no picker). Backing out (system back) before the
/// slice leaves the card untouched — a re-pull is only consumed when
/// the roll succeeds, and a mint card simply shows the pack again
/// next visit. [onRevealComplete] fires exactly once when the flip
/// finishes and the full card is shown, and [onDone] fires for Done
/// / Skip. The parent owns what "done" means.
class PackOpening extends StatefulWidget {
  final TradingCard card;

  /// Fetches generated portrait bytes for the card's `avatar_url`
  /// (see [PortraitFetcher]). Null when the caller can't fetch.
  final PortraitFetcher? portraitFetcher;

  /// The pack tier to open when there is no picker (new members
  /// and free re-pulls always get Bunker).
  final PackTier packTier;

  /// Tiers the player can choose from (paid re-pulls only). When
  /// more than one is given, a picker shows first; otherwise the
  /// pack opens straight from [packTier].
  final List<PackTier> availableTiers;

  /// The re-pull's base price in Wallet credits
  /// (CARD_REPULL_COST_CREDITS) — the picker shows baseCost +
  /// tier.cost per tier. 0 for mint / first-view openings.
  final int baseCost;

  /// True when a free grant covers this opening. The picker then
  /// shows every tier as Free, even if prices are set later (only
  /// Cayden currently gets a picker on a free re-pull).
  final bool freeOpening;

  /// Rolls the card for a re-pull (called with the chosen tier id
  /// when the slice completes; the returned card is the one
  /// revealed). Null for mint / first-view openings — the card was
  /// already rolled at mint, so the reveal is pure ceremony and no
  /// call is made.
  final Future<TradingCard> Function(String tierId)? rollCard;

  /// Fired exactly once, when the flip finishes and the full card
  /// is shown — with the revealed card (for a re-pull, the
  /// re-pulled card, so the caller can show it without refetching).
  final ValueChanged<TradingCard>? onRevealComplete;

  /// Fired when the user taps Done (after the reveal) or Skip (on
  /// the pack-select screens).
  final VoidCallback? onDone;

  const PackOpening({
    super.key,
    required this.card,
    this.portraitFetcher,
    required this.packTier,
    this.availableTiers = const [],
    this.baseCost = 0,
    this.freeOpening = false,
    this.rollCard,
    this.onRevealComplete,
    this.onDone,
  });

  @override
  State<PackOpening> createState() => _PackOpeningState();
}


class _PackOpeningState extends State<PackOpening>
    with TickerProviderStateMixin {
  late _PackPhase _phase;
  late PackTier _selectedTier;
  int _selected = 0;

  TradingCard? _revealedCard;
  String? _rollError;
  bool _openDone = false;
  bool _revealNotified = false;
  bool _reduce = false;
  int _rollToken = 0;

  // Slice gesture state.
  int _sliceDir = 0;
  double _travel = 0;

  // Carousel position in pages (unbounded so a spring can drive it).
  late final AnimationController _pageC =
      AnimationController.unbounded(vsync: this, value: 0);
  late final AnimationController _introC = AnimationController(
      vsync: this, duration: const Duration(milliseconds: 450));
  late final AnimationController _selectC = AnimationController(
      vsync: this, duration: const Duration(milliseconds: 550));
  // Tear progress 0..1 (the value IS the progress).
  late final AnimationController _sliceC = AnimationController(
      vsync: this, duration: const Duration(milliseconds: 380));
  late final AnimationController _openC = AnimationController(
      vsync: this, duration: const Duration(milliseconds: 650))
    ..addStatusListener((s) {
      if (s == AnimationStatus.completed) {
        _openDone = true;
        _maybeEmerge();
      }
    });
  late final AnimationController _breathC = AnimationController(
      vsync: this, duration: const Duration(milliseconds: 1700));
  late final AnimationController _pulseC = AnimationController(
      vsync: this, duration: const Duration(milliseconds: 1800));
  late final AnimationController _handoffC = AnimationController(
      vsync: this, duration: const Duration(milliseconds: 300));
  late final AnimationController _uiC = AnimationController(
      vsync: this, duration: const Duration(milliseconds: 600));

  // Reveal clock: one timeline for emerge -> hold -> flip, advanced by
  // a ticker at a speed that eases up when the user taps.
  late final Ticker _ticker = createTicker(_onTick);
  final ValueNotifier<double> _clock = ValueNotifier<double>(0);
  Duration _lastElapsed = Duration.zero;
  double _speed = 1;
  double _speedTarget = 1;

  Widget? _backFace;
  Widget? _frontFace;

  @override
  void initState() {
    super.initState();
    _selectedTier = widget.packTier;
    if (widget.availableTiers.length > 1) {
      _phase = _PackPhase.pickTier;
    } else {
      _phase = _PackPhase.carousel;
      _introC.forward();
    }
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _reduce = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
  }

  @override
  void dispose() {
    _ticker.dispose();
    _clock.dispose();
    _pageC.dispose();
    _introC.dispose();
    _selectC.dispose();
    _sliceC.dispose();
    _openC.dispose();
    _breathC.dispose();
    _pulseC.dispose();
    _handoffC.dispose();
    _uiC.dispose();
    super.dispose();
  }

  // ---------------------------------------------------------------
  // Flow

  void _pickTier(PackTier tier) {
    setState(() {
      _selectedTier = tier;
      _phase = _PackPhase.carousel;
    });
    _pageC.value = 0;
    _introC.forward(from: 0);
  }

  void _selectPack(int index) {
    if (_phase != _PackPhase.carousel) return;
    _pageC.stop();
    _haptic(HapticFeedback.selectionClick);
    setState(() {
      _selected = index;
      _sliceC.value = 0;
      _sliceDir = 0;
      _phase = _PackPhase.slicing;
    });
    _selectC.duration = Duration(milliseconds: _reduce ? 120 : 550);
    _selectC.forward(from: 0);
  }

  void _backToPacks() {
    _openC.value = 0;
    _openDone = false;
    _breathC.stop();
    _rollToken++;
    setState(() {
      _sliceC.value = 0;
      _phase = _PackPhase.carousel;
    });
    _selectC.reverse();
  }

  void _retry() {
    _openDone = false;
    _rollToken++;
    setState(() {
      _sliceC.value = 0;
      _sliceDir = 0;
      _phase = _PackPhase.slicing;
    });
    _breathC.stop();
    _openC.reverse();
  }

  /// The slice finished. The seal lifts away and the roll starts
  /// (re-pull only — mint openings reveal the already-rolled card
  /// with no call). The pack stays on stage until both the opening
  /// and the roll are done, then the card emerges. A failed roll
  /// shows the error and lets the player slice again — nothing is
  /// consumed, because the server only consumes a re-pull on success.
  void _onSliceComplete() {
    if (_phase != _PackPhase.slicing) return;
    _sliceC.value = 1;
    _haptic(HapticFeedback.mediumImpact);
    _openDone = false;
    _revealedCard = null;
    setState(() => _phase = _PackPhase.rolling);
    _openC.duration = Duration(milliseconds: _reduce ? 150 : 650);
    _openC.forward(from: 0);
    if (!_reduce) _breathC.repeat(reverse: true);
    final roll = widget.rollCard;
    if (roll == null) {
      _revealedCard = widget.card;
      return;
    }
    _doRoll(roll);
  }

  Future<void> _doRoll(Future<TradingCard> Function(String) roll) async {
    final token = ++_rollToken;
    try {
      final card = await roll(_selectedTier.id);
      if (!mounted || token != _rollToken) return;
      _revealedCard = card;
      _maybeEmerge();
    } catch (e) {
      if (!mounted || token != _rollToken) return;
      final message = e is ApiException
          ? friendlyApiMessage(e)
          : 'Could not open the pack — try again.';
      _breathC.stop();
      setState(() {
        _rollError = message;
        _phase = _PackPhase.rollFailed;
      });
    }
  }

  void _maybeEmerge() {
    if (!mounted) return;
    if (_phase != _PackPhase.rolling) return;
    if (!_openDone || _revealedCard == null) return;
    final card = _revealedCard!;
    _backFace = RepaintBoundary(
      child: StaticCardFace(
        key: const Key('pack-card-back'),
        card: card,
        front: false,
        width: _lastGeo?.cardW ?? 300,
        height: _lastGeo?.cardH ?? 450,
      ),
    );
    _frontFace = RepaintBoundary(
      child: StaticCardFace(
        key: const Key('pack-card-front'),
        card: card,
        front: true,
        width: _lastGeo?.cardW ?? 300,
        height: _lastGeo?.cardH ?? 450,
        portraitFetcher: widget.portraitFetcher,
      ),
    );
    _breathC.stop();
    _clock.value = 0;
    _speed = _reduce ? 3 : 1;
    _speedTarget = _speed;
    _lastElapsed = Duration.zero;
    setState(() => _phase = _PackPhase.reveal);
    _ticker.start();
    if (packOpeningGlowColor(card.foilTier) != null && !_reduce) {
      _pulseC.repeat(reverse: true);
    }
  }

  void _onTick(Duration elapsed) {
    final dt = ((elapsed - _lastElapsed).inMicroseconds / 1e6).clamp(0.0, 0.25);
    _lastElapsed = elapsed;
    final target = _clock.value >= _holdEnd
        ? math.min(_speedTarget, 1.6)
        : _speedTarget;
    _speed += (target - _speed) * math.min(1.0, dt * 10);
    final next = _clock.value + dt * _speed;
    if (next >= _flipEnd) {
      _clock.value = _flipEnd;
      _ticker.stop();
      _finishReveal();
      return;
    }
    _clock.value = next;
  }

  /// Tapping speeds the sequence up smoothly — the clock keeps its
  /// position and only its rate changes, so nothing snaps.
  void _speedUp() {
    _speedTarget = _reduce ? 5 : 3;
  }

  void _finishReveal() {
    if (_revealNotified) return;
    _revealNotified = true;
    _pulseC.stop();
    _haptic(HapticFeedback.lightImpact);
    setState(() => _phase = _PackPhase.revealed);
    _handoffC.forward(from: 0);
    _uiC.forward(from: 0);
    widget.onRevealComplete?.call(_revealedCard ?? widget.card);
  }

  // ---------------------------------------------------------------
  // Slice gesture

  void _sliceStart(DragStartDetails d) {
    if (_phase != _PackPhase.slicing) return;
    _sliceC.stop();
    _sliceDir = 0;
    _travel = _sliceC.value * 0.55 * _dw * (_lastGeo?.k ?? 1);
  }

  void _sliceUpdate(DragUpdateDetails d, double packW) {
    if (_phase != _PackPhase.slicing) return;
    final dx = d.delta.dx;
    if (_sliceDir == 0 && dx != 0) _sliceDir = dx > 0 ? 1 : -1;
    _travel += dx.abs();
    // Completion is based on actual drag travel (the original 55% of
    // the seal width), never finger position alone: a short drag that
    // merely starts near an edge must not consume a re-pull.
    final p = math.max(_sliceC.value, _travel / (0.55 * packW)).clamp(0.0, 1.0);
    _sliceC.value = p;
    if (p >= 1) _onSliceComplete();
  }

  void _sliceEnd() {
    if (_phase != _PackPhase.slicing) return;
    if (_sliceC.value < 1) {
      _sliceC.animateTo(0, curve: Curves.easeOutCubic);
    }
  }

  // ---------------------------------------------------------------
  // Build

  _Geo? _lastGeo;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, box) {
      final w = box.maxWidth;
      final h = box.hasBoundedHeight
          ? box.maxHeight
          : math.max(560.0, MediaQuery.sizeOf(context).height * 0.85);
      final g = _Geo(w, h);
      _lastGeo = g;
      return SizedBox(
        width: w,
        height: h,
        child: DefaultTextStyle.merge(
          style: const TextStyle(color: Colors.white),
          child: ClipRect(
            child: Stack(
              clipBehavior: Clip.none,
              children: [
                const Positioned.fill(child: _StageBackdrop()),
                if (_phase == _PackPhase.pickTier)
                  Positioned.fill(child: _buildPickTier())
                else ...[
                  ..._buildStage(g),
                  _buildHeader(g),
                  ..._buildChrome(g),
                ],
              ],
            ),
          ),
        ),
      );
    });
  }

  // -------- Header & chrome

  Widget _buildHeader(_Geo g) {
    String title = '';
    String sub = '';
    Color? color;
    switch (_phase) {
      case _PackPhase.carousel:
        title = 'Pick a pack';
        sub = 'Five identical ${_selectedTier.name} packs — your card '
            'is already inside, whichever one you grab.';
      case _PackPhase.slicing:
        title = 'Slice it open';
        sub = 'Drag your finger across the top of the pack to tear the seal.';
      case _PackPhase.rolling:
        sub = 'Opening your pack…';
      case _PackPhase.revealed:
        final c = _revealedCard ?? widget.card;
        title = packOpeningTierLabel(c.foilTier);
        color = packOpeningGlowColor(c.foilTier);
      default:
        break;
    }
    return Positioned(
      left: 20,
      right: 20,
      top: 8,
      height: g.topH - 8,
      child: AnimatedSwitcher(
        duration: Duration(milliseconds: _reduce ? 0 : 300),
        child: FittedBox(
          key: ValueKey('$title|$sub'),
          fit: BoxFit.scaleDown,
          child: SizedBox(
            width: g.w - 40,
            child: Column(
          mainAxisSize: MainAxisSize.min,
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            if (title.isNotEmpty)
              Text(
                title,
                textAlign: TextAlign.center,
                style: TextStyle(
                    fontSize: _phase == _PackPhase.revealed ? 20 : 24,
                    fontWeight: FontWeight.bold,
                    color: color ?? Colors.white),
              ),
            if (title.isNotEmpty && sub.isNotEmpty) const SizedBox(height: 4),
            if (sub.isNotEmpty)
              Text(
                sub,
                textAlign: TextAlign.center,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(color: Colors.white60, fontSize: 13),
              ),
          ],
        ),
          ),
        ),
      ),
    );
  }

  List<Widget> _buildChrome(_Geo g) {
    final bottom = g.h - g.bottomH;
    Widget pos(Widget child) => Positioned(
        left: 0, right: 0, bottom: 0, height: g.bottomH, child: child);
    switch (_phase) {
      case _PackPhase.carousel:
      case _PackPhase.slicing:
        return [
          pos(AnimatedBuilder(
            animation: Listenable.merge([_selectC, _pageC, _introC]),
            builder: (context, _) {
              final inCarousel = _phase == _PackPhase.carousel;
              final e = Curves.easeInOutCubic.transform(_selectC.value);
              final carouselOpacity =
                  (inCarousel ? 1 - e : 0.0) * _introC.value;
              final sliceOpacity = inCarousel ? 0.0 : e;
              final page = _pageC.value.round().clamp(0, 4) + 1;
              return Stack(
                children: [
                  Opacity(
                    opacity: carouselOpacity.clamp(0.0, 1.0),
                    child: IgnorePointer(
                      ignoring: !inCarousel,
                      child: Column(
                        mainAxisAlignment: MainAxisAlignment.end,
                        children: [
                          Text('Pack $page of 5',
                              style: const TextStyle(
                                  color: Colors.white54, fontSize: 13)),
                          if (widget.availableTiers.length > 1)
                            TextButton(
                              key: const Key('pack-back-to-tiers'),
                              style: _linkStyle,
                              onPressed: () => setState(
                                  () => _phase = _PackPhase.pickTier),
                              child: const Text('← Choose a different pack'),
                            ),
                          TextButton(
                            key: const Key('pack-skip'),
                            style: _linkStyle,
                            onPressed: () => widget.onDone?.call(),
                            child: const Text('Skip the pack opening'),
                          ),
                          const SizedBox(height: 8),
                        ],
                      ),
                    ),
                  ),
                  if (!inCarousel)
                    Opacity(
                      opacity: sliceOpacity.clamp(0.0, 1.0),
                      child: Align(
                        alignment: Alignment.bottomCenter,
                        child: Padding(
                          padding: const EdgeInsets.only(bottom: 16),
                          child: TextButton(
                            key: const Key('pack-back-to-packs'),
                            style: _linkStyle,
                            onPressed: _backToPacks,
                            child: const Text('← Choose a different pack'),
                          ),
                        ),
                      ),
                    ),
                ],
              );
            },
          )),
        ];
      case _PackPhase.reveal:
        return [
          pos(ValueListenableBuilder<double>(
            valueListenable: _clock,
            builder: (context, c, _) {
              final show = c < _holdEnd && _speedTarget <= 1;
              return AnimatedOpacity(
                duration: const Duration(milliseconds: 250),
                opacity: show ? 1 : 0,
                child: const Align(
                  alignment: Alignment.bottomCenter,
                  child: Padding(
                    padding: EdgeInsets.only(bottom: 28),
                    child: Text('Tap to speed up',
                        style:
                            TextStyle(color: Colors.white54, fontSize: 14)),
                  ),
                ),
              );
            },
          )),
        ];
      case _PackPhase.revealed:
        return [
          Positioned(
            left: 0,
            right: 0,
            top: bottom + 4,
            height: g.bottomH - 4,
            child: AnimatedBuilder(
              animation: _uiC,
              builder: (context, child) {
                final t = Curves.easeOutCubic
                    .transform(Interval(0.3, 1).transform(_uiC.value));
                return Opacity(
                  opacity: t,
                  child: Transform.translate(
                      offset: Offset(0, 14 * (1 - t)), child: child),
                );
              },
              child: Align(
                alignment: Alignment.bottomCenter,
                child: Padding(
                  padding: const EdgeInsets.only(bottom: 14),
                  child: FilledButton(
                    key: const Key('pack-done'),
                    onPressed: () => widget.onDone?.call(),
                    child: const Text('View my card'),
                  ),
                ),
              ),
            ),
          ),
        ];
      case _PackPhase.rollFailed:
        return [
          Positioned(
            left: 24,
            right: 24,
            top: g.topH,
            bottom: g.bottomH,
            child: Center(
              child: Container(
                padding: const EdgeInsets.all(18),
                decoration: BoxDecoration(
                  color: Colors.black.withAlpha(210),
                  borderRadius: BorderRadius.circular(16),
                  border: Border.all(color: Colors.white24),
                ),
                child: SingleChildScrollView(
                  child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    const Icon(Icons.error_outline,
                        size: 36, color: Colors.redAccent),
                    const SizedBox(height: 10),
                    Text(
                      _rollError ?? 'Could not open the pack — try again.',
                      textAlign: TextAlign.center,
                      style: const TextStyle(fontSize: 15),
                    ),
                    const SizedBox(height: 12),
                    FilledButton(
                      key: const Key('pack-retry'),
                      onPressed: _retry,
                      child: const Text('Try again'),
                    ),
                    TextButton(
                      key: const Key('pack-back-to-packs'),
                      style: _linkStyle,
                      onPressed: _backToPacks,
                      child: const Text('← Back to packs'),
                    ),
                  ],
                  ),
                ),
              ),
            ),
          ),
        ];
      default:
        return const [];
    }
  }

  static final ButtonStyle _linkStyle = TextButton.styleFrom(
    foregroundColor: Colors.white70,
    visualDensity: VisualDensity.compact,
  );

  // -------- Tier picker

  Widget _buildPickTier() {
    return SingleChildScrollView(
      padding: const EdgeInsets.fromLTRB(20, 16, 20, 24),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Text(
            'Choose your pack',
            textAlign: TextAlign.center,
            style: TextStyle(fontSize: 24, fontWeight: FontWeight.bold),
          ),
          const SizedBox(height: 6),
          Text(
            _pickerSubtitle,
            textAlign: TextAlign.center,
            style: const TextStyle(color: Colors.white60, fontSize: 14),
          ),
          const SizedBox(height: 20),
          ...widget.availableTiers.map((tier) {
            final colour = Color(tier.colour);
            return Padding(
              padding: const EdgeInsets.only(bottom: 12),
              child: InkWell(
                key: Key('pack-tier-${tier.id}'),
                onTap: () => _pickTier(tier),
                borderRadius: BorderRadius.circular(12),
                child: Container(
                  padding: const EdgeInsets.symmetric(
                      horizontal: 16, vertical: 14),
                  decoration: BoxDecoration(
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: colour, width: 2),
                    color: colour.withAlpha(34),
                  ),
                  child: Row(
                    children: [
                      Container(
                        width: 28,
                        height: 28,
                        decoration:
                            BoxDecoration(color: colour, shape: BoxShape.circle),
                        child: Icon(_iconForTier(tier.id),
                            color: Colors.white, size: 16),
                      ),
                      const SizedBox(width: 12),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(tier.name,
                                style: const TextStyle(
                                    fontSize: 17,
                                    fontWeight: FontWeight.bold)),
                            Text(tier.oddsLabel,
                                style: const TextStyle(
                                    color: Colors.white60, fontSize: 13)),
                          ],
                        ),
                      ),
                      Text(_priceLabel(tier),
                          style: const TextStyle(
                              fontSize: 15, fontWeight: FontWeight.bold)),
                    ],
                  ),
                ),
              ),
            );
          }),
          const SizedBox(height: 8),
          Center(
            child: TextButton(
              key: const Key('pack-skip'),
              style: _linkStyle,
              onPressed: () => widget.onDone?.call(),
              child: const Text('Not now'),
            ),
          ),
        ],
      ),
    );
  }

  int _tierPrice(PackTier tier) =>
      widget.freeOpening ? 0 : widget.baseCost + tier.costCredits;

  String get _pickerSubtitle {
    final prices = widget.availableTiers.map(_tierPrice).toSet();
    return prices.length > 1
        ? 'Higher tiers cost more — and give you better foil odds.'
        : 'Higher tiers give you better foil odds.';
  }

  String _priceLabel(PackTier tier) {
    final price = _tierPrice(tier);
    return price <= 0 ? 'Free' : '$price credits';
  }

  // -------- The stage

  Widget _packBox(_Geo g, Matrix4 m, Widget child,
      {Alignment alignment = Alignment.center, double opacity = 1}) {
    Widget t = Transform(alignment: alignment, transform: m, child: child);
    if (opacity < 0.999) t = Opacity(opacity: opacity.clamp(0.0, 1.0), child: t);
    return Positioned(
      left: g.cx - _dw / 2,
      top: g.cy - _dh / 2,
      width: _dw,
      height: _dh,
      child: t,
    );
  }

  List<Widget> _buildStage(_Geo g) {
    final design = _designForTier(_selectedTier);
    final tint = Color(_selectedTier.colour);
    final card = _revealedCard ?? widget.card;
    final glow = packOpeningGlowColor(card.foilTier);
    final inCarousel = _phase == _PackPhase.carousel;
    final k = g.k;

    final listen = Listenable.merge([
      _pageC,
      _introC,
      _selectC,
      _sliceC,
      _openC,
      _breathC,
      _clock,
      _pulseC,
    ]);

    final children = <Widget>[];

    // Ambient light behind the pack.
    children.add(Positioned.fill(
      child: IgnorePointer(
        child: AnimatedBuilder(
          animation: listen,
          builder: (context, _) {
            double a = 0.12;
            if (_phase == _PackPhase.slicing) a = 0.12 + 0.12 * _sliceC.value;
            if (_phase == _PackPhase.rolling ||
                _phase == _PackPhase.rollFailed) {
              a = 0.2 + 0.14 * _breathC.value;
            }
            if (_phase == _PackPhase.reveal ||
                _phase == _PackPhase.revealed) {
              a = 0.0;
            }
            return CustomPaint(painter: _AmbientPainter(tint, a, g.cx, g.cy, 300 * k));
          },
        ),
      ),
    ));

    // Carousel + selected pack.
    children.add(Positioned.fill(
      child: AnimatedBuilder(
        animation: listen,
        builder: (context, _) => _buildPacks(g, design, tint, inCarousel),
      ),
    ));

    // Card, glow and sparkles during/after reveal.
    if (_phase == _PackPhase.reveal || _phase == _PackPhase.revealed) {
      children.addAll(_buildCardLayers(g, card, glow));
    }

    // Front pack pieces (body + seal) are inside _buildPacks; the body
    // must sit over the card, so it is rebuilt here when revealing.
    if (_phase == _PackPhase.reveal) {
      children.add(Positioned.fill(
        child: IgnorePointer(
          child: AnimatedBuilder(
            animation: listen,
            builder: (context, _) => Stack(children: [
              _bodyFront(g, design, tint),
            ]),
          ),
        ),
      ));
    }

    // Gesture layers.
    if (_phase == _PackPhase.carousel ||
        (_phase == _PackPhase.slicing && _selectC.isAnimating)) {
      final spacing = _dw * k * 0.74;
      children.add(Positioned.fill(
        child: GestureDetector(
          key: const Key('pack-carousel'),
          behavior: HitTestBehavior.translucent,
          onHorizontalDragStart:
              inCarousel ? (_) => _pageC.stop() : null,
          onHorizontalDragUpdate: inCarousel
              ? (d) => _pageC.value =
                  (_pageC.value - d.delta.dx / spacing).clamp(-0.35, 4.35)
              : null,
          onHorizontalDragEnd: inCarousel
              ? (d) {
                  final v = -(d.primaryVelocity ?? 0) / spacing;
                  final target =
                      (_pageC.value + v * 0.18).round().clamp(0, 4);
                  _pageC.animateWith(SpringSimulation(
                      const SpringDescription(
                          mass: 1, stiffness: 220, damping: 26),
                      _pageC.value,
                      target.toDouble(),
                      v));
                }
              : null,
        ),
      ));
    }
    if (_phase == _PackPhase.slicing) {
      final packW = _dw * k;
      children.add(Positioned(
        left: g.cx - packW / 2,
        top: g.cy - _dh * k / 2 - 8,
        width: packW,
        height: _seal * k + 36,
        child: GestureDetector(
          key: const Key('pack-slice-zone'),
          behavior: HitTestBehavior.opaque,
          onHorizontalDragStart: _sliceStart,
          onHorizontalDragUpdate: (d) => _sliceUpdate(d, packW),
          onHorizontalDragEnd: (_) => _sliceEnd(),
        ),
      ));
    }
    if (_phase == _PackPhase.reveal) {
      children.add(Positioned.fill(
        child: GestureDetector(
          key: const Key('pack-reveal-back'),
          behavior: HitTestBehavior.opaque,
          onTap: _speedUp,
        ),
      ));
    }
    return children;
  }

  /// Carousel packs, the selected pack on stage, its shadow, mouth and
  /// seal piece. Everything reads the same animation values.
  Widget _buildPacks(_Geo g, _PackDesign design, Color tint, bool inCarousel) {
    final k = g.k;
    final spacing = _dw * k * 0.74;
    final sel = Curves.easeInOutCubic.transform(_selectC.value);
    final intro = Curves.easeOutCubic.transform(_introC.value);
    final page = _pageC.value;
    final onStage = !inCarousel || _selectC.isAnimating;
    final slicing = _phase == _PackPhase.slicing;
    final p = _sliceC.value;
    final openT = _phase.index >= _PackPhase.rolling.index
        ? Curves.easeOutCubic.transform(_openC.value)
        : 0.0;
    final opened = openT > 0 || _phase.index >= _PackPhase.rolling.index;

    final items = <Widget>[];

    // Carousel members, farthest first.
    if (inCarousel || _selectC.isAnimating) {
      final order = List<int>.generate(5, (i) => i)
        ..sort((a, b) => (b - page).abs().compareTo((a - page).abs()));
      for (final i in order) {
        final isSel = !inCarousel && i == _selected;
        if (isSel) continue; // drawn below as the stage pack
        final d = i - page;
        final ad = d.abs().clamp(0.0, 2.2);
        double s = 1 - 0.12 * math.min(ad, 2.0);
        double dx = d * spacing;
        double dy = 22 * k * math.min(ad, 1.5) + 28 * (1 - intro);
        double dim = 0.5 * math.min(ad, 1.0);
        final distOp = ad > 2.0 ? (2.2 - ad) / 0.2 : 1.0;
        double op = distOp * intro;
        if (!inCarousel) {
          op *= (1 - sel);
          dx += (d >= 0 ? 1 : -1) * 60 * sel;
        }
        if (distOp <= 0.01 || (!inCarousel && sel >= 0.99)) continue;
        items.add(_packBox(
          g,
          _pose(dx, dy, 0, s * k),
          Opacity(
            opacity: op.clamp(0.0, 1.0),
            child: _packWithShadow(
              GestureDetector(
                key: Key('pack-option-$i'),
                onTap: () => _selectPack(i),
                child: RepaintBoundary(
                    child: _PackArt(design: design, dim: dim)),
              ),
              1,
              0,
            ),
          ),
        ));
      }
      if (inCarousel) {
        return Stack(clipBehavior: Clip.none, children: items);
      }
    }

    if (!onStage) return Stack(children: items);

    // The selected pack: glides from its carousel pose to centre.
    final d = _selected - page;
    final ad = d.abs().clamp(0.0, 2.2);
    final cs = 1 - 0.12 * math.min(ad, 2.0);
    final cdx = d * spacing;
    final cdy = 22 * k * math.min(ad, 1.5);
    final cdim = 0.5 * math.min(ad, 1.0);
    // Selection only matters while selectC runs; afterwards sel == 1.
    final selE = _phase == _PackPhase.carousel ? 0.0 : sel;
    const base = 1.0;
    final tension = 1 + 0.03 * p * (1 - openT);
    final rot = (_sliceDir >= 0 ? 1 : -1) * 0.03 * p * (1 - openT);
    final scale = (cs + (1 - cs) * selE) * base * tension;
    final dx = cdx * (1 - selE);
    final dy = cdy * (1 - selE);
    final dim = cdim * (1 - selE);
    final m = _pose(dx, dy, rot, scale * k);

    final hint = slicing ? (selE * (1 - (p * 4).clamp(0.0, 1.0))) : 0.0;

    if (!opened) {
      items.add(_packBox(
        g,
        m,
        Stack(
          clipBehavior: Clip.none,
          children: [
            _packShadowOnly(p, 0),
            GestureDetector(
              key: Key('pack-option-$_selected'),
              onTap: () {},
              child: RepaintBoundary(
                  child: _PackArt(design: design, dim: dim, hint: hint)),
            ),
            if (p > 0.002)
              Positioned.fill(
                child: IgnorePointer(
                  child: CustomPaint(painter: _SlitPainter(p, _sliceDir)),
                ),
              ),
          ],
        ),
      ));
    } else if (_phase == _PackPhase.reveal) {
      final b = _bodyParams(g);
      if (b.op > 0.001) {
        items.add(_packBox(g, _pose(0, b.lower, 0, b.sc * k),
            _mouth(1, tint, opacity: b.op)));
      }
    } else {
      // Opening / roll wait: mouth + body, then the seal flying away.
      items.add(_packBox(g, m, _mouth(openT, tint)));
      items.add(_bodyFront(g, design, tint, matrix: m));
      items.add(_sealPiece(g, design, m, openT));
    }
    return Stack(clipBehavior: Clip.none, children: items);
  }

  Widget _mouth(double openT, Color tint, {double opacity = 1}) {
    return Opacity(
      opacity: opacity.clamp(0.0, 1.0),
      child: Stack(
        clipBehavior: Clip.none,
        children: [
          _packShadowOnly(1, openT),
          Positioned.fill(
            child: CustomPaint(
                painter: _MouthPainter(openT, _breathC.value, tint)),
          ),
        ],
      ),
    );
  }

  ({double lower, double op, double sc}) _bodyParams(_Geo g) {
    final k = g.k;
    double lower = 0, op = 1, sc = 1;
    if (_phase == _PackPhase.reveal) {
      final te = (_clock.value / _emergeEnd).clamp(0.0, 1.0);
      lower = 0.2 *
          _dh *
          k *
          Curves.easeOutCubic.transform(((te - 0.3) / 0.7).clamp(0.0, 1.0));
      final f = _smooth((te - 0.5) / 0.4);
      op = 1 - f;
      sc = 1 - 0.05 * f;
    }
    return (lower: lower, op: op, sc: sc);
  }

  Widget _bodyFront(_Geo g, _PackDesign design, Color tint, {Matrix4? matrix}) {
    final b = _bodyParams(g);
    if (b.op <= 0.001) return const SizedBox.shrink();
    final m = matrix ?? _pose(0, b.lower, 0, b.sc * g.k);
    final body = RepaintBoundary(
      child: ClipPath(
        clipper: const _TornClipper(false),
        child: _PackArt(design: design),
      ),
    );
    return _packBox(g, m, body, opacity: b.op);
  }

  Widget _sealPiece(_Geo g, _PackDesign design, Matrix4 base, double e) {
    if (e >= 0.999) return const SizedBox.shrink();
    final dir = _sliceDir >= 0 ? 1.0 : -1.0;
    final m = Matrix4.copy(base)
      ..multiply(_pose(dir * 18, -230 * e, dir * 0.55 * e, 1));
    final op = (1 - ((e - 0.35) / 0.65)).clamp(0.0, 1.0);
    return _packBox(
      g,
      m,
      RepaintBoundary(
        child: ClipPath(
          clipper: const _TornClipper(true),
          child: _PackArt(design: design),
        ),
      ),
      alignment: const Alignment(0, -0.85),
      opacity: op,
    );
  }

  Widget _packShadowOnly(double tension, double openT) {
    final top = _seal * openT;
    return Positioned(
      left: 0,
      right: 0,
      top: top,
      bottom: 0,
      child: DecoratedBox(
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(14),
          boxShadow: [
            BoxShadow(
                color: Colors.black.withAlpha(150),
                blurRadius: 14 + 10 * _sliceC.value,
                offset: Offset(0, 6 + 6 * _sliceC.value)),
          ],
        ),
      ),
    );
  }

  Widget _packWithShadow(Widget art, double t, double openT) {
    return Stack(
      clipBehavior: Clip.none,
      children: [_packShadowOnly(t, openT), art],
    );
  }

  /// Edge light around a foil card; it rotates with the face so it
  /// never shows as a flat box while the card is edge-on.
  Widget _withHalo(Widget face, Color? glow, int tier, double a) {
    if (glow == null || tier < 2 || a <= 0.01) return face;
    return Stack(
      clipBehavior: Clip.none,
      children: [
        Positioned.fill(
          child: CustomPaint(painter: _HaloPainter(glow, a)),
        ),
        face,
      ],
    );
  }

  List<Widget> _buildCardLayers(_Geo g, TradingCard card, Color? glow) {
    final k = g.k;
    final cardW = g.cardW, cardH = g.cardH;
    final tier = card.foilTier;
    final s0 = math.min((324 * k - 16) / cardH, 0.9 * (_dw * k) / cardW);
    final y0 = -134 * k + 8 + cardH * s0 / 2; // relative to cy
    final revealed = _phase == _PackPhase.revealed;

    // Pre-compute pose pieces from the clock.
    ({double u, double te, double tf}) timeline() {
      final c = revealed ? _flipEnd : _clock.value;
      final te = (c / _emergeEnd).clamp(0.0, 1.0);
      final u = _emergeCurve.transform(te);
      final tf = ((c - _holdEnd) / (_flipEnd - _holdEnd)).clamp(0.0, 1.0);
      return (u: u, te: te, tf: tf);
    }

    final listen = Listenable.merge([_clock, _pulseC, _handoffC]);
    final out = <Widget>[];

    // Glow halo behind the card (single PackGlow so tests can find it).
    if (glow != null) {
      out.add(Positioned.fill(
        child: IgnorePointer(
          child: AnimatedBuilder(
            animation: listen,
            builder: (context, _) {
              final t = timeline();
              final ramp = Curves.easeIn.transform(((t.te - 0.12) / 0.88).clamp(0.0, 1.0));
              final pulse = _reduce ? 0.5 : _pulseC.value;
              final strength = ramp * (0.7 + 0.3 * pulse);
              final mouthY = g.cy - 134 * k;
              final cyG = mouthY + (g.cy - mouthY) * t.u.clamp(0.0, 1.0);
              final sc = 0.5 + 0.5 * ramp;
              final R = g.cardW * 1.25;
              return Stack(children: [
                Positioned(
                  left: g.cx - R,
                  top: cyG - R,
                  width: 2 * R,
                  height: 2 * R,
                  child: Transform.scale(
                    scale: sc,
                    child: PackGlow(
                      key: const Key('pack-glow'),
                      color: glow,
                      opacity: revealed ? 0.45 : 0.85 * strength,
                    ),
                  ),
                ),
              ]);
            },
          ),
        ),
      ));
    }

    // Shadow under the card.
    out.add(Positioned.fill(
      child: IgnorePointer(
        child: AnimatedBuilder(
          animation: listen,
          builder: (context, _) {
            final t = timeline();
            final ang = math.pi + Curves.easeInOutCubic.transform(t.tf) * math.pi;
            final cosA = math.cos(ang).abs();
            final w = cardW * (0.5 + 0.4 * cosA);
            final shift = math.sin(ang) * cardW * 0.1;
            final fade = Curves.easeIn.transform(((t.te - 0.5) / 0.5).clamp(0.0, 1.0));
            return Stack(children: [
              Positioned(
                left: g.cx - w / 2 + shift - 30,
                top: g.cy + cardH / 2 - 14,
                width: w + 60,
                height: 60,
                child: CustomPaint(
                  painter: _FloorShadowPainter(0.55 * fade),
                ),
              ),
            ]);
          },
        ),
      ),
    ));

    // The card itself.
    out.add(Positioned.fill(
      child: IgnorePointer(
        child: AnimatedBuilder(
          animation: listen,
          builder: (context, _) {
            // Once the interactive card has fully faded in, the
            // static front underneath is no longer needed.
            if (revealed && _handoffC.value >= 1) {
              return const SizedBox.shrink();
            }
            final t = timeline();
            final u = t.u;
            final s = s0 + (1 - s0) * u;
            final dy = y0 * (1 - u);
            final e = Curves.easeInOutCubic.transform(t.tf);
            final ang = math.pi + e * math.pi;
            final showFront = ang >= 1.5 * math.pi;
            final lift = 1 + 0.05 * math.sin(math.pi * t.tf);
            final pulse = _reduce ? 0.5 : _pulseC.value;
            final haloA = glow == null
                ? 0.0
                : Curves.easeIn.transform(((t.te - 0.2) / 0.8).clamp(0.0, 1.0)) *
                    (0.55 + 0.25 * pulse);
            final persp = 0.36 / cardW;
            final cosA = math.cos(ang).abs();
            final edge = math.pow(1 - cosA, 6).toDouble() * 0.9;

            final faces = Stack(
              clipBehavior: Clip.none,
              children: [
                if (_backFace != null)
                  Visibility(
                    visible: !showFront,
                    maintainState: true,
                    child: Transform(
                      alignment: Alignment.center,
                      transform: Matrix4.identity()
                        ..setEntry(3, 2, persp)
                        ..rotateY(ang + math.pi),
                      child: _withHalo(_backFace!, glow, tier, haloA),
                    ),
                  ),
                if (_frontFace != null)
                  Visibility(
                    visible: showFront,
                    maintainState: true,
                    child: Transform(
                      alignment: Alignment.center,
                      transform: Matrix4.identity()
                        ..setEntry(3, 2, persp)
                        ..rotateY(ang),
                      child: _withHalo(_frontFace!, glow, tier, haloA),
                    ),
                  ),
                if (edge > 0.02)
                  Positioned(
                    left: cardW / 2 - 2,
                    top: cardH * 0.04,
                    width: 4,
                    height: cardH * 0.92,
                    child: DecoratedBox(
                      decoration: BoxDecoration(
                        color: Colors.white.withAlpha((255 * edge).round()),
                        borderRadius: BorderRadius.circular(2),
                        boxShadow: [
                          BoxShadow(
                              color: Colors.white.withAlpha((200 * edge).round()),
                              blurRadius: 14),
                        ],
                      ),
                    ),
                  ),
                if (glow != null && tier >= 3 && !_reduce)
                  Positioned.fill(
                    child: CustomPaint(
                      painter: _SparklePainter(
                          glow, tier == 4 ? 12 : 8, _pulseC.value, haloA * 1.3),
                    ),
                  ),
              ],
            );

            final m = _pose(0, dy, 0, s * lift);
            return Stack(children: [
              Positioned(
                left: g.cx - cardW / 2,
                top: g.cy - cardH / 2,
                width: cardW,
                height: cardH,
                child: Transform(
                  alignment: Alignment.center,
                  transform: m,
                  child: faces,
                ),
              ),
            ]);
          },
        ),
      ),
    ));

    // After the flip: the interactive card fades in over the identical
    // static front, at exactly the same size and centre.
    if (revealed) {
      out.add(Positioned(
        left: g.cx - cardW / 2,
        top: g.cy - cardH / 2,
        width: cardW,
        child: AnimatedBuilder(
          animation: _handoffC,
          builder: (context, child) =>
              Opacity(opacity: _handoffC.value, child: child),
          child: TradingCardWidget(
            key: const Key('pack-card'),
            card: card,
            portraitFetcher: widget.portraitFetcher,
          ),
        ),
      ));
    }
    return out;
  }
}

class _FloorShadowPainter extends CustomPainter {
  final double a;
  const _FloorShadowPainter(this.a);

  @override
  void paint(Canvas canvas, Size size) {
    if (a <= 0.01) return;
    final r = Rect.fromCenter(
        center: Offset(size.width / 2, size.height / 2),
        width: size.width - 60,
        height: 14);
    canvas.drawOval(
        r,
        Paint()
          ..color = Colors.black.withAlpha((255 * a).round())
          ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 10));
  }

  @override
  bool shouldRepaint(covariant _FloorShadowPainter old) => old.a != a;
}

/// Soft coloured edge light drawn just outside the card outline only.
class _HaloPainter extends CustomPainter {
  final Color color;
  final double a;
  const _HaloPainter(this.color, this.a);

  @override
  void paint(Canvas canvas, Size size) {
    final rrect = RRect.fromRectAndRadius(
        Offset.zero & size, const Radius.circular(16));
    canvas.saveLayer(Rect.fromLTWH(-60, -60, size.width + 120, size.height + 120), Paint());
    canvas.drawRRect(
        rrect.inflate(2),
        Paint()
          ..color = color.withAlpha((255 * a).round().clamp(0, 255))
          ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 16));
    canvas.drawRRect(rrect, Paint()..blendMode = BlendMode.clear);
    canvas.restore();
  }

  @override
  bool shouldRepaint(covariant _HaloPainter old) =>
      old.a != a || old.color != color;
}

class _StageBackdrop extends StatelessWidget {
  const _StageBackdrop();

  @override
  Widget build(BuildContext context) {
    return const DecoratedBox(
      decoration: BoxDecoration(
        gradient: RadialGradient(
          center: Alignment(0, -0.1),
          radius: 1.1,
          colors: [Color(0xFF1B2030), Color(0xFF090B12)],
        ),
      ),
    );
  }
}

class _AmbientPainter extends CustomPainter {
  final Color color;
  final double alpha;
  final double cx, cy, r;
  const _AmbientPainter(this.color, this.alpha, this.cx, this.cy, this.r);

  @override
  void paint(Canvas canvas, Size size) {
    if (alpha <= 0.005) return;
    final rect = Rect.fromCircle(center: Offset(cx, cy), radius: r * 1.4);
    canvas.drawCircle(
        Offset(cx, cy),
        r * 1.4,
        Paint()
          ..shader = RadialGradient(colors: [
            color.withAlpha((255 * alpha).round().clamp(0, 255)),
            color.withAlpha(0),
          ]).createShader(rect));
  }

  @override
  bool shouldRepaint(covariant _AmbientPainter old) =>
      old.alpha != alpha || old.color != color || old.cx != cx || old.cy != cy;
}
