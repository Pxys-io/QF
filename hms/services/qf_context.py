"""Registry for optional page-context providers supplied by connector packs."""
from __future__ import annotations

PROVIDERS: dict[str, object] = {}


def register_provider(name: str, func) -> None:
    PROVIDERS[name] = func


def get_provider(name: str):
    return PROVIDERS.get(name)
