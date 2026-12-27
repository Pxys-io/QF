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
    raw = os.environ.get('QF_PACKS')
    if raw is None:
        names = ['core_platform', 'healthcare']
        try:
            from hms.services.qf_packs import enabled_pack_names, read_lockfile, runtime_root
            lock = read_lockfile(runtime_root())
            if lock.get('packs'):
                locked_enabled = [name for name, entry in lock['packs'].items()
                                  if entry.get('enabled', True)]
                if locked_enabled:
                    names = locked_enabled
        except Exception:
            pass
    else:
        names = [name.strip() for name in raw.split(',') if name.strip()]
        try:
            from hms.services.qf_packs import read_lockfile, runtime_root
            lock = read_lockfile(runtime_root())
            for name, entry in (lock.get('packs') or {}).items():
                if entry.get('enabled', True) and name not in names:
                    names.append(name)
        except Exception:
            pass
    result = []
    for name in names:
        try:
            from hms.services.qf_packs import is_pack_enabled
            if not is_pack_enabled(name):
                LOGGER.info('QF connector pack %r is disabled by the lockfile', name)
                continue
        except Exception:
            pass
        result.append(name)
    return result


def load_packs(names: list[str] | None = None) -> list[str]:
    global _LOADING
    if _LOADING:
        return []
    _LOADING = True
    """Import and register the configured connector packs.

    A pack module exposes ``register()``. Missing packs are logged and skipped so
    the core can boot without an optional vertical.
    """
    # Installed packs live under <QF_ROOT>/packs; make that namespace visible
    # to the import machinery in addition to bundled repository packs.
    try:
        import sys
        from pathlib import Path
        from hms.services.qf_packs import runtime_root
        installed_packs = runtime_root() / 'packs'
        if installed_packs.is_dir():
            import packs as packs_package
            value = str(installed_packs)
            if value not in sys.path:
                sys.path.append(value)
            paths = getattr(packs_package, '__path__', None)
            if paths is not None:
                if value in paths:
                    paths.remove(value)
                paths.insert(0, value)
                importlib.invalidate_caches()
    except Exception:
        pass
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
