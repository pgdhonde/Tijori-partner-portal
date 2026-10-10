import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';

class MfaScreen extends ConsumerStatefulWidget {
  const MfaScreen({super.key});

  @override
  ConsumerState<MfaScreen> createState() => _MfaScreenState();
}

class _MfaScreenState extends ConsumerState<MfaScreen> {
  final _code = TextEditingController();
  bool _useRecovery = false;
  bool _busy = false;
  Object? _error;

  @override
  void dispose() {
    _code.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final code = _code.text.trim();
    if (code.isEmpty) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await ref
          .read(authControllerProvider.notifier)
          .verifyMfa(code, method: _useRecovery ? 'RECOVERY_CODE' : 'TOTP');
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
      if (e.code == 'AUTH_CHALLENGE_EXPIRED' && mounted) {
        await ref
            .read(authControllerProvider.notifier)
            .logout(
              reason: errorMessage(e),
            );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(authControllerProvider);
    final canUseRecovery =
        state is MfaRequired && state.methods.contains('RECOVERY_CODE');
    return AuthScaffold(
      title: _useRecovery ? 'Use a recovery code' : 'Enter your code',
      subtitle: _useRecovery
          ? 'Each recovery code works once.'
          : 'Open your authenticator app and enter the 6-digit code for '
                'Tijori Partner.',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (_error != null) ErrorBanner(errorMessage(_error!)),
          // Its own semantics node: otherwise the heading and help text
          // merge into the field's name and a screen reader reads the
          // whole card as its label.
          Semantics(
            container: true,
            child: TextField(
              controller: _code,
              // Deliberately not autofocused: on Flutter web with the
              // semantics tree on (screen readers), an autofocused field
              // accepts no typed input.
              decoration: InputDecoration(
                labelText: _useRecovery ? 'Recovery code' : '6-digit code',
                border: const OutlineInputBorder(),
              ),
              style: const TextStyle(fontSize: 22, letterSpacing: 4),
              keyboardType: _useRecovery
                  ? TextInputType.text
                  : TextInputType.number,
              autofillHints: const [AutofillHints.oneTimeCode],
              inputFormatters: _useRecovery
                  ? [LengthLimitingTextInputFormatter(16)]
                  : [
                      FilteringTextInputFormatter.digitsOnly,
                      LengthLimitingTextInputFormatter(6),
                    ],
              onSubmitted: (_) => _submit(),
            ),
          ),
          const SizedBox(height: 24),
          BusyButton(label: 'Verify', busy: _busy, onPressed: _submit),
          const SizedBox(height: 8),
          if (canUseRecovery)
            TextButton(
              style: TextButton.styleFrom(
                minimumSize: const Size.fromHeight(44),
              ),
              onPressed: () => setState(() {
                _useRecovery = !_useRecovery;
                _code.clear();
                _error = null;
              }),
              child: Text(
                _useRecovery
                    ? 'Use my authenticator app instead'
                    : 'Use a recovery code instead',
              ),
            ),
          TextButton(
            style: TextButton.styleFrom(minimumSize: const Size.fromHeight(44)),
            onPressed: () => ref.read(authControllerProvider.notifier).logout(),
            child: const Text('Back to sign in'),
          ),
        ],
      ),
    );
  }
}
