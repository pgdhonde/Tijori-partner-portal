import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:tijori_partner/core/api/api_client.dart';
import 'package:tijori_partner/core/money.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';

/// Counter labels and where each tile leads. Only counters the server
/// returns are shown: missing ones are widgets the user may not see
/// (REQ-DASH-002); zeros are real zeros (REQ-DASH-006).
const _tiles = <String, (String, String)>{
  'assigned_families': ('Assigned families', '/families'),
  'active_clients': ('Active clients', '/families'),
  'pending_invitations': ('Pending invitations', '/families'),
  'onboarding_in_progress': ('Onboarding in progress', '/families'),
  'documents_requested_open': ('Documents requested', '/documents'),
  'awaiting_customer_approval': ('Awaiting family approval', '/requests'),
  'tasks_due_7d': ('Tasks due this week', '/tasks'),
  'readiness_improvements_30d': ('Readiness improved (30 days)', '/families'),
  'expiring_permissions_7d': (
    'Access ending this week',
    '/compliance/permissions',
  ),
  'new_referrals_30d': ('New referrals (30 days)', '/referrals'),
  'revenue_this_month_minor': (
    'Referral revenue this month',
    '/revenue/earnings',
  ),
  'commission_payable_minor': ('Commission approved', '/revenue/commissions'),
};

/// Counters ending in `_minor` are amounts in paise.
String _tileValue(String key, int value) =>
    key.endsWith('_minor') ? formatInr(value, paise: false) : '$value';

class Dashboard {
  const Dashboard(this.counters, this.lists, this.freshness);
  factory Dashboard.fromJson(Map<String, dynamic> json) => Dashboard(
    (json['counters'] as Map<String, dynamic>).cast<String, int>(),
    {
      for (final e in (json['lists'] as Map<String, dynamic>).entries)
        e.key: [
          for (final item in e.value as List<dynamic>)
            item as Map<String, dynamic>,
        ],
    },
    json['freshness_s'] as int,
  );
  final Map<String, int> counters;
  final Map<String, List<Map<String, dynamic>>> lists;
  final int freshness;
}

final FutureProvider<Dashboard> dashboardProvider =
    FutureProvider.autoDispose<Dashboard>(
      (ref) async => Dashboard.fromJson(
        await ref.watch(apiClientProvider).get('/dashboard'),
      ),
    );

/// Dashboard (T-110): counters, actionable lists and next-best actions,
/// each linking to the full list it summarises.
class DashboardScreen extends ConsumerWidget {
  const DashboardScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final dashboard = ref.watch(dashboardProvider);
    return RefreshIndicator(
      onRefresh: () => ref.refresh(dashboardProvider.future),
      child: ListView(
        padding: const EdgeInsets.all(TjSpace.pageGutterDesktop),
        children: [
          Text('Dashboard', style: Theme.of(context).textTheme.headlineSmall),
          const SizedBox(height: TjSpace.md),
          ...dashboard.when(
            loading: () => [const Center(child: CircularProgressIndicator())],
            error: (e, _) => [
              TjErrorState(
                message: errorMessage(e),
                onRetry: () => ref.invalidate(dashboardProvider),
              ),
            ],
            data: (d) => _content(context, d),
          ),
        ],
      ),
    );
  }

  List<Widget> _content(BuildContext context, Dashboard d) {
    final l10n = MaterialLocalizations.of(context);
    String date(Object? iso) => iso == null
        ? ''
        : l10n.formatMediumDate(DateTime.parse('$iso').toLocal());
    return [
      Wrap(
        spacing: TjSpace.lg,
        runSpacing: TjSpace.lg,
        children: [
          for (final entry in _tiles.entries)
            if (d.counters.containsKey(entry.key))
              SizedBox(
                width: 220,
                child: TjStatTile(
                  label: entry.value.$1,
                  value: _tileValue(entry.key, d.counters[entry.key]!),
                  onTap: () => context.go(entry.value.$2),
                ),
              ),
        ],
      ),
      const SizedBox(height: TjSpace.lg),
      _section(
        context,
        d,
        'next_best_actions',
        'Suggested next steps',
        'Nothing to suggest right now.',
        (a) => ListTile(
          leading: const Icon(Icons.lightbulb_outline),
          title: Text('${a['label']}'),
          subtitle: Text('${a['family_display_name'] ?? ''}'),
          onTap: () => context.go('${(a['cta'] as Map)['route']}'),
        ),
      ),
      _section(
        context,
        d,
        'todays_follow_ups',
        "Today's follow-ups",
        'No follow-ups due today.',
        (t) => ListTile(
          leading: Icon(
            t['overdue'] == true ? Icons.warning_amber : Icons.task_alt,
            color: t['overdue'] == true ? TjTone.danger.foreground : null,
          ),
          title: Text('${t['title']}'),
          subtitle: Text(
            [
              if (t['family'] != null)
                '${(t['family'] as Map)['display_name']}',
              'due ${date(t['due_at'])}',
            ].join(' · '),
          ),
          onTap: () => context.go('/tasks/${t['task_id']}'),
        ),
        moreRoute: '/tasks',
      ),
      _section(
        context,
        d,
        'families_needing_attention',
        'Families needing attention',
        'No family needs attention.',
        (f) => ListTile(
          leading: const Icon(Icons.trending_down),
          title: Text('${f['display_name']}'),
          subtitle: Text('Readiness ${f['readiness']}%'),
          onTap: () => context.go('/families/${f['family_id']}/readiness'),
        ),
        moreRoute: '/families',
      ),
      _section(
        context,
        d,
        'recently_approved_permissions',
        'Recently approved access',
        'No new approvals this week.',
        (g) => ListTile(
          leading: const Icon(Icons.verified_user_outlined),
          title: Text('${g['family_display_name'] ?? 'A family'}'),
          subtitle: Text(
            '${g['scope_label']} · until ${date(g['expires_at'])}',
          ),
          onTap: () => context.go('/compliance/permissions'),
        ),
        moreRoute: '/compliance/permissions',
      ),
      _section(
        context,
        d,
        'recently_shared_documents',
        'Recently shared with you',
        'Nothing new was shared this week.',
        (s) => ListTile(
          leading: const Icon(Icons.lock_outline),
          title: Text('${s['family_display_name'] ?? 'A family'}'),
          subtitle: Text('Shared ${date(s['shared_at'])}'),
          onTap: () => context.go('/documents'),
        ),
        moreRoute: '/documents',
      ),
      Padding(
        padding: const EdgeInsets.only(top: TjSpace.md),
        child: Text(
          d.freshness < 5 ? 'Up to date' : 'Updated ${d.freshness} s ago',
          style: const TextStyle(color: TjColors.inkMuted),
        ),
      ),
    ];
  }

  Widget _section(
    BuildContext context,
    Dashboard d,
    String key,
    String title,
    String empty,
    Widget Function(Map<String, dynamic>) row, {
    String? moreRoute,
  }) {
    final items = d.lists[key];
    if (items == null) return const SizedBox.shrink(); // not for this user
    return Padding(
      padding: const EdgeInsets.only(bottom: TjSpace.md),
      child: TjCard(
        title: title,
        actions: moreRoute == null
            ? null
            : [
                TextButton(
                  onPressed: () => context.go(moreRoute),
                  child: const Text('View all'),
                ),
              ],
        child: items.isEmpty
            ? Padding(
                padding: const EdgeInsets.symmetric(vertical: TjSpace.sm),
                child: Text(empty),
              )
            : Column(children: [for (final i in items) row(i)]),
      ),
    );
  }
}
