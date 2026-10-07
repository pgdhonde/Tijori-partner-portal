// Tijori partner device keys (T-066, design §8.3, §8.11). Self-hosted, no dependencies, no eval.
//
// Each device holds two key pairs per user: an encryption key (X25519, or P-256 where the browser
// lacks X25519) and a signing key (Ed25519, or ECDSA P-256). Private keys are generated with
// extractable = false and stored as CryptoKey objects in IndexedDB: JavaScript on this origin can
// *use* them, but nothing can read their bytes, and they never leave the browser. Only public keys
// (raw encoding, base64url) and signatures are handed to Dart and the server.
//
// It also opens shares (M4): HPKE base-mode unwrap and AES-256-GCM decryption, implemented on
// WebCrypto so the private key is used in place and the data key never leaves this file.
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

  // ---------------------------------------------------------------- share decryption (T-102)
  //
  // HPKE base mode (RFC 9180) open, on WebCrypto primitives only: the device's private key stays a
  // non-extractable CryptoKey (deriveBits), the unwrapped data key is imported non-extractable and
  // never returned. Suites (design §8.2): DHKEM(X25519|P-256, HKDF-SHA256), HKDF-SHA256, AES-256-GCM.

  const KEM_IDS = { [SUITE_25519]: 0x0020, [SUITE_P256]: 0x0010 };
  const utf8 = (s) => new TextEncoder().encode(s);

  function concat(...parts) {
    const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
    let at = 0;
    for (const p of parts) {
      out.set(p, at);
      at += p.length;
    }
    return out;
  }

  const i2osp = (value, length) => {
    const out = new Uint8Array(length);
    for (let i = length - 1, v = value; i >= 0; i--, v >>>= 8) out[i] = v & 0xff;
    return out;
  };

  async function hmac(key, data) {
    const k = await subtle.importKey('raw', key.length ? key : new Uint8Array(32), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
    return new Uint8Array(await subtle.sign('HMAC', k, data));
  }

  async function labeledExtract(suiteId, salt, label, ikm) {
    return hmac(salt, concat(utf8('HPKE-v1'), suiteId, utf8(label), ikm));
  }

  async function labeledExpand(suiteId, prk, label, info, length) {
    // L <= 32 here (key 32, nonce 12, secret 32): HKDF-Expand needs a single block.
    const block = await hmac(prk, concat(i2osp(length, 2), utf8('HPKE-v1'), suiteId, utf8(label), info, new Uint8Array([1])));
    return block.slice(0, length);
  }

  async function hpkeOpen(record, enc, ciphertext, info, aad) {
    const kemId = KEM_IDS[record.suite];
    if (!kemId) throw new Error('unsupported suite');
    const kemSuite = concat(utf8('KEM'), i2osp(kemId, 2));
    const pkE = await subtle.importKey('raw', enc, algorithms(record.suite).enc, true, []);
    const dh = new Uint8Array(await subtle.deriveBits({ ...algorithms(record.suite).enc, public: pkE }, record.enc.privateKey, 256));
    const pkRm = await exportPublic(record.enc.publicKey);
    const eaePrk = await labeledExtract(kemSuite, new Uint8Array(0), 'eae_prk', dh);
    const shared = await labeledExpand(kemSuite, eaePrk, 'shared_secret', concat(enc, pkRm), 32);

    const suiteId = concat(utf8('HPKE'), i2osp(kemId, 2), i2osp(0x0001, 2), i2osp(0x0002, 2));
    const pskIdHash = await labeledExtract(suiteId, new Uint8Array(0), 'psk_id_hash', new Uint8Array(0));
    const infoHash = await labeledExtract(suiteId, new Uint8Array(0), 'info_hash', info);
    const context = concat(new Uint8Array([0]), pskIdHash, infoHash);
    const secret = await labeledExtract(suiteId, shared, 'secret', new Uint8Array(0));
    const key = await labeledExpand(suiteId, secret, 'key', context, 32);
    const nonce = await labeledExpand(suiteId, secret, 'base_nonce', context, 12); // sequence 0
    const aeadKey = await subtle.importKey('raw', key, { name: 'AES-GCM' }, false, ['decrypt']);
    return new Uint8Array(await subtle.decrypt({ name: 'AES-GCM', iv: nonce, additionalData: aad }, aeadKey, ciphertext));
  }

  // wrapped: {suite, hpke_enc, wrapped_dek, hpke_info, aad} from GET /partner/shares/{id}/key;
  // content: {nonce, aad, ciphertext} with aad the canonical content AAD (design §8.4), all base64url.
  // Returns the plaintext as base64url. Throws on any mismatch (wrong key, tampered data, wrong AAD).
  async function decryptShare(userId, wrapped, content) {
    const record = await withStore('readonly', (store) => store.get(userId));
    if (!record) throw new Error('no device key on this browser');
    if (record.suite !== wrapped.suite) throw new Error('this share was wrapped for another kind of key');
    let dekBytes = await hpkeOpen(
      record,
      fromB64url(wrapped.hpke_enc),
      fromB64url(wrapped.wrapped_dek),
      fromB64url(wrapped.hpke_info),
      utf8(wrapped.aad),
    );
    const dek = await subtle.importKey('raw', dekBytes, { name: 'AES-GCM' }, false, ['decrypt']);
    dekBytes.fill(0);
    dekBytes = null;
    const plaintext = await subtle.decrypt(
      { name: 'AES-GCM', iv: fromB64url(content.nonce), additionalData: fromB64url(content.aad) },
      dek,
      fromB64url(content.ciphertext),
    );
    return b64url(plaintext);
  }

  // Signature check with a public key the caller verified out of band (manifest issuer key).
  async function verify(suite, sigPublicB64, messageB64, signatureB64) {
    const alg = algorithms(suite);
    const key = await subtle.importKey('raw', fromB64url(sigPublicB64), alg.sig, false, ['verify']);
    return subtle.verify(alg.sign, key, fromB64url(signatureB64), fromB64url(messageB64));
  }

  async function sha256Hex(b64) {
    const digest = new Uint8Array(await subtle.digest('SHA-256', fromB64url(b64)));
    return Array.from(digest, (b) => b.toString(16).padStart(2, '0')).join('');
  }

  globalThis.tjKeys = Object.freeze({
    generate,
    load,
    sign,
    remove,
    fingerprintOf,
    nonExtractable,
    preferredSuite,
    decryptShare,
    verify,
    sha256Hex,
  });
})();
