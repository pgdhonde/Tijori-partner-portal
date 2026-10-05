import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/app/app.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  // Screen readers need the semantics tree on web (REQ-UX-002); E2E tests
  // select elements by it too.
  SemanticsBinding.instance.ensureSemantics();
  runApp(const ProviderScope(child: TijoriPartnerApp()));
}
