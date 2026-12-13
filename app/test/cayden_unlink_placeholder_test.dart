import 'package:alpenglow_vgc/screens/squabbit_admin_screen.dart';
import 'package:alpenglow_vgc/services/api_client.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

class _FakeApi extends ApiClient {
  _FakeApi(this.canUnlink)
      : super(baseUrl: 'http://localhost', token: 'x');

  final bool canUnlink;

  @override
  Future<Map<String, dynamic>> getSquabbitAdmin(
          String tournamentId) async =>
      {
        'tournament_id': 43,
        'league': 'ggaccessible',
        'can_unlink_placeholders': canUnlink,
        'source': null,
        'placeholders': [
          {
            'id': 9,
            'display_name': 'Hulk31',
            'status': 'claimed',
            'match_method': 'admin_confirmed',
            'match_confidence': 1.0,
            'entry_count': 3,
            'suggestions': [],
          },
        ],
        'imported_scores': [],
        'players': [],
      };
}

void main() {
  Future<void> pump(WidgetTester tester, bool canUnlink) async {
    tester.view.physicalSize = const Size(360, 1600);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(MaterialApp(
      home: SquabbitAdminScreen(
        api: _FakeApi(canUnlink),
        tournamentId: '43',
        tournamentName: 'Fazio Canyon',
      ),
    ));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Hulk31'));
    await tester.pumpAndSettle();
  }

  testWidgets('another admin does not see the unlink option',
      (tester) async {
    await pump(tester, false);
    expect(find.text('Unlink placeholder'), findsNothing);
  });

  testWidgets('Cayden sees the unlink option', (tester) async {
    await pump(tester, true);
    expect(find.text('Unlink placeholder'), findsOneWidget);
  });
}
