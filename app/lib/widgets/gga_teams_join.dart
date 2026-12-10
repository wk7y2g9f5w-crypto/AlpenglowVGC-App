import 'package:flutter/material.dart';

import '../models/gga_teams.dart';
import '../models/models.dart';
import '../services/api_client.dart';
import '../services/auth.dart';
import '../widgets/common.dart';

/// "Join Teams" section on the GGA Teams league area of the Home tab
/// (Cayden 2026-12-10): GGA Teams squads are admin-managed, so there is
/// no self-registration — unteamed players join a waitlist and an admin
/// places them on a team.
///
/// States:
/// - already a real member of a team in the current/next GGA Teams
///   tournament: shows their team name instead of the button;
/// - already waitlisted: "You're on the Join Teams waitlist" + Leave;
/// - otherwise: the "Join Teams" button. After a successful join, a
///   short confirmation shows.
/// - no GGA Teams tournament exists yet: just the button (the waitlist
///   is league-wide, not tied to one event).
///
/// Membership is read from the teams list of the current/next GGA Teams
/// tournament; waitlist state comes from GET /api/teams/waitlist when
/// the caller may see it (admin/crew) and from the 409
/// already_waitlisted answer to the join call otherwise.
class GgaTeamsJoinSection extends StatefulWidget {
  final AuthService auth;
  final SettingsService settings;

  const GgaTeamsJoinSection({
    super.key,
    required this.auth,
    required this.settings,
  });

  @override
  State<GgaTeamsJoinSection> createState() => _GgaTeamsJoinSectionState();
}

enum _JoinState { loading, member, waitlisted, join, joined }

class _GgaTeamsJoinSectionState extends State<GgaTeamsJoinSection> {
  _JoinState _state = _JoinState.loading;
  String? _teamName;
  bool _busy = false;

  ApiClient get _api => ApiClient(
      baseUrl: widget.settings.baseUrl, token: widget.auth.token ?? '');

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final me = await _api.getMe();
      // Current/next GGA Teams tournament: first active one, else the
      // first of the league. None yet -> fall back to the button.
      final tournaments =
          await _api.getTournaments(league: 'gga_teams');
      Tournament? target;
      for (final t in tournaments) {
        if (t.status != 'completed') {
          target = t;
          break;
        }
      }
      target ??= tournaments.isEmpty ? null : tournaments.first;
      if (target != null) {
        final raw = await _api.getTeams(target.id);
        final teams = raw.map(GgaTeam.fromJson).toList();
        final mine = teams
            .where((t) => t.hasRealMember(me.discordId))
            .toList();
        if (mine.isNotEmpty) {
          if (mounted) {
            setState(() {
              _state = _JoinState.member;
              _teamName = mine.first.name;
            });
          }
          return;
        }
      }
      // Not on a team: are we already waitlisted? The list is
      // admin/crew-only — a 403 just means "can't tell", and the join
      // call's 409 already_waitlisted covers the rest.
      try {
        final entries = await _api.getTeamsWaitlist();
        final mine = entries.any((e) =>
            e['discord_id']?.toString() == me.discordId);
        if (mine) {
          if (mounted) setState(() => _state = _JoinState.waitlisted);
          return;
        }
      } on ApiException catch (e) {
        if (e.statusCode != 403) rethrow;
      }
      if (mounted) setState(() => _state = _JoinState.join);
    } catch (_) {
      // Offline / server hiccup: still offer the button — the join
      // call itself reports the real error.
      if (mounted) setState(() => _state = _JoinState.join);
    }
  }

  Future<void> _join() async {
    setState(() => _busy = true);
    try {
      await _api.joinTeamsWaitlist();
      if (mounted) {
        setState(() => _state = _JoinState.joined);
      }
    } on ApiException catch (e) {
      if (!mounted) return;
      // Already placed / already waiting: show the matching state,
      // not a raw error.
      if (e.code == 'already_waitlisted') {
        setState(() => _state = _JoinState.waitlisted);
      } else if (e.code == 'already_on_team') {
        await _load();
      } else {
        showSnack(context, friendlyApiMessage(e), error: true);
      }
    } catch (e) {
      if (mounted) showSnack(context, 'Failed: $e', error: true);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _leave() async {
    setState(() => _busy = true);
    try {
      await _api.leaveTeamsWaitlist();
      if (mounted) {
        setState(() => _state = _JoinState.join);
        showSnack(context, 'Removed from the waitlist.');
      }
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } catch (e) {
      if (mounted) showSnack(context, 'Failed: $e', error: true);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    switch (_state) {
      case _JoinState.loading:
        return const Padding(
          padding: EdgeInsets.symmetric(vertical: 8),
          child: Center(
              child: SizedBox(
                  width: 20,
                  height: 20,
                  child: CircularProgressIndicator(strokeWidth: 2))),
        );
      case _JoinState.member:
        return Card(
          margin: const EdgeInsets.fromLTRB(12, 4, 12, 4),
          child: ListTile(
            leading: const Icon(Icons.groups, color: Colors.green),
            title: Text('Your team: ${_teamName ?? 'GGA Teams'}',
                style: const TextStyle(fontWeight: FontWeight.bold)),
            subtitle: const Text('Teams are set by an admin.'),
          ),
        );
      case _JoinState.waitlisted:
        return Card(
          margin: const EdgeInsets.fromLTRB(12, 4, 12, 4),
          child: ListTile(
            leading: const Icon(Icons.hourglass_top, color: Colors.green),
            title: const Text("You're on the Join Teams waitlist",
                style: TextStyle(fontWeight: FontWeight.bold)),
            subtitle:
                const Text('An admin will place you on a team.'),
            trailing: TextButton(
              onPressed: _busy ? null : _leave,
              child: const Text('Leave'),
            ),
          ),
        );
      case _JoinState.joined:
        return Card(
          margin: const EdgeInsets.fromLTRB(12, 4, 12, 4),
          child: const ListTile(
            leading: Icon(Icons.check_circle, color: Colors.green),
            title: Text("You're on the waitlist",
                style: TextStyle(fontWeight: FontWeight.bold)),
            subtitle: Text(
                "You're on the waitlist — an admin will place you on a team."),
          ),
        );
      case _JoinState.join:
        return Padding(
          padding: const EdgeInsets.fromLTRB(12, 4, 12, 4),
          child: SizedBox(
            width: double.infinity,
            child: FilledButton.icon(
              onPressed: _busy ? null : _join,
              icon: _busy
                  ? const SizedBox(
                      width: 16,
                      height: 16,
                      child: CircularProgressIndicator(
                          strokeWidth: 2, color: Colors.white))
                  : const Icon(Icons.group_add),
              label: const Text('Join Teams'),
            ),
          ),
        );
    }
  }
}
