import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

/// In-memory stand-in for the partner API's auth endpoints, shaped exactly
/// like the real responses (design §13.4).
class FakePartnerApi {
  FakePartnerApi({this.hasMfa = true});

  static const email = 'asha@firm.in';
  static const password = 'correct horse battery staple';
  static const totp = '123456';

  bool hasMfa;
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

  Map<String, dynamic> _me() => {
    'id': 'pus_01',
    'full_name': 'Asha Rao',
    'email': email,
    'organisation': {
      'id': 'org_01',
      'display_name': 'Rao & Co',
      'status': 'ACTIVE',
    },
    'roles': [
      {'code': 'ADVISOR', 'scope_type': 'ASSIGNED'},
    ],
    'capabilities': ['family.read', 'request.create'],
    'session': {
      'id': 'ses_current',
      'idle_timeout_s': 900,
      'mfa_enrolment_required': !hasMfa,
      'step_up_valid_until': null,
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

  static http.Response _json(Map<String, dynamic> body) => http.Response(
    jsonEncode(body),
    200,
    headers: {'content-type': 'application/json'},
  );

  static http.Response _problem(int status, String code) => http.Response(
    jsonEncode({
      'code': code,
      'title': code,
      'status': status,
      'errors': <Object>[],
    }),
    status,
    headers: {'content-type': 'application/problem+json'},
  );
}
