"""Storage manager: registry + default adapter selection."""
from __future__ import annotations

import os
from typing import Any

from hms.services.storage_adapters.interface import StorageAdapter
from hms.services.storage_adapters.local import LocalStorageAdapter
from hms.services.storage_adapters.memory import InMemoryStorageAdapter
from hms.services.storage_adapters.s3 import S3StorageAdapter


class StorageManager:
    def __init__(self):
        self._adapters: dict[str, StorageAdapter] = {}
        self._default: str = 'local'
        # register defaults
        self.register('local', LocalStorageAdapter())
        self.register('memory', InMemoryStorageAdapter())
        # s3 only if configured
        s3 = S3StorageAdapter()
        if s3.is_configured():
            self.register('s3', s3)

    def register(self, name: str, adapter: StorageAdapter):
        self._adapters[name] = adapter
        return adapter

    def get(self, name: str | None = None) -> StorageAdapter:
        name = name or self._default
        if name not in self._adapters:
            # lazy create
            if name == 's3':
                a = S3StorageAdapter()
                self.register('s3', a)
            elif name == 'memory':
                a = InMemoryStorageAdapter()
                self.register('memory', a)
            elif name == 'local':
                a = LocalStorageAdapter()
                self.register('local', a)
            else:
                raise KeyError(name)
        return self._adapters[name]

    def default(self) -> StorageAdapter:
        return self.get(self._default)

    def set_default(self, name: str):
        if name not in self._adapters and name not in ('local', 'memory', 's3'):
            raise KeyError(name)
        self._default = name

    def names(self):
        return list(self._adapters.keys())

    def for_name(self, name):
        return self.get(name)


_manager: StorageManager | None = None


def get_storage_manager() -> StorageManager:
    global _manager
    if _manager is None:
        _manager = StorageManager()
    return _manager


def get_storage(name: str | None = None) -> StorageAdapter:
    return get_storage_manager().get(name)


# aliases
def get_adapter(name=None):
    return get_storage(name)


def default_storage():
    return get_storage_manager().default()
