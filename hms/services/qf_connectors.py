"""External connector-pack loader.

The QF core contains only the runtime, auth, I/O and the API surface. Vertical
or job-specific modules live in ``packs/<name>/connectors`` and are imported
only when the pack is enabled with ``QF_PACKS`` (comma-separated). A pack
connector is an external adapter: it is allowed to be Python, but the core must
boot and serve its generic pages without it.
"""
from __future__ import annotations

import importlib
import logging
import os

LOGGER = logging.getLogger(__name__)
LOADED_PACKS: dict[str, object] = {}
_LOADING = False


def _lockfile_enabled_packs() -> list[str]:
    # Optional runtime integration: if a project lockfile exists, it can
    # declare enabled packs. This is used only when QF_PACKS is not set.
    root = os.environ.get('QF_PROJECT_ROOT') or os.getcwd()
    lock_path = os.path.join(root, 'qf', 'packs.lock.yaml')
    if not os.path.exists(lock_path):
        return []
    try:
        import yaml
        data = yaml.safe_load(open(lock_path, encoding='utf-8')) or {}
        packs = (data.get('packs') or {})
        if not isinstance(packs, dict):
            return []
        out = []
        for name, entry in packs.items():
            if not isinstance(name, str) or not isinstance(entry, dict):
                continue
            if entry.get('enabled', True) is False:
                continue
            out.append(name)
        return out
    except Exception:
        return []


def configured_packs() -> list[str]:
    raw = os.environ.get('QF_PACKS')
    if raw is None:
        locked = _lockfile_enabled_packs()
        if locked:
            return locked
        raw = 'core_platform,healthcare'
    return [name.strip() for name in raw.split(',') if name.strip()]


def load_packs(names: list[str] | None = None) -> list[str]:
    global _LOADING
    if _LOADING:
        return []
    _LOADING = True
    """Import and register the configured connector packs.

    A pack module exposes ``register()``. Missing packs are logged and skipped so
    the core can boot without an optional vertical.
    """
    loaded = []
    for name in (names if names is not None else configured_packs()):
        try:
            module = importlib.import_module(f'packs.{name}.connectors')
        except ModuleNotFoundError as exc:
            LOGGER.warning('QF connector pack %r is not installed: %s', name, exc)
            continue
        register = getattr(module, 'register', None)
        if register is None:
            LOGGER.warning('QF connector pack %r has no register()', name)
            continue
        register()
        LOADED_PACKS[name] = module
        loaded.append(name)
        LOGGER.info('QF connector pack loaded: %s', name)
    _LOADING = False
    return loaded
