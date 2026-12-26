"""Registry for optional QF query seeders supplied by connector packs."""
from __future__ import annotations

SEEDERS: dict[str, object] = {}


def register_seeder(name: str, func) -> None:
    SEEDERS[name] = func


def run_seeder(name: str):
    func = SEEDERS.get(name)
    return func() if func else None
