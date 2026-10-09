import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:tijori_partner/app/idle_timeout.dart';
import 'package:tijori_partner/design_system/components/tj_nav.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_models.dart';
import 'package:tijori_partner/features/notifications/notifications.dart';
import 'package:tijori_partner/features/onboarding/onboarding_api.dart';

/// Phase 1 navigation (design §19.3). Later-phase items stay hidden until
/// they are delivered (REQ-UX-001).
const List<TjNavGroup> phaseOneNavGroups = [
  TjNavGroup(null, [
    TjNavItem('Dashboard', '/dashboard', Icons.space_dashboard_outlined),
  ]),
  TjNavGroup('Clients', [
    TjNavItem('Families', '/families', Icons.groups_outlined),
    TjNavItem('Onboarding', '/onboarding-checklists', Icons.checklist_outlined),
    TjNavItem('Readiness', '/readiness', Icons.insights_outlined),
  ]),
  TjNavGroup('Work', [
    TjNavItem('Requests', '/requests', Icons.assignment_outlined),
    TjNavItem('Documents', '/documents', Icons.description_outlined),
    TjNavItem('Tasks', '/tasks', Icons.task_alt_outlined),
  ]),
  TjNavGroup('Growth', [
    TjNavItem('Referrals', '/referrals', Icons.share_outlined),
    TjNavItem('Marketing assets', '/marketing-assets', Icons.campaign_outlined),
  ]),
  TjNavGroup('Revenue', [
    TjNavItem(
      'Earnings',
      '/revenue/earnings',
      Icons.account_balance_wallet_outlined,
    ),
    TjNavItem('Commissions', '/revenue/commissions', Icons.payments_outlined),
  ]),
  TjNavGroup('Organisation', [
    TjNavItem('Team', '/org/team', Icons.badge_outlined),
    TjNavItem('Roles', '/org/roles', Icons.admin_panel_settings_outlined),
    TjNavItem('Branches', '/org/branches', Icons.apartment_outlined),
  ]),
  TjNavGroup('Compliance', [
    TjNavItem(
      'Permissions',
      '/compliance/permissions',
      Icons.verified_user_outlined,
    ),
    TjNavItem('Audit logs', '/compliance/audit', Icons.history_outlined),
    TjNavItem('Agreements', '/compliance/agreements', Icons.gavel_outlined),
  ]),
  TjNavGroup(null, [
    TjNavItem('Support', '/support', Icons.support_agent_outlined),
    TjNavItem('Settings', '/settings', Icons.settings_outlined),
  ]),
];

/// Navigation while the organisation is still onboarding (design §7.6).
const List<TjNavGroup> onboardingNavGroups = [
  TjNavGroup(null, [
    TjNavItem('Onboarding', '/onboarding', Icons.fact_check_outlined),
  ]),
  TjNavGroup('Organisation', [
    TjNavItem('Team', '/org/team', Icons.badge_outlined),
    TjNavItem('Agreements', '/compliance/agreements', Icons.gavel_outlined),
  ]),
  TjNavGroup(null, [
    TjNavItem('Settings', '/settings', Icons.settings_outlined),
  ]),
];

/// Every phase-1 destination, flattened (routing and tests).
final List<TjNavItem> phaseOneNavigation = [
  for (final g in phaseOneNavGroups) ...g.items,
];

/// Minimal layout shell. T-021 replaces the nav with the design-system nav
/// rail and responsive breakpoints.
class AppShell extends ConsumerWidget {
  const AppShell({required this.location, required this.child, super.key});
  final String location;
  final Widget child;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final auth = ref.watch(authControllerProvider);
    final me = auth is SignedIn ? auth.me : null;
    final controller = ref.read(authControllerProvider.notifier);
    return IdleTimeout(
      timeout: me?.idleTimeout ?? const Duration(minutes: 15),
      onTimeout: () => controller.logout(
        reason: 'You were signed out after a period of inactivity.',
      ),
      child: TjNavigation(
        groups: me != null && onboardingStatuses.contains(me.organisationStatus)
            ? onboardingNavGroups
            : phaseOneNavGroups,
        location: location,
        onNavigate: (path) => context.go(path),
        header: me == null
            ? null
            : _TopBar(me: me, onSignOut: controller.logout),
        child: me == null
            ? child
            : LiveScope(
                onSessionEnded: (reason) => controller.logout(reason: reason),
                child: child,
              ),
      ),
    );
  }
}

class _TopBar extends StatelessWidget {
  const _TopBar({required this.me, required this.onSignOut});

  final Me me;
  final Future<void> Function({String? reason}) onSignOut;

  @override
  Widget build(BuildContext context) {
    return DecoratedBox(
      decoration: const BoxDecoration(
        border: Border(bottom: BorderSide(color: TjColors.border)),
      ),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 32, vertical: 12),
        child: Row(
          children: [
            Expanded(
              child: Text(
                me.organisationName,
                style: const TextStyle(
                  fontSize: 16,
                  fontWeight: FontWeight.w600,
                  color: TjColors.ink,
                ),
              ),
            ),
            Text(
              me.fullName,
              style: const TextStyle(fontSize: 16, color: TjColors.inkMuted),
            ),
            const SizedBox(width: 8),
            const NotificationBell(),
            const SizedBox(width: 8),
            OutlinedButton.icon(
              style: OutlinedButton.styleFrom(minimumSize: const Size(0, 44)),
              icon: const Icon(Icons.logout),
              label: const Text('Sign out'),
              onPressed: onSignOut,
            ),
          ],
        ),
      ),
    );
  }
}

class PlaceholderPage extends StatelessWidget {
  const PlaceholderPage({required this.item, super.key});
  final TjNavItem item;

  static const notBuiltMessage =
      'Not built yet. This screen arrives with its task in tasks.md.';

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.all(32),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(item.label, style: theme.textTheme.headlineSmall),
          const SizedBox(height: 8),
          Text(
            notBuiltMessage,
            style: theme.textTheme.bodyLarge?.copyWith(
              color: TjColors.inkMuted,
            ),
          ),
        ],
      ),
    );
  }
}
