import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/components/tj_fields.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/organisation/org_api.dart';

bool _can(WidgetRef ref, String capability) {
  final auth = ref.read(authControllerProvider);
  return auth is SignedIn && auth.me.can(capability);
}

/// Organisation › Roles: what each built-in role can do (REQ-RBAC-001).
class RolesScreen extends ConsumerWidget {
  const RolesScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    if (!_can(ref, 'user.read')) return const TjDeniedState();
    return FutureBuilder<List<RoleInfo>>(
      future: ref.read(orgApiProvider).roles(),
      builder: (context, snapshot) {
        if (snapshot.hasError) {
          return TjErrorState(message: errorMessage(snapshot.error!));
        }
        if (!snapshot.hasData) {
          return const Center(child: CircularProgressIndicator());
        }
        return ListView(
          padding: const EdgeInsets.all(TjSpace.pageGutterDesktop),
          children: [
            Text('Roles', style: Theme.of(context).textTheme.headlineSmall),
            const SizedBox(height: TjSpace.sm),
            const Text(
              'Roles decide what someone may attempt. Seeing a family’s '
              'documents always also needs that family’s permission.',
              style: TextStyle(fontSize: 16, color: TjColors.inkMuted),
            ),
            const SizedBox(height: TjSpace.lg),
            for (final role in snapshot.data!)
              Padding(
                padding: const EdgeInsets.only(bottom: TjSpace.md),
                child: TjCard(
                  title: role.name,
                  child: Wrap(
                    spacing: TjSpace.xs,
                    runSpacing: TjSpace.xs,
                    children: [
                      for (final c in role.capabilities) Chip(label: Text(c)),
                    ],
                  ),
                ),
              ),
          ],
        );
      },
    );
  }
}

/// Organisation › Branches: branches and teams (T-059, REQ-ORG-007).
class BranchesScreen extends ConsumerStatefulWidget {
  const BranchesScreen({super.key});

  @override
  ConsumerState<BranchesScreen> createState() => _BranchesScreenState();
}

class _BranchesScreenState extends ConsumerState<BranchesScreen> {
  List<Branch>? _branches;
  List<TeamInfo>? _teams;
  Object? _error;

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  Future<void> _load() async {
    final api = ref.read(orgApiProvider);
    try {
      final branches = await api.branches();
      final teams = await api.teams();
      if (mounted) {
        setState(() {
          _branches = branches;
          _teams = teams;
          _error = null;
        });
      }
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  Future<void> _act(Future<void> Function() action, String done) async {
    try {
      await action();
      await _load();
      if (mounted) showTjToast(context, done);
    } on ApiError catch (e) {
      if (!mounted) return;
      final message = switch (e.code) {
        'TIER_LIMIT_REACHED' =>
          'Your partner tier does not allow more branches. Contact Tijori to '
              'change tier.',
        'CONFLICT_STATE' =>
          'Move the families assigned to this branch before archiving it.',
        'CONFLICT_VERSION' =>
          'Someone else changed this just now. The list has been refreshed.',
        _ => errorMessage(e),
      };
      showTjToast(context, message, tone: TjTone.danger);
      await _load();
    }
  }

  Future<String?> _askName(String title) => showDialog<String>(
    context: context,
    builder: (_) => _NameDialog(title: title),
  );

  @override
  Widget build(BuildContext context) {
    if (_error != null) {
      return TjErrorState(message: errorMessage(_error!), onRetry: _load);
    }
    final branches = _branches;
    final teams = _teams;
    if (branches == null || teams == null) {
      return const Center(child: CircularProgressIndicator());
    }
    final api = ref.read(orgApiProvider);
    final manageBranches = _can(ref, 'branch.manage');
    final manageTeams = _can(ref, 'team.manage');
    return ListView(
      padding: const EdgeInsets.all(TjSpace.pageGutterDesktop),
      children: [
        Text(
          'Branches and teams',
          style: Theme.of(context).textTheme.headlineSmall,
        ),
        const SizedBox(height: TjSpace.lg),
        TjCard(
          title: 'Branches',
          actions: [
            if (manageBranches)
              TjButton(
                label: 'Add branch',
                icon: Icons.add,
                variant: TjButtonVariant.secondary,
                onPressed: () async {
                  final name = await _askName('New branch');
                  if (name != null) {
                    await _act(() => api.createBranch(name), 'Branch added');
                  }
                },
              ),
          ],
          child: branches.isEmpty
              ? const TjEmptyState(
                  icon: Icons.apartment_outlined,
                  title: 'No branches',
                  message: 'Add a branch to organise families by office.',
                )
              : Column(
                  children: [
                    for (final b in branches)
                      ListTile(
                        contentPadding: EdgeInsets.zero,
                        title: Text(b.name),
                        subtitle: Text(
                          [
                            if (b.city != null) b.city!,
                            if (b.archived) 'Archived',
                          ].join(' · '),
                        ),
                        trailing: manageBranches
                            ? TjButton(
                                label: b.archived ? 'Restore' : 'Archive',
                                variant: TjButtonVariant.text,
                                onPressed: () => _act(
                                  () => api.updateBranch(b, {
                                    'archived': !b.archived,
                                  }),
                                  b.archived ? 'Restored' : 'Archived',
                                ),
                              )
                            : null,
                      ),
                  ],
                ),
        ),
        const SizedBox(height: TjSpace.lg),
        TjCard(
          title: 'Teams',
          actions: [
            if (manageTeams)
              TjButton(
                label: 'Add team',
                icon: Icons.add,
                variant: TjButtonVariant.secondary,
                onPressed: () async {
                  final name = await _askName('New team');
                  if (name != null) {
                    await _act(() => api.createTeam(name), 'Team added');
                  }
                },
              ),
          ],
          child: teams.isEmpty
              ? const TjEmptyState(
                  icon: Icons.groups_2_outlined,
                  title: 'No teams',
                  message: 'Teams group colleagues who share families.',
                )
              : Column(
                  children: [
                    for (final t in teams)
                      ListTile(
                        contentPadding: EdgeInsets.zero,
                        title: Text(t.name),
                        subtitle: Text(
                          '${t.memberCount} member'
                          '${t.memberCount == 1 ? '' : 's'}'
                          '${t.archived ? ' · Archived' : ''}',
                        ),
                      ),
                  ],
                ),
        ),
      ],
    );
  }
}

class _NameDialog extends StatefulWidget {
  const _NameDialog({required this.title});
  final String title;

  @override
  State<_NameDialog> createState() => _NameDialogState();
}

class _NameDialogState extends State<_NameDialog> {
  final _name = TextEditingController();

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  void _done() {
    final name = _name.text.trim();
    if (name.isNotEmpty) Navigator.of(context).pop(name);
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: Text(widget.title),
    content: SizedBox(
      width: 400,
      child: TjTextField(
        label: 'Name',
        controller: _name,
        maxLength: 120,
        onSubmitted: (_) => _done(),
      ),
    ),
    actions: [
      TjButton(
        label: 'Cancel',
        variant: TjButtonVariant.text,
        onPressed: () => Navigator.of(context).pop(),
      ),
      TjButton(label: 'Add', onPressed: _done),
    ],
  );
}
