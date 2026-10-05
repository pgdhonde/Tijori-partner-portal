import 'package:flutter/material.dart';
import 'package:tijori_partner/design_system/tokens.dart';

enum TjButtonVariant { primary, secondary, text, danger }

/// The one button component. Shows a spinner and blocks repeat taps while
/// [busy], and keeps a 48 px minimum height (44 px for text buttons).
class TjButton extends StatelessWidget {
  const TjButton({
    required this.label,
    required this.onPressed,
    this.variant = TjButtonVariant.primary,
    this.icon,
    this.busy = false,
    this.expand = false,
    super.key,
  });

  final String label;
  final VoidCallback? onPressed;
  final TjButtonVariant variant;
  final IconData? icon;
  final bool busy;
  final bool expand;

  @override
  Widget build(BuildContext context) {
    final onTap = busy ? null : onPressed;
    final minimum = Size(
      expand ? double.infinity : 0,
      variant == TjButtonVariant.text ? TjSize.minTarget : TjSize.buttonHeight,
    );
    const textStyle = TextStyle(fontSize: 16, fontWeight: FontWeight.w600);
    final Widget content = busy
        ? const SizedBox.square(
            dimension: 20,
            child: CircularProgressIndicator(strokeWidth: 2),
          )
        : Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              if (icon != null) ...[
                Icon(icon, size: 20),
                const SizedBox(width: 8),
              ],
              Flexible(child: Text(label, overflow: TextOverflow.ellipsis)),
            ],
          );
    final button = switch (variant) {
      TjButtonVariant.primary => FilledButton(
        style: FilledButton.styleFrom(
          minimumSize: minimum,
          textStyle: textStyle,
        ),
        onPressed: onTap,
        child: content,
      ),
      TjButtonVariant.danger => FilledButton(
        style: FilledButton.styleFrom(
          minimumSize: minimum,
          textStyle: textStyle,
          backgroundColor: TjColors.danger,
          foregroundColor: TjColors.surface,
        ),
        onPressed: onTap,
        child: content,
      ),
      TjButtonVariant.secondary => OutlinedButton(
        style: OutlinedButton.styleFrom(
          minimumSize: minimum,
          textStyle: textStyle,
        ),
        onPressed: onTap,
        child: content,
      ),
      TjButtonVariant.text => TextButton(
        style: TextButton.styleFrom(minimumSize: minimum, textStyle: textStyle),
        onPressed: onTap,
        child: content,
      ),
    };
    if (!busy) return button;
    // While busy, announce the state instead of the spinner's (empty) node.
    return Semantics(
      button: true,
      enabled: false,
      label: '$label, in progress',
      excludeSemantics: true,
      child: button,
    );
  }
}
