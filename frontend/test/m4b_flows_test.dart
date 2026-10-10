import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:tijori_partner/core/api/api_client.dart';
import 'package:tijori_partner/core/events/live_events.dart';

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

void main() {
  group('dashboard (T-110)', () {
    testWidgets('shows only the widgets the server returned', (tester) async {
      await signedIn(tester);
      await open(tester, 'Dashboard');
      expect(find.text('Assigned families'), findsOneWidget);
      expect(find.text('Tasks due this week'), findsOneWidget);
      // Explicit zero from the server: shown as 0, not hidden.
      expect(find.text('Awaiting family approval'), findsOneWidget);
      // Not returned (no capability): not shown at all.
      expect(find.text('Access ending this week'), findsNothing);
      expect(find.text('Request missing information'), findsOneWidget);
      expect(find.text('No follow-ups due today.'), findsOneWidget);
      // A list the server did not return is not rendered.
      expect(find.text('Recently shared with you'), findsNothing);

      await open(tester, 'Request missing information');
      expect(find.text('Mehta Family'), findsWidgets); // the family page
    });
  });

  group('tasks (T-111)', () {
    testWidgets('create, then move optimistically', (tester) async {
      final api = await signedIn(tester);
      await open(tester, 'Tasks');
      expect(find.text('No tasks'), findsOneWidget);
      await open(tester, 'New task');
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Title'),
        'Call about nominee details',
      );
      await open(tester, 'Create task');
      expect(find.text('Task created.'), findsOneWidget);
      expect(find.text('Call about nominee details'), findsOneWidget);

      await tester.tap(find.byTooltip('Change status'));
      await tester.pumpAndSettle();
      await open(tester, 'Mark in progress');
      expect(api.tasks.single['status'], 'IN_PROGRESS');
      expect(find.textContaining('In progress'), findsWidgets);
    });

    testWidgets('a conflicting move rolls back', (tester) async {
      final api = await signedIn(tester);
      final task = api.addTask('tsk_9');
      await open(tester, 'Tasks');
      task['version'] = 4; // someone else changed it
      await tester.tap(find.byTooltip('Change status'));
      await tester.pumpAndSettle();
      await open(tester, 'Mark completed');
      expect(
        find.text('Someone else changed this task. It has been reloaded.'),
        findsOneWidget,
      );
      expect(task['status'], 'OPEN');
    });

    testWidgets('board view groups by status', (tester) async {
      final api = await signedIn(tester);
      api
        ..addTask('tsk_1', title: 'First')
        ..addTask('tsk_2', title: 'Second', status: 'WAITING');
      await open(tester, 'Tasks');
      await open(tester, 'Board');
      expect(find.text('Waiting'), findsWidgets);
      expect(find.text('Second'), findsOneWidget);
    });
  });

  group('notifications (T-111)', () {
    testWidgets('bell shows unread, opens and marks read', (tester) async {
      final api = FakePartnerApi()
        ..addNotification('ntf_1')
        ..addNotification('ntf_2', read: true);
      await signedIn(tester, api: api);
      expect(find.byTooltip('Notifications, 1 unread'), findsOneWidget);
      await tester.tap(find.byIcon(Icons.notifications_outlined));
      await tester.pumpAndSettle();
      expect(find.text('Access approved'), findsNWidgets(2));
      await open(tester, 'Mark all read');
      expect(api.notifications.every((n) => n['read'] == true), isTrue);
      expect(find.byTooltip('Notifications'), findsOneWidget);
    });

    testWidgets('opening a notification follows its link', (tester) async {
      final api = FakePartnerApi()..addNotification('ntf_1');
      await signedIn(tester, api: api);
      await tester.tap(find.byIcon(Icons.notifications_outlined));
      await tester.pumpAndSettle();
      await open(tester, 'Access approved');
      expect(api.notifications.single['read'], isTrue);
      expect(api.calls, contains('GET /families/lnk_01'));
    });

    testWidgets('security notifications are locked on', (tester) async {
      final api = await signedIn(tester);
      await open(tester, 'Settings');
      await tester.scrollUntilVisible(
        find.text('A family revokes my access (always on, for your security)'),
        300,
        scrollable: find.byType(Scrollable).first,
      );
      final row = find.ancestor(
        of: find.text(
          'A new device key is added (always on, for your security)',
        ),
        matching: find.byType(Table),
      );
      expect(row, findsOneWidget);
      final switches = tester.widgetList<Switch>(find.byType(Switch)).toList();
      expect(switches.where((s) => s.onChanged == null).length, 6); // 3 × 2
      final toggle = find.byType(Switch).first; // ACCESS_EXPIRING in-app
      await tester.tap(toggle);
      await tester.pumpAndSettle();
      expect(api.preferences['ACCESS_EXPIRING'], {
        'in_app': false,
        'email': true,
      });
    });
  });

  group('live events (T-107)', () {
    test('parses event frames and skips heartbeats', () async {
      final events = await parseSse(
        Stream.fromIterable([
          'retry: 5000\n\n: ping\n\n',
          'event: access.revoked\ndata: {"type":"access.revoked",',
          '"share_ids":["shr_a"]}\n\nevent: notification\ndata: {"t',
          'itle":"x"}\n\n',
        ]),
      ).toList();
      expect(
        [for (final e in events) e.type],
        [
          'access.revoked',
          'notification',
        ],
      );
      expect(events.first.ids('share_ids'), ['shr_a']);
    });

    testWidgets('revocation removes the document from the list', (
      tester,
    ) async {
      final frames = StreamController<String>.broadcast();
      final api = FakePartnerApi()
        ..deviceKey = true
        ..shared.add(FakePartnerApi.sharedDoc('shr_a'))
        ..shareMeta['shr_a'] = FakePartnerApi.shareMetaFor('shr_a');
      await pumpApp(
        tester,
        keyStore: FakeKeyStore(),
        api: api,
        extraOverrides: [
          liveEventsProvider.overrideWith(
            (ref) => LiveEvents(
              ref.watch(apiClientProvider),
              opener: (_, _) => frames.stream,
            ),
          ),
        ],
      );
      await signInWithTotp(tester);
      await open(tester, 'Documents');
      expect(find.text('Text'), findsOneWidget);
      api.shared.clear(); // the family revoked: the server no longer lists it
      frames.add(
        'event: access.revoked\ndata: {"type":"access.revoked", '
        '"share_ids":["shr_a"], "permission_ids":["pgr_1"]}\n\n',
      );
      await tester.pumpAndSettle();
      expect(find.text('Text'), findsNothing);
      expect(find.text('Nothing shared with you yet'), findsOneWidget);
      await frames.close();
    });

    testWidgets('revocation purges an open document at once', (tester) async {
      final frames = StreamController<String>.broadcast();
      tester.view.physicalSize = const Size(1440, 1600);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final api = FakePartnerApi()
        ..deviceKey = true
        ..shared.add(FakePartnerApi.sharedDoc('shr_a'))
        ..shareMeta['shr_a'] = FakePartnerApi.shareMetaFor('shr_a');
      await pumpApp(
        tester,
        keyStore: FakeKeyStore(),
        api: api,
        extraOverrides: [
          liveEventsProvider.overrideWith(
            (ref) => LiveEvents(
              ref.watch(apiClientProvider),
              opener: (_, _) => frames.stream,
            ),
          ),
        ],
      );
      await signInWithTotp(tester);
      await open(tester, 'Documents');
      await open(tester, 'Text');
      expect(find.text('Lawyer: A. Shah'), findsOneWidget);
      frames.add(
        'event: access.revoked\ndata: {"type":"access.revoked", '
        '"share_ids":["shr_a"], "permission_ids":["pgr_1"]}\n\n',
      );
      await tester.pumpAndSettle();
      expect(find.text('Lawyer: A. Shah'), findsNothing);
      expect(find.text('The family revoked this access.'), findsOneWidget);
      await frames.close();
    });
  });
}
