import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:tijori_partner/app/shell.dart';

import 'support/app_harness.dart';

void main() {
  testWidgets('shell renders brand and phase 1 navigation', (tester) async {
    await signedIn(tester);
    expect(find.text('Tijori Partner'), findsOneWidget);
    for (final item in phaseOneNavigation) {
      expect(find.widgetWithText(ListTile, item.label), findsOneWidget);
    }
    await tester.tap(
      find.widgetWithText(ListTile, 'Support'),
    ); // not built yet (Phase 2)
    await tester.pumpAndSettle();
    expect(find.text(PlaceholderPage.notBuiltMessage), findsOneWidget);
  });

  testWidgets('nav targets are at least 44 px tall', (tester) async {
    await signedIn(tester);
    final tiles = find.byType(ListTile);
    for (var i = 0; i < tiles.evaluate().length; i++) {
      expect(tester.getSize(tiles.at(i)).height, greaterThanOrEqualTo(44));
    }
  });
}
