import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/crypto/device_key_store_stub.dart'
    if (dart.library.js_interop) 'package:tijori_partner/core/crypto/device_key_store_web.dart'
    as platform;

/// Public half of this browser's device key pair for one user.
class LocalDeviceKey {
  const LocalDeviceKey({
    required this.suite,
    required this.encPublicKey,
    required this.sigPublicKey,
    required this.fingerprint,
  });

  factory LocalDeviceKey.fromJson(Map<String, Object?> json) => LocalDeviceKey(
    suite: json['suite']! as String,
    encPublicKey: json['enc_public_key']! as String,
    sigPublicKey: json['sig_public_key']! as String,
    fingerprint: json['fingerprint']! as String,
  );

  final String suite;
  final String encPublicKey;
  final String sigPublicKey;
  final String fingerprint;
}

/// Device keys kept by the browser (design §8.3). Private keys are created
/// non-extractable and never cross into Dart: this interface only exposes
/// public keys, signatures and fingerprints.
abstract interface class DeviceKeyStore {
  bool get available;
  Future<LocalDeviceKey?> load(String userId);
  Future<LocalDeviceKey> generate(String userId);

  /// Signs the UTF-8 bytes given as unpadded base64url; returns the same.
  Future<String> sign(String userId, String messageB64);
  Future<void> remove(String userId);

  /// Fingerprint computed locally, never taken from the server's word.
  Future<String> fingerprintOf(String suite, String encB64, String sigB64);
}

final deviceKeyStoreProvider = Provider<DeviceKeyStore>(
  (ref) => platform.createDeviceKeyStore(),
);
