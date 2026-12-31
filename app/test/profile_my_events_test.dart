// Profile "My events" (Cayden, 2026-12-30): only LIVE events are
// listed outright; OPEN / NOT OPEN events sit in a collapsed
// "Upcoming events" dropdown and PAST / completed events in a
// collapsed "Past events" dropdown, each header showing its count.
// Tapping an event opens it: with no tee time of mine it goes
// straight to the tournament; with one or more, a chooser sheet
// offers the tournament and each of my tee times — inside the
// dropdowns too. A NOT OPEN event stays locked for non-admins
// exactly like the Home list — the tap does nothing at all.
//
// Note: TradingCardWidget runs a 16ms auto-spin timer, so tests
// pump with explicit durations instead of pumpAndSettle (which
// never settles while a timer is alive).

import 'dart:convert';
import 'dart:typed_data';

import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/screens/profile_screen.dart';
import 'package:alpenglow_vgc/screens/tee_time_detail_screen.dart';
import 'package:alpenglow_vgc/screens/tournament_detail_screen.dart';
import 'package:alpenglow_vgc/services/auth.dart';
import 'package:alpenglow_vgc/services/api_client.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// A 1x1 transparent PNG, for stubbing a generated portrait fetch.
final Uint8List _pngBytes = base64Decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==');

Map<String, dynamic> _cardJson() => {
      'id': 1,
      'guild_id': '1552784688576466994',
      'discord_id': '123',
      'golfplus_username': 'Alumec',
      'card_season': 'S1',
      'serial': 'GGA-S1-0001',
      'rarity': 'common',
      'edition': '1/1',
      'minted_at': '2026-12-10T08:20:00+00:00',
      'updated_at': '2026-12-10T08:20:00+00:00',
      'stats': {
        'pro_handicap_display': '+4.69',
        'strokes_gained': 8.26,
        'partial': false,
      },
      'avatar_url': null,
      'portrait_status': 'none',
      'repull_cost_credits': 0,
      'free_repulls_available': 1,
      'foil_tier': 0,
    };

String _day(DateTime d) =>
    '${d.year.toString().padLeft(4, '0')}-'
    '${d.month.toString().padLeft(2, '0')}-'
    '${d.day.toString().padLeft(2, '0')}';

/// Today by the app's own Pacific clock, so event positions
/// (LIVE / OPEN / NOT OPEN / PAST) are exact at any local hour.
DateTime _pToday() {
  final p = pacificTodayKey().split('-').map(int.parse).toList();
  return DateTime(p[0], p[1], p[2]);
}

Tournament _event(
  String id,
  String name, {
  required DateTime start,
  required DateTime end,
  String status = 'in_progress',
  List<MyTeeTime> myTeeTimes = const [],
}) =>
    Tournament(
      id: id,
      name: name,
      format: 'stroke',
      league: 'protour',
      holes: 18,
      course: name,
      status: status,
      startDate: _day(start),
      endDate: _day(end),
      registered: true,
      myTeeTimes: myTeeTimes,
    );

class _FakeApiClient extends ApiClient {
  _FakeApiClient() : super(baseUrl: 'http://localhost:8420', token: 'x');

  PlayerMe me = PlayerMe(
      discordId: '123', displayName: 'Alumec', timezone: 'America/Denver');

  List<Tournament> events = [];

  @override
  Future<PlayerMe> getMe() async => me;

  @override
  Future<TradingCard?> getMyTradingCard() async =>
      TradingCard.fromJson(_cardJson());

  @override
  Future<TradingCard> mintMyTradingCard() async =>
      TradingCard.fromJson(_cardJson());

  @override
  Future<Map<String, dynamic>> getMyStats() async => {};

  @override
  Future<PlayerShotStats> getPlayerStats(String key) async =>
      throw ApiException('none', statusCode: 404);

  @override
  Future<List<Tournament>> getTournaments({String? league}) async =>
      events;

  @override
  Future<Map<String, PlayerCardAvatar>> getCardAvatars(
          List<String> discordIds) async =>
      {for (final id in discordIds) id: PlayerCardAvatar(discordId: id)};

  @override
  Future<Uint8List?> fetchCardPortrait(String avatarUrl,
      {String? version}) async {
    return _pngBytes;
  }
}

void main() {
  final today = _pToday();
  final liveStart = today.subtract(const Duration(days: 2));
  final liveEnd = today.add(const Duration(days: 5));

  final ttRound2 = MyTeeTime(
      id: '7',
      roundNumber: 2,
      startsAtUtc: DateTime.utc(2027, 1, 2, 23, 30));
  final ttRound1 = MyTeeTime(
      id: '8',
      roundNumber: 1,
      startsAtUtc: DateTime.utc(2026, 12, 30, 16, 0));

  // LIVE — listed outright.
  final alpine = _event('59', 'Alpine', start: liveStart, end: liveEnd);
  final spyglass = _event('27', 'Spyglass Hill',
      start: liveStart, end: liveEnd, myTeeTimes: [ttRound2]);
  final river = _event('45', 'River Highlands',
      start: liveStart, end: liveEnd, myTeeTimes: [ttRound1, ttRound2]);
  // Upcoming — NOT OPEN (far out) and OPEN (starts tomorrow).
  final fazio = _event('60', 'Fazio Canyon',
      start: today.add(const Duration(days: 10)),
      end: today.add(const Duration(days: 15)));
  final bellerive = _event('61', 'Bellerive Signature',
      start: today.add(const Duration(days: 1)),
      end: today.add(const Duration(days: 4)),
      myTeeTimes: [ttRound1]);
  // Past — ended without completing, and formally completed.
  final tobacco = _event('58', 'Tobacco Road',
      start: today.subtract(const Duration(days: 10)),
      end: today.subtract(const Duration(days: 3)));
  final sawgrass = _event('39', 'Sawgrass',
      start: today.subtract(const Duration(days: 20)),
      end: today.subtract(const Duration(days: 15)),
      status: 'completed');

  _FakeApiClient fakeApi({List<Tournament>? events}) => _FakeApiClient()
    ..events = events ??
        [alpine, spyglass, river, fazio, bellerive, tobacco, sawgrass];

  Future<void> pumpProfile(WidgetTester tester, _FakeApiClient api) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    SharedPreferences.setMockInitialValues({});
    final prefs = await SharedPreferences.getInstance();
    await tester.pumpWidget(MaterialApp(
      home: ProfileScreen(
        auth: AuthService(const FlutterSecureStorage()),
        settings: SettingsService(prefs),
        api: api,
      ),
    ));
    await tester.pump();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
  }

  Future<void> scrollTo(WidgetTester tester, String text) async {
    await tester.scrollUntilVisible(find.text(text), 200,
        scrollable: find.byType(Scrollable).first);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
  }

  Future<void> settleShort(WidgetTester tester) async {
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 350));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
  }

  Future<void> expandDropdown(WidgetTester tester, String header) async {
    await scrollTo(tester, header);
    await tester.tap(find.text(header));
    await settleShort(tester);
  }

  testWidgets('no tee time: tap goes straight to the tournament',
      (tester) async {
    final api = fakeApi();
    await pumpProfile(tester, api);
    await scrollTo(tester, 'Alpine');

    await tester.tap(find.text('Alpine'));
    await settleShort(tester);

    // No chooser — the tournament opened directly.
    expect(find.text('Go to tournament'), findsNothing);
    expect(find.byType(TournamentDetailScreen), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('one tee time: chooser offers it and opens its detail',
      (tester) async {
    final api = fakeApi();
    await pumpProfile(tester, api);
    await scrollTo(tester, 'Spyglass Hill');

    await tester.tap(find.text('Spyglass Hill'));
    await settleShort(tester);

    expect(find.text('Go to tournament'), findsOneWidget);
    expect(find.text(myEventTeeTimeLabel(ttRound2)), findsOneWidget);
    expect(find.textContaining('Tee time — Round 2 · '), findsOneWidget);

    await tester.tap(find.text(myEventTeeTimeLabel(ttRound2)));
    await settleShort(tester);
    expect(find.byType(TeeTimeDetailScreen), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('one tee time: chooser can still pick the tournament',
      (tester) async {
    final api = fakeApi();
    await pumpProfile(tester, api);
    await scrollTo(tester, 'Spyglass Hill');

    await tester.tap(find.text('Spyglass Hill'));
    await settleShort(tester);
    expect(find.text('Go to tournament'), findsOneWidget);

    await tester.tap(find.text('Go to tournament'));
    await settleShort(tester);
    expect(find.byType(TournamentDetailScreen), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('multiple tee times: every one is listed', (tester) async {
    final api = fakeApi();
    await pumpProfile(tester, api);
    await scrollTo(tester, 'River Highlands');

    await tester.tap(find.text('River Highlands'));
    await settleShort(tester);

    expect(find.text('Go to tournament'), findsOneWidget);
    expect(find.text(myEventTeeTimeLabel(ttRound1)), findsOneWidget);
    expect(find.text(myEventTeeTimeLabel(ttRound2)), findsOneWidget);

    // Picking the second one opens that tee time.
    await tester.tap(find.text(myEventTeeTimeLabel(ttRound1)));
    await settleShort(tester);
    expect(find.byType(TeeTimeDetailScreen), findsOneWidget);
    final screen = tester.widget<TeeTimeDetailScreen>(
        find.byType(TeeTimeDetailScreen));
    expect(screen.teeTimeId, ttRound1.id);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('grouping: LIVE outright, upcoming and past behind '
      'counted dropdowns', (tester) async {
    final api = fakeApi();
    await pumpProfile(tester, api);
    await scrollTo(tester, 'My events');

    // LIVE events are just there.
    expect(find.text('Alpine'), findsOneWidget);
    expect(find.text('Spyglass Hill'), findsOneWidget);
    expect(find.text('River Highlands'), findsOneWidget);

    // Both dropdowns exist with their counts, contents hidden.
    expect(find.text('Upcoming events (2)'), findsOneWidget);
    expect(find.text('Past events (2)'), findsOneWidget);
    expect(find.text('Fazio Canyon'), findsNothing);
    expect(find.text('Bellerive Signature'), findsNothing);
    expect(find.text('Tobacco Road'), findsNothing);
    expect(find.text('Sawgrass'), findsNothing);

    // Expanding Upcoming reveals its events; Past stays hidden.
    await expandDropdown(tester, 'Upcoming events (2)');
    expect(find.text('Fazio Canyon'), findsOneWidget);
    expect(find.text('Bellerive Signature'), findsOneWidget);
    expect(find.text('Tobacco Road'), findsNothing);
    expect(find.text('Sawgrass'), findsNothing);

    // Expanding Past reveals its events too.
    await expandDropdown(tester, 'Past events (2)');
    expect(find.text('Tobacco Road'), findsOneWidget);
    expect(find.text('Sawgrass'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('tee-time chooser works inside the Upcoming dropdown',
      (tester) async {
    final api = fakeApi();
    await pumpProfile(tester, api);
    await expandDropdown(tester, 'Upcoming events (2)');
    await scrollTo(tester, 'Bellerive Signature');

    await tester.tap(find.text('Bellerive Signature'));
    await settleShort(tester);

    expect(find.text('Go to tournament'), findsOneWidget);
    expect(find.text(myEventTeeTimeLabel(ttRound1)), findsOneWidget);

    await tester.tap(find.text(myEventTeeTimeLabel(ttRound1)));
    await settleShort(tester);
    expect(find.byType(TeeTimeDetailScreen), findsOneWidget);
    final screen = tester.widget<TeeTimeDetailScreen>(
        find.byType(TeeTimeDetailScreen));
    expect(screen.teeTimeId, ttRound1.id);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('past event inside its dropdown opens the tournament',
      (tester) async {
    final api = fakeApi();
    await pumpProfile(tester, api);
    await expandDropdown(tester, 'Past events (2)');
    await scrollTo(tester, 'Tobacco Road');

    await tester.tap(find.text('Tobacco Road'));
    await settleShort(tester);

    expect(find.text('Go to tournament'), findsNothing);
    expect(find.byType(TournamentDetailScreen), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('NOT OPEN event stays locked for a non-admin: tap '
      'does nothing', (tester) async {
    final api = fakeApi();
    await pumpProfile(tester, api);
    await expandDropdown(tester, 'Upcoming events (2)');
    await scrollTo(tester, 'Fazio Canyon');

    await tester.tap(find.text('Fazio Canyon'));
    await settleShort(tester);

    expect(find.byType(ProfileScreen), findsOneWidget);
    expect(find.byType(TournamentDetailScreen), findsNothing);
    expect(find.text('Go to tournament'), findsNothing);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('empty groups render no dropdown', (tester) async {
    final api = fakeApi(events: [alpine, spyglass, river]);
    await pumpProfile(tester, api);
    await scrollTo(tester, 'My events');

    expect(find.text('Alpine'), findsOneWidget);
    expect(find.textContaining('Upcoming events'), findsNothing);
    expect(find.textContaining('Past events'), findsNothing);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('no LIVE events: dropdowns still show', (tester) async {
    final api = fakeApi(events: [fazio, tobacco]);
    await pumpProfile(tester, api);
    await scrollTo(tester, 'My events');

    expect(find.text('No events yet.'), findsNothing);
    expect(find.text('Upcoming events (1)'), findsOneWidget);
    expect(find.text('Past events (1)'), findsOneWidget);
    expect(find.text('Fazio Canyon'), findsNothing);
    expect(find.text('Tobacco Road'), findsNothing);
    await tester.pumpWidget(const SizedBox());
  });
}
