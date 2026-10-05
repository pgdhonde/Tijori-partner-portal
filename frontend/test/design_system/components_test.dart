import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/components/tj_fields.dart';
import 'package:tijori_partner/design_system/components/tj_nav.dart';
import 'package:tijori_partner/design_system/components/tj_table.dart';
import 'package:tijori_partner/design_system/status_presenter.dart';
import 'package:tijori_partner/design_system/theme.dart';

Future<void> pump(
  WidgetTester tester,
  Widget child, {
  Size size = const Size(1440, 900),
  bool settle = true,
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    MaterialApp(
      theme: buildTheme(),
      home: Scaffold(body: child),
    ),
  );
  // Spinners animate forever, so busy states must not wait to settle.
  settle ? await tester.pumpAndSettle() : await tester.pump();
}

class _Family {
  const _Family(this.id, this.name, this.readiness);
  final String id;
  final String name;
  final int readiness;
}

void main() {
  group('TjButton', () {
    testWidgets('busy state blocks taps and is announced', (tester) async {
      var taps = 0;
      await pump(
        tester,
        TjButton(label: 'Save', busy: true, onPressed: () => taps++),
        settle: false,
      );
      await tester.tap(find.byType(TjButton));
      expect(taps, 0);
      expect(find.bySemanticsLabel('Save, in progress'), findsOneWidget);
    });

    testWidgets('meets the 48 px minimum height', (tester) async {
      await pump(
        tester,
        Center(
          child: TjButton(label: 'Go', onPressed: () {}),
        ),
      );
      expect(
        tester.getSize(find.byType(FilledButton)).height,
        greaterThanOrEqualTo(48),
      );
    });
  });

  group('TjTextField', () {
    testWidgets('shows a server error until the user edits the field', (
      tester,
    ) async {
      await pump(
        tester,
        const TjTextField(
          label: 'Password',
          serverError: 'Choose a stronger password.',
        ),
      );
      expect(find.text('Choose a stronger password.'), findsOneWidget);
      await tester.enterText(find.byType(TextFormField), 'x');
      await tester.pump();
      expect(find.text('Choose a stronger password.'), findsNothing);
    });

    testWidgets('obscured fields can be revealed', (tester) async {
      await pump(tester, const TjTextField(label: 'Password', obscure: true));
      expect(
        tester.widget<EditableText>(find.byType(EditableText)).obscureText,
        isTrue,
      );
      await tester.tap(find.byTooltip('Show Password'));
      await tester.pump();
      expect(
        tester.widget<EditableText>(find.byType(EditableText)).obscureText,
        isFalse,
      );
    });
  });

  group('status', () {
    testWidgets('chips show text and announce the status', (tester) async {
      await pump(
        tester,
        const TjStatusChip(kind: StatusKind.grant, code: 'REVOKED'),
      );
      expect(find.text('Revoked by family'), findsOneWidget);
      expect(
        find.bySemanticsLabel('Status: Revoked by family'),
        findsOneWidget,
      );
    });

    test('unknown codes degrade to a neutral label instead of failing', () {
      final view = StatusPresenter.of(StatusKind.request, 'SOMETHING_NEW');
      expect(view.label, 'SOMETHING_NEW');
    });

    test('presenter covers every status the API defines (design §15)', () {
      const api = {
        StatusKind.organisation: [
          'DRAFT',
          'SUBMITTED',
          'UNDER_REVIEW',
          'ADDITIONAL_INFO_REQUIRED',
          'APPROVED',
          'ACTIVE',
          'SUSPENDED',
          'REJECTED',
          'TERMINATED',
        ],
        StatusKind.user: [
          'INVITED',
          'ACTIVE',
          'LOCKED',
          'DISABLED',
          'OFFBOARDED',
        ],
        StatusKind.familyLink: [
          'PENDING_CUSTOMER_ACCEPTANCE',
          'ACTIVE',
          'PAUSED',
          'ENDED',
        ],
        StatusKind.file: [
          'AWAITING_UPLOAD',
          'PENDING_SCAN',
          'CLEAN',
          'INFECTED',
          'REJECTED',
        ],
        StatusKind.request: [
          'DRAFT',
          'SENT',
          'VIEWED',
          'PARTIALLY_COMPLETED',
          'SUBMITTED',
          'REVIEWED',
          'ACCEPTED',
          'NEEDS_CLARIFICATION',
          'CLOSED',
          'CANCELLED',
        ],
        StatusKind.consent: [
          'DRAFT',
          'PENDING',
          'APPROVED',
          'PARTIALLY_APPROVED',
          'DENIED',
          'EXPIRED',
          'CANCELLED',
        ],
        StatusKind.grant: ['SCHEDULED', 'ACTIVE', 'EXPIRED', 'REVOKED'],
      };
      for (final entry in api.entries) {
        expect(
          StatusPresenter.codes(entry.key).toSet(),
          entry.value.toSet(),
          reason: '${entry.key}',
        );
      }
    });
  });

  group('feedback', () {
    testWidgets('confirm dialog resolves only on an explicit confirm', (
      tester,
    ) async {
      bool? result;
      await pump(
        tester,
        Builder(
          builder: (context) => TjButton(
            label: 'Remove',
            onPressed: () async => result = await showTjConfirm(
              context,
              title: 'Remove member?',
              message: 'They lose access immediately.',
              confirmLabel: 'Remove',
              destructive: true,
            ),
          ),
        ),
      );
      await tester.tap(find.text('Remove'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      expect(result, isFalse);
      await tester.tap(find.text('Remove'));
      await tester.pumpAndSettle();
      await tester.tap(
        find.descendant(
          of: find.byType(AlertDialog),
          matching: find.text('Remove'),
        ),
      );
      await tester.pumpAndSettle();
      expect(result, isTrue);
    });

    testWidgets('denied state never mentions whether an item exists', (
      tester,
    ) async {
      await pump(tester, const TjDeniedState());
      expect(find.textContaining('not found'), findsNothing);
      expect(find.text('You do not have access'), findsOneWidget);
    });
  });

  group('TjTable', () {
    const families = [
      _Family('a', 'Mehta Family', 54),
      _Family('b', 'Rao Family', 81),
    ];
    List<TjColumn<_Family>> columns() => [
      TjColumn(
        label: 'Family',
        cell: (f) => Text(f.name),
        flex: 3,
        sortKey: 'display_name',
      ),
      TjColumn(
        label: 'Readiness',
        cell: (f) => Text('${f.readiness}%'),
        hideBelowWidth: 600,
      ),
    ];

    testWidgets('renders rows and toggles sort through the API sort param', (
      tester,
    ) async {
      final sorts = <String>[];
      var sort = const TjSort('display_name');
      await pump(
        tester,
        StatefulBuilder(
          builder: (context, setState) => TjTable<_Family>(
            columns: columns(),
            rows: families,
            rowKey: (f) => f.id,
            sort: sort,
            onSort: (s) => setState(() {
              sort = s;
              sorts.add(s.param);
            }),
          ),
        ),
      );
      expect(find.text('Mehta Family'), findsOneWidget);
      expect(find.bySemanticsLabel('Family, ascending'), findsOneWidget);
      await tester.tap(find.bySemanticsLabel('Family, ascending'));
      await tester.pump();
      expect(sorts, ['-display_name']);
      expect(
        find.bySemanticsLabel('Readiness, not sorted'),
        findsNothing,
      ); // not sortable
    });

    testWidgets('load more, empty, loading and error states', (tester) async {
      var loads = 0;
      await pump(
        tester,
        TjTable<_Family>(
          columns: columns(),
          rows: families,
          rowKey: (f) => f.id,
          hasMore: true,
          onLoadMore: () => loads++,
        ),
      );
      await tester.tap(find.text('Load more'));
      expect(loads, 1);

      await pump(
        tester,
        TjTable<_Family>(
          columns: columns(),
          rows: const [],
          rowKey: (f) => f.id,
        ),
      );
      expect(find.text('Nothing here yet'), findsOneWidget);

      await pump(
        tester,
        TjTable<_Family>(
          columns: columns(),
          rows: const [],
          rowKey: (f) => f.id,
          loading: true,
        ),
      );
      expect(find.bySemanticsLabel('Loading'), findsWidgets);

      var retried = 0;
      await pump(
        tester,
        TjTable<_Family>(
          columns: columns(),
          rows: const [],
          rowKey: (f) => f.id,
          error: 'Cannot reach Tijori.',
          onRetry: () => retried++,
        ),
      );
      await tester.tap(find.text('Try again'));
      expect(retried, 1);
    });

    testWidgets('rows open by tap and by keyboard', (tester) async {
      final opened = <String>[];
      await pump(
        tester,
        TjTable<_Family>(
          columns: columns(),
          rows: families,
          rowKey: (f) => f.id,
          onRowTap: (f) => opened.add(f.id),
          rowLabel: (f) => '${f.name}, readiness ${f.readiness}',
        ),
      );
      await tester.tap(find.text('Rao Family'));
      expect(opened, ['b']);
      expect(
        find.bySemanticsLabel('Mehta Family, readiness 54'),
        findsOneWidget,
      );
      await tester.sendKeyEvent(LogicalKeyboardKey.tab);
      await tester.sendKeyEvent(LogicalKeyboardKey.tab);
      await tester.sendKeyEvent(LogicalKeyboardKey.enter);
      await tester.pump();
      expect(opened.length, greaterThanOrEqualTo(2));
    });

    testWidgets('secondary columns hide on narrow screens', (tester) async {
      await pump(
        tester,
        TjTable<_Family>(
          columns: columns(),
          rows: families,
          rowKey: (f) => f.id,
        ),
        size: const Size(500, 900),
      );
      expect(find.text('Readiness'), findsNothing);
      expect(find.text('Family'), findsOneWidget);
    });
  });

  group('TjNavigation', () {
    const groups = [
      TjNavGroup(null, [TjNavItem('Dashboard', '/dashboard', Icons.dashboard)]),
      TjNavGroup('Clients', [TjNavItem('Families', '/families', Icons.groups)]),
    ];
    Widget nav(List<String> visited) => TjNavigation(
      groups: groups,
      location: '/families/fam_1',
      onNavigate: visited.add,
      child: const Text('page'),
    );

    for (final (width, kind) in [
      (1440.0, 'sidebar'),
      (1000.0, 'rail'),
      (600.0, 'drawer'),
    ]) {
      testWidgets('uses a $kind at ${width.toInt()} px', (tester) async {
        final visited = <String>[];
        tester.view.physicalSize = Size(width, 900);
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.reset);
        await tester.pumpWidget(
          MaterialApp(theme: buildTheme(), home: nav(visited)),
        );
        expect(
          find.byType(NavigationRail),
          kind == 'rail' ? findsOneWidget : findsNothing,
        );
        expect(
          find.text('CLIENTS'),
          kind == 'sidebar' ? findsOneWidget : findsNothing,
        );
        if (kind == 'drawer') {
          await tester.tap(find.byTooltip('Open navigation menu'));
          await tester.pumpAndSettle();
          await tester.tap(find.text('Dashboard'));
          await tester.pumpAndSettle();
          expect(visited, ['/dashboard']);
        }
        if (kind == 'sidebar') {
          final tile = tester.widget<ListTile>(
            find.widgetWithText(ListTile, 'Families'),
          );
          expect(
            tile.selected,
            isTrue,
          ); // nested path keeps its section selected
        }
      });
    }
  });
}
