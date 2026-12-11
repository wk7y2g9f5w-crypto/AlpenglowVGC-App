import 'package:flutter/material.dart';

import '../models/gga_teams.dart';
import '../services/api_client.dart';
import '../services/auth.dart';
import '../widgets/common.dart';
import '../widgets/player_name.dart';

/// Admin view of the GGA Teams Join Teams waitlist (Cayden 2026-12-10):
/// GET /api/teams/waitlist, one row per entry (display name + Golf+
/// handle + date joined) with a Remove button. Reached from Settings
/// (admin-only row, same gating as Crew management).
class TeamsWaitlistScreen extends StatefulWidget {
  final AuthService auth;
  final SettingsService settings;

  const TeamsWaitlistScreen({
    super.key,
    required this.auth,
    required this.settings,
  });

  @override
  State<TeamsWaitlistScreen> createState() => _TeamsWaitlistScreenState();
}

class _TeamsWaitlistScreenState extends State<TeamsWaitlistScreen> {
  late Future<List<WaitlistEntry>> _future;

  ApiClient get _api => ApiClient(
      baseUrl: widget.settings.baseUrl, token: widget.auth.token ?? '');

  @override
  void initState() {
    super.initState();
    _future = _load();
  }

  Future<List<WaitlistEntry>> _load() async {
    final raw = await _api.getTeamsWaitlist();
    return raw.map(WaitlistEntry.fromJson).toList();
  }

  Future<void> _refresh() async {
    final f = _load();
    setState(() => _future = f);
    await f;
  }

  /// Short date for a waitlist row: "Dec 10" from an ISO timestamp.
  String _shortDate(String? iso) {
    if (iso == null || iso.isEmpty) return '';
    final d = DateTime.tryParse(iso);
    if (d == null) return iso;
    const months = [
      'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
      'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'
    ];
    return '${months[d.month - 1]} ${d.day}';
  }

  Future<void> _remove(WaitlistEntry entry) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Remove from waitlist?'),
        content: Text(
            'Remove ${entry.label} from the Join Teams waitlist?'),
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
      await _api.removeWaitlistEntry(entry.discordId);
      if (!mounted) return;
      showSnack(context, 'Removed from the waitlist.');
      await _refresh();
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } catch (e) {
      if (mounted) showSnack(context, 'Failed: $e', error: true);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Teams waitlist')),
      body: AsyncBody<List<WaitlistEntry>>(
        future: _future,
        onRefresh: _refresh,
        builder: (context, entries) {
          if (entries.isEmpty) {
            return ListView(
              physics: const AlwaysScrollableScrollPhysics(),
              children: const [
                SizedBox(height: 120),
                Center(
                  child: Text(
                    'Nobody is waiting to join a team.',
                    style: TextStyle(color: Colors.grey),
                  ),
                ),
              ],
            );
          }
          return ListView.builder(
            itemCount: entries.length,
            itemBuilder: (context, i) {
              final e = entries[i];
              final date = _shortDate(e.createdAt);
              return ListTile(
                title: PlayerName(
                  api: _api,
                  discordId: e.discordId,
                  displayName: e.label,
                  style: const TextStyle(fontWeight: FontWeight.bold),
                ),
                subtitle: Text([
                  if (e.displayName.isNotEmpty &&
                      e.displayName != e.label)
                    e.displayName,
                  if (date.isNotEmpty) 'Joined $date',
                ].join(' · ')),
                trailing: IconButton(
                  tooltip: 'Remove from waitlist',
                  icon: const Icon(Icons.remove_circle_outline,
                      color: Colors.red),
                  onPressed: () => _remove(e),
                ),
              );
            },
          );
        },
      ),
    );
  }
}
