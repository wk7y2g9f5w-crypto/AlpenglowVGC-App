import 'package:flutter/material.dart';

import '../models/models.dart';
import '../screens/admin_scorecard_edit_screen.dart';
import '../services/api_client.dart';
import 'common.dart';
import 'player_name.dart';
import 'score_badge.dart';

/// Tournament leaderboard round columns + tappable read-only
/// scorecards (Cayden, 2026-12-14: "Build it that way").
///
/// Every board shows R1/R2/R3… + TOT, official to-par, an unplayed
/// round dashed. Tapping a round score lazily fetches that round's
/// card (holes never ride the leaderboard poll) and opens it
/// read-only — a tap here never routes into score entry. Since
/// 2026-12-30 an admin's sheet additionally offers an editor on the
/// app cards behind the scores (the server gates it; a finished
/// tournament confirms first). GGAccessible's
/// Dec 13 comparison survives as the small "Our net" under TOT,
/// because two fixed score columns plus round columns do not fit a
/// phone. Five rounds (the most a tournament can hold) scroll
/// sideways as one table instead of crushing the names.

String formatLeaderboardToPar(int? toPar) {
  if (toPar == null) return '–';
  if (toPar == 0) return 'E';
  return toPar > 0 ? '+$toPar' : '$toPar';
}

/// The dates, kept on the Leaderboard tab itself (Cayden, 2026-12-15:
/// he opened the past Cliffs board "to eyeball the scores and dates",
/// but the course header that carries the dates collapses away on
/// this tab). Tournament range first, then each round's window when
/// there is more than one round. Plain wrapping text, so a 360px
/// phone just takes a second line instead of overflowing.
class TournamentDatesLine extends StatelessWidget {
  final Tournament tournament;

  const TournamentDatesLine({super.key, required this.tournament});

  @override
  Widget build(BuildContext context) {
    final rounds = tournament.rounds
        .where((r) => r.datesSummary.isNotEmpty)
        .toList();
    final text = [
      formatDateRange(tournament.startDate, tournament.endDate),
      if (rounds.length > 1)
        for (final r in rounds) 'R${r.roundNumber} ${r.datesSummary}',
    ].join(' · ');
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 4, 16, 6),
      child: Text(
        text,
        style: TextStyle(fontSize: 12.5, color: Colors.grey.shade700),
      ),
    );
  }
}

int? _asInt(dynamic v) => (v as num?)?.toInt();

class TournamentLeaderboardTable extends StatelessWidget {
  final ApiClient api;
  final LeaderboardData data;

  /// A counted round score was tapped. Only ever called for a cell
  /// the board shows a score in, on a row with a card selector.
  final void Function(LeaderboardEntry entry, int roundNumber) onRoundTap;

  const TournamentLeaderboardTable({
    super.key,
    required this.api,
    required this.data,
    required this.onRoundTap,
  });

  // A 360px phone, 3 rounds: 24 of padding, the 30 rank circle and
  // its gap, 3 x 35 of rounds and 54 of TOT leave the name about
  // 139 — avatar head plus an ellipsised handle. Two rounds leave
  // it roomy; four just fit; five scroll (see build).
  static const double _pad = 12;
  static const double _posCol = 30;
  static const double _roundCol = 35;
  static const double _totCol = 54;
  static const double _minName = 100;

  bool get _alpenglow => data.isAlpenglowHandicap;
  bool get _comparison => data.comparison && !_alpenglow;

  @override
  Widget build(BuildContext context) {
    if (data.format == 'match') {
      // Match play has no round scores to column or tap.
      return Column(
        children: [
          for (var i = 0; i < data.entries.length; i++)
            _matchRow(data.entries[i], i),
        ],
      );
    }
    final rounds = data.roundColumns;
    final needed =
        _pad * 2 + _posCol + 8 + _minName + rounds * _roundCol + _totCol;
    final table = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _note(),
        _header(rounds),
        const Divider(height: 1),
        for (var i = 0; i < data.entries.length; i++) ...[
          _row(context, data.entries[i], i, rounds),
          const Divider(height: 1, indent: _pad, endIndent: _pad),
        ],
        if (data.dnf.isNotEmpty) ...[
          const Padding(
            padding: EdgeInsets.fromLTRB(_pad, 20, _pad, 4),
            child: Text(
              'Did not finish',
              style: TextStyle(fontWeight: FontWeight.bold, fontSize: 14),
            ),
          ),
          for (final e in data.dnf) ...[
            _row(context, e, -1, rounds, dnf: true),
            const Divider(height: 1, indent: _pad, endIndent: _pad),
          ],
        ],
      ],
    );
    return LayoutBuilder(
      builder: (context, constraints) {
        if (!constraints.hasBoundedWidth || constraints.maxWidth >= needed) {
          return table;
        }
        // Too many rounds for the phone: the whole table scrolls
        // sideways at a readable width, columns still lined up,
        // rather than every name crushing to a few letters.
        return SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          child: SizedBox(width: needed, child: table),
        );
      },
    );
  }

  Widget _note() {
    const style = TextStyle(color: Colors.grey, fontSize: 12);
    final text = _alpenglow
        ? 'Alpenglow handicaps — net is official. Gross is the small '
              'number under TOT. Tap a round score for the card.'
        : _comparison
        ? 'Squabbit is official. Our net, for comparison only and '
              'app cards only, is the small number under TOT. '
              'Tap a round score for the card.'
        : 'Tap a round score for the card.';
    return Padding(
      padding: const EdgeInsets.fromLTRB(_pad, 12, _pad, 6),
      child: Text(text, style: style),
    );
  }

  Widget _header(int rounds) {
    const style = TextStyle(
      color: Colors.grey,
      fontSize: 11,
      fontWeight: FontWeight.bold,
    );
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: _pad, vertical: 4),
      child: Row(
        children: [
          const SizedBox(width: _posCol),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              data.format == 'stroke' ? 'Player' : 'Team',
              style: style,
            ),
          ),
          for (var n = 1; n <= rounds; n++)
            SizedBox(
              width: _roundCol,
              child: Text('R$n', textAlign: TextAlign.center, style: style),
            ),
          const SizedBox(
            width: _totCol,
            child: Text('TOT', textAlign: TextAlign.center, style: style),
          ),
        ],
      ),
    );
  }

  Widget _matchRow(LeaderboardEntry e, int i) {
    return ListTile(
      leading: _rankCircle('${i + 1}', leader: i == 0),
      title: PlayerName(
        api: api,
        discordId: e.discordId ?? '',
        displayName: e.name,
        style: const TextStyle(fontWeight: FontWeight.w600),
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        headSize: 28,
      ),
      trailing: Text(
        '${_asInt(e['wins']) ?? 0}W ${_asInt(e['losses']) ?? 0}L '
        '${_asInt(e['ties']) ?? 0}T',
        style: const TextStyle(fontWeight: FontWeight.bold),
      ),
    );
  }

  Widget _rankCircle(String text, {bool leader = false, bool dnf = false}) {
    return SizedBox(
      width: _posCol,
      child: CircleAvatar(
        radius: 15,
        backgroundColor: dnf
            ? Colors.red.shade50
            : leader
            ? Colors.amber.shade700
            : Colors.grey.shade300,
        child: Text(
          text,
          maxLines: 1,
          style: TextStyle(
            fontSize: dnf ? 8 : 12,
            color: dnf
                ? Colors.red
                : leader
                ? Colors.white
                : Colors.black87,
            fontWeight: FontWeight.bold,
          ),
        ),
      ),
    );
  }

  /// The members under a team row: every real member with their
  /// avatar head, a member with no id (a placeholder) as plain text.
  Widget _teamMemberNames(LeaderboardEntry e) {
    final members = ((e.raw['members'] as List?) ?? [])
        .whereType<Map<String, dynamic>>()
        .toList();
    if (members.isEmpty) {
      return Text(
        e.teamMembers.join('  &  '),
        style: const TextStyle(fontSize: 12, color: Colors.green),
      );
    }
    return Wrap(
      spacing: 10,
      runSpacing: 2,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        for (final m in members)
          PlayerName(
            api: api,
            discordId: (m['discord_id'] ?? '').toString(),
            displayName: golferDisplayName(
              (m['display_name'] ?? '?').toString(),
              m['golfplus_handle']?.toString(),
            ),
            style: const TextStyle(fontSize: 12, color: Colors.green),
            headSize: 24,
          ),
      ],
    );
  }

  Widget _row(
    BuildContext context,
    LeaderboardEntry e,
    int i,
    int rounds, {
    bool dnf = false,
  }) {
    final cells = {
      for (final d in e.roundBreakdown)
        if (_asInt(d['round_number']) != null) _asInt(d['round_number'])!: d,
    };
    final detail = [
      if (dnf) 'Missed Round ${e['missed_round'] ?? '–'}',
      if (e.isPlaceholder) 'Placeholder',
      if (e.handicap != null) 'Hcp ${formatHandicap(e.handicap!)}',
    ].join(' · ');
    final awaiting =
        e.isPending || cells.values.any((d) => d['status'] == 'pending');
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: _pad, vertical: 6),
      child: Row(
        children: [
          _rankCircle(
            dnf ? 'DNF' : (e.rank ?? '${i + 1}'),
            leader: i == 0,
            dnf: dnf,
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                PlayerName(
                  api: api,
                  discordId: e.discordId ?? '',
                  displayName: e.name,
                  style: const TextStyle(
                    fontWeight: FontWeight.w600,
                    fontSize: 14,
                  ),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  headSize: 28,
                ),
                if (e.teamMembers.isNotEmpty) _teamMemberNames(e),
                if (detail.isNotEmpty)
                  Text(
                    detail,
                    style: const TextStyle(color: Colors.grey, fontSize: 12),
                  ),
                if (awaiting && !dnf)
                  const Text(
                    '⏳ awaiting verification',
                    style: TextStyle(
                      color: Colors.grey,
                      fontSize: 12,
                      fontStyle: FontStyle.italic,
                    ),
                  ),
              ],
            ),
          ),
          for (var n = 1; n <= rounds; n++) _roundCell(context, e, n, cells[n]),
          _totalCell(e),
        ],
      ),
    );
  }

  bool _hasSelector(LeaderboardEntry e) =>
      e.teamId != null || e.discordId != null || e.placeholderId != null;

  /// One round column: official to-par, a dash when unplayed (or
  /// kept back — a hidden Teams card counts nothing on the board),
  /// and one small line for live / pending / partial. A counted
  /// score is the tap target for its read-only card.
  Widget _roundCell(
    BuildContext context,
    LeaderboardEntry e,
    int n,
    Map<String, dynamic>? cell,
  ) {
    final total = _asInt(cell?['total']);
    final toPar = _asInt(cell?['to_par']);
    final status = cell?['status']?.toString();
    final thru = _asInt(cell?['thru']);
    final posted = _asInt(cell?['posted']);
    final roster = _asInt(cell?['roster_size']);
    final small = total == null
        ? ''
        : status == 'in_progress'
        ? 'thru ${thru ?? '–'}'
        : status == 'pending'
        ? '⏳'
        : cell?['partial'] == true && posted != null && roster != null
        ? '$posted/$roster'
        : '';
    final tappable = total != null && _hasSelector(e);
    final content = Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          FittedBox(
            fit: BoxFit.scaleDown,
            child: Text(
              total == null
                  ? '–'
                  : toPar == null
                  ? '$total'
                  : formatLeaderboardToPar(toPar),
              maxLines: 1,
              style: TextStyle(
                fontSize: 15,
                fontWeight: tappable ? FontWeight.w700 : FontWeight.w400,
                color: total == null
                    ? Colors.grey
                    : tappable
                    ? Theme.of(context).colorScheme.primary
                    : null,
              ),
            ),
          ),
          SizedBox(
            height: 12,
            child: FittedBox(
              fit: BoxFit.scaleDown,
              child: Text(
                small,
                maxLines: 1,
                style: const TextStyle(color: Colors.grey, fontSize: 9),
              ),
            ),
          ),
        ],
      ),
    );
    return SizedBox(
      width: _roundCol,
      child: tappable
          ? InkWell(
              key: ValueKey(
                'round-cell-${e.teamId ?? e.discordId ?? e.placeholderId}-$n',
              ),
              borderRadius: BorderRadius.circular(8),
              onTap: () => onRoundTap(e, n),
              child: content,
            )
          : content,
    );
  }

  /// TOT: official to-par big, then the one small number that mode
  /// needs — total strokes, gross under a handicap net, or our
  /// comparison net (with how many app rounds it covers) under the
  /// official Squabbit score.
  Widget _totalCell(LeaderboardEntry e) {
    // A row with no counted round (an empty live card in the pending
    // list, a DNF who never posted) has no total to show — the raw
    // card total against par would read as a huge under-par score.
    final counted = e.roundBreakdown.any((d) => _asInt(d['total']) != null);
    final small = <String>[];
    if (!counted) {
      small.add('');
    } else if (_alpenglow) {
      small.add(e.grossTotal == null ? '' : 'Gross ${e.grossTotal}');
    } else if (_comparison) {
      final ours = e.comparisonNetToPar;
      final rounds = e.comparisonRounds;
      small.add('Our ${formatLeaderboardToPar(ours)}');
      small.add(
        ours == null || rounds == null
            ? ''
            : '$rounds ${rounds == 1 ? 'round' : 'rounds'}',
      );
    } else {
      small.add(e.total ?? '');
    }
    return SizedBox(
      width: _totCol,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          FittedBox(
            fit: BoxFit.scaleDown,
            child: Text(
              counted
                  ? formatLeaderboardToPar(int.tryParse(e.toPar ?? ''))
                  : '–',
              maxLines: 1,
              style: const TextStyle(fontSize: 16, fontWeight: FontWeight.bold),
            ),
          ),
          for (final line in small)
            SizedBox(
              height: 12,
              child: FittedBox(
                fit: BoxFit.scaleDown,
                child: Text(
                  line,
                  maxLines: 1,
                  style: const TextStyle(color: Colors.grey, fontSize: 10),
                ),
              ),
            ),
        ],
      ),
    );
  }
}

/// Fetch and open the card behind a tapped round score. Read-only
/// for everyone; admins additionally get the card editor (Cayden,
/// 2026-12-30) — the server drives that through the payload's
/// can_edit flag, never a client-side guess.
Future<void> showLeaderboardScorecard(
  BuildContext context, {
  required ApiClient api,
  required String tournamentId,
  required LeaderboardEntry entry,
  required int roundNumber,
}) {
  return showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    showDragHandle: true,
    builder: (context) => _LeaderboardCardSheet(
      api: api,
      tournamentId: tournamentId,
      roundNumber: roundNumber,
      discordId: entry.teamId == null ? entry.discordId : null,
      placeholderId: entry.teamId == null && entry.discordId == null
          ? entry.placeholderId
          : null,
      teamId: entry.teamId,
    ),
  );
}

/// The sheet's loader: fetches the card lazily on open, redraws it
/// after an admin edit saves, and runs the edit flow — a finished
/// tournament asks for confirmation before the editor opens.
class _LeaderboardCardSheet extends StatefulWidget {
  final ApiClient api;
  final String tournamentId;
  final int roundNumber;
  final String? discordId;
  final int? placeholderId;
  final int? teamId;

  const _LeaderboardCardSheet({
    required this.api,
    required this.tournamentId,
    required this.roundNumber,
    this.discordId,
    this.placeholderId,
    this.teamId,
  });

  @override
  State<_LeaderboardCardSheet> createState() =>
      _LeaderboardCardSheetState();
}

class _LeaderboardCardSheetState extends State<_LeaderboardCardSheet> {
  Map<String, dynamic>? _data;
  Object? _error;
  bool _loading = true;
  int _seq = 0;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final seq = ++_seq;
    try {
      final data = await widget.api.getLeaderboardCard(
        widget.tournamentId,
        widget.roundNumber,
        discordId: widget.discordId,
        placeholderId: widget.placeholderId,
        teamId: widget.teamId,
      );
      if (!mounted || seq != _seq) return;
      setState(() {
        _data = data;
        _error = null;
        _loading = false;
      });
    } catch (e) {
      if (!mounted || seq != _seq) return;
      setState(() {
        _error = e;
        _loading = false;
      });
    }
  }

  Future<void> _editCard(int index, Map<String, dynamic> cardMap) async {
    final data = _data;
    if (data == null) return;
    if (data['tournament_finished'] == true) {
      final go = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('This tournament is finished'),
          content: const Text(
            'Editing changes its recorded results. Season points '
            'and purse stay as awarded.',
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(ctx).pop(false),
              child: const Text('Cancel'),
            ),
            FilledButton(
              onPressed: () => Navigator.of(ctx).pop(true),
              child: const Text('Edit scores'),
            ),
          ],
        ),
      );
      if (go != true || !mounted) return;
    }
    final name = golferDisplayName(
      (cardMap['display_name'] ?? '?').toString(),
      cardMap['golfplus_handle']?.toString(),
    );
    final saved = await Navigator.of(context).push<bool>(
      MaterialPageRoute(
        builder: (_) => AdminScorecardEditScreen(
          api: widget.api,
          tournamentId: widget.tournamentId,
          roundNumber: widget.roundNumber,
          discordId: widget.discordId,
          placeholderId: widget.placeholderId,
          teamId: widget.teamId,
          cardIndex: index,
          pars: ((data['pars'] as List?) ?? [])
              .map((p) => _asInt(p))
              .toList(),
          initialScores: ((cardMap['scores'] as List?) ?? [])
              .map((s) => _asInt(s))
              .toList(),
          cardStatus: cardMap['status']?.toString(),
          title: '$name · Round ${widget.roundNumber}',
        ),
      ),
    );
    if (saved == true && mounted) {
      setState(() => _loading = true);
      await _load();
    }
  }

  @override
  Widget build(BuildContext context) {
    return SafeArea(
      child: ConstrainedBox(
        constraints: BoxConstraints(
          maxHeight: MediaQuery.sizeOf(context).height * 0.88,
        ),
        child: _body(),
      ),
    );
  }

  Widget _body() {
    if (_loading) {
      return const Padding(
        padding: EdgeInsets.all(40),
        child: Center(child: CircularProgressIndicator()),
      );
    }
    final data = _data;
    if (_error != null || data == null || data.isEmpty) {
      final gone =
          _error is ApiException &&
          (_error as ApiException).statusCode == 404;
      return Padding(
        padding: const EdgeInsets.fromLTRB(20, 8, 20, 32),
        child: Text(
          gone
              ? 'That score is no longer posted.'
              : 'Could not load that card. Try again in a moment.',
        ),
      );
    }
    return SingleChildScrollView(
      child: LeaderboardScorecardSheet(card: data, onEditCard: _editCard),
    );
  }
}

/// The read-only scorecard sheet itself: course and setup, the
/// official score the tap came from, then the card or cards —
/// hole by hole with pars, out/in/total, and status. Teams singles
/// show every player together, a missing one dashed; a Squabbit
/// score says plainly that there is no hole-by-hole card.
class LeaderboardScorecardSheet extends StatelessWidget {
  final Map<String, dynamic> card;

  /// Admin edit hook (Cayden, 2026-12-30): when set — and the
  /// payload's can_edit flag says the viewer is an admin — each app
  /// card offers Edit scores. Null keeps the sheet purely read-only.
  final Future<void> Function(int index, Map<String, dynamic> card)?
      onEditCard;

  const LeaderboardScorecardSheet({
    super.key,
    required this.card,
    this.onEditCard,
  });

  static const _formatLabels = {
    'scramble': 'Scramble',
    'strokeplay': 'Singles',
    'best_ball': 'Best ball',
    'alt_shot': 'Alternate shot',
  };

  String _nameOf(Map<String, dynamic> m) => golferDisplayName(
    (m['display_name'] ?? '?').toString(),
    m['golfplus_handle']?.toString(),
  );

  String _statusLabel(Map<String, dynamic> c) => switch (c['status']) {
    'in_progress' => 'Live thru ${_asInt(c['thru']) ?? '–'}',
    'awaiting_witness' => 'Awaiting witness',
    'pending' => 'Awaiting verification',
    'verified' => 'Verified',
    'squabbit' => 'Squabbit',
    _ => '',
  };

  /// 68.40 reads 68.4, 72.0 reads 72.
  String _trimNum(num v) {
    var s = v.toDouble().toStringAsFixed(2);
    while (s.contains('.') && s.endsWith('0')) {
      s = s.substring(0, s.length - 1);
    }
    return s.endsWith('.') ? s.substring(0, s.length - 1) : s;
  }

  @override
  Widget build(BuildContext context) {
    final subject = (card['subject'] as Map<String, dynamic>?) ?? const {};
    final official = (card['official'] as Map<String, dynamic>?) ?? const {};
    final setup = (card['setup'] as Map<String, dynamic>?) ?? const {};
    final cards = ((card['cards'] as List?) ?? [])
        .whereType<Map<String, dynamic>>()
        .toList();
    final pars = ((card['pars'] as List?) ?? []).map((p) => _asInt(p)).toList();
    final formatLabel = _formatLabels[card['format']?.toString()];
    final subjectName = _nameOf(subject);
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 0, 16, 24),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          Text(
            '$subjectName · Round ${card['round_number'] ?? '–'}',
            style: const TextStyle(fontSize: 18, fontWeight: FontWeight.bold),
          ),
          if ((card['tournament_name']?.toString() ?? '').isNotEmpty)
            Text(
              card['tournament_name'].toString(),
              style: const TextStyle(color: Colors.grey, fontSize: 13),
            ),
          const SizedBox(height: 8),
          Text(
            '${card['course'] ?? ''}'
            '${formatLabel != null ? ' · $formatLabel' : ''}',
            style: const TextStyle(fontWeight: FontWeight.w600),
          ),
          if ((setup['label']?.toString() ?? '').isNotEmpty)
            Text(
              setup['label'].toString(),
              style: const TextStyle(color: Colors.grey, fontSize: 13),
            ),
          const SizedBox(height: 8),
          Text(
            _officialLine(official, cards),
            style: const TextStyle(fontSize: 15, fontWeight: FontWeight.bold),
          ),
          const SizedBox(height: 12),
          for (var i = 0; i < cards.length; i++) ...[
            if (i > 0) const Divider(height: 24),
            _oneCard(
              cards[i],
              pars,
              showName: cards.length > 1 || _nameOf(cards[i]) != subjectName,
              index: i,
            ),
          ],
        ],
      ),
    );
  }

  String _officialLine(
    Map<String, dynamic> official,
    List<Map<String, dynamic>> cards,
  ) {
    final toPar = formatLeaderboardToPar(_asInt(official['to_par']));
    final total = _asInt(official['total']);
    final posted = _asInt(official['posted']);
    final roster = _asInt(official['roster_size']);
    final tail = [
      if (total != null) '$total',
      if (official['partial'] == true && posted != null && roster != null)
        '$posted/$roster posted',
    ].join(' · ');
    final String head;
    if (official['status'] == 'in_progress') {
      head = 'Live $toPar thru ${_asInt(official['thru']) ?? '–'}';
    } else if (official['source'] == 'Squabbit' &&
        cards.any((c) => c['label'] != null)) {
      // GGAccessible: an app card beside the official net.
      head = 'Official Squabbit net $toPar';
    } else if (official['source'] == 'Squabbit') {
      head = 'Official Squabbit $toPar';
    } else if (official['gross_total'] != null) {
      head = 'Official net $toPar';
    } else {
      head = 'Official $toPar';
    }
    return tail.isEmpty ? head : '$head · $tail';
  }

  Widget _oneCard(
    Map<String, dynamic> c,
    List<int?> pars, {
    required bool showName,
    int index = 0,
  }) {
    final kind = c['kind']?.toString();
    final status = _statusLabel(c);
    final editable =
        kind == 'app' && card['can_edit'] == true && onEditCard != null;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [
        if (editable)
          Align(
            alignment: Alignment.centerLeft,
            child: TextButton.icon(
              onPressed: () => onEditCard!(index, c),
              icon: const Icon(Icons.edit, size: 16),
              label: const Text('Edit scores'),
              style: TextButton.styleFrom(
                padding: const EdgeInsets.symmetric(horizontal: 4),
                minimumSize: const Size(0, 32),
                tapTargetSize: MaterialTapTargetSize.shrinkWrap,
              ),
            ),
          ),
        if (showName || status.isNotEmpty || c['label'] != null)
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Text(
                  [
                    if (showName)
                      '${_nameOf(c)}'
                          '${c['is_placeholder'] == true ? ' · Placeholder' : ''}',
                    if (c['label'] != null) c['label'].toString(),
                    if (status.isNotEmpty) status,
                  ].join(' · '),
                  style: const TextStyle(fontWeight: FontWeight.w600),
                ),
              ),
              if (kind != 'missing')
                Text(
                  '${formatLeaderboardToPar(_asInt(c['to_par']))}'
                  '${c['total'] != null ? ' · ${c['total']}' : ''}',
                  style: const TextStyle(fontWeight: FontWeight.bold),
                ),
            ],
          ),
        const SizedBox(height: 8),
        if (kind == 'app') ...[
          _grid(c, pars),
          if (c['handicap'] is Map<String, dynamic>) ...[
            const SizedBox(height: 10),
            Text(
              _handicapLine(c['handicap'] as Map<String, dynamic>),
              style: const TextStyle(fontWeight: FontWeight.w600),
            ),
          ],
        ] else if (kind == 'squabbit')
          Text(
            (c['note'] ?? 'Squabbit score, no hole-by-hole card in the app')
                .toString(),
            style: const TextStyle(color: Colors.grey),
          )
        else
          const Text(
            '–  No score posted',
            style: TextStyle(color: Colors.grey),
          ),
      ],
    );
  }

  /// The one checkable handicap line: gross minus strokes is net.
  String _handicapLine(Map<String, dynamic> hcp) {
    final strokes = _asInt(hcp['strokes']);
    final adjusted = hcp['adjusted_par'] as num?;
    return 'Gross ${hcp['gross_total'] ?? '–'} − ${strokes ?? '–'} '
        'handicap strokes = Net ${hcp['net_total'] ?? '–'} '
        '(${formatLeaderboardToPar(_asInt(hcp['net_to_par']))})'
        '${adjusted != null ? ' · Adjusted par ${_trimNum(adjusted)}' : ''}';
  }

  /// Classic scorecard grid, after the round-history detail: OUT
  /// and IN rows of hole, score badge, and par, each with its total.
  Widget _grid(Map<String, dynamic> c, List<int?> pars) {
    final scores = ((c['scores'] as List?) ?? [])
        .map((s) => _asInt(s))
        .toList();
    if (scores.isEmpty) {
      return const Text(
        'No hole scores recorded.',
        style: TextStyle(color: Colors.grey),
      );
    }
    if (scores.length <= 9) {
      return _nine(
        scores,
        pars,
        0,
        scores.length,
        null,
        _asInt(c['out_total']) ?? _asInt(c['total']),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        _nine(scores, pars, 0, 9, 'OUT', _asInt(c['out_total'])),
        const SizedBox(height: 12),
        _nine(scores, pars, 9, scores.length, 'IN', _asInt(c['in_total'])),
      ],
    );
  }

  Widget _nine(
    List<int?> scores,
    List<int?> pars,
    int start,
    int end,
    String? tag,
    int? total,
  ) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (tag != null)
          SizedBox(
            width: 30,
            child: Padding(
              padding: const EdgeInsets.only(top: 2),
              child: Text(
                tag,
                style: const TextStyle(
                  fontSize: 10,
                  fontWeight: FontWeight.bold,
                  color: Colors.grey,
                ),
              ),
            ),
          ),
        for (var i = start; i < end; i++)
          Expanded(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  '${i + 1}',
                  style: const TextStyle(fontSize: 10, color: Colors.grey),
                ),
                const SizedBox(height: 2),
                SizedBox(
                  height: 28,
                  child: Center(
                    child: scores[i] != null
                        ? ScoreBadge(
                            score: scores[i]!,
                            par: i < pars.length ? pars[i] : null,
                            size: 22,
                          )
                        : const Text('–', style: TextStyle(color: Colors.grey)),
                  ),
                ),
                if (i < pars.length && pars[i] != null)
                  Text(
                    '${pars[i]}',
                    style: const TextStyle(fontSize: 10, color: Colors.grey),
                  ),
              ],
            ),
          ),
        SizedBox(
          width: 36,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                tag ?? 'TOT',
                style: const TextStyle(
                  fontSize: 10,
                  fontWeight: FontWeight.bold,
                  color: Colors.grey,
                ),
              ),
              const SizedBox(height: 2),
              SizedBox(
                height: 28,
                child: Center(
                  child: Text(
                    total?.toString() ?? '–',
                    style: const TextStyle(
                      fontSize: 15,
                      fontWeight: FontWeight.bold,
                    ),
                  ),
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }
}
