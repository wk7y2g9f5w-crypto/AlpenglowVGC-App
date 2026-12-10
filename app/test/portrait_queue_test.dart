// Portrait-queue tests: queue-entry parsing and the crew-only
// Settings section (count, names, "Retry failed").
//
// The section widget is public (PortraitQueueSection) so tests can
// drive it with a fake ApiClient subclass — the real ApiClient hits
// the network and has no injectable HTTP client, so its methods are
// covered here through the fake, not against a live server.

import 'dart:typed_data';

import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/screens/settings_screen.dart';
import 'package:alpenglow_vgc/services/api_client.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

class _FakeApiClient extends ApiClient {
  _FakeApiClient() : super(baseUrl: 'http://localhost:8420', token: 'x');

  List<PortraitQueueEntry> queue = const [];
  List<PortraitQueueEntry> blocked = const [];
  int processCalls = 0;
  Map<String, dynamic> processResult = const {'scheduled': 0, 'players': []};
  Object? queueError;
  Object? processError;
  List<(String, bool)> blockCalls = [];
  Map<String, Uint8List?> avatars = {};

  @override
  Future<PortraitQueueData> getPortraitQueue() async {
    if (queueError != null) throw queueError!;
    return PortraitQueueData(queue: queue, blocked: blocked);
  }

  @override
  Future<Map<String, dynamic>> processPortraitQueue() async {
    processCalls++;
    if (processError != null) throw processError!;
    return processResult;
  }

  @override
  Future<void> setGolfplusPortraitBlocked(
      String discordId, bool blockedFlag) async {
    blockCalls.add((discordId, blockedFlag));
  }

  @override
  Future<Uint8List?> fetchQueueGolfplusAvatar(String discordId) async {
    return avatars[discordId];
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

  group('PortraitQueueData', () {
    test('parses queue + blocked lists', () {
      final data = PortraitQueueData.fromJson({
        'queue': [
          {'discord_id': '111', 'golfplus_username': 'A'},
        ],
        'blocked': [
          {'discord_id': '222', 'golfplus_username': 'B'},
        ],
      });
      expect(data.queue.length, 1);
      expect(data.blocked.length, 1);
      expect(data.blocked.first.blocked, isTrue);
      expect(data.queue.first.blocked, isFalse);
      expect(data.total, 2);
    });

    test('missing lists default to empty', () {
      final data = PortraitQueueData.fromJson({});
      expect(data.queue, isEmpty);
      expect(data.blocked, isEmpty);
      expect(data.total, 0);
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

    testWidgets('shows count, names and Retry failed', (tester) async {
      final api = _FakeApiClient()
        ..queue = const [
          PortraitQueueEntry(
              discordId: '111', golfplusUsername: 'G00DKN1GHT'),
          PortraitQueueEntry(discordId: '222', golfplusUsername: 'Haske23'),
        ];
      await pumpSection(tester, api);
      expect(find.text('Portrait queue'), findsOneWidget);
      expect(find.textContaining('2 portraits to retry'), findsOneWidget);
      expect(find.textContaining('G00DKN1GHT'), findsOneWidget);
      expect(find.textContaining('Haske23'), findsOneWidget);
      expect(find.text('Retry failed'), findsOneWidget);
    });

    testWidgets('Retry failed reports the scheduled count', (tester) async {
      final api = _FakeApiClient()
        ..queue = const [
          PortraitQueueEntry(
              discordId: '111', golfplusUsername: 'G00DKN1GHT'),
          PortraitQueueEntry(discordId: '222', golfplusUsername: 'Haske23'),
        ]
        ..processResult = const {'scheduled': 2, 'players': []};
      await pumpSection(tester, api);
      await tester.tap(find.text('Retry failed'));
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
      expect(find.text('Retry failed'), findsNothing);
    });

    testWidgets('load failure shows an error, not a spinner forever',
        (tester) async {
      final api = _FakeApiClient()
        ..queueError = ApiException('boom', statusCode: 500);
      await pumpSection(tester, api);
      expect(find.text('Could not load the portrait queue.'),
          findsOneWidget);
      expect(find.text('Retry failed'), findsNothing);
    });

    testWidgets('process failure shows an error snackbar', (tester) async {
      final api = _FakeApiClient()
        ..queue = const [
          PortraitQueueEntry(
              discordId: '111', golfplusUsername: 'G00DKN1GHT'),
        ]
        ..processError = ApiException('boom', statusCode: 500);
      await pumpSection(tester, api);
      await tester.tap(find.text('Retry failed'));
      await tester.pumpAndSettle();
      expect(api.processCalls, 1);
      expect(find.text('boom'), findsOneWidget);
    });

    testWidgets('Golf+ entries show a thumbnail and Keep stash',
        (tester) async {
      // A 1x1 transparent PNG, as the stored Golf+ avatar.
      final png = Uint8List.fromList([
        0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00, 0x00,
        0x00, 0x0D, 0x49, 0x48, 0x44, 0x52, 0x00, 0x00, 0x00, 0x01,
        0x00, 0x00, 0x00, 0x01, 0x08, 0x02, 0x00, 0x00, 0x00, 0x90,
        0x77, 0x53, 0xDE, 0x00, 0x00, 0x00, 0x0C, 0x49, 0x44, 0x41,
        0x54, 0x78, 0xDA, 0x63, 0x60, 0x00, 0x00, 0x00, 0x02, 0x00,
        0x01, 0xE2, 0x21, 0xBC, 0x33, 0x00, 0x00, 0x00, 0x00, 0x49,
        0x45, 0x4E, 0x44, 0xAE, 0x42, 0x60, 0x82,
      ]);
      final api = _FakeApiClient()
        ..queue = const [
          PortraitQueueEntry(
              discordId: '111',
              golfplusUsername: 'G00DKN1GHT',
              source: 'golfplus'),
          PortraitQueueEntry(
              discordId: '222', golfplusUsername: 'Haske23'),
        ]
        ..avatars = {'111': png};
      await pumpSection(tester, api);
      // The Golf+ avatar thumbnail is an Image; the upload row has
      // no image (uploaded photos are never served).
      expect(find.byType(Image), findsOneWidget);
      expect(find.text('Keep stash'), findsOneWidget);
      await tester.tap(find.text('Keep stash'));
      await tester.pumpAndSettle();
      expect(api.blockCalls, [('111', true)]);
    });

    testWidgets('blocked entries show Allow Golf+ portrait',
        (tester) async {
      final api = _FakeApiClient()
        ..blocked = const [
          PortraitQueueEntry(
              discordId: '111',
              golfplusUsername: 'LogoAvatar',
              source: 'golfplus',
              blocked: true),
        ];
      await pumpSection(tester, api);
      expect(find.text('Set aside — Golf+ avatar not human-like'),
          findsOneWidget);
      expect(find.textContaining('LogoAvatar'), findsOneWidget);
      expect(find.text('Allow Golf+ portrait'), findsOneWidget);
      expect(find.text('Retry failed'), findsNothing);
      await tester.tap(find.text('Allow Golf+ portrait'));
      await tester.pumpAndSettle();
      expect(api.blockCalls, [('111', false)]);
    });

    testWidgets('Retry failed mentions the skipped count',
        (tester) async {
      final api = _FakeApiClient()
        ..queue = const [
          PortraitQueueEntry(
              discordId: '111', golfplusUsername: 'G00DKN1GHT'),
        ]
        ..processResult = const {
          'scheduled': 1,
          'players': [],
          'skipped': [
            {'discord_id': '222', 'reason': 'cooldown'}
          ],
        };
      await pumpSection(tester, api);
      await tester.tap(find.text('Retry failed'));
      await tester.pumpAndSettle();
      expect(find.textContaining('1 skipped'), findsOneWidget);
    });

    testWidgets('needs-new-photo entries say so', (tester) async {
      final api = _FakeApiClient()
        ..queue = const [
          PortraitQueueEntry(
              discordId: '111',
              golfplusUsername: 'G00DKN1GHT',
              source: 'upload',
              needsNewPhoto: true),
        ];
      await pumpSection(tester, api);
      expect(find.textContaining('needs a new photo'), findsOneWidget);
    });
  });
}
