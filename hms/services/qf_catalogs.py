"""Catalog provider hook.

The generic catalog loader lives in the core_platform pack. The QF engine calls
this hook, which is a no-op when the pack is not installed.
"""
from __future__ import annotations

_PROVIDER = None


def register_catalogs(module) -> None:
    global _PROVIDER
    _PROVIDER = module


def ensure_catalogs():
    return _PROVIDER.ensure_catalogs() if _PROVIDER else None


def catalog_choices(spec):
    return _PROVIDER.catalog_choices(spec) if _PROVIDER else []


def get_int(key, default=None):
    return _PROVIDER.get_int(key, default) if _PROVIDER else default


def all_settings():
    return _PROVIDER.all_settings() if _PROVIDER else {}


def setting(key, default=None):
    return _PROVIDER.setting(key, default) if _PROVIDER else default
