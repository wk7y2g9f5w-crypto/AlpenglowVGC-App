import 'package:alpenglow_vgc/models/models.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  final teams = Tournament(
    id: '1', name: 'Teams', format: 'mixed', league: 'gga_teams',
    status: 'registration_open', registered: true, numRounds: 2,
    rounds: [
      TournamentRound(roundNumber: 1, format: 'scramble'),
      TournamentRound(roundNumber: 2, format: 'strokeplay'),
    ],
  );
  test('GGA scramble is one team and singles has no max selector', () {
    expect(teams.isGgaScrambleRound(1), isTrue);
    expect(teams.teeTimeCapacityLabel(1, 1, 1), '1/1 team (3 players)');
    expect(teams.isGgaStrokeplayRound(2), isTrue);
    expect(teams.showTeeTimeMaxSelector(2, needsTeam: false), isFalse);
    expect(teams.teeTimeCapacityLabel(2, 3, 4), '3/4 players');
  });
  test('scramble teammates cover, R2 solo still needs witness', () {
    TeeTime sheet(int round, {int? teamId}) => TeeTime(
          id: '$round', label: 'Sheet', startsAtUtc: DateTime.utc(2026),
          maxPlayers: round == 1 ? 1 : 4, createdBy: '1',
          roundNumber: round, witnessRule: true,
          players: [TeeTimePlayer(
              discordId: '1', displayName: 'Alpha', teamId: teamId)],
        );
    expect(teams.teeTimeTeammatesCover(sheet(1, teamId: 9)), isTrue);
    expect(teams.teeTimeWitnessNeeded(sheet(1, teamId: 9)), isFalse);
    expect(teams.teeTimeTeammatesCover(sheet(2)), isFalse);
    expect(teams.teeTimeWitnessNeeded(sheet(2)), isTrue);
  });
  test('regular stroke keeps max selector', () {
    final regular = Tournament(
        id: '2', name: 'Open', format: 'stroke', status: 'registration_open',
        registered: true);
    expect(regular.showTeeTimeMaxSelector(1, needsTeam: false), isTrue);
  });

  test('new tee time defaults to the round whose date range we are in', () {
    // Te Arai shape (Cayden 2026-12-15): R1 scramble Dec 12-14,
    // R2 strokeplay Dec 15-17. An admin keeps both in the picker.
    final dated = Tournament(
      id: '3', name: 'Te Arai', format: 'mixed', league: 'gga_teams',
      status: 'registration_open', registered: true, numRounds: 2,
      rounds: [
        TournamentRound(roundNumber: 1, format: 'scramble',
            startDate: '2026-12-12', endDate: '2026-12-14'),
        TournamentRound(roundNumber: 2, format: 'strokeplay',
            startDate: '2026-12-15', endDate: '2026-12-17'),
      ],
    );
    int on(String day, [List<TournamentRound>? bookable]) =>
        dated.defaultTeeTimeRoundNumber(bookable ?? dated.rounds, day);
    expect(on('2026-12-11'), 1); // before: first round up
    expect(on('2026-12-12'), 1);
    expect(on('2026-12-14'), 1); // R1 last day still R1
    expect(on('2026-12-15'), 2); // R2 range met
    expect(on('2026-12-16'), 2);
    expect(on('2026-12-17'), 2);
    expect(on('2026-12-20'), 2); // after: last round
    // Non-admin with R1 completed: only R2 is bookable anyway.
    expect(on('2026-12-13', [dated.rounds[1]]), 2);
    expect(dated.defaultTeeTimeRoundNumber(const [], '2026-12-16'), 1);
    // Same answer currentRoundOn gives the live card.
    expect(dated.currentRoundOn('2026-12-16')?.roundNumber, 2);
  });
  test('between rounds the next round wins; dateless keeps first', () {
    final gapped = Tournament(
      id: '4', name: 'Open', format: 'stroke',
      status: 'registration_open', registered: true, numRounds: 3,
      rounds: [
        TournamentRound(roundNumber: 1,
            startDate: '2026-12-12', endDate: '2026-12-14'),
        TournamentRound(roundNumber: 2,
            startDate: '2026-12-16', endDate: '2026-12-18'),
        TournamentRound(roundNumber: 3,
            startDate: '2026-12-20', endDate: '2026-12-22'),
      ],
    );
    expect(gapped.defaultTeeTimeRoundNumber(gapped.rounds, '2026-12-15'), 2);
    expect(gapped.defaultTeeTimeRoundNumber(gapped.rounds, '2026-12-19'), 3);
    // Current round already completed (out of the picker): next up.
    expect(
        gapped.defaultTeeTimeRoundNumber(
            [gapped.rounds[0], gapped.rounds[2]], '2026-12-17'),
        3);
    expect(teams.defaultTeeTimeRoundNumber(teams.rounds, '2026-12-16'), 1);
  });
}
