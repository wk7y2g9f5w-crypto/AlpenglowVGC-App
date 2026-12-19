import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import 'package:image_picker/image_picker.dart';

import '../models/models.dart';
import '../services/api_client.dart';
import '../services/auth.dart';
import '../widgets/avatar_head.dart';
import '../widgets/common.dart';
import '../widgets/repull_card_dialog.dart';
import 'pack_open_screen.dart';

/// Player card options (Cayden, 2026-12-19): every trading-card
/// setting that used to sit inline on the Profile tab lives here
/// now, behind the one "Player card options" button at the top of
/// Profile. The live card display itself stays on Profile — this
/// screen is only the controls: card photo (portrait likeness),
/// re-pull, Cayden's card regeneration, and the mint-by-username
/// form for players who don't have a card yet. Everything works
/// exactly as it did on Profile (same endpoints, same
/// confirmations — including the foiled re-pull two-step).
class PlayerCardOptionsScreen extends StatefulWidget {
  final AuthService auth;
  final SettingsService settings;

  /// The signed-in player (from Profile's own load): drives the
  /// Cayden-only regeneration block and the re-pull identity.
  final PlayerMe me;

  /// API client to use instead of building one from settings +
  /// auth. Tests inject a fake; the app never sets it.
  final ApiClient? api;

  const PlayerCardOptionsScreen(
      {super.key,
      required this.auth,
      required this.settings,
      required this.me,
      this.api});

  @override
  State<PlayerCardOptionsScreen> createState() =>
      _PlayerCardOptionsScreenState();
}

class _PlayerCardOptionsScreenState
    extends State<PlayerCardOptionsScreen> {
  /// The player's trading card, loaded independently here so the
  /// controls always act on the current card.
  TradingCard? _card;
  _CardOptionsState _cardState = _CardOptionsState.loading;

  /// True while Cayden's card regeneration is running (Cayden,
  /// 2026-12-10; first regen each season free, additional ones
  /// charged, no cap — 2026-12-10 13:15 MST).
  bool _cardRegenerating = false;

  /// True while the player's own card re-pull is running (Cayden,
  /// 2026-12-10 10:19 MST; 1 free re-roll per tournament, no
  /// stacking — 2026-12-10 10:39 MST).
  bool _cardRepulling = false;

  /// Poll timer while a portrait is generating: re-fetches the card
  /// every few seconds so the finished portrait appears without a
  /// manual refresh (Cayden, 2026-12-10 — auto queue and run).
  /// Only runs while the portrait is 'pending'; null otherwise.
  Timer? _portraitPoll;

  /// True while a card photo is being picked or uploaded.
  bool _photoBusy = false;

  /// Golf+ username typed in the app for the in-app mint path
  /// (Cayden, 2026-12-09): being in the Discord server plus a Golf+
  /// username is enough for a card — Discord verification is not
  /// required.
  final _usernameCtrl = TextEditingController();
  bool _mintBusy = false;

  ApiClient get _api =>
      widget.api ??
      ApiClient(
          baseUrl: widget.settings.baseUrl, token: widget.auth.token ?? '');

  @override
  void initState() {
    super.initState();
    _loadCard();
  }

  @override
  void dispose() {
    _stopPortraitPoll();
    _usernameCtrl.dispose();
    super.dispose();
  }

  /// Start polling the card while its portrait is 'pending', so a
  /// background generation shows up on its own (Cayden, 2026-12-10
  /// — no manual refresh). Silent: never shows a spinner, never
  /// touches the card state on a failed tick. Stops the moment the
  /// status leaves 'pending' (ready / failed / none).
  void _maybeStartPortraitPoll() {
    if (_card?.portraitPending != true || _portraitPoll != null) return;
    _portraitPoll = Timer.periodic(const Duration(seconds: 5), (_) async {
      if (!mounted) return;
      try {
        final card = await _api.getMyTradingCard();
        if (!mounted) return;
        if (card == null) {
          _stopPortraitPoll();
          return;
        }
        setState(() => _card = card);
        if (!card.portraitPending) _stopPortraitPoll();
      } catch (_) {
        // Transient — keep polling; the next tick retries.
      }
    });
  }

  void _stopPortraitPoll() {
    _portraitPoll?.cancel();
    _portraitPoll = null;
  }

  /// Load the trading card. GET never auto-mints, so when there is
  /// no card yet we mint once (idempotent), matching Profile's own
  /// load. (The first-view pack opening ceremony stays on Profile;
  /// it is not repeated here.) Any failure degrades to an empty
  /// state — never a crash.
  Future<void> _loadCard() async {
    _stopPortraitPoll();
    setState(() => _cardState = _CardOptionsState.loading);
    try {
      final card =
          await _api.getMyTradingCard() ?? await _api.mintMyTradingCard();
      if (!mounted) return;
      setState(() {
        _card = card;
        _cardState = _CardOptionsState.ready;
      });
      _maybeStartPortraitPoll();
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _card = null;
        _cardState = e.code == 'no_gate_profile'
            ? _CardOptionsState.noGateProfile
            : _CardOptionsState.error;
      });
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _card = null;
        _cardState = _CardOptionsState.error;
      });
    }
  }

  /// In-app mint: the player types their Golf+ username and gets
  /// their card without verifying in Discord (Cayden, 2026-12-09).
  /// The server checks guild membership, the exact Golf+ match, and
  /// that the username isn't linked to another Discord account.
  Future<void> _mintByUsername() async {
    final username = _usernameCtrl.text.trim();
    if (username.isEmpty) {
      showSnack(context, 'Enter your Golf+ username first.',
          error: true);
      return;
    }
    if (_mintBusy) return;
    setState(() => _mintBusy = true);
    try {
      final card = await _api.mintByUsername(username);
      PlayerAvatarCache.clear();
      if (!mounted) return;
      setState(() {
        _card = card;
        _cardState = _CardOptionsState.ready;
      });
      _maybeStartPortraitPoll();
      // New card, minted in-app: reveal it with the interactive
      // pack opening (Cayden, 2026-12-10 18:29 MST) instead of a
      // snackbar — the pack IS the announcement. The helper no-ops
      // when this serial was already opened (idempotent re-mint).
      showCardPackOpening(context,
          card: card, portraitFetcher: _api.fetchCardPortrait);
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } catch (e) {
      if (mounted) {
        showSnack(context, 'Couldn\'t mint your card: $e', error: true);
      }
    } finally {
      if (mounted) setState(() => _mintBusy = false);
    }
  }

  /// Cayden-only card regeneration: rarity, foil and pull artwork
  /// only, same serial; complete stats stay locked to the season
  /// mint snapshot. First each season free, then server-driven
  /// price, no cap. Confirmation first.
  Future<void> _regenerateCard(String discordId) async {
    final cost = _card?.regenCostCredits ?? 0;
    final confirmed = await showRegenerateCardDialog(
      context,
      ownCard: true,
      cost: cost,
    );
    if (confirmed != true || _cardRegenerating) return;
    setState(() => _cardRegenerating = true);
    try {
      final card = await _api.regenerateTradingCard(discordId);
      PlayerAvatarCache.clear(); // heads show the new card
      if (!mounted) return;
      setState(() {
        _card = card;
        _cardState = _CardOptionsState.ready;
      });
      _maybeStartPortraitPoll();
      showSnack(context, 'Card regenerated.');
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } catch (e) {
      if (mounted) {
        showSnack(context, 'Card regeneration failed: $e', error: true);
      }
    } finally {
      if (mounted) setState(() => _cardRegenerating = false);
    }
  }

  /// Player card re-pull (Cayden, 2026-12-10 10:19 MST): a
  /// deliberate re-roll of your OWN card — results rarity, foil
  /// and pull artwork, locked season stats, same serial, old version
  /// saved to history first. 1 free re-roll per tournament you are
  /// registered in, no stacking (2026-12-10 10:39 MST); extra
  /// re-pulls cost the server-driven price (0 for now). A foil
  /// pull gets a 1-in-5 shot at a bonus portrait regeneration at
  /// a championship venue. Confirmation first: this rewrites the
  /// card.
  Future<void> _repullCard() async {
    final me = widget.me;
    final card = _card;
    if (card == null) return;
    final freeCount = card.freeRepullsAvailable;
    final cost = card.repullCostCredits;
    final isCayden = me.discordId == PlayerMe.caydenDiscordId;
    // Foiled card: a second explicit warning before any pack
    // (Cayden, 2026-12-11) — see confirmRepullCard.
    final confirmed = await confirmRepullCard(
      context,
      card: card,
      freeCount: freeCount,
      cost: cost,
      canChooseAllPacks: isCayden,
    );
    if (!confirmed || _cardRepulling) return;
    setState(() => _cardRepulling = true);
    try {
      // Pack tiers: normal players get Bunker on a free re-pull
      // and only priced/openable tiers when paid. Cayden alone may
      // do real re-pulls from all five packs even free or at 0
      // credits (2026-12-11); the server re-checks his authenticated
      // ID. A failed tier fetch falls back to Bunker only.
      final isFree = freeCount > 0;
      List<PackTier> available = const [PackTier.bunker];
      if (isCayden || !isFree) {
        try {
          final tiers = await _api.getPackTiers();
          final offered = isCayden
              ? tiers
              : tiers.where((t) => t.isOpenable).toList();
          if (offered.isNotEmpty) available = offered;
        } catch (_) {
          available = const [PackTier.bunker];
        }
      }
      if (!mounted) return;
      // A re-pull gets the pack opening too (Cayden, 2026-12-10
      // 18:29 MST) — forced, because a re-pull keeps the same
      // serial and the once-per-serial flag would otherwise
      // suppress it. The roll happens when the slice completes,
      // inside the pack flow — backing out before the slice
      // consumes nothing.
      CardRepullResult? repullResult;
      final revealed = await showCardPackOpening(context,
          card: card,
          portraitFetcher: _api.fetchCardPortrait,
          packTier: PackTier.bunker,
          availableTiers: available,
          baseCost: cost,
          freeOpening: isFree,
          rollCard: (tierId) async {
            repullResult =
                await _api.repullMyTradingCard(packTier: tierId);
            return repullResult!.card;
          },
          force: true);
      if (!mounted) return;
      if (revealed != null) {
        PlayerAvatarCache.clear(); // heads show the new card
        setState(() {
          _card = revealed;
          _cardState = _CardOptionsState.ready;
        });
        _maybeStartPortraitPoll();
        showSnack(
            context,
            repullResult?.portraitBonus == true
                ? 'Card re-pulled. Bonus portrait generating — it will '
                    'appear on the card when ready.'
                : 'Card re-pulled.');
      } else if (repullResult != null) {
        // Backed out after the roll: the card changed server-side,
        // so reload it plainly (no pack — the ceremony already
        // happened).
        PlayerAvatarCache.clear();
        final fresh = await _api.getMyTradingCard();
        if (!mounted) return;
        if (fresh != null) {
          setState(() {
            _card = fresh;
            _cardState = _CardOptionsState.ready;
          });
          _maybeStartPortraitPoll();
        }
      }
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } catch (e) {
      if (mounted) {
        showSnack(context, 'Card re-pull failed: $e', error: true);
      }
    } finally {
      if (mounted) setState(() => _cardRepulling = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Player card options')),
      body: _body(),
    );
  }

  Widget _body() {
    switch (_cardState) {
      case _CardOptionsState.loading:
        return const Center(child: CircularProgressIndicator());
      case _CardOptionsState.ready:
        final card = _card;
        if (card == null) return const SizedBox.shrink();
        return ListView(
          padding: const EdgeInsets.all(16),
          children: [
            // Cayden only (Cayden, 2026-12-10): the full card
            // regeneration — rarity, foil and artwork only; complete
            // season stats locked. First each season is free;
            // additional ones cost the server-driven price, no cap.
            // A minted card is otherwise locked.
            if (widget.me.discordId == PlayerMe.caydenDiscordId) ...[
              const Text(
                  'First regeneration each season is free — rarity, '
                  'foil and pull artwork only. Your complete stats '
                  'stay locked to this season\'s mint snapshot.',
                  style: TextStyle(color: Colors.grey)),
              const SizedBox(height: 8),
              Align(
                alignment: Alignment.centerLeft,
                child: OutlinedButton.icon(
                  onPressed: _cardRegenerating
                      ? null
                      : () => _regenerateCard(widget.me.discordId),
                  icon: _cardRegenerating
                      ? const SizedBox(
                          width: 18,
                          height: 18,
                          child: CircularProgressIndicator(strokeWidth: 2))
                      : const Icon(Icons.autorenew, size: 18),
                  label: const Text('Regenerate card'),
                ),
              ),
              const SizedBox(height: 12),
            ],
            // Re-pull your own card (Cayden, 2026-12-10 10:19
            // MST): results rarity, foil and pull artwork; locked
            // season stats, same serial, old version in history.
            // 1 free re-roll per tournament you are registered in,
            // no stacking; extra re-pulls cost the server-driven
            // price (0 for now). Available to every player, not
            // just Cayden — the Cayden-only regen above is separate.
            Text(
                card.freeRepullsAvailable > 0
                    ? 'You have ${card.freeRepullsAvailable} free '
                        'card re-roll${card.freeRepullsAvailable == 1 ? '' : 's'} '
                        'left — 1 per tournament you\'re in.'
                    : 'Re-pull your card for ${card.repullCostCredits == 0 ? '0 credits for now' : '${card.repullCostCredits} credits'}.',
                style: const TextStyle(color: Colors.grey)),
            const SizedBox(height: 8),
            Align(
              alignment: Alignment.centerLeft,
              child: OutlinedButton.icon(
                onPressed: _cardRepulling ? null : _repullCard,
                icon: _cardRepulling
                    ? const SizedBox(
                        width: 18,
                        height: 18,
                        child: CircularProgressIndicator(strokeWidth: 2))
                    : const Icon(Icons.casino, size: 18),
                label: const Text('Re-pull my card'),
              ),
            ),
            const SizedBox(height: 12),
            _buildCardPhotoSection(card),
          ],
        );
      case _CardOptionsState.noGateProfile:
        // Two ways to get a card (Cayden, 2026-12-09): type your
        // Golf+ username here, or verify in Discord. Either one is
        // enough — the only other requirement is being in the server.
        return ListView(
          padding: const EdgeInsets.all(16),
          children: [
            Card(
              margin: EdgeInsets.zero,
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Row(
                      children: [
                        Icon(Icons.style_outlined),
                        SizedBox(width: 8),
                        Expanded(
                          child: Text('No trading card yet',
                              style: TextStyle(fontWeight: FontWeight.bold)),
                        ),
                      ],
                    ),
                    const SizedBox(height: 8),
                    const Text(
                      'Enter your Golf+ username exactly as it appears '
                      'in-game — as long as you\'re in the Alpenglow '
                      'Discord server, that\'s all you need for a card.',
                      style: TextStyle(color: Colors.grey),
                    ),
                    const SizedBox(height: 8),
                    TextField(
                      controller: _usernameCtrl,
                      decoration: const InputDecoration(
                        labelText: 'Golf+ username',
                        hintText: 'Exactly as it appears in-game',
                        border: OutlineInputBorder(),
                      ),
                      textCapitalization: TextCapitalization.none,
                      autocorrect: false,
                      onSubmitted: (_) => _mintByUsername(),
                    ),
                    const SizedBox(height: 8),
                    FilledButton.icon(
                      onPressed: _mintBusy ? null : _mintByUsername,
                      icon: _mintBusy
                          ? const SizedBox(
                              width: 18,
                              height: 18,
                              child:
                                  CircularProgressIndicator(strokeWidth: 2))
                          : const Icon(Icons.style_outlined, size: 18),
                      label: const Text('Get my card'),
                    ),
                    const SizedBox(height: 8),
                    const Text(
                      'Or verify your Golf+ account in Discord — either '
                      'way works.',
                      style: TextStyle(color: Colors.grey),
                    ),
                  ],
                ),
              ),
            ),
          ],
        );
      case _CardOptionsState.error:
        return ListView(
          padding: const EdgeInsets.all(16),
          children: [
            Card(
              margin: EdgeInsets.zero,
              child: ListTile(
                leading: const Icon(Icons.style_outlined),
                title: const Text('Trading card unavailable'),
                subtitle: const Text(
                    'Your card couldn\'t load right now — the rest of '
                    'your profile is unaffected.'),
                trailing: TextButton(
                  onPressed: _loadCard,
                  child: const Text('Retry'),
                ),
              ),
            ),
          ],
        );
    }
  }

  /// Card-photo opt-in (Cayden, 2026-12-09): the photo is ONLY a
  /// likeness reference for generating the card portrait. It is never
  /// shown on the card — the card always shows the generated dimpled
  /// golf-ball-head portrait — and it can be removed at any time, in
  /// which case the portrait falls back to the random features stored
  /// on the card. The reference can be a photo the player takes, or
  /// their Golf+ avatar photo (pulled from their verified Golf+
  /// account — that is what makes it "of them"). One reference per
  /// player; picking one replaces the other.
  Widget _buildCardPhotoSection(TradingCard card) {
    final source = card.avatarSource;
    final hasPhoto = card.hasCardPhoto;
    final isGolfplus = source == 'golfplus';
    return Card(
      margin: EdgeInsets.zero,
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Icon(Icons.photo_camera_outlined, size: 20),
                const SizedBox(width: 8),
                const Expanded(
                  child: Text('Card photo (optional)',
                      style:
                          TextStyle(fontWeight: FontWeight.bold)),
                ),
                if (hasPhoto)
                  Chip(
                    label: Text(isGolfplus
                        ? 'Golf+ avatar on file'
                        : 'Photo on file'),
                    visualDensity: VisualDensity.compact,
                  ),
              ],
            ),
            const SizedBox(height: 4),
            Text(
              isGolfplus
                  ? 'Your Golf+ avatar is on file as the likeness '
                      'reference for your card portrait. It is never '
                      'shown on the card — the card always shows a '
                      'dimpled golf-ball-head portrait.'
                  : hasPhoto
                      ? 'Your photo is on file as the likeness reference for '
                          'your card portrait. It is never shown on the card '
                          '— the card always shows a dimpled golf-ball-head '
                          'portrait.'
                      : 'Take a photo and your card portrait can look like '
                          'you (as a dimpled golf-ball head, Josh style), '
                          'or use your Golf+ avatar instead. Skip it and '
                          'your portrait uses random features instead. '
                          'The photo is never shown on the card.',
              style: const TextStyle(color: Colors.grey),
            ),
            PortraitStatusNotes(card: card),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              children: [
                FilledButton.icon(
                  onPressed: _photoBusy ? null : _pickCardPhoto,
                  icon: const Icon(Icons.photo_camera, size: 18),
                  label: Text(
                      hasPhoto ? 'Replace photo' : 'Take card photo'),
                ),
                if (!isGolfplus)
                  OutlinedButton.icon(
                    onPressed: _photoBusy ? null : _useGolfplusAvatar,
                    icon: const Icon(Icons.sports_esports_outlined,
                        size: 18),
                    label: const Text('Use my Golf+ avatar'),
                  ),
                if (isGolfplus)
                  OutlinedButton.icon(
                    onPressed: _photoBusy ? null : _removeGolfplusAvatar,
                    icon: const Icon(Icons.delete_outline, size: 18),
                    label: const Text('Remove Golf+ avatar'),
                  ),
                if (hasPhoto && !isGolfplus)
                  OutlinedButton.icon(
                    onPressed: _photoBusy ? null : _removeCardPhoto,
                    icon: const Icon(Icons.delete_outline, size: 18),
                    label: const Text('Remove photo'),
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _useGolfplusAvatar() async {
    if (_photoBusy) return;
    setState(() => _photoBusy = true);
    try {
      final result = await _api.useGolfplusAvatar();
      if (!mounted) return;
      showSnack(
          context,
          result['placed'] == true
              ? 'Your portrait is placed — your Golf+ avatar is '
                  "saved but won't generate a new portrait."
              : 'Golf+ avatar saved — it will be used as the likeness '
                  'for your portrait.');
      await _loadCard();
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } catch (e) {
      if (mounted) {
        showSnack(context, 'Couldn\'t use your Golf+ avatar: $e',
            error: true);
      }
    } finally {
      if (mounted) setState(() => _photoBusy = false);
    }
  }

  Future<void> _removeGolfplusAvatar() async {
    if (_photoBusy) return;
    setState(() => _photoBusy = true);
    try {
      await _api.removeGolfplusAvatar();
      if (!mounted) return;
      showSnack(context,
          'Golf+ avatar removed — your portrait will use the random '
          'features on your card.');
      await _loadCard();
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } catch (e) {
      if (mounted) {
        showSnack(context, 'Couldn\'t remove the Golf+ avatar: $e',
            error: true);
      }
    } finally {
      if (mounted) setState(() => _photoBusy = false);
    }
  }

  Future<void> _pickCardPhoto() async {
    if (_photoBusy) return;
    setState(() => _photoBusy = true);
    try {
      // Camera on phones; the web has no camera source in
      // image_picker, so it opens the file picker there instead.
      final picked = await ImagePicker().pickImage(
        source: kIsWeb ? ImageSource.gallery : ImageSource.camera,
        maxWidth: 1024,
        maxHeight: 1024,
        imageQuality: 85,
      );
      if (picked == null) return;
      final bytes = await picked.readAsBytes();
      final contentType =
          picked.mimeType ?? _mimeForName(picked.name);
      if (contentType == null) {
        if (mounted) {
          showSnack(context,
              'That file type isn\'t supported — use a JPEG, PNG or '
              'WebP photo.',
              error: true);
        }
        return;
      }
      final result = await _api.uploadCardPhoto(
        bytes: bytes,
        filename: picked.name,
        contentType: contentType,
      );
      if (!mounted) return;
      showSnack(
          context,
          result['placed'] == true
              ? 'Your portrait is placed — this photo is saved but '
                  "won't generate a new portrait."
              : 'Card photo saved — it will be used as the likeness '
                  'for your portrait.');
      await _loadCard();
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } catch (e) {
      if (mounted) {
        showSnack(context, 'Photo upload failed: $e', error: true);
      }
    } finally {
      if (mounted) setState(() => _photoBusy = false);
    }
  }

  Future<void> _removeCardPhoto() async {
    if (_photoBusy) return;
    setState(() => _photoBusy = true);
    try {
      await _api.deleteCardPhoto();
      if (!mounted) return;
      showSnack(context,
          'Card photo removed — your portrait will use the random '
          'features on your card.');
      await _loadCard();
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } catch (e) {
      if (mounted) {
        showSnack(context, 'Couldn\'t remove the photo: $e',
            error: true);
      }
    } finally {
      if (mounted) setState(() => _photoBusy = false);
    }
  }

  String? _mimeForName(String name) {
    final ext = name.split('.').last.toLowerCase();
    return switch (ext) {
      'jpg' || 'jpeg' => 'image/jpeg',
      'png' => 'image/png',
      'webp' => 'image/webp',
      _ => null,
    };
  }
}

/// Trading-card load outcome on the card options screen.
enum _CardOptionsState {
  /// First load in flight.
  loading,

  /// Card loaded; the options act on it.
  ready,

  /// Mint answered 404 no_gate_profile: the player hasn't verified
  /// Golf+ in Discord yet, so the mint-by-username form shows.
  noGateProfile,

  /// Anything else went wrong loading/minting the card.
  error,
}

/// The status notes under "Card photo (optional)": the portrait
/// lock ("Your portrait is set until" plus the date, Cayden
/// 2026-12-09 -- portrait rules) and the placed-portrait note (a
/// saved photo never generates for a placed portrait). A separate
/// widget so tests can drive it with a bare TradingCard -- the full
/// options screen needs auth + settings scaffolding to pump.
class PortraitStatusNotes extends StatelessWidget {
  final TradingCard card;

  const PortraitStatusNotes({super.key, required this.card});

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (card.portraitLocked)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(
              'Your portrait is set until '
              '${DateFormat('MMM d, yyyy').format(card.nextPortraitEligibleAt!)}'
              ' — a new portrait is allowed 8 months after the last one.',
              style: const TextStyle(fontWeight: FontWeight.w600),
            ),
          ),
        if (card.placed && card.hasCardPhoto)
          const Padding(
            padding: EdgeInsets.only(top: 8),
            child: Text(
              'Your portrait is placed — this photo is saved but '
              "won't generate a new portrait.",
              style: TextStyle(fontWeight: FontWeight.w600),
            ),
          ),
      ],
    );
  }
}
