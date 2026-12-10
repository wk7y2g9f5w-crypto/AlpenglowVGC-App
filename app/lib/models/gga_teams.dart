/// GGA Teams league models (Cayden 2026-12-10): tournament teams with
/// placeholder ("invited") members, and the Join Teams waitlist.
///
/// These parse the raw team maps the API already returns from
/// GET /api/tournaments/{id}/teams — members carry `discord_id` (null
/// for a placeholder), `display_name`, `golfplus_handle` and
/// `is_placeholder`. Kept in their own file so the trading-card work
/// in models.dart stays untouched.
class GgaTeamMember {
  final String? discordId;
  final String displayName;
  final String? golfplusHandle;
  final bool isPlaceholder;

  const GgaTeamMember({
    required this.discordId,
    required this.displayName,
    this.golfplusHandle,
    this.isPlaceholder = false,
  });

  factory GgaTeamMember.fromJson(Map<String, dynamic> j) {
    final placeholder = j['is_placeholder'] == true ||
        j['discord_id'] == null;
    return GgaTeamMember(
      discordId: j['discord_id']?.toString(),
      displayName: (j['display_name']?.toString() ?? '').trim(),
      golfplusHandle: j['golfplus_handle']?.toString(),
      isPlaceholder: placeholder,
    );
  }

  /// Handle when known, else the display name, else '?'.
  String get label {
    final handle = (golfplusHandle ?? '').trim();
    if (handle.isNotEmpty) return handle;
    if (displayName.isNotEmpty) return displayName;
    return '?';
  }

  /// A real member is a placeholder-free row with a Discord id.
  bool get isRealMember => !isPlaceholder && discordId != null;
}

class GgaTeam {
  final int id;
  final String name;
  final String? createdBy;
  final String? partnerName;
  final List<GgaTeamMember> members;

  const GgaTeam({
    required this.id,
    required this.name,
    this.createdBy,
    this.partnerName,
    this.members = const [],
  });

  factory GgaTeam.fromJson(Map<String, dynamic> j) {
    final rawMembers = (j['members'] as List?)
            ?.whereType<Map<String, dynamic>>()
            .toList() ??
        [];
    return GgaTeam(
      id: (j['id'] as num?)?.toInt() ?? 0,
      name: (j['name']?.toString() ?? 'Team').trim(),
      createdBy: j['created_by']?.toString(),
      partnerName: (j['partner_name']?.toString() ?? '').trim().isEmpty
          ? null
          : (j['partner_name'] as String).trim(),
      members: rawMembers.map(GgaTeamMember.fromJson).toList(),
    );
  }

  /// True when [discordId] is a REAL member of this team (placeholders
  /// have a null discord_id, so they can never match).
  bool hasRealMember(String discordId) =>
      members.any((m) => m.isRealMember && m.discordId == discordId);

  /// Real members only (placeholders excluded).
  List<GgaTeamMember> get realMembers =>
      members.where((m) => m.isRealMember).toList();

  /// Placeholder ("invited") members only.
  List<GgaTeamMember> get placeholders =>
      members.where((m) => m.isPlaceholder).toList();
}

/// One row of the Join Teams waitlist (GET /api/teams/waitlist).
class WaitlistEntry {
  final String discordId;
  final String displayName;
  final String? golfplusHandle;
  final String? createdAt;

  const WaitlistEntry({
    required this.discordId,
    required this.displayName,
    this.golfplusHandle,
    this.createdAt,
  });

  factory WaitlistEntry.fromJson(Map<String, dynamic> j) => WaitlistEntry(
        discordId: j['discord_id'].toString(),
        displayName: (j['display_name']?.toString() ?? '').trim(),
        golfplusHandle: j['golfplus_handle']?.toString(),
        createdAt: j['created_at']?.toString(),
      );

  String get label {
    final handle = (golfplusHandle ?? '').trim();
    if (handle.isNotEmpty) return handle;
    if (displayName.isNotEmpty) return displayName;
    return discordId;
  }
}
