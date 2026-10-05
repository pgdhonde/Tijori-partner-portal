import 'package:flutter/material.dart';
import 'package:tijori_partner/design_system/status_presenter.dart';
import 'package:tijori_partner/design_system/tokens.dart';

/// Bordered content card with an optional title and actions.
class TjCard extends StatelessWidget {
  const TjCard({required this.child, this.title, this.actions, super.key});

  final String? title;
  final List<Widget>? actions;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    // A Material (not a coloured box) so list tiles and checkboxes inside the
    // card keep their hover and ink feedback.
    return Material(
      color: TjColors.surface,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(TjRadius.lg),
        side: const BorderSide(color: TjColors.border),
      ),
      clipBehavior: Clip.antiAlias,
      child: Padding(
        padding: const EdgeInsets.all(TjSpace.xl),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          mainAxisSize: MainAxisSize.min,
          children: [
            if (title != null || actions != null) ...[
              Row(
                children: [
                  if (title != null)
                    Expanded(
                      child: Semantics(
                        header: true,
                        child: Text(
                          title!,
                          style: const TextStyle(
                            fontSize: 18,
                            fontWeight: FontWeight.w600,
                            color: TjColors.ink,
                          ),
                        ),
                      ),
                    ),
                  ...?actions,
                ],
              ),
              const SizedBox(height: TjSpace.lg),
            ],
            child,
          ],
        ),
      ),
    );
  }
}

/// Status shown as text + icon + tone, never colour alone (REQ-UX-005).
/// Labels come from [StatusPresenter], the single source of status wording.
class TjStatusChip extends StatelessWidget {
  const TjStatusChip({required this.kind, required this.code, super.key});

  final StatusKind kind;
  final String code;

  @override
  Widget build(BuildContext context) {
    final status = StatusPresenter.of(kind, code);
    return Semantics(
      label: 'Status: ${status.label}',
      excludeSemantics: true,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
        decoration: BoxDecoration(
          color: status.tone.background,
          borderRadius: BorderRadius.circular(999),
          border: Border.all(
            color: status.tone.foreground.withValues(alpha: 0.3),
          ),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(status.icon, size: 16, color: status.tone.foreground),
            const SizedBox(width: 6),
            // Narrow table cells: shorten with an ellipsis rather than
            // overflow; the full label stays in the semantics label above.
            Flexible(
              child: Text(
                status.label,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  color: status.tone.foreground,
                  fontSize: 14,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Dashboard counter. Tappable tiles lead to the filtered list they count.
class TjStatTile extends StatelessWidget {
  const TjStatTile({
    required this.label,
    required this.value,
    this.caption,
    this.onTap,
    super.key,
  });

  final String label;
  final String value;
  final String? caption;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: onTap != null,
      label: '$label: $value${caption == null ? '' : ', $caption'}',
      excludeSemantics: true,
      child: Material(
        color: TjColors.surface,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(TjRadius.lg),
          side: const BorderSide(color: TjColors.border),
        ),
        child: InkWell(
          borderRadius: BorderRadius.circular(TjRadius.lg),
          onTap: onTap,
          child: Padding(
            padding: const EdgeInsets.all(TjSpace.lg),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  label,
                  style: const TextStyle(
                    fontSize: 14,
                    color: TjColors.inkMuted,
                  ),
                ),
                const SizedBox(height: TjSpace.xs),
                Text(
                  value,
                  style: const TextStyle(
                    fontSize: 28,
                    fontWeight: FontWeight.w700,
                    color: TjColors.ink,
                    fontFeatures: [FontFeature.tabularFigures()],
                  ),
                ),
                if (caption != null)
                  Text(
                    caption!,
                    style: const TextStyle(
                      fontSize: 14,
                      color: TjColors.inkMuted,
                    ),
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// Tabs with 48 px targets; used for the family detail tabs (T-081).
class TjTabs extends StatelessWidget {
  const TjTabs({
    required this.tabs,
    required this.children,
    this.initialIndex = 0,
    this.onChanged,
    super.key,
  });

  final List<String> tabs;
  final List<Widget> children;
  final int initialIndex;

  /// Lets the page keep the selected tab in the URL (deep links).
  final ValueChanged<int>? onChanged;

  @override
  Widget build(BuildContext context) {
    assert(tabs.length == children.length, 'one child per tab');
    return DefaultTabController(
      length: tabs.length,
      initialIndex: initialIndex.clamp(0, tabs.length - 1),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          TabBar(
            isScrollable: true,
            tabAlignment: TabAlignment.start,
            labelStyle: const TextStyle(
              fontSize: 16,
              fontWeight: FontWeight.w600,
            ),
            unselectedLabelStyle: const TextStyle(fontSize: 16),
            onTap: onChanged,
            tabs: [
              for (final t in tabs) Tab(height: 48, text: t),
            ],
          ),
          const Divider(height: 1),
          Expanded(child: TabBarView(children: children)),
        ],
      ),
    );
  }
}
