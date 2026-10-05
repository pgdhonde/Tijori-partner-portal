import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/app_harness.dart';
import 'support/fake_api.dart';

void main() {
  testWidgets('starts at sign-in when there is no session', (tester) async {
    await pumpApp(tester);
    expect(find.text('Sign in'), findsOneWidget);
  });

  testWidgets('wrong password shows a clear message', (tester) async {
    await pumpApp(tester);
    await signIn(tester, password: 'not my password');
    expect(find.text('That email and password do not match.'), findsOneWidget);
    expect(find.text('Sign in'), findsOneWidget);
  });

  testWidgets('password then TOTP reaches the dashboard; sign out returns', (
    tester,
  ) async {
    final api = await pumpApp(tester);
    await signIn(tester);
    expect(find.text('Enter your code'), findsOneWidget);

    await tester.enterText(find.byType(TextField), '000000');
    await tester.tap(find.widgetWithText(FilledButton, 'Verify'));
    await tester.pumpAndSettle();
    expect(
      find.text('That code is not right. Check your app and retry.'),
      findsOneWidget,
    );

    await tester.enterText(find.byType(TextField), FakePartnerApi.totp);
    await tester.tap(find.widgetWithText(FilledButton, 'Verify'));
    await tester.pumpAndSettle();
    expect(find.text('Rao & Co'), findsOneWidget);
    expect(find.text('Asha Rao'), findsOneWidget);
    expect(find.text('Dashboard'), findsWidgets);

    await tester.tap(find.widgetWithText(OutlinedButton, 'Sign out'));
    await tester.pumpAndSettle();
    expect(find.text('Sign in'), findsOneWidget);
    expect(api.calls, contains('POST /auth/logout'));
  });

  testWidgets('a user without MFA must enrol and save recovery codes', (
    tester,
  ) async {
    await pumpApp(tester, hasMfa: false);
    await signIn(tester);
    expect(find.text('Set up two-step sign-in'), findsOneWidget);
    expect(
      find.text('JBSW Y3DP EHPK 3PXP JBSW Y3DP EHPK 3PXP'),
      findsOneWidget,
    );

    await tester.enterText(find.byType(TextField), FakePartnerApi.totp);
    await tester.tap(find.widgetWithText(FilledButton, 'Confirm'));
    await tester.pumpAndSettle();
    expect(find.text('Save your recovery codes'), findsOneWidget);

    final next = find.widgetWithText(
      FilledButton,
      'Continue to Tijori Partner',
    );
    expect(tester.widget<FilledButton>(next).onPressed, isNull);
    await tester.ensureVisible(find.text('I have saved my recovery codes'));
    await tester.tap(find.text('I have saved my recovery codes'));
    await tester.pump();
    await tester.ensureVisible(next);
    await tester.tap(next);
    await tester.pumpAndSettle();
    expect(find.text('Rao & Co'), findsOneWidget);
  });

  testWidgets('security settings list sessions and sign out another device', (
    tester,
  ) async {
    final api = await pumpApp(tester);
    await signIn(tester);
    await tester.enterText(find.byType(TextField), FakePartnerApi.totp);
    await tester.tap(find.widgetWithText(FilledButton, 'Verify'));
    await tester.pumpAndSettle();

    await tester.tap(find.widgetWithText(ListTile, 'Settings'));
    await tester.pumpAndSettle();
    expect(find.text('Chrome on Windows'), findsOneWidget);
    expect(find.text('This device'), findsOneWidget);
    expect(find.text('Safari on iOS'), findsOneWidget);

    await tester.tap(find.widgetWithText(OutlinedButton, 'Sign out').last);
    await tester.pumpAndSettle();
    expect(api.revoked, ['ses_other']);
    expect(find.text('Safari on iOS'), findsNothing);
  });
}
