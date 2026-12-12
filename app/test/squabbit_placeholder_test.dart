import 'package:flutter_test/flutter_test.dart';
import 'package:alpenglow_vgc/models/models.dart';

void main() {
  test('placeholder player, leaderboard, and standings have no profile id', () {
    final player = TournamentPlayer.fromJson({
      'discord_id': null,
      'display_name': 'Unknown Ace',
      'golfplus_handle': 'Unknown Ace',
      'registered': true,
      'placeholder_id': 7,
      'is_placeholder': true,
    });
    expect(player.isPlaceholder, isTrue);
    expect(player.discordId, isEmpty);

    final row = LeaderboardEntry({
      'display_name': 'Unknown Ace',
      'is_placeholder': true,
      'rounds': [
        {'round_number': 1, 'source': 'Squabbit', 'total': 69}
      ],
    });
    expect(row.isPlaceholder, isTrue);
    expect(row.discordId, isNull);
    expect(row.roundBreakdown.single['source'], 'Squabbit');

    final standing = SeasonStandingEntry.fromJson({
      'discord_id': null,
      'display_name': 'Unknown Ace',
      'total_points': 100,
      'tournaments_played': 1,
      'placeholder_id': 7,
      'is_placeholder': true,
    });
    expect(standing.isPlaceholder, isTrue);
  });
}
