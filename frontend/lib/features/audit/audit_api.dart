import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_client.dart';
import 'package:tijori_partner/core/api/browser_stub.dart'
    if (dart.library.js_interop) 'package:tijori_partner/core/api/browser_web.dart'
    as browser;

class AuditRow {
  const AuditRow({
    required this.id,
    required this.occurredAt,
    required this.eventType,
    required this.actorType,
    required this.actorName,
    required this.actorRoles,
    required this.familyName,
    required this.familyId,
    required this.result,
    required this.purposeCode,
    required this.ipPrefix,
  });

  factory AuditRow.fromJson(Map<String, dynamic> json) {
    final actor = json['actor'] as Map<String, dynamic>;
    final family = json['family'] as Map<String, dynamic>?;
    return AuditRow(
      id: json['event_id'] as String,
      occurredAt: DateTime.parse(json['occurred_at'] as String).toLocal(),
      eventType: json['event_type'] as String,
      actorType: actor['type'] as String,
      actorName: actor['name'] as String?,
      actorRoles: [for (final r in actor['roles'] as List<dynamic>) '$r'],
      familyName: family?['display_name'] as String?,
      familyId: family?['id'] as String?,
      result: json['result'] as String,
      purposeCode: json['purpose_code'] as String?,
      ipPrefix: json['ip_prefix'] as String?,
    );
  }

  final String id;
  final DateTime occurredAt;
  final String eventType;
  final String actorType;
  final String? actorName;
  final List<String> actorRoles;
  final String? familyName;
  final String? familyId;
  final String result;
  final String? purposeCode;
  final String? ipPrefix;

  String get actorLabel => switch (actorType) {
    'PARTNER_USER' => actorName ?? 'Former member',
    'ADMIN' => 'Tijori',
    'CUSTOMER' => 'The family',
    'SYSTEM' => 'System',
    _ => 'Unknown',
  };
}

class AuditFilters {
  const AuditFilters({this.from, this.to, this.action, this.result});
  final DateTime? from;
  final DateTime? to;
  final String? action;
  final String? result;

  Map<String, String> get query => {
    if (from != null) 'from': from!.toUtc().toIso8601String(),
    if (to != null) 'to': to!.toUtc().toIso8601String(),
    'action': ?action,
    'result': ?result,
  };

  Map<String, Object?> get body => query;
}

class AuditPage {
  const AuditPage(this.rows, this.nextCursor);
  final List<AuditRow> rows;
  final String? nextCursor;
}

class AuditExport {
  const AuditExport(this.id, this.status, this.rowCount, this.downloadUrl);
  factory AuditExport.fromJson(Map<String, dynamic> json) => AuditExport(
    json['id'] as String,
    json['status'] as String,
    json['row_count'] as int?,
    json['download_url'] as String?,
  );
  final String id;

  /// PENDING, READY or FAILED.
  final String status;
  final int? rowCount;
  final String? downloadUrl;
}

class AuditApi {
  AuditApi(this._client);
  final ApiClient _client;

  Future<AuditPage> search(AuditFilters filters, {String? cursor}) async {
    final query = {...filters.query, 'cursor': ?cursor};
    final qs = query.isEmpty ? '' : '?${Uri(queryParameters: query).query}';
    final body = await _client.get('/audit$qs');
    return AuditPage(
      [
        for (final r in body['data'] as List<dynamic>)
          AuditRow.fromJson(r as Map<String, dynamic>),
      ],
      (body['page'] as Map<String, dynamic>)['next_cursor'] as String?,
    );
  }

  Future<AuditExport> requestExport(AuditFilters filters) async =>
      AuditExport.fromJson(
        await _client.post('/audit/exports', body: filters.body),
      );

  Future<AuditExport> export(String id) async =>
      AuditExport.fromJson(await _client.get('/audit/exports/$id'));
}

final auditApiProvider = Provider<AuditApi>(
  (ref) => AuditApi(ref.watch(apiClientProvider)),
);

/// Opens a ready export's presigned link. Overridable in tests.
final downloadOpenerProvider = Provider<void Function(String url)>(
  (ref) => browser.openDownload,
);
