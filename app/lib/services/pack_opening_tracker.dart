import 'package:shared_preferences/shared_preferences.dart';

/// One-time pack-opening marker (Cayden, 2026-12-10 18:29 MST): the
/// interactive pack opening plays ONCE per card — on first Profile
/// view of a card minted via Discord gate verification — never on
/// every visit.
///
/// Local per-serial flag in SharedPreferences, deliberately NOT a
/// server-side marker: the pack opening is a reveal ceremony, not an
/// entitlement. If a player switches devices they get the ceremony
/// once more on the new device, which is harmless (and rather nice);
/// a server column + endpoint + migration would be overkill for a
/// purely cosmetic one-time reveal. The mint-by-username and re-pull
/// paths don't consult this flag for showing — they navigate to the
/// pack directly — but they still mark the serial seen when the
/// reveal completes, so the first-view check never re-fires for it.
/// A re-pull keeps the same serial, so the re-pull path uses
/// `force: true` in `showCardPackOpening` instead of this flag.
class PackOpeningTracker {
  static const String _keyPrefix = 'pack_opened_';

  final SharedPreferences _prefs;

  const PackOpeningTracker(this._prefs);

  static Future<PackOpeningTracker> load() async =>
      PackOpeningTracker(await SharedPreferences.getInstance());

  /// True once the pack opening has been completed (or skipped) for
  /// this card serial.
  bool hasOpened(String serial) =>
      _prefs.getBool('$_keyPrefix$serial') ?? false;

  /// Record that the pack opening was completed (or skipped) for
  /// this card serial. Idempotent.
  Future<bool> markOpened(String serial) =>
      _prefs.setBool('$_keyPrefix$serial', true);
}
