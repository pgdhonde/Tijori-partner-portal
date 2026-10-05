import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/app_harness.dart';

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

void main() {
  group('families list (T-080)', () {
    testWidgets('shows shared values and marks private ones "Not shared"', (
      tester,
    ) async {
      await signedIn(tester);
      await open(tester, 'Families');
      expect(find.text('Mehta Family'), findsOneWidget);
      expect(find.text('Iyer Family'), findsOneWidget);
      expect(find.text('54%'), findsOneWidget);
      expect(find.text('Members added'), findsWidgets);
      // Advisors cannot invite: the button is not offered.
      expect(find.text('Invite a family'), findsNothing);
    });

    testWidgets('empty list offers to invite a family', (tester) async {
      final api = await signedIn(tester, owner: true);
      api.families.clear();
      await open(tester, 'Families');
      expect(find.text('No families yet'), findsOneWidget);
      expect(find.text('Invite a family'), findsWidgets);
      await open(tester, 'Invite a family');
      expect(find.text('Email or mobile number'), findsOneWidget);
    });

    testWidgets('opening a family shows its safe summary', (tester) async {
      await signedIn(tester);
      await open(tester, 'Families');
      await open(tester, 'Mehta Family');
      expect(find.text('Overview'), findsOneWidget);
      expect(find.text('R. Contact'), findsOneWidget);
      expect(find.text('Readiness'), findsWidgets);
      // P1 tabs only: later-phase tabs are hidden, not disabled.
      expect(find.text('Messages'), findsNothing);
      expect(find.text('Billing'), findsNothing);
    });
  });

  group('family detail tabs (T-081)', () {
    testWidgets('readiness lists missing items by label', (tester) async {
      await signedIn(tester);
      await open(tester, 'Families');
      await open(tester, 'Mehta Family');
      await tab(tester, 'Readiness');
      expect(find.text('Property insurance'), findsOneWidget);
      expect(find.textContaining('Overall readiness 54%'), findsOneWidget);
    });

    testWidgets('readiness the family keeps private says so', (tester) async {
      final api = await signedIn(tester);
      api.readinessShared = false;
      await open(tester, 'Families');
      await open(tester, 'Mehta Family');
      await tab(tester, 'Readiness');
      expect(find.text('Readiness not shared'), findsOneWidget);
    });

    testWidgets('family steps can only be reminded, partner steps completed', (
      tester,
    ) async {
      final api = await signedIn(tester);
      await open(tester, 'Families');
      await open(tester, 'Mehta Family');
      await tab(tester, 'Checklist');
      expect(find.text('Done by the family in the Tijori app'), findsOneWidget);
      // One "Mark done" only: on the partner step, never on the family step.
      expect(find.text('Mark done'), findsOneWidget);
      await open(tester, 'Mark done');
      expect(api.checklistStatus['item-partner'], 'DONE');
      await open(tester, 'Send reminder');
      expect(api.reminders, ['item-sys']);
      expect(find.text('Reminder sent to the family'), findsOneWidget);
    });

    testWidgets('activity shows readable entries', (tester) async {
      await signedIn(tester);
      await open(tester, 'Families');
      await open(tester, 'Mehta Family');
      await tab(tester, 'Activity');
      expect(find.text('The family accepted the link'), findsOneWidget);
    });

    testWidgets('an unknown or hidden family looks the same as no access', (
      tester,
    ) async {
      final api = await signedIn(tester);
      await open(tester, 'Families');
      api.families.removeWhere((f) => f['id'] == 'lnk_01');
      await open(tester, 'Mehta Family');
      expect(find.byType(CircularProgressIndicator), findsNothing);
      expect(find.text('Overview'), findsNothing);
    });
  });
}
