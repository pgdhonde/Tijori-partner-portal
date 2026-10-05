import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/design_system/components/tj_fields.dart';
import 'package:tijori_partner/design_system/tokens.dart';

enum FieldKind { text, multiline, integer, csv, select, toggle }

/// One form field of an onboarding section, addressed by its API path
/// (`registered_address.city`, `professional_registrations.0.number`), so a
/// server field error lands on exactly this field (REQ-UX-006).
class FieldSpec {
  const FieldSpec(
    this.path,
    this.label, {
    this.helper,
    this.kind = FieldKind.text,
    this.options = const {},
    this.pattern,
    this.patternMessage,
    this.secret = false,
    this.uppercase = false,
    this.keyboard,
  });

  final String path;
  final String label;
  final String? helper;
  final FieldKind kind;
  final Map<String, String> options;
  final RegExp? pattern;
  final String? patternMessage;

  /// Stored encrypted and returned masked (PAN, GSTIN): never prefilled.
  final bool secret;
  final bool uppercase;
  final TextInputType? keyboard;
}

final _pan = RegExp(r'^[A-Z]{3}[ABCFGHLJPT][A-Z][0-9]{4}[A-Z]$');
final _gstin = RegExp(
  r'^[0-9]{2}[A-Z]{3}[ABCFGHLJPT][A-Z][0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$',
);
final _phone = RegExp(r'^\+[1-9][0-9]{7,14}$');
final _pincode = RegExp(r'^[1-9][0-9]{5}$');
final _email = RegExp(r'^[^@\s]+@[^@\s]+\.[^@\s]+$');

const registrationBodies = <String, String>{
  'ICAI': 'ICAI (Chartered Accountants)',
  'BAR_COUNCIL': 'Bar Council',
  'SEBI_RIA': 'SEBI Registered Investment Adviser',
  'SEBI_RA': 'SEBI Research Analyst',
  'SEBI_PMS': 'SEBI Portfolio Manager',
  'AMFI_ARN': 'AMFI (ARN)',
  'IRDAI': 'IRDAI',
};

final sectionFields = <String, List<FieldSpec>>{
  'organisation': [
    const FieldSpec('legal_name', 'Legal name'),
    const FieldSpec('display_name', 'Name shown to families'),
    FieldSpec(
      'pan',
      'PAN',
      secret: true,
      uppercase: true,
      pattern: _pan,
      patternMessage: 'Enter a valid 10-character PAN, for example ABCPE1234F.',
    ),
    FieldSpec(
      'gstin',
      'GSTIN (if registered)',
      secret: true,
      uppercase: true,
      pattern: _gstin,
      patternMessage: 'Enter a valid 15-character GSTIN.',
    ),
    const FieldSpec(
      'cin_llpin',
      'CIN or LLPIN (companies and LLPs)',
      uppercase: true,
    ),
    const FieldSpec('registration_no', 'Other registration number'),
    const FieldSpec('registered_address.line1', 'Registered address'),
    const FieldSpec('registered_address.line2', 'Address line 2'),
    const FieldSpec('registered_address.city', 'City'),
    const FieldSpec('registered_address.state', 'State'),
    FieldSpec(
      'registered_address.pincode',
      'PIN code',
      pattern: _pincode,
      patternMessage: 'Enter a valid 6-digit PIN code.',
      keyboard: TextInputType.number,
    ),
    const FieldSpec(
      'website',
      'Website',
      helper: 'Starting with https://. We store it; we never visit it.',
      keyboard: TextInputType.url,
    ),
  ],
  'contacts': [
    const FieldSpec('primary_contact.name', 'Primary contact name'),
    FieldSpec(
      'primary_contact.email',
      'Primary contact email',
      pattern: _email,
      patternMessage: 'Enter an email address.',
      keyboard: TextInputType.emailAddress,
    ),
    FieldSpec(
      'primary_contact.phone',
      'Primary contact mobile',
      helper: 'With country code, e.g. +919876543210.',
      pattern: _phone,
      patternMessage: 'Use the format +919876543210.',
      keyboard: TextInputType.phone,
    ),
    const FieldSpec('primary_contact.designation', 'Designation'),
    FieldSpec(
      'phone',
      'Office phone',
      pattern: _phone,
      patternMessage: 'Use the format +912012345678.',
      keyboard: TextInputType.phone,
    ),
    FieldSpec(
      'email',
      'Office email',
      pattern: _email,
      patternMessage: 'Enter an email address.',
      keyboard: TextInputType.emailAddress,
    ),
  ],
  'professional': [
    const FieldSpec(
      'professional_registrations.0.body',
      'Professional body',
      kind: FieldKind.select,
      options: registrationBodies,
    ),
    const FieldSpec(
      'professional_registrations.0.number',
      'Registration or membership number',
    ),
    const FieldSpec(
      'years_experience',
      'Years of experience',
      kind: FieldKind.integer,
      keyboard: TextInputType.number,
    ),
    const FieldSpec(
      'expertise',
      'Areas of expertise',
      helper: 'Separate with commas, e.g. Estate planning, Succession.',
      kind: FieldKind.csv,
    ),
    const FieldSpec(
      'languages',
      'Languages',
      helper: 'Separate with commas.',
      kind: FieldKind.csv,
    ),
  ],
  'locations': [
    const FieldSpec('office_locations.0.city', 'Main office city'),
    const FieldSpec('office_locations.0.state', 'Main office state'),
    FieldSpec(
      'office_locations.0.pincode',
      'Main office PIN code',
      pattern: _pincode,
      patternMessage: 'Enter a valid 6-digit PIN code.',
      keyboard: TextInputType.number,
    ),
    const FieldSpec(
      'cities_served',
      'Cities you serve',
      helper: 'Separate with commas.',
      kind: FieldKind.csv,
    ),
  ],
  'commercial': [
    const FieldSpec(
      'client_base_desc',
      'Describe the families you work with',
      kind: FieldKind.multiline,
    ),
    const FieldSpec(
      'expected_families',
      'Families you expect to bring in the first year',
      kind: FieldKind.select,
      options: {
        '1-10': '1 to 10',
        '11-50': '11 to 50',
        '51-200': '51 to 200',
        '201+': 'More than 200',
      },
    ),
    const FieldSpec(
      'referral_interest',
      'I am interested in referring families to Tijori',
      kind: FieldKind.toggle,
    ),
    const FieldSpec('heard_about_us', 'How did you hear about Tijori?'),
  ],
};

// ---------------------------------------------------------------- path helpers

Object? readPath(Map<String, dynamic> data, String path) {
  Object? node = data;
  for (final part in path.split('.')) {
    final index = int.tryParse(part);
    if (index != null) {
      node = node is List && index < node.length ? node[index] : null;
    } else {
      node = node is Map ? node[part] : null;
    }
    if (node == null) return null;
  }
  return node;
}

void writePath(Map<String, dynamic> data, String path, Object? value) {
  final parts = path.split('.');
  Object container = data;
  for (var i = 0; i < parts.length; i++) {
    final last = i == parts.length - 1;
    final key = parts[i];
    final nextIsIndex = !last && int.tryParse(parts[i + 1]) != null;
    final index = int.tryParse(key);
    if (index != null) {
      final list = container as List<dynamic>;
      while (list.length <= index) {
        list.add(nextIsIndex ? <dynamic>[] : <String, dynamic>{});
      }
      if (last) {
        list[index] = value;
      } else {
        container = list[index] as Object;
      }
    } else {
      final map = container as Map<String, dynamic>;
      if (last) {
        map[key] = value;
      } else {
        container =
            map.putIfAbsent(
                  key,
                  () => nextIsIndex ? <dynamic>[] : <String, dynamic>{},
                )
                as Object;
      }
    }
  }
}

/// A section's editable form. Sends only what the user filled in, so it can
/// be saved as a draft at any time.
class SectionForm extends StatefulWidget {
  const SectionForm({
    required this.section,
    required this.values,
    required this.enabled,
    required this.onSave,
    this.error,
    super.key,
  });

  final String section;
  final Map<String, dynamic> values;
  final bool enabled;
  final ApiError? error;
  final Future<void> Function(Map<String, dynamic> payload) onSave;

  @override
  State<SectionForm> createState() => SectionFormState();
}

class SectionFormState extends State<SectionForm> {
  final _form = GlobalKey<FormState>();
  late final List<FieldSpec> _specs = sectionFields[widget.section]!;
  late final Map<String, TextEditingController> _text = {
    for (final f in _specs)
      if (f.kind != FieldKind.select && f.kind != FieldKind.toggle)
        f.path: TextEditingController(text: f.secret ? '' : _initial(f)),
  };
  late final Map<String, Object?> _choice = {
    for (final f in _specs)
      if (f.kind == FieldKind.select || f.kind == FieldKind.toggle)
        f.path: readPath(widget.values, f.path),
  };

  String _initial(FieldSpec f) {
    final value = readPath(widget.values, f.path);
    if (value == null) return '';
    if (value is List) return value.join(', ');
    return '$value';
  }

  @override
  void dispose() {
    for (final c in _text.values) {
      c.dispose();
    }
    super.dispose();
  }

  /// Validates, builds the payload and saves. Returns false if invalid.
  Future<bool> save() async {
    if (!(_form.currentState?.validate() ?? false)) return false;
    final payload = <String, dynamic>{};
    for (final f in _specs) {
      final value = switch (f.kind) {
        FieldKind.select || FieldKind.toggle => _choice[f.path],
        FieldKind.integer => int.tryParse(_text[f.path]!.text.trim()),
        FieldKind.csv => _csv(_text[f.path]!.text),
        _ => _clean(f, _text[f.path]!.text),
      };
      if (value == null || (value is List && value.isEmpty)) continue;
      writePath(payload, f.path, value);
    }
    await widget.onSave(payload);
    return true;
  }

  static List<String>? _csv(String raw) {
    final items = [
      for (final part in raw.split(','))
        if (part.trim().isNotEmpty) part.trim(),
    ];
    return items.isEmpty ? null : items;
  }

  static String? _clean(FieldSpec f, String raw) {
    var value = raw.trim();
    if (f.uppercase) value = value.toUpperCase().replaceAll(' ', '');
    if (f.keyboard == TextInputType.phone) {
      value = value.replaceAll(RegExp(r'[\s()-]'), '');
    }
    return value.isEmpty ? null : value;
  }

  String? _validate(FieldSpec f, String? raw) {
    final value = _clean(f, raw ?? '');
    if (value == null || f.pattern == null) return null;
    return f.pattern!.hasMatch(value) ? null : f.patternMessage;
  }

  @override
  Widget build(BuildContext context) {
    return Form(
      key: _form,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (final f in _specs) ...[
            _field(f),
            const SizedBox(height: TjSpace.lg),
          ],
        ],
      ),
    );
  }

  Widget _field(FieldSpec f) {
    final serverError = widget.error?.messageFor(f.path);
    switch (f.kind) {
      case FieldKind.select:
        return TjSelect<String>(
          label: f.label,
          options: f.options.keys.toList(),
          labelOf: (k) => f.options[k]!,
          value: _choice[f.path] as String?,
          helper: serverError ?? f.helper,
          onChanged: widget.enabled
              ? (v) => setState(() => _choice[f.path] = v)
              : (_) {},
        );
      case FieldKind.toggle:
        return SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: Text(f.label),
          value: _choice[f.path] == true,
          onChanged: widget.enabled
              ? (v) => setState(() => _choice[f.path] = v)
              : null,
        );
      case FieldKind.text:
      case FieldKind.multiline:
      case FieldKind.integer:
      case FieldKind.csv:
        final masked = f.secret ? readPath(widget.values, f.path) : null;
        return TjTextField(
          label: f.label,
          controller: _text[f.path],
          enabled: widget.enabled,
          keyboardType: f.kind == FieldKind.multiline
              ? TextInputType.multiline
              : f.keyboard,
          inputFormatters: f.kind == FieldKind.integer
              ? [FilteringTextInputFormatter.digitsOnly]
              : null,
          maxLength: f.kind == FieldKind.multiline ? 2000 : null,
          helper: masked != null
              ? 'Saved as $masked. Enter it again only to change it.'
              : f.helper,
          serverError: serverError,
          validator: (v) => _validate(f, v),
        );
    }
  }
}
