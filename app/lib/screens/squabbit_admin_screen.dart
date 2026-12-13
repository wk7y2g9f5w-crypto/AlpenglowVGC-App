import 'package:flutter/material.dart';

import '../services/api_client.dart';
import '../widgets/common.dart';

/// Admin Squabbit link, placeholder review, and imported-score fixes.
/// Very close unique Golf+ names claim automatically; active rows here
/// are the ambiguous or unmatched names Cayden wanted kept for admins.
class SquabbitAdminScreen extends StatefulWidget {
  final ApiClient api;
  final String tournamentId;
  final String tournamentName;

  const SquabbitAdminScreen({
    super.key,
    required this.api,
    required this.tournamentId,
    required this.tournamentName,
  });

  @override
  State<SquabbitAdminScreen> createState() => _SquabbitAdminScreenState();
}

class _SquabbitAdminScreenState extends State<SquabbitAdminScreen> {
  late Future<Map<String, dynamic>> _future;
  final _url = TextEditingController();
  bool _enabled = true;
  bool _busy = false;
  bool _seeded = false;

  String get _base => '/api/tournaments/${widget.tournamentId}';

  @override
  void initState() {
    super.initState();
    _future = widget.api.getSquabbitAdmin(widget.tournamentId);
  }

  @override
  void dispose() {
    _url.dispose();
    super.dispose();
  }

  List<Map<String, dynamic>> _list(Map<String, dynamic> d, String key) =>
      ((d[key] as List?) ?? [])
          .whereType<Map<String, dynamic>>()
          .toList(growable: false);

  Future<void> _act(Future<Map<String, dynamic>> Function() run,
      String success) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      final data = await run();
      _seeded = false;
      setState(() => _future = Future.value(data));
      if (mounted) showSnack(context, success);
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } catch (e) {
      if (mounted) showSnack(context, '$e', error: true);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<String?> _text(String title, [String initial = '']) async {
    final c = TextEditingController(text: initial);
    final value = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(title),
        content: TextField(controller: c, autofocus: true),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx),
              child: const Text('Cancel')),
          FilledButton(
              onPressed: () => Navigator.pop(ctx, c.text.trim()),
              child: const Text('Save')),
        ],
      ),
    );
    c.dispose();
    return value == null || value.isEmpty ? null : value;
  }

  Future<String?> _pickPlayer(List<Map<String, dynamic>> players) async {
    String? picked;
    return showDialog<String>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setState) => AlertDialog(
          title: const Text('Claim for app player'),
          content: DropdownButtonFormField<String>(
            initialValue: picked,
            isExpanded: true,
            decoration: const InputDecoration(labelText: 'Golf+ username'),
            items: players
                .map((p) => DropdownMenuItem(
                      value: p['discord_id'].toString(),
                      child: Text((p['golfplus_handle'] ?? p['display_name'])
                          .toString()),
                    ))
                .toList(),
            onChanged: (v) => setState(() => picked = v),
          ),
          actions: [
            TextButton(
                onPressed: () => Navigator.pop(ctx),
                child: const Text('Cancel')),
            FilledButton(
                onPressed:
                    picked == null ? null : () => Navigator.pop(ctx, picked),
                child: const Text('Claim')),
          ],
        ),
      ),
    );
  }

  Widget _placeholder(Map<String, dynamic> p, List<Map<String, dynamic>> players,
      bool canUnlink) {
    final id = p['id'];
    final active = p['status'] == 'active';
    final suggestions = ((p['suggestions'] as List?) ?? [])
        .whereType<Map<String, dynamic>>()
        .toList();
    return ExpansionTile(
      title: Text(p['display_name'].toString()),
      subtitle: Text(active
          ? 'Needs review · ${p['entry_count'] ?? 0} events'
          : 'Claimed · ${p['match_method'] ?? ''} '
              '${p['match_confidence'] ?? ''}'),
      trailing: active
          ? const Chip(label: Text('Placeholder'))
          : const Chip(label: Text('Claimed')),
      children: [
        for (final s in suggestions)
          ListTile(
            dense: true,
            title: Text(s['golfplus_handle'].toString()),
            subtitle: Text(
                '${s['method']} · ${((s['confidence'] as num) * 100).round()}%'),
            trailing: Wrap(children: [
              TextButton(
                onPressed: _busy
                    ? null
                    : () => _act(
                        () => widget.api.squabbitAction(
                            'POST', '$_base/placeholders/$id/claim',
                            {'discord_id': s['discord_id']}),
                        'Placeholder claimed.'),
                child: const Text('Approve'),
              ),
              TextButton(
                onPressed: _busy
                    ? null
                    : () => _act(
                        () => widget.api.squabbitAction(
                            'POST', '$_base/placeholders/$id/reject',
                            {'discord_id': s['discord_id']}),
                        'Suggestion rejected.'),
                child: const Text('Reject'),
              ),
            ]),
          ),
        Wrap(spacing: 8, children: [
          if (active) ...[
            TextButton(
              onPressed: () async {
                final picked = await _pickPlayer(players);
                if (picked != null) {
                  await _act(
                      () => widget.api.squabbitAction(
                          'POST', '$_base/placeholders/$id/claim',
                          {'discord_id': picked}),
                      'Placeholder claimed.');
                }
              },
              child: const Text('Claim player'),
            ),
            TextButton(
              onPressed: () async {
                final v = await _text('Map Golf+ username');
                if (v != null) {
                  await _act(
                      () => widget.api.squabbitAction(
                          'PATCH', '$_base/placeholders/$id',
                          {'mapped_golfplus_handle': v}),
                      'Golf+ username mapped.');
                }
              },
              child: const Text('Map Golf+'),
            ),
            TextButton(
              onPressed: () async {
                final v = await _text('Rename placeholder',
                    p['display_name'].toString());
                if (v != null) {
                  await _act(
                      () => widget.api.squabbitAction(
                          'PATCH', '$_base/placeholders/$id',
                          {'display_name': v}),
                      'Placeholder renamed.');
                }
              },
              child: const Text('Rename'),
            ),
            TextButton(
              onPressed: () async {
                final v = await _text('Add Squabbit name');
                if (v != null) {
                  await _act(
                      () => widget.api.squabbitAction(
                          'POST', '$_base/placeholders/$id/alias',
                          {'name': v}),
                      'Squabbit name added.');
                }
              },
              child: const Text('Add name'),
            ),
            TextButton(
              onPressed: () => _act(
                  () => widget.api.squabbitAction(
                      'PATCH', '$_base/placeholders/$id', {'inactive': true}),
                  'Placeholder removed.'),
              child: const Text('Remove'),
            ),
          ] else if (canUnlink)
            // Cayden and only Cayden (2026-12-13): the server sends
            // can_unlink_placeholders only for his Discord ID and the
            // undo endpoint 403s everyone else, other admins included.
            TextButton(
              onPressed: () => _act(
                  () => widget.api.squabbitAction(
                      'POST', '$_base/placeholders/$id/undo'),
                  'Placeholder unlinked.'),
              child: const Text('Unlink placeholder'),
            ),
        ]),
      ],
    );
  }

  Future<void> _editScore(Map<String, dynamic> score) async {
    final c = TextEditingController(text: '${score['to_par'] ?? ''}');
    var locked = score['locked'] == 1 || score['locked'] == true;
    final action = await showDialog<String>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setState) => AlertDialog(
          title: Text('R${score['round_number']} ${score['source_name']}'),
          content: Column(mainAxisSize: MainAxisSize.min, children: [
            TextField(
              controller: c,
              keyboardType: const TextInputType.numberWithOptions(signed: true),
              decoration: const InputDecoration(
                  labelText: 'To par (for example -3, 0, 4)'),
            ),
            SwitchListTile(
              title: const Text('Lock against Squabbit'),
              value: locked,
              onChanged: (v) => setState(() => locked = v),
            ),
          ]),
          actions: [
            TextButton(
                onPressed: () => Navigator.pop(ctx, 'clear'),
                child: const Text('Clear + lock')),
            TextButton(
                onPressed: () => Navigator.pop(ctx),
                child: const Text('Cancel')),
            FilledButton(
                onPressed: () => Navigator.pop(ctx, 'save'),
                child: const Text('Save')),
          ],
        ),
      ),
    );
    if (action == null) return;
    await _act(
        () => widget.api.squabbitAction(
            'PATCH', '$_base/imported-scores/${score['id']}',
            action == 'clear'
                ? {'clear': true}
                : {'to_par': int.tryParse(c.text.trim()), 'locked': locked}),
        'Imported score corrected.');
    c.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Squabbit & placeholders')),
      body: AsyncBody<Map<String, dynamic>>(
        future: _future,
        onRefresh: () async {
          final f = widget.api.getSquabbitAdmin(widget.tournamentId);
          _seeded = false;
          setState(() => _future = f);
          await f;
        },
        builder: (context, data) {
          final source = data['source'] as Map<String, dynamic>?;
          if (!_seeded) {
            _url.text = source?['url']?.toString() ?? '';
            _enabled = source == null ||
                source['enabled'] == 1 ||
                source['enabled'] == true;
            _seeded = true;
          }
          final placeholders = _list(data, 'placeholders');
          final players = _list(data, 'players');
          final scores = _list(data, 'imported_scores');
          final unmatched = ((source?['unmatched'] as List?) ?? []).join(', ');
          return ListView(padding: const EdgeInsets.all(16), children: [
            Text(widget.tournamentName,
                style: Theme.of(context).textTheme.titleLarge),
            const SizedBox(height: 16),
            TextField(
              controller: _url,
              decoration: const InputDecoration(
                  labelText: 'Squabbit spectator link',
                  border: OutlineInputBorder()),
            ),
            SwitchListTile(
              title: const Text('Poll every 15 minutes'),
              value: _enabled,
              onChanged: (v) => setState(() => _enabled = v),
            ),
            Wrap(spacing: 8, children: [
              FilledButton(
                onPressed: _busy
                    ? null
                    : () => _act(
                        () => widget.api.squabbitAction(
                            'PUT', '$_base/squabbit-source',
                            {'url': _url.text.trim(), 'enabled': _enabled}),
                        'Squabbit link saved.'),
                child: const Text('Save link'),
              ),
              OutlinedButton(
                onPressed: _busy || source == null
                    ? null
                    : () => _act(
                        () => widget.api
                            .squabbitAction('POST', '$_base/squabbit-refresh'),
                        'Squabbit refreshed.'),
                child: const Text('Refresh now'),
              ),
              TextButton(
                onPressed: _busy || source == null
                    ? null
                    : () => _act(
                        () => widget.api
                            .squabbitAction('DELETE', '$_base/squabbit-source'),
                        'Squabbit link removed.'),
                child: const Text('Remove link'),
              ),
            ]),
            if (source?['last_success_at'] != null)
              Text('Last success: ${source!['last_success_at']}'),
            if (source?['last_error'] != null)
              Text('Last error: ${source!['last_error']}',
                  style: const TextStyle(color: Colors.red)),
            if (unmatched.isNotEmpty) Text('Unmatched / review: $unmatched'),
            const Divider(height: 32),
            Row(children: [
              Expanded(
                  child: Text('Placeholders',
                      style: Theme.of(context).textTheme.titleMedium)),
              TextButton(
                onPressed: () async {
                  final v = await _text('Add placeholder');
                  if (v != null) {
                    await _act(
                        () => widget.api.squabbitAction(
                            'POST', '$_base/placeholders', {'name': v}),
                        'Placeholder added.');
                  }
                },
                child: const Text('Add'),
              ),
            ]),
            if (placeholders.isEmpty) const Text('No placeholders.'),
            for (final p in placeholders)
              _placeholder(p, players,
                  data['can_unlink_placeholders'] == true),
            const Divider(height: 32),
            Text('Imported Squabbit scores',
                style: Theme.of(context).textTheme.titleMedium),
            if (scores.isEmpty) const Text('No imported scores yet.'),
            for (final s in scores)
              ListTile(
                title: Text('R${s['round_number']} · ${s['source_name']}'),
                subtitle: Text(
                    '${s['kind']}${s['locked'] == 1 ? ' · locked' : ''}'
                    '${s['suppressed'] == 1 ? ' · app card wins' : ''}'
                    '${s['missing'] == 1 ? ' · missing on Squabbit' : ''}'),
                trailing: Text('${s['to_par'] ?? '–'}',
                    style: const TextStyle(fontWeight: FontWeight.bold)),
                onTap: () => _editScore(s),
              ),
          ]);
        },
      ),
    );
  }
}
