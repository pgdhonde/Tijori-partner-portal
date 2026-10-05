import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/components/tj_fields.dart';
import 'package:tijori_partner/design_system/status_presenter.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/families/families_api.dart';

/// Invite a family to link with the organisation (T-071, REQ-LINK-002).
///
/// The family decides in the Tijori app, including which summary details to
/// share. Nothing here tells the partner whether the person already uses
/// Tijori.
class InviteFamilyDialog extends ConsumerStatefulWidget {
  const InviteFamilyDialog({super.key});

  @override
  ConsumerState<InviteFamilyDialog> createState() => _InviteFamilyDialogState();
}

class _InviteFamilyDialogState extends ConsumerState<InviteFamilyDialog> {
  final _form = GlobalKey<FormState>();
  final _name = TextEditingController();
  final _contact = TextEditingController();
  final _message = TextEditingController();
  final String _key = newInvitationKey();
  bool _busy = false;
  ApiError? _error;

  @override
  void dispose() {
    for (final c in [_name, _contact, _message]) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _send() async {
    if (!(_form.currentState?.validate() ?? false)) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    final contact = _contact.text.trim();
    final isEmail = contact.contains('@');
    try {
      await ref
          .read(familiesApiProvider)
          .invite(
            displayName: _name.text.trim(),
            email: isEmail ? contact : null,
            phone: isEmail ? null : contact.replaceAll(RegExp(r'[\s()-]'), ''),
            message: _message.text.trim().isEmpty ? null : _message.text.trim(),
            idempotencyKey: _key,
          );
      if (mounted) Navigator.of(context).pop(true);
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('Invite a family'),
      content: SizedBox(
        width: 460,
        child: Form(
          key: _form,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Text(
                'The family receives the invitation in the Tijori app or by '
                'email. You see their details only after they accept, and '
                'only what they choose to share.',
                style: TextStyle(fontSize: 16, color: TjColors.inkMuted),
              ),
              const SizedBox(height: TjSpace.lg),
              if (_error != null && _error!.fieldErrors.isEmpty) ...[
                TjAlert(errorMessage(_error!)),
                const SizedBox(height: TjSpace.md),
              ],
              TjTextField(
                label: 'Family name',
                controller: _name,
                validator: (v) =>
                    (v ?? '').trim().isEmpty ? 'Enter a name.' : null,
              ),
              const SizedBox(height: TjSpace.lg),
              TjTextField(
                label: 'Email or mobile number',
                helper: 'Mobile numbers with country code, e.g. +9198…',
                controller: _contact,
                serverError:
                    _error?.messageFor('email') ?? _error?.messageFor('phone'),
                validator: (v) {
                  final value = (v ?? '').trim();
                  if (value.contains('@')) return null;
                  return RegExp(
                        r'^\+[1-9][0-9]{7,14}$',
                      ).hasMatch(value.replaceAll(RegExp(r'[\s()-]'), ''))
                      ? null
                      : 'Enter an email address or a mobile number.';
                },
              ),
              const SizedBox(height: TjSpace.lg),
              TjTextField(
                label: 'Message (optional)',
                controller: _message,
                maxLength: 500,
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

/// Invitations sent by the organisation and their status.
class InvitationsDialog extends ConsumerStatefulWidget {
  const InvitationsDialog({super.key});

  @override
  ConsumerState<InvitationsDialog> createState() => _InvitationsDialogState();
}

class _InvitationsDialogState extends ConsumerState<InvitationsDialog> {
  late Future<List<Invitation>> _future = ref
      .read(familiesApiProvider)
      .invitations();

  Future<void> _cancel(Invitation invitation) async {
    try {
      await ref.read(familiesApiProvider).cancelInvitation(invitation.id);
    } on ApiError catch (e) {
      if (mounted) showTjToast(context, errorMessage(e), tone: TjTone.danger);
    }
    setState(() {
      _future = ref.read(familiesApiProvider).invitations();
    });
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('Invitations'),
      content: SizedBox(
        width: 560,
        child: FutureBuilder<List<Invitation>>(
          future: _future,
          builder: (context, snapshot) {
            if (snapshot.hasError) {
              return TjAlert(errorMessage(snapshot.error!));
            }
            if (!snapshot.hasData) return const LinearProgressIndicator();
            final rows = snapshot.data!;
            if (rows.isEmpty) return const Text('No invitations sent yet.');
            return SingleChildScrollView(
              child: Column(
                children: [
                  for (final i in rows)
                    ListTile(
                      contentPadding: EdgeInsets.zero,
                      title: Text(i.displayName ?? 'Family'),
                      subtitle: Text(i.contact ?? ''),
                      trailing: Wrap(
                        spacing: TjSpace.sm,
                        crossAxisAlignment: WrapCrossAlignment.center,
                        children: [
                          TjStatusChip(
                            kind: StatusKind.familyLink,
                            code: i.status,
                          ),
                          if (i.status == 'PENDING_CUSTOMER_ACCEPTANCE')
                            TjButton(
                              label: 'Withdraw',
                              variant: TjButtonVariant.text,
                              onPressed: () => _cancel(i),
                            ),
                        ],
                      ),
                    ),
                ],
              ),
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
