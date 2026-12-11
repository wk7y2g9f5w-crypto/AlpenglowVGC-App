import 'package:flutter/material.dart';

import '../models/models.dart';
import '../services/api_client.dart';
import '../services/auth.dart';
import '../widgets/common.dart';
import '../widgets/course_art.dart';
import '../widgets/gga_teams_join.dart';
import 'tournament_detail_screen.dart';
import 'create_tournament_screen.dart';
import 'season_standings_screen.dart';
import 'new_season_screen.dart';

/// Home tab: list of tournaments with pull-to-refresh.
class TournamentsScreen extends StatefulWidget {
  final AuthService auth;
  final SettingsService settings;

  const TournamentsScreen(
      {super.key, required this.auth, required this.settings});

  @override
  State<TournamentsScreen> createState() => _TournamentsScreenState();
}

class _TournamentsScreenState extends State<TournamentsScreen> {
  late Future<List<Tournament>> _future;
  bool _isCrew = false;
  bool _isAdmin = false;

  /// League switcher (Cayden 2026-12-01): ProTour / GGAccessible /
  /// GGA Teams. Each league has its own tournaments and seasons.
  String _league = 'protour';

  ApiClient get _api => ApiClient(
      baseUrl: widget.settings.baseUrl, token: widget.auth.token ?? '');

  @override
  void initState() {
    super.initState();
    _future = _load();
    _loadCrewFlag();
  }

  Future<List<Tournament>> _load() => _api.getTournaments(league: _league);

  /// Newest completed tournament first: end date, then start date, then id.
  static int _newestFirst(Tournament a, Tournament b) {
    final ka = a.endDate ?? a.startDate ?? '';
    final kb = b.endDate ?? b.startDate ?? '';
    if (ka != kb) return kb.compareTo(ka);
    return (int.tryParse(b.id) ?? 0).compareTo(int.tryParse(a.id) ?? 0);
  }

  Future<void> _loadCrewFlag() async {
    try {
      final me = await _api.getMe();
      if (mounted) {
        setState(() {
          _isCrew = me.isCrew;
          _isAdmin = me.isAdmin;
        });
      }
    } catch (_) {
      // Not crew (or offline) — the create button just stays hidden.
    }
  }

  Future<void> _refresh() async {
    final f = _load();
    setState(() => _future = f);
    await f;
  }

  void _pickLeague(String league) {
    if (league == _league) return;
    setState(() => _league = league);
    _refresh();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Home'),
        actions: [
          IconButton(
            tooltip: 'Season standings',
            icon: const Icon(Icons.emoji_events),
            onPressed: () {
              Navigator.of(context).push(
                MaterialPageRoute(
                  builder: (_) => SeasonStandingsScreen(
                    auth: widget.auth,
                    settings: widget.settings,
                    league: _league,
                  ),
                ),
              );
            },
          ),
          if (_isAdmin)
            IconButton(
              tooltip: 'New season',
              icon: const Icon(Icons.calendar_month),
              onPressed: () {
                Navigator.of(context).push(
                  MaterialPageRoute(
                    builder: (_) => NewSeasonScreen(
                      auth: widget.auth,
                      settings: widget.settings,
                      initialLeague: _league,
                    ),
                  ),
                );
              },
            ),
        ],
      ),
      floatingActionButton: _isCrew
          ? FloatingActionButton.extended(
              onPressed: () async {
                final created = await Navigator.of(context).push(
                  MaterialPageRoute(
                    builder: (_) => CreateTournamentScreen(
                      auth: widget.auth,
                      settings: widget.settings,
                      initialLeague: _league,
                    ),
                  ),
                );
                if (created == true) _refresh();
              },
              icon: const Icon(Icons.add),
              label: const Text('New'),
            )
          : null,
      body: Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(12, 12, 12, 4),
            child: SegmentedButton<String>(
              segments: leagueCodes
                  .map((code) => ButtonSegment<String>(
                        value: code,
                        label: Text(leagueLabels[code]!),
                      ))
                  .toList(),
              selected: {_league},
              onSelectionChanged: (s) => _pickLeague(s.first),
            ),
          ),
          // GGA Teams squads are admin-managed: unteamed players join
          // a waitlist here instead of registering for an event.
          if (_league == 'gga_teams')
            GgaTeamsJoinSection(
              auth: widget.auth,
              settings: widget.settings,
            ),
          Expanded(
            child: AsyncBody<List<Tournament>>(
        future: _future,
        onRefresh: _refresh,
        builder: (context, tournaments) {
          if (tournaments.isEmpty) {
            return ListView(
              physics: const AlwaysScrollableScrollPhysics(),
              children: const [
                SizedBox(height: 120),
                Center(child: Text('No tournaments yet.')),
              ],
            );
          }
          Widget card(Tournament t) {
            final art = courseArtAsset(t.course);
            return Card(
                margin:
                    const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                clipBehavior: Clip.antiAlias,
                child: InkWell(
                  onTap: () async {
                    await Navigator.of(context).push(MaterialPageRoute(
                      builder: (_) => TournamentDetailScreen(
                        auth: widget.auth,
                        settings: widget.settings,
                        tournament: t,
                      ),
                    ));
                    _refresh();
                  },
                  child: Container(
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
                              colors: [
                                Color(0xFF1B5E20),
                                Color(0xFF0D3311)
                              ],
                            )
                          : null,
                    ),
                    child: Container(
                      decoration: const BoxDecoration(
                        gradient: LinearGradient(
                          begin: Alignment.topCenter,
                          end: Alignment.bottomCenter,
                          colors: [
                            Color.fromRGBO(0, 0, 0, 0.25),
                            Color.fromRGBO(0, 0, 0, 0.72),
                          ],
                        ),
                      ),
                      padding: const EdgeInsets.all(16),
                      child: Row(
                        children: [
                          Expanded(
                            child: Column(
                              crossAxisAlignment:
                                  CrossAxisAlignment.start,
                              children: [
                                Text(t.name,
                                    style: const TextStyle(
                                        fontWeight: FontWeight.bold,
                                        fontSize: 17,
                                        color: Colors.white)),
                                const SizedBox(height: 4),
                                Text.rich(
                                  TextSpan(
                                    style: const TextStyle(
                                        color: Colors.white70,
                                        fontSize: 13),
                                    children: [
                                      TextSpan(
                                          text:
                                              '${t.course ?? 'Course TBD'} · '),
                                      TextSpan(
                                        text: formatDateRange(
                                            t.startDate, t.endDate),
                                        style: courseArtDateStyle(13),
                                      ),
                                    ],
                                  ),
                                ),
                                const SizedBox(height: 8),
                                Row(
                                  children: [
                                    StatusChip(status: t.status),
                                    if (t.registered) ...[
                                      const SizedBox(width: 8),
                                      const Chip(
                                        label: Text('REGISTERED',
                                            style: TextStyle(
                                                fontSize: 11,
                                                fontWeight:
                                                    FontWeight.bold,
                                                color: Colors.white)),
                                        backgroundColor:
                                            Colors.transparent,
                                        side: BorderSide(
                                            color: Colors.green),
                                        visualDensity:
                                            VisualDensity.compact,
                                        padding: EdgeInsets.zero,
                                        avatar: Icon(Icons.check,
                                            size: 14,
                                            color: Colors.green),
                                      ),
                                    ],
                                  ],
                                ),
                              ],
                            ),
                          ),
                          const Icon(Icons.chevron_right,
                              color: Colors.white70),
                        ],
                      ),
                    ),
                  ),
                ),
              );
          }

          final active =
              tournaments.where((t) => t.status != 'completed').toList();
          final completed =
              tournaments.where((t) => t.status == 'completed').toList()
                ..sort(_newestFirst);
          final items = <Widget>[
            const ProDifficultyDisclaimer(),
            ...active.map(card),
          ];
          if (completed.isNotEmpty) {
            items.add(
              Padding(
                padding: const EdgeInsets.fromLTRB(12, 16, 12, 4),
                child: ExpansionTile(
                  leading: const Icon(Icons.emoji_events_outlined),
                  title: Text(
                    'Completed Tournaments (${completed.length})',
                    style: const TextStyle(fontWeight: FontWeight.bold),
                  ),
                  children: completed.map(card).toList(),
                ),
              ),
            );
            items.add(const SizedBox(height: 12));
          }
          return ListView(
            physics: const AlwaysScrollableScrollPhysics(),
            children: items,
          );
        },
            ),
          ),
        ],
      ),
    );
  }
}
