import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_models.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';

/// Mandatory MFA enrolment (REQ-AUTH-002): set up an authenticator app, then
/// save the one-time recovery codes.
class EnrolScreen extends ConsumerStatefulWidget {
  const EnrolScreen({super.key});

  @override
  ConsumerState<EnrolScreen> createState() => _EnrolScreenState();
}

class _EnrolScreenState extends ConsumerState<EnrolScreen> {
  final _code = TextEditingController();
  TotpEnrolment? _enrolment;
  bool _busy = false;
  bool _savedCodes = false;
  Object? _error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _start());
  }

  @override
  void dispose() {
    _code.dispose();
    super.dispose();
  }

  Future<void> _run(Future<void> Function() action) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await action();
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _start() => _run(() async {
    final enrolment = await ref
        .read(authControllerProvider.notifier)
        .startEnrolment();
    if (mounted) setState(() => _enrolment = enrolment);
  });

  Future<void> _confirm() async {
    final enrolment = _enrolment;
    if (enrolment == null || _code.text.trim().length != 6) return;
    await _run(
      () => ref
          .read(authControllerProvider.notifier)
          .confirmEnrolment(enrolment.factorId, _code.text.trim()),
    );
  }

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(authControllerProvider);
    final codes = state is EnrolmentRequired ? state.recoveryCodes : null;
    if (codes != null) return _recoveryCodes(codes);

    final enrolment = _enrolment;
    return AuthScaffold(
      title: 'Set up two-step sign-in',
      subtitle:
          'Every partner account needs an authenticator app. Add Tijori '
          'Partner to your app with this key, then enter the code it shows.',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (_error != null) ErrorBanner(errorMessage(_error!)),
          if (enrolment == null)
            const Center(child: CircularProgressIndicator())
          else ...[
            const Text('Setup key', style: TextStyle(fontSize: 14)),
            const SizedBox(height: 4),
            Row(
              children: [
                Expanded(
                  child: SelectableText(
                    enrolment.groupedSecret,
                    style: const TextStyle(
                      fontSize: 18,
                      fontFeatures: [FontFeature.tabularFigures()],
                      letterSpacing: 1,
                    ),
                  ),
                ),
                IconButton(
                  tooltip: 'Copy setup key',
                  icon: const Icon(Icons.copy),
                  onPressed: () => Clipboard.setData(
                    ClipboardData(text: enrolment.secret),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 20),
            TextField(
              controller: _code,
              decoration: const InputDecoration(
                labelText: '6-digit code from your app',
                border: OutlineInputBorder(),
              ),
              style: const TextStyle(fontSize: 22, letterSpacing: 4),
              keyboardType: TextInputType.number,
              inputFormatters: [
                FilteringTextInputFormatter.digitsOnly,
                LengthLimitingTextInputFormatter(6),
              ],
              onSubmitted: (_) => _confirm(),
            ),
            const SizedBox(height: 24),
            BusyButton(label: 'Confirm', busy: _busy, onPressed: _confirm),
          ],
        ],
      ),
    );
  }

  Widget _recoveryCodes(List<String> codes) {
    return AuthScaffold(
      title: 'Save your recovery codes',
      subtitle:
          'If you lose your phone, each code lets you sign in once. They '
          'will not be shown again. Store them somewhere safe and private.',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          DecoratedBox(
            decoration: BoxDecoration(
              color: TjColors.surfaceAlt,
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: TjColors.border),
            ),
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: SelectableText(
                codes.join('\n'),
                style: const TextStyle(
                  fontSize: 18,
                  fontFeatures: [FontFeature.tabularFigures()],
                  height: 1.6,
                ),
              ),
            ),
          ),
          const SizedBox(height: 8),
          OutlinedButton.icon(
            style: OutlinedButton.styleFrom(
              minimumSize: const Size.fromHeight(44),
            ),
            icon: const Icon(Icons.copy),
            label: const Text('Copy codes'),
            onPressed: () => Clipboard.setData(
              ClipboardData(text: codes.join('\n')),
            ),
          ),
          const SizedBox(height: 16),
          CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            value: _savedCodes,
            onChanged: (v) => setState(() => _savedCodes = v ?? false),
            title: const Text('I have saved my recovery codes'),
            controlAffinity: ListTileControlAffinity.leading,
          ),
          const SizedBox(height: 16),
          BusyButton(
            label: 'Continue to Tijori Partner',
            busy: _busy,
            onPressed: _savedCodes
                ? () => _run(
                    () => ref
                        .read(authControllerProvider.notifier)
                        .finishEnrolment(),
                  )
                : null,
          ),
        ],
      ),
    );
  }
}
