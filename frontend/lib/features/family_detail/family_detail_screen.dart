import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/families/families_api.dart';
import 'package:tijori_partner/features/families/families_screen.dart'
    show notShared;
import 'package:tijori_partner/features/family_detail/checklist_tab.dart';
import 'package:tijori_partner/features/family_detail/readiness_tab.dart';
import 'package:tijori_partner/features/organisation/org_api.dart';
import 'package:tijori_partner/features/requests/requests_screen.dart';
import 'package:tijori_partner/features/sharing/consent_composer.dart';
import 'package:tijori_partner/features/tasks/tasks_screen.dart';

/// Family detail (T-081). Everything shown is safe summary metadata; no
/// vault values, document names or contents appear on these tabs.
class FamilyDetailScreen extends ConsumerStatefulWidget {
  const FamilyDetailScreen({required this.familyId, this.tab, super.key});

  final String familyId;
  final String? tab;

  @override
  ConsumerState<FamilyDetailScreen> createState() => _FamilyDetailState();
}

class _FamilyDetailState extends ConsumerState<FamilyDetailScreen> {
  late Future<FamilySummary> _summary = _load();

  Future<FamilySummary> _load() =>
      ref.read(familiesApiProvider).summary(widget.familyId);

  bool _can(String capability) {
    final auth = ref.read(authControllerProvider);
    return auth is SignedIn && auth.me.can(capability);
  }

  void _reload() => setState(() {
    _summary = _load();
  });

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<FamilySummary>(
      future: _summary,
      builder: (context, snapshot) {
        if (snapshot.hasError) {
          final error = snapshot.error;
          // Not visible and not existing look the same (REQ-AUTHZ-002).
          if (error is ApiError && error.status == 404) {
            return const TjDeniedState();
          }
          return TjErrorState(
            message: errorMessage(error!),
            onRetry: _reload,
          );
        }
        if (!snapshot.hasData) {
          return const Center(child: CircularProgressIndicator());
        }
        final family = snapshot.data!;
        // Tabs delivered in this phase (REQ-FAM-006). Later tabs stay hidden,
        // not disabled, until their backend exists.
        final tabs = <(String, String, Widget)>[
          (
            'overview',
            'Overview',
            _Overview(family: family, onChanged: _reload),
          ),
          if (_can('readiness.read'))
            ('readiness', 'Readiness', ReadinessTab(familyId: family.id)),
          if (_can('checklist.read'))
            ('checklist', 'Checklist', ChecklistTab(familyId: family.id)),
          if (_can('request.read'))
            (
              'requests',
              'Requests',
              Padding(
                padding: const EdgeInsets.only(top: TjSpace.lg),
                child: RequestsList(
                  familyId: family.id,
                  familyName: family.displayName,
                ),
              ),
            ),
          if (_can('task.read'))
            (
              'tasks',
              'Tasks',
              Padding(
                padding: const EdgeInsets.only(top: TjSpace.lg),
                child: TasksView(
                  familyId: family.id,
                  familyName: family.displayName,
                ),
              ),
            ),
          ('activity', 'Activity', _Activity(familyId: family.id)),
        ];
        final initial = tabs.indexWhere((t) => t.$1 == widget.tab);
        return Padding(
          padding: const EdgeInsets.all(TjSpace.pageGutterDesktop),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  IconButton(
                    tooltip: 'Back to families',
                    icon: const Icon(Icons.arrow_back),
                    onPressed: () => context.go('/families'),
                  ),
                  const SizedBox(width: TjSpace.sm),
                  Expanded(
                    child: Text(
                      family.displayName,
                      style: Theme.of(context).textTheme.headlineSmall,
                    ),
                  ),
                  if (_can('consent.request.create'))
                    TjButton(
                      label: 'Ask for access',
                      icon: Icons.lock_open_outlined,
                      variant: TjButtonVariant.secondary,
                      onPressed: () async {
                        final sent = await showConsentComposer(
                          context,
                          familyId: family.id,
                          familyName: family.displayName,
                        );
                        if (sent != null && context.mounted) {
                          showTjToast(
                            context,
                            'Request sent. The family decides in the '
                            'Tijori app.',
                          );
                        }
                      },
                    ),
                ],
              ),
              const SizedBox(height: TjSpace.md),
              Expanded(
                child: TjTabs(
                  initialIndex: initial < 0 ? 0 : initial,
                  onChanged: (i) => context.go(
                    '/families/${family.id}/${tabs[i].$1}',
                  ),
                  tabs: [for (final t in tabs) t.$2],
                  children: [for (final t in tabs) t.$3],
                ),
              ),
            ],
          ),
        );
      },
    );
  }
}

class _Overview extends ConsumerWidget {
  const _Overview({required this.family, required this.onChanged});
  final FamilySummary family;
  final VoidCallback onChanged;

  String _shown(String field, Object? value) =>
      family.redacted.contains(field) ? notShared : '${value ?? '—'}';

  Future<void> _assign(BuildContext context, WidgetRef ref) async {
    final members = await ref.read(orgApiProvider).team();
    if (!context.mounted) return;
    final chosen = await showDialog<String>(
      context: context,
      builder: (_) => SimpleDialog(
        title: const Text('Assign an advisor'),
        children: [
          for (final m in members.where((m) => m.status == 'ACTIVE'))
            SimpleDialogOption(
              onPressed: () => Navigator.of(context).pop(m.id),
              child: Text(m.fullName),
            ),
        ],
      ),
    );
    if (chosen == null) return;
    try {
      await ref.read(familiesApiProvider).assignAdvisor(family.id, chosen);
      onChanged();
    } on ApiError catch (e) {
      if (context.mounted) {
        showTjToast(
          context,
          e.messageFor('advisor_id') ?? errorMessage(e),
          tone: TjTone.danger,
        );
      }
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final auth = ref.watch(authControllerProvider);
    final canAssign = auth is SignedIn && auth.me.can('family.assign');
    final date = MaterialLocalizations.of(context);
    return ListView(
      padding: const EdgeInsets.only(top: TjSpace.lg),
      children: [
        Wrap(
          spacing: TjSpace.lg,
          runSpacing: TjSpace.lg,
          children: [
            SizedBox(
              width: 220,
              child: TjStatTile(
                label: 'Readiness',
                value: family.readiness == null
                    ? notShared
                    : '${family.readiness}%',
              ),
            ),
            SizedBox(
              width: 220,
              child: TjStatTile(
                label: 'Members',
                value: _shown('members_count', family.membersCount),
              ),
            ),
            SizedBox(
              width: 220,
              child: TjStatTile(
                label: 'Open requests',
                value: '${family.openRequests}',
              ),
            ),
            SizedBox(
              width: 220,
              child: TjStatTile(
                label: 'Active permissions',
                value: '${family.activePermissions}',
              ),
            ),
          ],
        ),
        const SizedBox(height: TjSpace.xl),
        TjCard(
          title: 'Summary',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              _Fact(
                'Primary contact',
                _shown('primary_contact', family.primaryContact),
              ),
              _Fact(
                'Onboarding',
                onboardingStageLabels[family.onboardingStatus] ??
                    family.onboardingStatus ??
                    '—',
              ),
              _Fact(
                'Categories complete',
                family.redacted.contains('categories_completed')
                    ? notShared
                    : family.categoriesCompleted.isEmpty
                    ? 'None yet'
                    : family.categoriesCompleted.join(', '),
              ),
              _Fact(
                'Linked since',
                family.since == null
                    ? '—'
                    : date.formatMediumDate(family.since!),
              ),
              Row(
                children: [
                  Expanded(
                    child: _Fact(
                      'Advisor',
                      family.advisor?.name ?? 'Unassigned',
                    ),
                  ),
                  if (canAssign)
                    TjButton(
                      label: 'Change',
                      variant: TjButtonVariant.text,
                      onPressed: () => _assign(context, ref),
                    ),
                ],
              ),
            ],
          ),
        ),
        const SizedBox(height: TjSpace.lg),
        const TjAlert(
          'You see what this family chose to share in their summary. '
          'Documents and vault details need their separate permission.',
          tone: TjTone.info,
        ),
      ],
    );
  }
}

class _Fact extends StatelessWidget {
  const _Fact(this.label, this.value);
  final String label;
  final String value;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(vertical: TjSpace.xs),
    child: Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        SizedBox(
          width: 200,
          child: Text(label, style: const TextStyle(color: TjColors.inkMuted)),
        ),
        Expanded(child: Text(value)),
      ],
    ),
  );
}

class _Activity extends ConsumerStatefulWidget {
  const _Activity({required this.familyId});
  final String familyId;

  @override
  ConsumerState<_Activity> createState() => _ActivityState();
}

class _ActivityState extends ConsumerState<_Activity> {
  final List<ActivityEntry> _entries = [];
  String? _cursor;
  bool _done = false;
  bool _loading = false;
  Object? _error;

  @override
  void initState() {
    super.initState();
    unawaited(_more());
  }

  Future<void> _more() async {
    setState(() => _loading = true);
    try {
      final (entries, cursor) = await ref
          .read(familiesApiProvider)
          .activity(widget.familyId, cursor: _cursor);
      if (!mounted) return;
      setState(() {
        _entries.addAll(entries);
        _cursor = cursor;
        _done = cursor == null;
      });
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_error != null) {
      return TjErrorState(message: errorMessage(_error!), onRetry: _more);
    }
    if (_entries.isEmpty && _loading) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_entries.isEmpty) {
      return const TjEmptyState(
        icon: Icons.history,
        title: 'No activity yet',
        message: 'Actions on this family appear here.',
      );
    }
    final date = MaterialLocalizations.of(context);
    return ListView(
      children: [
        for (final e in _entries)
          ListTile(
            leading: const Icon(Icons.circle, size: 10),
            title: Text(e.label),
            subtitle: Text(
              [
                '${date.formatMediumDate(e.at)} '
                        '${date.formatTimeOfDay(TimeOfDay.fromDateTime(e.at))}'
                    .trim(),
                ?e.actor,
              ].join(' · '),
            ),
          ),
        if (!_done)
          Center(
            child: TjButton(
              label: 'Show more',
              variant: TjButtonVariant.text,
              busy: _loading,
              onPressed: _more,
            ),
          ),
      ],
    );
  }
}
