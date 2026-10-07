import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_client.dart';
import 'package:tijori_partner/core/crypto/device_key_store.dart';

DateTime? _date(Object? value) =>
    value == null ? null : DateTime.parse(value as String).toLocal();

List<T> _list<T>(Object? json, T Function(Map<String, dynamic>) decode) => [
  for (final e in json! as List<dynamic>) decode(e as Map<String, dynamic>),
];

/// Levels a consent item can name, broadest first (design §9.1).
const scopeLevels = ['FAMILY', 'CATEGORY', 'SECTION', 'ATTRIBUTE'];
const broadScopes = {'FAMILY', 'CATEGORY'};

/// Phase 1 permission types; uploads and edits come later.
const permissionLabels = {
  'VIEW': 'View',
  'DOWNLOAD': 'Download',
  'COMMENT': 'Comment',
  'REQUEST': 'Ask for more',
};

const durationLabels = {
  '24H': '24 hours',
  '7D': '7 days',
  '30D': '30 days',
  '90D': '90 days',
};
const durationDays = {'24H': 1, '7D': 7, '30D': 30, '90D': 90};

class Scope {
  const Scope({
    required this.level,
    this.categoryCode,
    this.sectionCode,
    this.attributeCode,
    this.documentRef,
  });

  factory Scope.fromJson(Map<String, dynamic> json) => Scope(
    level: json['scope_level'] as String,
    categoryCode: json['category_code'] as String?,
    sectionCode: json['section_code'] as String?,
    attributeCode: json['attribute_code'] as String?,
    documentRef: json['document_ref'] as String?,
  );

  final String level;
  final String? categoryCode;
  final String? sectionCode;
  final String? attributeCode;
  final String? documentRef;

  Map<String, dynamic> toJson() => {
    'scope_level': level,
    'category_code': ?categoryCode,
    'section_code': ?sectionCode,
    'attribute_code': ?attributeCode,
  };
}

class ConsentItemDraft {
  const ConsentItemDraft(this.scope, this.permissions);
  final Scope scope;
  final Set<String> permissions;
  Map<String, dynamic> toJson() => {
    ...scope.toJson(),
    'permission_types': permissions.toList()..sort(),
  };
}

class ConsentRequest {
  const ConsentRequest({
    required this.id,
    required this.familyId,
    required this.status,
    required this.purposeCode,
    required this.durationType,
    required this.requestedExpiresAt,
    required this.items,
    required this.warnings,
  });

  factory ConsentRequest.fromJson(Map<String, dynamic> json) => ConsentRequest(
    id: json['id'] as String,
    familyId: json['family_id'] as String,
    status: json['status'] as String,
    purposeCode: json['purpose_code'] as String,
    durationType: json['duration_type'] as String,
    requestedExpiresAt: _date(json['requested_expires_at'])!,
    items: _list(json['items'], Scope.fromJson),
    warnings: [for (final w in json['warnings'] as List<dynamic>) '$w'],
  );

  final String id;
  final String familyId;
  final String status;
  final String purposeCode;
  final String durationType;
  final DateTime requestedExpiresAt;
  final List<Scope> items;
  final List<String> warnings;
}

class Grant {
  const Grant({
    required this.id,
    required this.familyId,
    required this.recipientName,
    required this.scope,
    required this.permissionType,
    required this.purposeCode,
    required this.status,
    required this.expiresAt,
    required this.secondsRemaining,
    required this.revokedReason,
  });

  factory Grant.fromJson(Map<String, dynamic> json) => Grant(
    id: json['id'] as String,
    familyId: json['family_id'] as String,
    recipientName: json['recipient_name'] as String?,
    scope: Scope.fromJson(json['scope'] as Map<String, dynamic>),
    permissionType: json['permission_type'] as String,
    purposeCode: json['purpose_code'] as String,
    status: json['status'] as String,
    expiresAt: _date(json['expires_at'])!,
    secondsRemaining: json['seconds_remaining'] as int,
    revokedReason: json['revoked_reason'] as String?,
  );

  final String id;
  final String familyId;
  final String? recipientName;
  final Scope scope;
  final String permissionType;
  final String purposeCode;
  final String status;
  final DateTime expiresAt;
  final int secondsRemaining;
  final String? revokedReason;
}

class SharedDocument {
  const SharedDocument(
    this.shareId,
    this.familyId,
    this.mediaType,
    this.sharedAt,
    this.expiresAt,
  );
  factory SharedDocument.fromJson(Map<String, dynamic> json) => SharedDocument(
    json['share_id'] as String,
    json['family_id'] as String,
    json['media_type'] as String,
    _date(json['created_at'])!,
    _date(json['expires_at'])!,
  );
  final String shareId;
  final String familyId;
  final String mediaType;
  final DateTime sharedAt;
  final DateTime expiresAt;
}

/// GET /partner/shares/{id}: everything needed to decrypt, except the key.
class ShareMeta {
  const ShareMeta({
    required this.shareId,
    required this.familyId,
    required this.mediaType,
    required this.manifest,
    required this.nonce,
    required this.sha256,
    required this.inlineCiphertext,
    required this.ciphertextUrl,
    required this.downloadAllowed,
    required this.expiresAt,
  });

  factory ShareMeta.fromJson(Map<String, dynamic> json) {
    final content = json['content'] as Map<String, dynamic>;
    return ShareMeta(
      shareId: json['share_id'] as String,
      familyId: json['family_id'] as String,
      mediaType: json['media_type'] as String,
      manifest: (json['manifest'] as Map<String, dynamic>?) ?? const {},
      nonce: content['nonce'] as String?,
      sha256: content['sha256'] as String?,
      inlineCiphertext: json['inline_ciphertext'] as String?,
      ciphertextUrl: json['ciphertext_url'] as String?,
      downloadAllowed: json['download_allowed'] as bool,
      expiresAt: _date(json['expires_at'])!,
    );
  }

  final String shareId;
  final String familyId;
  final String mediaType;
  final Map<String, dynamic> manifest;
  final String? nonce;
  final String? sha256;
  final String? inlineCiphertext;
  final String? ciphertextUrl;
  final bool downloadAllowed;
  final DateTime expiresAt;
}

class SharingApi {
  SharingApi(this._client);
  final ApiClient _client;

  Future<ConsentRequest> requestConsent({
    required String idempotencyKey,
    required String familyId,
    required List<ConsentItemDraft> items,
    required String purposeCode,
    required String durationType,
    required List<String> recipients,
    String? purposeDetail,
    DateTime? customExpiresAt,
  }) async {
    final result = await _client.request(
      'POST',
      '/permissions/request',
      headers: {'Idempotency-Key': idempotencyKey},
      body: {
        'family_id': familyId,
        'items': [for (final i in items) i.toJson()],
        'purpose_code': purposeCode,
        if (purposeDetail != null && purposeDetail.isNotEmpty)
          'purpose_detail': purposeDetail,
        'duration_type': durationType,
        if (customExpiresAt != null)
          'expires_at': customExpiresAt.toUtc().toIso8601String(),
        'recipients': recipients,
      },
    );
    return ConsentRequest.fromJson(result.json);
  }

  Future<List<ConsentRequest>> consentRequests({String? familyId}) async =>
      _list(
        (await _client.get(
          familyId == null
              ? '/permissions/requests'
              : '/permissions/requests?family_id=$familyId',
        ))['data'],
        ConsentRequest.fromJson,
      );

  Future<void> cancelConsent(String id) =>
      _client.post('/permissions/requests/$id/cancel');

  Future<List<Grant>> myGrants() async =>
      _list((await _client.get('/permissions/mine'))['data'], Grant.fromJson);

  Future<List<Grant>> register({String? status}) async => _list(
    (await _client.get(
      status == null ? '/permissions' : '/permissions?status=$status',
    ))['data'],
    Grant.fromJson,
  );

  Future<void> relinquish(String grantId) =>
      _client.post('/permissions/$grantId/relinquish');

  Future<List<SharedDocument>> sharedDocuments() async => _list(
    (await _client.get('/documents/shared'))['data'],
    SharedDocument.fromJson,
  );

  Future<ShareMeta> share(String id) async =>
      ShareMeta.fromJson(await _client.get('/shares/$id'));

  Future<WrappedShareKey> shareKey(String id, String keyId) async =>
      WrappedShareKey.fromJson(
        await _client.get('/shares/$id/key?key_id=$keyId'),
      );

  Future<void> report(String id, String event) =>
      _client.post('/shares/$id/events', body: {'event': event});
}

final sharingApiProvider = Provider<SharingApi>(
  (ref) => SharingApi(ref.watch(apiClientProvider)),
);
