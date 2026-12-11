import 'package:alpenglow_vgc/screens/teams_roster_admin.dart';
import 'package:alpenglow_vgc/services/api_client.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

class _FakeApi extends ApiClient {
  _FakeApi() : super(baseUrl: 'http://localhost', token: 'x');

  @override
  Future<Map<String, dynamic>> getGgaRosterAdmin(
          String tournamentId, int teamId) async =>
      {
        'team': {
          'id': 1,
          'name': 'Raiders',
          'created_by': '7',
          'members': [
            {
              'discord_id': '1',
              'display_name': 'Cayden',
              'golfplus_handle': 'Alumec',
              'is_placeholder': false,
            },
            {
              'discord_id': '2',
              'display_name': 'Az',
              'golfplus_handle': 'Azmonsoon',
              'is_placeholder': false,
            },
            {
              'discord_id': null,
              'display_name': 'Gtimes2',
              'golfplus_handle': 'Gtimes2',
              'is_placeholder': true,
            },
          ],
        },
        'scope': {
          'season_id': 8,
          'season_name': 'GGA Teams Season 1',
          'tournament_count': 10,
          'team_count': 10,
          'missing_tournament_ids': [],
          'submitted_cards': 2,
        },
        'teams': [
          {'id': 1, 'name': 'Raiders', 'members': []},
          {'id': 2, 'name': 'Cowboys', 'members': []},
        ],
        'players': [
          {
            'discord_id': '3',
            'display_name': 'Other',
            'golfplus_handle': 'OtherPlayer',
          },
        ],
      };
}

void main() {
  testWidgets('full roster still manages season placeholders plainly',
      (tester) async {
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        body: TeamsRosterAdminSheet(
          api: _FakeApi(),
          tournamentId: '55',
          teamId: 1,
          onChanged: () {},
        ),
      ),
    ));
    await tester.pumpAndSettle();

    expect(find.text('Manage roster · Raiders'), findsOneWidget);
    expect(
        find.textContaining('remaining 10 tournament'), findsOneWidget);
    expect(find.text('Placeholder'), findsOneWidget);
    expect(find.text('Invited'), findsNothing);
    expect(find.textContaining('submitted scorecard'), findsOneWidget);
    expect(find.textContaining('Roster is full (3)'), findsOneWidget);

    await tester.tap(find.byType(PopupMenuButton<String>).last);
    await tester.pumpAndSettle();
    expect(find.text('Replace with app player'), findsOneWidget);
    expect(find.text('Edit Golf+ name'), findsOneWidget);
    expect(find.text('Remove'), findsOneWidget);
  });
}
