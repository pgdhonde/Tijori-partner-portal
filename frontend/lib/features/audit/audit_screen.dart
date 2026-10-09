import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/core/step_up.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/components/tj_fields.dart';
import 'package:tijori_partner/design_system/components/tj_table.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/audit/audit_api.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';

/// Event families the filter offers (the API matches by prefix).
const auditActions = <String, String>{
  '': 'All actions',
  'auth.': 'Sign-in and security',
  'share.': 'Shared documents',
  'consent.': 'Access requests',
  'grant.': 'Access changes',
  'request.': 'Information requests',
  'family.': 'Families',
  'task.': 'Tasks',
  'user.': 'Team',
  'referral.': 'Referrals',
};
const auditResults = <String, String>{
  '': 'Any result',
  'ALLOWED': 'Allowed',
  'DENIED': 'Denied',
  'FAILED': 'Failed',
};

String _when(MaterialLocalizations l10n, DateTime at) =>
    '${l10n.formatShortDate(at)} '
    '${l10n.formatTimeOfDay(TimeOfDay.fromDateTime(at))}';

/// Compliance › Audit logs (T-130, REQ-AUD-006): the organisation's audit
/// trail with filters, and an export that needs a fresh step-up.
class AuditScreen extends ConsumerStatefulWidget {
  const AuditScreen({this.pollEvery = const Duration(seconds: 2), super.key});

  /// How often a pending export is checked.
  final Duration pollEvery;

  @override
  ConsumerState<AuditScreen> createState() => _AuditScreenState();
}

class _AuditScreenState extends ConsumerState<AuditScreen> {
  final List<AuditRow> _rows = [];
  String? _cursor;
  bool _loading = true;
  Object? _error;
  DateTime? _from;
  String? _action;
  String? _result;
  bool _exporting = false;

  AuditApi get _api => ref.read(auditApiProvider);
  AuditFilters get _filters =>
      AuditFilters(from: _from, action: _action, result: _result);

  bool _can(String capability) {
    final auth = ref.read(authControllerProvider);
    return auth is SignedIn && auth.me.can(capability);
  }

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  Future<void> _load({bool more = false}) async {
    setState(() => _loading = true);
    try {
      final page = await _api.search(_filters, cursor: more ? _cursor : null);
      if (!mounted) return;
      setState(() {
        if (!more) _rows.clear();
        _rows.addAll(page.rows);
        _cursor = page.nextCursor;
        _error = null;
      });
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _refilter(VoidCallback change) {
    setState(change);
    unawaited(_load());
  }

  Future<void> _export() async {
    setState(() => _exporting = true);
    try {
      var export = await withStepUp(
        context,
        ref,
        () => _api.requestExport(_filters),
      );
      for (
        var i = 0;
        i < 30 && export != null && export.status == 'PENDING';
        i++
      ) {
        await Future<void>.delayed(widget.pollEvery);
        if (!mounted) return;
        export = await _api.export(export.id);
      }
      if (!mounted || export == null) return;
      if (export.status == 'READY' && export.downloadUrl != null) {
        ref.read(downloadOpenerProvider)(export.downloadUrl!);
        showTjToast(
          context,
          'Export ready: ${export.rowCount} events. The link works for 15 '
          'minutes.',
        );
      } else {
        showTjToast(
          context,
          export.status == 'FAILED'
              ? 'The export is too large. Narrow the filters and try again.'
              : 'The export is still being prepared. Try again shortly.',
          tone: TjTone.warning,
        );
      }
    } on ApiError catch (e) {
      if (mounted) showTjToast(context, errorMessage(e), tone: TjTone.danger);
    } finally {
      if (mounted) setState(() => _exporting = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final error = _error;
    if (error is ApiError && error.status == 403) return const TjDeniedState();
    final l10n = MaterialLocalizations.of(context);
    return Padding(
      padding: const EdgeInsets.all(TjSpace.pageGutterDesktop),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Text(
                'Audit logs',
                style: Theme.of(context).textTheme.headlineSmall,
              ),
              const Spacer(),
              if (_can('audit.export'))
                TjButton(
                  label: 'Export',
                  icon: Icons.download,
                  variant: TjButtonVariant.secondary,
                  busy: _exporting,
                  onPressed: _export,
                ),
            ],
          ),
          const SizedBox(height: TjSpace.sm),
          const Text(
            'Every action taken in your organisation. Exports are recorded '
            'with your name.',
            style: TextStyle(color: TjColors.inkMuted),
          ),
          const SizedBox(height: TjSpace.md),
          Wrap(
            spacing: TjSpace.md,
            runSpacing: TjSpace.md,
            crossAxisAlignment: WrapCrossAlignment.end,
            children: [
              SizedBox(
                width: 220,
                child: TjSelect<String>(
                  label: 'Action',
                  value: _action ?? '',
                  options: auditActions.keys.toList(),
                  labelOf: (k) => auditActions[k]!,
                  onChanged: (v) => _refilter(
                    () => _action = (v == null || v.isEmpty) ? null : v,
                  ),
                ),
              ),
              SizedBox(
                width: 180,
                child: TjSelect<String>(
                  label: 'Result',
                  value: _result ?? '',
                  options: auditResults.keys.toList(),
                  labelOf: (k) => auditResults[k]!,
                  onChanged: (v) => _refilter(
                    () => _result = (v == null || v.isEmpty) ? null : v,
                  ),
                ),
              ),
              SizedBox(
                width: 200,
                child: TjDateField(
                  label: 'From',
                  value: _from,
                  firstDate: DateTime(2026),
                  lastDate: DateTime.now(),
                  onChanged: (d) => _refilter(() => _from = d),
                ),
              ),
            ],
          ),
          const SizedBox(height: TjSpace.md),
          Expanded(
            child: TjTable<AuditRow>(
              columns: [
                TjColumn(
                  label: 'When',
                  flex: 2,
                  cell: (r) => Text(_when(l10n, r.occurredAt)),
                ),
                TjColumn(
                  label: 'Event',
                  flex: 3,
                  cell: (r) => Text(r.eventType),
                ),
                TjColumn(
                  label: 'Who',
                  flex: 2,
                  cell: (r) => Text(
                    r.actorRoles.isEmpty
                        ? r.actorLabel
                        : '${r.actorLabel} (${r.actorRoles.join(', ')})',
                  ),
                ),
                TjColumn(
                  label: 'Family',
                  flex: 2,
                  hideBelowWidth: 720,
                  cell: (r) => Text(
                    r.familyName ?? (r.familyId == null ? '—' : 'Not shared'),
                  ),
                ),
                TjColumn(
                  label: 'Result',
                  cell: (r) => Text(
                    auditResults[r.result] ?? r.result,
                    style: TextStyle(
                      color: r.result == 'ALLOWED'
                          ? null
                          : TjTone.danger.foreground,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
                TjColumn(
                  label: 'Network',
                  hideBelowWidth: 960,
                  cell: (r) => Text(r.ipPrefix ?? '—'),
                ),
              ],
              rows: _rows,
              rowKey: (r) => r.id,
              loading: _loading,
              error: error == null ? null : errorMessage(error),
              onRetry: _load,
              hasMore: _cursor != null,
              onLoadMore: () => _load(more: true),
              rowLabel: (r) =>
                  '${r.eventType} by ${r.actorLabel}, '
                  '${auditResults[r.result] ?? r.result}',
              empty: const TjEmptyState(
                icon: Icons.history,
                title: 'No events',
                message: 'Nothing matches these filters.',
              ),
            ),
          ),
        ],
      ),
    );
  }
}
