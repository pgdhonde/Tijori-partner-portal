import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/core/step_up.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/onboarding/onboarding_api.dart';

/// Agreements and their acceptance (T-054, REQ-ONB-006/007). Used in the
/// onboarding wizard and at Compliance › Agreements.
///
/// Accepting echoes the SHA-256 of the exact text shown, so the record says
/// which words were accepted. It needs a fresh step-up.
class AgreementsView extends ConsumerStatefulWidget {
  const AgreementsView({required this.canAccept, this.onChanged, super.key});

  final bool canAccept;
  final VoidCallback? onChanged;

  @override
  ConsumerState<AgreementsView> createState() => _AgreementsViewState();
}

class _AgreementsViewState extends ConsumerState<AgreementsView> {
  late Future<List<AgreementDocument>> _future = _load();

  Future<List<AgreementDocument>> _load() =>
      ref.read(onboardingApiProvider).agreements();

  Future<void> _open(AgreementDocument agreement) async {
    final accepted = await showDialog<bool>(
      context: context,
      builder: (_) => _AgreementDialog(
        agreement: agreement,
        canAccept: widget.canAccept && !agreement.accepted,
      ),
    );
    if (accepted ?? false) {
      setState(() {
        _future = _load();
      });
      widget.onChanged?.call();
    }
  }

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<List<AgreementDocument>>(
      future: _future,
      builder: (context, snapshot) {
        if (snapshot.hasError) {
          return TjErrorState(
            message: errorMessage(snapshot.error!),
            onRetry: () => setState(() {
              _future = _load();
            }),
          );
        }
        if (!snapshot.hasData) return const LinearProgressIndicator();
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            for (final a in snapshot.data!)
              Card(
                elevation: 0,
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(TjRadius.md),
                  side: const BorderSide(color: TjColors.border),
                ),
                child: ListTile(
                  minTileHeight: 64,
                  leading: Icon(
                    a.accepted ? Icons.task_alt : Icons.description_outlined,
                    color: a.accepted ? TjColors.success : TjColors.inkMuted,
                  ),
                  title: Text('${a.title} (version ${a.version})'),
                  subtitle: Text(
                    a.accepted ? 'Accepted' : 'Not yet accepted',
                  ),
                  trailing: TjButton(
                    label: a.accepted ? 'View' : 'Read and accept',
                    variant: a.accepted
                        ? TjButtonVariant.text
                        : TjButtonVariant.secondary,
                    onPressed: () => _open(a),
                  ),
                ),
              ),
          ],
        );
      },
    );
  }
}

class _AgreementDialog extends ConsumerStatefulWidget {
  const _AgreementDialog({required this.agreement, required this.canAccept});

  final AgreementDocument agreement;
  final bool canAccept;

  @override
  ConsumerState<_AgreementDialog> createState() => _AgreementDialogState();
}

class _AgreementDialogState extends ConsumerState<_AgreementDialog> {
  bool _read = false;
  bool _busy = false;
  ApiError? _error;

  Future<void> _accept() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final done = await withStepUp(
        context,
        ref,
        () async {
          await ref.read(onboardingApiProvider).accept(widget.agreement);
          return true;
        },
      );
      if ((done ?? false) && mounted) Navigator.of(context).pop(true);
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final a = widget.agreement;
    return AlertDialog(
      title: Text(a.title),
      content: SizedBox(
        width: 640,
        height: 480,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (_error != null) ...[
              TjAlert(
                _error!.code == 'VALIDATION_FAILED'
                    ? 'This agreement changed while you were reading. Close '
                          'and open it again.'
                    : errorMessage(_error!),
              ),
              const SizedBox(height: 8),
            ],
            Expanded(
              child: DecoratedBox(
                decoration: BoxDecoration(
                  border: Border.all(color: TjColors.border),
                  borderRadius: BorderRadius.circular(TjRadius.sm),
                ),
                child: SingleChildScrollView(
                  padding: const EdgeInsets.all(TjSpace.lg),
                  child: SelectableText(
                    a.document,
                    style: const TextStyle(fontSize: 16, height: 1.5),
                  ),
                ),
              ),
            ),
            const SizedBox(height: 8),
            Text(
              'Document fingerprint (SHA-256): ${a.sha256.substring(0, 16)}…',
              style: const TextStyle(fontSize: 14, color: TjColors.inkMuted),
            ),
            if (widget.canAccept)
              CheckboxListTile(
                contentPadding: EdgeInsets.zero,
                controlAffinity: ListTileControlAffinity.leading,
                value: _read,
                onChanged: (v) => setState(() => _read = v ?? false),
                title: const Text(
                  'I have read this agreement and accept it on behalf of my '
                  'organisation.',
                ),
              ),
          ],
        ),
      ),
      actions: [
        TjButton(
          label: 'Close',
          variant: TjButtonVariant.text,
          onPressed: () => Navigator.of(context).pop(false),
        ),
        if (widget.canAccept)
          TjButton(
            label: 'Accept',
            busy: _busy,
            onPressed: _read ? _accept : null,
          ),
      ],
    );
  }
}

/// Compliance › Agreements: current versions and their acceptance status.
class AgreementsPage extends ConsumerWidget {
  const AgreementsPage({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final auth = ref.watch(authControllerProvider);
    final canAccept = auth is SignedIn && auth.me.can('org.agreement.accept');
    return ListView(
      padding: const EdgeInsets.all(TjSpace.pageGutterDesktop),
      children: [
        Text('Agreements', style: Theme.of(context).textTheme.headlineSmall),
        const SizedBox(height: TjSpace.sm),
        const Text(
          'The agreements your organisation works under. When Tijori '
          'publishes a new version that needs acceptance, an Owner or Admin '
          'accepts it here.',
          style: TextStyle(fontSize: 16, color: TjColors.inkMuted),
        ),
        const SizedBox(height: TjSpace.lg),
        AgreementsView(canAccept: canAccept),
      ],
    );
  }
}
