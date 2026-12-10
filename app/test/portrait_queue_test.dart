// Portrait-queue tests: queue-entry parsing and the crew-only
// Settings section (count, names, "Generate all").
//
// The section widget is public (PortraitQueueSection) so tests can
// drive it with a fake ApiClient subclass — the real ApiClient hits
// the network and has no injectable HTTP client, so its methods are
// covered here through the fake, not against a live server.

import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/screens/settings_screen.dart';
import 'package:alpenglow_vgc/services/api_client.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

class _FakeApiClient extends ApiClient {
  _FakeApiClient() : super(baseUrl: 'http://localhost:8420', token: 'x');

  List<PortraitQueueEntry> queue = const [];
  int processCalls = 0;
  Map<String, dynamic> processResult = const {'scheduled': 0, 'players': []};
  Object? queueError;
  Object? processError;

  @override
  Future<List<PortraitQueueEntry>> getPortraitQueue() async {
    if (queueError != null) throw queueError!;
    return queue;
  }

  @override
  Future<Map<String, dynamic>> processPortraitQueue() async {
    processCalls++;
    if (processError != null) throw processError!;
    return processResult;
  }
}

void main() {
  group('PortraitQueueEntry', () {
    test('parses a full queue entry', () {
      final entry = PortraitQueueEntry.fromJson({
        'discord_id': '1290644948554874892',
        'golfplus_username': 'G00DKN1GHT',
        'source': 'upload',
        'portrait_status': 'PENDING',
        'likeness_uploaded_at': '2026-12-09T18:00:00+00:00',
      });
      expect(entry.discordId, '1290644948554874892');
      expect(entry.golfplusUsername, 'G00DKN1GHT');
      expect(entry.displayName, 'G00DKN1GHT');
      expect(entry.source, 'upload');
      expect(entry.portraitStatus, 'pending');
      expect(entry.likenessUploadedAt, '2026-12-09T18:00:00+00:00');
    });

    test('parses defensively on missing fields', () {
      final entry = PortraitQueueEntry.fromJson({'discord_id': 456});
      expect(entry.discordId, '456');
      expect(entry.displayName, '456');
      expect(entry.golfplusUsername, isNull);
      expect(entry.source, isNull);
      expect(entry.portraitStatus, 'none');
      expect(entry.likenessUploadedAt, isNull);
    });
  });

  group('PortraitQueueSection', () {
    Future<void> pumpSection(
        WidgetTester tester, _FakeApiClient api) async {
      await tester.pumpWidget(MaterialApp(
        home: Scaffold(body: PortraitQueueSection(api: api)),
      ));
      await tester.pumpAndSettle();
    }

    testWidgets('shows count, names and Generate all', (tester) async {
      final api = _FakeApiClient()
        ..queue = const [
          PortraitQueueEntry(
              discordId: '111', golfplusUsername: 'G00DKN1GHT'),
          PortraitQueueEntry(discordId: '222', golfplusUsername: 'Haske23'),
        ];
      await pumpSection(tester, api);
      expect(find.text('Portrait queue'), findsOneWidget);
      expect(find.textContaining('2 portraits waiting'), findsOneWidget);
      expect(find.textContaining('G00DKN1GHT'), findsOneWidget);
      expect(find.textContaining('Haske23'), findsOneWidget);
      expect(find.text('Generate all'), findsOneWidget);
    });

    testWidgets('Generate all reports the scheduled count', (tester) async {
      final api = _FakeApiClient()
        ..queue = const [
          PortraitQueueEntry(
              discordId: '111', golfplusUsername: 'G00DKN1GHT'),
          PortraitQueueEntry(discordId: '222', golfplusUsername: 'Haske23'),
        ]
        ..processResult = const {'scheduled': 2, 'players': []};
      await pumpSection(tester, api);
      await tester.tap(find.text('Generate all'));
      await tester.pumpAndSettle();
      expect(api.processCalls, 1);
      expect(find.textContaining('Generating 2 portraits'), findsOneWidget);
    });

    testWidgets('empty queue shows no button', (tester) async {
      final api = _FakeApiClient()..queue = const [];
      await pumpSection(tester, api);
      expect(
          find.text('No portraits waiting — everyone has one.'),
          findsOneWidget);
      expect(find.text('Generate all'), findsNothing);
    });

    testWidgets('load failure shows an error, not a spinner forever',
        (tester) async {
      final api = _FakeApiClient()
        ..queueError = ApiException('boom', statusCode: 500);
      await pumpSection(tester, api);
      expect(find.text('Could not load the portrait queue.'),
          findsOneWidget);
      expect(find.text('Generate all'), findsNothing);
    });

    testWidgets('process failure shows an error snackbar', (tester) async {
      final api = _FakeApiClient()
        ..queue = const [
          PortraitQueueEntry(
              discordId: '111', golfplusUsername: 'G00DKN1GHT'),
        ]
        ..processError = ApiException('boom', statusCode: 500);
      await pumpSection(tester, api);
      await tester.tap(find.text('Generate all'));
      await tester.pumpAndSettle();
      expect(api.processCalls, 1);
      expect(find.text('boom'), findsOneWidget);
    });
  });
}
