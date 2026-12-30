"""Pluggable storage adapters for the local-first storage layer.

The default adapter is the local filesystem. S3-compatible adapters (MinIO,
AWS, R2, ...) and an in-memory test adapter are provided. All adapters
implement :class:`StorageAdapter`.
"""
from hms.services.storage_adapters.interface import StorageAdapter  # noqa: F401
from hms.services.storage_adapters.local import LocalStorageAdapter  # noqa: F401
from hms.services.storage_adapters.memory import InMemoryStorageAdapter  # noqa: F401
from hms.services.storage_adapters.s3 import S3StorageAdapter  # noqa: F401
from hms.services.storage_adapters.manager import StorageManager, get_storage, get_storage_manager  # noqa: F401

__all__ = [
    'StorageAdapter', 'LocalStorageAdapter', 'InMemoryStorageAdapter',
    'S3StorageAdapter', 'StorageManager', 'get_storage', 'get_storage_manager',
]