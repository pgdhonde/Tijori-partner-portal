import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_client.dart';

DateTime _date(Object? value) => DateTime.parse(value! as String).toLocal();

class ReferralLink {
  const ReferralLink({
    required this.id,
    required this.code,
    required this.kind,
    required this.label,
    required this.campaignCode,
    required this.url,
    required this.status,
  });

  factory ReferralLink.fromJson(Map<String, dynamic> json) => ReferralLink(
    id: json['id'] as String,
    code: json['code'] as String,
    kind: json['kind'] as String,
    label: json['label'] as String?,
    campaignCode: json['campaign_code'] as String?,
    url: json['url'] as String,
    status: json['status'] as String,
  );

  final String id;
  final String code;
  final String kind;
  final String? label;
  final String? campaignCode;
  final String url;
  final String status;

  String get kindLabel => switch (kind) {
    'DEFAULT' => 'Default link',
    'CAMPAIGN' => 'Campaign: $campaignCode',
    'USER' => 'Personal link',
    _ => kind,
  };
}

class ReferralLinks {
  const ReferralLinks(this.links, this.limit);
  final List<ReferralLink> links;
  final int limit;
}

class Funnel {
  const Funnel({
    required this.clicks,
    required this.leads,
    required this.signups,
    required this.activations,
    required this.paid,
    required this.conversionRate,
  });

  factory Funnel.fromJson(Map<String, dynamic> json) => Funnel(
    clicks: json['clicks'] as int,
    leads: json['leads'] as int,
    signups: json['signups'] as int,
    activations: json['activations'] as int,
    paid: json['paid'] as int,
    conversionRate: (json['conversion_rate'] as num).toDouble(),
  );

  final int clicks;
  final int leads;
  final int signups;
  final int activations;
  final int paid;
  final double conversionRate;
}

class Referral {
  const Referral({
    required this.id,
    required this.stage,
    required this.attributedAt,
    required this.familyName,
    required this.planCode,
    required this.code,
    required this.flagged,
  });

  factory Referral.fromJson(Map<String, dynamic> json) => Referral(
    id: json['referral_id'] as String,
    stage: json['stage'] as String,
    attributedAt: _date(json['attributed_at']),
    familyName: json['family_display_name'] as String?,
    planCode: json['plan_code'] as String?,
    code: json['code'] as String,
    flagged: json['flagged'] as bool,
  );

  final String id;
  final String stage;
  final DateTime attributedAt;

  /// Only while the family's link is active and the viewer may see it.
  final String? familyName;
  final String? planCode;
  final String code;
  final bool flagged;
}

class ReferralPage {
  const ReferralPage(this.funnel, this.referrals, this.nextCursor);
  final Funnel funnel;
  final List<Referral> referrals;
  final String? nextCursor;
}

class ReferralsApi {
  ReferralsApi(this._client);
  final ApiClient _client;

  Future<ReferralPage> referrals({String? codeId, String? cursor}) async {
    final query = {'code_id': ?codeId, 'cursor': ?cursor};
    final qs = query.isEmpty ? '' : '?${Uri(queryParameters: query).query}';
    final body = await _client.get('/referrals$qs');
    return ReferralPage(
      Funnel.fromJson(body['funnel'] as Map<String, dynamic>),
      [
        for (final r in body['data'] as List<dynamic>)
          Referral.fromJson(r as Map<String, dynamic>),
      ],
      (body['page'] as Map<String, dynamic>)['next_cursor'] as String?,
    );
  }

  Future<ReferralLinks> links() async {
    final body = await _client.get('/referrals/links');
    return ReferralLinks([
      for (final l in body['data'] as List<dynamic>)
        ReferralLink.fromJson(l as Map<String, dynamic>),
    ], body['limit'] as int);
  }

  Future<ReferralLink> createLink({
    required String kind,
    required String label,
    String? campaignCode,
  }) async => ReferralLink.fromJson(
    await _client.post(
      '/referrals/links',
      body: {'kind': kind, 'label': label, 'campaign_code': ?campaignCode},
    ),
  );

  Future<List<int>> qr(String linkId, String format) =>
      _client.getBytes('/referrals/links/$linkId/qr?format=$format');
}

final referralsApiProvider = Provider<ReferralsApi>(
  (ref) => ReferralsApi(ref.watch(apiClientProvider)),
);

final FutureProvider<ReferralLinks> referralLinksProvider =
    FutureProvider.autoDispose<ReferralLinks>(
      (ref) => ref.watch(referralsApiProvider).links(),
    );
