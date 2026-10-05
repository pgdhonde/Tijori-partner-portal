import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/components/tj_fields.dart';
import 'package:tijori_partner/design_system/status_presenter.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/families/families_api.dart';

/// Checklist tab (T-081, REQ-CHK-004/005).
///
/// Family steps (verifying contacts, adding members...) tick themselves when
/// the family does them in the Tijori app; partners can only remind, at most
/// once a day. Partner steps are completed and reviewed here.
class ChecklistTab extends ConsumerStatefulWidget {
  const ChecklistTab({required this.familyId, super.key});
  final String familyId;

  @override
  ConsumerState<ChecklistTab> createState() => _ChecklistTabState();
}

class _ChecklistTabState extends ConsumerState<ChecklistTab> {
  List<ChecklistItem>? _items;
  Object? _error;

  FamiliesApi get _api => ref.read(familiesApiProvider);

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  Future<void> _load() async {
    try {
      final items = await _api.checklist(widget.familyId);
      if (mounted) setState(() => _items = items);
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
      final message = e.code == 'RATE_LIMITED'
          ? 'A reminder was already sent today for this step.'
          : e.messageFor('status') ?? errorMessage(e);
      showTjToast(context, message, tone: TjTone.danger);
    }
  }

  Future<void> _comment(ChecklistItem item) async {
    final body = await showDialog<String>(
      context: context,
      builder: (_) => const _CommentDialog(),
    );
    if (body == null || body.trim().isEmpty) return;
    await _act(
      () => _api.comment(widget.familyId, item.id, body.trim()),
      'Comment added',
    );
  }

  @override
  Widget build(BuildContext context) {
    final auth = ref.watch(authControllerProvider);
    final canManage = auth is SignedIn && auth.me.can('checklist.manage');
    if (_error != null) {
      return TjErrorState(message: errorMessage(_error!), onRetry: _load);
    }
    final items = _items;
    if (items == null) return const Center(child: CircularProgressIndicator());
    if (items.isEmpty) {
      return const TjEmptyState(
        icon: Icons.checklist_outlined,
        title: 'No checklist yet',
        message: 'It is created when the family accepts the link.',
      );
    }
    final now = DateTime.now();
    final date = MaterialLocalizations.of(context);
    return ListView(
      padding: const EdgeInsets.only(top: TjSpace.lg),
      children: [
        for (final item in items)
          Card(
            elevation: 0,
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(TjRadius.md),
              side: const BorderSide(color: TjColors.border),
            ),
            child: Padding(
              padding: const EdgeInsets.all(TjSpace.lg),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          item.label,
                          style: const TextStyle(
                            fontSize: 16,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ),
                      TjStatusChip(
                        kind: StatusKind.checklistItem,
                        code: item.status,
                      ),
                    ],
                  ),
                  const SizedBox(height: TjSpace.xs),
                  Text(
                    [
                      if (item.familyStep)
                        'Done by the family in the Tijori app'
                      else
                        'Your team’s step',
                      if (item.dueAt != null)
                        'due ${date.formatMediumDate(item.dueAt!)}',
                    ].join(' · '),
                    style: const TextStyle(color: TjColors.inkMuted),
                  ),
                  for (final c in item.comments)
                    Padding(
                      padding: const EdgeInsets.only(top: TjSpace.xs),
                      child: Text('“${c.body}”'),
                    ),
                  if (canManage) ...[
                    const SizedBox(height: TjSpace.sm),
                    Wrap(
                      spacing: TjSpace.sm,
                      children: [
                        if (!item.familyStep && item.status == 'PENDING')
                          TjButton(
                            label: 'Mark done',
                            variant: TjButtonVariant.secondary,
                            onPressed: () => _act(
                              () => _api.updateItem(
                                widget.familyId,
                                item.id,
                                {'status': 'DONE'},
                              ),
                              'Marked done',
                            ),
                          ),
                        if (item.status == 'DONE')
                          TjButton(
                            label: 'Mark reviewed',
                            variant: TjButtonVariant.secondary,
                            onPressed: () => _act(
                              () => _api.updateItem(
                                widget.familyId,
                                item.id,
                                {'status': 'REVIEWED'},
                              ),
                              'Marked reviewed',
                            ),
                          ),
                        if (item.familyStep && item.status == 'PENDING')
                          TjButton(
                            label: 'Send reminder',
                            variant: TjButtonVariant.text,
                            onPressed:
                                item.canRemindAfter != null &&
                                    item.canRemindAfter!.isAfter(now)
                                ? null
                                : () => _act(
                                    () => _api.remind(
                                      widget.familyId,
                                      item.id,
                                    ),
                                    'Reminder sent to the family',
                                  ),
                          ),
                        TjButton(
                          label: 'Comment',
                          variant: TjButtonVariant.text,
                          onPressed: () => _comment(item),
                        ),
                      ],
                    ),
                  ],
                ],
              ),
            ),
          ),
      ],
    );
  }
}

class _CommentDialog extends StatefulWidget {
  const _CommentDialog();

  @override
  State<_CommentDialog> createState() => _CommentDialogState();
}

class _CommentDialogState extends State<_CommentDialog> {
  final _body = TextEditingController();

  @override
  void dispose() {
    _body.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('Add a comment'),
    content: SizedBox(
      width: 420,
      child: TjTextField(
        label: 'Comment for your team',
        helper: 'Visible to your organisation only. Never share vault details.',
        controller: _body,
        maxLength: 2000,
      ),
    ),
    actions: [
      TjButton(
        label: 'Cancel',
        variant: TjButtonVariant.text,
        onPressed: () => Navigator.of(context).pop(),
      ),
      TjButton(
        label: 'Add',
        onPressed: () => Navigator.of(context).pop(_body.text),
      ),
    ],
  );
}
