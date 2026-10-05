// Tijori partner device keys (T-066, design §8.3, §8.11). Self-hosted, no dependencies, no eval.
//
// Each device holds two key pairs per user: an encryption key (X25519, or P-256 where the browser
// lacks X25519) and a signing key (Ed25519, or ECDSA P-256). Private keys are generated with
// extractable = false and stored as CryptoKey objects in IndexedDB: JavaScript on this origin can
// *use* them, but nothing can read their bytes, and they never leave the browser. Only public keys
// (raw encoding, base64url) and signatures are handed to Dart and the server.
//
// HPKE decryption of shares (M4) is added with the vendored @hpke bundle; this file covers key
// generation, storage, signing and fingerprints.
(function () {
  'use strict';

  const DB_NAME = 'tj-keys';
  const STORE = 'devices';
  const SUITE_25519 = 'TJ-SHARE-v1';
  const SUITE_P256 = 'TJ-SHARE-v1-P256';
  const subtle = globalThis.crypto && globalThis.crypto.subtle;

  function b64url(bytes) {
    let binary = '';
    const view = new Uint8Array(bytes);
    for (let i = 0; i < view.length; i++) binary += String.fromCharCode(view[i]);
    return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }

  function fromB64url(text) {
    const padded = text.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((text.length + 3) % 4);
    const binary = atob(padded);
    const out = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) out[i] = binary.charCodeAt(i);
    return out;
  }

  function base32(bytes) {
    const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
    let bits = 0;
    let value = 0;
    let out = '';
    for (const byte of bytes) {
      value = (value << 8) | byte;
      bits += 8;
      while (bits >= 5) {
        out += alphabet[(value >>> (bits - 5)) & 31];
        bits -= 5;
      }
    }
    if (bits > 0) out += alphabet[(value << (5 - bits)) & 31];
    return out;
  }

  function algorithms(suite) {
    return suite === SUITE_25519
      ? { enc: { name: 'X25519' }, sig: { name: 'Ed25519' }, sign: { name: 'Ed25519' } }
      : {
          enc: { name: 'ECDH', namedCurve: 'P-256' },
          sig: { name: 'ECDSA', namedCurve: 'P-256' },
          sign: { name: 'ECDSA', hash: 'SHA-256' },
        };
  }

  function openDb() {
    return new Promise((resolve, reject) => {
      const request = indexedDB.open(DB_NAME, 1);
      request.onupgradeneeded = () => request.result.createObjectStore(STORE);
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
  }

  async function withStore(mode, action) {
    const db = await openDb();
    try {
      return await new Promise((resolve, reject) => {
        const tx = db.transaction(STORE, mode);
        const request = action(tx.objectStore(STORE));
        tx.oncomplete = () => resolve(request && request.result);
        tx.onerror = () => reject(tx.error);
        tx.onabort = () => reject(tx.error);
      });
    } finally {
      db.close();
    }
  }

  async function exportPublic(key) {
    return new Uint8Array(await subtle.exportKey('raw', key));
  }

  async function fingerprint(suite, encRaw, sigRaw) {
    // First 160 bits of SHA-256(suite || enc || sig), 8 groups of 4 base32 characters (REQ-KEY-007).
    const suiteBytes = new TextEncoder().encode(suite);
    const data = new Uint8Array(suiteBytes.length + encRaw.length + sigRaw.length);
    data.set(suiteBytes, 0);
    data.set(encRaw, suiteBytes.length);
    data.set(sigRaw, suiteBytes.length + encRaw.length);
    const digest = new Uint8Array(await subtle.digest('SHA-256', data)).slice(0, 20);
    return base32(digest).match(/.{4}/g).join(' ');
  }

  async function describe(record) {
    const enc = await exportPublic(record.enc.publicKey);
    const sig = await exportPublic(record.sig.publicKey);
    return {
      suite: record.suite,
      enc_public_key: b64url(enc),
      sig_public_key: b64url(sig),
      fingerprint: await fingerprint(record.suite, enc, sig),
      created_at: record.createdAt,
    };
  }

  async function preferredSuite() {
    if (!subtle) throw new Error('This browser does not support the Web Crypto API.');
    try {
      await subtle.generateKey({ name: 'Ed25519' }, false, ['sign', 'verify']);
      await subtle.generateKey({ name: 'X25519' }, false, ['deriveBits']);
      return SUITE_25519;
    } catch (_) {
      return SUITE_P256; // older browsers: same protocol on the P-256 curve
    }
  }

  async function generate(userId) {
    const suite = await preferredSuite();
    const alg = algorithms(suite);
    const enc = await subtle.generateKey(alg.enc, false, ['deriveBits']);
    const sig = await subtle.generateKey(alg.sig, false, ['sign', 'verify']);
    if (enc.privateKey.extractable || sig.privateKey.extractable) {
      throw new Error('private keys must not be extractable');
    }
    const record = { suite, enc, sig, createdAt: new Date().toISOString() };
    await withStore('readwrite', (store) => store.put(record, userId));
    return describe(record);
  }

  async function load(userId) {
    const record = await withStore('readonly', (store) => store.get(userId));
    return record ? describe(record) : null;
  }

  async function sign(userId, messageB64) {
    const record = await withStore('readonly', (store) => store.get(userId));
    if (!record) throw new Error('no device key on this browser');
    const signature = await subtle.sign(algorithms(record.suite).sign, record.sig.privateKey, fromB64url(messageB64));
    return b64url(signature); // Ed25519: 64 bytes; ECDSA P-256: raw r||s, 64 bytes
  }

  async function remove(userId) {
    await withStore('readwrite', (store) => store.delete(userId));
  }

  async function fingerprintOf(suite, encB64, sigB64) {
    return fingerprint(suite, fromB64url(encB64), fromB64url(sigB64));
  }

  async function nonExtractable(userId) {
    const record = await withStore('readonly', (store) => store.get(userId));
    return !!record && !record.enc.privateKey.extractable && !record.sig.privateKey.extractable;
  }

  globalThis.tjKeys = Object.freeze({ generate, load, sign, remove, fingerprintOf, nonExtractable, preferredSuite });
})();
