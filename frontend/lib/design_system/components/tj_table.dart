import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/tokens.dart';

/// A table column. [sortKey] must be one of the server's whitelisted sort
/// names (design §13.1); columns without one are not sortable.
class TjColumn<T> {
  const TjColumn({
    required this.label,
    required this.cell,
    this.flex = 1,
    this.sortKey,
    this.hideBelowWidth,
  });

  final String label;
  final Widget Function(T row) cell;
  final int flex;
  final String? sortKey;

  /// Hide this column when the table is narrower than this (REQ-UX-007).
  final double? hideBelowWidth;
}

/// Current sort, as sent to the API: `-name` means descending.
@immutable
class TjSort {
  const TjSort(this.key, {this.descending = false});
  final String key;
  final bool descending;

  String get param => descending ? '-$key' : key;

  TjSort toggledFor(String column) =>
      column == key ? TjSort(key, descending: !descending) : TjSort(column);
}

/// Cursor-paged data table (T-021). It never pages by offset: the parent
/// fetches the next page with the server cursor when [onLoadMore] is called.
class TjTable<T> extends StatelessWidget {
  const TjTable({
    required this.columns,
    required this.rows,
    required this.rowKey,
    this.loading = false,
    this.error,
    this.onRetry,
    this.hasMore = false,
    this.onLoadMore,
    this.sort,
    this.onSort,
    this.onRowTap,
    this.rowLabel,
    this.empty,
    this.compact = false,
    super.key,
  });

  final List<TjColumn<T>> columns;
  final List<T> rows;
  final Object Function(T row) rowKey;
  final bool loading;
  final String? error;
  final VoidCallback? onRetry;
  final bool hasMore;
  final VoidCallback? onLoadMore;
  final TjSort? sort;
  final ValueChanged<TjSort>? onSort;
  final ValueChanged<T>? onRowTap;

  /// Screen-reader summary of a row, e.g. "Mehta Family, readiness 54".
  final String Function(T row)? rowLabel;
  final Widget? empty;
  final bool compact;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (context, constraints) {
        final visible = [
          for (final c in columns)
            if (c.hideBelowWidth == null ||
                constraints.maxWidth >= c.hideBelowWidth!)
              c,
        ];
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            _Header<T>(columns: visible, sort: sort, onSort: onSort),
            const Divider(height: 1, color: TjColors.border),
            Expanded(child: _body(visible)),
          ],
        );
      },
    );
  }

  Widget _body(List<TjColumn<T>> visible) {
    if (error != null && rows.isEmpty) {
      return TjErrorState(message: error!, onRetry: onRetry);
    }
    if (loading && rows.isEmpty) {
      return ListView(
        children: [
          for (var i = 0; i < 6; i++)
            const Padding(
              padding: EdgeInsets.symmetric(
                horizontal: TjSpace.lg,
                vertical: TjSpace.md,
              ),
              child: TjSkeleton(height: 20),
            ),
        ],
      );
    }
    if (rows.isEmpty) {
      return empty ??
          const TjEmptyState(
            title: 'Nothing here yet',
            message: 'Items will appear here when there are some.',
          );
    }
    final footer = hasMore || (error != null);
    return ListView.separated(
      itemCount: rows.length + (footer ? 1 : 0),
      separatorBuilder: (_, _) =>
          const Divider(height: 1, color: TjColors.border),
      itemBuilder: (context, index) {
        if (index == rows.length) {
          return Padding(
            padding: const EdgeInsets.all(TjSpace.lg),
            child: Center(
              child: error != null
                  ? TjAlert(
                      error!,
                      action: TjButton(
                        label: 'Retry',
                        variant: TjButtonVariant.text,
                        onPressed: onRetry,
                      ),
                    )
                  : TjButton(
                      label: 'Load more',
                      variant: TjButtonVariant.secondary,
                      busy: loading,
                      onPressed: onLoadMore,
                    ),
            ),
          );
        }
        final row = rows[index];
        return _Row<T>(
          key: ValueKey(rowKey(row)),
          row: row,
          columns: visible,
          height: compact ? TjSize.tableRowCompact : TjSize.tableRowComfortable,
          onTap: onRowTap,
          label: rowLabel?.call(row),
        );
      },
    );
  }
}

class _Header<T> extends StatelessWidget {
  const _Header({
    required this.columns,
    required this.sort,
    required this.onSort,
  });

  final List<TjColumn<T>> columns;
  final TjSort? sort;
  final ValueChanged<TjSort>? onSort;

  @override
  Widget build(BuildContext context) {
    return Container(
      color: TjColors.surfaceAlt,
      padding: const EdgeInsets.symmetric(horizontal: TjSpace.lg),
      height: TjSize.tableRowCompact,
      child: Row(
        children: [
          for (final c in columns)
            Expanded(flex: c.flex, child: _headerCell(c)),
        ],
      ),
    );
  }

  Widget _headerCell(TjColumn<T> c) {
    const style = TextStyle(
      fontSize: 14,
      fontWeight: FontWeight.w600,
      color: TjColors.inkMuted,
    );
    final key = c.sortKey;
    if (key == null || onSort == null) {
      return Align(
        alignment: Alignment.centerLeft,
        child: Text(c.label, style: style),
      );
    }
    final active = sort?.key == key;
    final descending = active && (sort?.descending ?? false);
    final direction = active
        ? (descending ? 'descending' : 'ascending')
        : 'not sorted';
    return Semantics(
      button: true,
      label: '${c.label}, $direction',
      excludeSemantics: true,
      child: InkWell(
        onTap: () => onSort!(sort?.toggledFor(key) ?? TjSort(key)),
        child: SizedBox(
          height: TjSize.tableRowCompact,
          child: Row(
            children: [
              Flexible(
                child: Text(
                  c.label,
                  style: style,
                  overflow: TextOverflow.ellipsis,
                ),
              ),
              const SizedBox(width: 4),
              Icon(
                active
                    ? (descending ? Icons.arrow_downward : Icons.arrow_upward)
                    : Icons.unfold_more,
                size: 16,
                color: active ? TjColors.primary : TjColors.inkMuted,
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _Row<T> extends StatelessWidget {
  const _Row({
    required this.row,
    required this.columns,
    required this.height,
    required this.onTap,
    required this.label,
    super.key,
  });

  final T row;
  final List<TjColumn<T>> columns;
  final double height;
  final ValueChanged<T>? onTap;
  final String? label;

  @override
  Widget build(BuildContext context) {
    final content = Container(
      constraints: BoxConstraints(minHeight: height),
      padding: const EdgeInsets.symmetric(horizontal: TjSpace.lg),
      alignment: Alignment.centerLeft,
      child: Row(
        children: [
          for (final c in columns)
            Expanded(
              flex: c.flex,
              child: DefaultTextStyle.merge(
                style: const TextStyle(fontSize: 15, color: TjColors.ink),
                child: c.cell(row),
              ),
            ),
        ],
      ),
    );
    // The summary label introduces the row; its cells stay in the semantics
    // tree, so buttons inside a row (Roles, Disable, Offboard...) remain
    // reachable with a screen reader. Excluding them hid every row action.
    if (onTap == null) {
      return label == null
          ? content
          : Semantics(container: true, label: label, child: content);
    }
    // Rows are focusable and open with Enter (REQ-UX-002 keyboard).
    return Semantics(
      button: true,
      container: true,
      label: label,
      onTap: label != null ? () => onTap!(row) : null,
      child: Material(
        color: TjColors.surface,
        child: InkWell(
          onTap: () => onTap!(row),
          child: Shortcuts(
            shortcuts: const {
              SingleActivator(LogicalKeyboardKey.enter): ActivateIntent(),
            },
            child: content,
          ),
        ),
      ),
    );
  }
}
