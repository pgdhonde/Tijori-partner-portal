import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_client.dart';
import 'package:tijori_partner/features/organisation/org_api.dart';

DateTime? _date(Object? value) =>
    value == null ? null : DateTime.parse(value as String).toLocal();

/// Onboarding stage codes (backend `checklists.service.STAGES`) as text.
const onboardingStageLabels = <String, String>{
  'INVITED': 'Invited',
  'ACCOUNT_CREATED': 'Account created',
  'CONTACT_VERIFIED': 'Contacts verified',
  'MEMBERS_ADDED': 'Members added',
  'TRUSTED_CONTACT_ADDED': 'Trusted contact added',
  'SHARING_REVIEWED': 'Sharing reviewed',
  'COMPLETE': 'Onboarding complete',
};

class AdvisorRef {
  const AdvisorRef(this.id, this.name);
  factory AdvisorRef.fromJson(Map<String, dynamic> json) =>
      AdvisorRef(json['id'] as String, json['name'] as String);
  final String id;
  final String name;
}

/// One row of the family list (REQ-FAM-001). Fields the family did not share
/// are null and named in [redacted].
class FamilyRow {
  const FamilyRow({
    required this.id,
    required this.displayName,
    required this.primaryContact,
    required this.plan,
    required this.city,
    required this.advisor,
    required this.readiness,
    required this.onboardingStatus,
    required this.openTasks,
    required this.missingInformation,
    required this.lastInteraction,
    required this.nextActionCode,
    required this.permissionStatus,
    required this.redacted,
  });

  factory FamilyRow.fromJson(Map<String, dynamic> json) => FamilyRow(
    id: json['id'] as String,
    displayName: json['display_name'] as String,
    primaryContact: json['primary_contact'] as String?,
    plan: json['plan'] as String?,
    city: json['city'] as String?,
    advisor: json['assigned_advisor'] == null
        ? null
        : AdvisorRef.fromJson(json['assigned_advisor'] as Map<String, dynamic>),
    readiness: json['readiness_score'] as int?,
    onboardingStatus: json['onboarding_status'] as String?,
    openTasks: json['open_tasks'] as int,
    missingInformation: json['missing_information_count'] as int,
    lastInteraction: _date(json['last_interaction_at'])!,
    nextActionCode:
        (json['next_action'] as Map<String, dynamic>?)?['code'] as String?,
    permissionStatus: json['permission_status'] as String,
    redacted: {for (final r in json['redacted'] as List<dynamic>) '$r'},
  );

  final String id;
  final String displayName;
  final String? primaryContact;
  final String? plan;
  final String? city;
  final AdvisorRef? advisor;
  final int? readiness;
  final String? onboardingStatus;
  final int openTasks;
  final int missingInformation;
  final DateTime lastInteraction;
  final String? nextActionCode;
  final String permissionStatus;
  final Set<String> redacted;
}

class FamilyPage {
  const FamilyPage(this.rows, this.nextCursor);
  final List<FamilyRow> rows;
  final String? nextCursor;
}

/// Server-side filters (REQ-FAM-002). They narrow what the user may see;
/// they never widen it.
class FamilyFilters {
  const FamilyFilters({
    this.q,
    this.readinessGte,
    this.readinessLte,
    this.stage,
    this.city,
  });

  factory FamilyFilters.fromJson(Map<String, dynamic> json) => FamilyFilters(
    q: json['q'] as String?,
    readinessGte: json['readiness_gte'] as int?,
    readinessLte: json['readiness_lte'] as int?,
    stage: json['onboarding_stage'] as String?,
    city: json['city'] as String?,
  );

  final String? q;
  final int? readinessGte;
  final int? readinessLte;
  final String? stage;
  final String? city;

  bool get isEmpty => toJson().isEmpty;

  /// Query parameters, and also what a saved preset stores: filter values
  /// only, never family data.
  Map<String, dynamic> toJson() => {
    if (q != null && q!.trim().length >= 2) 'q': q!.trim(),
    'readiness_gte': ?readinessGte,
    'readiness_lte': ?readinessLte,
    'onboarding_stage': ?stage,
    if (city != null && city!.trim().isNotEmpty) 'city': city!.trim(),
  };
}

class FamilySummary {
  const FamilySummary({
    required this.id,
    required this.displayName,
    required this.primaryContact,
    required this.membersCount,
    required this.readiness,
    required this.categoriesCompleted,
    required this.onboardingStatus,
    required this.openRequests,
    required this.activePermissions,
    required this.advisor,
    required this.since,
    required this.scope,
    required this.branchId,
    required this.redacted,
  });

  factory FamilySummary.fromJson(Map<String, dynamic> json) {
    final link = json['link'] as Map<String, dynamic>;
    return FamilySummary(
      id: json['id'] as String,
      displayName: json['display_name'] as String,
      primaryContact: json['primary_contact'] as String?,
      membersCount: json['members_count'] as int?,
      readiness: json['readiness_score'] as int?,
      categoriesCompleted: [
        for (final c in json['categories_completed'] as List<dynamic>? ?? [])
          '$c',
      ],
      onboardingStatus: json['onboarding_status'] as String?,
      openRequests: json['open_requests'] as int,
      activePermissions: json['active_permissions'] as int,
      advisor: json['assigned_advisor'] == null
          ? null
          : AdvisorRef.fromJson(
              json['assigned_advisor'] as Map<String, dynamic>,
            ),
      since: _date(link['since']),
      scope: {
        for (final e in (link['summary_scope'] as Map<String, dynamic>).entries)
          e.key: e.value as bool,
      },
      branchId: link['branch_id'] as String?,
      redacted: {for (final r in json['redacted'] as List<dynamic>) '$r'},
    );
  }

  final String id;
  final String displayName;
  final String? primaryContact;
  final int? membersCount;
  final int? readiness;
  final List<String> categoriesCompleted;
  final String? onboardingStatus;
  final int openRequests;
  final int activePermissions;
  final AdvisorRef? advisor;
  final DateTime? since;
  final Map<String, bool> scope;
  final String? branchId;
  final Set<String> redacted;
}

class MissingItem {
  const MissingItem(this.code, this.label, this.kind);
  final String code;
  final String label;
  final String kind;
}

class ReadinessCategory {
  const ReadinessCategory(this.code, this.label, this.score, this.missing);
  final String code;
  final String label;
  final int score;
  final List<MissingItem> missing;
}

class Readiness {
  const Readiness({
    required this.status,
    this.overall,
    this.computedAt,
    this.dimensions = const {},
    this.categories = const [],
  });

  factory Readiness.fromJson(Map<String, dynamic> json) => Readiness(
    status: json['status'] as String,
    overall: json['overall'] as int?,
    computedAt: _date(json['computed_at']),
    dimensions: {
      for (final e
          in (json['dimensions'] as Map<String, dynamic>? ?? {}).entries)
        if (e.value != null) e.key: e.value as int,
    },
    categories: [
      for (final c in json['categories'] as List<dynamic>)
        ReadinessCategory(
          (c as Map<String, dynamic>)['code'] as String,
          c['label'] as String,
          c['score'] as int,
          [
            for (final m in c['missing'] as List<dynamic>)
              MissingItem(
                (m as Map<String, dynamic>)['item_code'] as String,
                m['label'] as String,
                m['kind'] as String,
              ),
          ],
        ),
    ],
  );

  /// AVAILABLE, NOT_SHARED (the family keeps readiness private) or
  /// NOT_YET_COMPUTED.
  final String status;
  final int? overall;
  final DateTime? computedAt;
  final Map<String, int> dimensions;
  final List<ReadinessCategory> categories;
}

class ChecklistComment {
  const ChecklistComment(this.body, this.createdAt);
  final String body;
  final DateTime createdAt;
}

class ChecklistItem {
  const ChecklistItem({
    required this.id,
    required this.code,
    required this.label,
    required this.source,
    required this.status,
    required this.dueAt,
    required this.assignedTo,
    required this.canRemindAfter,
    required this.comments,
  });

  factory ChecklistItem.fromJson(Map<String, dynamic> json) => ChecklistItem(
    id: json['id'] as String,
    code: json['item_code'] as String,
    label: json['label'] as String,
    source: json['source'] as String,
    status: json['status'] as String,
    dueAt: _date(json['due_at']),
    assignedTo: json['assigned_to'] as String?,
    canRemindAfter: _date(json['can_remind_after']),
    comments: [
      for (final c in json['comments'] as List<dynamic>)
        ChecklistComment(
          (c as Map<String, dynamic>)['body'] as String,
          _date(c['created_at'])!,
        ),
    ],
  );

  final String id;
  final String code;
  final String label;

  /// SYSTEM_SIGNAL items are completed by the family in the Tijori app only.
  final String source;
  final String status;
  final DateTime? dueAt;
  final String? assignedTo;
  final DateTime? canRemindAfter;
  final List<ChecklistComment> comments;

  bool get familyStep => source == 'SYSTEM_SIGNAL';
}

class ActivityEntry {
  const ActivityEntry(this.label, this.at, this.actor);
  final String label;
  final DateTime at;
  final String? actor;
}

class Invitation {
  const Invitation({
    required this.id,
    required this.displayName,
    required this.contact,
    required this.status,
    required this.expiresAt,
  });

  factory Invitation.fromJson(Map<String, dynamic> json) => Invitation(
    id: json['id'] as String,
    displayName: json['display_name'] as String?,
    contact: json['contact'] as String?,
    status: json['status'] as String,
    expiresAt: _date(json['expires_at']),
  );

  final String id;
  final String? displayName;
  final String? contact;
  final String status;
  final DateTime? expiresAt;
}

class FamiliesApi {
  FamiliesApi(this._api);
  final ApiClient _api;

  Future<FamilyPage> list({
    FamilyFilters filters = const FamilyFilters(),
    String sort = '-last_interaction_at',
    String? cursor,
    int limit = 25,
  }) async {
    final query = Uri(
      queryParameters: {
        for (final e in filters.toJson().entries) e.key: '${e.value}',
        'sort': sort,
        'limit': '$limit',
        'cursor': ?cursor,
      },
    ).query;
    final body = await _api.get('/families?$query');
    return FamilyPage(
      [
        for (final r in body['data'] as List<dynamic>)
          FamilyRow.fromJson(r as Map<String, dynamic>),
      ],
      (body['page'] as Map<String, dynamic>)['next_cursor'] as String?,
    );
  }

  Future<FamilySummary> summary(String id) async =>
      FamilySummary.fromJson(await _api.get('/families/$id'));

  Future<Readiness> readiness(String id) async =>
      Readiness.fromJson(await _api.get('/readiness/$id'));

  Future<List<ChecklistItem>> checklist(String id) async => [
    for (final i
        in (await _api.get('/families/$id/checklist'))['items'] as List)
      ChecklistItem.fromJson(i as Map<String, dynamic>),
  ];

  Future<void> updateItem(
    String familyId,
    String itemId,
    Map<String, Object?> changes,
  ) => _api.request(
    'PATCH',
    '/families/$familyId/checklist/items/$itemId',
    body: changes,
  );

  Future<void> remind(String familyId, String itemId) =>
      _api.post('/families/$familyId/checklist/items/$itemId/remind');

  Future<void> comment(String familyId, String itemId, String body) =>
      _api.post(
        '/families/$familyId/checklist/items/$itemId/comments',
        body: {
          'body': body,
        },
      );

  Future<(List<ActivityEntry>, String?)> activity(
    String id, {
    String? cursor,
  }) async {
    final body = await _api.get(
      '/families/$id/activity${cursor == null ? '' : '?cursor=$cursor'}',
    );
    return (
      [
        for (final a in body['data'] as List<dynamic>)
          ActivityEntry(
            (a as Map<String, dynamic>)['label'] as String,
            _date(a['occurred_at'])!,
            a['actor_name'] as String?,
          ),
      ],
      (body['page'] as Map<String, dynamic>)['next_cursor'] as String?,
    );
  }

  Future<FamilySummary> assignAdvisor(String id, String? advisorId) async =>
      FamilySummary.fromJson(
        (await _api.request(
          'PUT',
          '/families/$id/assignment',
          body: {'advisor_id': advisorId},
        )).json,
      );

  Future<List<Invitation>> invitations() async => [
    for (final i
        in (await _api.get('/families/invitations'))['data'] as List<dynamic>)
      Invitation.fromJson(i as Map<String, dynamic>),
  ];

  Future<Invitation> invite({
    required String displayName,
    required String idempotencyKey,
    String? email,
    String? phone,
    String? message,
  }) async => Invitation.fromJson(
    (await _api.request(
      'POST',
      '/families/invitations',
      body: {
        'display_name': displayName,
        'email': ?email,
        'phone': ?phone,
        'message': ?message,
        'purpose_code': 'ONBOARDING_SUPPORT',
      },
      headers: {'Idempotency-Key': idempotencyKey},
    )).json,
  );

  Future<void> cancelInvitation(String id) =>
      _api.post('/families/invitations/$id/cancel');
}

final familiesApiProvider = Provider<FamiliesApi>(
  (ref) => FamiliesApi(ref.watch(apiClientProvider)),
);

/// Re-exported for the invite dialog.
String newInvitationKey() => newIdempotencyKey();
