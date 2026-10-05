import 'package:flutter/material.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/tokens.dart';

IconData _iconFor(TjTone tone) => switch (tone) {
  TjTone.success => Icons.check_circle_outline,
  TjTone.warning => Icons.warning_amber_outlined,
  TjTone.danger => Icons.error_outline,
  TjTone.info => Icons.info_outline,
  TjTone.neutral => Icons.circle_outlined,
};

/// Inline message: text, icon and colour together, announced to screen
/// readers when it appears.
class TjAlert extends StatelessWidget {
  const TjAlert(
    this.message, {
    this.tone = TjTone.danger,
    this.title,
    this.action,
    super.key,
  });

  final String message;
  final String? title;
  final TjTone tone;
  final Widget? action;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      liveRegion: true,
      container: true,
      child: Container(
        padding: const EdgeInsets.all(TjSpace.md),
        margin: const EdgeInsets.only(bottom: TjSpace.lg),
        decoration: BoxDecoration(
          color: tone.background,
          borderRadius: BorderRadius.circular(TjRadius.md),
          border: Border.all(color: tone.foreground.withValues(alpha: 0.4)),
        ),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(_iconFor(tone), color: tone.foreground),
            const SizedBox(width: TjSpace.sm),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (title != null)
                    Text(
                      title!,
                      style: TextStyle(
                        color: tone.foreground,
                        fontSize: 16,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  Text(
                    message,
                    style: TextStyle(color: tone.foreground, fontSize: 16),
                  ),
                ],
              ),
            ),
            ?action,
          ],
        ),
      ),
    );
  }
}

/// Centred placeholder for a list or screen with nothing in it yet.
class TjEmptyState extends StatelessWidget {
  const TjEmptyState({
    required this.title,
    required this.message,
    this.icon = Icons.inbox_outlined,
    this.action,
    super.key,
  });

  final IconData icon;
  final String title;
  final String message;
  final Widget? action;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    // Scrolls instead of overflowing when placed in a short container.
    return Center(
      child: SingleChildScrollView(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 420),
          child: Padding(
            padding: const EdgeInsets.all(TjSpace.xxl),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(icon, size: 48, color: TjColors.inkMuted),
                const SizedBox(height: TjSpace.lg),
                Text(
                  title,
                  textAlign: TextAlign.center,
                  style: theme.textTheme.titleLarge?.copyWith(
                    color: TjColors.ink,
                  ),
                ),
                const SizedBox(height: TjSpace.sm),
                Text(
                  message,
                  textAlign: TextAlign.center,
                  style: theme.textTheme.bodyLarge?.copyWith(
                    color: TjColors.inkMuted,
                  ),
                ),
                if (action != null) ...[
                  const SizedBox(height: TjSpace.xl),
                  action!,
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// A failure loading data, with a retry.
class TjErrorState extends StatelessWidget {
  const TjErrorState({required this.message, this.onRetry, super.key});

  final String message;
  final VoidCallback? onRetry;

  @override
  Widget build(BuildContext context) => TjEmptyState(
    icon: Icons.cloud_off_outlined,
    title: 'Something went wrong',
    message: message,
    action: onRetry == null
        ? null
        : TjButton(
            label: 'Try again',
            variant: TjButtonVariant.secondary,
            icon: Icons.refresh,
            onPressed: onRetry,
          ),
  );
}

/// The server refused access. Never reveals whether the item exists.
class TjDeniedState extends StatelessWidget {
  const TjDeniedState({super.key});

  @override
  Widget build(BuildContext context) => const TjEmptyState(
    icon: Icons.lock_outline,
    title: 'You do not have access',
    message:
        'Ask your organisation admin if you need access to this area. '
        'Family data is shared only with the family’s approval.',
  );
}

/// Static loading placeholder (no shimmer: respects reduced motion).
class TjSkeleton extends StatelessWidget {
  const TjSkeleton({this.height = 16, this.width, super.key});

  final double height;
  final double? width;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      label: 'Loading',
      child: Container(
        height: height,
        width: width,
        decoration: BoxDecoration(
          color: TjColors.border,
          borderRadius: BorderRadius.circular(TjRadius.sm),
        ),
      ),
    );
  }
}

/// Brief confirmation, shown at the bottom of the screen.
void showTjToast(
  BuildContext context,
  String message, {
  TjTone tone = TjTone.success,
}) {
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(
      SnackBar(
        behavior: SnackBarBehavior.floating,
        backgroundColor: TjColors.ink,
        content: Row(
          children: [
            Icon(_iconFor(tone), color: TjColors.surface),
            const SizedBox(width: TjSpace.sm),
            Expanded(
              child: Text(
                message,
                style: const TextStyle(color: TjColors.surface, fontSize: 16),
              ),
            ),
          ],
        ),
      ),
    );
}

/// Confirmation dialog for consequential actions. Resolves to true only on
/// an explicit confirm.
Future<bool> showTjConfirm(
  BuildContext context, {
  required String title,
  required String message,
  required String confirmLabel,
  bool destructive = false,
}) async {
  final result = await showDialog<bool>(
    context: context,
    builder: (context) => AlertDialog(
      title: Text(title),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 440),
        child: Text(message, style: const TextStyle(fontSize: 16)),
      ),
      actions: [
        TjButton(
          label: 'Cancel',
          variant: TjButtonVariant.text,
          onPressed: () => Navigator.of(context).pop(false),
        ),
        TjButton(
          label: confirmLabel,
          variant: destructive
              ? TjButtonVariant.danger
              : TjButtonVariant.primary,
          onPressed: () => Navigator.of(context).pop(true),
        ),
      ],
    ),
  );
  return result ?? false;
}
