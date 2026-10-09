import 'dart:math';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_client.dart';

class RoleGrant {
  const RoleGrant({
    required this.roleCode,
    required this.scopeType,
    this.roleName,
    this.scopeId,
  });

  factory RoleGrant.fromJson(Map<String, dynamic> json) => RoleGrant(
    roleCode: json['role_code'] as String,
    roleName: json['role_name'] as String?,
    scopeType: json['scope_type'] as String,
    scopeId: json['scope_id'] as String?,
  );

  final String roleCode;
  final String? roleName;
  final String scopeType;
  final String? scopeId;

  Map<String, dynamic> toJson() => {
    'role_code': roleCode,
    'scope_type': scopeType,
    'scope_id': ?scopeId,
  };
}

class TeamMember {
  const TeamMember({
    required this.id,
    required this.email,
    required this.fullName,
    required this.status,
    required this.roles,
    required this.mfaEnrolled,
    required this.keyStatus,
    required this.teams,
    required this.version,
  });

  factory TeamMember.fromJson(Map<String, dynamic> json) => TeamMember(
    id: json['id'] as String,
    email: json['email'] as String,
    fullName: json['full_name'] as String,
    status: json['status'] as String,
    roles: [
      for (final r in json['roles'] as List<dynamic>)
        RoleGrant.fromJson(r as Map<String, dynamic>),
    ],
    mfaEnrolled: json['mfa_enrolled'] as bool,
    keyStatus: json['key_status'] as String,
    teams: [for (final t in json['teams'] as List<dynamic>) '$t'],
    version: json['version'] as int,
  );

  final String id;
  final String email;
  final String fullName;
  final String status;
  final List<RoleGrant> roles;
  final bool mfaEnrolled;
  final String keyStatus;
  final List<String> teams;
  final int version;
}

class RoleInfo {
  const RoleInfo({
    required this.code,
    required this.name,
    required this.defaultScope,
    required this.capabilities,
    required this.assignable,
  });

  factory RoleInfo.fromJson(Map<String, dynamic> json) => RoleInfo(
    code: json['code'] as String,
    name: json['name'] as String,
    defaultScope: json['default_scope_type'] as String,
    capabilities: [for (final c in json['capabilities'] as List<dynamic>) '$c'],
    assignable: json['assignable'] as bool,
  );

  final String code;
  final String name;
  final String defaultScope;
  final List<String> capabilities;
  final bool assignable;
}

class Branch {
  const Branch({
    required this.id,
    required this.name,
    required this.city,
    required this.archived,
    required this.version,
  });

  factory Branch.fromJson(Map<String, dynamic> json) => Branch(
    id: json['id'] as String,
    name: json['name'] as String,
    city: json['city'] as String?,
    archived: json['archived'] as bool,
    version: json['version'] as int,
  );

  final String id;
  final String name;
  final String? city;
  final bool archived;
  final int version;
}

class TeamInfo {
  const TeamInfo({
    required this.id,
    required this.name,
    required this.branchId,
    required this.archived,
    required this.memberCount,
    required this.version,
  });

  factory TeamInfo.fromJson(Map<String, dynamic> json) => TeamInfo(
    id: json['id'] as String,
    name: json['name'] as String,
    branchId: json['branch_id'] as String?,
    archived: json['archived'] as bool,
    memberCount: json['member_count'] as int,
    version: json['version'] as int,
  );

  final String id;
  final String name;
  final String? branchId;
  final bool archived;
  final int memberCount;
  final int version;
}

class DeviceKeyInfo {
  const DeviceKeyInfo({
    required this.id,
    required this.deviceLabel,
    required this.fingerprint,
    required this.status,
    required this.endorsement,
    required this.createdAt,
    required this.currentDevice,
  });

  factory DeviceKeyInfo.fromJson(Map<String, dynamic> json) => DeviceKeyInfo(
    id: json['id'] as String,
    deviceLabel: json['device_label'] as String? ?? 'Unknown device',
    fingerprint: json['fingerprint'] as String,
    status: json['status'] as String,
    endorsement: json['endorsement_type'] as String,
    createdAt: DateTime.parse(json['created_at'] as String).toLocal(),
    currentDevice: json['current_device'] as bool,
  );

  final String id;
  final String deviceLabel;
  final String fingerprint;
  final String status;
  final String endorsement;
  final DateTime createdAt;
  final bool currentDevice;
}

String _etag(int version) => '"$version"';

/// A random Idempotency-Key for one user action (design §13.1). Retrying the
/// same action reuses it, so a double click cannot invite someone twice.
String newIdempotencyKey() {
  final random = Random.secure();
  return List.generate(
    24,
    (_) => random.nextInt(256).toRadixString(16).padLeft(2, '0'),
  ).join();
}

class OrgApi {
  OrgApi(this._api);
  final ApiClient _api;

  Future<List<TeamMember>> team() async => [
    for (final m in (await _api.get('/team'))['data'] as List<dynamic>)
      TeamMember.fromJson(m as Map<String, dynamic>),
  ];

  Future<List<RoleInfo>> roles() async => [
    for (final r in (await _api.get('/roles'))['data'] as List<dynamic>)
      RoleInfo.fromJson(r as Map<String, dynamic>),
  ];

  Future<TeamMember> invite({
    required String email,
    required String fullName,
    required List<RoleGrant> roles,
    required String idempotencyKey,
  }) async => TeamMember.fromJson(
    (await _api.request(
      'POST',
      '/team/invitations',
      body: {
        'email': email,
        'full_name': fullName,
        'roles': [for (final r in roles) r.toJson()],
      },
      headers: {'Idempotency-Key': idempotencyKey},
    )).json,
  );

  Future<TeamMember> setRoles(String userId, List<RoleGrant> roles) async =>
      TeamMember.fromJson(
        (await _api.request(
          'PUT',
          '/team/$userId/roles',
          body: {
            'roles': [for (final r in roles) r.toJson()],
          },
        )).json,
      );

  Future<TeamMember> setStatus(TeamMember member, String status) async =>
      TeamMember.fromJson(
        (await _api.request(
          'PATCH',
          '/team/${member.id}',
          body: {'status': status},
          headers: {'If-Match': _etag(member.version)},
        )).json,
      );

  /// Offboards [userId] with a reassignment plan (T-125). The server answers
  /// BLOCKED, changing nothing, until the plan covers all of their work.
  Future<OffboardResult> offboard(
    String userId, {
    Map<String, String> families = const {},
    Map<String, String> requests = const {},
    Map<String, String> tasks = const {},
    String? reason,
  }) async => OffboardResult.fromJson(
    await _api.post(
      '/team/$userId/offboard',
      body: {
        'reassignments': {
          'families': [
            for (final e in families.entries)
              {'family_link_id': e.key, 'to_user_id': e.value},
          ],
          'requests': [
            for (final e in requests.entries)
              {'request_id': e.key, 'to_user_id': e.value},
          ],
          'tasks': [
            for (final e in tasks.entries)
              {'task_id': e.key, 'to_user_id': e.value},
          ],
        },
        'reason': ?reason,
      },
    ),
  );

  Future<List<DeviceKeyInfo>> memberKeys(String userId) async => [
    for (final k in (await _api.get('/team/$userId/keys'))['data'] as List)
      DeviceKeyInfo.fromJson(k as Map<String, dynamic>),
  ];

  Future<void> attestKey(String userId, String keyId) =>
      _api.post('/team/$userId/keys/$keyId/attest');

  Future<List<Branch>> branches() async => [
    for (final b
        in (await _api.get('/organisation/branches'))['data'] as List<dynamic>)
      Branch.fromJson(b as Map<String, dynamic>),
  ];

  Future<void> createBranch(String name, {String? city}) => _api.post(
    '/organisation/branches',
    body: {'name': name, 'city': ?city},
  );

  Future<void> updateBranch(Branch branch, Map<String, dynamic> changes) =>
      _api.request(
        'PATCH',
        '/organisation/branches/${branch.id}',
        body: changes,
        headers: {'If-Match': _etag(branch.version)},
      );

  Future<List<TeamInfo>> teams() async => [
    for (final t
        in (await _api.get('/organisation/teams'))['data'] as List<dynamic>)
      TeamInfo.fromJson(t as Map<String, dynamic>),
  ];

  Future<void> createTeam(String name, {String? branchId}) => _api.post(
    '/organisation/teams',
    body: {'name': name, 'branch_id': ?branchId},
  );

  Future<void> updateTeam(TeamInfo team, Map<String, dynamic> changes) =>
      _api.request(
        'PATCH',
        '/organisation/teams/${team.id}',
        body: changes,
        headers: {'If-Match': _etag(team.version)},
      );

  Future<void> addTeamMember(String teamId, String userId) => _api.post(
    '/organisation/teams/$teamId/members',
    body: {'user_id': userId},
  );
}

final orgApiProvider = Provider<OrgApi>(
  (ref) => OrgApi(ref.watch(apiClientProvider)),
);

/// One piece of work that still needs a new owner before offboarding.
class Unresolved {
  const Unresolved(this.type, this.id, this.reason);
  factory Unresolved.fromJson(Map<String, dynamic> json) => Unresolved(
    json['type'] as String,
    json['id'] as String,
    json['reason'] as String,
  );

  /// FAMILY, REQUEST or TASK.
  final String type;
  final String id;
  final String reason;
}

class OffboardResult {
  const OffboardResult(this.status, this.unresolved, this.followUp);
  factory OffboardResult.fromJson(Map<String, dynamic> json) => OffboardResult(
    json['status'] as String,
    [
      for (final u in json['unresolved'] as List<dynamic>)
        Unresolved.fromJson(u as Map<String, dynamic>),
    ],
    [
      for (final f in json['follow_up'] as List<dynamic>)
        (
          (f as Map<String, dynamic>)['family_id'] as String,
          f['replacement_user_id'] as String,
        ),
    ],
  );

  /// COMPLETED or BLOCKED.
  final String status;
  final List<Unresolved> unresolved;

  /// Families whose access was withdrawn, with who took them over: offer
  /// each a new consent request (the family must approve).
  final List<(String, String)> followUp;
}
