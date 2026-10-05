import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/core/url_token.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/components/tj_fields.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/onboarding/onboarding_api.dart';

/// Shared password rules shown before the server's own check (REQ-AUTH-010).
String? _passwordHint(String? v) {
  if (v == null || v.length < 12) return 'Use at least 12 characters.';
  return null;
}

/// Sets a password from an emailed invitation (T-041, REQ-AUTH-018).
///
/// The token arrives in the URL fragment and is removed from the address bar
/// as soon as it is read. Accepting proves control of the email address.
class AcceptInvitationScreen extends ConsumerStatefulWidget {
  const AcceptInvitationScreen({this.token, super.key});

  /// For tests; in the browser the token is read from the URL fragment.
  final String? token;

  @override
  ConsumerState<AcceptInvitationScreen> createState() =>
      _AcceptInvitationScreenState();
}

class _AcceptInvitationScreenState
    extends ConsumerState<AcceptInvitationScreen> {
  late final String? _token = widget.token ?? takeFragmentToken();
  final _form = GlobalKey<FormState>();
  final _name = TextEditingController();
  final _password = TextEditingController();
  final _confirm = TextEditingController();
  bool _busy = false;
  bool _done = false;
  ApiError? _error;

  @override
  void dispose() {
    for (final c in [_name, _password, _confirm]) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _submit() async {
    if (!(_form.currentState?.validate() ?? false)) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await ref
          .read(onboardingApiProvider)
          .acceptInvitation(
            token: _token!,
            password: _password.text,
            fullName: _name.text.trim().isEmpty ? null : _name.text.trim(),
          );
      if (mounted) setState(() => _done = true);
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_token == null) {
      return const _LinkProblem();
    }
    if (_done) {
      return AuthScaffold(
        title: 'You are all set',
        subtitle:
            'Your password is saved. Sign in, then set up your '
            'authenticator app.',
        child: TjButton(
          label: 'Sign in',
          expand: true,
          onPressed: () => context.go('/sign-in'),
        ),
      );
    }
    return AuthScaffold(
      title: 'Accept your invitation',
      subtitle: 'Choose a password for your Tijori partner account.',
      child: Form(
        key: _form,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (_error != null && _error!.fieldErrors.isEmpty) ...[
              TjAlert(
                _error!.code == 'AUTH_TOKEN_INVALID'
                    ? 'This invitation link is invalid or has expired. Ask '
                          'for a new invitation.'
                    : errorMessage(_error!),
              ),
              const SizedBox(height: 16),
            ],
            TjTextField(
              label: 'Your full name (optional)',
              controller: _name,
              autofillHints: const [AutofillHints.name],
            ),
            const SizedBox(height: 16),
            TjTextField(
              label: 'New password',
              helper: 'At least 12 characters. A long phrase works well.',
              controller: _password,
              obscure: true,
              autofillHints: const [AutofillHints.newPassword],
              serverError: _error?.messageFor('password'),
              validator: _passwordHint,
            ),
            const SizedBox(height: 16),
            TjTextField(
              label: 'Confirm password',
              controller: _confirm,
              obscure: true,
              autofillHints: const [AutofillHints.newPassword],
              validator: (v) =>
                  v == _password.text ? null : 'The passwords do not match.',
            ),
            const SizedBox(height: 24),
            BusyButton(
              label: 'Save password',
              busy: _busy,
              onPressed: _submit,
            ),
          ],
        ),
      ),
    );
  }
}

/// Asks for a reset link. Always shows the same confirmation (REQ-AUTH-004).
class ForgotPasswordScreen extends ConsumerStatefulWidget {
  const ForgotPasswordScreen({super.key});

  @override
  ConsumerState<ForgotPasswordScreen> createState() =>
      _ForgotPasswordScreenState();
}

class _ForgotPasswordScreenState extends ConsumerState<ForgotPasswordScreen> {
  final _email = TextEditingController();
  bool _busy = false;
  bool _sent = false;
  ApiError? _error;

  @override
  void dispose() {
    _email.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (!_email.text.contains('@')) {
      setState(
        () => _error = const ApiError(
          status: 422,
          code: 'VALIDATION_FAILED',
          title: 'Enter your work email address.',
        ),
      );
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await ref.read(onboardingApiProvider).forgotPassword(_email.text.trim());
      if (mounted) setState(() => _sent = true);
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_sent) {
      return AuthScaffold(
        title: 'Check your email',
        subtitle:
            'If an account exists for that address, we have sent a link to '
            'reset the password. It is valid for 30 minutes.',
        child: TjButton(
          label: 'Back to sign in',
          variant: TjButtonVariant.secondary,
          onPressed: () => context.go('/sign-in'),
        ),
      );
    }
    return AuthScaffold(
      title: 'Reset your password',
      subtitle: 'We will email you a link to choose a new password.',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (_error != null) ...[
            TjAlert(errorMessage(_error!)),
            const SizedBox(height: 16),
          ],
          TjTextField(
            label: 'Work email',
            controller: _email,
            keyboardType: TextInputType.emailAddress,
            autofillHints: const [AutofillHints.email],
            onSubmitted: (_) => _submit(),
          ),
          const SizedBox(height: 24),
          BusyButton(label: 'Send link', busy: _busy, onPressed: _submit),
          TjButton(
            label: 'Back to sign in',
            variant: TjButtonVariant.text,
            onPressed: () => context.go('/sign-in'),
          ),
        ],
      ),
    );
  }
}

/// Sets a new password from a reset link. Ends every session (REQ-AUTH-020).
class ResetPasswordScreen extends ConsumerStatefulWidget {
  const ResetPasswordScreen({this.token, super.key});
  final String? token;

  @override
  ConsumerState<ResetPasswordScreen> createState() =>
      _ResetPasswordScreenState();
}

class _ResetPasswordScreenState extends ConsumerState<ResetPasswordScreen> {
  late final String? _token = widget.token ?? takeFragmentToken();
  final _form = GlobalKey<FormState>();
  final _password = TextEditingController();
  bool _busy = false;
  bool _done = false;
  ApiError? _error;

  @override
  void dispose() {
    _password.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (!(_form.currentState?.validate() ?? false)) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await ref
          .read(onboardingApiProvider)
          .resetPassword(token: _token!, password: _password.text);
      if (mounted) setState(() => _done = true);
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_token == null) return const _LinkProblem();
    if (_done) {
      return AuthScaffold(
        title: 'Password changed',
        subtitle: 'For your security, every device has been signed out.',
        child: TjButton(
          label: 'Sign in',
          expand: true,
          onPressed: () => context.go('/sign-in'),
        ),
      );
    }
    return AuthScaffold(
      title: 'Choose a new password',
      child: Form(
        key: _form,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (_error != null && _error!.fieldErrors.isEmpty) ...[
              TjAlert(
                _error!.code == 'AUTH_TOKEN_INVALID'
                    ? 'This link is invalid or has expired. Request a new one.'
                    : errorMessage(_error!),
              ),
              const SizedBox(height: 16),
            ],
            TjTextField(
              label: 'New password',
              controller: _password,
              obscure: true,
              autofillHints: const [AutofillHints.newPassword],
              serverError: _error?.messageFor('password'),
              validator: _passwordHint,
            ),
            const SizedBox(height: 24),
            BusyButton(
              label: 'Save password',
              busy: _busy,
              onPressed: _submit,
            ),
          ],
        ),
      ),
    );
  }
}

class _LinkProblem extends StatelessWidget {
  const _LinkProblem();

  @override
  Widget build(BuildContext context) => AuthScaffold(
    title: 'This link does not work',
    subtitle:
        'Open the link exactly as it appears in the email. Links can be '
        'used once and expire.',
    child: TjButton(
      label: 'Back to sign in',
      variant: TjButtonVariant.secondary,
      onPressed: () => context.go('/sign-in'),
    ),
  );
}
