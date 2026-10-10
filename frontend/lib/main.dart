import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_web_plugins/url_strategy.dart';
import 'package:tijori_partner/app/app.dart';
import 'package:tijori_partner/core/url_token.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  // Real paths (/accept-invitation), not #/ routes: emailed links carry their
  // one-time token in the fragment, which never reaches any server log.
  usePathUrlStrategy();
  captureLaunchToken(); // before the router can rewrite the URL
  // Screen readers need the semantics tree on web (REQ-UX-002); E2E tests
  // select elements by it too.
  SemanticsBinding.instance.ensureSemantics();
  runApp(const ProviderScope(child: TijoriPartnerApp()));
}
