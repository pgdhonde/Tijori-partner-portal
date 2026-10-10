import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_client.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';

/// Runs [action]; if the server asks for step-up (design §6.3), asks the
/// user for a fresh authenticator code, confirms it and runs [action] once
/// more. Returns null if the user cancels.
///
/// The server decides when step-up is needed; this helper only collects the
/// code. It never caches or stores the code.
Future<T?> withStepUp<T>(
  BuildContext context,
  WidgetRef ref,
  Future<T> Function() action,
) async {
  try {
    return await action();
  } on ApiError catch (e) {
    if (e.code != 'AUTH_STEP_UP_REQUIRED' || !context.mounted) rethrow;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (_) => _StepUpDialog(api: ref.read(apiClientProvider)),
    );
    if (confirmed != true) return null;
    return action();
  }
}

class _StepUpDialog extends StatefulWidget {
  const _StepUpDialog({required this.api});
  final ApiClient api;

  @override
  State<_StepUpDialog> createState() => _StepUpDialogState();
}

class _StepUpDialogState extends State<_StepUpDialog> {
  final _code = TextEditingController();
  bool _busy = false;
  String? _error;

  @override
  void dispose() {
    _code.dispose();
    super.dispose();
  }

  Future<void> _confirm() async {
    final code = _code.text.trim();
    if (!RegExp(r'^\d{6}$').hasMatch(code)) {
      setState(() => _error = 'Enter the 6-digit code from your app.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.api.post(
        '/auth/step-up',
        body: {'method': 'TOTP', 'code': code},
      );
      if (mounted) Navigator.of(context).pop(true);
    } on ApiError catch (e) {
      if (mounted) {
        setState(
          () => _error = e.code == 'AUTH_MFA_INVALID'
              ? 'That code is not right. Wait for the next code and retry.'
              : e.title,
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('Confirm it is you'),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 400),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text(
              'This change needs a fresh confirmation. Enter the current '
              'code from your authenticator app.',
              style: TextStyle(fontSize: 16),
            ),
            const SizedBox(height: 16),
            if (_error != null) ...[
              TjAlert(_error!),
              const SizedBox(height: 8),
            ],
            TextField(
              controller: _code,
              // Deliberately not autofocused: on Flutter web with the
              // semantics tree on (screen readers), an autofocused field
              // accepts no typed input.
              keyboardType: TextInputType.number,
              autofillHints: const [AutofillHints.oneTimeCode],
              inputFormatters: [
                FilteringTextInputFormatter.digitsOnly,
                LengthLimitingTextInputFormatter(6),
              ],
              decoration: const InputDecoration(
                labelText: 'Authenticator code',
                border: OutlineInputBorder(),
              ),
              onSubmitted: (_) => _confirm(),
            ),
          ],
        ),
      ),
      actions: [
        TjButton(
          label: 'Cancel',
          variant: TjButtonVariant.text,
          onPressed: () => Navigator.of(context).pop(false),
        ),
        TjButton(label: 'Confirm', busy: _busy, onPressed: _confirm),
      ],
    );
  }
}
