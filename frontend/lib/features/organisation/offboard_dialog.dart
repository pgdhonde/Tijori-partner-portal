import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/core/step_up.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/organisation/org_api.dart';

const _typeLabels = {'FAMILY': 'Family', 'REQUEST': 'Request', 'TASK': 'Task'};

/// Offboarding a team member (T-125, REQ-OFF-001–004).
///
/// The first attempt sends no reassignments: if the person still has
/// families, requests or tasks, the server answers BLOCKED with that list and
/// nothing changes. The dialog then asks for a new owner for each item and
/// tries again. The server, not this dialog, decides what is complete.
class OffboardDialog extends ConsumerStatefulWidget {
  const OffboardDialog({
    required this.member,
    required this.members,
    super.key,
  });

  final TeamMember member;
  final List<TeamMember> members;

  @override
  ConsumerState<OffboardDialog> createState() => _OffboardDialogState();
}

class _OffboardDialogState extends ConsumerState<OffboardDialog> {
  List<Unresolved>? _unresolved;
  final Map<String, String> _to = {};
  bool _busy = false;
  String? _error;

  List<TeamMember> get _receivers => [
    for (final m in widget.members)
      if (m.id != widget.member.id && m.status == 'ACTIVE') m,
  ];

  Future<void> _submit() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    Map<String, String> plan(String type) => {
      for (final u in _unresolved ?? const <Unresolved>[])
        if (u.type == type && _to[u.id] != null) u.id: _to[u.id]!,
    };
    try {
      final result = await withStepUp(
        context,
        ref,
        () => ref
            .read(orgApiProvider)
            .offboard(
              widget.member.id,
              families: plan('FAMILY'),
              requests: plan('REQUEST'),
              tasks: plan('TASK'),
              reason: 'LEFT_ORGANISATION',
            ),
      );
      if (!mounted || result == null) return;
      if (result.status == 'BLOCKED') {
        setState(() => _unresolved = result.unresolved);
      } else {
        Navigator.of(context).pop(result);
      }
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = errorMessage(e));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final unresolved = _unresolved;
    final complete =
        unresolved == null || unresolved.every((u) => _to[u.id] != null);
    return AlertDialog(
      title: Text('Offboard ${widget.member.fullName}?'),
      content: SizedBox(
        width: 520,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (_error != null) ...[
                TjAlert(_error!),
                const SizedBox(height: TjSpace.md),
              ],
              const Text(
                'They are signed out everywhere at once. Their device keys '
                'and every access families gave them end immediately. Their '
                'history stays, shown as a former member. This cannot be '
                'undone.',
              ),
              if (unresolved != null) ...[
                const SizedBox(height: TjSpace.lg),
                Text(
                  'Choose who takes over each item first',
                  style: Theme.of(context).textTheme.titleSmall,
                ),
                const SizedBox(height: TjSpace.sm),
                for (final u in unresolved)
                  Padding(
                    padding: const EdgeInsets.only(bottom: TjSpace.sm),
                    child: DropdownButtonFormField<String>(
                      initialValue: _to[u.id],
                      decoration: InputDecoration(
                        labelText: '${_typeLabels[u.type] ?? u.type} ${u.id}',
                        helperText: u.reason == 'INVALID_RECEIVER'
                            ? 'That person cannot take this over.'
                            : null,
                      ),
                      items: [
                        for (final m in _receivers)
                          DropdownMenuItem(
                            value: m.id,
                            child: Text(m.fullName),
                          ),
                      ],
                      onChanged: (v) => setState(() => _to[u.id] = v!),
                    ),
                  ),
              ],
            ],
          ),
        ),
      ),
      actions: [
        TjButton(
          label: 'Cancel',
          variant: TjButtonVariant.text,
          onPressed: () => Navigator.of(context).pop(),
        ),
        TjButton(
          label: unresolved == null ? 'Offboard' : 'Reassign and offboard',
          variant: TjButtonVariant.danger,
          busy: _busy,
          onPressed: complete ? _submit : null,
        ),
      ],
    );
  }
}

/// After offboarding: families whose access ended, to ask again for the
/// person who took them over (REQ-OFF-004). The family must approve.
Future<void> showOffboardFollowUp(
  BuildContext context,
  OffboardResult result,
  Map<String, String> names,
) async {
  if (result.followUp.isEmpty) return;
  await showDialog<void>(
    context: context,
    builder: (dialog) => AlertDialog(
      title: const Text('Ask families for access again'),
      content: SizedBox(
        width: 480,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              'These families have been told that access was withdrawn. Ask '
              'each one to give access to the person who took them over.',
            ),
            const SizedBox(height: TjSpace.md),
            for (final (family, replacement) in result.followUp)
              ListTile(
                contentPadding: EdgeInsets.zero,
                title: Text('Family $family'),
                subtitle: Text('Now with ${names[replacement] ?? replacement}'),
                trailing: TextButton(
                  onPressed: () {
                    Navigator.of(dialog).pop();
                    context.go('/families/$family/requests');
                  },
                  child: const Text('Ask for access'),
                ),
              ),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(dialog).pop(),
          child: const Text('Later'),
        ),
      ],
    ),
  );
}
