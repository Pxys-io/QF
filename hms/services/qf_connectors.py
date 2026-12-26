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


def configured_packs() -> list[str]:
    raw = os.environ.get('QF_PACKS', 'core_platform,healthcare')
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
