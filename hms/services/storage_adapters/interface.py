"""Storage adapter contract (interface).

All storage backends implement this contract so features can swap adapters
without code changes.
"""
from __future__ import annotations

import hashlib
import io
from abc import ABC, abstractmethod
from typing import Any, BinaryIO, Iterable


class StorageError(Exception):
    pass


class StorageAdapter(ABC):
    """Abstract storage backend."""

    name: str = 'base'

    # ---- core operations -------------------------------------------------
    @abstractmethod
    def put(self, key: str, data: Any, *, content_type: str | None = None,
            metadata: dict | None = None) -> dict:
        """Store bytes/stream under ``key``. Return a result dict."""

    @abstractmethod
    def get(self, key: str) -> bytes:
        """Return the raw bytes for ``key``."""

    @abstractmethod
    def delete(self, key: str) -> bool:
        """Delete ``key``. Return True if removed."""

    @abstractmethod
    def exists(self, key: str) -> bool:
        """Return True if ``key`` exists."""

    def list(self, prefix: str = '') -> list[str]:
        """List keys under ``prefix``."""
        return []

    def size(self, key: str) -> int:
        try:
            return len(self.get(key))
        except Exception:
            return 0

    def checksum(self, key: str, algorithm: str = 'sha256') -> str:
        h = hashlib.new(algorithm)
        h.update(self.get(key))
        return h.hexdigest()

    def url(self, key: str, *, expires: int | None = None) -> str:
        """Return a (possibly signed/expiring) URL for ``key``."""
        return key

    def stream(self, key: str):
        return io.BytesIO(self.get(key))

    def copy_to(self, target: 'StorageAdapter', key: str,
                target_key: str | None = None) -> dict:
        target_key = target_key or key
        data = self.get(key)
        ct = None
        try:
            ct = self.content_type(key)
        except Exception:
            ct = None
        return target.put(target_key, data, content_type=ct)

    def content_type(self, key: str) -> str | None:
        return None

    # ---- aliases for compatibility --------------------------------------
    def save(self, *a, **kw):
        return self.put(*a, **kw)

    def store(self, *a, **kw):
        return self.put(*a, **kw)

    def upload(self, *a, **kw):
        return self.put(*a, **kw)

    def read(self, *a, **kw):
        return self.get(*a, **kw)

    def open(self, *a, **kw):
        return self.stream(*a, **kw)

    def remove(self, *a, **kw):
        return self.delete(*a, **kw)

    def has(self, *a, **kw):
        return self.exists(*a, **kw)

    def get_url(self, *a, **kw):
        return self.url(*a, **kw)

    def signed_url(self, *a, **kw):
        return self.url(*a, **kw)

    def download_url(self, *a, **kw):
        return self.url(*a, **kw)

    def hash(self, *a, **kw):
        return self.checksum(*a, **kw)

    def sha256(self, key: str) -> str:
        return self.checksum(key, 'sha256')


class StorageResult(dict):
    pass


def is_safe_key(key: str) -> bool:
    if not key or not isinstance(key, str):
        return False
    if key.startswith('/') or key.startswith('\\'):
        return False
    # reject traversal
    parts = key.replace('\\', '/').split('/')
    for part in parts:
        if part in ('', '.', '..'):
            return False
    return True


def safe_key(key: str) -> str:
    if not is_safe_key(key):
        raise ValueError('Unsafe storage key')
    return key.replace('\\', '/')
