import 'package:flutter/material.dart';
import 'dart:async';

import '../models/gga_teams.dart';
import '../models/models.dart';
import '../services/api_client.dart';
import '../services/auth.dart';
import '../widgets/common.dart';
import '../widgets/course_art.dart';
import '../widgets/player_name.dart';
import '../widgets/season_standings_view.dart';
import 'handicap_admin_screen.dart';
import 'squabbit_admin_screen.dart';
import 'teams_roster_admin.dart';
import 'tee_time_detail_screen.dart';

/// Tournament detail: header info, automatic eligibility, tabs for
/// Tee Times and Leaderboard.
class TournamentDetailScreen extends StatefulWidget {
  final AuthService auth;
  final SettingsService settings;
  final Tournament tournament;

  const TournamentDetailScreen({
    super.key,
    required this.auth,
    required this.settings,
    required this.tournament,
  });

  @override
  State<TournamentDetailScreen> createState() => _TournamentDetailScreenState();
}

class _TournamentDetailScreenState extends State<TournamentDetailScreen> {
  late Tournament _tournament;
  bool _isCrew = false;
  bool _isAdmin = false;

  ApiClient get _api => ApiClient(
      baseUrl: widget.settings.baseUrl, token: widget.auth.token ?? '');

  @override
  void initState() {
    super.initState();
    _tournament = widget.tournament;
    _loadFlags();
  }

  Future<void> _loadFlags() async {
    try {
      final me = await _api.getMe();
      if (mounted) {
        setState(() {
          _isCrew = me.isCrew;
          _isAdmin = me.isAdmin;
        });
      }
    } catch (_) {
      // Flags stay false — crew actions just stay hidden.
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = _tournament;
    // GGA Teams tournaments are 'mixed' (per-round formats), so the
    // Teams tab keys off the league as well as the team formats.
    final isTeamFormat = const {'best_ball', 'alt_shot', 'scramble'}
            .contains(t.format) ||
        t.league == 'gga_teams';
    // No Players tab in ProTour or GGAccessible — the leaderboard is
    // exactly that (Cayden, 2026-12-12). GGA Teams keeps it alongside
    // its Teams roster tab.
    final showPlayers =
        !const {'protour', 'ggaccessible'}.contains(t.league);
    final tabLabels = <String>[
      'Tee Times',
      'Leaderboard',
      if (showPlayers) 'Players',
      if (isTeamFormat) 'Teams',
    ];
    final tabs = tabLabels.map((label) => Tab(text: label)).toList();
    // Derived, not a magic number, so adding/removing a tab above
    // can't silently point the header collapse at the wrong tab.
    final leaderboardIndex = tabLabels.indexOf('Leaderboard');
    return DefaultTabController(
      length: tabs.length,
      child: Scaffold(
        appBar: AppBar(
          title: Text(t.name),
          actions: [if (_isCrew) _crewMenu(t)],
          bottom: TabBar(tabs: tabs),
        ),
        // The course header above the tabs left the leaderboard only
        // about half a phone screen. It collapses away while the
        // Leaderboard tab is selected, so that tab fills
        // everything under the app bar — well over 3/4 of the screen
        // (Cayden, 2026-12-11). The other tabs keep the full header.
        body: Builder(
          builder: (context) {
            final controller = DefaultTabController.of(context);
            return ListenableBuilder(
              listenable: controller,
              builder: (context, child) => Column(
                children: [
                  AnimatedSize(
                    duration: const Duration(milliseconds: 220),
                    curve: Curves.easeInOut,
                    alignment: Alignment.topCenter,
                    child: controller.index == leaderboardIndex
                        ? const SizedBox(width: double.infinity, height: 0)
                        // A tall multi-round header scrolls within half
                        // the screen instead of overflowing short ones.
                        : ConstrainedBox(
                            constraints: BoxConstraints(
                                maxHeight:
                                    MediaQuery.sizeOf(context).height * 0.5),
                            child: SingleChildScrollView(child: _header(t)),
                          ),
                  ),
                  Expanded(child: child!),
                ],
              ),
              child: TabBarView(
                children: [
                  _TeeTimesTab(
                    auth: widget.auth,
                    settings: widget.settings,
                    tournament: t,
                  ),
                  _LeaderboardTab(
                    auth: widget.auth,
                    settings: widget.settings,
                    tournament: t,
                  ),
                  if (showPlayers)
                    _PlayersTab(
                      auth: widget.auth,
                      settings: widget.settings,
                      tournament: t,
                    ),
                  if (isTeamFormat)
                    _TeamsTab(
                      auth: widget.auth,
                      settings: widget.settings,
                      tournament: t,
                    ),
                ],
              ),
            );
          },
        ),
      ),
    );
  }

  Widget _crewMenu(Tournament t) {
    final done = t.status == 'completed';
    return PopupMenuButton<String>(
      icon: const Icon(Icons.more_vert),
      onSelected: _onCrewAction,
      itemBuilder: (_) => [
        const PopupMenuItem(value: 'edit', child: Text('Edit details')),
        // Offered for single-round tournaments too: round 1 carries its
        // own course now, and this editor is where it changes.
        const PopupMenuItem(
            value: 'rounds',
            child: Text('Edit round dates, settings & course')),
        if (!done)
          const PopupMenuItem(
              value: 'complete', child: Text('Complete tournament')),
        if (!done)
          const PopupMenuItem(value: 'end', child: Text('End tournament')),
        if (_isAdmin)
          const PopupMenuItem(
              value: 'squabbit', child: Text('Squabbit & placeholders')),
        // Alpenglow handicaps are a GGAccessible stroke-play thing;
        // no other league or format gets the door.
        if (_isAdmin && t.league == 'ggaccessible' && t.format == 'stroke')
          const PopupMenuItem(value: 'handicaps', child: Text('Handicaps')),
        if (_isAdmin)
          const PopupMenuItem(
            value: 'delete',
            child: Text('Delete tournament',
                style: TextStyle(color: Colors.red)),
          ),
      ],
    );
  }

  Future<void> _onCrewAction(String action) async {
    switch (action) {
      case 'edit':
        await _editDetails();
      case 'rounds':
        await _editRounds();
      case 'complete':
        await _confirmFinish(
          title: 'Complete tournament?',
          body:
              'This posts the final standings in #event-signups and awards season points.',
          run: () => _api.completeTournament(_tournament.id),
          done: 'Tournament completed — final standings posted.',
        );
      case 'end':
        await _confirmFinish(
          title: 'End tournament?',
          body:
              'This closes the tournament right now with no final standings and no season points.',
          run: () => _api.endTournament(_tournament.id),
          done: 'Tournament ended.',
        );
      case 'squabbit':
        await Navigator.of(context).push(MaterialPageRoute(
          builder: (_) => SquabbitAdminScreen(
            api: _api,
            tournamentId: _tournament.id,
            tournamentName: _tournament.name,
          ),
        ));
      case 'handicaps':
        await Navigator.of(context).push(MaterialPageRoute(
          builder: (_) => HandicapAdminScreen(
            api: _api,
            tournamentId: _tournament.id,
            tournamentName: _tournament.name,
          ),
        ));
      case 'delete':
        await _confirmDelete();
    }
  }

  /// Swap in a fresh Tournament from the API while keeping the local
  /// registration flag (the management endpoints don't return it).
  void _replace(Tournament fresh) {
    setState(() => _tournament = Tournament(
          id: fresh.id,
          name: fresh.name,
          format: fresh.format,
          league: fresh.league,
          holes: fresh.holes,
          course: fresh.course,
          status: fresh.status,
          startDate: fresh.startDate,
          endDate: fresh.endDate,
          teePosition: fresh.teePosition,
          pinPosition: fresh.pinPosition,
          windStrength: fresh.windStrength,
          greenSpeed: fresh.greenSpeed,
          registered: _tournament.registered,
          pars: fresh.pars,
          numRounds: fresh.numRounds,
          rounds: fresh.rounds,
          seasons: fresh.seasons,
        ));
  }

  Future<void> _editDetails() async {
    final nameCtrl = TextEditingController(text: _tournament.name);
    final courseCtrl = TextEditingController(text: _tournament.course ?? '');
    // Purse in credits (Cayden 2026-12-09): blank = no purse. A wrong
    // purse is correctable here — on a completed event the server
    // re-pays the new purse (or removes the payout when cleared).
    final purseCtrl = TextEditingController(
        text: _tournament.purse?.toString() ?? '');
    DateTime? start = _parseDate(_tournament.startDate);
    DateTime? end = _parseDate(_tournament.endDate);

    // Season correction (Cayden 2026-10-18): the pick can be changed
    // here; points move with it server-side. Options = active seasons
    // in the picked league, plus the current assignment when it isn't
    // active anymore (so the dialog opens showing the truth). Changing
    // the league clears a season pick from the old league.
    List<Season>? allSeasons;
    String leaguePick = _tournament.league;
    int? seasonPick = _tournament.season?.id;
    // Team-scoring choice (GGA Teams only, and only for events that
    // need one — Mixed or multi-round). Changing it re-computes the
    // leaderboard server-side (and re-awards season points on a
    // completed event).
    String? teamScoringPick = _tournament.teamScoring;
    bool needsTeamScoring(String league) =>
        league == 'gga_teams' &&
        (_tournament.isMixed || _tournament.isMultiRound);
    try {
      allSeasons = await _api.listSeasons();
    } catch (e) {
      allSeasons = null; // picker hidden; season left untouched
    }

    List<Season>? seasonOptionsFor(String league) {
      if (allSeasons == null) return null;
      final options = allSeasons
          .where((s) => s.isActive && s.league == league)
          .toList();
      final current = _tournament.season;
      if (current != null &&
          current.league == league &&
          !options.any((s) => s.id == current.id)) {
        options.add(current);
      }
      return options;
    }
    if (!mounted) return;

    final saved = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDlg) => AlertDialog(
          title: const Text('Edit tournament'),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                TextField(
                  controller: nameCtrl,
                  decoration: const InputDecoration(labelText: 'Name'),
                ),
                TextField(
                  controller: courseCtrl,
                  decoration: const InputDecoration(labelText: 'Course'),
                ),
                TextField(
                  controller: purseCtrl,
                  keyboardType: TextInputType.number,
                  decoration: const InputDecoration(
                    labelText: 'Purse (credits)',
                    helperText: 'Optional. Split by finishing position '
                        '(PGA percentages, top 20) when the tournament '
                        'completes. Blank = no purse.',
                  ),
                ),
                const SizedBox(height: 8),
                DropdownButtonFormField<String>(
                  initialValue: leaguePick,
                  decoration: const InputDecoration(
                    labelText: 'League',
                    border: OutlineInputBorder(),
                  ),
                  items: leagueCodes
                      .map((code) => DropdownMenuItem(
                          value: code, child: Text(leagueLabels[code]!)))
                      .toList(),
                  onChanged: (v) {
                    if (v == null) return;
                    setDlg(() {
                      leaguePick = v;
                      // A season from the old league can't take a
                      // tournament in the new one — clear the pick.
                      final picked = seasonPick == null
                          ? null
                          : (allSeasons ?? const <Season>[])
                              .where((s) => s.id == seasonPick)
                              .firstOrNull;
                      if (picked != null && picked.league != leaguePick) {
                        seasonPick = null;
                      }
                    });
                  },
                ),
                const SizedBox(height: 8),
                if (needsTeamScoring(leaguePick)) ...[
                  DropdownButtonFormField<String>(
                    initialValue: teamScoringPick,
                    decoration: const InputDecoration(
                      labelText: 'Team scoring',
                      border: OutlineInputBorder(),
                    ),
                    items: teamScoringCodes
                        .map((code) => DropdownMenuItem(
                            value: code,
                            child: Text(teamScoringLabels[code]!)))
                        .toList(),
                    onChanged: (v) {
                      if (v == null) return;
                      setDlg(() => teamScoringPick = v);
                    },
                  ),
                  const SizedBox(height: 8),
                ],
                if (seasonOptionsFor(leaguePick) != null) ...[
                  SeasonPicker(
                    activeSeasons: seasonOptionsFor(leaguePick)!,
                    value: seasonPick,
                    onChanged: (v) => setDlg(() => seasonPick = v),
                  ),
                  const SizedBox(height: 8),
                ],
                Row(
                  children: [
                    Expanded(
                      child: OutlinedButton(
                        onPressed: () async {
                          final picked = await showDatePicker(
                            context: ctx,
                            initialDate: start ?? DateTime.now(),
                            firstDate: DateTime(DateTime.now().year - 1),
                            lastDate: DateTime(DateTime.now().year + 2),
                          );
                          if (picked != null) setDlg(() => start = picked);
                        },
                        child: Text(start == null
                            ? 'Start date'
                            : _iso(start!)),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: OutlinedButton(
                        onPressed: () async {
                          final picked = await showDatePicker(
                            context: ctx,
                            initialDate: end ?? start ?? DateTime.now(),
                            firstDate: DateTime(DateTime.now().year - 1),
                            lastDate: DateTime(DateTime.now().year + 2),
                          );
                          if (picked != null) setDlg(() => end = picked);
                        },
                        child:
                            Text(end == null ? 'End date' : _iso(end!)),
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(ctx).pop(false),
              child: const Text('Cancel'),
            ),
            FilledButton(
              onPressed: () => Navigator.of(ctx).pop(true),
              child: const Text('Save'),
            ),
          ],
        ),
      ),
    );
    if (saved != true || !mounted) return;

    // Purse: blank clears it, a whole number sets it. Invalid input
    // aborts the save (the dialog has no form validation of its own).
    final purseText = purseCtrl.text.trim();
    int? pursePick;
    if (purseText.isNotEmpty) {
      pursePick = int.tryParse(purseText);
      if (pursePick == null || pursePick < 0) {
        showSnack(context, 'Purse must be a whole number of credits (0 or more).',
            error: true);
        return;
      }
    }

    final fields = <String, dynamic>{};
    final name = nameCtrl.text.trim();
    if (name.isNotEmpty && name != _tournament.name) fields['name'] = name;
    final course = courseCtrl.text.trim();
    if (course.isNotEmpty && course != (_tournament.course ?? '')) {
      fields['course'] = course;
    }
    if (pursePick != _tournament.purse) fields['purse'] = pursePick;
    final startIso = start == null ? null : _iso(start!);
    if (startIso != _tournament.startDate) fields['start_date'] = startIso;
    final endIso = end == null ? null : _iso(end!);
    if (endIso != _tournament.endDate) fields['end_date'] = endIso;
    // League change: moving leagues unlinks the tournament from any
    // season in another league server-side (its points there are
    // removed); the season picker above already follows the new league.
    if (leaguePick != _tournament.league) fields['league'] = leaguePick;
    // Team-scoring change (only when the event still qualifies — moving
    // out of GGA Teams clears it server-side).
    if (needsTeamScoring(leaguePick) &&
        teamScoringPick != _tournament.teamScoring &&
        teamScoringPick != null) {
      fields['team_scoring'] = teamScoringPick;
    }
    final seasonChanged =
        seasonOptionsFor(leaguePick) != null &&
            seasonPick != _tournament.season?.id;
    if (fields.isEmpty && !seasonChanged) {
      showSnack(context, 'Nothing changed.');
      return;
    }

    try {
      if (fields.isNotEmpty) {
        final updated = await _api.editTournament(_tournament.id, fields);
        if (mounted) _replace(updated);
      }
      if (seasonChanged) {
        await _api.setTournamentSeason(_tournament.id, seasonPick);
        // Refresh so the header shows the new assignment.
        final all = await _api.getTournaments();
        final fresh =
            all.where((t) => t.id == _tournament.id).firstOrNull;
        if (mounted && fresh != null) _replace(fresh);
      }
      if (mounted) showSnack(context, 'Tournament updated.');
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } catch (e) {
      if (mounted) showSnack(context, 'Update failed: $e', error: true);
    }
  }

  /// Crew editor for each round's course, Golf+ settings and date window.
  Future<void> _editRounds() async {
    final rounds = _tournament.rounds;
    if (rounds.isEmpty) return;
    const tees = {'front': 'Front', 'middle': 'Middle', 'back': 'Back'};
    const pins = {'black': 'Black', 'white': 'White', 'red': 'Red'};
    const winds = {'low': 'Low', 'moderate': 'Moderate', 'severe': 'Severe'};
    final starts = rounds.map((r) => _parseDate(r.startDate)).toList();
    final ends = rounds.map((r) => _parseDate(r.endDate)).toList();
    final teeVals = rounds.map((r) => r.teePosition ?? 'middle').toList();
    final pinVals = rounds.map((r) => r.pinPosition ?? 'white').toList();
    final windVals = rounds.map((r) => r.windStrength ?? 'moderate').toList();
    // Per-round scoring format (Mixed tournaments only): the API sends
    // the effective format per round, so this starts at the truth.
    final formatVals = rounds
        .map((r) => r.format ?? _tournament.format ?? 'scramble')
        .toList();
    // Course catalog for the per-round course pickers (best-effort: if
    // it can't load, the dialog still edits dates/settings and every
    // round keeps its current course).
    var courseNames = <String>[];
    try {
      courseNames = (await _api.getCourses()).map((c) => c.name).toList();
    } catch (_) {
      courseNames = [];
    }
    if (!mounted) return;
    final courseVals = rounds
        .map((r) => r.course ?? _tournament.course ?? '')
        .toList();
    // A round's current course is always selectable, even if it is a
    // free-text name outside the catalog.
    List<String> courseOptions(int i) {
      final opts = List<String>.of(courseNames);
      final cur = courseVals[i];
      if (cur.isNotEmpty && !opts.contains(cur)) opts.insert(0, cur);
      return opts;
    }

    final saved = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDlg) {
          DropdownButtonFormField<String> field(String label, String value,
              Map<String, String> options, void Function(String) onChanged) {
            return DropdownButtonFormField<String>(
              initialValue: value,
              decoration: InputDecoration(
                  labelText: label,
                  border: const OutlineInputBorder(),
                  isDense: true),
              items: options.entries
                  .map((e) => DropdownMenuItem(
                      value: e.key, child: Text(e.value)))
                  .toList(),
              onChanged: (v) {
                if (v != null) setDlg(() => onChanged(v));
              },
            );
          }

          Future<void> pickDate(int i, bool isStart) async {
            final picked = await showDatePicker(
              context: ctx,
              initialDate: (isStart ? starts[i] : ends[i]) ??
                  _parseDate(_tournament.startDate) ??
                  DateTime.now(),
              firstDate: DateTime(DateTime.now().year - 1),
              lastDate: DateTime(DateTime.now().year + 2),
            );
            if (picked != null) {
              setDlg(() {
                if (isStart) {
                  starts[i] = picked;
                } else {
                  ends[i] = picked;
                }
              });
            }
          }

          return AlertDialog(
            title: const Text('Round dates, settings & course'),
            content: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  for (var i = 0; i < rounds.length; i++) ...[
                    if (i > 0) const SizedBox(height: 12),
                    Text('Round ${rounds[i].roundNumber}',
                        style: const TextStyle(fontWeight: FontWeight.bold)),
                    const SizedBox(height: 6),
                    if (courseOptions(i).isNotEmpty) ...[
                      DropdownButtonFormField<String>(
                        initialValue:
                            courseVals[i].isEmpty ? null : courseVals[i],
                        decoration: const InputDecoration(
                            labelText: 'Course',
                            border: OutlineInputBorder(),
                            isDense: true),
                        isExpanded: true,
                        items: courseOptions(i)
                            .map((name) => DropdownMenuItem(
                                  value: name,
                                  child: Text(name,
                                      overflow: TextOverflow.ellipsis),
                                ))
                            .toList(),
                        onChanged: (v) {
                          if (v != null) setDlg(() => courseVals[i] = v);
                        },
                      ),
                      const SizedBox(height: 6),
                    ],
                    if (_tournament.isMixed) ...[
                      field('Format', formatVals[i], roundFormatLabels,
                          (v) => formatVals[i] = v),
                      const SizedBox(height: 6),
                    ],
                    Row(
                      children: [
                        Expanded(
                            child: OutlinedButton(
                          onPressed: () => pickDate(i, true),
                          child: Text(
                              starts[i] == null
                                  ? 'Start'
                                  : _iso(starts[i]!),
                              style: const TextStyle(fontSize: 12)),
                        )),
                        const SizedBox(width: 8),
                        Expanded(
                            child: OutlinedButton(
                          onPressed: () => pickDate(i, false),
                          child: Text(
                              ends[i] == null ? 'End' : _iso(ends[i]!),
                              style: const TextStyle(fontSize: 12)),
                        )),
                      ],
                    ),
                    const SizedBox(height: 6),
                    Row(
                      children: [
                        Expanded(
                            child: field('Tees', teeVals[i], tees,
                                (v) => teeVals[i] = v)),
                        const SizedBox(width: 6),
                        Expanded(
                            child: field('Pins', pinVals[i], pins,
                                (v) => pinVals[i] = v)),
                        const SizedBox(width: 6),
                        Expanded(
                            child: field('Wind', windVals[i], winds,
                                (v) => windVals[i] = v)),
                      ],
                    ),
                  ],
                ],
              ),
            ),
            actions: [
              TextButton(
                onPressed: () => Navigator.of(ctx).pop(false),
                child: const Text('Cancel'),
              ),
              FilledButton(
                onPressed: () => Navigator.of(ctx).pop(true),
                child: const Text('Save'),
              ),
            ],
          );
        },
      ),
    );
    if (saved != true || !mounted) return;

    try {
      Tournament? latest;
      for (var i = 0; i < rounds.length; i++) {
        final fields = <String, dynamic>{};
        if (teeVals[i] != (rounds[i].teePosition ?? 'middle')) {
          fields['tee_position'] = teeVals[i];
        }
        if (pinVals[i] != (rounds[i].pinPosition ?? 'white')) {
          fields['pin_position'] = pinVals[i];
        }
        if (windVals[i] != (rounds[i].windStrength ?? 'moderate')) {
          fields['wind_strength'] = windVals[i];
        }
        final sIso = starts[i] == null ? null : _iso(starts[i]!);
        final eIso = ends[i] == null ? null : _iso(ends[i]!);
        if (sIso != rounds[i].startDate) fields['start_date'] = sIso;
        if (eIso != rounds[i].endDate) fields['end_date'] = eIso;
        final origCourse = rounds[i].course ?? _tournament.course ?? '';
        if (courseVals[i].isNotEmpty && courseVals[i] != origCourse) {
          fields['course'] = courseVals[i];
        }
        // Changing a round's format re-computes the leaderboard
        // server-side (and re-awards season points on a completed event).
        if (_tournament.isMixed &&
            formatVals[i] !=
                (rounds[i].format ?? _tournament.format ?? 'scramble')) {
          fields['format'] = formatVals[i];
        }
        if (fields.isEmpty) continue;
        latest = await _api.editRound(
            _tournament.id, rounds[i].roundNumber, fields);
      }
      if (mounted) {
        if (latest != null) _replace(latest);
        showSnack(context, 'Rounds updated.');
      }
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } catch (e) {
      if (mounted) showSnack(context, 'Update failed: $e', error: true);
    }
  }

  Future<void> _confirmFinish({
    required String title,
    required String body,
    required Future<void> Function() run,
    required String done,
  }) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(title),
        content: Text(body),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(ctx).pop(true),
            child: const Text('Confirm'),
          ),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    try {
      await run();
      if (mounted) {
        _replace(_withStatus('completed'));
        showSnack(context, done);
      }
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } catch (e) {
      if (mounted) showSnack(context, 'Failed: $e', error: true);
    }
  }

  Tournament _withStatus(String status) => Tournament(
        id: _tournament.id,
        name: _tournament.name,
        format: _tournament.format,
        league: _tournament.league,
        teamScoring: _tournament.teamScoring,
        holes: _tournament.holes,
        course: _tournament.course,
        status: status,
        startDate: _tournament.startDate,
        endDate: _tournament.endDate,
        teePosition: _tournament.teePosition,
        pinPosition: _tournament.pinPosition,
        windStrength: _tournament.windStrength,
        greenSpeed: _tournament.greenSpeed,
        registered: _tournament.registered,
        pars: _tournament.pars,
        numRounds: _tournament.numRounds,
        rounds: _tournament.rounds,
        myCompletedRounds: _tournament.myCompletedRounds,
        seasons: _tournament.seasons,
      );

  Future<void> _confirmDelete() async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Delete tournament?'),
        content: Text(
            'This permanently deletes "${_tournament.name}" — registrations, tee times and scores go with it. This can\'t be undone.'),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: const Text('Keep it'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: Colors.red),
            onPressed: () => Navigator.of(ctx).pop(true),
            child: const Text('Delete forever'),
          ),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    try {
      await _api.deleteTournament(_tournament.id);
      if (mounted) {
        showSnack(context, 'Tournament deleted.');
        Navigator.of(context).pop();
      }
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } catch (e) {
      if (mounted) showSnack(context, 'Delete failed: $e', error: true);
    }
  }

  DateTime? _parseDate(String? iso) {    if (iso == null || iso.isEmpty) return null;
    try {
      return DateTime.parse(iso);
    } catch (_) {
      return null;
    }
  }

  String _iso(DateTime d) =>
      '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

  /// "10,000" — thousands separator for a purse in credits.
  String _formatPurse(int purse) {
    final s = purse.toString();
    final buf = StringBuffer();
    for (var i = 0; i < s.length; i++) {
      if (i > 0 && (s.length - i) % 3 == 0) buf.write(',');
      buf.write(s[i]);
    }
    return buf.toString();
  }

  Widget _header(Tournament t) {
    final art = courseArtAsset(t.course);
    const overlay = LinearGradient(
      begin: Alignment.topCenter,
      end: Alignment.bottomCenter,
      colors: [
        Color.fromRGBO(0, 0, 0, 0.25),
        Color.fromRGBO(0, 0, 0, 0.72),
      ],
    );
    return Container(
      width: double.infinity,
      decoration: BoxDecoration(
        image: art != null
            ? DecorationImage(
                image: AssetImage(art),
                fit: BoxFit.cover,
                alignment: Alignment.center,
              )
            : null,
        gradient: art == null
            ? const LinearGradient(
                begin: Alignment.topLeft,
                end: Alignment.bottomRight,
                colors: [Color(0xFF1B5E20), Color(0xFF0D3311)],
              )
            : null,
      ),
      child: Container(
        decoration: const BoxDecoration(gradient: overlay),
        padding: const EdgeInsets.fromLTRB(16, 20, 16, 16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(t.name,
                      style: const TextStyle(
                          fontSize: 22,
                          fontWeight: FontWeight.bold,
                          color: Colors.white)),
                ),
                TournamentPositionBadge(position: t.position),
              ],
            ),
            const SizedBox(height: 8),
            Text(t.course ?? 'Course TBD',
                style:
                    const TextStyle(color: Colors.white, fontSize: 15)),
            Text(
                '${t.format ?? 'Format TBD'}${t.holes != null ? ' · ${t.holes} holes' : ''}${t.isMultiRound ? ' · 🔁 ${t.numRounds} rounds' : ''}',
                style: const TextStyle(
                    color: Colors.white70, fontSize: 14)),
            Text(formatDateRange(t.startDate, t.endDate),
                style: courseArtDateStyle(14)),
            Text(
                t.season != null
                    ? '🏆 Season: ${t.season!.name}'
                    : '🏆 No season',
                style: const TextStyle(
                    color: Colors.white70, fontSize: 14)),
            if (t.purse != null)
              Text('💰 Purse: ${_formatPurse(t.purse!)} credits',
                  style: const TextStyle(
                      color: Colors.white70, fontSize: 14)),
            if (t.isMultiRound) ...[
              const SizedBox(height: 4),
              const Text('Follow settings below for round setup in Golf+',
                  style: TextStyle(
                      color: Colors.white70, fontSize: 13)),
            ] else if (t.settingsSummary.isNotEmpty) ...[
              const SizedBox(height: 4),
              Text(t.settingsSummary,
                  style: const TextStyle(
                      color: Colors.white70, fontSize: 13)),
            ],
            if (t.isMultiRound) ...[
              const SizedBox(height: 8),
              ...t.rounds.map((r) => Padding(
                    padding: const EdgeInsets.only(top: 2),
                    child: Text.rich(
                      TextSpan(
                        style: const TextStyle(
                            color: Colors.white70, fontSize: 13),
                        children: [
                          TextSpan(
                            text: [
                              'Round ${r.roundNumber}',
                              if (r.course != null) r.course!,
                              if (r.settingsSummary.isNotEmpty)
                                r.settingsSummary,
                            ].join(' · '),
                          ),
                          if (r.datesSummary.isNotEmpty) ...[
                            const TextSpan(text: ' · '),
                            TextSpan(
                              text: r.datesSummary,
                              style: courseArtDateStyle(13),
                            ),
                          ],
                        ],
                      ),
                    ),
                  )),
            ],
            const SizedBox(height: 12),
            Text(
              t.league == 'gga_teams'
                  ? (t.registered
                      ? "You're on a team and in automatically."
                      : 'Admin-managed — rostered players are in automatically.')
                  : t.registered
                      ? "You're in automatically."
                      : t.league == 'protour'
                          ? 'ProTour players are added automatically.'
                          : 'Add your Golf+ name to be added automatically.',
              style: const TextStyle(color: Colors.white, fontSize: 14),
            ),
          ],
        ),
      ),
    );
  }
}

/// Tee Times tab: list + create form.
class _TeeTimesTab extends StatefulWidget {
  final AuthService auth;
  final SettingsService settings;
  final Tournament tournament;

  const _TeeTimesTab({
    required this.auth,
    required this.settings,
    required this.tournament,
  });

  @override
  State<_TeeTimesTab> createState() => _TeeTimesTabState();
}

class _TeeTimesTabState extends State<_TeeTimesTab> {
  late Future<_TeeTimesData> _future;
  _TeeTimesData? _lastData;

  /// GGA Teams creation gate: false once the teams check shows the
  /// caller is not a real member of any team (admins exempt). True
  /// until the check lands, so the button doesn't flicker on load.
  bool _canCreateTeeTime = true;

  ApiClient get _api => ApiClient(
      baseUrl: widget.settings.baseUrl, token: widget.auth.token ?? '');

  @override
  void initState() {
    super.initState();
    _future = _load();
  }

  Future<_TeeTimesData> _load() async {
    final me = await _api.getMe();
    final times = await _api.getTeeTimes(widget.tournament.id);
    // Tournament teams (for GGA Teams gating + the team picker).
    // Best-effort: a teams failure must not hide the tee times.
    List<GgaTeam> teams = const [];
    try {
      final raw = await _api.getTeams(widget.tournament.id);
      teams = raw.map(GgaTeam.fromJson).toList();
    } catch (_) {
      teams = const [];
    }
    final data = _TeeTimesData(me: me, teeTimes: times, teams: teams);
    _lastData = data;
    // GGA Teams: only real team members (or admins) may create tee
    // times — everyone else gets the note instead of the button.
    final canCreate = widget.tournament.league != 'gga_teams' ||
        me.isAdmin ||
        teams.any((t) => t.hasRealMember(me.discordId));
    if (mounted) setState(() => _canCreateTeeTime = canCreate);
    return data;
  }

  Future<void> _refresh() async {
    final f = _load();
    setState(() => _future = f);
    await f;
  }

  Future<void> _showCreateForm(_TeeTimesData data) async {
    final labelCtrl = TextEditingController();
    DateTime date = DateTime.now().add(const Duration(days: 1));
    TimeOfDay time = const TimeOfDay(hour: 18, minute: 0);
    int maxPlayers = 4;
    final rounds = widget.tournament.rounds;
    // Rounds this user has already finished (submitted own or team card)
    // can't be booked again, so they leave the picker. Admins keep the
    // full list — they book and fix tee times for other people.
    final bookableRounds = data.me.isAdmin
        ? rounds
        : rounds
            .where((r) => !widget.tournament.myCompletedRounds
                .contains(r.roundNumber))
            .toList();
    int roundNumber =
        bookableRounds.isNotEmpty ? bookableRounds.first.roundNumber : 1;
    final isGgaTeams = widget.tournament.league == 'gga_teams';
    final isTeamFormat = const {'best_ball', 'alt_shot', 'scramble'}
        .contains(widget.tournament.format);
    // GGA Teams: a scramble round needs a team; a strokeplay (singles)
    // round is an individual tee time. Legacy team formats always need
    // one. The round's effective format comes from the round itself
    // (Mixed) or falls back to the tournament's.
    bool needsTeam(int n) =>
        isTeamFormat ||
        (isGgaTeams && widget.tournament.roundFormat(n) == 'scramble');
    // Which teams the caller may book: GGA Teams — only teams they are
    // a REAL member of (admins may book any team); legacy formats —
    // only teams they created (admins any team).
    List<GgaTeam> pickableTeams() {
      if (data.me.isAdmin) return data.teams;
      if (isGgaTeams) return data.myRealTeams();
      return data.teams
          .where((t) => t.createdBy == data.me.discordId)
          .toList();
    }

    int? pickedTeamId;

    final created = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDlg) => AlertDialog(
          title: const Text('New tee time'),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                TextField(
                  controller: labelCtrl,
                  decoration: const InputDecoration(
                      labelText: 'Label',
                      hintText: 'e.g. Friday crew round'),
                ),
                const SizedBox(height: 12),
                if (bookableRounds.isEmpty)
                  const Text(
                    "You've completed every round of this tournament.",
                    style: TextStyle(color: Colors.grey),
                  ),
                if (rounds.length > 1 && bookableRounds.isNotEmpty)
                  DropdownButtonFormField<int>(
                    initialValue: roundNumber,
                    decoration: const InputDecoration(
                      labelText: 'Round',
                      border: OutlineInputBorder(),
                      isDense: true,
                    ),
                    items: bookableRounds
                        .map((r) => DropdownMenuItem(
                              value: r.roundNumber,
                              child: Text(
                                  'Round ${r.roundNumber}${r.datesSummary.isNotEmpty ? ' · ${r.datesSummary}' : ''}'),
                            ))
                        .toList(),
                    onChanged: (v) {
                      if (v != null) setDlg(() => roundNumber = v);
                    },
                  ),
                if (rounds.length > 1) const SizedBox(height: 12),
                if (needsTeam(roundNumber)) ...[
                  Builder(
                    builder: (ctx2) {
                      final pickable = pickableTeams();
                      if (pickable.isEmpty) {
                        return Text(
                          isGgaTeams
                              ? (data.me.isAdmin
                                  ? 'No teams yet — form one in the Teams tab.'
                                  : 'Only players on a team can book this '
                                      'round — join the waitlist from the '
                                      'Teams tab.')
                              : (data.me.isAdmin
                                  ? 'No teams yet — form one in the Teams tab.'
                                  : 'Form a team first (Teams tab) — then book a '
                                      'tee time for it. Only the team\'s creator '
                                      'can book it.'),
                          style: const TextStyle(color: Colors.grey),
                        );
                      }
                      return DropdownButtonFormField<int>(
                        initialValue: pickedTeamId,
                        decoration: InputDecoration(
                          labelText:
                              data.me.isAdmin ? 'Team' : 'Your team',
                          border: const OutlineInputBorder(),
                          isDense: true,
                        ),
                        items: pickable
                            .map((tm) => DropdownMenuItem<int>(
                                  value: tm.id,
                                  child: Text(tm.name,
                                      overflow: TextOverflow.ellipsis),
                                ))
                            .toList(),
                        onChanged: (v) =>
                            setDlg(() => pickedTeamId = v),
                      );
                    },
                  ),
                  const SizedBox(height: 12),
                ],
                Row(
                  children: [
                    Expanded(
                      child: OutlinedButton(
                        onPressed: () async {
                          final picked = await showDatePicker(
                            context: ctx,
                            initialDate: date,
                            firstDate: DateTime.now()
                                .subtract(const Duration(days: 1)),
                            lastDate: DateTime.now()
                                .add(const Duration(days: 365)),
                          );
                          if (picked != null) setDlg(() => date = picked);
                        },
                        child: Text(
                            '${date.year}-${date.month.toString().padLeft(2, '0')}-${date.day.toString().padLeft(2, '0')}'),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: OutlinedButton(
                        onPressed: () async {
                          final picked = await showTimePicker(
                              context: ctx,
                              initialTime: time,
                              initialEntryMode: TimePickerEntryMode.input);
                          if (picked != null) setDlg(() => time = picked);
                        },
                        child: Text(time.format(ctx)),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 12),
                if (widget.tournament.showTeeTimeMaxSelector(
                    roundNumber,
                    needsTeam: needsTeam(roundNumber)))
                  Row(
                    mainAxisAlignment:
                        MainAxisAlignment.spaceBetween,
                    children: [
                      const Text('Max players'),
                      Row(
                        children: [
                          IconButton(
                            icon: const Icon(Icons.remove),
                            onPressed: maxPlayers > 1
                                ? () => setDlg(() => maxPlayers--)
                                : null,
                          ),
                          Text('$maxPlayers',
                              style: const TextStyle(
                                  fontWeight: FontWeight.bold)),
                          IconButton(
                            icon: const Icon(Icons.add),
                            onPressed: maxPlayers < 4
                                ? () => setDlg(() => maxPlayers++)
                                : null,
                          ),
                        ],
                      ),
                    ],
                  ),
                if (widget.tournament.isGgaStrokeplayRound(roundNumber))
                  const Text(
                    'Always open to 4 players. Any rostered Teams League '
                    'player can join, regardless of team.',
                    style: TextStyle(color: Colors.grey, fontSize: 12),
                  ),
                if (needsTeam(roundNumber))
                  Text(
                    widget.tournament.isGgaScrambleRound(roundNumber)
                        ? 'One 3-player team per tee time. No other team '
                            'can join.'
                        : 'One rep per team · up to 2 teams per tee time.',
                    style: const TextStyle(
                        color: Colors.grey, fontSize: 12),
                  ),
              ],
            ),
          ),
          actions: [
            TextButton(
                onPressed: () => Navigator.of(ctx).pop(false),
                child: const Text('Cancel')),
            ElevatedButton(
              onPressed: bookableRounds.isEmpty
                  ? null
                  : () async {
                if (needsTeam(roundNumber) && pickedTeamId == null) {
                  showSnack(ctx, 'Pick which team you\'re repping.',
                      error: true);
                  return;
                }
                try {
                  final dateStr =
                      '${date.year}-${date.month.toString().padLeft(2, '0')}-${date.day.toString().padLeft(2, '0')}';
                  final timeStr =
                      '${time.hour.toString().padLeft(2, '0')}:${time.minute.toString().padLeft(2, '0')}';
                  await _api.createTeeTime(
                    widget.tournament.id,
                    label: labelCtrl.text.trim().isEmpty
                        ? 'Tee time'
                        : labelCtrl.text.trim(),
                    date: dateStr,
                    time: timeStr,
                    maxPlayers: maxPlayers,
                    roundNumber: roundNumber,
                    teamId:
                        needsTeam(roundNumber) ? pickedTeamId : null,
                  );
                  if (ctx.mounted) Navigator.of(ctx).pop(true);
                } on ApiException catch (e) {
                  if (ctx.mounted) {
                    showSnack(ctx, friendlyApiMessage(e), error: true);
                  }
                } catch (e) {
                  if (ctx.mounted) {
                    showSnack(ctx, 'Failed: $e', error: true);
                  }
                }
              },
              child: const Text('Create'),
            ),
          ],
        ),
      ),
    );
    if (created == true) _refresh();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: AsyncBody<_TeeTimesData>(
        future: _future,
        onRefresh: _refresh,
        builder: (context, data) {
          // GGA Teams: non-members get the note, not the create button.
          final showNote = widget.tournament.league == 'gga_teams' &&
              !data.me.isAdmin &&
              data.myRealTeams().isEmpty;
          if (data.teeTimes.isEmpty) {
            return ListView(
              physics: const AlwaysScrollableScrollPhysics(),
              children: [
                if (showNote) _notMemberNote(),
                const SizedBox(height: 120),
                const Center(
                    child: Text('No tee times yet. Create one below.')),
              ],
            );
          }
          return ListView.builder(
            physics: const AlwaysScrollableScrollPhysics(),
            itemCount: data.teeTimes.length + (showNote ? 1 : 0),
            itemBuilder: (context, i) {
              if (showNote && i == 0) return _notMemberNote();
              final tt = data.teeTimes[showNote ? i - 1 : i];
              final inIt =
                  tt.players.any((p) => p.discordId == data.me.discordId);
              final isCreator = tt.createdBy == data.me.discordId;
              return CourseTeeTimeCard(
                course: tt.course ??
                    widget.tournament.courseForRound(tt.roundNumber),
                title: tt.label,
                line1:
                    '${formatLocal(tt.startsAtUtc)} · ${widget.tournament.teeTimeCapacityLabel(tt.roundNumber, tt.spotsFilled, tt.maxPlayers)}${tt.roundNumber > 1 ? ' · Round ${tt.roundNumber}' : ''}${isCreator ? ' · yours' : ''}',
                trailing: inIt
                    ? const Icon(Icons.check, color: Colors.green)
                    : tt.isFull
                        ? const Text('Full',
                            style: TextStyle(color: Colors.white70))
                        : const Icon(Icons.chevron_right),
                onTap: () async {
                  await Navigator.of(context).push(MaterialPageRoute(
                    builder: (_) => TeeTimeDetailScreen(
                      auth: widget.auth,
                      settings: widget.settings,
                      tournament: widget.tournament,
                      teeTimeId: tt.id,
                      myDiscordId: data.me.discordId,
                    ),
                  ));
                  _refresh();
                },
              );
            },
          );
        },
      ),
      floatingActionButton: _canCreateTeeTime
          ? FloatingActionButton.extended(
              onPressed: () {
                final d = _lastData;
                if (d != null) _showCreateForm(d);
              },
              icon: const Icon(Icons.add),
              label: const Text('New tee time'),
            )
          : null,
    );
  }

  /// GGA Teams note for players who aren't on a team in this event.
  Widget _notMemberNote() => const Card(
        margin: EdgeInsets.fromLTRB(12, 12, 12, 4),
        child: ListTile(
          leading: Icon(Icons.info_outline, color: Colors.green),
          title: Text(
            'Only players on a team can create tee times for this '
            'event — join the waitlist from the Teams tab.',
            style: TextStyle(fontSize: 14),
          ),
        ),
      );
}

class _TeeTimesData {
  final PlayerMe me;
  final List<TeeTime> teeTimes;
  final List<GgaTeam> teams;

  _TeeTimesData({required this.me, required this.teeTimes, this.teams = const []});

  /// Teams the signed-in player is a REAL member of (placeholders
  /// never count — they carry a null discord_id).
  List<GgaTeam> myRealTeams() =>
      teams.where((t) => t.hasRealMember(me.discordId)).toList();
}

/// Leaderboard tab: ranked entries rendered generically.
class _LeaderboardTab extends StatefulWidget {
  final AuthService auth;
  final SettingsService settings;
  final Tournament tournament;

  const _LeaderboardTab({
    required this.auth,
    required this.settings,
    required this.tournament,
  });

  @override
  State<_LeaderboardTab> createState() => _LeaderboardTabState();
}

class _LeaderboardTabState extends State<_LeaderboardTab> {
  late Future<LeaderboardData> _future;

  /// 0 = tournament leaderboard, 1 = season points standings.
  int _view = 0;

  Timer? _poll;

  ApiClient get _api => ApiClient(
      baseUrl: widget.settings.baseUrl, token: widget.auth.token ?? '');

  @override
  void initState() {
    super.initState();
    _future = _api.getLeaderboard(widget.tournament.id);
    // Live leaderboard: silently re-fetch every 30s while this screen is
    // open, so newly submitted cards appear without a manual pull. Only
    // the tournament view polls; the season view refreshes on pull only.
    _poll = Timer.periodic(const Duration(seconds: 30), (_) {
      if (mounted && _view == 0) _refresh();
    });
  }

  @override
  void dispose() {
    _poll?.cancel();
    super.dispose();
  }

  Future<void> _refresh() async {
    final f = _api.getLeaderboard(widget.tournament.id);
    setState(() => _future = f);
    await f;
  }

  String _formatToPar(String? toPar) {
    if (toPar == null || toPar.isEmpty || toPar == 'null') return '–';
    final n = int.tryParse(toPar);
    if (n == null) return toPar;
    if (n == 0) return 'E';
    return n > 0 ? '+$n' : '$n';
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
          child: DropdownButtonFormField<int>(
            initialValue: _view,
            decoration: const InputDecoration(
              labelText: 'Standings',
              border: OutlineInputBorder(),
              isDense: true,
            ),
            items: const [
              DropdownMenuItem(value: 0, child: Text('Tournament')),
              DropdownMenuItem(value: 1, child: Text('Season')),
            ],
            onChanged: (v) {
              if (v == null) return;
              setState(() => _view = v);
            },
          ),
        ),
        Expanded(child: _view == 0 ? _tournamentView() : _seasonView()),
      ],
    );
  }

  /// Season points standings, shared with the standalone Season
  /// Standings screen.
  Widget _seasonView() =>
      SeasonStandingsView(api: _api, league: widget.tournament.league);

  Widget _tournamentView() {
    return AsyncBody<LeaderboardData>(
      future: _future,
      onRefresh: _refresh,
      builder: (context, data) {
        final entries = data.entries;
        final dnf = data.dnf;
        if (entries.isEmpty && dnf.isEmpty) {
          return ListView(
            physics: const AlwaysScrollableScrollPhysics(),
            children: const [
              SizedBox(height: 120),
              Center(child: Text('No scores posted yet.')),
            ],
          );
        }
        return ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          children: [
            if (entries.isNotEmpty &&
                (data.isAlpenglowHandicap || data.comparison))
              _scoreHeader(data),
            ...List.generate(
                entries.length, (i) => _rankedRow(entries[i], i, data)),
            if (dnf.isNotEmpty)
              const Padding(
                padding: EdgeInsets.fromLTRB(16, 20, 16, 4),
                child: Text('Did not finish',
                    style: TextStyle(
                        fontWeight: FontWeight.bold, fontSize: 14)),
              ),
            ...dnf.map((e) => ListTile(
                  leading: CircleAvatar(
                    backgroundColor: Colors.red.shade50,
                    child: const Text('DNF',
                        style: TextStyle(
                            fontSize: 9,
                            fontWeight: FontWeight.bold,
                            color: Colors.red)),
                  ),
                  title: PlayerName(
                    api: _api,
                    discordId: e.discordId ?? '',
                    displayName: e.name,
                    style: const TextStyle(fontWeight: FontWeight.w600),
                  ),
                  subtitle:
                      Text('Missed Round ${e['missed_round'] ?? '–'}'),
                )),
          ],
        );
      },
    );
  }

  /// The members under a team row: every real member with their
  /// avatar head, a member with no id (a placeholder) as plain text.
  /// Reads the raw members because [LeaderboardEntry.teamMembers]
  /// keeps only the names.
  Widget _teamMemberNames(LeaderboardEntry e) {
    final members = ((e.raw['members'] as List?) ?? [])
        .whereType<Map<String, dynamic>>()
        .toList();
    if (members.isEmpty) {
      return Text(e.teamMembers.join('  &  '),
          style: const TextStyle(fontSize: 12, color: Colors.green));
    }
    return Wrap(
      spacing: 10,
      runSpacing: 2,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        for (final m in members)
          PlayerName(
            api: _api,
            discordId: (m['discord_id'] ?? '').toString(),
            displayName: golferDisplayName(
                (m['display_name'] ?? '?').toString(),
                m['golfplus_handle']?.toString()),
            style: const TextStyle(fontSize: 12, color: Colors.green),
            headSize: 24,
          ),
      ],
    );
  }

  /// The two comparison columns, sized so a phone row still leaves
  /// the name room to ellipsise instead of overflowing: rank circle
  /// and gaps take about 88, these take 122, the name gets the rest.
  static const double _officialCol = 64;
  static const double _ourNetCol = 58;

  /// The plain-words note over a handicap leaderboard. Comparison
  /// gets column labels too, lined up with the rows below (16 of
  /// tile padding, the 40-wide rank circle, its 16 gap), so nobody
  /// has to guess which number is official.
  Widget _scoreHeader(LeaderboardData data) {
    const noteStyle = TextStyle(color: Colors.grey, fontSize: 12);
    if (data.isAlpenglowHandicap) {
      return const Padding(
        padding: EdgeInsets.fromLTRB(16, 12, 16, 4),
        child: Text(
            'Alpenglow handicaps — net is official. '
            'Gross is the small number.',
            style: noteStyle),
      );
    }
    const labelStyle = TextStyle(
        color: Colors.grey, fontSize: 11, fontWeight: FontWeight.bold);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Padding(
          padding: EdgeInsets.fromLTRB(16, 12, 16, 6),
          child: Text(
              'Squabbit is official. Our net is for comparison '
              'only, app cards only.',
              style: noteStyle),
        ),
        const Padding(
          padding: EdgeInsets.symmetric(horizontal: 16),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              SizedBox(width: 56),
              Expanded(child: Text('Player', style: labelStyle)),
              SizedBox(
                width: _officialCol,
                child: Text('Squabbit\nofficial',
                    textAlign: TextAlign.center, style: labelStyle),
              ),
              SizedBox(
                width: _ourNetCol,
                child: Text('Our net',
                    textAlign: TextAlign.center, style: labelStyle),
              ),
            ],
          ),
        ),
        const SizedBox(height: 4),
        const Divider(height: 1),
      ],
    );
  }

  /// One fixed-width score column: the to-par big, one small line
  /// under it (a space when there is nothing, so both columns stay
  /// the same height).
  Widget _scoreColumn(double width, String score, String small,
      {bool official = false}) {
    return SizedBox(
      width: width,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Text(score,
              maxLines: 1,
              textAlign: TextAlign.center,
              style: TextStyle(
                  fontSize: 16,
                  fontWeight:
                      official ? FontWeight.bold : FontWeight.w600,
                  color: official ? null : Colors.grey)),
          Text(small,
              maxLines: 1,
              textAlign: TextAlign.center,
              style: const TextStyle(color: Colors.grey, fontSize: 11)),
        ],
      ),
    );
  }

  /// Standard mode with the comparison on: the official Squabbit
  /// score, then our app-cards-only net — a dash when a player has
  /// no comparison score.
  Widget _comparisonScore(LeaderboardEntry e) {
    final ours = e.comparisonNetToPar;
    final rounds = e.comparisonRounds;
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        _scoreColumn(_officialCol, _formatToPar(e.toPar),
            e.total == null ? ' ' : 'Total ${e.total}',
            official: true),
        _scoreColumn(
            _ourNetCol,
            _formatToPar(ours?.toString()),
            ours == null || rounds == null
                ? ' '
                : '$rounds ${rounds == 1 ? 'round' : 'rounds'}'),
      ],
    );
  }

  /// Alpenglow handicap mode: total and to-par arrive already net,
  /// so the net leads and the gross sits small underneath.
  Widget _handicapScore(LeaderboardEntry e) {
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.end,
      children: [
        Text('${_formatToPar(e.toPar)} net',
            maxLines: 1,
            style:
                const TextStyle(fontWeight: FontWeight.bold, fontSize: 16)),
        Text('Net ${e.total ?? '–'} · Gross ${e.grossTotal ?? '–'}',
            maxLines: 1,
            style: const TextStyle(color: Colors.grey, fontSize: 11)),
      ],
    );
  }

  /// 68.40 reads 68.4, 72.0 reads 72.
  String _trimNum(num v) {
    var s = v.toDouble().toStringAsFixed(2);
    while (s.contains('.') && s.endsWith('0')) {
      s = s.substring(0, s.length - 1);
    }
    return s.endsWith('.') ? s.substring(0, s.length - 1) : s;
  }

  /// The checkable line under an Alpenglow round — what was shot,
  /// what the handicap did, and the par it was measured against.
  /// Null when the round carries none of it.
  String? _roundHandicapLine(Map<String, dynamic> d) {
    final gross = d['gross_total'] as num?;
    final strokes = d['handicap_strokes'] as num?;
    final adjusted = d['adjusted_par'] as num?;
    final parts = [
      if (gross != null) 'Gross ${_trimNum(gross)}',
      if (strokes != null) 'Handicap strokes ${_trimNum(strokes)}',
      if (adjusted != null) 'Adjusted par ${_trimNum(adjusted)}',
    ];
    return parts.isEmpty ? null : parts.join(' · ');
  }

  /// One ranked leaderboard row.
  Widget _rankedRow(LeaderboardEntry e, int i, LeaderboardData data) {
            final rank = e.rank ?? '${i + 1}';
            final rp = e.roundsPlayed;
            final nr = e.numRounds;
            final progress = (rp != null && nr != null && nr > 1)
                ? '$rp/$nr rounds'
                : null;
            // A handicap score takes more of the row than the plain
            // one, so those rows keep the name to one ellipsised line
            // and move the Placeholder chip down into the subtitle —
            // a phone row can't hold chip, name, and two columns.
            // Every other mode renders exactly as it always has.
            final alpenglow = data.isAlpenglowHandicap;
            final comparison = data.comparison && !alpenglow;
            final compact = alpenglow || comparison;
            final detail = [
              ?progress,
              if (compact && e.handicap != null)
                'Hcp ${formatHandicap(e.handicap!)}',
              if (compact && e.isPlaceholder) 'Placeholder',
            ].join(' · ');
            final breakdown = e.roundBreakdown;
            return ExpansionTile(
              leading: CircleAvatar(
                backgroundColor:
                    i == 0 ? Colors.amber.shade700 : Colors.grey.shade300,
                child: Text(rank,
                    style: TextStyle(
                        color: i == 0 ? Colors.white : Colors.black87,
                        fontWeight: FontWeight.bold)),
              ),
              title: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Flexible(
                    child: PlayerName(
                      api: _api,
                      discordId: e.discordId ?? '',
                      displayName: e.name,
                      style:
                          const TextStyle(fontWeight: FontWeight.w600),
                      maxLines: compact ? 1 : null,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                  if (e.isPlaceholder && !compact) ...[
                    const SizedBox(width: 6),
                    const Chip(
                        label: Text('Placeholder'),
                        visualDensity: VisualDensity.compact),
                  ],
                  if (e.onCourse || e.isPending)
                    Text(
                      '${e.onCourse ? ' ⛳' : ''}${e.isPending ? ' ⏳' : ''}',
                      style:
                          const TextStyle(fontWeight: FontWeight.w600),
                    ),
                ],
              ),
              subtitle: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: [
                  if (e.teamMembers.isNotEmpty) _teamMemberNames(e),
                  if (detail.isNotEmpty)
                    Text(detail,
                        style: compact
                            ? const TextStyle(
                                color: Colors.grey, fontSize: 12)
                            : null),
                  if (e.onCourse)
                    Text('⛳ thru ${e.thru ?? '–'}',
                        style: const TextStyle(
                            color: Colors.green,
                            fontWeight: FontWeight.w600)),
                  if (e.isPending)
                    const Text('⏳ awaiting verification',
                        style: TextStyle(
                            color: Colors.grey,
                            fontStyle: FontStyle.italic)),
                ],
              ),
              trailing: alpenglow
                  ? _handicapScore(e)
                  : comparison
                      ? _comparisonScore(e)
                      : Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Text(_formatToPar(e.toPar),
                                style: const TextStyle(
                                    fontWeight: FontWeight.bold,
                                    fontSize: 16)),
                            const SizedBox(width: 12),
                            Text('Total ${e.total ?? '–'}',
                                style:
                                    const TextStyle(color: Colors.grey)),
                          ],
                        ),
              children: breakdown.isEmpty
                  ? []
                  : [
                      Padding(
                        padding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
                        child: Column(
                          children: breakdown.map((d) {
                            final rn =
                                (d['round_number'] as num?)?.toInt() ?? 0;
                            final tot =
                                (d['total'] as num?)?.toInt();
                            final tp =
                                (d['to_par'] as num?)?.toInt();
                            final live = d['status'] == 'in_progress';
                            final thru =
                                (d['thru'] as num?)?.toInt();
                            // Round format label (Mixed tournaments) and
                            // the partial marker for a strokeplay round
                            // where not every member has posted yet.
                            final fmt = d['format']?.toString();
                            final fmtLabel = fmt == null
                                ? null
                                : (roundFormatLabels[fmt] ?? fmt);
                            final isPartial = d['partial'] == true;
                            final posted = (d['posted'] as num?)?.toInt();
                            final rosterSize =
                                (d['roster_size'] as num?)?.toInt();
                            final source = d['source']?.toString();
                            final handicapLine =
                                alpenglow ? _roundHandicapLine(d) : null;
                            final members =
                                ((d['member_scores'] as List?) ?? [])
                                    .whereType<Map<String, dynamic>>()
                                    .toList(growable: false);
                            return Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Row(
                                  mainAxisAlignment:
                                      MainAxisAlignment.spaceBetween,
                                  children: [
                                    Text(
                                        'Round $rn'
                                        '${fmtLabel != null ? ' · $fmtLabel' : ''}'
                                        '${isPartial ? ' · partial' : ''}'
                                        '${posted != null && rosterSize != null ? ' · $posted/$rosterSize' : ''}'
                                        '${source == 'Squabbit' ? ' · Squabbit' : ''}'                                         '${live ? ' ⛳ thru ${thru ?? '–'}' : ''}',
                                        style: const TextStyle(
                                            color: Colors.grey)),
                                    Text(
                                        '${_formatToPar(tp?.toString())} · ${tot ?? '–'}',
                                        style: const TextStyle(
                                            color: Colors.grey)),
                                  ],
                                ),
                                if (handicapLine != null)
                                  Padding(
                                    padding: const EdgeInsets.only(left: 12),
                                    child: Text(handicapLine,
                                        style: const TextStyle(
                                            color: Colors.grey,
                                            fontSize: 12)),
                                  ),
                                // Strokeplay rounds: each member's own
                                // card total, so the team sum is
                                // checkable at a glance.
                                for (final m in members)
                                  Padding(
                                    padding: const EdgeInsets.only(left: 12),
                                    child: Row(
                                      mainAxisAlignment:
                                          MainAxisAlignment.spaceBetween,
                                      children: [
                                        Expanded(
                                          child: PlayerName(
                                            api: _api,
                                            discordId:
                                                (m['discord_id'] ?? '')
                                                    .toString(),
                                            displayName:
                                                '${m['display_name'] ?? '?'}'
                                                '${m['is_placeholder'] == true ? ' · Placeholder' : ''}'
                                                '${m['source'] == 'Squabbit' ? ' · Squabbit' : ''}',

                                            style: const TextStyle(
                                                color: Colors.grey,
                                                fontSize: 12),
                                            overflow:
                                                TextOverflow.ellipsis,
                                            headSize: 24,
                                          ),
                                        ),
                                        Text(
                                            (m['total'] as num?)
                                                    ?.toString() ??
                                                '–',
                                            style: const TextStyle(
                                                color: Colors.grey,
                                                fontSize: 12)),
                                      ],
                                    ),
                                  ),
                              ],
                            );
                          }).toList(),
                        ),
                      ),
                    ],
            );
  }
}

/// Players tab: read-only list of every account with a Golf+ username,
/// grouped by automatic eligibility for this tournament.
class _PlayersTab extends StatefulWidget {
  final AuthService auth;
  final SettingsService settings;
  final Tournament tournament;

  const _PlayersTab({
    required this.auth,
    required this.settings,
    required this.tournament,
  });

  @override
  State<_PlayersTab> createState() => _PlayersTabState();
}

class _PlayersTabState extends State<_PlayersTab> {
  late Future<List<TournamentPlayer>> _future;

  ApiClient get _api => ApiClient(
      baseUrl: widget.settings.baseUrl, token: widget.auth.token ?? '');

  @override
  void initState() {
    super.initState();
    _future = _api.getTournamentPlayers(widget.tournament.id);
  }

  Future<void> _refresh() async {
    final f = _api.getTournamentPlayers(widget.tournament.id);
    setState(() => _future = f);
    await f;
  }

  @override
  Widget build(BuildContext context) {
    return AsyncBody<List<TournamentPlayer>>(
      future: _future,
      onRefresh: _refresh,
      builder: (context, players) {
        if (players.isEmpty) {
          return ListView(
            physics: const AlwaysScrollableScrollPhysics(),
            children: const [
              SizedBox(height: 120),
              Text(
                'No players with a Golf+ username yet.',
                textAlign: TextAlign.center,
                style: TextStyle(color: Colors.grey),
              ),
            ],
          );
        }
        final registered = players.where((p) => p.registered).toList();
        final unregistered = players.where((p) => !p.registered).toList();
        return ListView(
          padding: const EdgeInsets.symmetric(vertical: 8),
          children: [
            _sectionHeader(
                'In this event', registered.length, Colors.green.shade700),
            for (final p in registered) _playerTile(p),
            _sectionHeader(
                'Not in this event', unregistered.length, Colors.grey.shade600),
            for (final p in unregistered) _playerTile(p),
          ],
        );
      },
    );
  }

  Widget _sectionHeader(String label, int count, Color color) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
      child: Row(
        children: [
          Container(
            width: 10,
            height: 10,
            decoration: BoxDecoration(color: color, shape: BoxShape.circle),
          ),
          const SizedBox(width: 8),
          Text(
            '$label · $count',
            style: TextStyle(
              fontSize: 14,
              fontWeight: FontWeight.bold,
              color: color,
            ),
          ),
        ],
      ),
    );
  }

  Widget _playerTile(TournamentPlayer p) {
    // Handle-first display rule: Golf+ username only.
    return ListTile(
      contentPadding:
          const EdgeInsets.symmetric(horizontal: 16, vertical: 2),
      title: PlayerName(
        api: _api,
        discordId: p.discordId,
        displayName: p.golfplusHandle,
        style: const TextStyle(fontWeight: FontWeight.w600),
      ),
      trailing: p.isPlaceholder
          ? const Chip(
              label: Text('Placeholder'),
              visualDensity: VisualDensity.compact)
          : p.registered
              ? Chip(
              label: const Text('In'),
              labelStyle: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.bold,
                  color: Colors.green.shade800),
              backgroundColor: Colors.green.shade100,
              visualDensity: VisualDensity.compact,
            )
          : const Chip(
              label: Text('Not in'),
              labelStyle:
                  TextStyle(fontSize: 12, color: Colors.grey),
              backgroundColor: Color(0xFFF0F0F0),
              visualDensity: VisualDensity.compact,
            ),
    );
  }
}

/// Teams tab for team-format tournaments (alt-shot / best ball / scramble).
/// Teams are tournament-level and persist across rounds. Forming a team:
/// pick a registered partner from the dropdown, or type a name for a
/// partner who isn't in the app.
class _TeamsTab extends StatefulWidget {
  final AuthService auth;
  final SettingsService settings;
  final Tournament tournament;

  const _TeamsTab({
    required this.auth,
    required this.settings,
    required this.tournament,
  });

  @override
  State<_TeamsTab> createState() => _TeamsTabState();
}

class _TeamsTabState extends State<_TeamsTab> {
  Future<List<Map<String, dynamic>>>? _future;
  String? _myDiscordId;
  bool _isAdmin = false;

  ApiClient get _api => ApiClient(
      baseUrl: widget.settings.baseUrl, token: widget.auth.token ?? '');

  @override
  void initState() {
    super.initState();
    _future = _api.getTeams(widget.tournament.id);
    _loadMe();
  }

  Future<void> _loadMe() async {
    try {
      final me = await _api.getMe();
      if (mounted) {
        setState(() {
          _myDiscordId = me.discordId;
          _isAdmin = me.isAdmin;
        });
      }
    } catch (_) {}
  }

  Future<void> _refresh() async {
    final f = _api.getTeams(widget.tournament.id);
    setState(() => _future = f);
    await f;
  }

  Future<void> _formTeam() async {
    final result = await showDialog<_TeamPartner>(
      context: context,
      builder: (ctx) => _FormTeamDialog(
        api: _api,
        tournamentId: widget.tournament.id,
        myDiscordId: _myDiscordId ?? '',
        adminMode: _isAdmin,
      ),
    );
    if (result == null) return;
    try {
      await _api.createTeam(
        widget.tournament.id,
        partnerDiscordId: result.discordId,
        partnerName: result.typedName,
        playerDiscordId: result.player1Id,
      );
      if (!mounted) return;
      showSnack(context, 'Team formed — good luck!');
      await _refresh();
    } on ApiException catch (e) {
      if (!mounted) return;
      showSnack(context, friendlyApiMessage(e), error: true);
    }
  }

  Future<void> _addMember(Map<String, dynamic> team) async {
    final teamId = (team['id'] as num).toInt();
    final memberIds = (team['members'] as List?)
            ?.whereType<Map<String, dynamic>>()
            .map((m) => m['discord_id']?.toString())
            .toSet() ??
        <String?>{};
    final picked = await showDialog<String>(
      context: context,
      builder: (ctx) => _AddTeamMemberDialog(
        api: _api,
        tournamentId: widget.tournament.id,
        excludeIds: memberIds,
      ),
    );
    if (picked == null) return;
    try {
      await _api.addTeamMember(widget.tournament.id, teamId, picked);
      if (!mounted) return;
      showSnack(context, 'Teammate added.');
      await _refresh();
    } on ApiException catch (e) {
      if (!mounted) return;
      showSnack(context, friendlyApiMessage(e), error: true);
    }
  }

  Future<void> _manageRoster(GgaTeam team) async {
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (_) => TeamsRosterAdminSheet(
        api: _api,
        tournamentId: widget.tournament.id,
        teamId: team.id,
        onChanged: _refresh,
      ),
    );
    if (mounted) await _refresh();
  }

  /// Admin: remove a placeholder from a team.
  Future<void> _removePlaceholder(
      GgaTeam team, GgaTeamMember member) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Remove placeholder?'),
        content: Text(
            'Remove "${member.displayName}" from ${team.name}?'),
        actions: [
          TextButton(
              onPressed: () => Navigator.of(ctx).pop(false),
              child: const Text('Cancel')),
          FilledButton(
            onPressed: () => Navigator.of(ctx).pop(true),
            style: FilledButton.styleFrom(
                backgroundColor: Colors.red.shade700),
            child: const Text('Remove'),
          ),
        ],
      ),
    );
    if (confirmed != true) return;
    try {
      await _api.removeTeamPlaceholder(
          widget.tournament.id, team.id, member.displayName);
      if (!mounted) return;
      showSnack(context, 'Placeholder removed.');
      await _refresh();
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    }
  }

  /// Team creator or admin: remove a real member from a team.
  Future<void> _removeMember(GgaTeam team, GgaTeamMember member) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Remove teammate?'),
        content: Text(
            'Remove ${member.label} from ${team.name}?'),
        actions: [
          TextButton(
              onPressed: () => Navigator.of(ctx).pop(false),
              child: const Text('Cancel')),
          FilledButton(
            onPressed: () => Navigator.of(ctx).pop(true),
            style: FilledButton.styleFrom(
                backgroundColor: Colors.red.shade700),
            child: const Text('Remove'),
          ),
        ],
      ),
    );
    if (confirmed != true) return;
    try {
      await _api.removeTeamMember(
          widget.tournament.id, team.id, member.discordId!);
      if (!mounted) return;
      showSnack(context, 'Teammate removed.');
      await _refresh();
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    }
  }

  Future<void> _deleteTeam(Map<String, dynamic> team) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Disband team?'),
        content: Text(
            'Remove team "${team['name']}"? This only works before the team has submitted any scorecards.'),
        actions: [
          TextButton(
              onPressed: () => Navigator.of(ctx).pop(false),
              child: const Text('Cancel')),
          FilledButton(
            onPressed: () => Navigator.of(ctx).pop(true),
            style: FilledButton.styleFrom(
                backgroundColor: Colors.red.shade700),
            child: const Text('Disband'),
          ),
        ],
      ),
    );
    if (confirmed != true) return;
    try {
      await _api.deleteTeam(
          widget.tournament.id, (team['id'] as num).toInt());
      if (!mounted) return;
      showSnack(context, 'Team disbanded.');
      await _refresh();
    } on ApiException catch (e) {
      if (!mounted) return;
      showSnack(context, friendlyApiMessage(e), error: true);
    }
  }

  @override
  Widget build(BuildContext context) {
    // GGA Teams squads are admin-managed: only admins form teams
    // (for other players); everyone else joins the waitlist.
    final canFormTeam = widget.tournament.league != 'gga_teams' || _isAdmin;
    return Scaffold(
      floatingActionButton: canFormTeam
          ? FloatingActionButton.extended(
              onPressed: _formTeam,
              icon: const Icon(Icons.group_add),
              label: const Text('Form a team'),
            )
          : null,
      body: FutureBuilder<List<Map<String, dynamic>>>(
        future: _future,
        builder: (context, snap) {
          if (snap.connectionState == ConnectionState.waiting) {
            return const Center(child: CircularProgressIndicator());
          }
          if (snap.hasError) {
            return Center(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const Text('Could not load teams.'),
                  const SizedBox(height: 8),
                  TextButton(
                      onPressed: _refresh, child: const Text('Retry')),
                ],
              ),
            );
          }
          final teams = snap.data ?? [];
          if (teams.isEmpty) {
            return Center(
              child: Padding(
                padding: const EdgeInsets.all(32),
                child: Text(
                  widget.tournament.league == 'gga_teams' && !_isAdmin
                      ? 'No teams yet. Join the waitlist from the Teams '
                          'tab on Home and an admin will place you on a team.'
                      : 'No teams yet. Tap "Form a team" and pick your partner.',
                  textAlign: TextAlign.center,
                  style: const TextStyle(color: Colors.grey),
                ),
              ),
            );
          }
          return RefreshIndicator(
            onRefresh: _refresh,
            child: ListView.builder(
              padding: const EdgeInsets.fromLTRB(12, 12, 12, 80),
              itemCount: teams.length,
              itemBuilder: (context, i) {
                final raw = teams[i];
                final team = GgaTeam.fromJson(raw);
                final canDelete = _isAdmin ||
                    team.createdBy == _myDiscordId;
                // GGA Teams squads are exactly 3 (alt-shot pairs 2,
                // other team formats 4) — the creator/admin can add
                // teammates until the team is full.
                final cap = widget.tournament.format == 'mixed'
                    ? 3
                    : widget.tournament.format == 'alt_shot'
                        ? 2
                        : 4;
                final canAdd = canDelete &&
                    team.members.length < cap &&
                    !(_isAdmin &&
                        widget.tournament.league == 'gga_teams');
                return Card(
                  margin: const EdgeInsets.symmetric(vertical: 6),
                  child: Padding(
                    padding: const EdgeInsets.fromLTRB(12, 8, 12, 8),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          children: [
                            const Icon(Icons.groups, color: Colors.green),
                            const SizedBox(width: 8),
                            Expanded(
                              child: Text(team.name,
                                  style: const TextStyle(
                                      fontWeight: FontWeight.bold,
                                      fontSize: 16)),
                            ),
                            if (canAdd)
                              IconButton(
                                tooltip: 'Add a teammate',
                                icon: const Icon(Icons.person_add,
                                    color: Colors.green),
                                onPressed: () => _addMember(raw),
                              ),
                            if (canDelete)
                              IconButton(
                                tooltip: 'Disband team',
                                icon: const Icon(Icons.delete_outline,
                                    color: Colors.red),
                                onPressed: () => _deleteTeam(raw),
                              ),
                          ],
                        ),
                        ...team.members
                            .map((m) => _memberRow(team, m, canDelete)),
                        // Legacy typed partner name (pre-placeholder
                        // flow): a typed name, not a real player — same
                        // Placeholder label, no profile behind it.
                        if (team.partnerName != null)
                          _nameLine(team.partnerName!, placeholder: true),
                        if (_isAdmin &&
                            widget.tournament.league == 'gga_teams')
                          Padding(
                            padding: const EdgeInsets.only(top: 8),
                            child: FilledButton.icon(
                              onPressed: () => _manageRoster(team),
                              icon: const Icon(Icons.manage_accounts),
                              label: const Text('Manage roster'),
                            ),
                          ),
                      ],
                    ),
                  ),
                );
              },
            ),
          );
        },
      ),
    );
  }

  /// One member row. Placeholders render distinctly — name + a small
  /// "Placeholder" chip, never as a real player (no profile link).
  /// There is no invitation or acceptance step: a matching Golf+
  /// handle takes the slot automatically. Real
  /// members get a remove button for the creator/admin; placeholders
  /// get one for admins only.
  Widget _memberRow(GgaTeam team, GgaTeamMember m, bool canManage) {
    // Admin GGA Teams corrections go through Manage roster so they
    // apply to the remaining season, never completed history.
    final canRemove = _isAdmin && widget.tournament.league == 'gga_teams'
        ? false
        : m.isPlaceholder
            ? _isAdmin
            : canManage;
    return _nameLine(
      m.label,
      discordId: m.isRealMember ? m.discordId : null,
      placeholder: m.isPlaceholder,
      onRemove: canRemove
          ? () => m.isPlaceholder
              ? _removePlaceholder(team, m)
              : _removeMember(team, m)
          : null,
      removeTooltip:
          m.isPlaceholder ? 'Remove placeholder' : 'Remove teammate',
    );
  }

  /// A name line, optionally with the "Placeholder" chip and a remove
  /// button.
  Widget _nameLine(String label,
      {String? discordId,
      bool placeholder = false,
      VoidCallback? onRemove,
      String? removeTooltip}) {
    return Padding(
      padding: const EdgeInsets.only(left: 32, top: 2, bottom: 2),
      child: Row(
        children: [
          Expanded(
            child: Row(
              children: [
                Flexible(
                  // A real member carries their avatar head; a
                  // placeholder or typed partner stays plain text.
                  child: PlayerName(
                    api: _api,
                    discordId: discordId ?? '',
                    displayName: label,
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
                if (placeholder) ...[
                  const SizedBox(width: 6),
                  const Chip(
                    label: Text('Placeholder',
                        style: TextStyle(fontSize: 11)),
                    visualDensity: VisualDensity.compact,
                    padding: EdgeInsets.zero,
                  ),
                ],
              ],
            ),
          ),
          if (onRemove != null)
            IconButton(
              tooltip: removeTooltip ?? 'Remove',
              icon: const Icon(Icons.remove_circle_outline,
                  color: Colors.red, size: 20),
              visualDensity: VisualDensity.compact,
              onPressed: onRemove,
            ),
        ],
      ),
    );
  }
}

/// Dialog to add a registered player to a team: pick from the
/// registered players who aren't on the team yet. (GGA Teams squads
/// need a 3rd member — team creation only picks one partner.)
class _AddTeamMemberDialog extends StatefulWidget {
  final ApiClient api;
  final String tournamentId;
  final Set<String?> excludeIds;

  const _AddTeamMemberDialog({
    required this.api,
    required this.tournamentId,
    required this.excludeIds,
  });

  @override
  State<_AddTeamMemberDialog> createState() => _AddTeamMemberDialogState();
}

class _AddTeamMemberDialogState extends State<_AddTeamMemberDialog> {
  String? _pickedId;
  Future<List<TournamentPlayer>>? _playersFuture;

  @override
  void initState() {
    super.initState();
    _playersFuture = widget.api.getTournamentPlayers(widget.tournamentId);
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('Add a teammate'),
      content: FutureBuilder<List<TournamentPlayer>>(
        future: _playersFuture,
        builder: (context, snap) {
          if (snap.connectionState == ConnectionState.waiting) {
            return const SizedBox(
                height: 80,
                child: Center(child: CircularProgressIndicator()));
          }
          final options = (snap.data ?? [])
              .where((p) =>
                  !p.isPlaceholder &&
                  p.registered && !widget.excludeIds.contains(p.discordId))
              .toList();
          if (options.isEmpty) {
            return const Text(
                'No registered players left to add — everyone is already '
                'on this team or not registered.');
          }
          return DropdownButtonFormField<String>(
            initialValue: _pickedId,
            decoration: const InputDecoration(
              labelText: 'Teammate',
              border: OutlineInputBorder(),
              isDense: true,
            ),
            isExpanded: true,
            items: options
                .map((p) => DropdownMenuItem(
                      value: p.discordId,
                      child: Text(
                        p.golfplusHandle.isNotEmpty
                            ? p.golfplusHandle
                            : p.displayName,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ))
                .toList(),
            onChanged: (v) => setState(() => _pickedId = v),
          );
        },
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('Cancel'),
        ),
        FilledButton(
          onPressed: _pickedId == null
              ? null
              : () => Navigator.of(context).pop(_pickedId),
          child: const Text('Add'),
        ),
      ],
    );
  }
}

/// Team choice from the form-team dialog: the partner is either a
/// registered player (discordId) or a typed name. player1Id is set only
/// in admin mode — the admin picks Player 1, who becomes the team's
/// creator and rep; everyone else forms a team as themselves.
class _TeamPartner {
  final String? discordId;
  final String? typedName;
  final String? player1Id;

  const _TeamPartner({this.discordId, this.typedName, this.player1Id});
}

/// Dialog to form a team: pick a registered partner from the dropdown, or
/// type a partner name for someone not in the app. Admins additionally
/// pick Player 1 (any registered player) instead of teaming themselves.
class _FormTeamDialog extends StatefulWidget {
  final ApiClient api;
  final String tournamentId;
  final String myDiscordId;
  final bool adminMode;

  const _FormTeamDialog({
    required this.api,
    required this.tournamentId,
    required this.myDiscordId,
    this.adminMode = false,
  });

  @override
  State<_FormTeamDialog> createState() => _FormTeamDialogState();
}

class _FormTeamDialogState extends State<_FormTeamDialog> {
  bool _typed = false;
  String? _pickedId;
  String? _player1Id;
  final _nameCtrl = TextEditingController();
  Future<List<TournamentPlayer>>? _playersFuture;

  @override
  void initState() {
    super.initState();
    _playersFuture = widget.api.getTournamentPlayers(widget.tournamentId);
  }

  @override
  void dispose() {
    _nameCtrl.dispose();
    super.dispose();
  }

  /// Player 1 is the admin in admin mode until they pick someone;
  /// otherwise it's always the person forming the team.
  String get _effectivePlayer1 =>
      widget.adminMode ? (_player1Id ?? '') : widget.myDiscordId;

  DropdownButtonFormField<String> _playerDropdown({
    required String label,
    required String? value,
    required List<TournamentPlayer> options,
    required ValueChanged<String?> onChanged,
    Key? key,
  }) {
    return DropdownButtonFormField<String>(
      key: key,
      initialValue: value,
      decoration: InputDecoration(
        labelText: label,
        border: const OutlineInputBorder(),
        isDense: true,
      ),
      items: options
          .map((p) => DropdownMenuItem(
                value: p.discordId,
                child: Text(
                  p.golfplusHandle.isNotEmpty
                      ? p.golfplusHandle
                      : p.displayName,
                  overflow: TextOverflow.ellipsis,
                ),
              ))
          .toList(),
      onChanged: onChanged,
    );
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('Form a team'),
      content: SizedBox(
        width: double.maxFinite,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            if (widget.adminMode) ...[
              FutureBuilder<List<TournamentPlayer>>(
                future: _playersFuture,
                builder: (context, snap) {
                  if (snap.connectionState == ConnectionState.waiting) {
                    return const Center(child: CircularProgressIndicator());
                  }
                  final options = (snap.data ?? [])
                      .where((p) => !p.isPlaceholder && p.registered)
                      .toList();
                  if (options.isEmpty) {
                    return const Text('No registered players yet.',
                        style: TextStyle(color: Colors.grey));
                  }
                  return _playerDropdown(
                    label: 'Player 1 (team creator & rep)',
                    value: _player1Id,
                    options: options,
                    onChanged: (v) => setState(() {
                      _player1Id = v;
                      if (_pickedId == v) _pickedId = null;
                    }),
                  );
                },
              ),
              const SizedBox(height: 12),
            ],
            SegmentedButton<bool>(
              segments: const [
                ButtonSegment(
                    value: false,
                    label: Text('Pick a player'),
                    icon: Icon(Icons.person_search)),
                ButtonSegment(
                    value: true,
                    label: Text('Type a name'),
                    icon: Icon(Icons.edit)),
              ],
              selected: {_typed},
              onSelectionChanged: (s) => setState(() => _typed = s.first),
            ),
            const SizedBox(height: 12),
            if (_typed)
              TextField(
                controller: _nameCtrl,
                textCapitalization: TextCapitalization.words,
                decoration: const InputDecoration(
                  labelText: "Partner's name",
                  hintText: 'As it should appear on the leaderboard',
                  border: OutlineInputBorder(),
                ),
              )
            else
              FutureBuilder<List<TournamentPlayer>>(
                future: _playersFuture,
                builder: (context, snap) {
                  if (snap.connectionState == ConnectionState.waiting) {
                    return const Center(child: CircularProgressIndicator());
                  }
                  final options = (snap.data ?? [])
                      .where((p) =>
                          !p.isPlaceholder &&
                          p.registered &&
                          p.discordId != _effectivePlayer1)
                      .toList();
                  if (options.isEmpty) {
                    return const Text(
                        'No other registered players yet.',
                        style: TextStyle(color: Colors.grey));
                  }
                  return _playerDropdown(
                    key: ValueKey('partner-$_player1Id'),
                    label: 'Partner',
                    value: _pickedId,
                    options: options,
                    onChanged: (v) => setState(() => _pickedId = v),
                  );
                },
              ),
            if (widget.adminMode)
              const Padding(
                padding: EdgeInsets.only(top: 10),
                child: Text(
                  'Player 1 becomes the team\'s creator — they\'re the '
                  'one who reps it on tee times.',
                  style: TextStyle(color: Colors.grey, fontSize: 12),
                ),
              ),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('Cancel'),
        ),
        FilledButton(
          onPressed: () {
            if (widget.adminMode && _player1Id == null) return;
            final p1 = widget.adminMode ? _player1Id : null;
            if (_typed) {
              final name = _nameCtrl.text.trim();
              if (name.isEmpty) return;
              Navigator.of(context)
                  .pop(_TeamPartner(typedName: name, player1Id: p1));
            } else {
              if (_pickedId == null) return;
              Navigator.of(context)
                  .pop(_TeamPartner(discordId: _pickedId, player1Id: p1));
            }
          },
          child: const Text('Form team'),
        ),
      ],
    );
  }
}
