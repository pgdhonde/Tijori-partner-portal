import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/core/prefs/prefs.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/components/tj_fields.dart';
import 'package:tijori_partner/design_system/components/tj_table.dart';
import 'package:tijori_partner/design_system/status_presenter.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/families/families_api.dart';
import 'package:tijori_partner/features/families/invite_family_dialog.dart';

const _presetKey = 'families.presets';
const notShared = 'Not shared';

/// Families list (T-080, REQ-FAM-001/002/003/007).
///
/// Only families this user may see are returned by the server; filters
/// narrow that list. Values the family chose not to share show as
/// "Not shared", never as blank or zero.
class FamiliesScreen extends ConsumerStatefulWidget {
  const FamiliesScreen({super.key});

  @override
  ConsumerState<FamiliesScreen> createState() => _FamiliesScreenState();
}

class _FamiliesScreenState extends ConsumerState<FamiliesScreen> {
  final _search = TextEditingController();
  FamilyFilters _filters = const FamilyFilters();
  TjSort _sort = const TjSort('last_interaction_at', descending: true);
  List<FamilyRow> _rows = const [];
  String? _cursor;
  bool _loading = true;
  Object? _error;
  Timer? _debounce;

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  @override
  void dispose() {
    _search.dispose();
    _debounce?.cancel();
    super.dispose();
  }

  bool _can(String capability) {
    final auth = ref.read(authControllerProvider);
    return auth is SignedIn && auth.me.can(capability);
  }

  Future<void> _load({bool more = false}) async {
    setState(() {
      _loading = true;
      if (!more) _error = null;
    });
    try {
      final page = await ref
          .read(familiesApiProvider)
          .list(
            filters: _filters,
            sort: _sort.param,
            cursor: more ? _cursor : null,
          );
      if (!mounted) return;
      setState(() {
        _rows = more ? [..._rows, ...page.rows] : page.rows;
        _cursor = page.nextCursor;
      });
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _setFilters(FamilyFilters filters) {
    _filters = filters;
    unawaited(_load());
  }

  void _onSearch(String value) {
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 350), () {
      _setFilters(
        FamilyFilters(
          q: value,
          readinessGte: _filters.readinessGte,
          readinessLte: _filters.readinessLte,
          stage: _filters.stage,
          city: _filters.city,
        ),
      );
    });
  }

  Map<String, Map<String, dynamic>> _presets() {
    final raw = readPref(_presetKey);
    if (raw == null) return {};
    try {
      return (jsonDecode(raw) as Map<String, dynamic>).map(
        (k, v) => MapEntry(k, Map<String, dynamic>.from(v as Map)),
      );
    } on Object {
      return {};
    }
  }

  Future<void> _savePreset() async {
    final name = await showDialog<String>(
      context: context,
      builder: (_) => const _PresetNameDialog(),
    );
    if (name == null || name.trim().isEmpty) return;
    final presets = _presets()..[name.trim()] = _filters.toJson();
    writePref(_presetKey, jsonEncode(presets));
    if (mounted) setState(() {});
  }

  Future<void> _filterDialog() async {
    final result = await showDialog<FamilyFilters>(
      context: context,
      builder: (_) => _FilterDialog(initial: _filters),
    );
    if (result != null) _setFilters(result);
  }

  Future<void> _invite() async {
    final invited = await showDialog<bool>(
      context: context,
      builder: (_) => const InviteFamilyDialog(),
    );
    if ((invited ?? false) && mounted) {
      showTjToast(
        context,
        'Invitation sent. The family appears here once they accept.',
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    if (!_can('family.read')) return const TjDeniedState();
    final theme = Theme.of(context);
    final presets = _presets();
    return Padding(
      padding: const EdgeInsets.all(TjSpace.pageGutterDesktop),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text('Families', style: theme.textTheme.headlineSmall),
              ),
              if (_can('family.invite')) ...[
                TjButton(
                  label: 'Invitations',
                  variant: TjButtonVariant.text,
                  onPressed: () => showDialog<void>(
                    context: context,
                    builder: (_) => const InvitationsDialog(),
                  ),
                ),
                const SizedBox(width: TjSpace.sm),
                TjButton(
                  label: 'Invite a family',
                  icon: Icons.person_add_alt,
                  onPressed: _invite,
                ),
              ],
            ],
          ),
          const SizedBox(height: TjSpace.lg),
          Wrap(
            spacing: TjSpace.md,
            runSpacing: TjSpace.md,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              SizedBox(
                width: 320,
                child: TjTextField(
                  label: 'Search by family or contact name',
                  controller: _search,
                  onSubmitted: _onSearch,
                ),
              ),
              TjButton(
                label: _filters.isEmpty ? 'Filters' : 'Filters (on)',
                icon: Icons.filter_list,
                variant: TjButtonVariant.secondary,
                onPressed: _filterDialog,
              ),
              if (!_filters.isEmpty)
                TjButton(
                  label: 'Save as preset',
                  variant: TjButtonVariant.text,
                  onPressed: _savePreset,
                ),
              for (final name in presets.keys)
                ActionChip(
                  label: Text(name),
                  onPressed: () =>
                      _setFilters(FamilyFilters.fromJson(presets[name]!)),
                ),
            ],
          ),
          const SizedBox(height: TjSpace.lg),
          Expanded(
            child: TjTable<FamilyRow>(
              rows: _rows,
              rowKey: (r) => r.id,
              loading: _loading,
              error: _error == null ? null : errorMessage(_error!),
              onRetry: _load,
              hasMore: _cursor != null,
              onLoadMore: () => _load(more: true),
              sort: _sort,
              onSort: (sort) {
                _sort = sort;
                unawaited(_load());
              },
              onRowTap: (r) => context.go('/families/${r.id}/overview'),
              rowLabel: (r) =>
                  '${r.displayName}, readiness '
                  '${r.readiness?.toString() ?? notShared.toLowerCase()}',
              empty: TjEmptyState(
                icon: Icons.groups_outlined,
                title: _filters.isEmpty
                    ? 'No families yet'
                    : 'No families match these filters',
                message: _filters.isEmpty
                    ? 'Families appear here once they accept your invitation.'
                    : 'Clear or change the filters.',
                action: _filters.isEmpty && _can('family.invite')
                    ? TjButton(label: 'Invite a family', onPressed: _invite)
                    : null,
              ),
              columns: [
                TjColumn(
                  label: 'Family',
                  flex: 3,
                  sortKey: 'display_name',
                  cell: (r) => Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(r.displayName, overflow: TextOverflow.ellipsis),
                      _Muted(
                        r.redacted.contains('primary_contact')
                            ? notShared
                            : r.primaryContact ?? '',
                      ),
                    ],
                  ),
                ),
                TjColumn(
                  label: 'Advisor',
                  flex: 2,
                  hideBelowWidth: 900,
                  cell: (r) => Text(r.advisor?.name ?? 'Unassigned'),
                ),
                TjColumn(
                  label: 'Readiness',
                  flex: 2,
                  sortKey: 'readiness',
                  cell: (r) => r.readiness == null
                      ? const _Muted(notShared)
                      : Text('${r.readiness}%'),
                ),
                TjColumn(
                  label: 'Onboarding',
                  flex: 2,
                  hideBelowWidth: 1000,
                  cell: (r) => Text(
                    onboardingStageLabels[r.onboardingStatus] ??
                        r.onboardingStatus ??
                        '',
                  ),
                ),
                TjColumn(
                  label: 'Missing info',
                  hideBelowWidth: 1100,
                  cell: (r) => Text('${r.missingInformation}'),
                ),
                TjColumn(
                  label: 'Last activity',
                  flex: 2,
                  sortKey: 'last_interaction_at',
                  hideBelowWidth: 800,
                  cell: (r) => Text(
                    MaterialLocalizations.of(
                      context,
                    ).formatMediumDate(r.lastInteraction),
                  ),
                ),
                TjColumn(
                  label: 'Access',
                  flex: 2,
                  cell: (r) => TjStatusChip(
                    kind: StatusKind.permissionStatus,
                    code: r.permissionStatus,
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

class _Muted extends StatelessWidget {
  const _Muted(this.text);
  final String text;

  @override
  Widget build(BuildContext context) => Text(
    text,
    overflow: TextOverflow.ellipsis,
    style: const TextStyle(color: TjColors.inkMuted, fontSize: 14),
  );
}

class _FilterDialog extends StatefulWidget {
  const _FilterDialog({required this.initial});
  final FamilyFilters initial;

  @override
  State<_FilterDialog> createState() => _FilterDialogState();
}

class _FilterDialogState extends State<_FilterDialog> {
  late final _city = TextEditingController(text: widget.initial.city);
  late RangeValues _readiness = RangeValues(
    (widget.initial.readinessGte ?? 0).toDouble(),
    (widget.initial.readinessLte ?? 100).toDouble(),
  );
  late String? _stage = widget.initial.stage;

  @override
  void dispose() {
    _city.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('Filter families'),
      content: SizedBox(
        width: 420,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              'Readiness ${_readiness.start.round()}% to '
              '${_readiness.end.round()}%',
            ),
            RangeSlider(
              values: _readiness,
              max: 100,
              divisions: 20,
              labels: RangeLabels(
                '${_readiness.start.round()}',
                '${_readiness.end.round()}',
              ),
              onChanged: (v) => setState(() => _readiness = v),
            ),
            const SizedBox(height: TjSpace.md),
            TjSelect<String>(
              label: 'Onboarding stage',
              options: onboardingStageLabels.keys.toList(),
              labelOf: (k) => onboardingStageLabels[k]!,
              value: _stage,
              onChanged: (v) => setState(() => _stage = v),
            ),
            const SizedBox(height: TjSpace.md),
            TjTextField(label: 'City', controller: _city),
          ],
        ),
      ),
      actions: [
        TjButton(
          label: 'Clear',
          variant: TjButtonVariant.text,
          onPressed: () => Navigator.of(context).pop(const FamilyFilters()),
        ),
        TjButton(
          label: 'Apply',
          onPressed: () => Navigator.of(context).pop(
            FamilyFilters(
              q: widget.initial.q,
              readinessGte: _readiness.start > 0
                  ? _readiness.start.round()
                  : null,
              readinessLte: _readiness.end < 100
                  ? _readiness.end.round()
                  : null,
              stage: _stage,
              city: _city.text,
            ),
          ),
        ),
      ],
    );
  }
}

class _PresetNameDialog extends StatefulWidget {
  const _PresetNameDialog();

  @override
  State<_PresetNameDialog> createState() => _PresetNameDialogState();
}

class _PresetNameDialogState extends State<_PresetNameDialog> {
  final _name = TextEditingController();

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('Save filter preset'),
    content: SizedBox(
      width: 360,
      child: TjTextField(
        label: 'Preset name',
        controller: _name,
        maxLength: 40,
        onSubmitted: (v) => Navigator.of(context).pop(v),
      ),
    ),
    actions: [
      TjButton(
        label: 'Cancel',
        variant: TjButtonVariant.text,
        onPressed: () => Navigator.of(context).pop(),
      ),
      TjButton(
        label: 'Save',
        onPressed: () => Navigator.of(context).pop(_name.text),
      ),
    ],
  );
}
