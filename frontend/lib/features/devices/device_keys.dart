import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_client.dart';
import 'package:tijori_partner/core/crypto/device_key_store.dart';
import 'package:tijori_partner/core/crypto/jcs.dart';
import 'package:tijori_partner/features/organisation/org_api.dart';

class Pairing {
  const Pairing({
    required this.id,
    required this.code,
    required this.fingerprint,
  });

  final String id;
  final String code;
  final String fingerprint;
}

class PairingCandidate {
  const PairingCandidate({
    required this.id,
    required this.suite,
    required this.encPublicKey,
    required this.sigPublicKey,
  });

  final String id;
  final String suite;
  final String encPublicKey;
  final String sigPublicKey;
}

/// Device key flows (T-065, T-067). Private keys stay inside the browser's
/// key store; this class moves public keys and signatures only.
class DeviceKeys {
  DeviceKeys(this._api, this._store);
  final ApiClient _api;
  final DeviceKeyStore _store;

  bool get supported => _store.available;

  Future<List<DeviceKeyInfo>> list() async => [
    for (final k in (await _api.get('/keys'))['data'] as List<dynamic>)
      DeviceKeyInfo.fromJson(k as Map<String, dynamic>),
  ];

  Future<LocalDeviceKey?> local(String userId) => _store.load(userId);

  /// Registers this browser's key. [endorsement] is FIRST_DEVICE,
  /// ADMIN_ATTESTATION or a CROSS_SIGN from another device.
  Future<DeviceKeyInfo> register({
    required String userId,
    required String deviceId,
    required Map<String, Object?> endorsement,
  }) async {
    final key = await _store.load(userId) ?? await _store.generate(userId);
    final challenge = await _api.post('/keys/challenge');
    final statement = registrationStatement(
      challenge: challenge['challenge'] as String,
      userId: userId,
      deviceId: deviceId,
      suite: key.suite,
      encPublicKey: key.encPublicKey,
      sigPublicKey: key.sigPublicKey,
    );
    final signature = await _store.sign(userId, statementB64(statement));
    final body = await _api.post(
      '/keys',
      body: {
        'device_id': deviceId,
        'suite': key.suite,
        'enc_public_key': key.encPublicKey,
        'sig_public_key': key.sigPublicKey,
        'challenge_id': challenge['challenge_id'],
        'challenge': challenge['challenge'],
        'pop_signature': signature,
        'endorsement': endorsement,
      },
    );
    return DeviceKeyInfo.fromJson(body);
  }

  Future<void> revoke(String keyId, {String reason = 'USER_REVOKED'}) =>
      _api.post('/keys/$keyId/revoke', body: {'reason': reason});

  /// Forgets this browser's key, e.g. after it was revoked.
  Future<void> forgetLocal(String userId) => _store.remove(userId);

  // ---------------------------------------------------------------- pairing

  /// New device: publish public keys and get a short code to type on an
  /// existing device. The fingerprint shown is computed here, locally.
  Future<Pairing> startPairing(String userId) async {
    final key = await _store.load(userId) ?? await _store.generate(userId);
    final body = await _api.post(
      '/keys/pairings',
      body: {
        'suite': key.suite,
        'enc_public_key': key.encPublicKey,
        'sig_public_key': key.sigPublicKey,
      },
    );
    return Pairing(
      id: body['pairing_id'] as String,
      code: body['code'] as String,
      fingerprint: key.fingerprint,
    );
  }

  /// New device: has the existing device approved yet? Returns the
  /// endorsement to register with, or null while waiting.
  Future<Map<String, Object?>?> pairingEndorsement(String pairingId) async {
    final body = await _api.get('/keys/pairings/$pairingId');
    if (body['status'] == 'EXPIRED') {
      throw StateError('The pairing code has expired. Start again.');
    }
    if (body['status'] != 'ENDORSED') return null;
    return {
      'type': 'CROSS_SIGN',
      'by_key_id': body['by_key_id'],
      'signature': body['signature'],
    };
  }

  /// Existing device: fetch the new device's public keys by code. The
  /// fingerprint to compare is recomputed locally from those keys.
  Future<(PairingCandidate, String)> lookup(String code) async {
    final body = await _api.get(
      '/keys/pairings/lookup?code=${Uri.encodeQueryComponent(code)}',
    );
    final candidate = PairingCandidate(
      id: body['pairing_id'] as String,
      suite: body['suite'] as String,
      encPublicKey: body['enc_public_key'] as String,
      sigPublicKey: body['sig_public_key'] as String,
    );
    final fingerprint = await _store.fingerprintOf(
      candidate.suite,
      candidate.encPublicKey,
      candidate.sigPublicKey,
    );
    return (candidate, fingerprint);
  }

  /// Existing device: sign the new device's keys once the user has
  /// confirmed the two fingerprints match.
  Future<void> endorse({
    required String userId,
    required String myKeyId,
    required PairingCandidate candidate,
    required String fingerprint,
  }) async {
    final statement = endorsementStatement(
      userId: userId,
      suite: candidate.suite,
      encPublicKey: candidate.encPublicKey,
      sigPublicKey: candidate.sigPublicKey,
      fingerprint: fingerprint,
    );
    final signature = await _store.sign(userId, statementB64(statement));
    await _api.post(
      '/keys/pairings/${candidate.id}/endorse',
      body: {'by_key_id': myKeyId, 'signature': signature},
    );
  }
}

final deviceKeysProvider = Provider<DeviceKeys>(
  (ref) => DeviceKeys(
    ref.watch(apiClientProvider),
    ref.watch(deviceKeyStoreProvider),
  ),
);
