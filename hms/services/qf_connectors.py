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
import sys
from pathlib import Path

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
    try:
        # Project-local installed packs live under <project>/packs/<name>.
        # Extend the existing ``packs`` package search path with each project's
        # packs directory instead of inserting the project root on sys.path:
        # that keeps the repository's packs package (and shared modules such as
        # packs.core_platform.widgets) importable even when a project only
        # installs a subset of packs.
        repo_root = str(Path(__file__).resolve().parents[2])
        if repo_root not in sys.path:
            sys.path.append(repo_root)
        try:
            import packs as packs_pkg
        except Exception:
            packs_pkg = None
        if packs_pkg is not None:
            for env_key in ('QF_PROJECT_DIR', 'QF_APP_DIR', 'QF_DB_DIR'):
                value = os.environ.get(env_key)
                if not value:
                    continue
                root = Path(value).resolve()
                if env_key == 'QF_APP_DIR' and root.name == 'qf':
                    root = root.parent
                if env_key == 'QF_DB_DIR':
                    if root.name == 'db' and root.parent.name == 'qf':
                        root = root.parent.parent
                    else:
                        root = root.parent
                project_packs = root / 'packs'
                if project_packs.is_dir():
                    path_str = str(project_packs)
                    if path_str not in packs_pkg.__path__:
                        packs_pkg.__path__.append(path_str)
                        importlib.invalidate_caches()
        for name in (names if names is not None else configured_packs()):
            if name in LOADED_PACKS:
                loaded.append(name)
                continue
            try:
                module = importlib.import_module(f'packs.{name}.connectors')
            except ModuleNotFoundError as exc:
                LOGGER.warning('QF connector pack %r is not installed: %s', name, exc)
                continue
            except Exception as exc:  # a broken connector must not wedge loading
                LOGGER.warning('QF connector pack %r failed to import: %s', name, exc)
                continue
            register = getattr(module, 'register', None)
            if register is None:
                LOGGER.warning('QF connector pack %r has no register()', name)
                continue
            try:
                register()
            except Exception as exc:
                LOGGER.warning('QF connector pack %r failed to register: %s', name, exc)
                continue
            LOADED_PACKS[name] = module
            loaded.append(name)
            LOGGER.info('QF connector pack loaded: %s', name)
    finally:
        _LOADING = False
    return loaded
