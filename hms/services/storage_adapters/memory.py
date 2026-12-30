"""In-memory storage adapter (tests)."""
from __future__ import annotations

import io
import mimetypes
from typing import Any

from hms.services.storage_adapters.interface import StorageAdapter, safe_key


class InMemoryStorageAdapter(StorageAdapter):
    name = 'memory'

    def __init__(self):
        self._store: dict[str, bytes] = {}
        self._meta: dict[str, dict] = {}

    def put(self, key, data, *, content_type=None, metadata=None):
        key = safe_key(key)
        if hasattr(data, 'read'):
            data = data.read()
        if isinstance(data, str):
            data = data.encode()
        data = bytes(data)
        self._store[key] = data
        ct = content_type or (mimetypes.guess_type(key)[0] or 'application/octet-stream')
        self._meta[key] = {'content_type': ct, 'metadata': metadata or {}}
        return {'key': key, 'size': len(data), 'content_type': ct, 'backend': self.name}

    def get(self, key):
        key = safe_key(key)
        if key not in self._store:
            raise KeyError(key)
        return self._store[key]

    def delete(self, key):
        key = safe_key(key)
        if key in self._store:
            del self._store[key]
            self._meta.pop(key, None)
            return True
        return False

    def exists(self, key):
        try:
            return safe_key(key) in self._store
        except Exception:
            return False

    def list(self, prefix=''):
        return sorted(k for k in self._store if k.startswith(prefix))

    def checksum(self, key, algorithm='sha256'):
        import hashlib
        h = hashlib.new(algorithm)
        h.update(self.get(key))
        return h.hexdigest()

    def content_type(self, key):
        try:
            return self._meta[safe_key(key)].get('content_type')
        except Exception:
            return mimetypes.guess_type(key)[0]

    def url(self, key, *, expires=None):
        return f'memory://{key}'

    def stream(self, key):
        return io.BytesIO(self.get(key))

    def clear(self):
        self._store.clear()
        self._meta.clear()
