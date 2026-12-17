import 'package:flutter/material.dart';

import '../models/models.dart';
import '../services/api_client.dart';
import '../widgets/common.dart';

/// Admin Alpenglow handicaps for one GGAccessible stroke tournament:
/// which scoring is official, each round's adjusted par, and every
/// player's locked handicap. Squabbit / standard stays official
/// until an admin turns Alpenglow handicaps on here — and then only
/// app cards count, which the switch warns about when Squabbit scores
/// have already been imported. Every edit returns the whole admin
/// payload, so the screen always shows what the server saved.
class HandicapAdminScreen extends StatefulWidget {
  final ApiClient api;
  final String tournamentId;
  final String tournamentName;

  const HandicapAdminScreen({
    super.key,
    required this.api,
    required this.tournamentId,
    required this.tournamentName,
  });

  @override
  State<HandicapAdminScreen> createState() => _HandicapAdminScreenState();
}

class _HandicapAdminScreenState extends State<HandicapAdminScreen> {
  late Future<Map<String, dynamic>> _future;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _future = widget.api.getHandicapAdmin(widget.tournamentId);
  }

  List<Map<String, dynamic>> _list(Map<String, dynamic> d, String key) =>
      ((d[key] as List?) ?? [])
          .whereType<Map<String, dynamic>>()
          .toList(growable: false);

  /// 6.0 shows as 6, 6.50 as 6.5 — no trailing zeros on handicaps
  /// or adjusted pars.
  String _trim(double v) {
    var s = v.toStringAsFixed(2);
    while (s.contains('.') && s.endsWith('0')) {
      s = s.substring(0, s.length - 1);
    }
    return s.endsWith('.') ? s.substring(0, s.length - 1) : s;
  }

  String _cap(String s) {
    final t = s.replaceAll('_', ' ').trim();
    return t.isEmpty ? t : t[0].toUpperCase() + t.substring(1);
  }

  Future<void> _act(Future<Map<String, dynamic>> Function() run,
      String success) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      final data = await run();
      if (!mounted) return;
      setState(() => _future = Future.value(data));
      showSnack(context, success);
    } on ApiException catch (e) {
      // The server's own words cover the refusals (a completed
      // tournament, handicaps not available here).
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } catch (e) {
      if (mounted) showSnack(context, '$e', error: true);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<bool> _confirm(String title, String body, String action) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(title),
        content: Text(body),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('Cancel')),
          FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: Text(action)),
        ],
      ),
    );
    return ok == true;
  }

  Future<void> _setMode(bool alpenglow, int squabbitImports) async {
    if (alpenglow && squabbitImports > 0) {
      final ok = await _confirm(
        'Use Alpenglow handicaps?',
        'This tournament has $squabbitImports imported Squabbit '
            '${squabbitImports == 1 ? 'score' : 'scores'}. While '
            'Alpenglow handicaps are on, Squabbit scores will not '
            'count or rank — only app cards will.',
        'Use Alpenglow',
      );
      if (!ok || !mounted) return;
    }
    await _act(
        () => widget.api.setScoringMode(widget.tournamentId,
            alpenglow ? 'alpenglow_handicap' : 'standard'),
        alpenglow
            ? 'Alpenglow handicaps are now official.'
            : 'Squabbit / standard scoring is now official.');
  }

  /// "+6" is a plus 6, stored as -6; a plain "10" is a 10. A minus
  /// sign is refused rather than guessed at — in golf writing the
  /// plus is the one that means better than scratch.
  double? _parseHandicap(String raw) {
    final s = raw.replaceAll(' ', '').trim();
    if (!RegExp(r'^\+?(\d+(\.\d*)?|\.\d+)$').hasMatch(s)) return null;
    final plus = s.startsWith('+');
    final v = double.tryParse(plus ? s.substring(1) : s);
    if (v == null || !v.isFinite) return null;
    if (v == 0) return 0;
    return plus ? -v : v;
  }

  Future<void> _editHandicap(Map<String, dynamic> p) async {
    final name = golferDisplayName((p['display_name'] ?? '?').toString(),
        p['golfplus_handle']?.toString());
    final current = (p['handicap'] as num?)?.toDouble();
    final value = await showDialog<double>(
      context: context,
      builder: (_) => _NumberEditDialog(
        title: '$name handicap',
        explanation: 'Enter 10 for a 10 handicap. '
            'Enter +6 for a plus 6.',
        initial: current == null ? '' : formatHandicap(current),
        label: 'Handicap',
        hint: '+6 or 10',
        // Plain text, not a number pad: the + has to be reachable
        // on every phone keyboard.
        keyboardType: TextInputType.text,
        parse: _parseHandicap,
        error: 'Use +6 for a plus handicap, or 10 for a 10.',
      ),
    );
    if (value == null || !mounted) return;
    await _act(
        () => widget.api.setTournamentHandicap(
            widget.tournamentId, p['discord_id'].toString(), value),
        '$name handicap saved.');
  }

  Future<void> _editSeed(Map<String, dynamic> p) async {
    final name = golferDisplayName((p['display_name'] ?? '?').toString(),
        p['golfplus_handle']?.toString());
    final current = (p['league_seed'] as num?)?.toDouble();
    final value = await showDialog<double>(
      context: context,
      builder: (_) => _NumberEditDialog(
        title: '$name starting handicap',
        explanation: 'The season starting number. Future tournaments '
            'derive from it; this tournament keeps its locked handicap '
            'until you edit that itself.',
        initial: current == null ? '' : formatHandicap(current),
        label: 'Starting handicap',
        hint: '+6 or 10',
        keyboardType: TextInputType.text,
        parse: _parseHandicap,
        error: 'Use +6 for a plus handicap, or 10 for a 10.',
      ),
    );
    if (value == null || !mounted) return;
    await _act(
        () => widget.api.setHandicapSeed(
            widget.tournamentId, p['discord_id'].toString(), value),
        '$name starting handicap saved.');
  }

  double? _parseAdjustedPar(String raw) {
    final v = double.tryParse(raw.trim());
    return v == null || !v.isFinite || v <= 0 ? null : v;
  }

  Future<void> _editAdjustedPar(Map<String, dynamic> r) async {
    final rn = (r['round_number'] as num?)?.toInt() ?? 0;
    final current = (r['adjusted_par'] as num?)?.toDouble();
    final value = await showDialog<double>(
      context: context,
      builder: (_) => _NumberEditDialog(
        title: 'Round $rn adjusted par',
        explanation: '${r['course'] ?? 'Course not set'}'
            ' · Par ${r['par'] ?? '–'}',
        initial: current == null ? '' : _trim(current),
        label: 'Adjusted par',
        hint: '68.4',
        keyboardType: const TextInputType.numberWithOptions(decimal: true),
        parse: _parseAdjustedPar,
        error: 'Enter a number above 0, for example 68.4.',
      ),
    );
    if (value == null || !mounted) return;
    await _act(
        () => widget.api.setAdjustedPar(widget.tournamentId, rn, value),
        'Round $rn adjusted par saved.');
  }

  Future<void> _resetAdjustedPar(Map<String, dynamic> r) async {
    final rn = (r['round_number'] as num?)?.toInt() ?? 0;
    final ok = await _confirm(
      'Reset Round $rn adjusted par?',
      'The number set by hand goes away and the round goes back to '
          'the seeded adjusted par, if there is one.',
      'Reset',
    );
    if (!ok || !mounted) return;
    await _act(() => widget.api.setAdjustedPar(widget.tournamentId, rn, null),
        'Round $rn adjusted par reset.');
  }

  Widget _round(Map<String, dynamic> r) {
    final rn = (r['round_number'] as num?)?.toInt() ?? 0;
    final adjusted = (r['adjusted_par'] as num?)?.toDouble();
    final override = r['adjusted_par_override'] == true;
    final setup = <String>[];
    void add(String key, String suffix) {
      final v = r[key]?.toString().trim() ?? '';
      if (v.isNotEmpty) setup.add('${_cap(v)} $suffix');
    }

    add('tee_position', 'tees');
    add('pin_position', 'pins');
    add('wind_strength', 'wind');
    add('green_speed', 'greens');
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 8),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Expanded(
            child: Text('Round $rn · ${r['course'] ?? 'Course not set'}',
                style: const TextStyle(fontWeight: FontWeight.w600)),
          ),
          if (adjusted != null)
            Text(_trim(adjusted),
                style: const TextStyle(
                    fontWeight: FontWeight.bold, fontSize: 16))
          else
            const Icon(Icons.warning_amber, color: Colors.red),
        ]),
        if (setup.isNotEmpty)
          Text(setup.join(' · '),
              style: const TextStyle(color: Colors.grey)),
        if (adjusted != null)
          Text('Par ${r['par'] ?? '–'} · Adjusted par ${_trim(adjusted)}'
              '${override ? ' · set by admin' : ''}')
        else
          Text('Par ${r['par'] ?? '–'} · Adjusted par missing',
              style: const TextStyle(
                  color: Colors.red, fontWeight: FontWeight.bold)),
        Wrap(spacing: 8, children: [
          TextButton(
            onPressed: _busy ? null : () => _editAdjustedPar(r),
            child: Text(
                adjusted == null
                    ? 'Enter adjusted par'
                    : 'Edit adjusted par'),
          ),
          if (override)
            TextButton(
              onPressed: _busy ? null : () => _resetAdjustedPar(r),
              child: const Text('Reset'),
            ),
        ]),
      ]),
    );
  }

  /// Where a locked handicap came from, in plain words. A source
  /// this screen doesn't know yet still shows, just as it came.
  String? _sourceLabel(dynamic raw) {
    final s = raw?.toString().trim() ?? '';
    if (s.isEmpty) return null;
    return switch (s.toLowerCase()) {
      'admin' || 'manual' => 'set by admin',
      'golfplus' || 'golf_plus' || 'golf+' => 'from Golf+',
      'gate' || 'gate_profile' || 'gate_form' => 'from the gate form',
      'profile' => 'from their profile',
      'squabbit' => 'from Squabbit',
      'league_season' => 'league handicap',
      'last_known' => 'last known Golf+',
      _ => 'source: ${s.replaceAll('_', ' ')}',
    };
  }

  Widget _player(Map<String, dynamic> p, {bool trial = false}) {
    final handicap = (p['handicap'] as num?)?.toDouble();
    final source = _sourceLabel(p['handicap_source']);
    final league = (p['league_handicap'] as num?)?.toDouble();
    final seed = (p['league_seed'] as num?)?.toDouble();
    final leagueRounds = (p['league_rounds'] as num?)?.toInt() ?? 0;
    return ListTile(
      contentPadding: EdgeInsets.zero,
      title: Text(golferDisplayName((p['display_name'] ?? '?').toString(),
          p['golfplus_handle']?.toString())),
      subtitle: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (handicap == null)
            const Text('No handicap — not ranked',
                style: TextStyle(color: Colors.red))
          else
            Text('Locked for this tournament'
                '${source == null ? '' : ' · $source'}'),
          if (trial && league != null)
            Text('League ${formatHandicap(league)} · started '
                '${seed == null ? '–' : formatHandicap(seed)} · '
                '$leagueRounds counted '
                '${leagueRounds == 1 ? 'round' : 'rounds'}'),
          if (trial)
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton(
                onPressed: _busy ? null : () => _editSeed(p),
                child: Text(seed == null
                    ? 'Enter starting handicap'
                    : 'Edit starting handicap'),
              ),
            ),
        ],
      ),
      trailing: Row(mainAxisSize: MainAxisSize.min, children: [
        Text(handicap == null ? '–' : formatHandicap(handicap),
            style:
                const TextStyle(fontWeight: FontWeight.bold, fontSize: 16)),
        IconButton(
          icon: const Icon(Icons.edit),
          tooltip: 'Edit handicap',
          onPressed: _busy ? null : () => _editHandicap(p),
        ),
      ]),
      onTap: _busy ? null : () => _editHandicap(p),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Handicaps')),
      body: AsyncBody<Map<String, dynamic>>(
        future: _future,
        onRefresh: () async {
          final f = widget.api.getHandicapAdmin(widget.tournamentId);
          setState(() => _future = f);
          await f;
        },
        builder: (context, data) {
          final alpenglow = data['mode'] == 'alpenglow_handicap';
          final completed = data['status'] == 'completed';
          final imports = (data['squabbit_imports'] as num?)?.toInt() ?? 0;
          final rounds = _list(data, 'rounds');
          final players = _list(data, 'players');
          final trial = data['league_handicap_trial']
              as Map<String, dynamic>?;
          return ListView(padding: const EdgeInsets.all(16), children: [
            Text(widget.tournamentName,
                style: Theme.of(context).textTheme.titleLarge),
            const SizedBox(height: 16),
            Text('Official scoring',
                style: Theme.of(context).textTheme.titleMedium),
            const SizedBox(height: 4),
            Text(alpenglow
                ? 'Alpenglow handicaps are official. Only app cards '
                    'count and rank, using each player\'s locked '
                    'handicap below. Squabbit scores do not count.'
                : 'Squabbit / standard scoring is official — Squabbit '
                    'scores count where this tournament uses them. '
                    'Our Alpenglow net, when it shows on the '
                    'leaderboard, is for comparison only.'),
            if (imports > 0)
              Text('$imports imported Squabbit '
                  '${imports == 1 ? 'score' : 'scores'}'
                  '${alpenglow ? ', not counting while Alpenglow handicaps are on' : ''}.',
                  style: const TextStyle(color: Colors.grey)),
            SwitchListTile(
              contentPadding: EdgeInsets.zero,
              title: const Text('Use Alpenglow handicaps'),
              value: alpenglow,
              onChanged:
                  _busy || completed ? null : (v) => _setMode(v, imports),
            ),
            if (completed)
              const Text(
                  'This tournament is completed, so its scoring mode '
                  'can\'t be changed.',
                  style: TextStyle(color: Colors.grey)),
            if (trial != null) ...[
              const SizedBox(height: 12),
              Text('League handicap shadow trial',
                  style: Theme.of(context).textTheme.titleMedium),
              Text('Squabbit stays official. Our handicap starts from '
                  'Golf+ once, then moves only on verified app rounds '
                  'in this league after each tournament ends. Events '
                  'ending before ${trial['counts_from']} never count.'),
            ],
            const Divider(height: 32),
            Text('Rounds', style: Theme.of(context).textTheme.titleMedium),
            const Text('Adjusted par is what net scores are measured '
                'against for each round.'),
            if (rounds.isEmpty) const Text('No rounds.'),
            for (final r in rounds) _round(r),
            const Divider(height: 32),
            Text('Players', style: Theme.of(context).textTheme.titleMedium),
            const Text('Handicaps are locked for this tournament. '
                'Editing one here changes this tournament only.'),
            if (players.isEmpty) const Text('No players.'),
            for (final p in players) _player(p, trial: trial != null),
          ]);
        },
      ),
    );
  }
}

/// One number, explained in plain words, refused in the dialog when
/// it doesn't parse. A widget of its own so the text controller
/// lives and dies with the dialog — disposing it the moment the
/// dialog future completes breaks the exit animation.
class _NumberEditDialog extends StatefulWidget {
  final String title;
  final String explanation;
  final String initial;
  final String label;
  final String hint;
  final TextInputType keyboardType;
  final double? Function(String) parse;
  final String error;

  const _NumberEditDialog({
    required this.title,
    required this.explanation,
    required this.initial,
    required this.label,
    required this.hint,
    required this.keyboardType,
    required this.parse,
    required this.error,
  });

  @override
  State<_NumberEditDialog> createState() => _NumberEditDialogState();
}

class _NumberEditDialogState extends State<_NumberEditDialog> {
  late final TextEditingController _controller =
      TextEditingController(text: widget.initial);
  String? _error;

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text(widget.title),
      content: Column(mainAxisSize: MainAxisSize.min, children: [
        Text(widget.explanation),
        const SizedBox(height: 12),
        TextField(
          controller: _controller,
          autofocus: true,
          autocorrect: false,
          keyboardType: widget.keyboardType,
          decoration: InputDecoration(
            labelText: widget.label,
            hintText: widget.hint,
            errorText: _error,
          ),
          onChanged: (_) {
            if (_error != null) setState(() => _error = null);
          },
        ),
      ]),
      actions: [
        TextButton(
            onPressed: () => Navigator.pop(context),
            child: const Text('Cancel')),
        FilledButton(
            onPressed: () {
              final v = widget.parse(_controller.text);
              if (v == null) {
                setState(() => _error = widget.error);
                return;
              }
              Navigator.pop(context, v);
            },
            child: const Text('Save')),
      ],
    );
  }
}
