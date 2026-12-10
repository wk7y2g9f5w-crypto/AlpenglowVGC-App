// PortraitStatusNotes tests: the Profile "Card photo (optional)"
// status lines — the portrait lock ("Your portrait is set until
// <date>", Cayden 2026-12-09) and the placed-portrait note.
//
// The notes live in their own widget (PortraitStatusNotes) so they
// can be driven with a bare TradingCard: the full Profile screen
// needs auth + settings scaffolding to pump.

import 'package:alpenglow_vgc/models/models.dart';
import 'package:alpenglow_vgc/screens/profile_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

TradingCard _card(Map<String, dynamic> extra) => TradingCard.fromJson({
      'golfplus_username': 'Bob',
      'discord_id': '999',
      'card_season': 'S1',
      'serial': 'GGA-S1-0009',
      'rarity': 'common',
      ...extra,
    });

Future<void> _pumpNotes(WidgetTester tester, TradingCard card) async {
  await tester.pumpWidget(MaterialApp(
    home: Scaffold(body: PortraitStatusNotes(card: card)),
  ));
  await tester.pump();
}

void main() {
  testWidgets('lock line shows the unlock date', (tester) async {
    await _pumpNotes(tester, _card({
      'portrait_status': 'ready',
      'next_portrait_eligible_at': '2027-08-10T12:00:00+00:00',
      'portrait_lock_reason': 'grace_regens_used',
    }));
    expect(find.textContaining('Your portrait is set until Aug 10, 2027'),
        findsOneWidget);
    expect(find.textContaining('8 months'), findsOneWidget);
  });

  testWidgets('no lock line when a portrait is available', (tester) async {
    await _pumpNotes(tester, _card({
      'portrait_status': 'ready',
    }));
    expect(find.textContaining('Your portrait is set until'),
        findsNothing);
  });

  testWidgets('placed note shows when placed with a photo on file',
      (tester) async {
    await _pumpNotes(tester, _card({
      'avatar_asset': 'assets/avatars/636300639814549513.webp',
      'placed': true,
      'has_card_photo': true,
    }));
    expect(
        find.text("Your portrait is placed — this photo is saved but "
            "won't generate a new portrait."),
        findsOneWidget);
  });

  testWidgets('placed note hides without a photo on file', (tester) async {
    await _pumpNotes(tester, _card({
      'avatar_asset': 'assets/avatars/636300639814549513.webp',
      'placed': true,
      'has_card_photo': false,
    }));
    expect(find.textContaining('Your portrait is placed'), findsNothing);
  });

  testWidgets('plain card shows no notes', (tester) async {
    await _pumpNotes(tester, _card({}));
    expect(find.textContaining('Your portrait is set until'),
        findsNothing);
    expect(find.textContaining('Your portrait is placed'), findsNothing);
  });
}
