import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:tijori_partner/core/crypto/jcs.dart';

/// Same vectors as the backend's test_m2_units.py: browser and server must
/// canonicalise signed statements to identical bytes (T-066).
void main() {
  final vectors =
      (jsonDecode(File('test/fixtures/jcs_vectors.json').readAsStringSync())
              as Map<String, dynamic>)['vectors']
          as List<dynamic>;

  for (final (i, vector) in vectors.indexed) {
    test('vector $i', () {
      final v = vector as Map<String, dynamic>;
      expect(jcs(v['input']), v['canonical']);
    });
  }

  test('statements carry their purpose (domain separation)', () {
    final reg = registrationStatement(
      challenge: 'c',
      userId: 'u',
      deviceId: 'd',
      suite: 's',
      encPublicKey: 'e',
      sigPublicKey: 'g',
    );
    final end = endorsementStatement(
      userId: 'u',
      suite: 's',
      encPublicKey: 'e',
      sigPublicKey: 'g',
      fingerprint: 'f',
    );
    expect(reg['purpose'], isNot(end['purpose']));
    expect(statementB64(reg), isNot(contains('=')));
  });
}
