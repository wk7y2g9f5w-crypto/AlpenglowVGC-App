import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import 'package:image_picker/image_picker.dart';

import '../models/models.dart';
import '../services/api_client.dart';
import '../services/auth.dart';
import '../services/timezones.dart';
import '../widgets/card_vault_indicator.dart';
import '../widgets/common.dart';
import '../widgets/mini_player_card.dart';
import '../widgets/repull_card_dialog.dart';
import '../widgets/shot_stats_view.dart';
import '../widgets/trading_card.dart';
import 'card_vault_screen.dart';
import 'pack_open_screen.dart';
import 'round_history_screen.dart';

/// Profile: timezone picker, Golf+ handle, my stats, my registrations.
class ProfileScreen extends StatefulWidget {
  final AuthService auth;
  final SettingsService settings;

  /// True while the app shell is gating this user (no Golf+ username
  /// on file): shows the explainer banner at the top.
  final bool gateActive;

  /// Called with the saved Golf+ username after a successful profile
  /// save, so the shell can lift (or re-apply) the gate.
  final ValueChanged<String>? onHandleSaved;

  const ProfileScreen(
      {super.key,
      required this.auth,
      required this.settings,
      this.gateActive = false,
      this.onHandleSaved});

  @override
  State<ProfileScreen> createState() => _ProfileScreenState();
}

class _ProfileScreenState extends State<ProfileScreen> {
  late Future<_ProfileData> _future;
  final _tzCtrl = TextEditingController();
  final _handleCtrl = TextEditingController();
  bool _saving = false;

  /// Local copy of the stats-privacy toggle; seeded from me.statsPrivate
  /// on each load. Null until the first load completes.
  bool? _statsPrivate;

  /// The player's trading card, loaded independently of the profile
  /// load so a card failure never blocks the rest of the screen.
  TradingCard? _card;
  _CardState _cardState = _CardState.loading;
  bool _cardRefreshing = false;

  /// True while Cayden's card regeneration is running (Cayden,
  /// 2026-12-10; first regen each season free, additional ones
  /// charged, no cap — 2026-12-10 13:15 MST).
  bool _cardRegenerating = false;

  /// True while the player's own card re-pull is running (Cayden,
  /// 2026-12-10 10:19 MST; 1 free re-roll per tournament, no
  /// stacking — 2026-12-10 10:39 MST).
  bool _cardRepulling = false;

  /// True while the quick "Use current card" switch is running.
  bool _cardVaultBusy = false;

  /// Poll timer while a portrait is generating: re-fetches the card
  /// every few seconds so the finished portrait appears without a
  /// manual refresh (Cayden, 2026-12-10 — auto queue and run).
  /// Only runs while the LIVE portrait is 'pending' (a displayed
  /// Vault snapshot's frozen portrait never drives this); null
  /// otherwise.
  Timer? _portraitPoll;

  /// True while a card photo is being picked or uploaded.
  bool _photoBusy = false;

  /// Golf+ username typed in the app for the in-app mint path
  /// (Cayden, 2026-12-09): being in the Discord server plus a Golf+
  /// username is enough for a card — Discord verification is not
  /// required.
  final _usernameCtrl = TextEditingController();
  bool _mintBusy = false;

  ApiClient get _api => ApiClient(
      baseUrl: widget.settings.baseUrl, token: widget.auth.token ?? '');

  @override
  void initState() {
    super.initState();
    _future = _load();
    _loadCard();
  }

  @override
  void dispose() {
    _stopPortraitPoll();
    _tzCtrl.dispose();
    _handleCtrl.dispose();
    _usernameCtrl.dispose();
    super.dispose();
  }

  /// Start polling the card while its portrait is 'pending', so a
  /// background generation shows up on its own (Cayden, 2026-12-10
  /// — no manual refresh). Silent: never shows a spinner, never
  /// touches the card state on a failed tick. Stops the moment the
  /// status leaves 'pending' (ready / failed / none).
  void _maybeStartPortraitPoll() {
    if (_card?.livePortraitPending != true || _portraitPoll != null) return;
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
        if (!card.livePortraitPending) _stopPortraitPoll();
      } catch (_) {
        // Transient — keep polling; the next tick retries.
      }
    });
  }

  void _stopPortraitPoll() {
    _portraitPoll?.cancel();
    _portraitPoll = null;
  }

  /// What Profile should show after an action that changed the LIVE
  /// card (refresh, regeneration, re-pull reveal). With no Vault
  /// selection that is the live response itself. With a Vault card
  /// displayed, the selection is preserved server-side, so reload
  /// the displayed card (frozen snapshot + fresh live controls)
  /// instead of letting the live response take over the profile.
  /// If that reload hiccups, keep the Vault card already on screen:
  /// it is still the displayed card, only its controls are stale.
  Future<TradingCard> _cardAfterLiveChange({
    required TradingCard? before,
    required TradingCard live,
  }) async {
    final vaultDisplayed = before?.isVaultCard == true ||
        before?.displayedVaultId != null ||
        live.displayedVaultId != null;
    if (!vaultDisplayed) return live;
    try {
      return await _api.getMyTradingCard() ??
          (before?.isVaultCard == true ? before! : live);
    } catch (_) {
      return before?.isVaultCard == true ? before! : live;
    }
  }

  /// Open the Card Vault; it hands back the newly displayed card
  /// when the selection changed, so Profile never shows the old one.
  Future<void> _openCardVault() async {
    final changed = await Navigator.of(context).push<TradingCard>(
      MaterialPageRoute(builder: (_) => CardVaultScreen(api: _api)),
    );
    if (!mounted || changed == null) return;
    setState(() {
      _card = changed;
      _cardState = _CardState.ready;
    });
    _maybeStartPortraitPoll();
  }

  /// Quick switch from a displayed Vault card back to the live
  /// current card (the Vault screen has the same action).
  Future<void> _useCurrentCard() async {
    if (_cardVaultBusy) return;
    setState(() => _cardVaultBusy = true);
    try {
      final result = await _api.setDisplayedVaultCard(null);
      PlayerCardCache.clear(); // minis show the new displayed card
      if (!mounted) return;
      setState(() {
        _card = result.card;
        _cardState = _CardState.ready;
      });
      _maybeStartPortraitPoll();
      showSnack(context, 'Your current card is on your profile.');
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } catch (e) {
      if (mounted) {
        showSnack(context, 'Could not switch cards: $e', error: true);
      }
    } finally {
      if (mounted) setState(() => _cardVaultBusy = false);
    }
  }

  Future<_ProfileData> _load() async {
    final me = await _api.getMe();
    Map<String, dynamic> stats = {};
    try {
      stats = await _api.getMyStats();
    } on ApiException {
      // Stats are nice-to-have.
    }
    PlayerShotStats? shotStats;
    try {
      shotStats = await _api.getPlayerStats('me');
    } catch (_) {
      // Shot stats are nice-to-have.
    }
    List<Tournament> mine = [];
    try {
      final all = await _api.getTournaments();
      mine = all.where((t) => t.registered).toList();
    } on ApiException {
      // Registrations are nice-to-have.
    }
    return _ProfileData(
        me: me, stats: stats, shotStats: shotStats, registrations: mine);
  }

  Future<void> _refresh() async {
    // Re-seed the privacy toggle from the server on refresh.
    _statsPrivate = null;
    final f = _load();
    setState(() => _future = f);
    await f.then((d) {
      _tzCtrl.text = d.me.timezone ?? '';
      _handleCtrl.text = d.me.golfplusHandle ?? '';
    });
  }

  /// Load the trading card. GET never auto-mints, so when there is no
  /// card yet we mint once (idempotent) so a verified player sees
  /// theirs immediately. Any failure degrades to an empty state —
  /// never a crash, never a blocked Profile screen.
  Future<void> _loadCard() async {
    _stopPortraitPoll();
    setState(() => _cardState = _CardState.loading);
    try {
      final card =
          await _api.getMyTradingCard() ?? await _api.mintMyTradingCard();
      if (!mounted) return;
      setState(() {
        _card = card;
        _cardState = _CardState.ready;
      });
      _maybeStartPortraitPoll();
      // First Profile view of a card minted elsewhere (Discord gate
      // verification): the pack opening plays once for that card
      // (Cayden, 2026-12-10 18:29 MST). showCardPackOpening checks
      // the per-serial flag and no-ops when it was already opened
      // (mint-by-username / re-pull paths show it directly).
      // A displayed Vault card is not a first view of the live card,
      // so it never gets the mint ceremony.
      if (!card.isVaultCard) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) {
            showCardPackOpening(context,
                card: card, portraitFetcher: _api.fetchCardPortrait);
          }
        });
      }
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _card = null;
        _cardState = e.code == 'no_gate_profile'
            ? _CardState.noGateProfile
            : _CardState.error;
      });
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _card = null;
        _cardState = _CardState.error;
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
      PlayerCardCache.clear();
      if (!mounted) return;
      setState(() {
        _card = card;
        _cardState = _CardState.ready;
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

  /// Correction/refresh path for the card: re-minting is idempotent
  /// and fills a partial stats snapshot, so this is also how a card
  /// heals after Golf+ was unreachable at mint time.
  Future<void> _refreshCard() async {
    if (_cardRefreshing) return;
    setState(() => _cardRefreshing = true);
    try {
      final before = _card;
      final live = await _api.mintMyTradingCard();
      final card = await _cardAfterLiveChange(before: before, live: live);
      if (!mounted) return;
      setState(() {
        _card = card;
        _cardState = _CardState.ready;
      });
      _maybeStartPortraitPoll();
      showSnack(context, 'Card refreshed.');
    } on ApiException catch (e) {
      if (!mounted) return;
      if (e.code == 'no_gate_profile') {
        setState(() {
          _card = null;
          _cardState = _CardState.noGateProfile;
        });
      } else {
        showSnack(context, friendlyApiMessage(e), error: true);
      }
    } catch (e) {
      if (mounted) {
        showSnack(context, 'Card refresh failed: $e', error: true);
      }
    } finally {
      if (mounted) setState(() => _cardRefreshing = false);
    }
  }

  /// Cayden-only full card regeneration (Cayden, 2026-12-10): a
  /// deliberate re-roll — re-pulls the Golf+ stats and recomputes
  /// rarity, same serial. The first regeneration each season is
  /// free; additional ones cost the server-driven price, no cap
  /// (2026-12-10 13:15 MST). The portrait is untouched.
  /// Confirmation first: this rewrites the card.
  Future<void> _regenerateCard(String discordId) async {
    final cost = _card?.regenCostCredits ?? 0;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Regenerate your card?'),
        content: Text(
            'This pulls fresh Golf+ stats, recalculates your base '
            'rarity from your Alpenglow results, and re-rolls your '
            'foil at regular odds. Your displayed rarity is your '
            'base rarity plus your foil tier, up to Mythic. Your old '
            'card is saved to history. The first '
            'regeneration each season is free; additional '
            'regenerations cost ${cost == 0 ? '0 credits for now' : '$cost credits each'}. '
            'The portrait is not touched.'),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(context).pop(true),
            child: const Text('Regenerate card'),
          ),
        ],
      ),
    );
    if (confirmed != true || _cardRegenerating) return;
    setState(() => _cardRegenerating = true);
    try {
      final before = _card;
      final live = await _api.regenerateTradingCard(discordId);
      final card = await _cardAfterLiveChange(before: before, live: live);
      if (!mounted) return;
      setState(() {
        _card = card;
        _cardState = _CardState.ready;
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
  /// deliberate re-roll of your OWN card — fresh Golf+ stats,
  /// rarity recompute, foil re-roll, same serial, old version
  /// saved to history first. 1 free re-roll per tournament you are
  /// registered in, no stacking (2026-12-10 10:39 MST); extra
  /// re-pulls cost the server-driven price (0 for now). A foil
  /// pull gets a 1-in-5 shot at a bonus portrait regeneration at
  /// a championship venue. Confirmation first: this rewrites the
  /// card.
  Future<void> _repullCard(PlayerMe me) async {
    final card = _card;
    if (card == null) return;
    final freeCount = card.freeRepullsAvailable;
    final cost = card.repullCostCredits;
    final isCayden = me.discordId == PlayerMe.caydenDiscordId;
    final confirmed = await showRepullCardDialog(
      context,
      freeCount: freeCount,
      cost: cost,
      canChooseAllPacks: isCayden,
    );
    if (confirmed != true || _cardRepulling) return;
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
        // The pack revealed the new LIVE card. A Vault selection is
        // preserved server-side, so Profile goes back to showing
        // the selected Vault card (with fresh live controls).
        final displayed =
            await _cardAfterLiveChange(before: card, live: revealed);
        if (!mounted) return;
        setState(() {
          _card = displayed;
          _cardState = _CardState.ready;
        });
        _maybeStartPortraitPoll();
        showSnack(
            context,
            repullResult?.portraitBonus == true
                ? 'Card re-pulled. Bonus portrait generating — it will '
                    'appear on the card when ready.'
                    '${displayed.isVaultCard ? ' Your Vault card is still on your profile.' : ''}'
                : 'Card re-pulled.'
                    '${displayed.isVaultCard ? ' Your Vault card is still on your profile.' : ''}');
      } else if (repullResult != null) {
        // Backed out after the roll: the card changed server-side,
        // so reload it plainly (no pack — the ceremony already
        // happened).
        final fresh = await _api.getMyTradingCard();
        if (!mounted) return;
        if (fresh != null) {
          setState(() {
            _card = fresh;
            _cardState = _CardState.ready;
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

  Widget _buildCardSection(PlayerMe me) {
    switch (_cardState) {
      case _CardState.loading:
        return const SizedBox(
          height: 200,
          child: Center(child: CircularProgressIndicator()),
        );
      case _CardState.ready:
        final card = _card;
        if (card == null) return const SizedBox.shrink();
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                const Text('My trading card',
                    style:
                        TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
                const Spacer(),
                IconButton(
                  icon: _cardRefreshing
                      ? const SizedBox(
                          width: 18,
                          height: 18,
                          child: CircularProgressIndicator(strokeWidth: 2))
                      : const Icon(Icons.refresh),
                  tooltip: 'Refresh card',
                  onPressed: _cardRefreshing ? null : _refreshCard,
                ),
              ],
            ),
            const SizedBox(height: 8),
            TradingCardWidget(
                card: card, portraitFetcher: _api.fetchCardPortrait),
            if (card.isVaultCard) ...[
              const SizedBox(height: 12),
              CardVaultIndicator(card: card),
            ],
            const SizedBox(height: 12),
            const Text(
                'Foil cards are saved to your Vault automatically. '
                'Save a non-foil card yourself, and use any Vault '
                'card on your profile while your live card keeps '
                'changing underneath it.',
                style: TextStyle(color: Colors.grey)),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                FilledButton.icon(
                  key: const Key('profile-card-vault'),
                  onPressed: _cardVaultBusy ? null : _openCardVault,
                  icon: const Icon(Icons.lock_outline, size: 18),
                  label: const Text('Card Vault'),
                ),
                if (card.isVaultCard)
                  OutlinedButton.icon(
                    key: const Key('profile-use-current-card'),
                    onPressed: _cardVaultBusy ? null : _useCurrentCard,
                    icon: _cardVaultBusy
                        ? const SizedBox(
                            width: 18,
                            height: 18,
                            child:
                                CircularProgressIndicator(strokeWidth: 2))
                        : const Icon(Icons.person_outline, size: 18),
                    label: const Text('Use current card'),
                  ),
              ],
            ),
            // Cayden only (Cayden, 2026-12-10): the full card
            // regeneration — stats + rarity, same serial, portrait
            // untouched. First regeneration each season is free;
            // additional ones cost the server-driven price, no cap.
            // A minted card is otherwise locked.
            if (me.discordId == PlayerMe.caydenDiscordId) ...[
              const SizedBox(height: 12),
              const Text(
                  'First regeneration each season is free — rewrites '
                  'your card\'s stats and rarity from Golf+. The '
                  'portrait is not touched.',
                  style: TextStyle(color: Colors.grey)),
              const SizedBox(height: 8),
              Align(
                alignment: Alignment.centerLeft,
                child: OutlinedButton.icon(
                  onPressed: _cardRegenerating
                      ? null
                      : () => _regenerateCard(me.discordId),
                  icon: _cardRegenerating
                      ? const SizedBox(
                          width: 18,
                          height: 18,
                          child: CircularProgressIndicator(strokeWidth: 2))
                      : const Icon(Icons.autorenew, size: 18),
                  label: const Text('Regenerate card'),
                ),
              ),
            ],
            // Re-pull your own card (Cayden, 2026-12-10 10:19
            // MST): fresh Golf+ stats, rarity recompute, foil
            // re-roll, same serial, old version saved to history.
            // 1 free re-roll per tournament you are registered in,
            // no stacking; extra re-pulls cost the server-driven
            // price (0 for now). Available to every player, not
            // just Cayden — the Cayden-only regen above is separate.
            const SizedBox(height: 12),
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
                onPressed:
                    _cardRepulling ? null : () => _repullCard(me),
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
      case _CardState.noGateProfile:
        // Two ways to get a card (Cayden, 2026-12-09): type your
        // Golf+ username here, or verify in Discord. Either one is
        // enough — the only other requirement is being in the server.
        return Card(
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
        );
      case _CardState.error:
        return Card(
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
        showSnack(context, 'Couldn\'t remove the photo: $e', error: true);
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

  Future<void> _save() async {
    final tz = _tzCtrl.text.trim();
    if (tz.isNotEmpty && !isValidTimezone(tz)) {
      showSnack(
          context,
          'That doesn\'t look like a valid IANA timezone '
          '(e.g. America/Denver).',
          error: true);
      return;
    }
    setState(() => _saving = true);
    try {
      await _api.updateMe(
        timezone: tz.isEmpty ? null : tz,
        golfplusHandle: _handleCtrl.text.trim(),
      );
      widget.onHandleSaved?.call(_handleCtrl.text.trim());
      if (mounted) showSnack(context, 'Profile saved.');
      await _refresh();
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } catch (e) {
      if (mounted) showSnack(context, 'Save failed: $e', error: true);
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<void> _toggleStatsPrivate(bool value) async {
    final previous = _statsPrivate ?? false;
    setState(() => _statsPrivate = value);
    try {
      await _api.updateMe(statsPrivate: value);
      if (mounted) {
        showSnack(
            context,
            value
                ? 'Your shot stats are now private — only you can see them.'
                : 'Your shot stats are now visible to other players.');
      }
    } on ApiException catch (e) {
      if (mounted) {
        setState(() => _statsPrivate = previous);
        showSnack(context, friendlyApiMessage(e), error: true);
      }
    } catch (e) {
      if (mounted) {
        setState(() => _statsPrivate = previous);
        showSnack(context, 'Save failed: $e', error: true);
      }
    }
  }

  Future<void> _pickTimezone() async {
    final picked = await showDialog<String>(
      context: context,
      builder: (ctx) {
        String query = '';
        return StatefulBuilder(
          builder: (ctx, setDlg) {
            final filtered = commonTimezones
                .where(
                    (z) => z.toLowerCase().contains(query.toLowerCase()))
                .toList();
            return AlertDialog(
              title: const Text('Pick a timezone'),
              content: SizedBox(
                width: double.maxFinite,
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    TextField(
                      decoration: const InputDecoration(
                        hintText: 'Search…',
                        prefixIcon: Icon(Icons.search),
                        border: OutlineInputBorder(),
                        isDense: true,
                      ),
                      onChanged: (v) => setDlg(() => query = v),
                    ),
                    const SizedBox(height: 8),
                    Flexible(
                      child: ListView.builder(
                        shrinkWrap: true,
                        itemCount: filtered.length,
                        itemBuilder: (c, i) => ListTile(
                          dense: true,
                          title: Text(filtered[i]),
                          onTap: () => Navigator.of(ctx).pop(filtered[i]),
                        ),
                      ),
                    ),
                  ],
                ),
              ),
              actions: [
                TextButton(
                    onPressed: () => Navigator.of(ctx).pop(),
                    child: const Text('Cancel')),
              ],
            );
          },
        );
      },
    );
    if (picked != null) setState(() => _tzCtrl.text = picked);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Profile')),
      body: AsyncBody<_ProfileData>(
        future: _future,
        onRefresh: _refresh,
        builder: (context, data) {
          if (_tzCtrl.text.isEmpty && data.me.timezone != null) {
            _tzCtrl.text = data.me.timezone!;
          }
          if (_handleCtrl.text.isEmpty && data.me.golfplusHandle != null) {
            _handleCtrl.text = data.me.golfplusHandle!;
          }
          _statsPrivate ??= data.me.statsPrivate;
          final tzText = _tzCtrl.text;
          return ListView(
            padding: const EdgeInsets.all(16),
            children: [
              _buildCardSection(data.me),
              const SizedBox(height: 20),
              if (widget.gateActive &&
                  (data.me.golfplusHandle == null ||
                      data.me.golfplusHandle!.trim().isEmpty)) ...[
                Container(
                  padding: const EdgeInsets.symmetric(
                      horizontal: 12, vertical: 10),
                  decoration: BoxDecoration(
                    color: Colors.amber.shade50,
                    borderRadius: BorderRadius.circular(8),
                    border: Border.all(color: Colors.amber.shade700),
                  ),
                  child: const Row(
                    children: [
                      Icon(Icons.lock_outline, size: 20),
                      SizedBox(width: 8),
                      Expanded(
                        child: Text(
                            'One thing first: add your Golf+ username '
                            'below and tap Save profile — the rest of '
                            'the app unlocks as soon as it\'s set.'),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 16),
              ],
              Row(
                children: [
                  MiniPlayerCard(
                      api: _api, discordId: data.me.discordId, width: 37),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(data.me.displayName,
                            style: const TextStyle(
                                fontSize: 20,
                                fontWeight: FontWeight.bold)),
                        if (data.me.timezone == null ||
                            data.me.timezone!.isEmpty)
                          const Text(
                              'No timezone set — set one below so tee times work.',
                              style: TextStyle(
                                  color: Colors.orange, fontSize: 12)),
                      ],
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 20),
              TextField(
                controller: _tzCtrl,
                onChanged: (_) => setState(() {}),
                decoration: InputDecoration(
                  labelText: 'Timezone',
                  hintText: 'America/Denver',
                  border: const OutlineInputBorder(),
                  suffixIcon: IconButton(
                    icon: const Icon(Icons.arrow_drop_down),
                    tooltip: 'Pick from common timezones',
                    onPressed: _pickTimezone,
                  ),
                  helperText:
                      tzText.isEmpty || isValidTimezone(tzText)
                          ? 'IANA format, e.g. America/Denver'
                          : 'Invalid format — expected e.g. America/Denver',
                  helperStyle: TextStyle(
                      color: tzText.isEmpty || isValidTimezone(tzText)
                          ? null
                          : Colors.red),
                ),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: _handleCtrl,
                decoration: const InputDecoration(
                  labelText: 'Golf+ username',
                  hintText: 'Your Golf+ handle',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              Container(
                padding:
                    const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                decoration: BoxDecoration(
                  color: Colors.amber.shade50,
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(color: Colors.amber.shade700),
                ),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Icon(Icons.warning_amber_rounded,
                        color: Colors.amber.shade800, size: 20),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        'Must match your Golf+ username exactly. Rounds '
                        'submitted under a mismatched username may be voided.',
                        style: TextStyle(
                            fontSize: 13,
                            color: Colors.amber.shade900,
                            fontWeight: FontWeight.w600),
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 12),
              SizedBox(
                width: double.infinity,
                child: ElevatedButton(
                  onPressed: _saving ? null : _save,
                  child: _saving
                      ? const SizedBox(
                          width: 18,
                          height: 18,
                          child: CircularProgressIndicator(strokeWidth: 2))
                      : const Text('Save'),
                ),
              ),
              const SizedBox(height: 24),
              const Text('My stats',
                  style:
                      TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
              const SizedBox(height: 8),
              _statsCard(data.stats),
              const SizedBox(height: 24),
              const Text('My registrations',
                  style:
                      TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
              const SizedBox(height: 8),
              if (data.registrations.isEmpty)
                const Text('Not registered for anything yet.',
                    style: TextStyle(color: Colors.grey)),
              ...data.registrations.map((t) => ListTile(
                    contentPadding: EdgeInsets.zero,
                    title: Text(t.name),
                    subtitle: Text(
                        '${t.course ?? ''} · ${formatDateRange(t.startDate, t.endDate)}'),
                    trailing: StatusChip(status: t.status),
                  )),
              const SizedBox(height: 24),
              const Text('Round history',
                  style:
                      TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
              const SizedBox(height: 4),
              const Text(
                'Every completed tournament and casual round, '
                'with tee-time timestamps.',
                style: TextStyle(color: Colors.grey, fontSize: 13),
              ),
              const SizedBox(height: 8),
              Card(
                margin: EdgeInsets.zero,
                child: ListTile(
                  leading: const Icon(Icons.history),
                  title: const Text('View round history'),
                  trailing: const Icon(Icons.chevron_right),
                  onTap: () => Navigator.of(context).push(
                    MaterialPageRoute(
                      builder: (_) => RoundHistoryScreen(
                        api: _api,
                        playerKey: data.me.discordId,
                      ),
                    ),
                  ),
                ),
              ),
              const SizedBox(height: 24),
              const Text('Shot stats',
                  style:
                      TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
              const SizedBox(height: 4),
              const Text(
                'Built only from holes where you tracked shots — '
                'nothing here changes how you enter scores.',
                style: TextStyle(color: Colors.grey, fontSize: 13),
              ),
              const SizedBox(height: 8),
              if (data.shotStats != null)
                ShotStatsView(stats: data.shotStats!)
              else
                const Text(
                    'No shot data yet — shot tracking is optional and '
                    'lives on each hole in score entry.',
                    style: TextStyle(color: Colors.grey)),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('Make my stats private'),
                subtitle: const Text(
                    'Only you can see your shot stats and handicap.'),
                value: _statsPrivate ?? false,
                onChanged: _toggleStatsPrivate,
              ),
            ],
          );
        },
      ),
    );
  }

  Widget _statsCard(Map<String, dynamic> stats) {
    if (stats.isEmpty) {
      return const Text('No stats yet — play a round first.',
          style: TextStyle(color: Colors.grey));
    }
    const keys = [
      'rounds',
      'best',
      'avg',
      'average',
      'birdies',
      'pars',
      'bogeys'
    ];
    final shown = <Widget>[];
    for (final k in keys) {
      if (stats.containsKey(k) && stats[k] != null) {
        shown.add(_statTile(k, stats[k].toString()));
      }
    }
    // Anything else the backend returns, show generically.
    for (final e in stats.entries) {
      if (keys.contains(e.key) || e.value == null) continue;
      if (e.value is Map || e.value is List) continue;
      shown.add(_statTile(e.key, e.value.toString()));
    }
    if (shown.isEmpty) {
      return const Text('No stats yet.',
          style: TextStyle(color: Colors.grey));
    }
    return Card(
      child: Column(children: shown),
    );
  }

  Widget _statTile(String key, String value) {
    final label = key
        .replaceAll('_', ' ')
        .split(' ')
        .map((w) => w.isEmpty
            ? w
            : '${w[0].toUpperCase()}${w.substring(1).toLowerCase()}')
        .join(' ');
    return ListTile(
      dense: true,
      title: Text(label),
      trailing:
          Text(value, style: const TextStyle(fontWeight: FontWeight.bold)),
    );
  }
}

class _ProfileData {
  final PlayerMe me;
  final Map<String, dynamic> stats;
  final PlayerShotStats? shotStats;
  final List<Tournament> registrations;
  _ProfileData(
      {required this.me,
      required this.stats,
      this.shotStats,
      required this.registrations});
}

/// Trading-card load outcome on the Profile tab.
enum _CardState {
  /// First load in flight.
  loading,

  /// Card on screen.
  ready,

  /// Mint answered 404 no_gate_profile: the player hasn't verified
  /// Golf+ in Discord yet.
  noGateProfile,

  /// Anything else went wrong loading/minting the card.
  error,
}


/// The status notes under "Card photo (optional)": the portrait
/// lock ("Your portrait is set until" plus the date, Cayden
/// 2026-12-09 -- portrait rules) and the placed-portrait note (a
/// saved photo never generates for a placed portrait). A separate
/// widget so tests can drive it with a bare TradingCard -- the full
/// Profile screen needs auth + settings scaffolding to pump.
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

