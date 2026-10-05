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

  test('the contract check itself rejects a wrong shape', () {
    final result = responseSchema('GET', '/api/v1/partner/me', 200).validate({
      'id': 'pus_01',
      'email': 'x@y.z',
    });
    expect(result.isValid, isFalse);
  });
}
