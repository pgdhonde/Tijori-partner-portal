import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/status_presenter.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/sharing/sharing_api.dart';

/// "Ends in 3 days" from the server's own count of seconds remaining.
String timeLeft(Grant g) {
  if (g.status != 'ACTIVE') return '';
  final s = g.secondsRemaining;
  if (s >= 86400) return 'ends in ${s ~/ 86400} d';
  if (s >= 3600) return 'ends in ${s ~/ 3600} h';
  return 'ends in ${(s ~/ 60).clamp(1, 59)} min';
}

String scopeLabel(Scope s) => switch (s.level) {
  'FAMILY' => 'Everything',
  'ATTRIBUTE' => s.attributeCode ?? 'One detail',
  'DOCUMENT' => 'One document',
  _ => s.categoryCode ?? s.level,
};

/// Permissions (T-103, REQ-GRANT-010/011). Shows what families have granted:
/// to the signed-in user, and (with grant.read) to the whole organisation.
/// Access is decided live by the server; this screen only reports it.
class PermissionsScreen extends ConsumerStatefulWidget {
  const PermissionsScreen({super.key});

  @override
  ConsumerState<PermissionsScreen> createState() => _PermissionsScreenState();
}

class _PermissionsScreenState extends ConsumerState<PermissionsScreen> {
  late Future<List<Grant>> _mine = _loadMine();
  late Future<List<Grant>> _org = _loadOrg();

  bool _can(String capability) {
    final auth = ref.read(authControllerProvider);
    return auth is SignedIn && auth.me.can(capability);
  }

  Future<List<Grant>> _loadMine() async =>
      _can('grant.use') ? ref.read(sharingApiProvider).myGrants() : const [];
  Future<List<Grant>> _loadOrg() async =>
      _can('grant.read') ? ref.read(sharingApiProvider).register() : const [];

  void _reload() => setState(() {
    _mine = _loadMine();
    _org = _loadOrg();
  });

  Future<void> _relinquish(Grant g) async {
    final ok = await showTjConfirm(
      context,
      title: 'Give up this access?',
      message:
          'You will no longer be able to open what the family shared under '
          'it. The family would have to approve a new request.',
      confirmLabel: 'Give up access',
      destructive: true,
    );
    if (!ok) return;
    try {
      await ref.read(sharingApiProvider).relinquish(g.id);
      if (!mounted) return;
      showTjToast(context, 'Access given up.');
      _reload();
    } on ApiError catch (e) {
      if (mounted) showTjToast(context, errorMessage(e), tone: TjTone.danger);
    }
  }

  @override
  Widget build(BuildContext context) {
    final tabs = <(String, Widget)>[
      if (_can('grant.use')) ('My access', _list(_mine, own: true)),
      if (_can('grant.read')) ('Organisation register', _list(_org)),
    ];
    return Padding(
      padding: const EdgeInsets.all(TjSpace.pageGutterDesktop),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text('Permissions', style: Theme.of(context).textTheme.headlineSmall),
          const SizedBox(height: TjSpace.sm),
          const Text(
            'Families decide what you can see and for how long. When access '
            'ends or is revoked, shared items can no longer be opened; '
            'anything already viewed cannot be recalled.',
          ),
          const SizedBox(height: TjSpace.md),
          Expanded(
            child: tabs.isEmpty
                ? const TjDeniedState()
                : TjTabs(
                    tabs: [for (final t in tabs) t.$1],
                    children: [for (final t in tabs) t.$2],
                  ),
          ),
        ],
      ),
    );
  }

  Widget _list(Future<List<Grant>> future, {bool own = false}) =>
      FutureBuilder<List<Grant>>(
        future: future,
        builder: (context, snapshot) {
          if (snapshot.hasError) {
            return TjErrorState(
              message: errorMessage(snapshot.error!),
              onRetry: _reload,
            );
          }
          final rows = snapshot.data;
          if (rows == null) {
            return const Center(child: CircularProgressIndicator());
          }
          if (rows.isEmpty) {
            return const TjEmptyState(
              icon: Icons.verified_user_outlined,
              title: 'No permissions',
              message:
                  'Ask a family for access from the family page. What they '
                  'approve is listed here.',
            );
          }
          final l10n = MaterialLocalizations.of(context);
          return ListView.separated(
            itemCount: rows.length,
            separatorBuilder: (_, _) => const Divider(height: 1),
            itemBuilder: (context, i) {
              final g = rows[i];
              final left = timeLeft(g);
              return ListTile(
                title: Text(
                  '${permissionLabels[g.permissionType] ?? g.permissionType}'
                  ' · ${scopeLabel(g.scope)}',
                ),
                subtitle: Text(
                  [
                    if (!own && g.recipientName != null) g.recipientName!,
                    'until ${l10n.formatMediumDate(g.expiresAt)}',
                    if (left.isNotEmpty) left,
                  ].join(' · '),
                ),
                leading: TjStatusChip(kind: StatusKind.grant, code: g.status),
                onTap: () => context.go('/families/${g.familyId}'),
                trailing: own && g.status == 'ACTIVE'
                    ? TjButton(
                        label: 'Give up',
                        variant: TjButtonVariant.text,
                        onPressed: () => _relinquish(g),
                      )
                    : null,
              );
            },
          );
        },
      );
}
