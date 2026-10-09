import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/core/money.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/components/tj_fields.dart';
import 'package:tijori_partner/design_system/components/tj_table.dart';
import 'package:tijori_partner/design_system/status_presenter.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/referrals/referrals_api.dart';
import 'package:tijori_partner/features/sharing/share_viewer.dart';

/// Growth › Referrals (T-123): the funnel, the organisation's links with
/// copy and QR download, and the referrals they brought in. Family names
/// appear only while the family's link is active (REQ-FAM-004).
class ReferralsScreen extends ConsumerStatefulWidget {
  const ReferralsScreen({super.key});

  @override
  ConsumerState<ReferralsScreen> createState() => _ReferralsScreenState();
}

class _ReferralsScreenState extends ConsumerState<ReferralsScreen> {
  Funnel? _funnel;
  final List<Referral> _referrals = [];
  String? _cursor;
  bool _loading = true;
  Object? _error;

  ReferralsApi get _api => ref.read(referralsApiProvider);

  bool get _canManage {
    final auth = ref.read(authControllerProvider);
    return auth is SignedIn && auth.me.can('referral.manage');
  }

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  Future<void> _load({bool more = false}) async {
    setState(() => _loading = true);
    try {
      final page = await _api.referrals(cursor: more ? _cursor : null);
      if (!mounted) return;
      setState(() {
        if (!more) _referrals.clear();
        _funnel = page.funnel;
        _referrals.addAll(page.referrals);
        _cursor = page.nextCursor;
        _error = null;
      });
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _newLink() async {
    final made = await showDialog<ReferralLink>(
      context: context,
      builder: (_) => const _NewLinkDialog(),
    );
    if (made != null && mounted) {
      ref.invalidate(referralLinksProvider);
      showTjToast(context, 'Link created.');
    }
  }

  Future<void> _download(ReferralLink link, String format) async {
    try {
      final bytes = await _api.qr(link.id, format);
      ref.read(fileSaverProvider)(
        'tijori-referral-${link.code}.$format',
        bytes,
        format == 'svg' ? 'image/svg+xml' : 'image/png',
      );
    } on ApiError catch (e) {
      if (mounted) showTjToast(context, errorMessage(e), tone: TjTone.danger);
    }
  }

  Future<void> _copy(ReferralLink link) async {
    await Clipboard.setData(ClipboardData(text: link.url));
    if (mounted) showTjToast(context, 'Link copied.');
  }

  @override
  Widget build(BuildContext context) {
    final error = _error;
    if (error is ApiError && error.status == 403) return const TjDeniedState();
    final links = ref.watch(referralLinksProvider);
    return ListView(
      padding: const EdgeInsets.all(TjSpace.pageGutterDesktop),
      children: [
        Text('Referrals', style: Theme.of(context).textTheme.headlineSmall),
        const SizedBox(height: TjSpace.md),
        if (error != null)
          TjErrorState(message: errorMessage(error), onRetry: _load)
        else if (_funnel != null)
          FunnelCard(funnel: _funnel!),
        const SizedBox(height: TjSpace.lg),
        TjCard(
          title: 'Your referral links',
          actions: [
            if (_canManage)
              TjButton(
                label: 'New link',
                icon: Icons.add_link,
                variant: TjButtonVariant.secondary,
                onPressed: _newLink,
              ),
          ],
          child: links.when(
            loading: () => const TjSkeleton(height: 48),
            error: (e, _) => TjErrorState(
              message: errorMessage(e),
              onRetry: () => ref.invalidate(referralLinksProvider),
            ),
            data: (l) => Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(
                  '${l.links.length} of ${l.limit} links used on your plan.',
                  style: const TextStyle(color: TjColors.inkMuted),
                ),
                for (final link in l.links)
                  _LinkRow(
                    link: link,
                    onCopy: () => _copy(link),
                    onDownload: (format) => _download(link, format),
                  ),
              ],
            ),
          ),
        ),
        const SizedBox(height: TjSpace.lg),
        TjCard(
          title: 'Referred families',
          child: SizedBox(
            height: 420, // the table scrolls inside the page
            child: TjTable<Referral>(
              columns: [
                TjColumn(
                  label: 'Signed up',
                  cell: (r) => Text(
                    MaterialLocalizations.of(
                      context,
                    ).formatMediumDate(r.attributedAt),
                  ),
                ),
                TjColumn(
                  label: 'Family',
                  flex: 2,
                  cell: (r) => Text(r.familyName ?? 'Not shared'),
                ),
                TjColumn(
                  label: 'Stage',
                  cell: (r) => Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Flexible(
                        child: TjStatusChip(
                          kind: StatusKind.referralStage,
                          code: r.stage,
                        ),
                      ),
                      if (r.flagged)
                        const Padding(
                          padding: EdgeInsets.only(left: TjSpace.xs),
                          child: Tooltip(
                            message: 'Under review by Tijori',
                            child: Icon(Icons.flag_outlined, size: 18),
                          ),
                        ),
                    ],
                  ),
                ),
                TjColumn(
                  label: 'Link',
                  cell: (r) => Text(r.code),
                  hideBelowWidth: 640,
                ),
                TjColumn(
                  label: 'Plan',
                  cell: (r) => Text(r.planCode ?? '—'),
                  hideBelowWidth: 720,
                ),
              ],
              rows: _referrals,
              rowKey: (r) => r.id,
              loading: _loading,
              hasMore: _cursor != null,
              onLoadMore: () => _load(more: true),
              rowLabel: (r) =>
                  '${r.familyName ?? 'Family not shared'}, ${_stage(r.stage)}',
              empty: const TjEmptyState(
                icon: Icons.share_outlined,
                title: 'No referrals yet',
                message:
                    'Share your link. Families who sign up through it appear '
                    'here.',
              ),
            ),
          ),
        ),
      ],
    );
  }
}

String _stage(String code) =>
    StatusPresenter.of(StatusKind.referralStage, code).label;

class _LinkRow extends StatelessWidget {
  const _LinkRow({
    required this.link,
    required this.onCopy,
    required this.onDownload,
  });

  final ReferralLink link;
  final VoidCallback onCopy;
  final ValueChanged<String> onDownload;

  @override
  Widget build(BuildContext context) => ListTile(
    contentPadding: EdgeInsets.zero,
    title: Text(link.label ?? link.kindLabel),
    subtitle: SelectableText('${link.kindLabel} · ${link.url}'),
    trailing: Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        IconButton(
          tooltip: 'Copy link',
          icon: const Icon(Icons.copy),
          onPressed: onCopy,
        ),
        PopupMenuButton<String>(
          tooltip: 'Download QR code',
          icon: const Icon(Icons.qr_code_2),
          onSelected: onDownload,
          itemBuilder: (_) => const [
            PopupMenuItem(value: 'svg', child: Text('QR code (SVG)')),
            PopupMenuItem(value: 'png', child: Text('QR code (PNG)')),
          ],
        ),
      ],
    ),
  );
}

/// The funnel as bars sized against clicks, with the numbers in text so it
/// never depends on the bars alone (REQ-UX-005).
class FunnelCard extends StatelessWidget {
  const FunnelCard({required this.funnel, super.key});
  final Funnel funnel;

  @override
  Widget build(BuildContext context) {
    final steps = [
      ('Clicks', funnel.clicks),
      ('Sign-ups', funnel.signups),
      ('Activated', funnel.activations),
      ('Paid', funnel.paid),
    ];
    final top = steps.first.$2 > 0 ? steps.first.$2 : 1;
    return TjCard(
      title: 'Funnel',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (final (label, value) in steps)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: TjSpace.xs),
              child: Semantics(
                label: '$label: $value',
                excludeSemantics: true,
                child: Row(
                  children: [
                    SizedBox(width: 96, child: Text(label)),
                    Expanded(
                      child: LayoutBuilder(
                        builder: (context, box) => Align(
                          alignment: Alignment.centerLeft,
                          child: Container(
                            height: 20,
                            width: box.maxWidth * (value / top).clamp(0, 1),
                            decoration: BoxDecoration(
                              color: TjColors.primary,
                              borderRadius: BorderRadius.circular(4),
                            ),
                          ),
                        ),
                      ),
                    ),
                    SizedBox(
                      width: 64,
                      child: Text(
                        '$value',
                        textAlign: TextAlign.end,
                        style: const TextStyle(
                          fontFeatures: [FontFeature.tabularFigures()],
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          const SizedBox(height: TjSpace.sm),
          Text(
            'Conversion from click to paid: '
            '${formatPercent(funnel.conversionRate)}',
            style: const TextStyle(color: TjColors.inkMuted),
          ),
        ],
      ),
    );
  }
}

class _NewLinkDialog extends ConsumerStatefulWidget {
  const _NewLinkDialog();

  @override
  ConsumerState<_NewLinkDialog> createState() => _NewLinkDialogState();
}

class _NewLinkDialogState extends ConsumerState<_NewLinkDialog> {
  final _label = TextEditingController();
  final _campaign = TextEditingController();
  String _kind = 'USER';
  ApiError? _error;
  bool _busy = false;

  @override
  void dispose() {
    _label.dispose();
    _campaign.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (_label.text.trim().isEmpty) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final link = await ref
          .read(referralsApiProvider)
          .createLink(
            kind: _kind,
            label: _label.text.trim(),
            campaignCode: _kind == 'CAMPAIGN'
                ? _campaign.text.trim().toUpperCase()
                : null,
          );
      if (mounted) Navigator.of(context).pop(link);
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('New referral link'),
    content: SizedBox(
      width: 420,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (_error != null) ...[
            TjAlert(
              _error!.code == 'TIER_LIMIT_REACHED'
                  ? 'Your plan has no more referral links. Ask Tijori about '
                        'a higher tier.'
                  : _error!.fieldErrors.firstOrNull?.message ??
                        errorMessage(_error!),
            ),
            const SizedBox(height: TjSpace.md),
          ],
          SegmentedButton<String>(
            segments: const [
              ButtonSegment(value: 'USER', label: Text('Personal')),
              ButtonSegment(value: 'CAMPAIGN', label: Text('Campaign')),
            ],
            selected: {_kind},
            onSelectionChanged: (s) => setState(() => _kind = s.first),
          ),
          const SizedBox(height: TjSpace.md),
          TjTextField(label: 'Name', controller: _label, maxLength: 80),
          if (_kind == 'CAMPAIGN')
            TjTextField(
              label: 'Campaign code',
              helper: 'Capital letters, digits, - and _ (for example DIWALI).',
              controller: _campaign,
              maxLength: 40,
            ),
        ],
      ),
    ),
    actions: [
      TjButton(
        label: 'Cancel',
        variant: TjButtonVariant.text,
        onPressed: () => Navigator.of(context).pop(),
      ),
      TjButton(label: 'Create link', busy: _busy, onPressed: _save),
    ],
  );
}
