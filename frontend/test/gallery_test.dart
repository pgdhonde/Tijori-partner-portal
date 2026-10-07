import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:tijori_partner/design_system/theme.dart';
import 'package:tijori_partner/features/dev/gallery_screen.dart';

void main() {
  testWidgets('gallery renders every component without errors', (tester) async {
    tester.view.physicalSize = const Size(1440, 4000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      MaterialApp(theme: buildTheme(), home: const GalleryScreen()),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(find.text('Buttons'), findsOneWidget);
    expect(find.text('Revoked'), findsWidgets); // grant and device key
  });
}
