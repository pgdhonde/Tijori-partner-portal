import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:tijori_partner/app/app.dart';
import 'package:tijori_partner/core/api/api_client.dart';
import 'package:tijori_partner/core/crypto/device_key_store.dart';

import 'fake_api.dart';

/// Pumps the real app against [FakePartnerApi] at a desktop viewport.
Future<FakePartnerApi> pumpApp(
  WidgetTester tester, {
  bool hasMfa = true,
  String orgStatus = 'ACTIVE',
  bool owner = false,
  DeviceKeyStore? keyStore,
  FakePartnerApi? api,
  List<Override> extraOverrides = const [],
}) async {
  // Tall enough that the whole grouped sidebar is laid out (it scrolls in
  // real use; the lazy list would not build off-screen items in a test).
  tester.view.physicalSize = const Size(1440, 1600);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final fake =
      api ?? FakePartnerApi(hasMfa: hasMfa, orgStatus: orgStatus, owner: owner);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        if (keyStore != null)
          deviceKeyStoreProvider.overrideWithValue(keyStore),
        apiClientProvider.overrideWithValue(
          ApiClient(
            httpClient: fake.client,
            baseUrl: 'https://partner.test',
            cookieReader: fake.readCookie,
          ),
        ),
        ...extraOverrides,
      ],
      child: const TijoriPartnerApp(),
    ),
  );
  await tester.pumpAndSettle();
  return fake;
}

Future<void> signIn(WidgetTester tester, {String password = 'x'}) async {
  await tester.enterText(
    find.widgetWithText(TextFormField, 'Work email'),
    FakePartnerApi.email,
  );
  await tester.enterText(
    find.widgetWithText(TextFormField, 'Password'),
    password == 'x' ? FakePartnerApi.password : password,
  );
  await tester.tap(find.widgetWithText(FilledButton, 'Continue'));
  await tester.pumpAndSettle();
}

Future<FakePartnerApi> signedIn(
  WidgetTester tester, {
  String orgStatus = 'ACTIVE',
  bool owner = false,
  DeviceKeyStore? keyStore,
  FakePartnerApi? api,
}) async {
  final fake = await pumpApp(
    tester,
    orgStatus: orgStatus,
    owner: owner,
    keyStore: keyStore,
    api: api,
  );
  await signInWithTotp(tester);
  return fake;
}

/// Password, then the TOTP step.
Future<void> signInWithTotp(WidgetTester tester) async {
  await signIn(tester);
  await tester.enterText(find.byType(TextField), FakePartnerApi.totp);
  await tester.tap(find.widgetWithText(FilledButton, 'Verify'));
  await tester.pumpAndSettle();
}
