import 'dart:convert';
import 'dart:js_interop';

import 'package:tijori_partner/core/crypto/device_key_store.dart';

@JS('tjKeys')
external _TjKeys? get _tjKeys;

extension type _TjKeys(JSObject _) implements JSObject {
  external JSPromise<JSObject> generate(JSString userId);
  external JSPromise<JSObject?> load(JSString userId);
  external JSPromise<JSString> sign(JSString userId, JSString messageB64);
  external JSPromise<JSAny?> remove(JSString userId);
  external JSPromise<JSString> fingerprintOf(
    JSString suite,
    JSString enc,
    JSString sig,
  );
  external JSPromise<JSString> decryptShare(
    JSString userId,
    JSAny wrapped,
    JSAny content,
  );
  external JSPromise<JSString> sha256Hex(JSString b64);
}

DeviceKeyStore createDeviceKeyStore() => _WebStore();

class _WebStore implements DeviceKeyStore {
  _TjKeys get _keys {
    final keys = _tjKeys;
    if (keys == null) {
      throw UnsupportedError(
        'Device key support did not load (js/tj-keys.js).',
      );
    }
    return keys;
  }

  static LocalDeviceKey _decode(JSObject result) => LocalDeviceKey.fromJson(
    (result.dartify()! as Map<Object?, Object?>).cast<String, Object?>(),
  );

  @override
  bool get available => _tjKeys != null;

  @override
  Future<LocalDeviceKey?> load(String userId) async {
    final result = await _keys.load(userId.toJS).toDart;
    return result == null ? null : _decode(result);
  }

  @override
  Future<LocalDeviceKey> generate(String userId) async =>
      _decode(await _keys.generate(userId.toJS).toDart);

  @override
  Future<String> sign(String userId, String messageB64) async =>
      (await _keys.sign(userId.toJS, messageB64.toJS).toDart).toDart;

  @override
  Future<void> remove(String userId) async {
    await _keys.remove(userId.toJS).toDart;
  }

  @override
  Future<String> fingerprintOf(
    String suite,
    String encB64,
    String sigB64,
  ) async =>
      (await _keys.fingerprintOf(suite.toJS, encB64.toJS, sigB64.toJS).toDart)
          .toDart;

  @override
  Future<List<int>> decryptShare(
    String userId,
    WrappedShareKey wrapped,
    ShareContent content,
  ) async {
    final out = await _keys
        .decryptShare(
          userId.toJS,
          wrapped.toJson().jsify()!,
          content.toJson().jsify()!,
        )
        .toDart;
    return base64Url.decode(base64Url.normalize(out.toDart));
  }

  @override
  Future<String> sha256Hex(String b64) async =>
      (await _keys.sha256Hex(b64.toJS).toDart).toDart;
}
