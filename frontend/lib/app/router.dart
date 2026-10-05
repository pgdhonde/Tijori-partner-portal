import 'package:flutter/foundation.dart' show kDebugMode;
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:tijori_partner/app/shell.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/enrol_screen.dart';
import 'package:tijori_partner/features/auth/login_screen.dart';
import 'package:tijori_partner/features/auth/mfa_screen.dart';
import 'package:tijori_partner/features/dev/gallery_screen.dart';
import 'package:tijori_partner/features/settings/security_screen.dart';

/// Routes and auth redirects.
///
/// Redirects are UX only: every API call is authorised by the server
/// (PRIN-06), so a user who bypasses a redirect sees errors, never data.
final routerProvider = Provider<GoRouter>((ref) {
  final refresh = ValueNotifier<AuthState>(ref.read(authControllerProvider));
  ref
    ..listen<AuthState>(
      authControllerProvider,
      (_, next) => refresh.value = next,
    )
    ..onDispose(refresh.dispose);

  return GoRouter(
    initialLocation: '/dashboard',
    refreshListenable: refresh,
    redirect: (context, state) {
      final auth = ref.read(authControllerProvider);
      final at = state.matchedLocation;
      final target = switch (auth) {
        AuthRestoring() => '/starting',
        SignedOut() => '/sign-in',
        MfaRequired() => '/sign-in/verify',
        EnrolmentRequired() => '/sign-in/setup',
        SignedIn() => null,
      };
      if (kDebugMode && at == '/dev/gallery') return null; // dev-only tool
      if (target != null) return at == target ? null : target;
      // Signed in: keep users out of the sign-in pages.
      return at.startsWith('/sign-in') || at == '/starting'
          ? '/dashboard'
          : null;
    },
    routes: [
      GoRoute(
        path: '/starting',
        builder: (_, _) => const Scaffold(
          body: Center(child: CircularProgressIndicator()),
        ),
      ),
      if (kDebugMode)
        GoRoute(path: '/dev/gallery', builder: (_, _) => const GalleryScreen()),
      GoRoute(path: '/sign-in', builder: (_, _) => const LoginScreen()),
      GoRoute(path: '/sign-in/verify', builder: (_, _) => const MfaScreen()),
      GoRoute(path: '/sign-in/setup', builder: (_, _) => const EnrolScreen()),
      ShellRoute(
        builder: (context, state, child) =>
            AppShell(location: state.uri.path, child: child),
        routes: [
          GoRoute(
            path: '/settings',
            builder: (_, _) => const SecurityScreen(),
          ),
          for (final item in phaseOneNavigation)
            if (item.path != '/settings')
              GoRoute(
                path: item.path,
                builder: (context, state) => PlaceholderPage(item: item),
              ),
        ],
      ),
    ],
  );
});
