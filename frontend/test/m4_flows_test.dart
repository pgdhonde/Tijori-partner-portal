import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/app_harness.dart';
import 'support/fake_api.dart';
import 'support/fake_key_store.dart';

Future<void> open(WidgetTester tester, String text) async {
  final target = find.text(text).first;
  await tester.ensureVisible(target);
  await tester.pump(const Duration(milliseconds: 300));
  await tester.tap(target);
  await tester.pumpAndSettle();
}

Future<void> tab(WidgetTester tester, String label) async {
  await tester.tap(find.widgetWithText(Tab, label));
  await tester.pumpAndSettle();
}

Future<void> family(WidgetTester tester) async {
  await open(tester, 'Families');
  await open(tester, 'Mehta Family');
}

void main() {
  group('requests (T-100)', () {
    testWidgets('compose a draft from the family page, then send it', (
      tester,
    ) async {
      final api = await signedIn(tester);
      await family(tester);
      await tab(tester, 'Requests');
      expect(find.text('No requests'), findsOneWidget);
      await open(tester, 'New request');
      expect(find.text('New request for Mehta Family'), findsOneWidget);
      // Only schema codes can be picked; nothing chosen yet: cannot save.
      final save = find.widgetWithText(FilledButton, 'Save draft');
      expect(tester.widget<FilledButton>(save).onPressed, isNull);
      await tester.tap(find.widgetWithText(FilterChip, 'Lawyer'));
      await tester.pumpAndSettle();
      expect(find.text('Asha Rao (you)'), findsOneWidget);
      await tester.tap(save);
      await tester.pumpAndSettle();

      expect(find.text('REQ-2026-000001'), findsOneWidget);
      expect(find.text('Draft'), findsOneWidget);
      // Free text from partners is shown as text, never markup.
      expect(find.text('Please share <b>this</b>'), findsNothing);
      await open(tester, 'Send to family');
      expect(find.text('Sent'), findsOneWidget);
      expect(api.requests.single['status'], 'SENT');
      expect(api.calls, contains('POST /requests/irq_1/send'));
    });

    testWidgets('review answers, ask to clarify, then accept and close', (
      tester,
    ) async {
      final api = await signedIn(tester);
      api.addRequest(
        'irq_9',
        status: 'SUBMITTED',
        items: [
          FakePartnerApi.requestItem(
            'rqi_a',
            'Lawyer',
            status: 'RESPONDED',
            shares: ['shr_a'],
          ),
        ],
      );
      await open(tester, 'Requests');
      await open(tester, 'REQ-2026-000001');
      expect(find.text('Answered'), findsWidgets);
      expect(find.text('Open answer'), findsOneWidget);

      await tester.tap(find.widgetWithText(ChoiceChip, 'Ask to clarify'));
      await tester.pumpAndSettle();
      await open(tester, 'Save review');
      expect(
        find.text('Say what needs clarifying for each questioned item.'),
        findsOneWidget,
      );
      expect(api.requests.single['status'], 'SUBMITTED');

      await tester.tap(find.widgetWithText(ChoiceChip, 'Accept'));
      await tester.pumpAndSettle();
      await open(tester, 'Save review');
      expect(find.text('Accepted'), findsWidgets);
      await open(tester, 'Close request');
      expect(api.requests.single['status'], 'CLOSED');
      expect(find.text('Closed'), findsWidgets);
    });

    testWidgets('a stale version reloads instead of overwriting', (
      tester,
    ) async {
      final api = await signedIn(tester);
      final r = api.addRequest('irq_9', status: 'ACCEPTED');
      await open(tester, 'Requests');
      await open(tester, 'REQ-2026-000001');
      r['version'] = 5; // someone else changed it meanwhile
      await open(tester, 'Close request');
      expect(
        find.text('Someone else changed this request. It has been reloaded.'),
        findsOneWidget,
      );
      expect(r['status'], 'ACCEPTED');
    });
  });

  group('asking for access (T-101)', () {
    testWidgets('warns about broad requests and caps the duration', (
      tester,
    ) async {
      final api = await signedIn(tester);
      await family(tester);
      await open(tester, 'Ask for access');
      expect(find.text('Ask Mehta Family for access'), findsOneWidget);
      expect(
        find.text('This is a broad request. Ask for one detail where you can.'),
        findsOneWidget,
      );
      // Readiness review allows 30 days at most: 90 days is not offered.
      final duration = find.text('7 days');
      await tester.ensureVisible(duration);
      await tester.tap(duration);
      await tester.pumpAndSettle();
      expect(find.text('30 days'), findsWidgets);
      expect(find.text('90 days'), findsNothing);
      await tester.tap(find.text('7 days').last);
      await tester.pumpAndSettle();

      await open(tester, 'Send request');
      expect(find.text('Ask for broad access?'), findsOneWidget);
      await open(tester, 'Ask anyway');
      expect(api.consents.single['warnings'], ['BROAD_SCOPE']);
      expect(api.consents.single['recipients'], ['pus_01']);
      expect(
        find.text('Request sent. The family decides in the Tijori app.'),
        findsOneWidget,
      );
    });
  });

  group('shared documents (T-102)', () {
    Future<FakePartnerApi> withShare(
      WidgetTester tester, {
      FakeKeyStore? store,
      String? keyError,
    }) async {
      final api = await signedIn(tester, keyStore: store);
      api
        ..deviceKey = true
        ..shared.add(FakePartnerApi.sharedDoc('shr_a'))
        ..shareMeta['shr_a'] = FakePartnerApi.shareMetaFor('shr_a');
      if (keyError != null) api.shareKeyError['shr_a'] = keyError;
      await open(tester, 'Documents');
      await open(tester, 'Text');
      return api;
    }

    testWidgets('decrypts in the browser and reports the view', (
      tester,
    ) async {
      final store = FakeKeyStore();
      final api = await withShare(tester, store: store);
      expect(find.text('Lawyer: A. Shah'), findsOneWidget);
      expect(store.unwrapped.single.aad, 'shr_a');
      expect(api.shareEvents, ['shr_a VIEWED']);
      expect(api.calls, contains('GET /shares/shr_a/key'));
      // VIEW only: no download offered.
      expect(find.text('Download'), findsNothing);
    });

    testWidgets('a revoked grant explains itself', (tester) async {
      await withShare(
        tester,
        store: FakeKeyStore(),
        keyError: 'PERMISSION_REVOKED',
      );
      expect(find.text('The family revoked this access.'), findsOneWidget);
    });

    testWidgets('a new device waits for delivery', (tester) async {
      await withShare(
        tester,
        store: FakeKeyStore(),
        keyError: 'KEY_NOT_AUTHORISED',
      );
      expect(find.textContaining('Pending delivery to this device'), findsOne);
    });

    testWidgets('a decryption failure is reported, never shown', (
      tester,
    ) async {
      final api = await withShare(tester, store: FakeKeyStore(plaintext: null));
      expect(
        find.textContaining('could not be decrypted on this device'),
        findsOneWidget,
      );
      expect(api.shareEvents, ['shr_a DECRYPT_FAILED']);
    });

    testWidgets('without Web Crypto nothing is fetched', (tester) async {
      final api = await withShare(tester);
      expect(
        find.text('Open shared documents in a browser with Web Crypto.'),
        findsOneWidget,
      );
      expect(api.calls, isNot(contains('GET /shares/shr_a/key')));
    });
  });

  group('permissions (T-103)', () {
    testWidgets('lists my access with time left and lets me give it up', (
      tester,
    ) async {
      final api = await signedIn(tester);
      api.grants.add(FakePartnerApi.grant('pgr_1'));
      await open(tester, 'Permissions');
      expect(find.text('My access'), findsOneWidget);
      // Advisors do not hold grant.read: no organisation register.
      expect(find.text('Organisation register'), findsNothing);
      expect(find.textContaining('ends in 3 d'), findsOneWidget);
      await open(tester, 'Give up');
      await open(tester, 'Give up access');
      expect(api.grants.single['status'], 'REVOKED');
      expect(find.text('Revoked'), findsOneWidget);
    });
  });
}
