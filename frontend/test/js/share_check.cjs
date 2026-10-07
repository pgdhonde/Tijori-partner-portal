// Cross-implementation check for share decryption in web/js/tj-keys.js (T-102): Node 18+.
//
//   node test/js/share_check.cjs            (exit 0 = every vector opened, every tamper refused)
//
// The vectors in test/fixtures/hpke_vectors.json were sealed by the Python reference client
// (backend tests/support/hpke_vectors.py, pyhpke). Their throwaway private keys are imported here
// as non-extractable CryptoKeys, exactly as the browser stores device keys.
'use strict';

const assert = require('assert');
const fs = require('fs');
const path = require('path');

globalThis.crypto = require('crypto').webcrypto;
globalThis.btoa = (s) => Buffer.from(s, 'binary').toString('base64');
globalThis.atob = (s) => Buffer.from(s, 'base64').toString('binary');

const { fakeIndexedDb } = require('./fake_idb.cjs');

async function install(subtle, userId, vector) {
  const jwk = vector.private_jwk;
  const alg = jwk.kty === 'OKP' ? { name: 'X25519' } : { name: 'ECDH', namedCurve: 'P-256' };
  const privateKey = await subtle.importKey('jwk', { ...jwk, ext: false }, alg, false, ['deriveBits']);
  const { d, ...publicJwk } = jwk;
  const publicKey = await subtle.importKey('jwk', publicJwk, alg, true, []);
  assert.strictEqual(privateKey.extractable, false);
  // Same record shape tj-keys.js stores; the signing pair is not needed to open shares.
  const db = await new Promise((resolve) => {
    const r = indexedDB.open('tj-keys', 1);
    r.onupgradeneeded = () => r.result.createObjectStore('devices');
    r.onsuccess = () => resolve(r.result);
  });
  await new Promise((resolve) => {
    const tx = db.transaction('devices', 'readwrite');
    tx.objectStore('devices').put({ suite: vector.suite, enc: { privateKey, publicKey }, sig: null }, userId);
    tx.oncomplete = resolve;
  });
}

async function refuses(promise, what) {
  try {
    await promise;
  } catch (_) {
    return;
  }
  throw new Error(`tampered ${what} was accepted`);
}

function flip(b64) {
  const bytes = Buffer.from(b64, 'base64url');
  bytes[bytes.length - 1] ^= 1;
  return bytes.toString('base64url');
}

(async () => {
  globalThis.indexedDB = fakeIndexedDb();
  require(path.join(__dirname, '..', '..', 'web', 'js', 'tj-keys.js'));
  const { vectors } = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'fixtures', 'hpke_vectors.json'), 'utf8'));
  const subtle = globalThis.crypto.subtle;
  let n = 0;
  for (const v of vectors) {
    const user = `pus_vector_${n++}`;
    await install(subtle, user, v);
    const out = await globalThis.tjKeys.decryptShare(user, v.wrapped, v.content);
    assert.strictEqual(out, v.plaintext, `${v.suite}: plaintext differs`);
    await refuses(globalThis.tjKeys.decryptShare(user, { ...v.wrapped, hpke_info: flip(v.wrapped.hpke_info) }, v.content), 'info');
    await refuses(globalThis.tjKeys.decryptShare(user, { ...v.wrapped, aad: 'shr_other' }, v.content), 'wrap aad');
    await refuses(globalThis.tjKeys.decryptShare(user, v.wrapped, { ...v.content, aad: flip(v.content.aad) }), 'content aad');
    await refuses(globalThis.tjKeys.decryptShare(user, v.wrapped, { ...v.content, ciphertext: flip(v.content.ciphertext) }), 'ciphertext');
  }
  process.stdout.write(`opened ${vectors.length} share vectors\n`);
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
