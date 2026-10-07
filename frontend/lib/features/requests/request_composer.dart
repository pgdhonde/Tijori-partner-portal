import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/components/tj_fields.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/requests/requests_api.dart';
import 'package:tijori_partner/features/sharing/consent_composer.dart'
    show eligibleRecipients, newIdempotencyKey;
import 'package:tijori_partner/features/sharing/sharing_api.dart'
    show durationDays, durationLabels;

/// Compose an information or document request (T-100, REQ-IREQ-001).
///
/// Only codes from Tijori's schema can be picked, so a family is never asked
/// for something its vault cannot hold. The request is saved as a draft;
/// sending it also asks the family for the access needed to answer.
Future<RequestDetail?> showRequestComposer(
  BuildContext context, {
  required String familyId,
  required String familyName,
}) => showDialog<RequestDetail>(
  context: context,
  builder: (_) => _RequestComposer(familyId: familyId, familyName: familyName),
);

class _RequestComposer extends ConsumerStatefulWidget {
  const _RequestComposer({required this.familyId, required this.familyName});
  final String familyId;
  final String familyName;

  @override
  ConsumerState<_RequestComposer> createState() => _RequestComposerState();
}

class _RequestComposerState extends ConsumerState<_RequestComposer> {
  final _message = TextEditingController();
  final _detail = TextEditingController();
  final String _key = newIdempotencyKey('req');
  Catalog? _catalog;
  List<(String, String)> _people = const [];
  Object? _loadError;

  String? _category;
  final Set<String> _fields = {};
  final Set<String> _documents = {};
  Purpose? _purpose;
  String _priority = 'NORMAL';
  DateTime _due = DateTime.now().add(const Duration(days: 14));
  String _duration = '30D';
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
    _message.dispose();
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

  bool get _ready =>
      _catalog != null &&
      _category != null &&
      _purpose != null &&
      _recipients.isNotEmpty &&
      (_fields.isNotEmpty || _documents.isNotEmpty);

  Future<void> _save() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final created = await ref
          .read(requestsApiProvider)
          .create(
            idempotencyKey: _key,
            familyId: widget.familyId,
            categoryCode: _category!,
            items: [
              for (final f in _fields) FieldItemDraft(f),
              for (final d in _documents) DocumentItemDraft(d),
            ],
            purposeCode: _purpose!.code,
            purposeDetail: _detail.text.trim(),
            dueAt: _due,
            priority: _priority,
            message: _message.text.trim(),
            recipients: _recipients.toList(),
            durationType: _duration,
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
      title: Text('New request for ${widget.familyName}'),
      content: SizedBox(
        width: 560,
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
          label: 'Save draft',
          busy: _busy,
          onPressed: _ready ? _save : null,
        ),
      ],
    );
  }

  Widget _form(Catalog catalog) {
    final category = _category;
    final fields = category == null
        ? <CatalogEntry>[]
        : catalog.fieldsIn(category);
    final docs = category == null
        ? <CatalogEntry>[]
        : catalog.documentsIn(category);
    final error = _error;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        if (error != null) ...[
          TjAlert(
            error.code == 'OPEN_REQUEST_LIMIT_REACHED'
                ? 'This family already has 25 open requests from your '
                      'organisation. Close some first.'
                : error.fieldErrors.firstOrNull?.message ?? errorMessage(error),
          ),
          const SizedBox(height: TjSpace.md),
        ],
        TjSelect<String>(
          label: 'Category',
          value: category,
          options: catalog.categories.keys.toList(),
          labelOf: (c) => catalog.categories[c] ?? c,
          onChanged: (v) => setState(() {
            _category = v;
            _fields.clear();
            _documents.clear();
          }),
        ),
        const SizedBox(height: TjSpace.md),
        if (fields.isNotEmpty) ...[
          Text('Details', style: Theme.of(context).textTheme.titleSmall),
          Wrap(
            spacing: TjSpace.sm,
            children: [
              for (final f in fields)
                FilterChip(
                  label: Text(f.label),
                  selected: _fields.contains(f.code),
                  onSelected: (on) => setState(
                    () => on ? _fields.add(f.code) : _fields.remove(f.code),
                  ),
                ),
            ],
          ),
          const SizedBox(height: TjSpace.md),
        ],
        if (docs.isNotEmpty) ...[
          Text('Documents', style: Theme.of(context).textTheme.titleSmall),
          Wrap(
            spacing: TjSpace.sm,
            children: [
              for (final d in docs)
                FilterChip(
                  label: Text(d.label),
                  selected: _documents.contains(d.code),
                  onSelected: (on) => setState(
                    () =>
                        on ? _documents.add(d.code) : _documents.remove(d.code),
                  ),
                ),
            ],
          ),
          const SizedBox(height: TjSpace.md),
        ],
        TjSelect<Purpose>(
          label: 'Purpose',
          value: _purpose,
          options: catalog.purposes,
          labelOf: (p) => p.label,
          onChanged: (v) => setState(() {
            _purpose = v;
            _fitDuration();
          }),
        ),
        const SizedBox(height: TjSpace.md),
        TjTextField(
          label: 'Purpose detail (optional)',
          controller: _detail,
          maxLength: 500,
        ),
        TjTextField(
          label: 'Message to the family (optional)',
          controller: _message,
          maxLength: 4000,
        ),
        const SizedBox(height: TjSpace.sm),
        Row(
          children: [
            Expanded(
              child: TjDateField(
                label: 'Due',
                value: _due,
                firstDate: DateTime.now().add(const Duration(days: 1)),
                lastDate: DateTime.now().add(const Duration(days: 365)),
                onChanged: (d) => setState(() => _due = d),
              ),
            ),
            const SizedBox(width: TjSpace.md),
            Expanded(
              child: TjSelect<String>(
                label: 'Priority',
                value: _priority,
                options: const ['LOW', 'NORMAL', 'HIGH', 'URGENT'],
                labelOf: (p) => p[0] + p.substring(1).toLowerCase(),
                onChanged: (v) => setState(() => _priority = v ?? _priority),
              ),
            ),
          ],
        ),
        const SizedBox(height: TjSpace.md),
        TjSelect<String>(
          key: ValueKey(_purpose?.code),
          label: 'Access to answer it lasts',
          value: _duration,
          options: _durations,
          labelOf: (d) => durationLabels[d]!,
          onChanged: (v) => setState(() => _duration = v ?? _duration),
        ),
        const SizedBox(height: TjSpace.md),
        Text(
          'Who receives answers',
          style: Theme.of(context).textTheme.titleSmall,
        ),
        for (final (id, name) in _people)
          CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            value: _recipients.contains(id),
            title: Text(name),
            onChanged: (on) => setState(
              () => on! ? _recipients.add(id) : _recipients.remove(id),
            ),
          ),
      ],
    );
  }
}
