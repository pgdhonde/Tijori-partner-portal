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

    if (_isM6(path)) {
      if (!authed) return _problem(401, 'AUTH_REQUIRED');
      final m6 = _m6(request, path, body);
      if (m6 != null) return m6;
    }
    if (_isM5(path)) {
      if (!authed) return _problem(401, 'AUTH_REQUIRED');
      final m5 = _m5(request, path, body);
      if (m5 != null) return m5;
    }
    if (_isM4b(path)) {
      if (!authed) return _problem(401, 'AUTH_REQUIRED');
      final m4b = _m4b(request, path, body);
      if (m4b != null) return m4b;
    }
    if (_isM4(path)) {
      if (!authed) return _problem(401, 'AUTH_REQUIRED');
      final m4 = _m4(request, path, body);
      if (m4 != null) return m4;
    }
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

  // ------------------------------------------------------ M6 endpoints

  final List<Map<String, dynamic>> auditEvents = [];
  final List<Map<String, dynamic>> auditExports = [];

  /// Each offboarding call's body, as sent.
  final List<Map<String, dynamic>> offboardings = [];

  /// Work the next offboarded member still owns: `[(type, id)]`.
  List<(String, String)> offboardOwed = [('FAMILY', 'lnk_01')];

  /// Polls of a pending export before it becomes READY.
  int exportPollsBeforeReady = 1;

  Map<String, dynamic> addAuditEvent(
    String id, {
    String eventType = 'share.key_released',
    String result = 'ALLOWED',
  }) {
    final e = <String, dynamic>{
      'event_id': id,
      'occurred_at': '2026-10-09T09:00:00Z',
      'event_type': eventType,
      'actor': {
        'type': 'PARTNER_USER',
        'id': 'pus_02',
        'name': 'Ravi Shah',
        'roles': ['ADVISOR'],
      },
      'family': {'id': 'lnk_01', 'display_name': 'Mehta Family'},
      'object': {'type': 'share', 'id': '0192f7c0-0000-7000-8000-000000000001'},
      'action': 'key_released',
      'purpose_code': 'READINESS_REVIEW',
      'permission_id': 'pgr_1',
      'result': result,
      'request_id': 'req_1',
      'ip_prefix': '203.0.113.0/24',
    };
    auditEvents.add(e);
    return e;
  }

  static bool _isM6(String path) =>
      path.startsWith('/audit') ||
      RegExp(r'^/team/\w+/offboard$').hasMatch(path);

  http.Response? _m6(
    http.Request request,
    String path,
    Map<String, dynamic> body,
  ) {
    final method = request.method;
    final can = owner ? _ownerCapabilities.toSet() : const <String>{};
    if (method == 'GET' && path == '/audit') {
      if (!can.contains('audit.read')) return _problem(403, 'AUTHZ_FORBIDDEN');
      final q = request.url.queryParameters;
      return _json({
        'data': [
          for (final e in auditEvents)
            if ((q['action'] == null ||
                    (e['event_type'] as String).startsWith(q['action']!)) &&
                (q['result'] == null || e['result'] == q['result']))
              e,
        ],
        'page': {'next_cursor': null, 'has_more': false},
      });
    }
    if (method == 'POST' && path == '/audit/exports') {
      if (!can.contains('audit.export')) {
        return _problem(403, 'AUTHZ_FORBIDDEN');
      }
      if (!stepUpFresh) return _problem(401, 'AUTH_STEP_UP_REQUIRED');
      final export = <String, dynamic>{
        'id': 'aex_${auditExports.length + 1}',
        'status': 'PENDING',
        'row_count': null,
        'sha256': null,
        'download_url': null,
        'created_at': '2026-10-09T09:00:00Z',
        'completed_at': null,
        'filters': body,
        'polls': 0,
      };
      auditExports.add(export);
      return _json(_exportOut(export), status: 202);
    }
    final exportMatch = RegExp(r'^/audit/exports/(\w+)$').firstMatch(path);
    if (method == 'GET' && exportMatch != null) {
      final export = auditExports
          .where((e) => e['id'] == exportMatch.group(1))
          .firstOrNull;
      if (export == null) return _problem(404, 'RESOURCE_NOT_FOUND');
      export['polls'] = (export['polls'] as int) + 1;
      if ((export['polls'] as int) >= exportPollsBeforeReady) {
        export
          ..['status'] = 'READY'
          ..['row_count'] = auditEvents.length
          ..['download_url'] = 'https://s3.test/export.csv?X-Amz-Expires=900';
      }
      return _json(_exportOut(export));
    }
    final off = RegExp(r'^/team/(\w+)/offboard$').firstMatch(path);
    if (method == 'POST' && off != null) {
      if (!can.contains('user.offboard')) {
        return _problem(403, 'AUTHZ_FORBIDDEN');
      }
      if (!stepUpFresh) return _problem(401, 'AUTH_STEP_UP_REQUIRED');
      offboardings.add(body);
      final plan = body['reassignments'] as Map<String, dynamic>;
      final given = <String>{
        for (final kind in const ['families', 'requests', 'tasks'])
          for (final m in (plan[kind] as List<dynamic>? ?? const []))
            ((m as Map<String, dynamic>).values.first) as String,
      };
      final unresolved = [
        for (final (type, id) in offboardOwed)
          if (!given.contains(id))
            {'type': type, 'id': id, 'reason': 'NOT_REASSIGNED'},
      ];
      if (unresolved.isNotEmpty) {
        return _json({
          'offboarding_id': null,
          'status': 'BLOCKED',
          'unresolved': unresolved,
          'follow_up': <Object>[],
        }, status: 202);
      }
      final member = team.firstWhere((m) => m['id'] == off.group(1));
      member['status'] = 'OFFBOARDED';
      final families = plan['families'] as List<dynamic>? ?? const [];
      return _json({
        'offboarding_id': 'aud_1',
        'status': 'COMPLETED',
        'unresolved': <Object>[],
        'follow_up': [
          for (final f in families)
            {
              'family_id': (f as Map<String, dynamic>)['family_link_id'],
              'replacement_user_id': f['to_user_id'],
            },
        ],
      }, status: 202);
    }
    return null;
  }

  static Map<String, dynamic> _exportOut(Map<String, dynamic> e) => {
    for (final k in const [
      'id',
      'status',
      'row_count',
      'sha256',
      'download_url',
      'created_at',
      'completed_at',
    ])
      k: e[k],
  };

  // ------------------------------------------------------ M5 endpoints

  int linkLimit = 5;
  final List<String> qrDownloads = [];
  final List<Map<String, dynamic>> referralLinks = [
    referralLink(
      'rfl_default',
      'K7M2QX9A',
      kind: 'DEFAULT',
      label: 'Default link',
    ),
  ];
  final List<Map<String, dynamic>> referrals = [];
  Map<String, dynamic> funnel = {
    'clicks': 0,
    'leads': 0,
    'signups': 0,
    'activations': 0,
    'paid': 0,
    'conversion_rate': 0.0,
  };
  final List<Map<String, dynamic>> ledger = [];
  Map<String, dynamic> commissionSummary = {
    'total_referrals': 0,
    'paid_customers': 0,
    'conversion_rate': 0.0,
    'revenue_generated_minor': 0,
    'commission_earned_minor': 0,
    'approved_minor': 0,
    'pending_minor': 0,
    'paid_minor': 0,
    'next_payout': null,
    'currency': 'INR',
  };

  static Map<String, dynamic> referralLink(
    String id,
    String code, {
    String kind = 'USER',
    String? label,
    String? campaignCode,
  }) => {
    'id': id,
    'code': code,
    'kind': kind,
    'label': label,
    'campaign_code': campaignCode,
    'owner_user_id': kind == 'USER' ? 'pus_01' : null,
    'url':
        'https://tijori.ai/r/$code${campaignCode == null ? '' : '?c=$campaignCode'}',
    'status': 'ACTIVE',
    'created_at': '2026-10-08T09:00:00Z',
  };

  Map<String, dynamic> addReferral(
    String id, {
    String stage = 'SIGNUP',
    String? familyName,
    bool flagged = false,
  }) {
    final r = <String, dynamic>{
      'referral_id': id,
      'stage': stage,
      'attributed_at': '2026-10-08T09:00:00Z',
      'family_display_name': familyName,
      'plan_code': stage == 'SIGNUP' ? null : 'FAMILY_PLUS',
      'code': 'K7M2QX9A',
      'flagged': flagged,
    };
    referrals.add(r);
    return r;
  }

  Map<String, dynamic> addLedgerEntry(
    String id, {
    String entryType = 'ACCRUAL',
    int amountMinor = 20000,
    String status = 'PENDING',
    String sourceType = 'SUBSCRIPTION_PAID',
  }) {
    final e = <String, dynamic>{
      'id': id,
      'entry_type': entryType,
      'amount_minor': amountMinor,
      'currency': 'INR',
      'status': status,
      'hold_until': '2026-11-07T09:00:00Z',
      'approved_at': status == 'APPROVED' ? '2026-11-07T09:00:00Z' : null,
      'source': {'type': sourceType, 'occurred_at': '2026-10-08T09:00:00Z'},
      'plan': {'code': 'STANDARD', 'version': 1},
      'line_id': 'first_year',
      'referral_id': 'ref_1',
      'reverses_id': entryType == 'ACCRUAL' ? null : 'cme_1',
    };
    ledger.add(e);
    return e;
  }

  static bool _isM5(String path) =>
      path.startsWith('/referrals') || path.startsWith('/commissions');

  http.Response? _m5(
    http.Request request,
    String path,
    Map<String, dynamic> body,
  ) {
    final method = request.method;
    final can = owner ? _ownerCapabilities.toSet() : const <String>{};
    final readsReferrals = can.contains('referral.read');
    final readsCommissions = can.contains('commission.read');
    switch ('$method $path') {
      case 'GET /referrals':
        if (!readsReferrals) return _problem(403, 'AUTHZ_FORBIDDEN');
        return _json({
          'funnel': funnel,
          'data': referrals,
          'page': {'next_cursor': null, 'has_more': false},
        });
      case 'GET /referrals/links':
        if (!readsReferrals) return _problem(403, 'AUTHZ_FORBIDDEN');
        return _json({'data': referralLinks, 'limit': linkLimit});
      case 'POST /referrals/links':
        if (!can.contains('referral.manage')) {
          return _problem(403, 'AUTHZ_FORBIDDEN');
        }
        if (referralLinks.length >= linkLimit) {
          return _problem(403, 'TIER_LIMIT_REACHED');
        }
        final link = referralLink(
          'rfl_${referralLinks.length + 1}',
          'NEWC0DE${referralLinks.length}',
          kind: body['kind'] as String,
          label: body['label'] as String,
          campaignCode: body['campaign_code'] as String?,
        );
        referralLinks.add(link);
        return _json(link, status: 201);
      case 'GET /commissions/summary':
        if (!readsCommissions) return _problem(403, 'AUTHZ_FORBIDDEN');
        return _json(commissionSummary);
    }
    if (method == 'GET' && path == '/commissions') {
      if (!readsCommissions) return _problem(403, 'AUTHZ_FORBIDDEN');
      final status = request.url.queryParameters['status'];
      return _json({
        'data': [
          for (final e in ledger)
            if (status == null || e['status'] == status) e,
        ],
        'page': {'next_cursor': null, 'has_more': false},
      });
    }
    final qr = RegExp(r'^/referrals/links/(\w+)/qr$').firstMatch(path);
    if (method == 'GET' && qr != null) {
      final format = request.url.queryParameters['format'] ?? 'svg';
      qrDownloads.add('${qr.group(1)}.$format');
      return http.Response.bytes(
        format == 'png' ? [0x89, 0x50, 0x4E, 0x47] : utf8.encode('<svg/>'),
        200,
        headers: {
          'content-type': format == 'png' ? 'image/png' : 'image/svg+xml',
        },
      );
    }
    return null;
  }

  // ------------------------------------------------------ M4b endpoints

  final List<Map<String, dynamic>> tasks = [];
  final List<Map<String, dynamic>> notifications = [];
  final Map<String, Map<String, bool>> preferences = {};

  /// Counters and lists the dashboard returns, exactly as the server would.
  Map<String, dynamic> dashboard = {
    'generated_at': '2026-10-07T09:00:00Z',
    'freshness_s': 0,
    'counters': {
      'assigned_families': 2,
      'active_clients': 2,
      'tasks_due_7d': 1,
      'awaiting_customer_approval': 0,
    },
    'lists': {
      'todays_follow_ups': <Object>[],
      'families_needing_attention': [
        {
          'family_id': 'lnk_01',
          'display_name': 'Mehta Family',
          'reason_code': 'LOW_READINESS',
          'readiness': 40,
        },
      ],
      'next_best_actions': [
        {
          'action_code': 'REQUEST_MISSING_INFORMATION',
          'family_id': 'lnk_01',
          'family_display_name': 'Mehta Family',
          'label': 'Request missing information',
          'cta': {'route': '/families/lnk_01/readiness'},
        },
      ],
    },
  };

  static const securityEvents = {
    'ACCESS_REVOKED',
    'NEW_DEVICE',
    'SESSION_REVOKED',
  };
  static const eventTypes = [
    'ACCESS_EXPIRING',
    'ACCESS_REVOKED',
    'CONSENT_APPROVED',
    'NEW_DEVICE',
    'SESSION_REVOKED',
    'TASK_DUE',
  ];

  Map<String, dynamic> addTask(
    String id, {
    String status = 'OPEN',
    String title = 'Call about nominee details',
    int version = 1,
  }) {
    final t = <String, dynamic>{
      'id': id,
      'title': title,
      'description': null,
      'owner': {'type': 'PARTNER_USER', 'id': 'pus_01', 'name': 'Asha Rao'},
      'family': {'id': 'lnk_01', 'display_name': 'Mehta Family'},
      'request_id': null,
      'asset_ref': null,
      'due_at': '2026-10-08T09:00:00Z',
      'priority': 'NORMAL',
      'status': status,
      'overdue': false,
      'created_by': 'pus_01',
      'created_at': '2026-10-07T08:00:00Z',
      'completed_at': status == 'COMPLETED' ? '2026-10-07T09:00:00Z' : null,
      'version': version,
      'history': <Object>[],
    };
    tasks.add(t);
    return t;
  }

  Map<String, dynamic> addNotification(
    String id, {
    String eventType = 'CONSENT_APPROVED',
    bool read = false,
    String deepLink = '/families/lnk_01/requests',
  }) {
    final n = <String, dynamic>{
      'id': id,
      'event_type': eventType,
      'title': 'Access approved',
      'body': 'Mehta Family approved your access request.',
      'deep_link': deepLink,
      'read': read,
      'created_at': '2026-10-07T08:00:00Z',
    };
    notifications.add(n);
    return n;
  }

  static bool _isM4b(String path) =>
      path == '/dashboard' ||
      path.startsWith('/tasks') ||
      path.startsWith('/notifications') ||
      path == '/events/stream';

  http.Response? _m4b(
    http.Request request,
    String path,
    Map<String, dynamic> body,
  ) {
    final method = request.method;
    switch ('$method $path') {
      case 'GET /dashboard':
        return _json(dashboard);
      case 'GET /events/stream':
        return _problem(503, 'SERVICE_UNAVAILABLE'); // the client polls
      case 'GET /tasks':
        return _json({'data': tasks});
      case 'POST /tasks':
        final t = addTask(
          'tsk_${tasks.length + 1}',
          title: body['title'] as String,
        );
        t['priority'] = body['priority'];
        return _json(t, status: 201);
      case 'GET /notifications':
        return _json({
          'data': notifications,
          'unread': notifications.where((n) => n['read'] == false).length,
        });
      case 'POST /notifications/read':
        final ids = (body['ids'] as List<dynamic>? ?? const []).toSet();
        for (final n in notifications) {
          if (body['all'] == true || ids.contains(n['id'])) n['read'] = true;
        }
        return http.Response('', 204);
      case 'GET /notifications/preferences':
        return _json({'data': _prefs()});
      case 'PUT /notifications/preferences':
        for (final p
            in (body['data'] as List<dynamic>).cast<Map<String, dynamic>>()) {
          final type = p['event_type'] as String;
          if (securityEvents.contains(type) &&
              (p['email'] != true || p['in_app'] != true)) {
            return _problem(422, 'VALIDATION_FAILED');
          }
          preferences[type] = {
            'in_app': p['in_app'] as bool,
            'email': p['email'] as bool,
          };
        }
        return _json({'data': _prefs()});
    }
    final m = RegExp(r'^/tasks/(\w+)$').firstMatch(path);
    if (m != null) {
      final t = tasks.where((x) => x['id'] == m.group(1)).firstOrNull;
      if (t == null) return _problem(404, 'RESOURCE_NOT_FOUND');
      if (method == 'GET') return _json(t);
      if (method == 'PATCH') {
        final match =
            request.headers['If-Match'] ?? request.headers['if-match'];
        if (match == null) return _problem(428, 'PRECONDITION_REQUIRED');
        if (match != '"${t['version']}"') {
          return _problem(409, 'CONFLICT_VERSION');
        }
        if (body['status'] != null) t['status'] = body['status'];
        t['version'] = (t['version'] as int) + 1;
        return _json(t);
      }
    }
    return null;
  }

  List<Map<String, dynamic>> _prefs() => [
    for (final type in eventTypes)
      {
        'event_type': type,
        'in_app':
            securityEvents.contains(type) ||
            (preferences[type]?['in_app'] ?? true),
        'email':
            securityEvents.contains(type) ||
            (preferences[type]?['email'] ?? true),
        'locked': securityEvents.contains(type),
      },
  ];

  // ------------------------------------------------------ M4 endpoints

  /// Requests, consent requests and grants, in the API's exact shapes.
  final List<Map<String, dynamic>> requests = [];
  final List<Map<String, dynamic>> consents = [];
  final List<Map<String, dynamic>> grants = [];
  final List<Map<String, dynamic>> shared = [];

  /// Share ID -> metadata; and the error code its requests return, if any
  /// (PERMISSION_REVOKED on both; KEY_NOT_AUTHORISED on the key only).
  final Map<String, Map<String, dynamic>> shareMeta = {};
  final Map<String, String> shareKeyError = {};
  final List<String> shareEvents = [];

  /// Whether this browser has a registered, active device key.
  bool deviceKey = false;

  static Map<String, dynamic> scope(
    String level, {
    String? category,
    String? attribute,
  }) => {
    'scope_level': level,
    'category_code': category,
    'asset_ref': null,
    'section_code': attribute?.split('.').first,
    'attribute_code': attribute,
    'document_ref': null,
  };

  static Map<String, dynamic> grant(
    String id, {
    String status = 'ACTIVE',
    String type = 'VIEW',
    String recipient = 'Asha Rao',
  }) => {
    'id': id,
    'family_id': 'lnk_01',
    'recipient_user_id': 'pus_01',
    'recipient_name': recipient,
    'scope': scope('CATEGORY', category: 'PROPERTY'),
    'permission_type': type,
    'purpose_code': 'READINESS_REVIEW',
    'status': status,
    'start_at': '2026-10-01T00:00:00Z',
    'expires_at': '2026-10-31T00:00:00Z',
    'seconds_remaining': status == 'ACTIVE' ? 3 * 86400 + 60 : 0,
    'revoked_at': status == 'REVOKED' ? '2026-10-06T00:00:00Z' : null,
    'revoked_reason': status == 'REVOKED' ? 'RELINQUISHED' : null,
  };

  static Map<String, dynamic> requestItem(
    String id,
    String label, {
    String kind = 'FIELD',
    String status = 'PENDING',
    List<String> shares = const [],
    int position = 0,
  }) => {
    'id': id,
    'position': position,
    'kind': kind,
    'field_code': kind == 'FIELD' ? 'property.lawyer_contact' : null,
    'section_code': kind == 'FIELD' ? 'property' : null,
    'label': label,
    'status': status,
    'document': kind == 'DOCUMENT'
        ? {
            'document_type_code': 'SALE_DEED',
            'period_from': null,
            'period_to': null,
            'accepted_formats': ['PDF'],
            'notes': null,
          }
        : null,
    'responses': [
      for (final s in shares)
        {'share_id': s, 'responded_at': '2026-10-06T09:00:00Z'},
    ],
  };

  Map<String, dynamic> addRequest(
    String id, {
    String status = 'DRAFT',
    List<Map<String, dynamic>>? items,
  }) {
    final r = <String, dynamic>{
      'id': id,
      'request_no': 'REQ-2026-00000${requests.length + 1}',
      'family_id': 'lnk_01',
      'kind': 'INFORMATION',
      'category_code': 'PROPERTY',
      'asset_ref': null,
      'purpose_code': 'READINESS_REVIEW',
      'purpose_detail': null,
      'due_at': '2026-10-20T00:00:00Z',
      'priority': 'NORMAL',
      'message': 'Please share <b>this</b>',
      'status': status,
      'consent_request_id': status == 'DRAFT' ? null : 'pcr_01',
      'created_by': 'pus_01',
      'assigned_to': null,
      'created_at': '2026-10-06T08:00:00Z',
      'sent_at': null,
      'viewed_at': null,
      'closed_at': null,
      'version': 1,
      'items': items ?? [requestItem('rqi_01', 'Lawyer')],
      'comments': <Object>[],
    };
    requests.add(r);
    return r;
  }

  Map<String, dynamic> _summary(Map<String, dynamic> r) {
    final items = r['items'] as List<dynamic>;
    return {
      'id': r['id'],
      'request_no': r['request_no'],
      'family_id': r['family_id'],
      'kind': r['kind'],
      'category_code': r['category_code'],
      'status': r['status'],
      'priority': r['priority'],
      'due_at': r['due_at'],
      'items_total': items.length,
      'items_done': items
          .where(
            (i) => const {
              'ACCEPTED',
              'WAIVED',
            }.contains((i as Map<String, dynamic>)['status']),
          )
          .length,
      'created_at': r['created_at'],
    };
  }

  static const Map<String, dynamic> catalog = {
    'schema_version': 'cat-schema-2026.09',
    'categories': [
      {'code': 'PROPERTY', 'label': 'Property'},
      {'code': 'INSURANCE', 'label': 'Insurance'},
    ],
    'fields': [
      {
        'code': 'property.lawyer_contact',
        'label': 'Lawyer',
        'category_code': 'PROPERTY',
      },
      {
        'code': 'property.address',
        'label': 'Address',
        'category_code': 'PROPERTY',
      },
    ],
    'document_types': [
      {'code': 'SALE_DEED', 'label': 'Sale deed', 'category_code': 'PROPERTY'},
    ],
    'purposes': [
      {
        'code': 'READINESS_REVIEW',
        'label': 'Readiness review',
        'description': 'Help the family get ready.',
        'max_duration_days': 30,
      },
      {
        'code': 'TAX_FILING',
        'label': 'Tax filing',
        'description': 'File returns.',
        'max_duration_days': 90,
      },
    ],
    'durations': ['24H', '7D', '30D', '90D', 'CUSTOM'],
  };

  static bool _isM4(String path) => const [
    '/catalog',
    '/requests',
    '/permissions',
    '/documents/shared',
    '/shares/',
  ].any(path.startsWith);

  http.Response? _m4(
    http.Request request,
    String path,
    Map<String, dynamic> body,
  ) {
    final method = request.method;
    final query = request.url.queryParameters;
    if (method == 'PATCH') return _patchRequest(path, body, request.headers);
    if (method == 'GET' && path == '/catalog') return _json(catalog);
    if (path == '/requests' && method == 'GET') {
      return _json({
        'data': [
          for (final r in requests)
            if ((query['status'] == null || r['status'] == query['status']) &&
                (query['family_id'] == null ||
                    r['family_id'] == query['family_id']))
              _summary(r),
        ],
      });
    }
    if (path == '/requests' && method == 'POST') {
      final r = addRequest('irq_${requests.length + 1}');
      r['family_id'] = body['family_id'];
      r['message'] = body['message'];
      r['items'] = [
        for (final (n, i) in (body['items'] as List<dynamic>).indexed)
          requestItem(
            'rqi_new_$n',
            (i as Map<String, dynamic>)['kind'] == 'FIELD'
                ? 'Lawyer'
                : 'Sale deed',
            kind: i['kind'] as String,
            position: n,
          ),
      ];
      return _json(r, status: 201);
    }
    final m = RegExp(r'^/requests/(\w+)(?:/(\w+))?$').firstMatch(path);
    if (m != null) return _requestAction(method, m.group(1)!, m.group(2), body);
    if (method == 'POST' && path == '/permissions/request') {
      return _json(_consent(body), status: 201);
    }
    if (method == 'GET' && path == '/permissions/requests') {
      return _json({'data': consents});
    }
    if (method == 'GET' &&
        (path == '/permissions/mine' || path == '/permissions')) {
      return _json({'data': grants});
    }
    final relinquish = RegExp(
      r'^/permissions/(\w+)/relinquish$',
    ).firstMatch(path);
    if (method == 'POST' && relinquish != null) {
      final i = grants.indexWhere((x) => x['id'] == relinquish.group(1));
      grants[i] = grant(grants[i]['id'] as String, status: 'REVOKED');
      return http.Response('', 204);
    }
    if (method == 'GET' && path == '/documents/shared') {
      return _json({'data': shared});
    }
    final share = RegExp(r'^/shares/(\w+)(/key|/events)?$').firstMatch(path);
    if (share != null) return _share(share.group(1)!, share.group(2), body);
    return null;
  }

  http.Response _requestAction(
    String method,
    String id,
    String? action,
    Map<String, dynamic> body,
  ) {
    final r = requests.where((x) => x['id'] == id).firstOrNull;
    if (r == null) return _problem(404, 'RESOURCE_NOT_FOUND');
    final items = (r['items'] as List<dynamic>).cast<Map<String, dynamic>>();
    void move(String status) {
      r['status'] = status;
      r['version'] = (r['version'] as int) + 1;
    }

    switch ((method, action)) {
      case ('GET', null):
        break;
      case ('POST', 'send'):
        if (r['status'] != 'DRAFT') return _problem(409, 'CONFLICT_STATE');
        move('SENT');
        r['consent_request_id'] = 'pcr_01';
      case ('POST', 'cancel'):
        move('CANCELLED');
      case ('POST', 'comments'):
        final comments = r['comments'] as List<dynamic>;
        comments.add({
          'id': 'c${comments.length}',
          'item_id': null,
          'author_type': 'PARTNER_USER',
          'author_name': 'Asha Rao',
          'body': body['body'],
          'created_at': '2026-10-06T10:00:00Z',
        });
      case ('POST', 'review'):
        for (final d
            in (body['items'] as List<dynamic>).cast<Map<String, dynamic>>()) {
          if (d['decision'] == 'NEEDS_CLARIFICATION' && d['comment'] == null) {
            return _problem(422, 'VALIDATION_FAILED', field: 'items.0.comment');
          }
          items.firstWhere((i) => i['id'] == d['item_id'])['status'] =
              d['decision'];
        }
        final statuses = {for (final i in items) i['status']};
        move(
          statuses.every((s) => s == 'ACCEPTED' || s == 'WAIVED')
              ? 'ACCEPTED'
              : statuses.contains('NEEDS_CLARIFICATION')
              ? 'NEEDS_CLARIFICATION'
              : 'REVIEWED',
        );
      default:
        return _problem(404, 'RESOURCE_NOT_FOUND');
    }
    return _json(r);
  }

  http.Response _patchRequest(
    String path,
    Map<String, dynamic> body,
    Map<String, String> headers,
  ) {
    final id = path.split('/').last;
    final r = requests.where((x) => x['id'] == id).firstOrNull;
    if (r == null) return _problem(404, 'RESOURCE_NOT_FOUND');
    final match = headers['If-Match'] ?? headers['if-match'];
    if (match == null) return _problem(428, 'PRECONDITION_REQUIRED');
    if (match != '"${r['version']}"') return _problem(409, 'CONFLICT_VERSION');
    if (body['status'] == 'CLOSED') r['status'] = 'CLOSED';
    r['version'] = (r['version'] as int) + 1;
    return _json(r);
  }

  Map<String, dynamic> _consent(Map<String, dynamic> body) {
    final items = (body['items'] as List<dynamic>).cast<Map<String, dynamic>>();
    final c = <String, dynamic>{
      'id': 'pcr_${consents.length + 1}',
      'family_id': body['family_id'],
      'status': 'PENDING',
      'purpose_code': body['purpose_code'],
      'purpose_detail': body['purpose_detail'],
      'duration_type': body['duration_type'],
      'requested_expires_at': '2026-10-13T00:00:00Z',
      'expires_at': '2026-10-20T00:00:00Z',
      'items': [
        for (final i in items)
          {
            ...scope(
              i['scope_level'] as String,
              category: i['category_code'] as String?,
              attribute: i['attribute_code'] as String?,
            ),
            'id': 'pci_1',
            'permission_types': i['permission_types'],
            'decision': 'PENDING',
          },
      ],
      'recipients': body['recipients'],
      'warnings': [
        if (const {'FAMILY', 'CATEGORY'}.contains(items.first['scope_level']))
          'BROAD_SCOPE',
      ],
      'created_at': '2026-10-06T08:00:00Z',
      'decided_at': null,
    };
    consents.add(c);
    return c;
  }

  http.Response _share(String id, String? sub, Map<String, dynamic> body) {
    if (sub == '/events') {
      shareEvents.add('$id ${body['event']}');
      return http.Response('', 204);
    }
    final error = shareKeyError[id];
    if (error != null && (sub == '/key' || error != 'KEY_NOT_AUTHORISED')) {
      return _problem(403, error);
    }
    if (sub == '/key') {
      return _json({
        'share_id': id,
        'key_id': 'key_01',
        'suite': 'TJ-SHARE-v1',
        'hpke_enc': 'ZW5j',
        'wrapped_dek': 'ZGVr',
        'hpke_info': 'aW5mbw',
        'aad': id,
      });
    }
    final meta = shareMeta[id];
    return meta == null ? _problem(404, 'RESOURCE_NOT_FOUND') : _json(meta);
  }

  static Map<String, dynamic> shareMetaFor(
    String id, {
    String mediaType = 'text/plain',
    bool download = false,
  }) => {
    'share_id': id,
    'family_id': 'lnk_01',
    'object_kind': 'DOCUMENT',
    'media_type': mediaType,
    'crypto_version': 'TJ-SHARE-v1',
    'manifest': {
      'crypto_version': 'TJ-SHARE-v1',
      'share_id': id,
      'family_id': 'lnk_01',
      'object_kind': 'DOCUMENT',
      'object_ref': 'vault:doc:1',
      'schema_version': 'cat-schema-2026.09',
    },
    'manifest_sig': 'c2ln',
    'content': {
      'nonce': 'bm9uY2U',
      'tag': 'dGFn',
      'length': 20,
      'sha256': 'fake-sha',
      'storage': 'INLINE',
    },
    'ciphertext_url': null,
    'ciphertext_url_expires_in': null,
    'inline_ciphertext': 'Y2lwaGVy',
    'download_allowed': download,
    'expires_at': '2099-01-01T00:00:00Z',
  };

  static Map<String, dynamic> sharedDoc(String id) => {
    'share_id': id,
    'family_id': 'lnk_01',
    'object_kind': 'DOCUMENT',
    'media_type': 'text/plain',
    'created_at': '2026-10-06T08:00:00Z',
    'expires_at': '2026-10-31T00:00:00Z',
    'manifest_sig': 'c2ln',
  };

  // ------------------------------------------------------ M3 endpoints

  /// Families the signed-in user can see. Empty to test the empty state.
  final List<Map<String, dynamic>> families = [
    _family('lnk_01', 'Mehta Family', 54, sharePlan: false),
    _family('lnk_02', 'Iyer Family', 72),
  ];
  bool readinessShared = true;
  final List<String> reminders = [];
  final Map<String, String> checklistStatus = {
    'item-sys': 'PENDING',
    'item-partner': 'PENDING',
  };

  static Map<String, dynamic> _family(
    String id,
    String name,
    int readiness, {
    bool sharePlan = true,
  }) => {
    'id': id,
    'display_name': name,
    'primary_contact': 'R. Contact',
    'plan': sharePlan ? 'FAMILY_PLUS' : null,
    'city': 'Pune',
    'assigned_advisor': {'id': 'pus_01', 'name': 'Asha Rao'},
    'readiness_score': readiness,
    'onboarding_status': 'MEMBERS_ADDED',
    'open_tasks': 0,
    'missing_information_count': 3,
    'last_interaction_at': '2026-10-05T09:00:00Z',
    'next_action': null,
    'permission_status': 'NONE',
    'link_status': 'ACTIVE',
    'redacted': sharePlan ? <String>[] : ['plan'],
  };

  http.Response? _m3(String method, String path, Map<String, dynamic> body) {
    if (path == '/families' && method == 'GET') {
      return _json({
        'data': families,
        'page': {'next_cursor': null, 'has_more': false},
      });
    }
    if (path == '/families/invitations' && method == 'GET') {
      return _json({'data': <Object>[]});
    }
    if (path == '/families/invitations' && method == 'POST') {
      return _json({
        'id': 'lnk_09',
        'display_name': body['display_name'],
        'contact': 'r***@x.in',
        'status': 'PENDING_CUSTOMER_ACCEPTANCE',
        'created_at': '2026-10-05T09:00:00Z',
        'expires_at': '2026-11-04T09:00:00Z',
      }, status: 201);
    }
    final m = RegExp(
      r'^/(families|readiness)/(lnk_\w+)(?:/(\w+))?(?:/items/([\w-]+)(?:/(\w+))?)?$',
    ).firstMatch(path);
    if (m == null) return null;
    final family = families.where((f) => f['id'] == m.group(2)).firstOrNull;
    if (family == null) return _problem(404, 'RESOURCE_NOT_FOUND');
    final id = family['id'] as String;
    if (m.group(1) == 'readiness') {
      return _json(
        readinessShared
            ? {
                'family_id': id,
                'status': 'AVAILABLE',
                'computed_at': '2026-10-05T08:00:00Z',
                'overall': family['readiness_score'],
                'dimensions': {'information': 66, 'document': 52},
                'categories': [
                  {
                    'code': 'PROPERTY',
                    'label': 'Property',
                    'score': 62,
                    'missing': [
                      {
                        'item_code': 'property.insurance_policy',
                        'label': 'Property insurance',
                        'kind': 'DOCUMENT',
                      },
                    ],
                  },
                ],
              }
            : {
                'family_id': id,
                'status': 'NOT_SHARED',
                'computed_at': null,
                'overall': null,
                'dimensions': null,
                'categories': <Object>[],
              },
      );
    }
    switch ((method, m.group(3), m.group(5))) {
      case ('GET', null, _):
        return _json({
          'id': id,
          'display_name': family['display_name'],
          'primary_contact': family['primary_contact'],
          'members_count': 4,
          'readiness_score': family['readiness_score'],
          'categories_completed': ['IDENTITY'],
          'onboarding_status': 'MEMBERS_ADDED',
          'open_requests': 0,
          'active_permissions': 0,
          'assigned_advisor': family['assigned_advisor'],
          'link': {
            'origin': 'REFERRAL',
            'since': '2026-10-01T00:00:00Z',
            'summary_scope': {
              'primary_contact': true,
              'members_count': true,
              'plan': false,
              'city': true,
              'readiness': readinessShared,
            },
            'branch_id': null,
            'team_id': null,
          },
          'redacted': ['plan'],
        });
      case ('GET', 'checklist', _):
        return _json(_checklist(id));
      case ('GET', 'activity', _):
        return _json({
          'data': [
            {
              'id': 'aud_01',
              'occurred_at': '2026-10-05T09:00:00Z',
              'event_type': 'family.link_changed',
              'label': 'The family accepted the link',
              'actor_type': 'CUSTOMER',
              'actor_name': null,
            },
          ],
          'page': {'next_cursor': null, 'has_more': false},
        });
      case ('PATCH', 'checklist', null):
        final item = m.group(4)!;
        if (item == 'item-sys' && body['status'] == 'DONE') {
          return _problem(
            422,
            'VALIDATION_FAILED',
            field: 'status',
            message: 'The family completes this step in the Tijori app.',
          );
        }
        checklistStatus[item] = body['status'] as String;
        return _json(_checklist(id));
      case ('POST', 'checklist', 'remind'):
        final item = m.group(4)!;
        if (reminders.contains(item)) return _problem(429, 'RATE_LIMITED');
        reminders.add(item);
        return _json(_checklist(id));
    }
    return _problem(404, 'RESOURCE_NOT_FOUND');
  }

  Map<String, dynamic> _checklist(String id) => {
    'family_id': id,
    'template_version': 1,
    'onboarding_status': 'MEMBERS_ADDED',
    'items': [
      for (final (itemId, code, label, source) in const [
        (
          'item-sys',
          'contact.email_verified',
          'Email verified',
          'SYSTEM_SIGNAL',
        ),
        (
          'item-partner',
          'intro.call_held',
          'Introductory call',
          'PARTNER_REVIEW',
        ),
      ])
        {
          'id': itemId,
          'item_code': code,
          'label': label,
          'source': source,
          'status': checklistStatus[itemId],
          'due_at': null,
          'assigned_to': null,
          'completed_at': null,
          'reviewed_at': null,
          'can_remind_after': reminders.contains(itemId)
              ? '2099-01-01T00:00:00Z'
              : null,
          'comments': <Object>[],
        },
    ],
  };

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
    'family.read',
    'family.invite',
    'family.assign',
    'readiness.read',
    'checklist.read',
    'checklist.manage',
    'dashboard.read',
    'referral.read',
    'referral.manage',
    'commission.read',
    'audit.read',
    'audit.export',
    'user.offboard',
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
    if (!protected) {
      if (!path.startsWith('/families') && !path.startsWith('/readiness')) {
        return null;
      }
      if (!authed) return _problem(401, 'AUTH_REQUIRED');
      return _m3(method, path, body);
    }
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
        return _json({
          'data': [
            if (deviceKey)
              {
                'id': 'key_01',
                'device_id': 'dev_01',
                'device_label': 'Chrome on Windows',
                'suite': 'TJ-SHARE-v1',
                'enc_public_key': 'ZW5j',
                'sig_public_key': 'c2ln',
                'fingerprint': 'ABCD EFGH IJKL MNOP QRST UVWX YZ23 4567',
                'key_version': 1,
                'status': 'ACTIVE',
                'endorsement_type': 'FIRST_DEVICE',
                'endorsed_by_key_id': null,
                'created_at': '2026-10-01T00:00:00Z',
                'activated_at': '2026-10-01T00:00:00Z',
                'revoked_at': null,
                'current_device': true,
              },
          ],
        });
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
        : [
            'family.read',
            'request.read',
            'request.create',
            'request.update',
            'request.review',
            'consent.request.create',
            'grant.use',
            'task.read',
            'task.manage',
            'dashboard.read',
            'org.read',
            'readiness.read',
            'checklist.read',
            'checklist.manage',
          ],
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
