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

  /// Opens a share in the browser (T-102): HPKE-unwraps the data key with
  /// this device's private key and decrypts [content]. Neither key ever
  /// reaches Dart; only the plaintext does, to be rendered. Throws when the
  /// wrapped key, AAD or ciphertext do not match.
  Future<List<int>> decryptShare(
    String userId,
    WrappedShareKey wrapped,
    ShareContent content,
  );

  /// SHA-256 of base64url bytes, as lowercase hex (ciphertext integrity).
  Future<String> sha256Hex(String b64);
}

/// The wrapped data key the server releases for one device key.
class WrappedShareKey {
  const WrappedShareKey({
    required this.suite,
    required this.hpkeEnc,
    required this.wrappedDek,
    required this.hpkeInfo,
    required this.aad,
  });

  factory WrappedShareKey.fromJson(Map<String, dynamic> json) =>
      WrappedShareKey(
        suite: json['suite'] as String,
        hpkeEnc: json['hpke_enc'] as String,
        wrappedDek: json['wrapped_dek'] as String,
        hpkeInfo: json['hpke_info'] as String,
        aad: json['aad'] as String,
      );

  final String suite;
  final String hpkeEnc;
  final String wrappedDek;
  final String hpkeInfo;
  final String aad;

  Map<String, String> toJson() => {
    'suite': suite,
    'hpke_enc': hpkeEnc,
    'wrapped_dek': wrappedDek,
    'hpke_info': hpkeInfo,
    'aad': aad,
  };
}

/// Ciphertext with its nonce and canonical AAD, all base64url.
class ShareContent {
  const ShareContent({
    required this.nonce,
    required this.aad,
    required this.ciphertext,
  });

  final String nonce;
  final String aad;
  final String ciphertext;

  Map<String, String> toJson() => {
    'nonce': nonce,
    'aad': aad,
    'ciphertext': ciphertext,
  };
}

final deviceKeyStoreProvider = Provider<DeviceKeyStore>(
  (ref) => platform.createDeviceKeyStore(),
);
