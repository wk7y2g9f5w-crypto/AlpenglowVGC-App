import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../services/api_client.dart';
import '../services/auth.dart';
import '../widgets/common.dart';

/// Wallet (Cayden 2026-12-09): in-app credits. Shows the current
/// balance large at the top, earnings per tour event, and the full
/// transaction history. No real money anywhere — credits only.
/// Betting is a separate step and is NOT built here.
class WalletScreen extends StatefulWidget {
  final AuthService auth;
  final SettingsService settings;

  const WalletScreen({super.key, required this.auth, required this.settings});

  @override
  State<WalletScreen> createState() => _WalletScreenState();
}

class _WalletData {
  final int balance;
  final List<Map<String, dynamic>> entries;
  final List<Map<String, dynamic>> earnings;

  _WalletData({
    required this.balance,
    required this.entries,
    required this.earnings,
  });
}

class _WalletScreenState extends State<WalletScreen> {
  late Future<_WalletData> _future;

  ApiClient get _api => ApiClient(
      baseUrl: widget.settings.baseUrl, token: widget.auth.token ?? '');

  @override
  void initState() {
    super.initState();
    _future = _load();
  }

  Future<_WalletData> _load() async {
    final results = await Future.wait([
      _api.getWallet(),
      _api.getWalletEarnings(),
    ]);
    final wallet = results[0] as Map<String, dynamic>;
    final earnings = results[1] as List<Map<String, dynamic>>;
    return _WalletData(
      balance: (wallet['balance'] as num?)?.toInt() ?? 0,
      entries: ((wallet['entries'] as List?) ?? [])
          .whereType<Map<String, dynamic>>()
          .toList(growable: false),
      earnings: earnings,
    );
  }

  Future<void> _refresh() async {
    final data = await _load();
    if (mounted) setState(() => _future = Future.value(data));
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Wallet')),
      body: AsyncBody<_WalletData>(
        future: _future,
        onRefresh: _refresh,
        builder: (context, data) => ListView(
          padding: const EdgeInsets.all(16),
          children: [
            _buildBalanceCard(context, data.balance),
            const SizedBox(height: 20),
            _buildSectionTitle('Earnings'),
            if (data.earnings.isEmpty)
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 12),
                child: Text('No earnings yet',
                    style: TextStyle(color: Colors.grey)),
              )
            else
              ...data.earnings.map(_buildEarningTile),
            const SizedBox(height: 20),
            _buildSectionTitle('Transactions'),
            if (data.entries.isEmpty)
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 12),
                child: Text('No transactions yet',
                    style: TextStyle(color: Colors.grey)),
              )
            else
              ...data.entries.map(_buildEntryTile),
          ],
        ),
      ),
    );
  }

  Widget _buildBalanceCard(BuildContext context, int balance) {
    final scheme = Theme.of(context).colorScheme;
    return Card(
      color: scheme.primaryContainer,
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 24, horizontal: 16),
        child: Column(
          children: [
            Text(
              _formatCredits(balance),
              style: TextStyle(
                fontSize: 40,
                fontWeight: FontWeight.bold,
                color: scheme.onPrimaryContainer,
              ),
            ),
            const SizedBox(height: 4),
            Text(
              'credits',
              style: TextStyle(
                fontSize: 16,
                color: scheme.onPrimaryContainer,
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildSectionTitle(String title) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Text(
        title,
        style: const TextStyle(fontSize: 18, fontWeight: FontWeight.bold),
      ),
    );
  }

  Widget _buildEarningTile(Map<String, dynamic> e) {
    final amount = (e['amount'] as num?)?.toInt() ?? 0;
    final position = (e['position'] as num?)?.toInt();
    final date = e['date']?.toString();
    return ListTile(
      contentPadding: EdgeInsets.zero,
      leading: CircleAvatar(
        child: Text(position == null ? '–' : _ordinal(position)),
      ),
      title: Text((e['tournament_name'] ?? 'Tournament').toString()),
      subtitle: Text([
        if (position != null) 'Finished ${_ordinal(position)}',
        if (date != null && date.isNotEmpty) _formatDateOnly(date),
      ].join(' · ')),
      trailing: Text(
        '+${_formatNumber(amount)}',
        style: const TextStyle(
          fontWeight: FontWeight.bold,
          color: Colors.green,
        ),
      ),
    );
  }

  Widget _buildEntryTile(Map<String, dynamic> e) {
    final amount = (e['amount'] as num?)?.toInt() ?? 0;
    final createdAt = e['created_at']?.toString();
    final credit = amount >= 0;
    return ListTile(
      contentPadding: EdgeInsets.zero,
      leading: Icon(
        credit ? Icons.add_circle_outline : Icons.remove_circle_outline,
        color: credit ? Colors.green : Colors.red,
      ),
      title: Text(_entryLabel(e)),
      subtitle: createdAt == null || createdAt.isEmpty
          ? null
          : Text(_formatDateTime(createdAt)),
      trailing: Text(
        '${credit ? '+' : ''}${_formatNumber(amount)}',
        style: TextStyle(
          fontWeight: FontWeight.bold,
          color: credit ? Colors.green : Colors.red,
        ),
      ),
    );
  }
}

/// Human label for a ledger entry: the stored description when present,
/// else a label for its type.
String _entryLabel(Map<String, dynamic> e) {
  final description = e['description']?.toString();
  if (description != null && description.isNotEmpty) return description;
  return switch (e['type']?.toString()) {
    'starting_balance' => 'Starting balance',
    'purse_earning' => 'Purse payout',
    'bet_stake' => 'Bet placed',
    'bet_payout' => 'Bet winnings',
    'adjustment' => 'Balance adjustment',
    _ => 'Transaction',
  };
}

/// "1,250 credits".
String _formatCredits(int amount) => '${_formatNumber(amount)} credits';

String _formatNumber(int amount) => NumberFormat('#,##0').format(amount);

/// "1st", "2nd", "3rd", "4th", ... "11th", "21st".
String _ordinal(int n) {
  if (n % 100 >= 11 && n % 100 <= 13) return '${n}th';
  return switch (n % 10) {
    1 => '${n}st',
    2 => '${n}nd',
    3 => '${n}rd',
    _ => '${n}th',
  };
}

/// "Dec 14, 2026" from a date-only "2026-12-14" string. Parsed by hand
/// (not as a DateTime) so the day never shifts across timezones.
String _formatDateOnly(String date) {
  final parts = date.split('-');
  if (parts.length != 3) return date;
  final y = int.tryParse(parts[0]);
  final m = int.tryParse(parts[1]);
  final d = int.tryParse(parts[2]);
  if (y == null || m == null || d == null || m < 1 || m > 12) return date;
  const months = [
    'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
  ];
  return '${months[m - 1]} $d, $y';
}

String _formatDateTime(String iso) {
  final dt = DateTime.tryParse(iso);
  if (dt == null) return iso;
  return formatLocal(dt, withTime: false);
}
