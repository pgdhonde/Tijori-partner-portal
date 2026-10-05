import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/app/router.dart';
import 'package:tijori_partner/design_system/theme.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';

class TijoriPartnerApp extends ConsumerStatefulWidget {
  const TijoriPartnerApp({super.key});

  @override
  ConsumerState<TijoriPartnerApp> createState() => _TijoriPartnerAppState();
}

class _TijoriPartnerAppState extends ConsumerState<TijoriPartnerApp> {
  @override
  void initState() {
    super.initState();
    // Resume a live session from the HttpOnly refresh cookie, if any.
    unawaited(
      Future.microtask(
        () => ref.read(authControllerProvider.notifier).restore(),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return MaterialApp.router(
      title: 'Tijori Partner',
      debugShowCheckedModeBanner: false,
      theme: buildTheme(),
      routerConfig: ref.watch(routerProvider),
    );
  }
}
