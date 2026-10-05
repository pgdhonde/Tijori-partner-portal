import 'package:flutter/material.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/tokens.dart';

/// Centred card layout shared by the sign-in screens.
class AuthScaffold extends StatelessWidget {
  const AuthScaffold({
    required this.title,
    required this.child,
    this.subtitle,
    super.key,
  });

  final String title;
  final String? subtitle;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      backgroundColor: TjColors.surfaceAlt,
      body: Center(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(24),
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 440),
            child: Card(
              elevation: 0,
              color: TjColors.surface,
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(12),
                side: const BorderSide(color: TjColors.border),
              ),
              child: Padding(
                padding: const EdgeInsets.all(32),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text(
                      'Tijori Partner',
                      style: theme.textTheme.titleLarge?.copyWith(
                        color: TjColors.primaryStrong,
                      ),
                    ),
                    const SizedBox(height: 24),
                    Text(title, style: theme.textTheme.headlineSmall),
                    if (subtitle != null) ...[
                      const SizedBox(height: 8),
                      Text(
                        subtitle!,
                        style: theme.textTheme.bodyLarge?.copyWith(
                          color: TjColors.inkMuted,
                        ),
                      ),
                    ],
                    const SizedBox(height: 24),
                    child,
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// Inline error banner for the sign-in screens.
class ErrorBanner extends StatelessWidget {
  const ErrorBanner(this.message, {super.key});

  final String message;

  @override
  Widget build(BuildContext context) => TjAlert(message);
}

/// User-facing text for an API error. Titles come from the server's error
/// registry; a few codes get friendlier, more actionable wording.
String errorMessage(Object error) {
  if (error is! ApiError) return 'Something went wrong. Please try again.';
  return switch (error.code) {
    'AUTH_INVALID_CREDENTIALS' => 'That email and password do not match.',
    'AUTH_ACCOUNT_LOCKED' =>
      'This account is locked for 30 minutes after too many attempts. '
          'We have emailed you.',
    'RATE_LIMITED' =>
      error.retryAfterSeconds != null
          ? 'Too many attempts. Try again in ${error.retryAfterSeconds} '
                'seconds.'
          : 'Too many attempts. Please wait a moment.',
    'AUTH_MFA_INVALID' => 'That code is not right. Check your app and retry.',
    'AUTH_CHALLENGE_EXPIRED' =>
      'This sign-in attempt has expired. Please start again.',
    _ => error.title,
  };
}

/// Full-width primary action with a busy state.
class BusyButton extends StatelessWidget {
  const BusyButton({
    required this.label,
    required this.busy,
    required this.onPressed,
    super.key,
  });

  final String label;
  final bool busy;
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) =>
      TjButton(label: label, busy: busy, onPressed: onPressed, expand: true);
}
