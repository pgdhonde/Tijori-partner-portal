// Cross-implementation check for web/js/tj-keys.js (T-066): run under Node 18+.
//
//   node test/js/interop_check.cjs > signed.json
//   (backend) python -m app.tools.verify_device_signatures signed.json
//
// Node has no IndexedDB, so a minimal in-memory stand-in is installed. The output contains only
// public keys, messages and signatures; private keys stay inside WebCrypto as in the browser.
'use strict';

const path = require('path');

globalThis.crypto = require('crypto').webcrypto;
globalThis.btoa = (s) => Buffer.from(s, 'binary').toString('base64');
globalThis.atob = (s) => Buffer.from(s, 'base64').toString('binary');

function fakeIndexedDb() {
  const stores = new Map();
  const later = (fn) => setTimeout(fn, 0);
  return {
    open() {
      const request = {};
      later(() => {
        const db = {
          createObjectStore: (name) => stores.set(name, new Map()),
          transaction(name) {
            const tx = {};
            const data = stores.get(name);
            tx.objectStore = () => ({
              put(value, key) {
                data.set(key, value);
                later(() => tx.oncomplete && tx.oncomplete());
                return {};
              },
              get(key) {
                const r = { result: data.get(key) };
                later(() => tx.oncomplete && tx.oncomplete());
                return r;
              },
              delete(key) {
                data.delete(key);
                later(() => tx.oncomplete && tx.oncomplete());
                return {};
              },
            });
            return tx;
          },
          close() {},
        };
        request.result = db;
        if (!stores.size && request.onupgradeneeded) request.onupgradeneeded();
        request.onsuccess();
      });
      return request;
    },
  };
}

async function signedSample(userId, forceP256) {
  const subtle = globalThis.crypto.subtle;
  const original = subtle.generateKey.bind(subtle);
  if (forceP256) {
    subtle.generateKey = (alg, ...rest) =>
      alg.name === 'Ed25519' || alg.name === 'X25519' ? Promise.reject(new Error('unsupported')) : original(alg, ...rest);
  }
  try {
    const key = await globalThis.tjKeys.generate(userId);
    const message = Buffer.from(`{"purpose":"tj-key-registration-v1","user_id":"${userId}"}`).toString('base64url');
    const signature = await globalThis.tjKeys.sign(userId, message);
    const nonExtractable = await globalThis.tjKeys.nonExtractable(userId);
    return { ...key, message, signature, non_extractable: nonExtractable };
  } finally {
    subtle.generateKey = original;
  }
}

(async () => {
  globalThis.indexedDB = fakeIndexedDb();
  require(path.join(__dirname, '..', '..', 'web', 'js', 'tj-keys.js'));
  const samples = [await signedSample('pus_a', false), await signedSample('pus_b', true)];
  process.stdout.write(JSON.stringify(samples, null, 2) + '\n');
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
