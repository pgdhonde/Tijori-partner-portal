import 'dart:async';
import 'dart:math';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/components/tj_fields.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/organisation/org_api.dart';
import 'package:tijori_partner/features/requests/requests_api.dart';
import 'package:tijori_partner/features/sharing/sharing_api.dart';

/// People who can receive shared information: active members with an active
/// device key (the family's app wraps to their keys). Always includes the
/// signed-in user; teammates appear when the team list is readable.
Future<List<(String, String)>> eligibleRecipients(WidgetRef ref) async {
  final auth = ref.read(authControllerProvider);
  final me = auth is SignedIn ? auth.me : null;
  final out = <(String, String)>[
    if (me != null) (me.id, '${me.fullName} (you)'),
  ];
  try {
    for (final m in await ref.read(orgApiProvider).team()) {
      if (m.id != me?.id && m.status == 'ACTIVE' && m.keyStatus == 'ACTIVE') {
        out.add((m.id, m.fullName));
      }
    }
  } on ApiError {
    // No team.read: only the signed-in user can be named.
  }
  return out;
}

String newIdempotencyKey(String prefix) =>
    '$prefix-${DateTime.now().microsecondsSinceEpoch}-'
    '${Random().nextInt(1 << 32)}';

/// Ask a family for access (T-101, REQ-CONS-001/002/008).
///
/// Warns before sending a broad request and never offers a duration longer
/// than the purpose allows; the server enforces both again.
Future<ConsentRequest?> showConsentComposer(
  BuildContext context, {
  required String familyId,
  required String familyName,
}) => showDialog<ConsentRequest>(
  context: context,
  builder: (_) => _ConsentComposer(familyId: familyId, familyName: familyName),
);

class _ConsentComposer extends ConsumerStatefulWidget {
  const _ConsentComposer({required this.familyId, required this.familyName});
  final String familyId;
  final String familyName;

  @override
  ConsumerState<_ConsentComposer> createState() => _ConsentComposerState();
}

class _ConsentComposerState extends ConsumerState<_ConsentComposer> {
  final _detail = TextEditingController();
  final String _key = newIdempotencyKey('cons');
  Catalog? _catalog;
  List<(String, String)> _people = const [];
  Object? _loadError;

  String _level = 'CATEGORY';
  String? _category;
  String? _attribute;
  final Set<String> _permissions = {'VIEW'};
  Purpose? _purpose;
  String _duration = '7D';
  final Set<String> _recipients = {};
  ApiError? _error;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  @override
  void dispose() {
    _detail.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final catalog = await ref.read(requestsApiProvider).catalog();
      final people = await eligibleRecipients(ref);
      if (!mounted) return;
      setState(() {
        _catalog = catalog;
        _people = people;
        _category = catalog.categories.keys.firstOrNull;
        _purpose = catalog.purposes.firstOrNull;
        if (people.isNotEmpty) _recipients.add(people.first.$1);
        _fitDuration();
      });
    } on ApiError catch (e) {
      if (mounted) setState(() => _loadError = e);
    }
  }

  /// Durations the purpose allows (REQ-GRANT-003).
  List<String> get _durations => [
    for (final d in durationLabels.keys)
      if (_purpose == null || durationDays[d]! <= _purpose!.maxDays) d,
  ];

  void _fitDuration() {
    final allowed = _durations;
    if (!allowed.contains(_duration) && allowed.isNotEmpty) {
      _duration = allowed.last;
    }
  }

  bool get _broad => broadScopes.contains(_level);

  Future<void> _send() async {
    if (_purpose == null || _recipients.isEmpty) return;
    if (_broad) {
      final what = _level == 'FAMILY'
          ? 'everything the family keeps'
          : 'a whole category';
      final ok = await showTjConfirm(
        context,
        title: 'Ask for broad access?',
        message:
            'You are asking for $what. Families are more likely to approve '
            'requests for exactly what you need.',
        confirmLabel: 'Ask anyway',
      );
      if (!ok || !mounted) return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final created = await ref
          .read(sharingApiProvider)
          .requestConsent(
            idempotencyKey: _key,
            familyId: widget.familyId,
            items: [
              ConsentItemDraft(
                Scope(
                  level: _level,
                  categoryCode: _level == 'FAMILY' ? null : _category,
                  sectionCode: _level == 'ATTRIBUTE'
                      ? _attribute?.split('.').first
                      : null,
                  attributeCode: _level == 'ATTRIBUTE' ? _attribute : null,
                ),
                _permissions,
              ),
            ],
            purposeCode: _purpose!.code,
            purposeDetail: _detail.text.trim(),
            durationType: _duration,
            recipients: _recipients.toList(),
          );
      if (mounted) Navigator.of(context).pop(created);
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final catalog = _catalog;
    return AlertDialog(
      title: Text('Ask ${widget.familyName} for access'),
      content: SizedBox(
        width: 520,
        child: catalog == null
            ? (_loadError == null
                  ? const SizedBox(
                      height: 120,
                      child: Center(child: CircularProgressIndicator()),
                    )
                  : TjAlert(errorMessage(_loadError!)))
            : SingleChildScrollView(child: _form(catalog)),
      ),
      actions: [
        TjButton(
          label: 'Cancel',
          variant: TjButtonVariant.text,
          onPressed: () => Navigator.of(context).pop(),
        ),
        TjButton(
          label: 'Send request',
          busy: _busy,
          onPressed: catalog == null || _recipients.isEmpty || _purpose == null
              ? null
              : _send,
        ),
      ],
    );
  }

  Widget _form(Catalog catalog) {
    final attributes = _category == null
        ? const <CatalogEntry>[]
        : catalog.fieldsIn(_category!);
    final error = _error;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        if (error != null) ...[
          TjAlert(
            error.code == 'RATE_LIMITED'
                ? 'You have asked this family five times today. '
                      'Try again tomorrow.'
                : error.fieldErrors.firstOrNull?.message ?? errorMessage(error),
          ),
          const SizedBox(height: TjSpace.md),
        ],
        TjSelect<String>(
          label: 'What to ask for',
          value: _level,
          options: const ['FAMILY', 'CATEGORY', 'ATTRIBUTE'],
          labelOf: (l) => switch (l) {
            'FAMILY' => 'Everything (broad)',
            'CATEGORY' => 'A whole category (broad)',
            _ => 'One detail',
          },
          onChanged: (v) => setState(() => _level = v ?? _level),
        ),
        if (_level != 'FAMILY') ...[
          const SizedBox(height: TjSpace.md),
          TjSelect<String>(
            label: 'Category',
            value: _category,
            options: catalog.categories.keys.toList(),
            labelOf: (c) => catalog.categories[c] ?? c,
            onChanged: (v) => setState(() {
              _category = v;
              _attribute = null;
            }),
          ),
        ],
        if (_level == 'ATTRIBUTE') ...[
          const SizedBox(height: TjSpace.md),
          TjSelect<String>(
            key: ValueKey(_category),
            label: 'Detail',
            value: _attribute,
            options: [for (final a in attributes) a.code],
            labelOf: (c) => attributes.firstWhere((a) => a.code == c).label,
            onChanged: (v) => setState(() => _attribute = v),
          ),
        ],
        if (_broad) ...[
          const SizedBox(height: TjSpace.sm),
          const TjAlert(
            'This is a broad request. Ask for one detail where you can.',
            tone: TjTone.warning,
          ),
        ],
        const SizedBox(height: TjSpace.md),
        Text('Access', style: Theme.of(context).textTheme.titleSmall),
        Wrap(
          spacing: TjSpace.sm,
          children: [
            for (final p in permissionLabels.entries)
              FilterChip(
                label: Text(p.value),
                selected: _permissions.contains(p.key),
                onSelected: (on) => setState(() {
                  on ? _permissions.add(p.key) : _permissions.remove(p.key);
                  if (_permissions.isEmpty) _permissions.add('VIEW');
                }),
              ),
          ],
        ),
        const SizedBox(height: TjSpace.md),
        TjSelect<Purpose>(
          label: 'Purpose',
          value: _purpose,
          options: catalog.purposes,
          labelOf: (p) => p.label,
          helper: _purpose == null
              ? null
              : 'Access for this purpose lasts at most '
                    '${_purpose!.maxDays} days.',
          onChanged: (v) => setState(() {
            _purpose = v;
            _fitDuration();
          }),
        ),
        const SizedBox(height: TjSpace.md),
        TjTextField(
          label: 'Why you need it (optional)',
          controller: _detail,
          maxLength: 500,
        ),
        const SizedBox(height: TjSpace.sm),
        TjSelect<String>(
          key: ValueKey(_purpose?.code),
          label: 'For how long',
          value: _duration,
          options: _durations,
          labelOf: (d) => durationLabels[d]!,
          onChanged: (v) => setState(() => _duration = v ?? _duration),
        ),
        const SizedBox(height: TjSpace.md),
        Text('Who receives it', style: Theme.of(context).textTheme.titleSmall),
        for (final (id, name) in _people)
          CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            value: _recipients.contains(id),
            title: Text(name),
            onChanged: (on) => setState(
              () => on! ? _recipients.add(id) : _recipients.remove(id),
            ),
          ),
        if (_people.isEmpty)
          const TjAlert(
            'Set up a device key in Settings before asking for access.',
            tone: TjTone.warning,
          ),
      ],
    );
  }
}
