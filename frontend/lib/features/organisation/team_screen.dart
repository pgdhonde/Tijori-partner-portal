import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/core/step_up.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/components/tj_fields.dart';
import 'package:tijori_partner/design_system/components/tj_table.dart';
import 'package:tijori_partner/design_system/status_presenter.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/organisation/offboard_dialog.dart';
import 'package:tijori_partner/features/organisation/org_api.dart';

const scopeLabels = {
  'ORG': 'Whole organisation',
  'BRANCH': 'One branch',
  'TEAM': 'One team',
  'ASSIGNED': 'Assigned families only',
  'NONE': 'No family access',
};

/// Organisation › Team (T-062, REQ-RBAC-004/005/007).
///
/// Role options come from `GET /partner/roles`, which marks what the signed-in
/// user may grant; the server re-checks every change (no escalation, at least
/// one Owner, step-up for role changes).
class TeamScreen extends ConsumerStatefulWidget {
  const TeamScreen({super.key});

  @override
  ConsumerState<TeamScreen> createState() => _TeamScreenState();
}

class _TeamScreenState extends ConsumerState<TeamScreen> {
  List<TeamMember>? _members;
  List<RoleInfo> _roles = const [];
  Object? _error;

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  Future<void> _load() async {
    final api = ref.read(orgApiProvider);
    try {
      final results = await Future.wait([api.team(), api.roles()]);
      if (!mounted) return;
      setState(() {
        _members = results[0] as List<TeamMember>;
        _roles = results[1] as List<RoleInfo>;
        _error = null;
      });
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  String? get _myId {
    final auth = ref.read(authControllerProvider);
    return auth is SignedIn ? auth.me.id : null;
  }

  bool _can(String capability) {
    final auth = ref.read(authControllerProvider);
    return auth is SignedIn && auth.me.can(capability);
  }

  Future<void> _invite() async {
    final invited = await showDialog<bool>(
      context: context,
      builder: (_) => _InviteDialog(
        roles: _roles.where((r) => r.assignable).toList(),
      ),
    );
    if (invited ?? false) {
      await _load();
      if (mounted) showTjToast(context, 'Invitation sent');
    }
  }

  Future<void> _editRoles(TeamMember member) async {
    final saved = await showDialog<bool>(
      context: context,
      builder: (_) => _RolesDialog(member: member, roles: _roles),
    );
    if (saved ?? false) {
      await _load();
      if (mounted) showTjToast(context, 'Roles updated');
    }
  }

  Future<void> _toggleStatus(TeamMember member) async {
    final disable = member.status != 'DISABLED';
    final confirmed = await showTjConfirm(
      context,
      title: disable ? 'Disable ${member.fullName}?' : 'Re-enable access?',
      message: disable
          ? 'They are signed out everywhere at once and cannot sign in until '
                're-enabled.'
          : '${member.fullName} will be able to sign in again.',
      confirmLabel: disable ? 'Disable' : 'Re-enable',
      destructive: disable,
    );
    if (!confirmed || !mounted) return;
    try {
      await ref
          .read(orgApiProvider)
          .setStatus(member, disable ? 'DISABLED' : 'ACTIVE');
      await _load();
    } on ApiError catch (e) {
      if (mounted) showTjToast(context, errorMessage(e), tone: TjTone.danger);
    }
  }

  Future<void> _offboard(TeamMember member) async {
    final result = await showDialog<OffboardResult>(
      context: context,
      builder: (_) => OffboardDialog(member: member, members: _members ?? []),
    );
    if (result == null || !mounted) return;
    showTjToast(context, '${member.fullName} was offboarded.');
    await _load();
    if (!mounted) return;
    await showOffboardFollowUp(context, result, {
      for (final m in _members ?? <TeamMember>[]) m.id: m.fullName,
    });
  }

  Future<void> _reviewKeys(TeamMember member) async {
    await showDialog<void>(
      context: context,
      builder: (_) => _KeysDialog(member: member),
    );
    await _load();
  }

  @override
  Widget build(BuildContext context) {
    if (!_can('user.read')) return const TjDeniedState();
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.all(TjSpace.pageGutterDesktop),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text('Team', style: theme.textTheme.headlineSmall),
              ),
              if (_can('user.invite'))
                TjButton(
                  label: 'Invite member',
                  icon: Icons.person_add_alt,
                  onPressed: _invite,
                ),
            ],
          ),
          const SizedBox(height: TjSpace.lg),
          Expanded(
            child: TjTable<TeamMember>(
              loading: _members == null && _error == null,
              error: _error == null ? null : errorMessage(_error!),
              onRetry: _load,
              rows: _members ?? const [],
              rowKey: (m) => m.id,
              rowLabel: (m) => '${m.fullName}, ${m.status.toLowerCase()}',
              empty: const TjEmptyState(
                icon: Icons.group_outlined,
                title: 'No team members yet',
                message: 'Invite colleagues to work with families together.',
              ),
              columns: [
                TjColumn(
                  label: 'Member',
                  flex: 3,
                  cell: (m) => Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(m.fullName, overflow: TextOverflow.ellipsis),
                      Text(
                        m.email,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(color: TjColors.inkMuted),
                      ),
                    ],
                  ),
                ),
                TjColumn(
                  label: 'Roles',
                  flex: 3,
                  cell: (m) => Text(
                    m.roles.isEmpty
                        ? 'No role'
                        : m.roles
                              .map(
                                (r) =>
                                    '${r.roleName ?? r.roleCode} · '
                                    '${scopeLabels[r.scopeType]}',
                              )
                              .join('\n'),
                  ),
                ),
                TjColumn(
                  label: 'Status',
                  flex: 2,
                  cell: (m) =>
                      TjStatusChip(kind: StatusKind.user, code: m.status),
                ),
                TjColumn(
                  label: 'Security',
                  flex: 2,
                  hideBelowWidth: 900,
                  cell: (m) => Wrap(
                    spacing: TjSpace.xs,
                    runSpacing: TjSpace.xs,
                    children: [
                      Chip(
                        label: Text(m.mfaEnrolled ? 'MFA on' : 'No MFA yet'),
                      ),
                      TjStatusChip(
                        kind: StatusKind.deviceKey,
                        code: m.keyStatus,
                      ),
                    ],
                  ),
                ),
                TjColumn(
                  label: 'Actions',
                  flex: 3,
                  cell: (m) => Wrap(
                    spacing: TjSpace.xs,
                    children: [
                      if (_can('role.assign'))
                        TjButton(
                          label: 'Roles',
                          variant: TjButtonVariant.text,
                          onPressed: () => _editRoles(m),
                        ),
                      if (_can('user.update') &&
                          m.status != 'INVITED' &&
                          m.status != 'OFFBOARDED')
                        TjButton(
                          label: m.status == 'DISABLED' ? 'Enable' : 'Disable',
                          variant: TjButtonVariant.text,
                          onPressed: () => _toggleStatus(m),
                        ),
                      if (_can('user.offboard') &&
                          m.status != 'OFFBOARDED' &&
                          m.id != _myId)
                        TjButton(
                          label: 'Offboard',
                          variant: TjButtonVariant.text,
                          onPressed: () => _offboard(m),
                        ),
                      if (_can('key.attest') &&
                          m.keyStatus == 'PENDING_ATTESTATION')
                        TjButton(
                          label: 'Approve device',
                          variant: TjButtonVariant.text,
                          onPressed: () => _reviewKeys(m),
                        ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _InviteDialog extends ConsumerStatefulWidget {
  const _InviteDialog({required this.roles});
  final List<RoleInfo> roles;

  @override
  ConsumerState<_InviteDialog> createState() => _InviteDialogState();
}

class _InviteDialogState extends ConsumerState<_InviteDialog> {
  final _form = GlobalKey<FormState>();
  final _name = TextEditingController();
  final _email = TextEditingController();
  // One key per dialog: a retry after a network error cannot invite twice.
  final String _idempotencyKey = newIdempotencyKey();
  String? _role;
  bool _busy = false;
  ApiError? _error;

  @override
  void dispose() {
    _name.dispose();
    _email.dispose();
    super.dispose();
  }

  Future<void> _send() async {
    if (!(_form.currentState?.validate() ?? false)) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final role = widget.roles.where((r) => r.code == _role).firstOrNull;
      final done = await withStepUp(context, ref, () async {
        await ref
            .read(orgApiProvider)
            .invite(
              email: _email.text.trim(),
              fullName: _name.text.trim(),
              roles: [
                if (role != null)
                  RoleGrant(
                    roleCode: role.code,
                    // Branch and team scopes need a choice made later;
                    // until then the safest scope is assigned families only.
                    scopeType:
                        role.defaultScope == 'BRANCH' ||
                            role.defaultScope == 'TEAM'
                        ? 'ASSIGNED'
                        : role.defaultScope,
                  ),
              ],
              idempotencyKey: _idempotencyKey,
            );
        return true;
      });
      if ((done ?? false) && mounted) Navigator.of(context).pop(true);
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('Invite a team member'),
      content: SizedBox(
        width: 440,
        child: Form(
          key: _form,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (_error != null && _error!.fieldErrors.isEmpty) ...[
                TjAlert(errorMessage(_error!)),
                const SizedBox(height: TjSpace.md),
              ],
              TjTextField(
                label: 'Full name',
                controller: _name,
                validator: (v) =>
                    (v ?? '').trim().isEmpty ? 'Enter their name.' : null,
              ),
              const SizedBox(height: TjSpace.lg),
              TjTextField(
                label: 'Work email',
                controller: _email,
                keyboardType: TextInputType.emailAddress,
                serverError: _error?.messageFor('email'),
                validator: (v) => (v ?? '').contains('@')
                    ? null
                    : 'Enter their work email address.',
              ),
              const SizedBox(height: TjSpace.lg),
              TjSelect<String>(
                label: 'Role',
                helper:
                    'Only roles you are allowed to grant are listed. You can '
                    'change roles and scopes later.',
                options: [for (final r in widget.roles) r.code],
                labelOf: (c) =>
                    widget.roles.firstWhere((r) => r.code == c).name,
                value: _role,
                onChanged: (v) => setState(() => _role = v),
              ),
            ],
          ),
        ),
      ),
      actions: [
        TjButton(
          label: 'Cancel',
          variant: TjButtonVariant.text,
          onPressed: () => Navigator.of(context).pop(false),
        ),
        TjButton(label: 'Send invitation', busy: _busy, onPressed: _send),
      ],
    );
  }
}

class _RolesDialog extends ConsumerStatefulWidget {
  const _RolesDialog({required this.member, required this.roles});
  final TeamMember member;
  final List<RoleInfo> roles;

  @override
  ConsumerState<_RolesDialog> createState() => _RolesDialogState();
}

class _RolesDialogState extends ConsumerState<_RolesDialog> {
  late final Map<String, String> _scopes = {
    for (final r in widget.member.roles)
      if (r.scopeType != 'BRANCH' && r.scopeType != 'TEAM')
        r.roleCode: r.scopeType,
  };
  bool _busy = false;
  ApiError? _error;

  static const _orgOnly = {'PARTNER_OWNER', 'PARTNER_ADMIN'};

  Future<void> _save() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final grants = [
        for (final e in _scopes.entries)
          RoleGrant(roleCode: e.key, scopeType: e.value),
        // Branch and team scoped grants are kept as they are.
        for (final r in widget.member.roles)
          if (r.scopeType == 'BRANCH' || r.scopeType == 'TEAM') r,
      ];
      final done = await withStepUp(context, ref, () async {
        await ref.read(orgApiProvider).setRoles(widget.member.id, grants);
        return true;
      });
      if ((done ?? false) && mounted) Navigator.of(context).pop(true);
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text('Roles for ${widget.member.fullName}'),
      content: SizedBox(
        width: 520,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (_error != null) ...[
                TjAlert(
                  switch (_error!.code) {
                    'CONFLICT_STATE' =>
                      'The organisation must always keep at least one active '
                          'Owner.',
                    'AUTHZ_FORBIDDEN' =>
                      'You cannot grant or remove a role with more access '
                          'than your own.',
                    _ => errorMessage(_error!),
                  },
                ),
                const SizedBox(height: TjSpace.md),
              ],
              for (final role in widget.roles)
                _RoleRow(
                  role: role,
                  scope: _scopes[role.code],
                  orgOnly: _orgOnly.contains(role.code),
                  onChanged: (scope) => setState(() {
                    if (scope == null) {
                      _scopes.remove(role.code);
                    } else {
                      _scopes[role.code] = scope;
                    }
                  }),
                ),
            ],
          ),
        ),
      ),
      actions: [
        TjButton(
          label: 'Cancel',
          variant: TjButtonVariant.text,
          onPressed: () => Navigator.of(context).pop(false),
        ),
        TjButton(label: 'Save roles', busy: _busy, onPressed: _save),
      ],
    );
  }
}

class _RoleRow extends StatelessWidget {
  const _RoleRow({
    required this.role,
    required this.scope,
    required this.orgOnly,
    required this.onChanged,
  });

  final RoleInfo role;
  final String? scope;
  final bool orgOnly;
  final ValueChanged<String?> onChanged;

  @override
  Widget build(BuildContext context) {
    final enabled = role.assignable;
    final scopes = orgOnly ? const ['ORG'] : const ['ORG', 'ASSIGNED', 'NONE'];
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: TjSpace.xs),
      child: Row(
        children: [
          Checkbox(
            value: scope != null,
            onChanged: enabled
                ? (on) => onChanged(
                    (on ?? false) ? (orgOnly ? 'ORG' : 'ASSIGNED') : null,
                  )
                : null,
          ),
          Expanded(
            child: Text(
              enabled ? role.name : '${role.name} (you cannot grant this)',
              style: TextStyle(
                color: enabled ? TjColors.ink : TjColors.inkMuted,
              ),
            ),
          ),
          if (scope != null)
            DropdownButton<String>(
              value: scopes.contains(scope) ? scope : scopes.first,
              items: [
                for (final s in scopes)
                  DropdownMenuItem(value: s, child: Text(scopeLabels[s]!)),
              ],
              onChanged: enabled ? onChanged : null,
            ),
        ],
      ),
    );
  }
}

class _KeysDialog extends ConsumerStatefulWidget {
  const _KeysDialog({required this.member});
  final TeamMember member;

  @override
  ConsumerState<_KeysDialog> createState() => _KeysDialogState();
}

class _KeysDialogState extends ConsumerState<_KeysDialog> {
  late Future<List<DeviceKeyInfo>> _keys = ref
      .read(orgApiProvider)
      .memberKeys(widget.member.id);
  ApiError? _error;

  Future<void> _attest(DeviceKeyInfo key) async {
    try {
      await withStepUp(context, ref, () async {
        await ref.read(orgApiProvider).attestKey(widget.member.id, key.id);
        return true;
      });
      setState(() {
        _keys = ref.read(orgApiProvider).memberKeys(widget.member.id);
      });
    } on ApiError catch (e) {
      setState(() => _error = e);
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text('Device keys of ${widget.member.fullName}'),
      content: SizedBox(
        width: 560,
        child: FutureBuilder<List<DeviceKeyInfo>>(
          future: _keys,
          builder: (context, snapshot) {
            if (!snapshot.hasData) return const LinearProgressIndicator();
            return Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                const Text(
                  'Approve a new device only after confirming its fingerprint '
                  'with the person, for example on a call. Approving lets '
                  'families share documents with that device.',
                  style: TextStyle(fontSize: 16),
                ),
                const SizedBox(height: TjSpace.md),
                if (_error != null) TjAlert(errorMessage(_error!)),
                for (final k in snapshot.data!)
                  ListTile(
                    contentPadding: EdgeInsets.zero,
                    title: Text(k.deviceLabel),
                    subtitle: SelectableText(
                      k.fingerprint,
                      style: const TextStyle(fontFamily: 'monospace'),
                    ),
                    trailing: k.status == 'PENDING_ATTESTATION'
                        ? TjButton(
                            label: 'Approve',
                            onPressed: () => _attest(k),
                          )
                        : TjStatusChip(
                            kind: StatusKind.deviceKey,
                            code: k.status,
                          ),
                  ),
              ],
            );
          },
        ),
      ),
      actions: [
        TjButton(
          label: 'Close',
          variant: TjButtonVariant.text,
          onPressed: () => Navigator.of(context).pop(),
        ),
      ],
    );
  }
}
