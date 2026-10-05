import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:tijori_partner/core/api/api_client.dart';
import 'package:tijori_partner/features/auth/email_link_screens.dart';
import 'package:tijori_partner/features/onboarding/section_forms.dart';

import 'support/app_harness.dart';
import 'support/fake_api.dart';

Finder field(String label) => find.widgetWithText(TextFormField, label);

/// Taps the (last) button labelled [label], scrolling it into view first.
///
/// [settle] false pumps a few frames instead of waiting to settle: a busy
/// button's spinner animates for as long as a dialog it opened stays open.
Future<void> press(
  WidgetTester tester,
  String label, {
  bool settle = true,
}) async {
  final target = find.text(label).last;
  await tester.ensureVisible(target);
  await tester.pump(const Duration(milliseconds: 300));
  await tester.tap(target);
  if (settle) {
    await tester.pumpAndSettle();
  } else {
    for (var i = 0; i < 5; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
  }
}

void main() {
  group('onboarding (T-061)', () {
    testWidgets('an onboarding organisation lands on the wizard', (
      tester,
    ) async {
      await signedIn(tester, orgStatus: 'DRAFT', owner: true);
      expect(find.text('Partner onboarding'), findsOneWidget);
      expect(find.text('Draft'), findsOneWidget);
      // Only onboarding destinations are offered (design §7.6).
      expect(find.text('Families'), findsNothing);
      expect(find.text('Agreements'), findsWidgets);
    });

    testWidgets('server field errors land on the field', (tester) async {
      await signedIn(tester, orgStatus: 'DRAFT', owner: true);
      await tester.enterText(field('PAN'), 'abcpe9999z');
      await press(tester, 'Save and continue');
      expect(
        find.text('This PAN is already registered. Contact Tijori support.'),
        findsOneWidget,
      );
    });

    testWidgets('client validation catches a malformed PAN first', (
      tester,
    ) async {
      final api = await signedIn(tester, orgStatus: 'DRAFT', owner: true);
      await tester.enterText(field('PAN'), 'ABCDE1234X');
      await press(tester, 'Save and continue');
      expect(
        find.text('Enter a valid 10-character PAN, for example ABCPE1234F.'),
        findsOneWidget,
      );
      expect(api.sections['organisation'], isEmpty);
    });

    testWidgets('save, accept agreements with step-up, submit', (
      tester,
    ) async {
      final api = await signedIn(tester, orgStatus: 'DRAFT', owner: true);
      await tester.enterText(field('PAN'), 'ABCPE1234F');
      await press(tester, 'Save and continue');
      expect(api.sections['organisation']!['pan'], 'ABCPE1234F');

      for (final section in ['contacts', 'locations', 'commercial']) {
        api.sections[section]!['filled'] = true; // completed elsewhere
      }
      await tester.tap(find.textContaining('7. Agreements'));
      await tester.pumpAndSettle();
      api.stepUpFresh = false; // the server will ask for step-up once
      for (var i = 0; i < 2; i++) {
        await press(tester, 'Read and accept');
        await tester.tap(find.byType(CheckboxListTile));
        await tester.pumpAndSettle();
        await press(tester, 'Accept', settle: i > 0);
        if (i == 0) {
          expect(find.text('Confirm it is you'), findsOneWidget);
          await tester.enterText(
            find.widgetWithText(TextField, 'Authenticator code'),
            FakePartnerApi.totp,
          );
          await press(tester, 'Confirm');
        }
      }
      expect(api.acceptedAgreements, {'agt_01', 'agt_02'});
      expect(api.stepUps, hasLength(1));

      await tester.tap(find.textContaining('8. Review and submit'));
      await tester.pumpAndSettle();
      await press(tester, 'Submit application');
      expect(api.orgStatus, 'SUBMITTED');
      expect(find.text('Submitted'), findsOneWidget);
    });

    testWidgets('reviewer questions are shown when more info is needed', (
      tester,
    ) async {
      await signedIn(
        tester,
        orgStatus: 'ADDITIONAL_INFO_REQUIRED',
        owner: true,
      );
      expect(find.text('Questions from your reviewer'), findsOneWidget);
      expect(find.textContaining('Do you serve Mumbai?'), findsOneWidget);
    });
  });

  group('public pages', () {
    testWidgets('apply gives the same answer whatever the email', (
      tester,
    ) async {
      await pumpApp(tester);
      await press(tester, 'New partner? Apply to join Tijori');
      await tester.enterText(field('Organisation name'), 'Rao & Co');
      await tester.tap(find.text('Partner type'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Chartered Accountant').last);
      await tester.pumpAndSettle();
      await tester.enterText(field('Your full name'), 'Meera Rao');
      await tester.enterText(field('Work email'), 'meera@rao.in');
      await tester.enterText(field('Mobile number'), '+91 98765 43210');
      await tester.tap(find.byType(CheckboxListTile));
      await press(tester, 'Apply');
      expect(find.text('Check your email'), findsOneWidget);
    });

    testWidgets('accepting an invitation sets the password', (tester) async {
      final api = FakePartnerApi();
      Widget app(String token) => ProviderScope(
        overrides: [
          apiClientProvider.overrideWithValue(
            ApiClient(httpClient: api.client, baseUrl: 'https://p.test'),
          ),
        ],
        child: MaterialApp(
          home: AcceptInvitationScreen(key: ValueKey(token), token: token),
        ),
      );
      tester.view.physicalSize = const Size(1280, 1400);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);

      await tester.pumpWidget(app('et1.expired'));
      await tester.enterText(field('New password'), 'a long passphrase 9');
      await tester.enterText(field('Confirm password'), 'a long passphrase 9');
      await press(tester, 'Save password');
      expect(find.textContaining('invalid or has expired'), findsOneWidget);

      await tester.pumpWidget(app('et1.good'));
      await tester.pumpAndSettle();
      await tester.enterText(field('New password'), 'a long passphrase 9');
      await tester.enterText(field('Confirm password'), 'a long passphrase 9');
      await press(tester, 'Save password');
      expect(find.text('You are all set'), findsOneWidget);
    });
  });

  group('team (T-062)', () {
    testWidgets('owner invites with only grantable roles offered', (
      tester,
    ) async {
      final api = await signedIn(tester, owner: true);
      api.addMember('Ravi Kumar', 'ravi@firm.in');
      await tester.tap(find.text('Team'));
      await tester.pumpAndSettle();
      expect(find.text('Ravi Kumar'), findsOneWidget);
      await press(tester, 'Invite member');
      await tester.tap(find.text('Role'));
      await tester.pumpAndSettle();
      expect(find.text('Owner'), findsNothing); // not grantable by this user
      await tester.tap(find.text('Advisor').last);
      await tester.pumpAndSettle();
      await tester.enterText(field('Full name'), 'Neha Shah');
      await tester.enterText(field('Work email'), 'neha@firm.in');
      await press(tester, 'Send invitation');
      expect(find.text('Invitation sent'), findsOneWidget);
      expect(find.text('Neha Shah'), findsOneWidget);
      expect(find.text('Invited'), findsOneWidget);
    });

    testWidgets('advisors see the denied state on the team page', (
      tester,
    ) async {
      await signedIn(tester);
      await tester.tap(find.text('Team'));
      await tester.pumpAndSettle();
      expect(find.text('Invite member'), findsNothing);
    });
  });

  group('section form paths', () {
    test('write and read nested API paths', () {
      final data = <String, dynamic>{};
      writePath(data, 'registered_address.city', 'Pune');
      writePath(data, 'professional_registrations.0.body', 'ICAI');
      writePath(data, 'professional_registrations.0.number', '123');
      expect(data, {
        'registered_address': {'city': 'Pune'},
        'professional_registrations': [
          {'body': 'ICAI', 'number': '123'},
        ],
      });
      expect(readPath(data, 'professional_registrations.0.number'), '123');
      expect(readPath(data, 'missing.path'), isNull);
    });
  });
}
