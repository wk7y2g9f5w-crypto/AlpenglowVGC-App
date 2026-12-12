import 'package:flutter/material.dart';

import '../models/gga_teams.dart';
import '../services/api_client.dart';
import '../widgets/common.dart';

/// Admin Manage roster sheet for one GGA Teams team (Cayden 2026-12-11).
///
/// Every correction applies to the same team in the remaining linked
/// season; already-played tournaments keep their historical rosters. Placeholders are plain placeholders — no invitation and no
/// acceptance step; a matching Golf+ handle takes the slot automatically.
/// Submitted scorecards stay with the team.
class TeamsRosterAdminSheet extends StatefulWidget {
  final ApiClient api;
  final String tournamentId;
  final int teamId;
  final VoidCallback onChanged;

  const TeamsRosterAdminSheet({
    super.key,
    required this.api,
    required this.tournamentId,
    required this.teamId,
    required this.onChanged,
  });

  @override
  State<TeamsRosterAdminSheet> createState() =>
      _TeamsRosterAdminSheetState();
}

class _TeamsRosterAdminSheetState extends State<TeamsRosterAdminSheet> {
  late Future<Map<String, dynamic>> _future;
  final _nameCtrl = TextEditingController();
  String? _pickedPlayerId;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _future = widget.api.getGgaRosterAdmin(widget.tournamentId, widget.teamId);
  }

  @override
  void dispose() {
    _nameCtrl.dispose();
    super.dispose();
  }

  Future<void> _reload() async {
    final f =
        widget.api.getGgaRosterAdmin(widget.tournamentId, widget.teamId);
    setState(() => _future = f);
    await f;
  }

  Future<void> _change(Map<String, dynamic> body, String success) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      await widget.api
          .changeGgaRoster(widget.tournamentId, widget.teamId, body);
      _pickedPlayerId = null;
      _nameCtrl.clear();
      widget.onChanged();
      await _reload();
      if (mounted) showSnack(context, success);
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  String _playerLabel(Map<String, dynamic> p) {
    final handle = (p['golfplus_handle']?.toString() ?? '').trim();
    return handle.isNotEmpty
        ? handle
        : (p['display_name']?.toString() ?? p['discord_id'].toString());
  }

  Future<String?> _pickPlayer(
      List<Map<String, dynamic>> players, String title) async {
    String? picked;
    return showDialog<String>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDialogState) => AlertDialog(
          title: Text(title),
          content: DropdownButtonFormField<String>(
            initialValue: picked,
            isExpanded: true,
            decoration: const InputDecoration(
              labelText: 'App player',
              border: OutlineInputBorder(),
              isDense: true,
            ),
            items: players
                .map((p) => DropdownMenuItem(
                      value: p['discord_id'].toString(),
                      child: Text(_playerLabel(p),
                          overflow: TextOverflow.ellipsis),
                    ))
                .toList(),
            onChanged: (v) => setDialogState(() => picked = v),
          ),
          actions: [
            TextButton(
                onPressed: () => Navigator.of(ctx).pop(),
                child: const Text('Cancel')),
            FilledButton(
              onPressed:
                  picked == null ? null : () => Navigator.of(ctx).pop(picked),
              child: const Text('Save'),
            ),
          ],
        ),
      ),
    );
  }

  Future<String?> _textDialog(String title, String initial) async {
    final ctrl = TextEditingController(text: initial);
    final result = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(title),
        content: TextField(
          controller: ctrl,
          autofocus: true,
          decoration: const InputDecoration(
            labelText: 'Golf+ name',
            border: OutlineInputBorder(),
            isDense: true,
          ),
          onSubmitted: (v) => Navigator.of(ctx).pop(v.trim()),
        ),
        actions: [
          TextButton(
              onPressed: () => Navigator.of(ctx).pop(),
              child: const Text('Cancel')),
          FilledButton(
            onPressed: () => Navigator.of(ctx).pop(ctrl.text.trim()),
            child: const Text('Save'),
          ),
        ],
      ),
    );
    ctrl.dispose();
    return result == null || result.isEmpty ? null : result;
  }

  Future<bool> _confirm(String title, String body) async {
    return await showDialog<bool>(
          context: context,
          builder: (ctx) => AlertDialog(
            title: Text(title),
            content: Text(body),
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
        ) ==
        true;
  }

  @override
  Widget build(BuildContext context) {
    return SafeArea(
      child: Padding(
        padding: EdgeInsets.only(
          left: 16,
          right: 16,
          top: 16,
          bottom: MediaQuery.of(context).viewInsets.bottom + 16,
        ),
        child: FutureBuilder<Map<String, dynamic>>(
          future: _future,
          builder: (context, snap) {
            if (snap.connectionState == ConnectionState.waiting) {
              return const SizedBox(
                  height: 220,
                  child: Center(child: CircularProgressIndicator()));
            }
            if (snap.hasError || snap.data == null) {
              return SizedBox(
                height: 180,
                child: Center(
                  child: Column(mainAxisSize: MainAxisSize.min, children: [
                    const Text('Could not load roster management.'),
                    TextButton(onPressed: _reload, child: const Text('Retry')),
                  ]),
                ),
              );
            }
            final data = snap.data!;
            final team = GgaTeam.fromJson(
                (data['team'] as Map).cast<String, dynamic>());
            final scope =
                ((data['scope'] as Map?) ?? {}).cast<String, dynamic>();
            final teams = ((data['teams'] as List?) ?? [])
                .whereType<Map<String, dynamic>>()
                .map(GgaTeam.fromJson)
                .toList();
            final players = ((data['players'] as List?) ?? [])
                .whereType<Map<String, dynamic>>()
                .toList();
            final currentIds = team.realMembers
                .map((m) => m.discordId)
                .whereType<String>()
                .toSet();
            final options = players
                .where((p) => !currentIds.contains(p['discord_id'].toString()))
                .toList();
            if (!options
                .any((p) => p['discord_id'].toString() == _pickedPlayerId)) {
              _pickedPlayerId = null;
            }
            final count = (scope['tournament_count'] as num?)?.toInt() ?? 1;
            final missing =
                ((scope['missing_tournament_ids'] as List?) ?? []).length;
            final cards = (scope['submitted_cards'] as num?)?.toInt() ?? 0;
            final full = team.members.length >= 3;
            return SingleChildScrollView(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text('Manage roster · ${team.name}',
                      style: Theme.of(context).textTheme.titleLarge),
                  const SizedBox(height: 4),
                  Text(count == 0
                      ? 'No remaining tournaments — played rosters are locked.'
                      : scope['season_id'] == null
                          ? 'This remaining tournament only — no season is linked.'
                          : 'Changes apply to the remaining $count tournament(s) in '
                              '${scope['season_name'] ?? 'this season'}. '
                              'Already-played tournaments stay unchanged.'),
                  if (missing > 0)
                    Padding(
                      padding: const EdgeInsets.only(top: 6),
                      child: Text(
                        '${team.name} is missing from $missing event(s); '
                        'those events will be skipped.',
                        style: TextStyle(color: Colors.orange.shade800),
                      ),
                    ),
                  if (cards > 0)
                    Padding(
                      padding: const EdgeInsets.only(top: 6),
                      child: Text(
                        '$cards submitted scorecard(s) exist. Scores stay '
                        'with the team and will not be deleted.',
                        style: TextStyle(color: Colors.orange.shade800),
                      ),
                    ),
                  const SizedBox(height: 14),
                  for (final member in team.members)
                    ListTile(
                      contentPadding: EdgeInsets.zero,
                      title: Row(children: [
                        Flexible(child: Text(member.label)),
                        if (member.isPlaceholder) ...[
                          const SizedBox(width: 6),
                          const Chip(
                            label: Text('Placeholder',
                                style: TextStyle(fontSize: 11)),
                            visualDensity: VisualDensity.compact,
                            padding: EdgeInsets.zero,
                          ),
                        ],
                      ]),
                      trailing: PopupMenuButton<String>(
                        enabled: !_busy && count > 0,
                        onSelected: (action) =>
                            _memberAction(action, member, options, teams, team.id),
                        itemBuilder: (_) => member.isPlaceholder
                            ? const [
                                PopupMenuItem(
                                    value: 'replace',
                                    child: Text('Replace with app player')),
                                PopupMenuItem(
                                    value: 'rename',
                                    child: Text('Edit Golf+ name')),
                                PopupMenuItem(
                                    value: 'remove', child: Text('Remove')),
                              ]
                            : const [
                                PopupMenuItem(
                                    value: 'move',
                                    child: Text('Move to another team')),
                                PopupMenuItem(
                                    value: 'remove', child: Text('Remove')),
                              ],
                      ),
                    ),
                  if (count == 0)
                    const SizedBox.shrink()
                  else if (full)
                    const Padding(
                      padding: EdgeInsets.symmetric(vertical: 8),
                      child: Text('Roster is full (3). Replace, move, or '
                          'remove someone to make a change.'),
                    )
                  else ...[
                    const Divider(),
                    DropdownButtonFormField<String>(
                      initialValue: _pickedPlayerId,
                      isExpanded: true,
                      decoration: const InputDecoration(
                        labelText: 'Add any app player',
                        border: OutlineInputBorder(),
                        isDense: true,
                      ),
                      items: options
                          .map((p) => DropdownMenuItem(
                                value: p['discord_id'].toString(),
                                child: Text(_playerLabel(p),
                                    overflow: TextOverflow.ellipsis),
                              ))
                          .toList(),
                      onChanged: _busy
                          ? null
                          : (v) => setState(() => _pickedPlayerId = v),
                    ),
                    const SizedBox(height: 8),
                    FilledButton.icon(
                      onPressed: _busy || _pickedPlayerId == null
                          ? null
                          : () => _change({
                                'action': 'add_player',
                                'discord_id': _pickedPlayerId,
                              }, 'Player added to the remaining tournaments roster.'),
                      icon: const Icon(Icons.person_add),
                      label: const Text('Add player'),
                    ),
                    const SizedBox(height: 14),
                    TextField(
                      controller: _nameCtrl,
                      decoration: const InputDecoration(
                        labelText: 'Add by Golf+ name',
                        helperText:
                            'Already in the app? They are placed automatically.',
                        border: OutlineInputBorder(),
                        isDense: true,
                      ),
                    ),
                    const SizedBox(height: 8),
                    OutlinedButton.icon(
                      onPressed: _busy
                          ? null
                          : () {
                              final name = _nameCtrl.text.trim();
                              if (name.isEmpty) return;
                              _change({
                                'action': 'add_placeholder',
                                'placeholder_name': name,
                              }, 'Roster updated for the remaining tournaments.');
                            },
                      icon: const Icon(Icons.add),
                      label: const Text('Add by name'),
                    ),
                  ],
                ],
              ),
            );
          },
        ),
      ),
    );
  }

  Future<void> _memberAction(String action, GgaTeamMember member,
      List<Map<String, dynamic>> players, List<GgaTeam> teams,
      int currentTeamId) async {
    if (action == 'remove') {
      if (!await _confirm(
          'Remove from roster?',
          'Remove ${member.label} from this team for the remaining tournaments? '
              'Submitted scores stay with the team.')) {
        return;
      }
      await _change(
          member.isPlaceholder
              ? {
                  'action': 'remove_placeholder',
                  'placeholder_name': member.displayName,
                }
              : {'action': 'remove_player', 'discord_id': member.discordId},
          'Roster updated for the remaining tournaments.');
    } else if (action == 'replace') {
      final picked = await _pickPlayer(players, 'Replace placeholder');
      if (picked == null) return;
      await _change({
        'action': 'replace_placeholder',
        'placeholder_name': member.displayName,
        'discord_id': picked,
      }, 'Placeholder replaced for the remaining tournaments.');
    } else if (action == 'rename') {
      final name = await _textDialog('Edit Golf+ name', member.displayName);
      if (name == null) return;
      await _change({
        'action': 'rename_placeholder',
        'placeholder_name': member.displayName,
        'new_placeholder_name': name,
      }, 'Roster updated for the remaining tournaments.');
    } else if (action == 'move') {
      final destinations =
          teams.where((t) => t.id != currentTeamId).toList();
      int? picked;
      final destination = await showDialog<int>(
        context: context,
        builder: (ctx) => StatefulBuilder(
          builder: (ctx, setDialogState) => AlertDialog(
            title: const Text('Move to another team'),
            content: DropdownButtonFormField<int>(
              initialValue: picked,
              isExpanded: true,
              decoration: const InputDecoration(
                labelText: 'Team',
                border: OutlineInputBorder(),
                isDense: true,
              ),
              items: destinations
                  .map((t) =>
                      DropdownMenuItem(value: t.id, child: Text(t.name)))
                  .toList(),
              onChanged: (v) => setDialogState(() => picked = v),
            ),
            actions: [
              TextButton(
                  onPressed: () => Navigator.of(ctx).pop(),
                  child: const Text('Cancel')),
              FilledButton(
                onPressed: picked == null
                    ? null
                    : () => Navigator.of(ctx).pop(picked),
                child: const Text('Move'),
              ),
            ],
          ),
        ),
      );
      if (destination == null) return;
      await _change({
        'action': 'move_player',
        'discord_id': member.discordId,
        'destination_team_id': destination,
      }, 'Player moved for the remaining tournaments.');
    }
  }
}
