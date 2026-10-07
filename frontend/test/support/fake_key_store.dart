import 'dart:convert';

import 'package:tijori_partner/core/crypto/device_key_store.dart';

/// Stand-in for the browser key store (web/js/tj-keys.js). Real decryption
/// is covered by test/js/share_check.cjs against the Python reference client;
/// this fake lets widget tests drive the viewer's states.
class FakeKeyStore implements DeviceKeyStore {
  FakeKeyStore({this.plaintext = 'Lawyer: A. Shah'});

  /// What "decrypting" yields; null makes decryption fail.
  String? plaintext;
  final List<WrappedShareKey> unwrapped = [];

  @override
  bool get available => true;

  @override
  Future<LocalDeviceKey?> load(String userId) async => const LocalDeviceKey(
    suite: 'TJ-SHARE-v1',
    encPublicKey: 'enc',
    sigPublicKey: 'sig',
    fingerprint: 'ABCD EFGH IJKL MNOP QRST UVWX YZ23 4567',
  );

  @override
  Future<LocalDeviceKey> generate(String userId) async => (await load(userId))!;

  @override
  Future<String> sign(String userId, String messageB64) async => 'c2ln';

  @override
  Future<void> remove(String userId) async {}

  @override
  Future<String> fingerprintOf(String suite, String a, String b) async =>
      'ABCD EFGH IJKL MNOP QRST UVWX YZ23 4567';

  @override
  Future<List<int>> decryptShare(
    String userId,
    WrappedShareKey wrapped,
    ShareContent content,
  ) async {
    unwrapped.add(wrapped);
    final text = plaintext;
    if (text == null) throw StateError('OperationError');
    return utf8.encode(text);
  }

  @override
  Future<String> sha256Hex(String b64) async => 'fake-sha';
}
