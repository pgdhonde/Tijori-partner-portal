// Minimal in-memory IndexedDB stand-in for running web/js/tj-keys.js under Node (tests only).
'use strict';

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

module.exports = { fakeIndexedDb };
