import 'dart:async';
import 'dart:collection';
import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../models/models.dart';
import '../services/api_client.dart';
import 'trading_card.dart';

/// Shared cache for the mini trading cards beside player names.
///
/// The app builds a fresh [ApiClient] in most screens (often on every
/// rebuild, through an `_api` getter), so this cache is static and
/// keyed by server + a hash of the session token + player: every
/// screen shares it, a different login never sees the previous
/// login's answers, and the same player appearing in ten rows costs
/// one request. The card itself comes from the existing
/// GET /api/players/{id}/card, which already answers with the card
/// on display — the selected Vault snapshot when there is one, the
/// live card otherwise — and already withholds the back stats when
/// the owner hid them, so a mini and its overlay can never show more
/// than the profile would.
///
/// Answers (a card, or "no card yet") live for [ttl], then the next
/// rebuild or remount asks again — a Vault change, a re-pull or a
/// first mint shows up within a couple of minutes, never stale for
/// the whole session. Failures are not cached at all. At most
/// [_maxConcurrent] requests run at once, so opening a Players tab
/// with a hundred rows queues politely instead of bursting.
class PlayerCardCache {
  static const Duration ttl = Duration(minutes: 2);
  static const int _maxConcurrent = 6;

  /// The clock TTLs are measured on; tests move it instead of waiting.
  static DateTime Function() clock = DateTime.now;

  static final Map<String, ({TradingCard? card, DateTime at})> _answers = {};
  static final Map<String, Future<TradingCard?>> _inFlight = {};
  static int _running = 0;
  static final Queue<Completer<void>> _waiting = Queue();

  static String _key(ApiClient api, String discordId) =>
      '${api.baseUrl}|${api.token.hashCode}|$discordId';

  /// The cached answer when it is still fresh, else null. The record
  /// distinguishes "cached, and the answer was no card" from "not
  /// cached".
  static ({TradingCard? card})? fresh(ApiClient api, String discordId) {
    final hit = _answers[_key(api, discordId)];
    if (hit == null) return null;
    if (clock().difference(hit.at) >= ttl) return null;
    return (card: hit.card);
  }

  static Future<TradingCard?> load(ApiClient api, String discordId) {
    final key = _key(api, discordId);
    final hit = fresh(api, discordId);
    if (hit != null) return Future.value(hit.card);
    final pending = _inFlight[key];
    if (pending != null) return pending;
    final future = _fetch(api, discordId).then((card) {
      _answers[key] = (card: card, at: clock());
      return card;
    }).whenComplete(() {
      // Braces, not an arrow: remove() hands back this very future,
      // and whenComplete would wait on itself forever.
      _inFlight.remove(key);
    });
    _inFlight[key] = future;
    return future;
  }

  static Future<TradingCard?> _fetch(ApiClient api, String discordId) async {
    if (_running >= _maxConcurrent) {
      final gate = Completer<void>();
      _waiting.add(gate);
      await gate.future;
    }
    _running++;
    try {
      return await api.getPlayerCard(discordId);
    } finally {
      _running--;
      if (_waiting.isNotEmpty) _waiting.removeFirst().complete();
    }
  }

  /// Drop every cached answer. For tests, and for anything that knows
  /// the displayed cards just changed under us.
  static void clear() {
    _answers.clear();
    _inFlight.clear();
  }
}

/// A player's actual trading card, tiny and upright, beside their
/// name (Cayden, 2026-12-11): the real card front — portrait,
/// rarity, foil and border exactly as displayed — rendered at its
/// design size and scaled down, never a circle avatar or a generic
/// icon. Static: no spin timer, no controls. Tapping it opens the
/// full card over the current screen (see [showPlayerCardOverlay]).
///
/// The box is the same size in every state, so a row never jumps:
/// while the card loads, when the request fails, and when the player
/// has no card yet, it is a plain neutral card outline.
class MiniPlayerCard extends StatefulWidget {
  final ApiClient api;
  final String discordId;

  /// Card width; the height follows the card's 2:3 ratio.
  final double width;

  const MiniPlayerCard({
    super.key,
    required this.api,
    required this.discordId,
    this.width = 26,
  });

  @override
  State<MiniPlayerCard> createState() => _MiniPlayerCardState();
}

class _MiniPlayerCardState extends State<MiniPlayerCard> {
  TradingCard? _card;
  bool _loading = false;

  @override
  void initState() {
    super.initState();
    _resolve();
  }

  @override
  void didUpdateWidget(covariant MiniPlayerCard old) {
    super.didUpdateWidget(old);
    if (old.discordId != widget.discordId) {
      _card = null;
      _resolve();
    } else if (PlayerCardCache.fresh(widget.api, widget.discordId) == null) {
      // The cached answer aged out (or the first try failed) and the
      // row rebuilt — a poll, a scroll back, a tab return. Ask again,
      // keeping whatever is on screen meanwhile so nothing flickers.
      _resolve();
    }
  }

  void _resolve() {
    final hit = PlayerCardCache.fresh(widget.api, widget.discordId);
    if (hit != null) {
      _card = hit.card;
      return;
    }
    if (_loading) return;
    _loading = true;
    final id = widget.discordId;
    PlayerCardCache.load(widget.api, id).then((card) {
      if (!mounted || widget.discordId != id) return;
      setState(() {
        _loading = false;
        _card = card;
      });
    }).catchError((_) {
      // Keep the neutral outline (or the card already shown); a later
      // rebuild retries, since failures are never cached.
      if (mounted && widget.discordId == id) {
        setState(() => _loading = false);
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final width = widget.width;
    final height = width * 1.5;
    final card = _card;
    if (card == null) {
      return Container(
        key: const Key('mini-card-outline'),
        width: width,
        height: height,
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(width * 0.12),
          border: Border.all(
            color: Theme.of(context).colorScheme.outlineVariant,
          ),
          color: Theme.of(context).colorScheme.surfaceContainerHighest,
        ),
      );
    }
    return GestureDetector(
      key: const Key('mini-player-card'),
      behavior: HitTestBehavior.opaque,
      onTap: () => showPlayerCardOverlay(context, widget.api, card),
      child: SizedBox(
        width: width,
        height: height,
        // The face is laid out at its 360px design width (its own
        // scaling stops well above mini size) and the FittedBox
        // scales the finished front down — the actual card, with no
        // overflow at any mini size.
        child: FittedBox(
          fit: BoxFit.contain,
          child: StaticCardFace(
            card: card,
            front: true,
            width: 360,
            height: 540,
            portraitFetcher: widget.api.fetchCardPortrait,
          ),
        ),
      ),
    );
  }
}

/// The full card over the current screen, dimmed behind it (Cayden,
/// 2026-12-11): card only, no buttons. Drag spins it, tapping the
/// card flips it, tapping anywhere outside closes it — the screen
/// and its scroll position underneath never move.
///
/// The card sits in a [Stack] above the tap-to-close layer, so a
/// gesture that starts on the card belongs to the card alone: a spin
/// drag that ends off the card, or a tap on the card, can never fall
/// through and dismiss the overlay.
Future<void> showPlayerCardOverlay(
  BuildContext context,
  ApiClient api,
  TradingCard card,
) {
  return showDialog<void>(
    context: context,
    barrierColor: Colors.black.withAlpha(170),
    builder: (ctx) {
      final size = MediaQuery.sizeOf(ctx);
      // As large as fits, keeping the 2:3 ratio: capped by the
      // screen's width, its height, and the profile card's own max.
      final width = math.min(
        380.0,
        math.min(size.width - 32, (size.height - 48) / 1.5),
      );
      return Material(
        type: MaterialType.transparency,
        child: Stack(
          children: [
            Positioned.fill(
              child: GestureDetector(
                key: const Key('card-overlay-outside'),
                behavior: HitTestBehavior.opaque,
                onTap: () => Navigator.of(ctx).pop(),
              ),
            ),
            Center(
              child: SizedBox(
                width: width,
                child: TradingCardWidget(
                  key: const Key('card-overlay-card'),
                  card: card,
                  statsHidden: card.statsHidden,
                  portraitFetcher: api.fetchCardPortrait,
                  showControls: false,
                  autoSpin: false,
                ),
              ),
            ),
          ],
        ),
      );
    },
  );
}
