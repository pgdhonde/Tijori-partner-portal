import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:tijori_partner/app/idle_timeout.dart';
import 'package:tijori_partner/core/api/api_client.dart';
import 'package:tijori_partner/core/api/api_error.dart';

import 'support/fake_api.dart';

void main() {
  ApiClient clientFor(FakePartnerApi api) => ApiClient(
    httpClient: api.client,
    baseUrl: 'https://partner.test',
    cookieReader: api.readCookie,
  );

  test('an expired access token is refreshed once and retried', () async {
    final api = FakePartnerApi()
      ..csrfCookie = 'csrf-1'
      ..expireNextAccess = true;
    final client = clientFor(api)..setAccessToken('stale');
    final me = await client.get('/me');
    expect(me['full_name'], 'Asha Rao');
    expect(api.refreshCalls, 1);
  });

  test('a failed refresh ends the session and surfaces the error', () async {
    final api = FakePartnerApi()
      ..csrfCookie = 'csrf-1'
      ..refreshAllowed = false;
    var ended = false;
    final client = clientFor(api)
      ..setAccessToken('stale')
      ..onSessionEnded = () => ended = true;
    await expectLater(
      client.get('/me'),
      throwsA(isA<ApiError>().having((e) => e.code, 'code', 'AUTH_REQUIRED')),
    );
    expect(ended, isTrue);
    expect(client.hasAccessToken, isFalse);
  });

  test('refresh is skipped without a CSRF cookie', () async {
    final api = FakePartnerApi();
    expect(await clientFor(api).refresh(), isFalse);
    expect(api.refreshCalls, 0);
  });

  test('concurrent refreshes share one request', () async {
    final api = FakePartnerApi()..csrfCookie = 'csrf-1';
    final client = clientFor(api);
    final results = await Future.wait([client.refresh(), client.refresh()]);
    expect(results, [true, true]);
    expect(api.refreshCalls, 1);
  });

  test('problem bodies map to codes and field errors', () {
    final error = ApiError.fromResponse(
      422,
      '{"code":"VALIDATION_FAILED","title":"Request validation failed.", '
      '"errors":[{"field":"password","code":"too_weak","message":"Weak."}]}',
    );
    expect(error.code, 'VALIDATION_FAILED');
    expect(error.messageFor('password'), 'Weak.');
    expect(ApiError.fromResponse(502, '<html>').code, 'SERVICE_UNAVAILABLE');
  });

  testWidgets('idle timeout warns, can be dismissed, then signs out', (
    tester,
  ) async {
    var timedOut = 0;
    await tester.pumpWidget(
      MaterialApp(
        home: IdleTimeout(
          timeout: const Duration(minutes: 15),
          onTimeout: () => timedOut++,
          child: const Scaffold(body: Text('content')),
        ),
      ),
    );
    await tester.pump(const Duration(minutes: 14, seconds: 1));
    expect(find.text('Are you still there?'), findsOneWidget);
    await tester.tap(find.text('Stay signed in'));
    await tester.pump();
    expect(find.text('Are you still there?'), findsNothing);

    await tester.pump(const Duration(minutes: 15, seconds: 1));
    expect(timedOut, 1);
  });
}
