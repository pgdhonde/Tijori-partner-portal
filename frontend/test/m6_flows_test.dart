import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:tijori_partner/features/audit/audit_api.dart';

import 'support/app_harness.dart';
import 'support/fake_api.dart';

Future<void> open(WidgetTester tester, String text) async {
  final target = find.text(text).first;
  await tester.ensureVisible(target);
  await tester.pump(const Duration(milliseconds: 300));
  await tester.tap(target);
  await tester.pumpAndSettle();
}

Future<FakePartnerApi> owner(
  WidgetTester tester, {
  void Function(FakePartnerApi api)? setUp,
  List<String>? opened,
}) async {
  final api = FakePartnerApi(owner: true);
  setUp?.call(api);
  await pumpApp(
    tester,
    api: api,
    extraOverrides: [
      downloadOpenerProvider.overrideWithValue((url) => opened?.add(url)),
    ],
  );
  await signInWithTotp(tester);
  return api;
}

void main() {
  group('audit logs (T-130)', () {
    testWidgets('lists events and filters by result', (tester) async {
      await owner(
        tester,
        setUp: (api) => api
          ..addAuditEvent('aud_1')
          ..addAuditEvent(
            'aud_2',
            eventType: 'auth.login_failed',
            result: 'DENIED',
          ),
      );
      await open(tester, 'Audit logs');
      expect(find.text('share.key_released'), findsOneWidget);
      expect(find.text('auth.login_failed'), findsOneWidget);
      expect(find.text('Ravi Shah (ADVISOR)'), findsNWidgets(2));
      expect(find.text('203.0.113.0/24'), findsNWidgets(2));
      await tester.tap(find.text('Any result'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Denied').last);
      await tester.pumpAndSettle();
      expect(find.text('share.key_released'), findsNothing);
      expect(find.text('auth.login_failed'), findsOneWidget);
    });

    testWidgets('export: step-up, polling, download', (tester) async {
      final opened = <String>[];
      final api = await owner(
        tester,
        opened: opened,
        setUp: (api) => api
          ..addAuditEvent('aud_1')
          ..stepUpFresh = false
          ..exportPollsBeforeReady = 1,
      );
      await open(tester, 'Audit logs');
      await tester.tap(find.widgetWithText(OutlinedButton, 'Export'));
      // The button spins while busy, so pump in steps rather than settle.
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      expect(find.text('Confirm it is you'), findsOneWidget); // step-up
      await tester.enterText(find.byType(TextField).last, FakePartnerApi.totp);
      await tester.tap(find.widgetWithText(FilledButton, 'Confirm'));
      for (var i = 0; i < 8; i++) {
        await tester.pump(const Duration(milliseconds: 500)); // one 2 s poll
      }
      expect(api.auditExports.single['status'], 'READY');
      expect(opened, ['https://s3.test/export.csv?X-Amz-Expires=900']);
      expect(find.textContaining('Export ready: 1 events'), findsOneWidget);
    });

    testWidgets('people without audit access see a denial', (tester) async {
      await signedIn(tester); // an advisor
      await open(tester, 'Audit logs');
      expect(find.text('You do not have access'), findsOneWidget);
    });
  });

  group('offboarding (T-125)', () {
    testWidgets('blocked until work is reassigned, then follow-up', (
      tester,
    ) async {
      final api = await owner(
        tester,
        setUp: (api) => api
          ..addMember('Ravi Shah', 'ravi@rao.in')
          ..addMember('Neha Joshi', 'neha@rao.in'),
      );
      await open(tester, 'Team');
      await tester.tap(find.widgetWithText(TextButton, 'Offboard').first);
      await tester.pumpAndSettle();
      expect(find.text('Offboard Ravi Shah?'), findsOneWidget);
      await tester.tap(find.widgetWithText(FilledButton, 'Offboard'));
      await tester.pumpAndSettle();
      // The server answered BLOCKED: one family needs a new owner.
      expect(
        find.text('Choose who takes over each item first'),
        findsOneWidget,
      );
      expect(api.offboardings, hasLength(1));
      expect(api.team.first['status'], 'ACTIVE');
      await tester.tap(find.text('Family lnk_01'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Neha Joshi').last);
      await tester.pumpAndSettle();
      await tester.tap(
        find.widgetWithText(FilledButton, 'Reassign and offboard'),
      );
      await tester.pumpAndSettle();
      expect(api.team.first['status'], 'OFFBOARDED');
      final plan =
          api.offboardings.last['reassignments'] as Map<String, dynamic>;
      expect(plan['families'], [
        {'family_link_id': 'lnk_01', 'to_user_id': 'pus_3'},
      ]);
      expect(find.text('Ask families for access again'), findsOneWidget);
      expect(find.text('Now with Neha Joshi'), findsOneWidget);
    });
  });
}
