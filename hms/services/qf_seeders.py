"""Registry for optional QF seeders and pack-owned seed profiles."""
from __future__ import annotations

SEEDERS: dict[str, object] = {}
SEED_PROFILES: dict[str, object] = {}


def register_seeder(name: str, func) -> None:
    SEEDERS[name] = func


def run_seeder(name: str):
    func = SEEDERS.get(name)
    return func() if func else None


def register_seed_profile(name: str, func) -> None:
    """Register a demo/baseline seed profile supplied by a connector pack."""
    SEED_PROFILES[name] = func


def seed_profiles() -> list[str]:
    return sorted(SEED_PROFILES)


def run_seed_profile(name: str):
    func = SEED_PROFILES.get(name)
    return func() if func else None
