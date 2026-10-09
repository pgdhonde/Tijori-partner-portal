import 'package:flutter/foundation.dart' show kDebugMode;
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:tijori_partner/app/shell.dart';
import 'package:tijori_partner/features/audit/audit_screen.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/email_link_screens.dart';
import 'package:tijori_partner/features/auth/enrol_screen.dart';
import 'package:tijori_partner/features/auth/login_screen.dart';
import 'package:tijori_partner/features/auth/mfa_screen.dart';
import 'package:tijori_partner/features/commissions/commissions_screen.dart';
import 'package:tijori_partner/features/dashboard/dashboard_screen.dart';
import 'package:tijori_partner/features/dev/gallery_screen.dart';
import 'package:tijori_partner/features/families/families_screen.dart';
import 'package:tijori_partner/features/family_detail/family_detail_screen.dart';
import 'package:tijori_partner/features/onboarding/agreements_view.dart';
import 'package:tijori_partner/features/onboarding/apply_screen.dart';
import 'package:tijori_partner/features/onboarding/onboarding_api.dart';
import 'package:tijori_partner/features/onboarding/onboarding_screen.dart';
import 'package:tijori_partner/features/organisation/structure_screens.dart';
import 'package:tijori_partner/features/organisation/team_screen.dart';
import 'package:tijori_partner/features/referrals/marketing_assets_screen.dart';
import 'package:tijori_partner/features/referrals/referrals_screen.dart';
import 'package:tijori_partner/features/requests/requests_screen.dart';
import 'package:tijori_partner/features/settings/security_screen.dart';
import 'package:tijori_partner/features/sharing/documents_screen.dart';
import 'package:tijori_partner/features/sharing/permissions_screen.dart';
import 'package:tijori_partner/features/tasks/tasks_screen.dart';

/// Reachable without a session: the application form and emailed links.
const publicPaths = {
  '/apply',
  '/accept-invitation',
  '/forgot-password',
  '/reset-password',
};

/// What an organisation that is still onboarding may open (design §7.6).
const onboardingPaths = {
  '/onboarding',
  '/org/team',
  '/compliance/agreements',
  '/settings',
};

/// Screens built so far; other navigation items show a placeholder.
final Map<String, Widget Function()> builtScreens = {
  '/onboarding': OnboardingScreen.new,
  '/dashboard': DashboardScreen.new,
  '/tasks': TasksScreen.new,
  '/families': FamiliesScreen.new,
  '/requests': RequestsScreen.new,
  '/documents': DocumentsScreen.new,
  '/referrals': ReferralsScreen.new,
  '/marketing-assets': MarketingAssetsScreen.new,
  '/revenue/earnings': EarningsScreen.new,
  '/revenue/commissions': CommissionsScreen.new,
  '/compliance/permissions': PermissionsScreen.new,
  '/org/team': TeamScreen.new,
  '/org/roles': RolesScreen.new,
  '/org/branches': BranchesScreen.new,
  '/compliance/agreements': AgreementsPage.new,
  '/compliance/audit': AuditScreen.new,
  '/settings': SecurityScreen.new,
};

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
      if (publicPaths.contains(at) && auth is! AuthRestoring) return null;
      if (target != null) return at == target ? null : target;
      // Signed in: keep users out of the sign-in pages.
      final onboarding =
          auth is SignedIn &&
          onboardingStatuses.contains(auth.me.organisationStatus);
      if (at.startsWith('/sign-in') || at == '/starting') {
        return onboarding ? '/onboarding' : '/dashboard';
      }
      if (onboarding && !onboardingPaths.contains(at)) return '/onboarding';
      return null;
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
      GoRoute(path: '/apply', builder: (_, _) => const ApplyScreen()),
      GoRoute(
        path: '/accept-invitation',
        builder: (_, _) => const AcceptInvitationScreen(),
      ),
      GoRoute(
        path: '/forgot-password',
        builder: (_, _) => const ForgotPasswordScreen(),
      ),
      GoRoute(
        path: '/reset-password',
        builder: (_, _) => const ResetPasswordScreen(),
      ),
      ShellRoute(
        builder: (context, state, child) =>
            AppShell(location: state.uri.path, child: child),
        routes: [
          GoRoute(
            path: '/onboarding',
            builder: (_, _) => const OnboardingScreen(),
          ),
          GoRoute(
            path: '/tasks/:id',
            builder: (_, state) => TasksScreen(
              key: ValueKey(state.pathParameters['id']),
              openTaskId: state.pathParameters['id'],
            ),
          ),
          GoRoute(
            path: '/requests/:id',
            builder: (_, state) => RequestDetailScreen(
              key: ValueKey(state.pathParameters['id']),
              requestId: state.pathParameters['id']!,
            ),
          ),
          GoRoute(
            path: '/families/:id',
            redirect: (_, state) =>
                '/families/${state.pathParameters['id']}/overview',
          ),
          GoRoute(
            path: '/families/:id/:tab',
            builder: (_, state) => FamilyDetailScreen(
              key: ValueKey(state.pathParameters['id']),
              familyId: state.pathParameters['id']!,
              tab: state.pathParameters['tab'],
            ),
          ),
          for (final item in phaseOneNavigation)
            GoRoute(
              path: item.path,
              builder: (context, state) =>
                  builtScreens[item.path]?.call() ??
                  PlaceholderPage(item: item),
            ),
        ],
      ),
    ],
  );
});
