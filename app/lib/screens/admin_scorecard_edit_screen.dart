import 'package:flutter/material.dart';

import '../services/api_client.dart';
import '../widgets/common.dart';
import '../widgets/scorecard_grid.dart';

/// Admin correction editor for one app card behind a leaderboard
/// score (Cayden, 2026-12-30). Opened from the leaderboard card
/// sheet — directly for a live tournament, after a confirmation for
/// a finished one. Same entry grid as score entry: tap a hole, pick
/// the score, watch the running total. Saving writes the holes
/// through the leaderboard-card endpoint, which resolves the very
/// card the sheet showed; the card keeps its status, and the board
/// recomputes from the new holes. A posted (pending/verified) card
/// must stay complete — its holes can't be blanked; a live
/// in-progress card may stay partial.
class AdminScorecardEditScreen extends StatefulWidget {
  final ApiClient api;
  final String tournamentId;
  final int roundNumber;
  final String? discordId;
  final int? placeholderId;
  final int? teamId;
  final int cardIndex;
  final List<int?> pars;
  final List<int?> initialScores;
  final String? cardStatus;
  final String title;

  const AdminScorecardEditScreen({
    super.key,
    required this.api,
    required this.tournamentId,
    required this.roundNumber,
    this.discordId,
    this.placeholderId,
    this.teamId,
    required this.cardIndex,
    required this.pars,
    required this.initialScores,
    this.cardStatus,
    required this.title,
  });

  @override
  State<AdminScorecardEditScreen> createState() =>
      _AdminScorecardEditScreenState();
}

class _AdminScorecardEditScreenState
    extends State<AdminScorecardEditScreen> {
  late final List<int?> _scores = List.of(widget.initialScores);
  bool _saving = false;

  /// A posted card (the sheet's awaiting-witness is a pending card
  /// underneath) must keep every hole filled, like the server rules.
  bool get _mustComplete =>
      const {'pending', 'verified', 'awaiting_witness'}
          .contains(widget.cardStatus);

  bool get _complete => !_scores.any((s) => s == null);

  bool get _canSave => !_saving && (!_mustComplete || _complete);

  int get _enteredTotal =>
      _scores.whereType<int>().fold(0, (a, b) => a + b);

  int? get _toPar {
    var diff = 0;
    var any = false;
    for (var i = 0; i < _scores.length && i < widget.pars.length; i++) {
      final s = _scores[i];
      final p = widget.pars[i];
      if (s != null && p != null) {
        diff += s - p;
        any = true;
      }
    }
    if (!any) return null;
    return diff;
  }

  List<int>? get _gridPars {
    if (widget.pars.any((p) => p == null)) return null;
    return widget.pars.cast<int>();
  }

  Future<void> _save() async {
    setState(() => _saving = true);
    try {
      await widget.api.updateLeaderboardCard(
        widget.tournamentId,
        widget.roundNumber,
        discordId: widget.discordId,
        placeholderId: widget.placeholderId,
        teamId: widget.teamId,
        cardIndex: widget.cardIndex,
        scores: _scores,
        expectedScores: widget.initialScores,
      );
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _saving = false);
      showSnack(context, e.message, error: true);
    } catch (_) {
      if (!mounted) return;
      setState(() => _saving = false);
      showSnack(context, 'Could not save — try again in a moment.',
          error: true);
    }
  }

  @override
  Widget build(BuildContext context) {
    final toPar = _toPar;
    return Scaffold(
      appBar: AppBar(title: const Text('Edit scores')),
      body: SafeArea(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
              child: Text(
                widget.title,
                style: const TextStyle(
                    fontSize: 16, fontWeight: FontWeight.bold),
              ),
            ),
            Expanded(
              child: ScorecardGrid(
                cards: [
                  ScorecardGridCard(
                    title: widget.title,
                    scores: _scores,
                    submitted: _mustComplete,
                  ),
                ],
                pars: _gridPars,
                holeCount: _scores.length,
                allowClear: !_mustComplete,
                onScore: (card, hole, score) =>
                    setState(() => _scores[hole] = score),
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 16),
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      _scores.any((s) => s != null)
                          ? 'Total $_enteredTotal'
                              '${toPar != null ? ' · ${toPar == 0 ? 'E' : toPar > 0 ? '+$toPar' : '$toPar'}' : ''}'
                          : 'No scores yet',
                      style: const TextStyle(
                          fontSize: 15, fontWeight: FontWeight.w600),
                    ),
                  ),
                  FilledButton(
                    onPressed: _canSave ? _save : null,
                    child: _saving
                        ? const SizedBox(
                            width: 18,
                            height: 18,
                            child: CircularProgressIndicator(
                                strokeWidth: 2),
                          )
                        : const Text('Save'),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}
