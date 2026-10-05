import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

/// In-memory stand-in for the partner API's auth endpoints, shaped exactly
/// like the real responses (design §13.4).
class FakePartnerApi {
  FakePartnerApi({
    this.hasMfa = true,
    this.orgStatus = 'ACTIVE',
    this.owner = false,
  });

  static const email = 'asha@firm.in';
  static const password = 'correct horse battery staple';
  static const totp = '123456';

  bool hasMfa;

  /// Organisation status in `/me` and `/onboarding` (M2 gating).
  String orgStatus;

  /// Signs in as an Owner (organisation capabilities) instead of an Advisor.
  bool owner;
  final Map<String, Map<String, dynamic>> sections = {
    for (final s in const [
      'organisation',
      'contacts',
      'professional',
      'locations',
      'commercial',
    ])
      s: <String, dynamic>{},
  };
  final Set<String> acceptedAgreements = {};
  final List<Map<String, dynamic>> team = [];
  final List<Map<String, dynamic>> stepUps = [];
  bool stepUpFresh = true;
  bool signedIn = false;
  String? csrfCookie;
  int refreshCalls = 0;
  bool refreshAllowed = true;
  bool expireNextAccess = false;
  final List<String> calls = [];
  final List<String> revoked = [];

  late final http.Client client = MockClient(_handle);

  String? readCookie(String name) => name == 'tj_csrf' ? csrfCookie : null;

  Future<http.Response> _handle(http.Request request) async {
    final path = request.url.path.replaceFirst('/api/v1/partner', '');
    calls.add('${request.method} $path');
    final body = request.body.isEmpty
        ? const <String, dynamic>{}
        : jsonDecode(request.body) as Map<String, dynamic>;
    final authed = request.headers['Authorization'] == 'Bearer access-1';

    final m2 = _m2(request.method, path, body, authed);
    if (m2 != null) return m2;
    switch ('${request.method} $path') {
      case 'POST /auth/login':
        if (body['email'] != email || body['password'] != password) {
          return _problem(401, 'AUTH_INVALID_CREDENTIALS');
        }
        if (!hasMfa) {
          csrfCookie = 'csrf-1';
          return _json({
            'mfa_required': false,
            'access_token': 'access-1',
            'mfa_enrolment_required': true,
          });
        }
        return _json({
          'mfa_required': true,
          'challenge_id': 'chl1.abc',
          'methods': ['RECOVERY_CODE', 'TOTP'],
        });
      case 'POST /auth/mfa/verify':
        if (body['code'] != totp) return _problem(401, 'AUTH_MFA_INVALID');
        signedIn = true;
        csrfCookie = 'csrf-1';
        return _json({
          'access_token': 'access-1',
          'token_type': 'Bearer',
          'expires_in': 600,
          'session_id': 'ses_current',
        });
      case 'POST /auth/refresh':
        refreshCalls++;
        if (!refreshAllowed || request.headers['X-CSRF-Token'] != 'csrf-1') {
          return _problem(401, 'AUTH_SESSION_EXPIRED');
        }
        return _json({
          'access_token': 'access-1',
          'token_type': 'Bearer',
          'expires_in': 600,
          'session_id': 'ses_current',
        });
      case 'POST /auth/logout':
        signedIn = false;
        csrfCookie = null;
        return http.Response('', 204);
      case 'POST /auth/mfa/totp/enroll':
        if (!authed) return _problem(401, 'AUTH_REQUIRED');
        return _json({
          'factor_id': 'mfa_01',
          'secret': 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP',
          'otpauth_uri': 'otpauth://totp/x',
        });
      case 'POST /auth/mfa/totp/confirm':
        if (body['code'] != totp) return _problem(401, 'AUTH_MFA_INVALID');
        hasMfa = true;
        signedIn = true;
        return _json({
          'recovery_codes': [for (var i = 0; i < 10; i++) 'CODE$i-XXXXX'],
        });
      case 'GET /me':
        if (expireNextAccess) {
          expireNextAccess = false;
          return _problem(401, 'AUTH_SESSION_EXPIRED');
        }
        if (!authed) return _problem(401, 'AUTH_REQUIRED');
        return _json(_me());
      case 'GET /auth/sessions':
        if (!authed) return _problem(401, 'AUTH_REQUIRED');
        return _json({
          'data': [
            _session('ses_current', current: true),
            if (!revoked.contains('ses_other')) _session('ses_other'),
          ],
        });
      case 'DELETE /auth/sessions/ses_other':
        revoked.add('ses_other');
        return http.Response('', 204);
    }
    return _problem(404, 'RESOURCE_NOT_FOUND');
  }

  // ------------------------------------------------------ M2 endpoints

  static const _ownerCapabilities = [
    'org.read',
    'org.update',
    'org.legal_identity.update',
    'org.agreement.accept',
    'user.read',
    'user.invite',
    'user.update',
    'role.assign',
    'branch.manage',
    'team.manage',
    'key.attest',
  ];

  http.Response? _m2(
    String method,
    String path,
    Map<String, dynamic> body,
    bool authed,
  ) {
    if (method == 'POST' && path == '/api/v1/public/partner-applications') {
      if (body['turnstile_token'] == 'bot') {
        return _problem(422, 'VALIDATION_FAILED', field: 'turnstile_token');
      }
      return _json({
        'status': 'RECEIVED',
        'message':
            'Thank you. If the details are valid, we will email the next '
            'steps.',
      }, status: 202);
    }
    if (method == 'POST' && path == '/auth/invitations/accept') {
      return body['token'] == 'et1.good'
          ? http.Response('', 204)
          : _problem(401, 'AUTH_TOKEN_INVALID');
    }
    if (method == 'POST' && path == '/auth/password/forgot') {
      return http.Response('', 202);
    }
    final protected =
        path.startsWith('/onboarding') ||
        path.startsWith('/agreements') ||
        path.startsWith('/team') ||
        path == '/roles' ||
        path.startsWith('/organisation') ||
        path.startsWith('/keys') ||
        path == '/auth/step-up';
    if (!protected) return null;
    if (!authed) return _problem(401, 'AUTH_REQUIRED');
    if (path == '/auth/step-up') {
      stepUps.add(body);
      if (body['code'] != totp) return _problem(401, 'AUTH_MFA_INVALID');
      stepUpFresh = true;
      return _json({'step_up_valid_until': '2026-10-05T10:05:00Z'});
    }
    switch ('$method $path') {
      case 'GET /onboarding':
        return _json(_onboarding());
      case 'POST /onboarding/submit':
        if (!_canSubmit()) {
          return _problem(
            422,
            'VALIDATION_FAILED',
            field: 'sections.organisation.pan',
          );
        }
        orgStatus = 'SUBMITTED';
        return _json(_onboarding());
      case 'GET /agreements':
        return _json({
          'data': [for (final a in _agreements) _agreementDoc(a)],
        });
      case 'GET /team':
        return _json({'data': team});
      case 'GET /roles':
        return _json({
          'data': [
            _role('PARTNER_OWNER', 'Owner', 'ORG', assignable: false),
            _role('ADVISOR', 'Advisor', 'ASSIGNED'),
            _role('VIEWER', 'Viewer', 'ASSIGNED'),
          ],
        });
      case 'POST /team/invitations':
        if (!stepUpFresh && (body['roles'] as List).isNotEmpty) {
          return _problem(401, 'AUTH_STEP_UP_REQUIRED');
        }
        final member = _member(
          'pus_${team.length + 2}',
          body['full_name'] as String,
          body['email'] as String,
          status: 'INVITED',
        );
        team.add(member);
        return _json(member, status: 201);
      case 'GET /organisation/branches':
        return _json({'data': <Object>[]});
      case 'GET /organisation/teams':
        return _json({'data': <Object>[]});
      case 'GET /keys':
        return _json({'data': <Object>[]});
    }
    final section = RegExp(r'^/onboarding/sections/(\w+)$').firstMatch(path);
    if (method == 'PATCH' && section != null) {
      final name = section.group(1)!;
      if (body['pan'] == 'ABCPE9999Z') {
        return _problem(
          422,
          'VALIDATION_FAILED',
          field: 'pan',
          message: 'This PAN is already registered. Contact Tijori support.',
        );
      }
      sections[name]!.addAll(body);
      return _json(_onboarding());
    }
    final accept = RegExp(r'^/agreements/(\w+)/accept$').firstMatch(path);
    if (method == 'POST' && accept != null) {
      if (!stepUpFresh) return _problem(401, 'AUTH_STEP_UP_REQUIRED');
      acceptedAgreements.add(accept.group(1)!);
      return http.Response('', 204);
    }
    return _problem(404, 'RESOURCE_NOT_FOUND');
  }

  static const _agreements = [
    ('agt_01', 'PARTNER_AGREEMENT', 'Tijori Partner Agreement'),
    ('agt_02', 'DPA', 'Data Processing Addendum'),
  ];

  bool _sectionComplete(String name) => switch (name) {
    'organisation' => sections[name]!['pan'] != null,
    'professional' => true,
    _ => sections[name]!.isNotEmpty,
  };

  bool _canSubmit() =>
      ['DRAFT', 'ADDITIONAL_INFO_REQUIRED'].contains(orgStatus) &&
      sections.keys.every(_sectionComplete) &&
      acceptedAgreements.length == _agreements.length;

  Map<String, dynamic> _onboarding() => {
    'organisation_id': 'org_01',
    'status': orgStatus,
    'partner_type': 'CHARTERED_ACCOUNTANT',
    'sections': {
      for (final e in sections.entries)
        e.key: {
          ...e.value,
          if (e.key == 'organisation' && e.value['pan'] != null)
            'pan': '******234F',
        },
    },
    'section_status': {
      for (final name in sections.keys)
        name: {
          'status': _sectionComplete(name) ? 'COMPLETE' : 'INCOMPLETE',
          'required': name != 'professional',
          'missing': _sectionComplete(name) ? <String>[] : ['pan'],
        },
    },
    'verifications': [
      if (sections['organisation']!['pan'] != null)
        {
          'id': 'ver_01',
          'type': 'PAN',
          'status': 'VERIFIED',
          'evidence': <Object>[],
          'verified_at': '2026-10-05T09:00:00Z',
        },
    ],
    'agreements': [
      for (final (id, kind, title) in _agreements)
        {
          'template_id': id,
          'kind': kind,
          'version': 1,
          'title': title,
          'accepted': acceptedAgreements.contains(id),
          'accepted_at': acceptedAgreements.contains(id)
              ? '2026-10-05T09:00:00Z'
              : null,
        },
    ],
    'review_questions': orgStatus == 'ADDITIONAL_INFO_REQUIRED'
        ? [
            {'section': 'locations', 'question': 'Do you serve Mumbai?'},
          ]
        : <Object>[],
    'can_submit': _canSubmit(),
    'submitted_at': null,
  };

  Map<String, dynamic> _agreementDoc((String, String, String) a) => {
    'template_id': a.$1,
    'kind': a.$2,
    'version': 1,
    'title': a.$3,
    'document': '# ${a.$3}\n\nPlaceholder text.',
    'document_sha256': 'ab' * 32,
    'effective_at': '2026-10-01T00:00:00Z',
    'requires_reacceptance': false,
    'accepted': acceptedAgreements.contains(a.$1),
    'accepted_at': null,
  };

  static Map<String, dynamic> _role(
    String code,
    String name,
    String scope, {
    bool assignable = true,
  }) => {
    'code': code,
    'name': name,
    'default_scope_type': scope,
    'capabilities': ['org.read'],
    'assignable': assignable,
  };

  static Map<String, dynamic> _member(
    String id,
    String name,
    String email, {
    String status = 'ACTIVE',
  }) => {
    'id': id,
    'email': email,
    'full_name': name,
    'phone': null,
    'status': status,
    'roles': [
      {
        'role_code': 'ADVISOR',
        'role_name': 'Advisor',
        'scope_type': 'ASSIGNED',
        'scope_id': null,
      },
    ],
    'mfa_enrolled': status == 'ACTIVE',
    'key_status': 'NONE',
    'teams': <String>[],
    'primary_branch_id': null,
    'created_at': '2026-10-01T00:00:00Z',
    'version': 1,
  };

  void addMember(String name, String email) =>
      team.add(_member('pus_${team.length + 2}', name, email));

  Map<String, dynamic> _me() => {
    'id': 'pus_01',
    'full_name': 'Asha Rao',
    'email': email,
    'organisation': {
      'id': 'org_01',
      'display_name': 'Rao & Co',
      'status': orgStatus,
    },
    'roles': [
      if (owner)
        {'code': 'PARTNER_OWNER', 'scope_type': 'ORG'}
      else
        {'code': 'ADVISOR', 'scope_type': 'ASSIGNED'},
    ],
    'capabilities': owner
        ? _ownerCapabilities
        : ['family.read', 'request.create', 'org.read'],
    'session': {
      'id': 'ses_current',
      'idle_timeout_s': 900,
      'mfa_enrolment_required': !hasMfa,
      'step_up_valid_until': null,
      'device_id': 'dev_01',
    },
  };

  Map<String, dynamic> _session(String id, {bool current = false}) => {
    'id': id,
    'device_label': current ? 'Chrome on Windows' : 'Safari on iOS',
    'ip_prefix': '203.0.113.0/24',
    'created_at': '2026-10-04T08:00:00Z',
    'last_seen_at': '2026-10-04T09:00:00Z',
    'current': current,
  };

  static http.Response _json(
    Map<String, dynamic> body, {
    int status = 200,
  }) => http.Response(
    jsonEncode(body),
    status,
    headers: {'content-type': 'application/json'},
  );

  static http.Response _problem(
    int status,
    String code, {
    String? field,
    String message = 'Check this field.',
  }) => http.Response(
    jsonEncode({
      'code': code,
      'title': code,
      'status': status,
      'errors': [
        if (field != null)
          {'field': field, 'code': 'invalid', 'message': message},
      ],
    }),
    status,
    headers: {'content-type': 'application/problem+json'},
  );
}
