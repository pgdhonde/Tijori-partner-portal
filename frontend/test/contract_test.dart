import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:json_schema/json_schema.dart';

import 'support/fake_api.dart';

/// Contract test (T-022): every response the fake API gives the app must
/// match the backend's committed OpenAPI schema. If the backend changes a
/// response shape, the snapshot changes (a backend test enforces that it is
/// current) and this test fails until the client and its fakes follow.
void main() {
  final spec =
      jsonDecode(File('openapi/partner.json').readAsStringSync())
          as Map<String, dynamic>;
  final paths = spec['paths'] as Map<String, dynamic>;

  JsonSchema responseSchema(String method, String path, int status) {
    final operation =
        (paths[path] as Map<String, dynamic>)[method.toLowerCase()]
            as Map<String, dynamic>;
    final response =
        (operation['responses'] as Map<String, dynamic>)['$status']
            as Map<String, dynamic>;
    final content = response['content'] as Map<String, dynamic>;
    final schema =
        (content['application/json'] as Map<String, dynamic>)['schema'];
    // Resolve `#/components/schemas/...` refs against the component schemas
    // only: the rest of an OpenAPI document is not JSON Schema.
    final components = {
      'schemas': (spec['components'] as Map<String, dynamic>)['schemas'],
    };
    final root = <String, dynamic>{
      r'$schema': 'https://json-schema.org/draft/2020-12/schema',
      'components': components,
    };
    if (schema is Map<String, dynamic> && schema.containsKey(r'$ref')) {
      root[r'$ref'] = schema[r'$ref'];
    } else if (schema is Map<String, dynamic>) {
      root.addAll(schema);
    }
    return JsonSchema.create(root);
  }

  Future<Map<String, dynamic>> call(
    FakePartnerApi api,
    String method,
    String path, {
    Map<String, Object?>? body,
    Map<String, String>? headers,
    int status = 200,
  }) async {
    final request = http.Request(
      method,
      Uri.parse('https://p.test/api/v1/partner$path'),
    )..headers.addAll(headers ?? {});
    if (body != null) request.body = jsonEncode(body);
    final response = await http.Response.fromStream(
      await api.client.send(request),
    );
    expect(response.statusCode, status, reason: '$method $path');
    return jsonDecode(response.body) as Map<String, dynamic>;
  }

  void conforms(
    String method,
    String path,
    Map<String, dynamic> body, {
    int status = 200,
  }) {
    final result = responseSchema(
      method,
      '/api/v1/partner$path',
      status,
    ).validate(body);
    expect(result.isValid, isTrue, reason: '$method $path: ${result.errors}');
  }

  const auth = {'Authorization': 'Bearer access-1'};

  test('login (MFA required) matches LoginResponse', () async {
    final api = FakePartnerApi();
    conforms(
      'POST',
      '/auth/login',
      await call(
        api,
        'POST',
        '/auth/login',
        body: {
          'email': FakePartnerApi.email,
          'password': FakePartnerApi.password,
        },
      ),
    );
  });

  test('login (enrolment) matches LoginResponse', () async {
    final api = FakePartnerApi(hasMfa: false);
    conforms(
      'POST',
      '/auth/login',
      await call(
        api,
        'POST',
        '/auth/login',
        body: {
          'email': FakePartnerApi.email,
          'password': FakePartnerApi.password,
        },
      ),
    );
  });

  test('mfa verify and refresh match TokenResponse', () async {
    final api = FakePartnerApi();
    final verify = await call(
      api,
      'POST',
      '/auth/mfa/verify',
      body: {'challenge_id': 'chl1.abc', 'method': 'TOTP', 'code': '123456'},
    );
    conforms('POST', '/auth/mfa/verify', verify);
    final refresh = await call(
      api,
      'POST',
      '/auth/refresh',
      headers: {'X-CSRF-Token': 'csrf-1'},
    );
    conforms('POST', '/auth/refresh', refresh);
  });

  test('me, sessions and TOTP enrolment match their schemas', () async {
    final api = FakePartnerApi(hasMfa: false);
    conforms('GET', '/me', await call(api, 'GET', '/me', headers: auth));
    conforms(
      'GET',
      '/auth/sessions',
      await call(api, 'GET', '/auth/sessions', headers: auth),
    );
    conforms(
      'POST',
      '/auth/mfa/totp/enroll',
      await call(api, 'POST', '/auth/mfa/totp/enroll', headers: auth),
    );
    conforms(
      'POST',
      '/auth/mfa/totp/confirm',
      await call(
        api,
        'POST',
        '/auth/mfa/totp/confirm',
        headers: auth,
        body: {'factor_id': 'mfa_01', 'code': '123456'},
      ),
    );
  });

  test('M2 onboarding and agreement responses match their schemas', () async {
    final api = FakePartnerApi(orgStatus: 'DRAFT', owner: true);
    conforms(
      'GET',
      '/onboarding',
      await call(api, 'GET', '/onboarding', headers: auth),
    );
    conforms(
      'PATCH',
      '/onboarding/sections/{section}',
      await call(
        api,
        'PATCH',
        '/onboarding/sections/organisation',
        headers: auth,
        body: {'pan': 'ABCPE1234F'},
      ),
    );
    conforms(
      'GET',
      '/agreements',
      await call(api, 'GET', '/agreements', headers: auth),
    );
  });

  test('M2 team, roles, structure and keys responses match', () async {
    final api = FakePartnerApi(owner: true)..addMember('Ravi', 'r@f.in');
    for (final path in [
      '/team',
      '/roles',
      '/organisation/branches',
      '/organisation/teams',
      '/keys',
    ]) {
      conforms('GET', path, await call(api, 'GET', path, headers: auth));
    }
    conforms(
      'POST',
      '/team/invitations',
      await call(
        api,
        'POST',
        '/team/invitations',
        headers: auth,
        status: 201,
        body: {'email': 'n@f.in', 'full_name': 'Neha', 'roles': <Object>[]},
      ),
      status: 201,
    );
  });

  test('M3 family responses match their schemas', () async {
    final api = FakePartnerApi();
    conforms(
      'GET',
      '/families',
      await call(api, 'GET', '/families', headers: auth),
    );
    for (final (template, path) in [
      ('/families/{link_id}', '/families/lnk_01'),
      ('/readiness/{link_id}', '/readiness/lnk_01'),
      ('/families/{link_id}/checklist', '/families/lnk_01/checklist'),
      ('/families/{link_id}/activity', '/families/lnk_01/activity'),
    ]) {
      conforms('GET', template, await call(api, 'GET', path, headers: auth));
    }
    api.readinessShared = false;
    conforms(
      'GET',
      '/readiness/{link_id}',
      await call(api, 'GET', '/readiness/lnk_01', headers: auth),
    );
    conforms(
      'POST',
      '/families/invitations',
      await call(
        api,
        'POST',
        '/families/invitations',
        headers: auth,
        status: 201,
        body: {'display_name': 'Shah Family', 'email': 'n@s.in'},
      ),
      status: 201,
    );
  });

  test('M4 request, consent, grant and share responses match', () async {
    final api = FakePartnerApi()
      ..deviceKey = true
      ..grants.addAll([
        FakePartnerApi.grant('pgr_1'),
        FakePartnerApi.grant('pgr_2', status: 'REVOKED'),
      ])
      ..shared.add(FakePartnerApi.sharedDoc('shr_a'))
      ..shareMeta['shr_a'] = FakePartnerApi.shareMetaFor('shr_a')
      ..addRequest(
        'irq_1',
        status: 'SUBMITTED',
        items: [
          FakePartnerApi.requestItem('rqi_a', 'Lawyer', shares: ['shr_a']),
          FakePartnerApi.requestItem('rqi_b', 'Sale deed', kind: 'DOCUMENT'),
        ],
      );
    conforms(
      'GET',
      '/catalog',
      await call(api, 'GET', '/catalog', headers: auth),
    );
    conforms(
      'GET',
      '/requests',
      await call(api, 'GET', '/requests', headers: auth),
    );
    conforms(
      'GET',
      '/requests/{request_id}',
      await call(api, 'GET', '/requests/irq_1', headers: auth),
    );
    conforms(
      'POST',
      '/requests',
      await call(
        api,
        'POST',
        '/requests',
        headers: auth,
        status: 201,
        body: {
          'family_id': 'lnk_01',
          'items': [
            {'kind': 'FIELD', 'field_code': 'property.lawyer_contact'},
          ],
        },
      ),
      status: 201,
    );
    conforms(
      'POST',
      '/requests/{request_id}/comments',
      await call(
        api,
        'POST',
        '/requests/irq_1/comments',
        headers: auth,
        body: {'body': 'Any update?'},
      ),
    );
    conforms(
      'POST',
      '/permissions/request',
      await call(
        api,
        'POST',
        '/permissions/request',
        headers: auth,
        status: 201,
        body: {
          'family_id': 'lnk_01',
          'items': [
            {
              'scope_level': 'ATTRIBUTE',
              'category_code': 'PROPERTY',
              'attribute_code': 'property.lawyer_contact',
              'permission_types': ['VIEW'],
            },
          ],
          'purpose_code': 'READINESS_REVIEW',
          'duration_type': '7D',
          'recipients': ['pus_01'],
        },
      ),
      status: 201,
    );
    conforms(
      'GET',
      '/permissions/requests',
      await call(api, 'GET', '/permissions/requests', headers: auth),
    );
    conforms(
      'GET',
      '/permissions/mine',
      await call(api, 'GET', '/permissions/mine', headers: auth),
    );
    conforms(
      'GET',
      '/permissions',
      await call(api, 'GET', '/permissions', headers: auth),
    );
    conforms(
      'GET',
      '/documents/shared',
      await call(api, 'GET', '/documents/shared', headers: auth),
    );
    conforms('GET', '/keys', await call(api, 'GET', '/keys', headers: auth));
  });

  test('M4b dashboard, task and notification responses match', () async {
    final api = FakePartnerApi()
      ..addTask('tsk_1')
      ..addNotification('ntf_1');
    conforms(
      'GET',
      '/dashboard',
      await call(api, 'GET', '/dashboard', headers: auth),
    );
    conforms('GET', '/tasks', await call(api, 'GET', '/tasks', headers: auth));
    conforms(
      'GET',
      '/tasks/{task_id}',
      await call(api, 'GET', '/tasks/tsk_1', headers: auth),
    );
    conforms(
      'POST',
      '/tasks',
      await call(
        api,
        'POST',
        '/tasks',
        headers: auth,
        status: 201,
        body: {'title': 'Call', 'priority': 'HIGH'},
      ),
      status: 201,
    );
    conforms(
      'PATCH',
      '/tasks/{task_id}',
      await call(
        api,
        'PATCH',
        '/tasks/tsk_1',
        headers: {...auth, 'If-Match': '"1"'},
        body: {'status': 'IN_PROGRESS'},
      ),
    );
    conforms(
      'GET',
      '/notifications',
      await call(api, 'GET', '/notifications', headers: auth),
    );
    conforms(
      'GET',
      '/notifications/preferences',
      await call(api, 'GET', '/notifications/preferences', headers: auth),
    );
  });

  test('M5 referral and commission responses match', () async {
    final api = FakePartnerApi(owner: true)
      ..addReferral('ref_01', stage: 'PAYMENT', familyName: 'Mehta Family')
      ..addLedgerEntry('cme_1')
      ..addLedgerEntry(
        'cme_2',
        entryType: 'REVERSAL',
        amountMinor: -20000,
        status: 'REVERSED',
        sourceType: 'SUBSCRIPTION_REFUNDED',
      );
    for (final path in [
      '/referrals',
      '/referrals/links',
      '/commissions',
      '/commissions/summary',
    ]) {
      conforms('GET', path, await call(api, 'GET', path, headers: auth));
    }
    conforms(
      'POST',
      '/referrals/links',
      await call(
        api,
        'POST',
        '/referrals/links',
        headers: auth,
        status: 201,
        body: {
          'kind': 'CAMPAIGN',
          'label': 'Diwali',
          'campaign_code': 'DIWALI',
        },
      ),
      status: 201,
    );
  });

  test('M6 audit, export and offboarding responses match', () async {
    final api = FakePartnerApi(owner: true)
      ..addAuditEvent('aud_1')
      ..addMember('Ravi Shah', 'ravi@rao.in')
      ..addMember('Neha Joshi', 'neha@rao.in');
    conforms('GET', '/audit', await call(api, 'GET', '/audit', headers: auth));
    final export = await call(
      api,
      'POST',
      '/audit/exports',
      headers: auth,
      status: 202,
      body: {'action': 'share.'},
    );
    conforms('POST', '/audit/exports', export, status: 202);
    conforms(
      'GET',
      '/audit/exports/{export_id}',
      await call(api, 'GET', '/audit/exports/${export['id']}', headers: auth),
    );
    for (final plan in [
      <String, Object>{},
      {
        'families': [
          {'family_link_id': 'lnk_01', 'to_user_id': 'pus_3'},
        ],
      },
    ]) {
      conforms(
        'POST',
        '/team/{user_id}/offboard',
        await call(
          api,
          'POST',
          '/team/pus_2/offboard',
          headers: auth,
          status: 202,
          body: {'reassignments': plan},
        ),
        status: 202,
      );
    }
  });

  test('the contract check itself rejects a wrong shape', () {
    final result = responseSchema('GET', '/api/v1/partner/me', 200).validate({
      'id': 'pus_01',
      'email': 'x@y.z',
    });
    expect(result.isValid, isFalse);
  });
}
