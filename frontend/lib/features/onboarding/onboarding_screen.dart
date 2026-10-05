import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/core/files/picked_file.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/status_presenter.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/onboarding/agreements_view.dart';
import 'package:tijori_partner/features/onboarding/evidence_upload.dart';
import 'package:tijori_partner/features/onboarding/onboarding_api.dart';
import 'package:tijori_partner/features/onboarding/section_forms.dart';

/// Wizard steps after the profile sections.
const _extraSteps = ['evidence', 'agreements', 'submit'];
const _extraTitles = {
  'evidence': 'Proof documents',
  'agreements': 'Agreements',
  'submit': 'Review and submit',
};

/// Partner onboarding wizard (T-061, REQ-ONB-001/004/005, REQ-UX-006).
///
/// Every step saves as a draft. Field errors from the server land on the
/// field they belong to. While Tijori reviews the application everything is
/// read-only; if the reviewer asks for more information, their questions
/// appear at the top and the form opens again.
class OnboardingScreen extends ConsumerStatefulWidget {
  const OnboardingScreen({super.key});

  @override
  ConsumerState<OnboardingScreen> createState() => _OnboardingScreenState();
}

class _OnboardingScreenState extends ConsumerState<OnboardingScreen> {
  OnboardingOverview? _overview;
  Object? _loadError;
  ApiError? _saveError;
  String _step = onboardingSections.first;
  bool _busy = false;
  final _formKey = GlobalKey<SectionFormState>();

  List<String> get _steps => [...onboardingSections, ..._extraSteps];

  @override
  void initState() {
    super.initState();
    unawaited(_reload());
  }

  Future<void> _reload() async {
    try {
      final overview = await ref.read(onboardingApiProvider).overview();
      if (mounted) {
        setState(() {
          _overview = overview;
          _loadError = null;
        });
      }
    } on ApiError catch (e) {
      if (mounted) setState(() => _loadError = e);
    }
  }

  Future<void> _run(Future<void> Function() action) async {
    setState(() {
      _busy = true;
      _saveError = null;
    });
    try {
      await action();
    } on ApiError catch (e) {
      if (mounted) setState(() => _saveError = e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _saveAndContinue() => _run(() async {
    final form = _formKey.currentState;
    if (form == null) return;
    final ok = await form.save();
    if (!ok || !mounted) return;
    final index = _steps.indexOf(_step);
    setState(() => _step = _steps[index + 1]);
    if (mounted) showTjToast(context, 'Saved');
  });

  Future<void> _saveSection(Map<String, dynamic> payload) async {
    if (payload.isEmpty) return;
    final overview = await ref
        .read(onboardingApiProvider)
        .saveSection(_step, payload);
    if (mounted) setState(() => _overview = overview);
  }

  Future<void> _upload(VerificationInfo verification) => _run(() async {
    final file = await pickFile(accept: evidenceTypes);
    if (file == null) return;
    await uploadEvidence(
      api: ref.read(onboardingApiProvider),
      verificationType: verification.type,
      file: file,
    );
    await _reload();
    if (mounted) showTjToast(context, 'Uploaded. We are checking the file.');
  });

  Future<void> _submit() => _run(() async {
    final overview = await ref.read(onboardingApiProvider).submit();
    if (!mounted) return;
    setState(() => _overview = overview);
    // The organisation status changed; refresh what /me says.
    await ref.read(authControllerProvider.notifier).reloadMe();
  });

  @override
  Widget build(BuildContext context) {
    final overview = _overview;
    if (_loadError != null) {
      return TjErrorState(message: errorMessage(_loadError!), onRetry: _reload);
    }
    if (overview == null) {
      return const Center(child: CircularProgressIndicator());
    }
    return LayoutBuilder(
      builder: (context, constraints) {
        final wide = constraints.maxWidth >= TjBreakpoint.desktop;
        final steps = _StepList(
          steps: _steps,
          current: _step,
          overview: overview,
          onSelect: (s) => setState(() {
            _step = s;
            _saveError = null;
          }),
        );
        final content = _content(overview);
        return SingleChildScrollView(
          padding: EdgeInsets.all(
            wide ? TjSpace.pageGutterDesktop : TjSpace.pageGutterMobile,
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _Header(overview: overview),
              const SizedBox(height: TjSpace.xl),
              if (wide)
                Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    SizedBox(width: 280, child: steps),
                    const SizedBox(width: TjSpace.xl),
                    Expanded(child: content),
                  ],
                )
              else ...[
                steps,
                const SizedBox(height: TjSpace.xl),
                content,
              ],
            ],
          ),
        );
      },
    );
  }

  Widget _content(OnboardingOverview overview) {
    final editable = overview.editable;
    final Widget body;
    if (onboardingSections.contains(_step)) {
      body = Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SectionForm(
            key: _formKey,
            section: _step,
            values: overview.sections[_step] ?? const {},
            enabled: editable,
            error: _saveError,
            onSave: _saveSection,
          ),
          if (editable)
            Align(
              alignment: Alignment.centerRight,
              child: TjButton(
                label: 'Save and continue',
                busy: _busy,
                onPressed: _saveAndContinue,
              ),
            ),
        ],
      );
    } else if (_step == 'evidence') {
      body = _EvidenceStep(
        overview: overview,
        busy: _busy,
        onUpload: editable ? _upload : null,
      );
    } else if (_step == 'agreements') {
      body = AgreementsView(
        canAccept:
            ref.watch(authControllerProvider) is SignedIn &&
            (ref.watch(authControllerProvider) as SignedIn).me.can(
              'org.agreement.accept',
            ),
        onChanged: _reload,
      );
    } else {
      body = _SubmitStep(
        overview: overview,
        busy: _busy,
        onSubmit: overview.canSubmit ? _submit : null,
      );
    }
    final generalError = _saveError != null && _saveError!.fieldErrors.isEmpty;
    return TjCard(
      title: sectionTitles[_step] ?? _extraTitles[_step],
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (generalError) ...[
            TjAlert(errorMessage(_saveError!)),
            const SizedBox(height: TjSpace.lg),
          ],
          body,
        ],
      ),
    );
  }
}

class _Header extends StatelessWidget {
  const _Header({required this.overview});
  final OnboardingOverview overview;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final message = switch (overview.status) {
      'DRAFT' => 'Complete each step, then submit your application for review.',
      'SUBMITTED' || 'UNDER_REVIEW' =>
        'Thank you. Tijori is reviewing your application. We will email you '
            'when there is news.',
      'ADDITIONAL_INFO_REQUIRED' =>
        'The reviewer needs more information. Update the details below and '
            'submit again.',
      'APPROVED' =>
        'Your application is approved. Your account becomes active once '
            'onboarding training is complete.',
      _ => '',
    };
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Expanded(
              child: Text(
                'Partner onboarding',
                style: theme.textTheme.headlineSmall,
              ),
            ),
            TjStatusChip(kind: StatusKind.organisation, code: overview.status),
          ],
        ),
        const SizedBox(height: TjSpace.sm),
        Text(
          message,
          style: theme.textTheme.bodyLarge?.copyWith(color: TjColors.inkMuted),
        ),
        if (overview.reviewQuestions.isNotEmpty) ...[
          const SizedBox(height: TjSpace.lg),
          TjAlert(
            [
              for (final q in overview.reviewQuestions)
                q.section == null
                    ? '• ${q.question}'
                    : '• ${sectionTitles[q.section] ?? q.section}: '
                          '${q.question}',
            ].join('\n'),
            title: 'Questions from your reviewer',
            tone: TjTone.warning,
          ),
        ],
      ],
    );
  }
}

class _StepList extends StatelessWidget {
  const _StepList({
    required this.steps,
    required this.current,
    required this.overview,
    required this.onSelect,
  });

  final List<String> steps;
  final String current;
  final OnboardingOverview overview;
  final ValueChanged<String> onSelect;

  bool _done(String step) {
    final status = overview.sectionStatus[step];
    if (status != null) return status.complete;
    if (step == 'agreements') {
      return overview.agreements.every((a) => a.accepted);
    }
    if (step == 'submit') return overview.status != 'DRAFT';
    return overview.verifications.every((v) => v.status == 'VERIFIED');
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (final (i, step) in steps.indexed)
          ListTile(
            minTileHeight: 52,
            selected: step == current,
            selectedTileColor: TjColors.surfaceAlt,
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(TjRadius.md),
            ),
            leading: Icon(
              _done(step) ? Icons.check_circle : Icons.radio_button_unchecked,
              color: _done(step) ? TjColors.success : TjColors.inkMuted,
              semanticLabel: _done(step) ? 'Complete' : 'Not complete',
            ),
            title: Text(
              '${i + 1}. ${sectionTitles[step] ?? _extraTitles[step]}',
            ),
            subtitle: (overview.sectionStatus[step]?.required ?? true)
                ? null
                : const Text('Optional for your partner type'),
            onTap: () => onSelect(step),
          ),
      ],
    );
  }
}

class _EvidenceStep extends StatelessWidget {
  const _EvidenceStep({
    required this.overview,
    required this.busy,
    required this.onUpload,
  });

  final OnboardingOverview overview;
  final bool busy;
  final Future<void> Function(VerificationInfo)? onUpload;

  @override
  Widget build(BuildContext context) {
    if (overview.verifications.isEmpty) {
      return const TjEmptyState(
        icon: Icons.upload_file_outlined,
        title: 'Nothing to prove yet',
        message:
            'Enter your PAN and registrations first. We will then check them '
            'and you can upload supporting documents here.',
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Text(
          'We check your details with the issuing registries. Where we '
          'cannot, a reviewer looks at the documents you upload: PDF, PNG '
          'or JPEG, up to 10 MB each.',
          style: TextStyle(fontSize: 16, color: TjColors.inkMuted),
        ),
        const SizedBox(height: TjSpace.lg),
        for (final v in overview.verifications)
          ListTile(
            minTileHeight: 64,
            contentPadding: EdgeInsets.zero,
            title: Text(v.label),
            subtitle: Wrap(
              spacing: TjSpace.sm,
              runSpacing: TjSpace.xs,
              children: [
                TjStatusChip(kind: StatusKind.verification, code: v.status),
                for (final f in v.evidence)
                  TjStatusChip(kind: StatusKind.file, code: f.status),
              ],
            ),
            trailing: onUpload == null || v.status == 'VERIFIED'
                ? null
                : TjButton(
                    label: 'Upload proof',
                    icon: Icons.upload_outlined,
                    variant: TjButtonVariant.secondary,
                    busy: busy,
                    onPressed: () => onUpload!(v),
                  ),
          ),
      ],
    );
  }
}

class _SubmitStep extends StatelessWidget {
  const _SubmitStep({
    required this.overview,
    required this.busy,
    required this.onSubmit,
  });

  final OnboardingOverview overview;
  final bool busy;
  final VoidCallback? onSubmit;

  @override
  Widget build(BuildContext context) {
    final missing = [
      for (final s in onboardingSections)
        if ((overview.sectionStatus[s]?.required ?? false) &&
            !(overview.sectionStatus[s]?.complete ?? true))
          _missingLine(s, overview.sectionStatus[s]!),
      for (final a in overview.agreements)
        if (!a.accepted) 'Accept the ${a.title}',
    ];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (!overview.editable)
          const TjAlert(
            'Your application has been submitted.',
            tone: TjTone.success,
          )
        else if (missing.isEmpty)
          const TjAlert(
            'Everything is ready. Submitting sends your application to '
            'Tijori for review; you cannot edit it while it is reviewed.',
            tone: TjTone.info,
          )
        else
          TjAlert(
            missing.map((m) => '• $m').join('\n'),
            title: 'Still to do',
            tone: TjTone.warning,
          ),
        const SizedBox(height: TjSpace.lg),
        if (overview.editable)
          Align(
            alignment: Alignment.centerRight,
            child: TjButton(
              label: 'Submit application',
              busy: busy,
              onPressed: onSubmit,
            ),
          ),
      ],
    );
  }

  static String _missingLine(String section, SectionStatus status) {
    final fields = status.missing.map((f) => f.replaceAll('_', ' '));
    return '${sectionTitles[section]}: ${fields.join(', ')}';
  }
}
