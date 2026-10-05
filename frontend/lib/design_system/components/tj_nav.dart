import 'package:flutter/material.dart';
import 'package:tijori_partner/design_system/tokens.dart';

@immutable
class TjNavItem {
  const TjNavItem(this.label, this.path, this.icon, {this.capability});
  final String label;
  final String path;
  final IconData icon;

  /// Shown only if the user holds this capability. UX only: the server
  /// enforces access on every request (PRIN-06).
  final String? capability;
}

@immutable
class TjNavGroup {
  const TjNavGroup(this.title, this.items);

  /// `null` for top-level items without a heading.
  final String? title;
  final List<TjNavItem> items;
}

/// Responsive primary navigation (design §19.3, REQ-UX-007):
/// full sidebar >= 1280 px, icon rail with tooltips >= 768 px, drawer below.
class TjNavigation extends StatelessWidget {
  const TjNavigation({
    required this.groups,
    required this.location,
    required this.onNavigate,
    required this.child,
    this.header,
    this.brand = 'Tijori Partner',
    super.key,
  });

  final List<TjNavGroup> groups;
  final String location;
  final ValueChanged<String> onNavigate;
  final Widget child;
  final Widget? header;
  final String brand;

  bool _selected(TjNavItem item) =>
      location == item.path || location.startsWith('${item.path}/');

  @override
  Widget build(BuildContext context) {
    final width = MediaQuery.sizeOf(context).width;
    final main = Column(
      children: [
        ?header,
        Expanded(child: child),
      ],
    );
    if (width >= TjBreakpoint.desktop) {
      return Scaffold(
        body: Row(
          children: [
            _sidebar(context, close: false),
            Expanded(child: main),
          ],
        ),
      );
    }
    if (width >= TjBreakpoint.tablet) {
      return Scaffold(
        body: Row(
          children: [
            _rail(),
            Expanded(child: main),
          ],
        ),
      );
    }
    return Scaffold(
      appBar: AppBar(title: Text(brand)),
      drawer: Drawer(child: _sidebar(context, close: true)),
      body: main,
    );
  }

  Widget _sidebar(BuildContext context, {required bool close}) {
    final theme = Theme.of(context);
    return Material(
      color: TjColors.surfaceAlt,
      shape: const Border(right: BorderSide(color: TjColors.border)),
      child: SizedBox(
        width: 256,
        child: ListView(
          padding: const EdgeInsets.symmetric(
            vertical: TjSpace.lg,
            horizontal: TjSpace.md,
          ),
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(12, 4, 12, 16),
              child: Text(
                brand,
                style: theme.textTheme.titleLarge?.copyWith(
                  color: TjColors.primaryStrong,
                ),
              ),
            ),
            for (final group in groups) ...[
              if (group.title != null)
                Padding(
                  padding: const EdgeInsets.fromLTRB(12, 16, 12, 6),
                  child: Semantics(
                    header: true,
                    child: Text(
                      group.title!.toUpperCase(),
                      style: const TextStyle(
                        fontSize: 13,
                        letterSpacing: 0.6,
                        fontWeight: FontWeight.w600,
                        color: TjColors.inkMuted,
                      ),
                    ),
                  ),
                ),
              for (final item in group.items)
                Padding(
                  padding: const EdgeInsets.only(bottom: 2),
                  child: ListTile(
                    minTileHeight: TjSize.minTarget,
                    selected: _selected(item),
                    selectedTileColor: TjColors.primary.withValues(alpha: 0.08),
                    selectedColor: TjColors.primaryStrong,
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(TjRadius.md),
                    ),
                    leading: Icon(item.icon, size: 22),
                    title: Text(item.label),
                    onTap: () {
                      if (close) Navigator.of(context).pop();
                      onNavigate(item.path);
                    },
                  ),
                ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _rail() {
    final items = [for (final g in groups) ...g.items];
    final selected = items.indexWhere(_selected);
    return NavigationRail(
      backgroundColor: TjColors.surfaceAlt,
      labelType: NavigationRailLabelType.none,
      selectedIndex: selected < 0 ? null : selected,
      onDestinationSelected: (i) => onNavigate(items[i].path),
      destinations: [
        for (final item in items)
          NavigationRailDestination(
            icon: Tooltip(message: item.label, child: Icon(item.icon)),
            label: Text(item.label),
          ),
      ],
    );
  }
}
