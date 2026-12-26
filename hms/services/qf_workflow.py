"""Workflow engine provider hook (core_platform pack)."""
from __future__ import annotations

_PROVIDER = None


def register_workflow(module) -> None:
    global _PROVIDER
    _PROVIDER = module


def __getattr__(name):
    if _PROVIDER is None:
        raise AttributeError(name)
    return getattr(_PROVIDER, name)
