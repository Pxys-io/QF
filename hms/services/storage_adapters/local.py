"""Local filesystem storage adapter (default, offline)."""
from __future__ import annotations

import os
import hashlib
import mimetypes
import uuid
from pathlib import Path
from typing import Any

from werkzeug.utils import secure_filename

from hms.services.storage_adapters.interface import StorageAdapter, is_safe_key, safe_key


class LocalStorageAdapter(StorageAdapter):
    name = 'local'

    def __init__(self, root: str | None = None, url_prefix: str = '/q/files'):
        self.root = Path(root or os.environ.get('UPLOAD_FOLDER', 'uploads')).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.url_prefix = url_prefix

    def _path(self, key: str) -> Path:
        key = safe_key(key)
        full = (self.root / key).resolve()
        # traversal protection
        try:
            full.relative_to(self.root)
        except ValueError:
            raise ValueError('Path traversal detected')
        return full

    def put(self, key, data, *, content_type=None, metadata=None):
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        if hasattr(data, 'read'):
            data = data.read()
        if isinstance(data, str):
            data = data.encode()
        with open(path, 'wb') as f:
            f.write(data)
        size = len(data) if isinstance(data, (bytes, bytearray)) else path.stat().st_size
        ct = content_type or (mimetypes.guess_type(key)[0] or 'application/octet-stream')
        return {'key': key, 'path': str(path), 'size': size, 'content_type': ct, 'backend': self.name}

    def get(self, key):
        path = self._path(key)
        if not path.exists():
            raise FileNotFoundError(key)
        return path.read_bytes()

    def delete(self, key):
        path = self._path(key)
        if path.exists():
            try:
                path.unlink()
                return True
            except OSError:
                return False
        return False

    def exists(self, key):
        try:
            return self._path(key).exists()
        except Exception:
            return False

    def list(self, prefix=''):
        base = self.root
        if prefix:
            base = self._path(prefix) if False else self.root / prefix.strip('/')
        results = []
        if not base.exists():
            return results
        for p in base.rglob('*'):
            if p.is_file():
                rel = str(p.relative_to(self.root)).replace(os.sep, '/')
                if not prefix or rel.startswith(prefix):
                    results.append(rel)
        return sorted(results)

    def checksum(self, key, algorithm='sha256'):
        h = hashlib.new(algorithm)
        path = self._path(key)
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(65536), b''):
                h.update(chunk)
        return h.hexdigest()

    def content_type(self, key):
        return mimetypes.guess_type(key)[0]

    def url(self, key, *, expires=None):
        return f'{self.url_prefix}/{key}'

    def stream(self, key):
        path = self._path(key)
        return open(path, 'rb')
