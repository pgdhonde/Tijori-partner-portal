import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:tijori_partner/design_system/tokens.dart';

/// Text input with a persistent label, helper text and server-error support.
///
/// [serverError] shows a field error returned by the API (REQ-UX-006); it is
/// cleared as soon as the user edits the field.
class TjTextField extends StatefulWidget {
  const TjTextField({
    required this.label,
    this.controller,
    this.helper,
    this.serverError,
    this.validator,
    this.obscure = false,
    this.keyboardType,
    this.autofillHints,
    this.inputFormatters,
    this.textInputAction,
    this.onSubmitted,
    this.maxLength,
    this.enabled = true,
    super.key,
  });

  final String label;
  final TextEditingController? controller;
  final String? helper;
  final String? serverError;
  final FormFieldValidator<String>? validator;
  final bool obscure;
  final TextInputType? keyboardType;
  final Iterable<String>? autofillHints;
  final List<TextInputFormatter>? inputFormatters;
  final TextInputAction? textInputAction;
  final ValueChanged<String>? onSubmitted;
  final int? maxLength;
  final bool enabled;

  @override
  State<TjTextField> createState() => _TjTextFieldState();
}

class _TjTextFieldState extends State<TjTextField> {
  late bool _hidden = widget.obscure;
  bool _edited = false;

  @override
  void didUpdateWidget(TjTextField old) {
    super.didUpdateWidget(old);
    if (old.serverError != widget.serverError) _edited = false;
  }

  @override
  Widget build(BuildContext context) {
    return TextFormField(
      controller: widget.controller,
      enabled: widget.enabled,
      obscureText: _hidden,
      keyboardType: widget.keyboardType,
      autofillHints: widget.autofillHints,
      inputFormatters: [
        if (widget.maxLength != null)
          LengthLimitingTextInputFormatter(widget.maxLength),
        ...?widget.inputFormatters,
      ],
      textInputAction: widget.textInputAction,
      onFieldSubmitted: widget.onSubmitted,
      onChanged: (_) {
        if (!_edited && widget.serverError != null) {
          setState(() => _edited = true);
        }
      },
      validator: widget.validator,
      style: const TextStyle(fontSize: 16, color: TjColors.ink),
      decoration: InputDecoration(
        labelText: widget.label,
        helperText: widget.helper,
        helperMaxLines: 3,
        errorText: _edited ? null : widget.serverError,
        errorMaxLines: 3,
        border: const OutlineInputBorder(),
        suffixIcon: widget.obscure
            ? IconButton(
                tooltip: _hidden
                    ? 'Show ${widget.label}'
                    : 'Hide ${widget.label}',
                icon: Icon(_hidden ? Icons.visibility : Icons.visibility_off),
                onPressed: () => setState(() => _hidden = !_hidden),
              )
            : null,
      ),
    );
  }
}

/// A single-choice select over a fixed list of options.
class TjSelect<T> extends StatelessWidget {
  const TjSelect({
    required this.label,
    required this.options,
    required this.labelOf,
    required this.onChanged,
    this.value,
    this.helper,
    this.validator,
    super.key,
  });

  final String label;
  final List<T> options;
  final String Function(T) labelOf;
  final ValueChanged<T?> onChanged;
  final T? value;
  final String? helper;
  final FormFieldValidator<T>? validator;

  @override
  Widget build(BuildContext context) {
    return DropdownButtonFormField<T>(
      initialValue: value,
      isExpanded: true,
      validator: validator,
      decoration: InputDecoration(
        labelText: label,
        helperText: helper,
        border: const OutlineInputBorder(),
      ),
      items: [
        for (final option in options)
          DropdownMenuItem<T>(value: option, child: Text(labelOf(option))),
      ],
      onChanged: onChanged,
    );
  }
}

/// Date input: a read-only field that opens the date picker.
class TjDateField extends StatelessWidget {
  const TjDateField({
    required this.label,
    required this.onChanged,
    this.value,
    this.firstDate,
    this.lastDate,
    this.helper,
    super.key,
  });

  final String label;
  final DateTime? value;
  final ValueChanged<DateTime> onChanged;
  final DateTime? firstDate;
  final DateTime? lastDate;
  final String? helper;

  @override
  Widget build(BuildContext context) {
    final l10n = MaterialLocalizations.of(context);
    final text = value == null ? '' : l10n.formatMediumDate(value!);
    return Semantics(
      button: true,
      label: '$label${text.isEmpty ? '' : ', $text'}',
      child: InkWell(
        borderRadius: BorderRadius.circular(TjRadius.sm),
        onTap: () async {
          final now = DateTime.now();
          final picked = await showDatePicker(
            context: context,
            initialDate: value ?? now,
            firstDate: firstDate ?? DateTime(now.year - 5),
            lastDate: lastDate ?? DateTime(now.year + 5),
          );
          if (picked != null) onChanged(picked);
        },
        child: InputDecorator(
          decoration: InputDecoration(
            labelText: label,
            helperText: helper,
            border: const OutlineInputBorder(),
            suffixIcon: const Icon(Icons.calendar_today_outlined),
          ),
          isEmpty: text.isEmpty,
          child: Text(text, style: const TextStyle(fontSize: 16)),
        ),
      ),
    );
  }
}
