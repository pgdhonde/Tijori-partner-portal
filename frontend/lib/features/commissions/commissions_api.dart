import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_client.dart';

DateTime _date(Object? value) => DateTime.parse(value! as String).toLocal();

class CommissionSummary {
  const CommissionSummary({
    required this.totalReferrals,
    required this.paidCustomers,
    required this.conversionRate,
    required this.revenueMinor,
    required this.earnedMinor,
    required this.approvedMinor,
    required this.pendingMinor,
    required this.paidMinor,
    required this.nextPayout,
  });

  factory CommissionSummary.fromJson(Map<String, dynamic> json) {
    final next = json['next_payout'] as Map<String, dynamic>?;
    return CommissionSummary(
      totalReferrals: json['total_referrals'] as int,
      paidCustomers: json['paid_customers'] as int,
      conversionRate: (json['conversion_rate'] as num).toDouble(),
      revenueMinor: json['revenue_generated_minor'] as int,
      earnedMinor: json['commission_earned_minor'] as int,
      approvedMinor: json['approved_minor'] as int,
      pendingMinor: json['pending_minor'] as int,
      paidMinor: json['paid_minor'] as int,
      nextPayout: next == null
          ? null
          : (_date(next['date']), next['estimated_minor'] as int),
    );
  }

  final int totalReferrals;
  final int paidCustomers;
  final double conversionRate;
  final int revenueMinor;
  final int earnedMinor;
  final int approvedMinor;
  final int pendingMinor;
  final int paidMinor;

  /// Payouts arrive in Phase 2; null until then.
  final (DateTime, int)? nextPayout;
}

const entryTypeLabels = {
  'ACCRUAL': 'Commission',
  'REVERSAL': 'Reversal (refund)',
  'ADJUSTMENT': 'Adjustment (refund after payout)',
};

const sourceLabels = {
  'SUBSCRIPTION_PAID': 'First payment',
  'SUBSCRIPTION_RENEWED': 'Renewal',
  'SUBSCRIPTION_REFUNDED': 'Refund',
};

class LedgerEntry {
  const LedgerEntry({
    required this.id,
    required this.entryType,
    required this.amountMinor,
    required this.status,
    required this.holdUntil,
    required this.sourceType,
    required this.occurredAt,
    required this.planCode,
    required this.planVersion,
  });

  factory LedgerEntry.fromJson(Map<String, dynamic> json) {
    final source = json['source'] as Map<String, dynamic>;
    final plan = json['plan'] as Map<String, dynamic>;
    return LedgerEntry(
      id: json['id'] as String,
      entryType: json['entry_type'] as String,
      amountMinor: json['amount_minor'] as int,
      status: json['status'] as String,
      holdUntil: _date(json['hold_until']),
      sourceType: source['type'] as String,
      occurredAt: _date(source['occurred_at']),
      planCode: plan['code'] as String,
      planVersion: plan['version'] as int,
    );
  }

  final String id;
  final String entryType;
  final int amountMinor;
  final String status;
  final DateTime holdUntil;
  final String sourceType;
  final DateTime occurredAt;
  final String planCode;
  final int planVersion;
}

class LedgerPage {
  const LedgerPage(this.entries, this.nextCursor);
  final List<LedgerEntry> entries;
  final String? nextCursor;
}

class CommissionsApi {
  CommissionsApi(this._client);
  final ApiClient _client;

  Future<CommissionSummary> summary() async =>
      CommissionSummary.fromJson(await _client.get('/commissions/summary'));

  Future<LedgerPage> ledger({String? status, String? cursor}) async {
    final query = {'status': ?status, 'cursor': ?cursor};
    final qs = query.isEmpty ? '' : '?${Uri(queryParameters: query).query}';
    final body = await _client.get('/commissions$qs');
    return LedgerPage(
      [
        for (final e in body['data'] as List<dynamic>)
          LedgerEntry.fromJson(e as Map<String, dynamic>),
      ],
      (body['page'] as Map<String, dynamic>)['next_cursor'] as String?,
    );
  }
}

final commissionsApiProvider = Provider<CommissionsApi>(
  (ref) => CommissionsApi(ref.watch(apiClientProvider)),
);

final FutureProvider<CommissionSummary> commissionSummaryProvider =
    FutureProvider.autoDispose<CommissionSummary>(
      (ref) => ref.watch(commissionsApiProvider).summary(),
    );
