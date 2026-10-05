import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/families/families_api.dart';

const dimensionLabels = {
  'information': 'Information',
  'document': 'Documents',
  'continuity': 'Continuity',
  'nomination_succession': 'Nominations & succession',
  'emergency': 'Emergency',
  'review_currency': 'Kept up to date',
};

/// Readiness tab (T-081, REQ-RDY-001/002/004/006). Missing items are codes
/// with Tijori's labels, never values. Selected items start an information
/// request draft.
class ReadinessTab extends ConsumerStatefulWidget {
  const ReadinessTab({required this.familyId, super.key});
  final String familyId;

  @override
  ConsumerState<ReadinessTab> createState() => _ReadinessTabState();
}

class _ReadinessTabState extends ConsumerState<ReadinessTab> {
  late Future<Readiness> _future = ref
      .read(familiesApiProvider)
      .readiness(widget.familyId);
  final Set<String> _selected = {};

  void _request() {
    final items = _selected.join(',');
    context.go('/requests?family=${widget.familyId}&items=$items');
  }

  @override
  Widget build(BuildContext context) {
    final auth = ref.watch(authControllerProvider);
    final canRequest = auth is SignedIn && auth.me.can('request.create');
    return FutureBuilder<Readiness>(
      future: _future,
      builder: (context, snapshot) {
        if (snapshot.hasError) {
          return TjErrorState(
            message: errorMessage(snapshot.error!),
            onRetry: () => setState(() {
              _future = ref
                  .read(familiesApiProvider)
                  .readiness(widget.familyId);
            }),
          );
        }
        if (!snapshot.hasData) {
          return const Center(child: CircularProgressIndicator());
        }
        final r = snapshot.data!;
        if (r.status == 'NOT_SHARED') {
          return const TjEmptyState(
            icon: Icons.visibility_off_outlined,
            title: 'Readiness not shared',
            message:
                'This family chose not to share readiness with your '
                'organisation. They can change this in the Tijori app.',
          );
        }
        if (r.status != 'AVAILABLE') {
          return const TjEmptyState(
            icon: Icons.hourglass_empty,
            title: 'Readiness not calculated yet',
            message: 'It appears once the family has started adding details.',
          );
        }
        final date = MaterialLocalizations.of(context);
        return ListView(
          padding: const EdgeInsets.only(top: TjSpace.lg),
          children: [
            Text(
              'Overall readiness ${r.overall}%  ·  updated '
              '${date.formatMediumDate(r.computedAt!)}',
              style: Theme.of(context).textTheme.titleMedium,
            ),
            const SizedBox(height: TjSpace.lg),
            Wrap(
              spacing: TjSpace.md,
              runSpacing: TjSpace.md,
              children: [
                for (final e in r.dimensions.entries)
                  SizedBox(
                    width: 200,
                    child: TjStatTile(
                      label: dimensionLabels[e.key] ?? e.key,
                      value: '${e.value}%',
                    ),
                  ),
              ],
            ),
            const SizedBox(height: TjSpace.xl),
            Row(
              children: [
                const Expanded(
                  child: Text(
                    'Missing by category',
                    style: TextStyle(fontSize: 18, fontWeight: FontWeight.w600),
                  ),
                ),
                if (canRequest)
                  TjButton(
                    label: _selected.isEmpty
                        ? 'Request missing information'
                        : 'Request ${_selected.length} selected',
                    onPressed: _selected.isEmpty ? null : _request,
                  ),
              ],
            ),
            const SizedBox(height: TjSpace.md),
            for (final c in r.categories)
              TjCard(
                title: '${c.label} · ${c.score}%',
                child: c.missing.isEmpty
                    ? const Text('Nothing missing.')
                    : Column(
                        children: [
                          for (final m in c.missing)
                            CheckboxListTile(
                              contentPadding: EdgeInsets.zero,
                              controlAffinity: ListTileControlAffinity.leading,
                              value: _selected.contains(m.code),
                              onChanged: canRequest
                                  ? (on) => setState(
                                      () => (on ?? false)
                                          ? _selected.add(m.code)
                                          : _selected.remove(m.code),
                                    )
                                  : null,
                              title: Text(m.label),
                              subtitle: Text(
                                m.kind == 'DOCUMENT' ? 'Document' : 'Detail',
                                style: const TextStyle(
                                  color: TjColors.inkMuted,
                                ),
                              ),
                            ),
                        ],
                      ),
              ),
          ],
        );
      },
    );
  }
}
