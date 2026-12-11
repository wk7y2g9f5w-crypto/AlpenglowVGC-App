import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';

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

enum _PackPhase {
  pickTier,
  carousel,
  slicing,
  rolling,
  rollFailed,
  revealBack,
  flip,
  revealed,
}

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
  int _carouselIndex = 0;

  /// Slice progress 0..1: cumulative horizontal drag across the
  /// seal, as a fraction of 55% of the seal's width. Reaching 1
  /// tears the pack open.
  double _sliceProgress = 0;

  /// The card to reveal — [widget.card] for mint openings, the
  /// re-pulled card once [rollCard] resolves.
  TradingCard? _revealedCard;

  /// Friendly error text when the roll fails (re-pull only).
  String? _rollError;

  late final PageController _pageController =
      PageController(viewportFraction: 0.72);

  /// Slides the card back out of the pack (~0.8s).
  late final AnimationController _slideController =
      AnimationController(vsync: this, duration: const Duration(milliseconds: 800));

  /// Pulses the reveal glow while the card back is showing.
  late final AnimationController _pulseController =
      AnimationController(vsync: this, duration: const Duration(milliseconds: 900));

  /// Flips the card back -> front (~0.7s).
  late final AnimationController _flipController =
      AnimationController(vsync: this, duration: const Duration(milliseconds: 700))
        ..addStatusListener((status) {
          if (status == AnimationStatus.completed &&
              _phase == _PackPhase.flip) {
            _notifyRevealed();
          }
        });

  /// The back shows for ~2.5s before flipping on its own; a tap
  /// skips straight to the flip.
  Timer? _backTimer;

  bool _revealNotified = false;

  @override
  void initState() {
    super.initState();
    _selectedTier = widget.packTier;
    _phase = widget.availableTiers.length > 1
        ? _PackPhase.pickTier
        : _PackPhase.carousel;
  }

  @override
  void dispose() {
    _backTimer?.cancel();
    _pageController.dispose();
    _slideController.dispose();
    _pulseController.dispose();
    _flipController.dispose();
    super.dispose();
  }

  void _notifyRevealed() {
    if (_revealNotified) return;
    _revealNotified = true;
    setState(() => _phase = _PackPhase.revealed);
    widget.onRevealComplete?.call(_revealedCard ?? widget.card);
  }

  /// Price shown in the picker for a tier: the re-pull's base price
  /// plus the tier's own price (both 0 for now — free).
  int _tierPrice(PackTier tier) => widget.baseCost + tier.costCredits;

  String _priceLabel(PackTier tier) {
    final price = _tierPrice(tier);
    return price <= 0 ? 'Free' : '$price credits';
  }

  void _pickTier(PackTier tier) {
    setState(() {
      _selectedTier = tier;
      _carouselIndex = 0;
      _phase = _PackPhase.carousel;
    });
  }

  void _selectPack(int index) {
    setState(() {
      _sliceProgress = 0;
      _phase = _PackPhase.slicing;
    });
  }

  /// The slice finished: roll the card (re-pull only — mint
  /// openings reveal the already-rolled card with no call), then
  /// play the back-first reveal. A failed roll shows the error
  /// and lets the player try the slice again — nothing is
  /// consumed, because the server only consumes a re-pull on
  /// success.
  Future<void> _startRoll() async {
    if (_phase != _PackPhase.slicing) return;
    final roll = widget.rollCard;
    if (roll == null) {
      setState(() {
        _revealedCard = widget.card;
        _phase = _PackPhase.revealBack;
      });
      _startBackSequence();
      return;
    }
    setState(() => _phase = _PackPhase.rolling);
    try {
      final card = await roll(_selectedTier.id);
      if (!mounted) return;
      setState(() {
        _revealedCard = card;
        _phase = _PackPhase.revealBack;
      });
      _startBackSequence();
    } catch (e) {
      if (!mounted) return;
      final message = e is ApiException
          ? friendlyApiMessage(e)
          : 'Could not open the pack — try again.';
      setState(() {
        _rollError = message;
        _phase = _PackPhase.rollFailed;
      });
    }
  }

  void _startBackSequence() {
    _slideController.forward(from: 0);
    _pulseController.repeat(reverse: true);
    _backTimer?.cancel();
    _backTimer = Timer(const Duration(milliseconds: 2500), () {
      if (mounted && _phase == _PackPhase.revealBack) _startFlip();
    });
  }

  void _skipToFlip() {
    _backTimer?.cancel();
    _startFlip();
  }

  void _startFlip() {
    if (_phase != _PackPhase.revealBack) return;
    _pulseController.stop();
    setState(() => _phase = _PackPhase.flip);
    _flipController.forward(from: 0);
  }

  double _clamp01(double v) => v.clamp(0.0, 1.0);

  @override
  Widget build(BuildContext context) {
    switch (_phase) {
      case _PackPhase.pickTier:
        return _buildPickTier();
      case _PackPhase.carousel:
        return _buildCarousel();
      case _PackPhase.slicing:
        return _buildSlicing();
      case _PackPhase.rolling:
        return _buildRolling();
      case _PackPhase.rollFailed:
        return _buildRollFailed();
      case _PackPhase.revealBack:
        return _buildRevealBack();
      case _PackPhase.flip:
        return _buildFlip();
      case _PackPhase.revealed:
        return _buildRevealed();
    }
  }
  Widget _buildPickTier() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Text(
          'Choose your pack',
          textAlign: TextAlign.center,
          style: TextStyle(fontSize: 24, fontWeight: FontWeight.bold),
        ),
        const SizedBox(height: 6),
        const Text(
          'Higher tiers cost more — and give you better foil odds.',
          textAlign: TextAlign.center,
          style: TextStyle(color: Colors.grey, fontSize: 14),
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
                  color: colour.withAlpha(24),
                ),
                child: Row(
                  children: [
                    Container(
                      width: 28,
                      height: 28,
                      decoration: BoxDecoration(
                        color: colour,
                        shape: BoxShape.circle,
                      ),
                      child: Icon(_iconForTier(tier.id),
                          color: Colors.white, size: 16),
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            tier.name,
                            style: const TextStyle(
                                fontSize: 17, fontWeight: FontWeight.bold),
                          ),
                          Text(
                            tier.oddsLabel,
                            style: const TextStyle(
                                color: Colors.grey, fontSize: 13),
                          ),
                        ],
                      ),
                    ),
                    Text(
                      _priceLabel(tier),
                      style: const TextStyle(
                          fontSize: 15, fontWeight: FontWeight.bold),
                    ),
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
            onPressed: () => widget.onDone?.call(),
            child: const Text('Not now'),
          ),
        ),
      ],
    );
  }

  Widget _buildCarousel() {
    final design = _designForTier(_selectedTier);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Text(
          'Pick a pack',
          textAlign: TextAlign.center,
          style: TextStyle(fontSize: 24, fontWeight: FontWeight.bold),
        ),
        const SizedBox(height: 6),
        Text(
          'Five identical ${_selectedTier.name} packs — your card '
          'is already inside, whichever one you grab.',
          textAlign: TextAlign.center,
          style: const TextStyle(color: Colors.grey, fontSize: 14),
        ),
        const SizedBox(height: 20),
        LayoutBuilder(
          builder: (context, constraints) {
            // Packs are 300px wide at most — narrower on small
            // phones, so a page (viewportFraction of the width)
            // always fits its pack without overflowing.
            final packWidth =
                math.min(300.0, constraints.maxWidth * 0.78);
            return SizedBox(
              height: 420,
              child: PageView.builder(
                controller: _pageController,
                itemCount: 5,
                onPageChanged: (index) =>
                    setState(() => _carouselIndex = index),
                itemBuilder: (context, index) {
                  return Center(
                    child: GestureDetector(
                      key: Key('pack-option-$index'),
                      onTap: () => _selectPack(index),
                      child: _PackArt(
                          design: design,
                          width: packWidth,
                          height: 380),
                    ),
                  );
                },
              ),
            );
          },
        ),
        const SizedBox(height: 8),
        Text(
          'Pack ${_carouselIndex + 1} of 5',
          textAlign: TextAlign.center,
          style: const TextStyle(color: Colors.grey, fontSize: 13),
        ),
        const SizedBox(height: 8),
        if (widget.availableTiers.length > 1)
          Center(
            child: TextButton(
              key: const Key('pack-back-to-tiers'),
              onPressed: () =>
                  setState(() => _phase = _PackPhase.pickTier),
              child: const Text('← Choose a different pack'),
            ),
          ),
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
    final design = _designForTier(_selectedTier);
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
                        if (_sliceProgress >= 1) _startRoll();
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
            onPressed: () => setState(() => _phase = _PackPhase.carousel),
            child: const Text('← Choose a different pack'),
          ),
        ),
      ],
    );
  }

  Widget _buildRolling() {
    return const Column(
      mainAxisAlignment: MainAxisAlignment.center,
      children: [
        SizedBox(height: 120),
        CircularProgressIndicator(),
        SizedBox(height: 16),
        Text(
          'Opening your pack…',
          textAlign: TextAlign.center,
          style: TextStyle(fontSize: 16),
        ),
        SizedBox(height: 120),
      ],
    );
  }

  Widget _buildRollFailed() {
    return Column(
      mainAxisAlignment: MainAxisAlignment.center,
      children: [
        const SizedBox(height: 120),
        const Icon(Icons.error_outline, size: 48, color: Colors.red),
        const SizedBox(height: 16),
        Text(
          _rollError ?? 'Could not open the pack — try again.',
          textAlign: TextAlign.center,
          style: const TextStyle(fontSize: 16),
        ),
        const SizedBox(height: 24),
        FilledButton(
          key: const Key('pack-retry'),
          onPressed: () => setState(() {
            _sliceProgress = 0;
            _phase = _PackPhase.slicing;
          }),
          child: const Text('Try again'),
        ),
        const SizedBox(height: 8),
        TextButton(
          key: const Key('pack-back-to-packs'),
          onPressed: () => setState(() => _phase = _PackPhase.carousel),
          child: const Text('← Back to packs'),
        ),
        const SizedBox(height: 120),
      ],
    );
  }

  /// Rips-style reveal, first half: the card slides out of the pack
  /// card-BACK first, glowing in the foil tier's colour (pulsing)
  /// — the early tell, before the face is readable. Tapping
  /// anywhere (or the ~2.5s timer) skips to the flip.
  Widget _buildRevealBack() {
    final card = _revealedCard ?? widget.card;
    final glowColor = packOpeningGlowColor(card.foilTier);
    final design = _designForTier(_selectedTier);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        GestureDetector(
          key: const Key('pack-reveal-back'),
          behavior: HitTestBehavior.opaque,
          onTap: _skipToFlip,
          child: SizedBox(
            height: 640,
            child: Stack(
              alignment: Alignment.center,
              children: [
                if (glowColor != null)
                  Positioned.fill(
                    child: AnimatedBuilder(
                      animation: _pulseController,
                      builder: (context, _) => PackGlow(
                        key: const Key('pack-glow'),
                        color: glowColor,
                        opacity: 0.55 + 0.4 * _pulseController.value,
                      ),
                    ),
                  ),
                AnimatedBuilder(
                  animation: _slideController,
                  builder: (context, _) {
                    final t = _slideController.value;
                    // The card starts small and tucked inside the
                    // pack (fully covered by it), then grows and
                    // rises out as the pack fades.
                    final scale = 0.8 + 0.2 * t;
                    final lift = -60 * t;
                    return Stack(
                      alignment: Alignment.center,
                      children: [
                        Transform.translate(
                          offset: Offset(0, lift),
                          child: Transform.scale(
                            scale: scale,
                            child: SizedBox(
                              width: 300,
                              height: 450,
                              child: StaticCardFace(
                                card: card,
                                front: false,
                                width: 300,
                                height: 450,
                              ),
                            ),
                          ),
                        ),
                        Opacity(
                          opacity: 1 - t,
                          child: _PackArt(
                            design: design,
                            width: 300,
                            height: 380,
                          ),
                        ),
                      ],
                    );
                  },
                ),
              ],
            ),
          ),
        ),
        const Text(
          'Tap to speed up',
          textAlign: TextAlign.center,
          style: TextStyle(color: Colors.grey, fontSize: 14),
        ),
      ],
    );
  }

  /// Rips-style reveal, second half: the card flips back -> front
  /// (~0.7s). Same two-face rotation as the card widget itself —
  /// each face is pre-rotated so it reads correctly when it faces
  /// the viewer, and the visible face swaps at the halfway point.
  Widget _buildFlip() {
    final card = _revealedCard ?? widget.card;
    final glowColor = packOpeningGlowColor(card.foilTier);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        AnimatedBuilder(
          animation: _flipController,
          builder: (context, _) {
            final t = _flipController.value;
            final angle = math.pi + t * math.pi;
            final showingFront = angle >= 1.5 * math.pi;
            return SizedBox(
              height: 640,
              child: Stack(
                alignment: Alignment.center,
                children: [
                  if (glowColor != null)
                    Positioned.fill(
                      child: PackGlow(
                        key: const Key('pack-glow'),
                        color: glowColor,
                        opacity: 0.3,
                      ),
                    ),
                  Center(
                    child: SizedBox(
                      width: 300,
                      height: 450,
                      child: Stack(
                        children: [
                          if (showingFront)
                            Transform(
                              alignment: Alignment.center,
                              transform: Matrix4.identity()
                                ..setEntry(3, 2, 0.0012)
                                ..rotateY(angle),
                              child: StaticCardFace(
                                key: const Key('pack-card-front'),
                                card: card,
                                front: true,
                                width: 300,
                                height: 450,
                                portraitFetcher: widget.portraitFetcher,
                              ),
                            )
                          else
                            Transform(
                              alignment: Alignment.center,
                              transform: Matrix4.identity()
                                ..setEntry(3, 2, 0.0012)
                                ..rotateY(angle + math.pi),
                              child: StaticCardFace(
                                key: const Key('pack-card-back'),
                                card: card,
                                front: false,
                                width: 300,
                                height: 450,
                              ),
                            ),
                        ],
                      ),
                    ),
                  ),
                ],
              ),
            );
          },
        ),
      ],
    );
  }

  /// The full card, interactive (spin / flip / auto-spin) with the
  /// tier label and Done button — same as the v1 reveal.
  Widget _buildRevealed() {
    final card = _revealedCard ?? widget.card;
    final glowColor = packOpeningGlowColor(card.foilTier);
    final tierLabel = packOpeningTierLabel(card.foilTier);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        SizedBox(
          height: 640,
          child: Stack(
            alignment: Alignment.center,
            children: [
              if (glowColor != null)
                Positioned.fill(
                  child: PackGlow(
                    key: const Key('pack-glow'),
                    color: glowColor,
                    opacity: 0.3,
                  ),
                ),
              SizedBox(
                width: 300,
                child: TradingCardWidget(
                  key: const Key('pack-card'),
                  card: card,
                  portraitFetcher: widget.portraitFetcher,
                ),
              ),
            ],
          ),
        ),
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
    );
  }
}
