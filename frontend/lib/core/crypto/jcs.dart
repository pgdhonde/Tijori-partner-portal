import 'dart:convert';

/// RFC 8785 (JCS) canonical JSON for the signed statements we build:
/// objects sorted by UTF-16 code units, no whitespace, JSON.stringify string
/// escaping. Must produce the same bytes as `crypto_verify.jcs` on the
/// server; a shared test vector keeps them in step.
String jcs(Object? value) {
  if (value == null) return 'null';
  if (value is bool) return value ? 'true' : 'false';
  if (value is int) {
    if (value.abs() > 9007199254740991) {
      throw ArgumentError('integer outside the I-JSON safe range');
    }
    return '$value';
  }
  if (value is String) return _string(value);
  if (value is List) return '[${value.map(jcs).join(',')}]';
  if (value is Map<String, Object?>) {
    final keys = value.keys.toList()..sort(_compareUtf16);
    return '{${keys.map((k) => '${_string(k)}:${jcs(value[k])}').join(',')}}';
  }
  throw ArgumentError(
    'unsupported type in signed statement: ${value.runtimeType}',
  );
}

int _compareUtf16(String a, String b) {
  final ua = a.codeUnits;
  final ub = b.codeUnits;
  for (var i = 0; i < ua.length && i < ub.length; i++) {
    if (ua[i] != ub[i]) return ua[i] - ub[i];
  }
  return ua.length - ub.length;
}

String _string(String value) {
  final out = StringBuffer('"');
  for (final unit in value.codeUnits) {
    switch (unit) {
      case 0x22:
        out.write(r'\"');
      case 0x5C:
        out.write(r'\\');
      case 0x08:
        out.write(r'\b');
      case 0x0C:
        out.write(r'\f');
      case 0x0A:
        out.write(r'\n');
      case 0x0D:
        out.write(r'\r');
      case 0x09:
        out.write(r'\t');
      default:
        if (unit < 0x20) {
          out.write(r'\u' + unit.toRadixString(16).padLeft(4, '0'));
        } else {
          out.writeCharCode(unit);
        }
    }
  }
  out.write('"');
  return out.toString();
}

/// UTF-8 bytes of a statement, base64url without padding (for signing in JS).
String statementB64(Map<String, Object?> statement) =>
    base64Url.encode(utf8.encode(jcs(statement))).replaceAll('=', '');

const purposeRegistration = 'tj-key-registration-v1';
const purposeEndorsement = 'tj-key-endorsement-v1';

/// What a device signs to prove it holds its private key (T-065).
Map<String, Object?> registrationStatement({
  required String challenge,
  required String userId,
  required String deviceId,
  required String suite,
  required String encPublicKey,
  required String sigPublicKey,
}) => {
  'purpose': purposeRegistration,
  'challenge': challenge,
  'user_id': userId,
  'device_id': deviceId,
  'suite': suite,
  'enc_public_key': encPublicKey,
  'sig_public_key': sigPublicKey,
};

/// What an existing device signs to vouch for a new one (cross-signing).
Map<String, Object?> endorsementStatement({
  required String userId,
  required String suite,
  required String encPublicKey,
  required String sigPublicKey,
  required String fingerprint,
}) => {
  'purpose': purposeEndorsement,
  'user_id': userId,
  'suite': suite,
  'enc_public_key': encPublicKey,
  'sig_public_key': sigPublicKey,
  'fingerprint': fingerprint,
};
