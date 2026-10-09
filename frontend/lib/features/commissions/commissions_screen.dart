import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/core/money.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/components/tj_table.dart';
import 'package:tijori_partner/design_system/status_presenter.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/commissions/commissions_api.dart';

Widget _tiles(List<(String, String, String?)> tiles) => Wrap(
  spacing: TjSpace.lg,
  runSpacing: TjSpace.lg,
  children: [
    for (final (label, value, caption) in tiles)
      SizedBox(
        width: 220,
        child: TjStatTile(label: label, value: value, caption: caption),
      ),
  ],
);

/// Revenue › Earnings (T-123): what referrals have brought in, and where the
/// commission stands. All amounts are integer paise shown in en-IN rupees.
class EarningsScreen extends ConsumerWidget {
  const EarningsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final summary = ref.watch(commissionSummaryProvider);
    final l10n = MaterialLocalizations.of(context);
    return RefreshIndicator(
      onRefresh: () => ref.refresh(commissionSummaryProvider.future),
      child: ListView(
        padding: const EdgeInsets.all(TjSpace.pageGutterDesktop),
        children: [
          Text('Earnings', style: Theme.of(context).textTheme.headlineSmall),
          const SizedBox(height: TjSpace.md),
          summary.when(
            loading: () => const Center(child: CircularProgressIndicator()),
            error: (e, _) => e is ApiError && e.status == 403
                ? const TjDeniedState()
                : TjErrorState(
                    message: errorMessage(e),
                    onRetry: () => ref.invalidate(commissionSummaryProvider),
                  ),
            data: (s) => Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                _tiles([
                  ('Referred families', '${s.totalReferrals}', null),
                  ('Paying families', '${s.paidCustomers}', null),
                  ('Conversion', formatPercent(s.conversionRate), null),
                  (
                    'Revenue generated',
                    formatInr(s.revenueMinor),
                    'Net of tax, less refunds',
                  ),
                ]),
                const SizedBox(height: TjSpace.lg),
                _tiles([
                  ('Commission earned', formatInr(s.earnedMinor), null),
                  ('Approved', formatInr(s.approvedMinor), 'Ready for payout'),
                  ('Pending', formatInr(s.pendingMinor), 'In the hold period'),
                  ('Paid', formatInr(s.paidMinor), null),
                ]),
                const SizedBox(height: TjSpace.lg),
                TjCard(
                  title: 'Next payout',
                  actions: [
                    TextButton(
                      onPressed: () => context.go('/revenue/commissions'),
                      child: const Text('View commissions'),
                    ),
                  ],
                  child: Text(
                    s.nextPayout == null
                        ? 'Payouts to your bank account start in a later '
                              'release. Approved commission is kept for you '
                              'until then.'
                        : '${formatInr(s.nextPayout!.$2)} on '
                              '${l10n.formatMediumDate(s.nextPayout!.$1)}',
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// Revenue › Commissions (T-123): the ledger. Entries are never edited: a
/// refund shows as its own negative line.
class CommissionsScreen extends ConsumerStatefulWidget {
  const CommissionsScreen({super.key});

  @override
  ConsumerState<CommissionsScreen> createState() => _CommissionsScreenState();
}

class _CommissionsScreenState extends ConsumerState<CommissionsScreen> {
  final List<LedgerEntry> _entries = [];
  String? _cursor;
  String? _status;
  bool _loading = true;
  Object? _error;

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  Future<void> _load({bool more = false}) async {
    setState(() => _loading = true);
    try {
      final page = await ref
          .read(commissionsApiProvider)
          .ledger(status: _status, cursor: more ? _cursor : null);
      if (!mounted) return;
      setState(() {
        if (!more) _entries.clear();
        _entries.addAll(page.entries);
        _cursor = page.nextCursor;
        _error = null;
      });
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final error = _error;
    if (error is ApiError && error.status == 403) return const TjDeniedState();
    final summary = ref.watch(commissionSummaryProvider).value;
    final l10n = MaterialLocalizations.of(context);
    return ListView(
      padding: const EdgeInsets.all(TjSpace.pageGutterDesktop),
      children: [
        Text('Commissions', style: Theme.of(context).textTheme.headlineSmall),
        const SizedBox(height: TjSpace.md),
        if (summary != null) ...[
          _tiles([
            ('Approved', formatInr(summary.approvedMinor), null),
            ('Pending', formatInr(summary.pendingMinor), null),
            ('Paid', formatInr(summary.paidMinor), null),
          ]),
          const SizedBox(height: TjSpace.lg),
        ],
        Wrap(
          spacing: TjSpace.sm,
          children: [
            for (final (code, label) in [
              (null, 'All'),
              for (final c in StatusPresenter.codes(StatusKind.commission))
                (c, StatusPresenter.of(StatusKind.commission, c).label),
            ])
              ChoiceChip(
                label: Text(label),
                selected: _status == code,
                onSelected: (_) {
                  setState(() => _status = code);
                  unawaited(_load());
                },
              ),
          ],
        ),
        const SizedBox(height: TjSpace.md),
        SizedBox(
          height: 560, // the table scrolls inside the page
          child: TjTable<LedgerEntry>(
            columns: [
              TjColumn(
                label: 'Date',
                cell: (e) => Text(l10n.formatMediumDate(e.occurredAt)),
              ),
              TjColumn(
                label: 'Entry',
                flex: 2,
                cell: (e) => Text(
                  '${entryTypeLabels[e.entryType] ?? e.entryType} · '
                  '${sourceLabels[e.sourceType] ?? e.sourceType}',
                ),
              ),
              TjColumn(
                label: 'Amount',
                cell: (e) => Text(
                  formatInr(e.amountMinor),
                  style: TextStyle(
                    fontFeatures: const [FontFeature.tabularFigures()],
                    color: e.amountMinor < 0 ? TjTone.danger.foreground : null,
                  ),
                ),
              ),
              TjColumn(
                label: 'Status',
                cell: (e) =>
                    TjStatusChip(kind: StatusKind.commission, code: e.status),
              ),
              TjColumn(
                label: 'Hold until',
                hideBelowWidth: 720,
                cell: (e) => Text(
                  e.status == 'PENDING'
                      ? l10n.formatMediumDate(e.holdUntil)
                      : '—',
                ),
              ),
              TjColumn(
                label: 'Plan',
                hideBelowWidth: 900,
                cell: (e) => Text('${e.planCode} v${e.planVersion}'),
              ),
            ],
            rows: _entries,
            rowKey: (e) => e.id,
            loading: _loading,
            error: error == null ? null : errorMessage(error),
            onRetry: _load,
            hasMore: _cursor != null,
            onLoadMore: () => _load(more: true),
            rowLabel: (e) =>
                '${entryTypeLabels[e.entryType] ?? e.entryType}, '
                '${formatInr(e.amountMinor)}, '
                '${StatusPresenter.of(StatusKind.commission, e.status).label}',
            empty: const TjEmptyState(
              icon: Icons.payments_outlined,
              title: 'No commission yet',
              message:
                  'Commission appears here when a family you referred pays '
                  'for Tijori.',
            ),
          ),
        ),
      ],
    );
  }
}
