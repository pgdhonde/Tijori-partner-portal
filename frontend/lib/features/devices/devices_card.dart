import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/core/crypto/device_key_store.dart';
import 'package:tijori_partner/core/step_up.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/components/tj_fields.dart';
import 'package:tijori_partner/design_system/status_presenter.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_models.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/devices/device_keys.dart';
import 'package:tijori_partner/features/organisation/org_api.dart';

/// Settings › Device keys (T-067, REQ-KEY-002/005/007).
///
/// A device key lets families share documents with this browser. The first
/// device is set up directly; later devices are approved from an existing
/// device (cross-signing, compare fingerprints) or by an Owner/Admin.
class DevicesCard extends ConsumerStatefulWidget {
  const DevicesCard({required this.me, super.key});
  final Me me;

  @override
  ConsumerState<DevicesCard> createState() => _DevicesCardState();
}

class _DevicesCardState extends ConsumerState<DevicesCard> {
  List<DeviceKeyInfo>? _keys;
  LocalDeviceKey? _local;
  Object? _error;
  bool _busy = false;

  DeviceKeys get _api => ref.read(deviceKeysProvider);

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  Future<void> _load() async {
    try {
      final keys = await _api.list();
      var local = _api.supported ? await _api.local(widget.me.id) : null;
      // A key this browser still holds but the server revoked can never be
      // registered again (fingerprints are unique): forget it.
      if (local != null &&
          keys.any(
            (k) => k.status == 'REVOKED' && k.fingerprint == local!.fingerprint,
          )) {
        await _api.forgetLocal(widget.me.id);
        local = null;
      }
      if (mounted) {
        setState(() {
          _keys = keys;
          _local = local;
          _error = null;
        });
      }
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  Future<void> _run(Future<void> Function() action) async {
    setState(() => _busy = true);
    try {
      await action();
      await _load();
    } on ApiError catch (e) {
      if (mounted) showTjToast(context, errorMessage(e), tone: TjTone.danger);
    } on Object catch (e) {
      if (mounted) showTjToast(context, '$e', tone: TjTone.danger);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  DeviceKeyInfo? get _current =>
      _keys?.where((k) => k.currentDevice && k.status != 'REVOKED').firstOrNull;

  bool get _hasActiveElsewhere =>
      _keys?.any((k) => k.status == 'ACTIVE' && !k.currentDevice) ?? false;

  Future<void> _register(Map<String, Object?> endorsement) => _run(() async {
    final deviceId = widget.me.deviceId;
    if (deviceId == null) throw StateError('Sign in again to set up keys.');
    await withStepUp(
      context,
      ref,
      () => _api.register(
        userId: widget.me.id,
        deviceId: deviceId,
        endorsement: endorsement,
      ),
    );
  });

  Future<void> _pairFromNewDevice() async {
    final endorsement = await showDialog<Map<String, Object?>>(
      context: context,
      barrierDismissible: false,
      builder: (_) => _WaitForApprovalDialog(userId: widget.me.id),
    );
    if (endorsement != null) await _register(endorsement);
  }

  Future<void> _approveAnotherDevice(DeviceKeyInfo mine) async {
    final approved = await showDialog<bool>(
      context: context,
      builder: (_) => _ApproveDeviceDialog(userId: widget.me.id, myKey: mine),
    );
    if (approved ?? false) {
      await _load();
      if (mounted) showTjToast(context, 'The new device is approved.');
    }
  }

  Future<void> _revoke(DeviceKeyInfo key) async {
    final confirmed = await showTjConfirm(
      context,
      title: 'Revoke this device key?',
      message:
          'The device can no longer open documents shared with you. Do this '
          'if the device is lost or you no longer use it.',
      confirmLabel: 'Revoke',
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    await _run(() async {
      await withStepUp(context, ref, () => _api.revoke(key.id));
      if (key.currentDevice) await _api.forgetLocal(widget.me.id);
    });
  }

  @override
  Widget build(BuildContext context) {
    final keys = _keys;
    return TjCard(
      title: 'Device keys',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Text(
            'Families share documents encrypted for your devices. Only a '
            'device holding its own key can open them; Tijori cannot.',
            style: TextStyle(fontSize: 16, color: TjColors.inkMuted),
          ),
          const SizedBox(height: TjSpace.lg),
          if (_error != null)
            TjErrorState(message: errorMessage(_error!), onRetry: _load)
          else if (keys == null)
            const LinearProgressIndicator()
          else ...[
            _thisDevice(),
            const SizedBox(height: TjSpace.lg),
            for (final k in keys)
              ListTile(
                contentPadding: EdgeInsets.zero,
                leading: Icon(
                  k.currentDevice ? Icons.computer : Icons.devices_other,
                ),
                title: Text(
                  k.currentDevice
                      ? '${k.deviceLabel} (this device)'
                      : k.deviceLabel,
                ),
                subtitle: SelectableText(
                  k.fingerprint,
                  style: const TextStyle(fontFamily: 'monospace'),
                ),
                trailing: Wrap(
                  spacing: TjSpace.sm,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    TjStatusChip(kind: StatusKind.deviceKey, code: k.status),
                    if (k.status != 'REVOKED')
                      TjButton(
                        label: 'Revoke',
                        variant: TjButtonVariant.text,
                        onPressed: _busy ? null : () => _revoke(k),
                      ),
                  ],
                ),
              ),
          ],
        ],
      ),
    );
  }

  Widget _thisDevice() {
    if (!_api.supported) {
      return const TjAlert(
        'This browser cannot hold device keys. Use a current version of '
        'Chrome, Edge, Firefox or Safari.',
        tone: TjTone.warning,
      );
    }
    final current = _current;
    if (current != null && _local == null) {
      return const TjAlert(
        'This browser no longer has the private key for this device (site '
        'data was cleared). Revoke it below, then set up this device again.',
        tone: TjTone.warning,
      );
    }
    if (current != null && current.status == 'ACTIVE') {
      return TjButton(
        label: 'Approve a new device',
        icon: Icons.verified_user_outlined,
        variant: TjButtonVariant.secondary,
        onPressed: _busy ? null : () => _approveAnotherDevice(current),
      );
    }
    if (current != null) {
      return const TjAlert(
        'This device is waiting for an Owner or Admin to approve it.',
        tone: TjTone.info,
      );
    }
    if (!_hasActiveElsewhere) {
      return TjButton(
        label: 'Set up this device',
        icon: Icons.key,
        busy: _busy,
        onPressed: () => _register({'type': 'FIRST_DEVICE'}),
      );
    }
    return Wrap(
      spacing: TjSpace.md,
      runSpacing: TjSpace.md,
      children: [
        TjButton(
          label: 'Approve with my other device',
          icon: Icons.phonelink_lock,
          busy: _busy,
          onPressed: _pairFromNewDevice,
        ),
        TjButton(
          label: 'Ask an administrator',
          variant: TjButtonVariant.secondary,
          onPressed: _busy
              ? null
              : () => _register({'type': 'ADMIN_ATTESTATION'}),
        ),
      ],
    );
  }
}

/// New device: shows the pairing code and this device's fingerprint, then
/// waits for the existing device to approve.
class _WaitForApprovalDialog extends ConsumerStatefulWidget {
  const _WaitForApprovalDialog({required this.userId});
  final String userId;

  @override
  ConsumerState<_WaitForApprovalDialog> createState() =>
      _WaitForApprovalDialogState();
}

class _WaitForApprovalDialogState
    extends ConsumerState<_WaitForApprovalDialog> {
  Pairing? _pairing;
  Object? _error;
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    unawaited(_start());
  }

  Future<void> _start() async {
    try {
      final pairing = await ref
          .read(deviceKeysProvider)
          .startPairing(widget.userId);
      if (!mounted) return;
      setState(() => _pairing = pairing);
      _timer = Timer.periodic(const Duration(seconds: 3), (_) => _poll());
    } on Object catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  Future<void> _poll() async {
    final pairing = _pairing;
    if (pairing == null) return;
    try {
      final endorsement = await ref
          .read(deviceKeysProvider)
          .pairingEndorsement(pairing.id);
      if (endorsement != null && mounted) {
        _timer?.cancel();
        Navigator.of(context).pop(endorsement);
      }
    } on Object catch (e) {
      _timer?.cancel();
      if (mounted) setState(() => _error = e);
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final pairing = _pairing;
    return AlertDialog(
      title: const Text('Approve from your other device'),
      content: SizedBox(
        width: 460,
        child: _error != null
            ? TjAlert(_error is ApiError ? errorMessage(_error!) : '$_error')
            : pairing == null
            ? const LinearProgressIndicator()
            : Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  const Text(
                    'On a device that already has a key, open Settings › '
                    'Device keys › Approve a new device and enter this code:',
                    style: TextStyle(fontSize: 16),
                  ),
                  const SizedBox(height: TjSpace.lg),
                  SelectableText(
                    pairing.code,
                    textAlign: TextAlign.center,
                    style: const TextStyle(
                      fontSize: 32,
                      fontWeight: FontWeight.w700,
                      letterSpacing: 4,
                    ),
                  ),
                  const SizedBox(height: TjSpace.lg),
                  const Text(
                    'Check that the other device shows this fingerprint:',
                  ),
                  SelectableText(
                    pairing.fingerprint,
                    style: const TextStyle(fontFamily: 'monospace'),
                  ),
                  const SizedBox(height: TjSpace.lg),
                  const LinearProgressIndicator(),
                ],
              ),
      ),
      actions: [
        TjButton(
          label: 'Cancel',
          variant: TjButtonVariant.text,
          onPressed: () => Navigator.of(context).pop(),
        ),
      ],
    );
  }
}

/// Existing device: enter the code, compare fingerprints, sign.
class _ApproveDeviceDialog extends ConsumerStatefulWidget {
  const _ApproveDeviceDialog({required this.userId, required this.myKey});
  final String userId;
  final DeviceKeyInfo myKey;

  @override
  ConsumerState<_ApproveDeviceDialog> createState() =>
      _ApproveDeviceDialogState();
}

class _ApproveDeviceDialogState extends ConsumerState<_ApproveDeviceDialog> {
  late final TextEditingController _code = TextEditingController();
  late PairingCandidate _candidate;
  String? _fingerprint;
  bool _matches = false;
  bool _busy = false;
  Object? _error;

  @override
  void dispose() {
    _code.dispose();
    super.dispose();
  }

  Future<void> _lookup() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final (candidate, fingerprint) = await ref
          .read(deviceKeysProvider)
          .lookup(_code.text.trim());
      setState(() {
        _candidate = candidate;
        _fingerprint = fingerprint;
      });
    } on Object catch (e) {
      setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _approve() async {
    setState(() => _busy = true);
    try {
      final done = await withStepUp(context, ref, () async {
        await ref
            .read(deviceKeysProvider)
            .endorse(
              userId: widget.userId,
              myKeyId: widget.myKey.id,
              candidate: _candidate,
              fingerprint: _fingerprint!,
            );
        return true;
      });
      if ((done ?? false) && mounted) Navigator.of(context).pop(true);
    } on Object catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final fingerprint = _fingerprint;
    return AlertDialog(
      title: const Text('Approve a new device'),
      content: SizedBox(
        width: 460,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (_error != null) ...[
              TjAlert(
                _error is ApiError
                    ? (_error! as ApiError).code == 'RESOURCE_NOT_FOUND'
                          ? 'No device is waiting with that code. Check it, '
                                'or start again on the new device.'
                          : errorMessage(_error!)
                    : '$_error',
              ),
              const SizedBox(height: TjSpace.md),
            ],
            if (fingerprint == null) ...[
              TjTextField(
                label: 'Code shown on the new device',
                controller: _code,
                onSubmitted: (_) => _lookup(),
              ),
            ] else ...[
              const Text(
                'Compare this fingerprint with the one on the new device. '
                'Approve only if every character matches.',
                style: TextStyle(fontSize: 16),
              ),
              const SizedBox(height: TjSpace.md),
              SelectableText(
                fingerprint,
                style: const TextStyle(fontFamily: 'monospace', fontSize: 18),
              ),
              CheckboxListTile(
                contentPadding: EdgeInsets.zero,
                controlAffinity: ListTileControlAffinity.leading,
                value: _matches,
                onChanged: (v) => setState(() => _matches = v ?? false),
                title: const Text('The fingerprints match'),
              ),
            ],
          ],
        ),
      ),
      actions: [
        TjButton(
          label: 'Cancel',
          variant: TjButtonVariant.text,
          onPressed: () => Navigator.of(context).pop(false),
        ),
        if (fingerprint == null)
          TjButton(label: 'Find device', busy: _busy, onPressed: _lookup)
        else
          TjButton(
            label: 'Approve',
            busy: _busy,
            onPressed: _matches ? _approve : null,
          ),
      ],
    );
  }
}
