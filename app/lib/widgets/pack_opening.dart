import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../models/models.dart';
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
      return const Color(0xFF3B82F6); // Tier 2 full art — blue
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
      return 'Tier 1 · Holo Foil';
    case 2:
      return 'Tier 2 · Full Art Holo';
    case 3:
      return 'Tier 3 · Rainbow Foil';
    case 4:
      return 'Tier 4 · Gold Foil';
    default:
      return '';
  }
}

/// Five pack designs (Cayden, 2026-12-10 18:20 MST — "choose a pack
/// out of 5"). They look different from each other so picking one
/// feels like a choice, but the choice is COSMETIC ONLY: the card
/// was already minted/rolled before the packs appear, so every pack
/// reveals the same card — picking one never changes the odds.
class _PackDesign {
  final String name;
  final List<Color> gradient;
  final IconData icon;

  const _PackDesign(this.name, this.gradient, this.icon);
}

const List<_PackDesign> _packDesigns = [
  _PackDesign('Fairway', [Color(0xFF14532D), Color(0xFF22C55E)],
      Icons.flag),
  _PackDesign('Rough', [Color(0xFF713F12), Color(0xFFCA8A04)],
      Icons.terrain),
  _PackDesign('Bunker', [Color(0xFF7C2D12), Color(0xFFF97316)],
      Icons.wb_sunny),
  _PackDesign('Green', [Color(0xFF0C4A6E), Color(0xFF0EA5E9)],
      Icons.sports_golf),
  _PackDesign('Champion', [Color(0xFF4C1D95), Color(0xFFA855F7)],
      Icons.emoji_events),
];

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
              radius: 0.9,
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

/// One pack's artwork: gradient body, seal strip across the top,
/// icon + name. The seal strip is where the slice happens (see
/// [PackOpening]).
class _PackArt extends StatelessWidget {
  final _PackDesign design;
  final double width;
  final double height;

  /// Height of the seal strip at the top of the pack.
  static const double sealHeight = 56;

  const _PackArt(
      {required this.design, required this.width, required this.height});

  @override
  Widget build(BuildContext context) {
    return Container(
      width: width,
      height: height,
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(14),
        gradient: LinearGradient(
          colors: design.gradient,
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
        ),
        border: Border.all(color: Colors.white.withAlpha(110), width: 1),
        boxShadow: const [
          BoxShadow(
            color: Colors.black54,
            blurRadius: 12,
            offset: Offset(0, 4),
          ),
        ],
      ),
      child: Column(
        children: [
          // Seal strip — the top of the pack, torn off by the slice.
          Container(
            height: sealHeight,
            decoration: BoxDecoration(
              color: Colors.black.withAlpha(70),
              borderRadius: const BorderRadius.only(
                topLeft: Radius.circular(14),
                topRight: Radius.circular(14),
              ),
              border: Border(
                bottom: BorderSide(
                  color: Colors.white.withAlpha(140),
                  width: 1,
                  style: BorderStyle.solid,
                ),
              ),
            ),
            child: const Center(
              child: Icon(Icons.content_cut,
                  color: Colors.white70, size: 20),
            ),
          ),
          Expanded(
            child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                Icon(design.icon, color: Colors.white, size: 44),
                const SizedBox(height: 8),
                Text(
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

enum _PackPhase { selecting, slicing, opening, revealed }

/// Interactive pack opening (Cayden, 2026-12-10 18:20 MST).
///
/// Flow: pick one of 5 packs -> drag a finger across the TOP of the
/// chosen pack (the seal) to slice it open -> the pack opens and the
/// card slides out with a glow in the foil tier's colour (green /
/// blue / purple / gold; no glow for no foil) -> the full card is
/// shown with a Done button.
///
/// The card is already minted/rolled when this widget appears — the
/// pack is a reveal ceremony, never a re-roll. Backing out (system
/// back) before the reveal leaves the card untouched on Profile;
/// [onRevealComplete] fires exactly once when the opening animation
/// finishes, and [onDone] fires for Done / Skip. The parent owns
/// what "done" means (marking the pack seen).
class PackOpening extends StatefulWidget {
  final TradingCard card;

  /// Fetches generated portrait bytes for the card's `avatar_url`
  /// (see [PortraitFetcher]). Null when the caller can't fetch.
  final PortraitFetcher? portraitFetcher;

  /// Fired exactly once, when the opening animation finishes and
  /// the full card is shown.
  final VoidCallback? onRevealComplete;

  /// Fired when the user taps Done (after the reveal) or Skip (on
  /// the pack-select screen).
  final VoidCallback? onDone;

  const PackOpening(
      {super.key,
      required this.card,
      this.portraitFetcher,
      this.onRevealComplete,
      this.onDone});

  @override
  State<PackOpening> createState() => _PackOpeningState();
}

class _PackOpeningState extends State<PackOpening>
    with SingleTickerProviderStateMixin {
  _PackPhase _phase = _PackPhase.selecting;
  int _selectedPack = 0;

  /// Slice progress 0..1: cumulative horizontal drag across the
  /// seal, as a fraction of 55% of the seal's width. Reaching 1
  /// tears the pack open.
  double _sliceProgress = 0;

  /// Drives the opening animation (~1.4s): the card grows out of
  /// the pack while the glow ramps in early and the pack tears
  /// apart and fades.
  late final AnimationController _openController =
      AnimationController(vsync: this, duration: const Duration(milliseconds: 1400))
        ..addStatusListener((status) {
          if (status == AnimationStatus.completed &&
              _phase == _PackPhase.opening) {
            _notifyRevealed();
          }
        });

  bool _revealNotified = false;

  @override
  void dispose() {
    _openController.dispose();
    super.dispose();
  }

  void _notifyRevealed() {
    if (_revealNotified) return;
    _revealNotified = true;
    setState(() => _phase = _PackPhase.revealed);
    widget.onRevealComplete?.call();
  }

  void _selectPack(int index) {
    setState(() {
      _selectedPack = index;
      _sliceProgress = 0;
      _phase = _PackPhase.slicing;
    });
  }

  void _startOpening() {
    setState(() => _phase = _PackPhase.opening);
    _openController.forward(from: 0);
  }

  double _clamp01(double v) => v.clamp(0.0, 1.0);

  double _easeOutCubic(double t) => 1 - math.pow(1 - t, 3).toDouble();

  @override
  Widget build(BuildContext context) {
    switch (_phase) {
      case _PackPhase.selecting:
        return _buildSelecting();
      case _PackPhase.slicing:
        return _buildSlicing();
      case _PackPhase.opening:
      case _PackPhase.revealed:
        return _buildOpening();
    }
  }

  Widget _buildSelecting() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Text(
          'Pick a pack',
          textAlign: TextAlign.center,
          style: TextStyle(fontSize: 24, fontWeight: FontWeight.bold),
        ),
        const SizedBox(height: 6),
        const Text(
          'Five packs, one card. The pack you pick is just for fun — '
          'your card is already inside, whichever one you grab.',
          textAlign: TextAlign.center,
          style: TextStyle(color: Colors.grey, fontSize: 14),
        ),
        const SizedBox(height: 20),
        GridView.builder(
          shrinkWrap: true,
          physics: const NeverScrollableScrollPhysics(),
          gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
            crossAxisCount: 3,
            mainAxisSpacing: 12,
            crossAxisSpacing: 12,
            childAspectRatio: 0.72,
          ),
          itemCount: _packDesigns.length,
          itemBuilder: (context, index) {
            final design = _packDesigns[index];
            return GestureDetector(
              key: Key('pack-option-$index'),
              onTap: () => _selectPack(index),
              child: _PackArt(
                design: design,
                width: double.infinity,
                height: double.infinity,
              ),
            );
          },
        ),
        const SizedBox(height: 20),
        Center(
          child: TextButton(
            key: const Key('pack-skip'),
            onPressed: () => widget.onDone?.call(),
            child: const Text('Skip the pack opening'),
          ),
        ),
      ],
    );
  }

  Widget _buildSlicing() {
    final design = _packDesigns[_selectedPack];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Text(
          'Slice it open',
          textAlign: TextAlign.center,
          style: TextStyle(fontSize: 24, fontWeight: FontWeight.bold),
        ),
        const SizedBox(height: 6),
        const Text(
          'Drag your finger across the top of the pack to tear the seal.',
          textAlign: TextAlign.center,
          style: TextStyle(color: Colors.grey, fontSize: 14),
        ),
        const SizedBox(height: 20),
        Center(
          child: LayoutBuilder(
            builder: (context, constraints) {
              final packWidth =
                  math.min(320.0, constraints.maxWidth - 32);
              // The slice is done when the finger has travelled 55%
              // of the seal's width in total, in either direction.
              final threshold = packWidth * 0.55;
              return Stack(
                children: [
                  _PackArt(
                      design: design, width: packWidth, height: 380),
                  // Slice zone: the seal strip at the top of the
                  // pack. A horizontal drag here tears it open —
                  // works with a finger on a phone and a mouse drag
                  // on web (GestureDetector handles both).
                  Positioned(
                    top: 0,
                    left: 0,
                    right: 0,
                    height: _PackArt.sealHeight,
                    child: GestureDetector(
                      key: const Key('pack-slice-zone'),
                      behavior: HitTestBehavior.opaque,
                      onHorizontalDragUpdate: (details) {
                        setState(() {
                          _sliceProgress = _clamp01(_sliceProgress +
                              details.delta.dx.abs() / threshold);
                        });
                        if (_sliceProgress >= 1) _startOpening();
                      },
                      child: Container(
                        decoration: const BoxDecoration(
                          borderRadius: BorderRadius.only(
                            topLeft: Radius.circular(14),
                            topRight: Radius.circular(14),
                          ),
                        ),
                        child: Column(
                          mainAxisAlignment: MainAxisAlignment.center,
                          children: [
                            const Row(
                              mainAxisAlignment: MainAxisAlignment.center,
                              children: [
                                Icon(Icons.content_cut,
                                    color: Colors.white, size: 18),
                                SizedBox(width: 6),
                                Text(
                                  'Swipe across to open',
                                  style: TextStyle(
                                      color: Colors.white,
                                      fontWeight: FontWeight.bold,
                                      fontSize: 13),
                                ),
                              ],
                            ),
                            const SizedBox(height: 6),
                            // Tear line: fills as the slice progresses.
                            Container(
                              width: packWidth - 48,
                              height: 4,
                              decoration: BoxDecoration(
                                color: Colors.white.withAlpha(60),
                                borderRadius: BorderRadius.circular(2),
                              ),
                              alignment: Alignment.centerLeft,
                              child: FractionallySizedBox(
                                widthFactor: _sliceProgress,
                                child: Container(
                                  decoration: BoxDecoration(
                                    color: Colors.white,
                                    borderRadius: BorderRadius.circular(2),
                                  ),
                                ),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                ],
              );
            },
          ),
        ),
        const SizedBox(height: 16),
        Center(
          child: TextButton(
            key: const Key('pack-back-to-packs'),
            onPressed: () => setState(() => _phase = _PackPhase.selecting),
            child: const Text('← Choose a different pack'),
          ),
        ),
      ],
    );
  }

  /// Opening animation + revealed card. One stage: the glow (early,
  /// so the tier is given away before the card face is readable),
  /// the card growing out of the pack, the pack tearing apart and
  /// fading. At the end the full card sits centred with the tier
  /// label and Done button.
  Widget _buildOpening() {
    final glowColor = packOpeningGlowColor(widget.card.foilTier);
    final tierLabel = packOpeningTierLabel(widget.card.foilTier);
    final revealed = _phase == _PackPhase.revealed;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        AnimatedBuilder(
          animation: _openController,
          builder: (context, _) {
            final t = _openController.value;
            // Glow ramps in first (t 0.05–0.40) — the tier is known
            // from the colour while the card is still mostly inside
            // the pack. It settles to a soft halo once revealed.
            final glowOpacity = revealed
                ? 0.3
                : _clamp01((t - 0.05) / 0.35) * 0.9;
            // Card grows out of the pack (t 0.08–0.83), eased.
            final cardProgress =
                _easeOutCubic(_clamp01((t - 0.08) / 0.75));
            final cardScale = 0.55 + 0.45 * cardProgress;
            final cardLift = 60 * (1 - cardProgress);
            // The seal tears off first (t 0.30–0.70), then the pack
            // body sinks and fades (t 0.55–1.0).
            final sealTear = _clamp01((t - 0.30) / 0.40);
            final packFade = _clamp01((t - 0.55) / 0.45);
            return SizedBox(
              // Tall enough for the full card widget at 300px wide
              // (face 450 + flip/spin buttons + hint ≈ 586px) with
              // room to spare; the screen scrolls, so this never
              // overflows on a short phone.
              height: 640,
              child: Stack(
                alignment: Alignment.center,
                children: [
                  if (glowColor != null)
                    Positioned.fill(
                      child: PackGlow(
                        key: const Key('pack-glow'),
                        color: glowColor,
                        opacity: glowOpacity,
                      ),
                    ),
                  // The card, drawn under the pack so it looks
                  // tucked inside it until it grows out.
                  IgnorePointer(
                    ignoring: !revealed,
                    child: Transform.translate(
                      offset: Offset(0, cardLift),
                      child: Transform.scale(
                        scale: cardScale,
                        child: SizedBox(
                          width: 300,
                          child: TradingCardWidget(
                            key: const Key('pack-card'),
                            card: widget.card,
                            portraitFetcher: widget.portraitFetcher,
                          ),
                        ),
                      ),
                    ),
                  ),
                  // Pack body — sinks and fades as the card comes out.
                  Opacity(
                    opacity: 1 - packFade,
                    child: Transform.translate(
                      offset: Offset(0, 40 * packFade),
                      child: _PackArt(
                        design: _packDesigns[_selectedPack],
                        width: 300,
                        height: 380,
                      ),
                    ),
                  ),
                  // Seal strip — sits on the pack's top edge (the
                  // 640-high stage centres the 380-high pack, so its
                  // top is at 130) and flies up off the pack as it
                  // tears.
                  Positioned(
                    top: 130,
                    left: 0,
                    right: 0,
                    child: Opacity(
                      opacity: 1 - sealTear,
                      child: Transform.translate(
                        offset: Offset(0, -90 * sealTear),
                        child: Center(
                          child: Container(
                            width: 300,
                            height: _PackArt.sealHeight,
                            decoration: BoxDecoration(
                              color: Colors.black.withAlpha(90),
                              borderRadius: BorderRadius.circular(8),
                              border: Border.all(
                                  color: Colors.white.withAlpha(140),
                                  width: 1),
                            ),
                            child: const Center(
                              child: Icon(Icons.content_cut,
                                  color: Colors.white70, size: 20),
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            );
          },
        ),
        if (revealed) ...[
          if (tierLabel.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                tierLabel,
                textAlign: TextAlign.center,
                style: const TextStyle(
                    fontSize: 18, fontWeight: FontWeight.bold),
              ),
            ),
          const SizedBox(height: 12),
          Center(
            child: FilledButton(
              key: const Key('pack-done'),
              onPressed: () => widget.onDone?.call(),
              child: const Text('View my card'),
            ),
          ),
        ],
      ],
    );
  }
}
