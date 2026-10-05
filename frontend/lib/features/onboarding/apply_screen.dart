import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/components/tj_fields.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/onboarding/onboarding_api.dart';

/// Partner types offered on the public form (migration 0003 seeds them).
const partnerTypes = <String, String>{
  'CHARTERED_ACCOUNTANT': 'Chartered Accountant',
  'LAWYER': 'Lawyer',
  'WEALTH_MANAGER': 'Wealth Manager',
  'INVESTMENT_ADVISOR': 'Investment Advisor',
  'INSURANCE_ADVISOR': 'Insurance Advisor',
  'FAMILY_OFFICE': 'Family Office',
  'BANK': 'Bank',
  'NBFC': 'NBFC',
  'ESTATE_AGENT': 'Estate Agent',
  'PROPERTY_CONSULTANT': 'Builder / Property Consultant',
  'PROFESSIONAL_SERVICES': 'Professional Service Provider',
  'CORPORATE_HR': 'Corporate / HR Distribution',
  'RESIDENTIAL_SOCIETY': 'Residential Society',
  'REFERRAL_PARTNER': 'Referral Partner',
  'AFFINITY_PARTNER': 'Affinity / Community Partner',
};

/// Public partner application (T-050, REQ-ONB-001).
///
/// The response is the same whether or not the email is already registered
/// (no account enumeration), so the confirmation never says more than
/// "check your email".
class ApplyScreen extends ConsumerStatefulWidget {
  const ApplyScreen({this.botToken, super.key});

  /// Cloudflare Turnstile token. The widget is injected at the edge (T-018);
  /// local development uses a placeholder the dev server accepts.
  final String? botToken;

  @override
  ConsumerState<ApplyScreen> createState() => _ApplyScreenState();
}

class _ApplyScreenState extends ConsumerState<ApplyScreen> {
  final _form = GlobalKey<FormState>();
  final _org = TextEditingController();
  final _name = TextEditingController();
  final _email = TextEditingController();
  final _phone = TextEditingController();
  final _website = TextEditingController();
  String? _type;
  bool _consent = false;
  bool _busy = false;
  bool _done = false;
  ApiError? _error;

  @override
  void dispose() {
    for (final c in [_org, _name, _email, _phone, _website]) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _submit() async {
    if (!(_form.currentState?.validate() ?? false)) return;
    if (!_consent) {
      setState(
        () => _error = const ApiError(
          status: 422,
          code: 'CONSENT_REQUIRED',
          title: 'Please accept the privacy notice to continue.',
        ),
      );
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await ref.read(onboardingApiProvider).apply({
        'organisation_name': _org.text.trim(),
        'partner_type': _type,
        'owner_name': _name.text.trim(),
        'email': _email.text.trim(),
        'phone': _phone.text.replaceAll(RegExp(r'[\s()-]'), ''),
        if (_website.text.trim().isNotEmpty) 'website': _website.text.trim(),
        'turnstile_token': widget.botToken ?? 'dev',
        'privacy_notice_accepted': true,
      });
      if (mounted) setState(() => _done = true);
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_done) {
      return AuthScaffold(
        title: 'Check your email',
        subtitle:
            'If your details are valid, we have sent the next steps to '
            '${_email.text.trim()}. The link is valid for 7 days.',
        child: TjButton(
          label: 'Back to sign in',
          variant: TjButtonVariant.secondary,
          onPressed: () => context.go('/sign-in'),
        ),
      );
    }
    return AuthScaffold(
      title: 'Become a Tijori partner',
      subtitle:
          'Tell us about your firm. We review every application before a '
          'partner can work with families.',
      child: Form(
        key: _form,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (_error != null && _error!.fieldErrors.isEmpty) ...[
              TjAlert(errorMessage(_error!)),
              const SizedBox(height: 16),
            ],
            TjTextField(
              label: 'Organisation name',
              controller: _org,
              serverError: _error?.messageFor('organisation_name'),
              validator: _required('Enter your organisation name.'),
            ),
            const SizedBox(height: 16),
            TjSelect<String>(
              label: 'Partner type',
              options: partnerTypes.keys.toList(),
              labelOf: (t) => partnerTypes[t]!,
              value: _type,
              onChanged: (v) => setState(() => _type = v),
              validator: (v) => v == null ? 'Choose a partner type.' : null,
            ),
            const SizedBox(height: 16),
            TjTextField(
              label: 'Your full name',
              controller: _name,
              autofillHints: const [AutofillHints.name],
              validator: _required('Enter your name.'),
            ),
            const SizedBox(height: 16),
            TjTextField(
              label: 'Work email',
              controller: _email,
              keyboardType: TextInputType.emailAddress,
              autofillHints: const [AutofillHints.email],
              serverError: _error?.messageFor('email'),
              validator: (v) => (v == null || !v.contains('@'))
                  ? 'Enter your work email address.'
                  : null,
            ),
            const SizedBox(height: 16),
            TjTextField(
              label: 'Mobile number',
              helper: 'With country code, for example +91 98765 43210.',
              controller: _phone,
              keyboardType: TextInputType.phone,
              autofillHints: const [AutofillHints.telephoneNumber],
              serverError: _error?.messageFor('phone'),
              validator: (v) =>
                  RegExp(r'^\+[1-9][0-9]{7,14}$').hasMatch(
                    (v ?? '').replaceAll(RegExp(r'[\s()-]'), ''),
                  )
                  ? null
                  : 'Enter the number with country code, e.g. +919876543210.',
            ),
            const SizedBox(height: 16),
            TjTextField(
              label: 'Website (optional)',
              helper: 'Starting with https://',
              controller: _website,
              keyboardType: TextInputType.url,
              serverError: _error?.messageFor('website'),
            ),
            const SizedBox(height: 16),
            CheckboxListTile(
              contentPadding: EdgeInsets.zero,
              controlAffinity: ListTileControlAffinity.leading,
              value: _consent,
              onChanged: (v) => setState(() => _consent = v ?? false),
              title: const Text(
                'I agree that Tijori may use these details to review my '
                'application, as described in the privacy notice.',
              ),
            ),
            if (_error?.messageFor('turnstile_token') != null)
              TjAlert(_error!.messageFor('turnstile_token')!),
            const SizedBox(height: 16),
            BusyButton(label: 'Apply', busy: _busy, onPressed: _submit),
            const SizedBox(height: 8),
            TjButton(
              label: 'I already have an account',
              variant: TjButtonVariant.text,
              onPressed: () => context.go('/sign-in'),
            ),
          ],
        ),
      ),
    );
  }
}

FormFieldValidator<String> _required(String message) =>
    (v) => (v == null || v.trim().isEmpty) ? message : null;
