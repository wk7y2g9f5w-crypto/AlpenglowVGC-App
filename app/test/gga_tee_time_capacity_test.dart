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
}
