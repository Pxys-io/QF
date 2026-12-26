"""External connector-pack loader.

The QF core contains only the runtime, auth, I/O and the API surface. Vertical
or job-specific modules live in ``packs/<name>/connectors`` and are imported
only when the pack is enabled with ``QF_PACKS`` (comma-separated). A pack
connector is an external adapter: it is allowed to be Python, but the core must
boot and serve its generic pages without it.

Packs also own QF page definitions and navigation fragments. The page loader
and navigation loader discover them from enabled packs in pack order. When
``QF_PAGES_DIR`` / ``QF_NAVIGATION`` is explicitly set, that explicit source
wins so standalone projects keep full control.
"""
from __future__ import annotations

import importlib
import logging
import os
from pathlib import Path

import yaml

LOGGER = logging.getLogger(__name__)
LOADED_PACKS: dict[str, object] = {}
_LOADING = False
ROOT = Path(__file__).resolve().parents[2]


def configured_packs() -> list[str]:
    raw = os.environ.get('QF_PACKS', 'core_platform,healthcare')
    return [name.strip() for name in raw.split(',') if name.strip()]


def pack_manifest(name: str) -> dict:
    path = ROOT / 'packs' / name / 'pack.yaml'
    if not path.is_file():
        return {'name': name}
    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    except Exception:
        LOGGER.warning('QF pack manifest unreadable: %s', path)
        return {'name': name}
    return data if isinstance(data, dict) else {'name': name}


def pack_page_dirs(names: list[str] | None = None) -> list[str]:
    """Page definition directories contributed by enabled packs, in order."""
    dirs = []
    for name in (names if names is not None else configured_packs()):
        manifest = pack_manifest(name)
        pages = manifest.get('pages', 'pages')
        if not pages:
            continue
        candidate = ROOT / 'packs' / name / str(pages)
        if candidate.is_dir():
            dirs.append(str(candidate))
    return dirs


def pack_navigation_files(names: list[str] | None = None) -> list[Path]:
    """Navigation fragment files contributed by enabled packs, in order."""
    files = []
    for name in (names if names is not None else configured_packs()):
        manifest = pack_manifest(name)
        nav = manifest.get('navigation', 'navigation.yaml')
        if not nav:
            continue
        candidate = ROOT / 'packs' / name / str(nav)
        if candidate.is_file():
            files.append(candidate)
    return files


def load_packs(names: list[str] | None = None) -> list[str]:
    """Import and register the configured connector packs.

    A pack module exposes ``register()``. Missing packs are logged and skipped so
    the core can boot without an optional vertical.
    """
    global _LOADING
    if _LOADING:
        return []
    _LOADING = True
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
