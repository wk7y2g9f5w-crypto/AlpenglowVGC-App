import 'dart:async';

import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../models/models.dart';
import '../services/api_client.dart';
import '../services/auth.dart';
import '../services/timezones.dart';
import '../widgets/avatar_head.dart';
import '../widgets/common.dart';
import '../widgets/shot_stats_view.dart';
import '../widgets/trading_card.dart';
import 'pack_open_screen.dart';
import 'player_card_options_screen.dart';
import 'round_history_screen.dart';
import 'tee_time_detail_screen.dart';
import 'tournament_detail_screen.dart';

/// Chooser label for one of the viewer's own tee times in Profile's
/// "My events": "Tee time — Round 2 · Fri Jan 2, 4:30 PM". A tee
/// time with no start on file is just its round.
String myEventTeeTimeLabel(MyTeeTime tt) {
  final start = tt.startsAtLocal;
  final when = start == null
      ? ''
      : ' · ${DateFormat('EEE MMM d, h:mm a').format(start)}';
  return 'Tee time — Round ${tt.roundNumber}$when';
}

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

  /// API client to use instead of building one from settings +
  /// auth. Tests inject a fake; the app never sets it.
  final ApiClient? api;

  const ProfileScreen(
      {super.key,
      required this.auth,
      required this.settings,
      this.gateActive = false,
      this.onHandleSaved,
      this.api});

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

  /// Poll timer while a portrait is generating: re-fetches the card
  /// every few seconds so the finished portrait appears without a
  /// manual refresh (Cayden, 2026-12-10 — auto queue and run).
  /// Only runs while the portrait is 'pending'; null otherwise.
  Timer? _portraitPoll;

  ApiClient get _api =>
      widget.api ??
      ApiClient(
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

  /// "My events" tap-through (Cayden 2026-12-30): no tee time of
  /// mine in the event → straight to the tournament. I do have one
  /// (or several) → a chooser asks where to go: the tournament, or
  /// that specific tee time.
  Future<void> _openMyEvent(Tournament t, PlayerMe me) async {
    if (t.myTeeTimes.isEmpty) {
      _pushTournament(t);
      return;
    }
    final choice = await showModalBottomSheet<String>(
      context: context,
      showDragHandle: true,
      builder: (sheetContext) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            ListTile(
              leading: const Icon(Icons.emoji_events_outlined),
              title: const Text('Go to tournament'),
              subtitle: Text(t.name),
              onTap: () => Navigator.of(sheetContext).pop('tournament'),
            ),
            for (final tt in t.myTeeTimes)
              ListTile(
                leading: const Icon(Icons.golf_course),
                title: Text(myEventTeeTimeLabel(tt)),
                onTap: () => Navigator.of(sheetContext).pop(tt.id),
              ),
          ],
        ),
      ),
    );
    if (!mounted || choice == null) return;
    if (choice == 'tournament') {
      _pushTournament(t);
    } else {
      final tt = t.myTeeTimes.firstWhere((e) => e.id == choice);
      _pushTeeTime(t, tt, me);
    }
  }

  void _pushTournament(Tournament t) {
    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => TournamentDetailScreen(
          auth: widget.auth,
          settings: widget.settings,
          tournament: t,
        ),
      ),
    );
  }

  void _pushTeeTime(Tournament t, MyTeeTime tt, PlayerMe me) {
    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => TeeTimeDetailScreen(
          auth: widget.auth,
          settings: widget.settings,
          tournament: t,
          teeTimeId: tt.id,
          myDiscordId: me.discordId,
        ),
      ),
    );
  }

  /// "My events" grouping (Cayden 2026-12-30): LIVE events are
  /// listed outright; OPEN / NOT OPEN events collapse into an
  /// "Upcoming events" dropdown and PAST events (position already
  /// folds completed into past) into a "Past events" dropdown,
  /// both closed by default and styled like the Home list's
  /// completed-tournaments tile. Each group keeps the order the
  /// events already arrive in; an empty group shows no dropdown.
  List<Widget> _myEventsList(_ProfileData data) {
    final live = <Tournament>[];
    final upcoming = <Tournament>[];
    final past = <Tournament>[];
    for (final t in data.registrations) {
      switch (t.position) {
        case TournamentPosition.live:
          live.add(t);
        case TournamentPosition.open:
        case TournamentPosition.notOpen:
          upcoming.add(t);
        case TournamentPosition.past:
          past.add(t);
      }
    }
    Widget dropdown(String label, IconData icon, List<Tournament> events) =>
        ExpansionTile(
          tilePadding: EdgeInsets.zero,
          childrenPadding: EdgeInsets.zero,
          leading: Icon(icon),
          title: Text(
            '$label (${events.length})',
            style: const TextStyle(fontWeight: FontWeight.bold),
          ),
          children: events.map((t) => _myEventTile(t, data.me)).toList(),
        );
    return [
      ...live.map((t) => _myEventTile(t, data.me)),
      if (upcoming.isNotEmpty)
        dropdown('Upcoming events', Icons.upcoming_outlined, upcoming),
      if (past.isNotEmpty)
        dropdown('Past events', Icons.emoji_events_outlined, past),
    ];
  }

  Widget _myEventTile(Tournament t, PlayerMe me) {
    // Same lock as the Home tournament list: a NOT OPEN event has
    // no tap handler at all for non-admins — no navigation, no
    // message (Cayden 2026-12-30).
    final openable = t.canOpen(isAdmin: me.isAdmin);
    return ListTile(
      contentPadding: EdgeInsets.zero,
      title: Text(t.name),
      subtitle:
          Text('${t.course ?? ''} · ${formatDateRange(t.startDate, t.endDate)}'),
      trailing: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          TournamentPositionBadge(position: t.position),
          if (openable) const Icon(Icons.chevron_right),
        ],
      ),
      onTap: openable ? () => _openMyEvent(t, me) : null,
    );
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
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) {
          showCardPackOpening(context,
              card: card, portraitFetcher: _api.fetchCardPortrait);
        }
      });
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

  /// Correction/refresh path for the card: re-minting is idempotent
  /// and fills a partial stats snapshot, so this is also how a card
  /// heals after Golf+ was unreachable at mint time.
  Future<void> _refreshCard() async {
    if (_cardRefreshing) return;
    setState(() => _cardRefreshing = true);
    try {
      final card = await _api.mintMyTradingCard();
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

  /// Open the dedicated Player card options screen (Cayden,
  /// 2026-12-19): every card setting — photo, re-pull,
  /// regeneration, mint — lives there now; this tab keeps only
  /// the card display. On return, quietly reload the card so
  /// changes made there (a re-pull, a new portrait) show here
  /// without a spinner or a second pack ceremony.
  Future<void> _openCardOptions(PlayerMe me) async {
    await Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => PlayerCardOptionsScreen(
          auth: widget.auth,
          settings: widget.settings,
          me: me,
          api: widget.api,
        ),
      ),
    );
    if (!mounted) return;
    try {
      final card = await _api.getMyTradingCard();
      if (!mounted || card == null) return;
      setState(() {
        _card = card;
        _cardState = _CardState.ready;
      });
      _maybeStartPortraitPoll();
    } catch (_) {
      // Keep showing the card already on screen.
    }
  }

  Widget _buildCardSection() {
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
            // The card settings that used to sit under the card —
            // re-pull, Cayden's regeneration, the card photo — moved
            // to the Player card options screen (Cayden, 2026-12-19),
            // behind the button at the top of this tab. Only the
            // card display (and its Refresh) stays here.
          ],
        );
      case _CardState.noGateProfile:
        // The mint-by-username form moved to the Player card
        // options screen with the rest of the card settings
        // (Cayden, 2026-12-19) — this is just a pointer to the
        // button at the top of the tab.
        return const Card(
          margin: EdgeInsets.zero,
          child: ListTile(
            leading: Icon(Icons.style_outlined),
            title: Text('No trading card yet'),
            subtitle: Text(
                'Open Player card options above to get your card '
                'with your Golf+ username — or verify in Discord.'),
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
              // Every card setting lives behind this one button
              // now (Cayden, 2026-12-19) — the card display below
              // stays, the controls are on their own screen.
              SizedBox(
                width: double.infinity,
                child: FilledButton.icon(
                  onPressed: () => _openCardOptions(data.me),
                  icon: const Icon(Icons.style_outlined, size: 18),
                  label: const Text('Player card options'),
                ),
              ),
              const SizedBox(height: 16),
              _buildCardSection(),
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
                  PlayerAvatarHead(
                      api: _api,
                      discordId: data.me.discordId,
                      displayName: data.me.displayName,
                      size: 44),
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
              const Text('My events',
                  style:
                      TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
              const SizedBox(height: 8),
              if (data.registrations.isEmpty)
                const Text('No events yet.',
                    style: TextStyle(color: Colors.grey))
              else
                ..._myEventsList(data),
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


