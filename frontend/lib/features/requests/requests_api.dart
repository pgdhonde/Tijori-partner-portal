import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_client.dart';

DateTime? _date(Object? value) =>
    value == null ? null : DateTime.parse(value as String).toLocal();

List<T> _list<T>(Object? json, T Function(Map<String, dynamic>) decode) => [
  for (final e in json! as List<dynamic>) decode(e as Map<String, dynamic>),
];

/// One code from Tijori's category schema. Labels come from the schema,
/// never from families (REQ-IREQ-007).
class CatalogEntry {
  const CatalogEntry(this.code, this.label, this.categoryCode);
  factory CatalogEntry.fromJson(Map<String, dynamic> json) => CatalogEntry(
    json['code'] as String,
    json['label'] as String,
    json['category_code'] as String,
  );
  final String code;
  final String label;
  final String categoryCode;
}

class Purpose {
  const Purpose(this.code, this.label, this.description, this.maxDays);
  factory Purpose.fromJson(Map<String, dynamic> json) => Purpose(
    json['code'] as String,
    json['label'] as String,
    json['description'] as String,
    json['max_duration_days'] as int,
  );
  final String code;
  final String label;
  final String description;
  final int maxDays;
}

/// What the composers may offer (GET /partner/catalog).
class Catalog {
  const Catalog({
    required this.categories,
    required this.fields,
    required this.documentTypes,
    required this.purposes,
  });

  factory Catalog.fromJson(Map<String, dynamic> json) => Catalog(
    categories: {
      for (final c in json['categories'] as List<dynamic>)
        (c as Map<String, dynamic>)['code'] as String: c['label'] as String,
    },
    fields: _list(json['fields'], CatalogEntry.fromJson),
    documentTypes: _list(json['document_types'], CatalogEntry.fromJson),
    purposes: _list(json['purposes'], Purpose.fromJson),
  );

  final Map<String, String> categories;
  final List<CatalogEntry> fields;
  final List<CatalogEntry> documentTypes;
  final List<Purpose> purposes;

  List<CatalogEntry> fieldsIn(String category) =>
      fields.where((f) => f.categoryCode == category).toList();
  List<CatalogEntry> documentsIn(String category) =>
      documentTypes.where((d) => d.categoryCode == category).toList();
}

class RequestSummary {
  const RequestSummary({
    required this.id,
    required this.number,
    required this.familyId,
    required this.kind,
    required this.categoryCode,
    required this.status,
    required this.priority,
    required this.dueAt,
    required this.itemsTotal,
    required this.itemsDone,
  });

  factory RequestSummary.fromJson(Map<String, dynamic> json) => RequestSummary(
    id: json['id'] as String,
    number: json['request_no'] as String,
    familyId: json['family_id'] as String,
    kind: json['kind'] as String,
    categoryCode: json['category_code'] as String,
    status: json['status'] as String,
    priority: json['priority'] as String,
    dueAt: _date(json['due_at'])!,
    itemsTotal: json['items_total'] as int,
    itemsDone: json['items_done'] as int,
  );

  final String id;
  final String number;
  final String familyId;
  final String kind;
  final String categoryCode;
  final String status;
  final String priority;
  final DateTime dueAt;
  final int itemsTotal;
  final int itemsDone;
}

class RequestItem {
  const RequestItem({
    required this.id,
    required this.kind,
    required this.label,
    required this.status,
    required this.shareIds,
    this.fieldCode,
    this.documentType,
    this.periodFrom,
    this.periodTo,
    this.formats = const [],
  });

  factory RequestItem.fromJson(Map<String, dynamic> json) {
    final doc = json['document'] as Map<String, dynamic>?;
    return RequestItem(
      id: json['id'] as String,
      kind: json['kind'] as String,
      label: json['label'] as String,
      status: json['status'] as String,
      fieldCode: json['field_code'] as String?,
      documentType: doc?['document_type_code'] as String?,
      periodFrom: doc?['period_from'] as String?,
      periodTo: doc?['period_to'] as String?,
      formats: [for (final f in doc?['accepted_formats'] as List? ?? []) '$f'],
      shareIds: [
        for (final r in json['responses'] as List<dynamic>)
          (r as Map<String, dynamic>)['share_id'] as String,
      ],
    );
  }

  final String id;
  final String kind;
  final String label;
  final String status;
  final String? fieldCode;
  final String? documentType;
  final String? periodFrom;
  final String? periodTo;
  final List<String> formats;
  final List<String> shareIds;
}

class RequestComment {
  const RequestComment(this.authorType, this.authorName, this.body, this.at);
  factory RequestComment.fromJson(Map<String, dynamic> json) => RequestComment(
    json['author_type'] as String,
    json['author_name'] as String?,
    json['body'] as String,
    _date(json['created_at'])!,
  );
  final String authorType;
  final String? authorName;
  final String body;
  final DateTime at;
}

class RequestDetail {
  const RequestDetail({
    required this.id,
    required this.number,
    required this.familyId,
    required this.kind,
    required this.categoryCode,
    required this.purposeCode,
    required this.purposeDetail,
    required this.status,
    required this.priority,
    required this.dueAt,
    required this.message,
    required this.consentRequestId,
    required this.version,
    required this.items,
    required this.comments,
  });

  factory RequestDetail.fromJson(Map<String, dynamic> json) => RequestDetail(
    id: json['id'] as String,
    number: json['request_no'] as String,
    familyId: json['family_id'] as String,
    kind: json['kind'] as String,
    categoryCode: json['category_code'] as String,
    purposeCode: json['purpose_code'] as String,
    purposeDetail: json['purpose_detail'] as String?,
    status: json['status'] as String,
    priority: json['priority'] as String,
    dueAt: _date(json['due_at'])!,
    message: json['message'] as String?,
    consentRequestId: json['consent_request_id'] as String?,
    version: json['version'] as int,
    items: _list(json['items'], RequestItem.fromJson),
    comments: _list(json['comments'], RequestComment.fromJson),
  );

  final String id;
  final String number;
  final String familyId;
  final String kind;
  final String categoryCode;
  final String purposeCode;
  final String? purposeDetail;
  final String status;
  final String priority;
  final DateTime dueAt;

  /// Plain text from a partner user; always rendered as text (REQ-IREQ-009).
  final String? message;
  final String? consentRequestId;
  final int version;
  final List<RequestItem> items;
  final List<RequestComment> comments;

  bool get isTerminal => status == 'CLOSED' || status == 'CANCELLED';
}

/// A requested item in the composer.
sealed class RequestItemDraft {
  const RequestItemDraft();
  Map<String, dynamic> toJson();
}

class FieldItemDraft extends RequestItemDraft {
  const FieldItemDraft(this.fieldCode);
  final String fieldCode;
  @override
  Map<String, dynamic> toJson() => {'kind': 'FIELD', 'field_code': fieldCode};
}

class DocumentItemDraft extends RequestItemDraft {
  const DocumentItemDraft(this.documentType, {this.formats = const ['PDF']});
  final String documentType;
  final List<String> formats;
  @override
  Map<String, dynamic> toJson() => {
    'kind': 'DOCUMENT',
    'document_type_code': documentType,
    'accepted_formats': formats,
  };
}

class RequestsApi {
  RequestsApi(this._client);
  final ApiClient _client;

  Future<Catalog> catalog() async =>
      Catalog.fromJson(await _client.get('/catalog'));

  Future<List<RequestSummary>> list({String? status, String? familyId}) async {
    final query = {'status': ?status, 'family_id': ?familyId};
    final qs = query.isEmpty ? '' : '?${Uri(queryParameters: query).query}';
    return _list(
      (await _client.get('/requests$qs'))['data'],
      RequestSummary.fromJson,
    );
  }

  Future<RequestDetail> get(String id) async =>
      RequestDetail.fromJson(await _client.get('/requests/$id'));

  Future<RequestDetail> create({
    required String idempotencyKey,
    required String familyId,
    required String categoryCode,
    required List<RequestItemDraft> items,
    required String purposeCode,
    required DateTime dueAt,
    required List<String> recipients,
    required String durationType,
    String priority = 'NORMAL',
    String? purposeDetail,
    String? message,
  }) async {
    final result = await _client.request(
      'POST',
      '/requests',
      headers: {'Idempotency-Key': idempotencyKey},
      body: {
        'family_id': familyId,
        'category_code': categoryCode,
        'items': [for (final i in items) i.toJson()],
        'purpose_code': purposeCode,
        if (purposeDetail != null && purposeDetail.isNotEmpty)
          'purpose_detail': purposeDetail,
        'due_at': dueAt.toUtc().toIso8601String(),
        'priority': priority,
        if (message != null && message.isNotEmpty) 'message': message,
        'consent': {
          'permission_types': ['VIEW'],
          'duration_type': durationType,
          'recipients': recipients,
        },
      },
    );
    return RequestDetail.fromJson(result.json);
  }

  Future<RequestDetail> _action(
    String id,
    String action, [
    Object? body,
  ]) async => RequestDetail.fromJson(
    await _client.post('/requests/$id/$action', body: body ?? const {}),
  );

  Future<RequestDetail> send(String id) => _action(id, 'send');
  Future<RequestDetail> cancel(String id) => _action(id, 'cancel');
  Future<RequestDetail> comment(String id, String body) =>
      _action(id, 'comments', {'body': body});

  /// [decisions]: item ID → ACCEPTED, NEEDS_CLARIFICATION or WAIVED;
  /// [comments] are required for NEEDS_CLARIFICATION.
  Future<RequestDetail> review(
    String id,
    Map<String, String> decisions, {
    Map<String, String> comments = const {},
  }) => _action(id, 'review', {
    'items': [
      for (final e in decisions.entries)
        {'item_id': e.key, 'decision': e.value, 'comment': ?comments[e.key]},
    ],
  });

  Future<RequestDetail> close(String id, int version) async {
    final result = await _client.request(
      'PATCH',
      '/requests/$id',
      headers: {'If-Match': '"$version"'},
      body: {'status': 'CLOSED'},
    );
    return RequestDetail.fromJson(result.json);
  }
}

final requestsApiProvider = Provider<RequestsApi>(
  (ref) => RequestsApi(ref.watch(apiClientProvider)),
);
