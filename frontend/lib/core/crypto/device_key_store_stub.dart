import 'package:tijori_partner/core/crypto/device_key_store.dart';

/// No browser (widget tests on the Dart VM): no device keys.
DeviceKeyStore createDeviceKeyStore() => const _UnavailableStore();

class _UnavailableStore implements DeviceKeyStore {
  const _UnavailableStore();

  static Never _fail() =>
      throw UnsupportedError('Device keys need a browser with Web Crypto.');

  @override
  bool get available => false;
  @override
  Future<LocalDeviceKey?> load(String userId) async => null;
  @override
  Future<LocalDeviceKey> generate(String userId) async => _fail();
  @override
  Future<String> sign(String userId, String messageB64) async => _fail();
  @override
  Future<void> remove(String userId) async {}
  @override
  Future<String> fingerprintOf(
    String suite,
    String encB64,
    String sigB64,
  ) async => _fail();
  @override
  Future<List<int>> decryptShare(
    String userId,
    WrappedShareKey wrapped,
    ShareContent content,
  ) async => _fail();
  @override
  Future<String> sha256Hex(String b64) async => _fail();
}
