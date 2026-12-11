import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../models/models.dart';
import '../screens/player_profile_screen.dart';
import '../services/api_client.dart';
import 'trading_card.dart';

/// Shared batched loader for the avatar heads beside player names
/// (Cayden, 2026-12-11: "For the mini cards, let's just swap it to
/// the avatars head" — the mini cards slowed the app down).
///
/// Before: every distinct player in a list cost a full
/// GET /api/players/{id}/card (throttled six at a time), and each
/// row then laid out a whole 360x540 card face scaled down.
/// Now: rows that mount together coalesce into ONE
/// POST /api/cards/avatars per 100 players, carrying only the
/// head's asset/URL, version and artwork kind, and a row draws a
/// small circular crop of the portrait.
///
/// The app builds a fresh [ApiClient] in most screens (often on
/// every rebuild, through an `_api` getter), so this cache is
/// static and keyed by server + a hash of the session token +
/// player: every screen shares it and a different login never
/// sees the previous login's answers. Answers (a head, or "no
/// card yet") live for [ttl], then the next rebuild or remount
/// asks again — a re-pull or a first mint shows up within a
/// couple of minutes. Failures are not cached at all, and a
/// player already being asked about is never asked about twice.
class PlayerAvatarCache {
  static const Duration ttl = Duration(minutes: 2);

  /// Most ids one POST /api/cards/avatars carries.
  static const int maxBatch = 100;

  /// The clock TTLs are measured on; tests move it instead of waiting.
  static DateTime Function() clock = DateTime.now;

  static final Map<String, ({PlayerCardAvatar avatar, DateTime at})> _answers =
      {};
  static final Map<String, Future<PlayerCardAvatar>> _inFlight = {};

  /// Ids waiting for the current frame's batch, per server+login.
  static final Map<String, _PendingBatch> _pending = {};

  static String _scope(ApiClient api) => '${api.baseUrl}|${api.token.hashCode}';

  static String _key(ApiClient api, String discordId) =>
      '${_scope(api)}|$discordId';

  /// The cached answer when it is still fresh, else null.
  static PlayerCardAvatar? fresh(ApiClient api, String discordId) {
    final hit = _answers[_key(api, discordId)];
    if (hit == null) return null;
    if (clock().difference(hit.at) >= ttl) return null;
    return hit.avatar;
  }

  static Future<PlayerCardAvatar> load(ApiClient api, String discordId) {
    final hit = fresh(api, discordId);
    if (hit != null) return Future.value(hit);
    final key = _key(api, discordId);
    final pending = _inFlight[key];
    if (pending != null) return pending;
    final completer = Completer<PlayerCardAvatar>();
    _inFlight[key] = completer.future;
    final scope = _scope(api);
    final batch = _pending.putIfAbsent(scope, () {
      // A microtask, not a timer: every row mounting in this frame
      // has registered by the time it runs, and nothing waits.
      scheduleMicrotask(() => _flush(scope));
      return _PendingBatch(api);
    });
    batch.waiting[discordId] = completer;
    return completer.future;
  }

  static void _flush(String scope) {
    final batch = _pending.remove(scope);
    if (batch == null || batch.waiting.isEmpty) return;
    final ids = batch.waiting.keys.toList();
    for (var i = 0; i < ids.length; i += maxBatch) {
      final chunk = ids.sublist(
        i,
        i + maxBatch > ids.length ? ids.length : i + maxBatch,
      );
      _fetchChunk(batch.api, chunk, batch.waiting);
    }
  }

  static Future<void> _fetchChunk(
    ApiClient api,
    List<String> ids,
    Map<String, Completer<PlayerCardAvatar>> waiting,
  ) async {
    try {
      final avatars = await api.getCardAvatars(ids);
      for (final id in ids) {
        // An id the server left out reads as no card yet, never a
        // row stuck loading.
        final avatar = avatars[id] ?? PlayerCardAvatar(discordId: id);
        _answers[_key(api, id)] = (avatar: avatar, at: clock());
        _inFlight.remove(_key(api, id));
        waiting[id]?.complete(avatar);
      }
    } catch (e) {
      // Failures are never cached: a later rebuild asks again.
      for (final id in ids) {
        _inFlight.remove(_key(api, id));
        waiting[id]?.completeError(e);
      }
    }
  }

  /// Drop every cached answer. For tests, and for anything that
  /// knows the heads just changed under us (a mint, a re-pull).
  static void clear() {
    _answers.clear();
    _inFlight.clear();
    _pending.clear();
  }
}

class _PendingBatch {
  final ApiClient api;
  final Map<String, Completer<PlayerCardAvatar>> waiting = {};
  _PendingBatch(this.api);
}

/// A player's avatar head, small and circular, beside their name
/// (Cayden, 2026-12-11). Tapping it goes straight to that
/// player's profile — no card front, no overlay. The circle is
/// the same size in every state, so a row never jumps: while the
/// head loads, when the request fails, and when the player has no
/// card or no image yet, it is a plain neutral person, still
/// tappable (the player behind it is real).
class PlayerAvatarHead extends StatefulWidget {
  final ApiClient api;
  final String discordId;

  /// Shown as the profile's title when the head is tapped.
  final String displayName;

  /// Circle diameter. The default suits list rows (the mini card
  /// it replaces was 26x39); dense spots pass a smaller one.
  final double size;

  const PlayerAvatarHead({
    super.key,
    required this.api,
    required this.discordId,
    required this.displayName,
    this.size = 32,
  });

  /// Head crop for a headshot (stash, placed, normal portrait):
  /// the square art puts the cap and dimpled head in roughly the
  /// top 70%, centred, so a mild top-anchored zoom fills the
  /// circle with the head instead of the shoulders.
  static const double headshotScale = 1.35;

  /// Head crop for full-body art (full_art / championship): the
  /// whole mascot stands in the scene with the head up top, so
  /// the top-anchored zoom goes much further. Deliberately not
  /// tighter — the chunky head is large and its exact height
  /// varies, and a slightly wide crop beats a cut-off chin.
  static const double fullBodyScale = 2.1;

  @override
  State<PlayerAvatarHead> createState() => _PlayerAvatarHeadState();
}

class _PlayerAvatarHeadState extends State<PlayerAvatarHead> {
  PlayerCardAvatar? _avatar;
  Uint8List? _bytes;
  bool _loading = false;

  /// Portrait cache key the current [_bytes] belong to.
  String? _bytesKey;

  @override
  void initState() {
    super.initState();
    _resolve();
  }

  @override
  void didUpdateWidget(covariant PlayerAvatarHead old) {
    super.didUpdateWidget(old);
    if (old.discordId != widget.discordId) {
      _avatar = null;
      _bytes = null;
      _bytesKey = null;
      _resolve();
    } else if (PlayerAvatarCache.fresh(widget.api, widget.discordId) == null) {
      // The cached answer aged out (or the first try failed) and
      // the row rebuilt. Ask again, keeping whatever is on screen
      // meanwhile so nothing flickers.
      _resolve();
    }
  }

  void _resolve() {
    final hit = PlayerAvatarCache.fresh(widget.api, widget.discordId);
    if (hit != null) {
      _avatar = hit;
      _loadBytes(hit);
      return;
    }
    if (_loading) return;
    _loading = true;
    final id = widget.discordId;
    PlayerAvatarCache.load(widget.api, id)
        .then((avatar) {
          if (!mounted || widget.discordId != id) return;
          setState(() {
            _loading = false;
            _avatar = avatar;
          });
          _loadBytes(avatar);
        })
        .catchError((_) {
          // Keep the neutral person (or the head already shown); a
          // later rebuild retries, since failures are never cached.
          if (mounted && widget.discordId == id) {
            setState(() => _loading = false);
          }
        });
  }

  /// Generated-portrait bytes through the card's own
  /// [GeneratedPortraitCache], under the same URL|ready|version
  /// key the card uses: a head and that player's profile card
  /// share one download, whichever mounted first, and ten rows of
  /// the same player fetch once. Bundled assets need no bytes.
  void _loadBytes(PlayerCardAvatar avatar) {
    final url = avatar.avatarUrl;
    if (avatar.avatarAsset != null || url == null) return;
    final key = '$url|ready|${avatar.portraitVersion}';
    if (key == _bytesKey) return;
    _bytesKey = key;
    _bytes = GeneratedPortraitCache.bytesFor(key);
    if (_bytes != null) return;
    GeneratedPortraitCache.fetch(
          key,
          () => widget.api.fetchCardPortrait(
            url,
            version: avatar.portraitVersion,
          ),
        )
        .then((bytes) {
          if (!mounted || _bytesKey != key) return;
          setState(
            () => _bytes = (bytes != null && bytes.isNotEmpty) ? bytes : null,
          );
        })
        .catchError((_) {
          // Stay on the neutral person, never a broken image.
          if (mounted && _bytesKey == key) setState(() => _bytes = null);
        });
  }

  @override
  Widget build(BuildContext context) {
    final size = widget.size;
    final avatar = _avatar;
    Widget? image;
    var crop = 'headshot';
    var scale = PlayerAvatarHead.headshotScale;
    if (avatar?.avatarAsset != null) {
      // Bundled art is always a headshot, whatever the pull's
      // artwork kind says (a full-art portrait still generating
      // falls back to the stash head).
      image = Image.asset(
        avatar!.avatarAsset!,
        key: const Key('avatar-head-image'),
        fit: BoxFit.cover,
        alignment: Alignment.topCenter,
        width: size,
        height: size,
        // Decode near display size, not the 1600px stash original.
        cacheWidth: (size * scale * 3).round(),
        errorBuilder: (context, error, stackTrace) => const SizedBox.shrink(),
      );
    } else if (_bytes != null) {
      final kind = avatar?.artworkKind;
      if (kind == 'full_art' || kind == 'championship') {
        crop = kind!;
        scale = PlayerAvatarHead.fullBodyScale;
      }
      image = Image.memory(
        _bytes!,
        key: const Key('avatar-head-image'),
        fit: BoxFit.cover,
        alignment: Alignment.topCenter,
        width: size,
        height: size,
        cacheWidth: (size * scale * 3).round(),
        gaplessPlayback: true,
        errorBuilder: (context, error, stackTrace) => const SizedBox.shrink(),
      );
    }
    final scheme = Theme.of(context).colorScheme;
    return GestureDetector(
      key: const Key('player-avatar-head'),
      behavior: HitTestBehavior.opaque,
      onTap: () => Navigator.of(context).push(
        MaterialPageRoute(
          builder: (_) => PlayerProfileScreen(
            api: widget.api,
            discordId: widget.discordId,
            displayName: widget.displayName,
          ),
        ),
      ),
      child: Container(
        width: size,
        height: size,
        decoration: BoxDecoration(
          shape: BoxShape.circle,
          color: scheme.surfaceContainerHighest,
          border: Border.all(color: scheme.outlineVariant),
        ),
        child: image == null
            ? Icon(
                Icons.person,
                key: const Key('avatar-head-placeholder'),
                size: size * 0.62,
                color: scheme.onSurfaceVariant,
              )
            : ClipOval(
                child: Transform.scale(
                  key: Key('avatar-head-crop-$crop'),
                  scale: scale,
                  alignment: Alignment.topCenter,
                  child: image,
                ),
              ),
      ),
    );
  }
}
