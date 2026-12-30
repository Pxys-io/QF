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
from pathlib import Path

import yaml

LOGGER = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[2]
_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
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
            packs = list(locked)
        else:
            raw = 'core_platform,healthcare'
    if raw is not None:
        packs = [name.strip() for name in raw.split(',') if name.strip()]
    if 'healthcare' in packs and 'core_platform' not in packs:
        # The healthcare vertical depends on the generic platform connector,
        # pages, navigation and shared definitions. Normalise legacy
        # ``QF_PACKS=healthcare`` to the documented pair.
        packs.insert(0, 'core_platform')
    return packs


# ---------------------------------------------------------------------------
# Project manifest mapping for pack-owned runtime resources (pages/navigation)
# ---------------------------------------------------------------------------

def project_manifest_path() -> Path | None:
    """Resolve the active project's ``qf/db/manifest.yaml``.

    ``QF_DB_MANIFEST`` wins, then ``QF_DB_DIR``, then ``QF_APP_DIR`` and
    finally the repository's own manifest. Standalone projects that only
    provide ``QF_PAGES_DIR`` do not need a manifest for page loading.
    """
    raw = os.environ.get('QF_DB_MANIFEST')
    if raw:
        return Path(raw).resolve()
    db_dir = os.environ.get('QF_DB_DIR')
    if db_dir:
        return (Path(db_dir).resolve() / 'manifest.yaml')
    app_dir = os.environ.get('QF_APP_DIR')
    if app_dir:
        app = Path(app_dir).resolve()
        for candidate in (app / 'db' / 'manifest.yaml',
                          app / 'qf' / 'db' / 'manifest.yaml'):
            if candidate.is_file():
                return candidate
        return app / 'db' / 'manifest.yaml'
    candidate = ROOT / 'qf' / 'db' / 'manifest.yaml'
    return candidate if candidate.is_file() else None


def _root_for_manifest(manifest_path: Path) -> Path:
    path = Path(manifest_path).resolve()
    if path.parent.name == 'db' and path.parent.parent.name == 'qf':
        return path.parent.parent.parent
    return path.parent


def load_project_manifest() -> dict:
    path = project_manifest_path()
    if path is None or not path.is_file():
        return {}
    try:
        with path.open(encoding='utf-8') as handle:
            data = yaml.load(handle, Loader=_YAML_LOADER) or {}
    except (OSError, yaml.YAMLError) as exc:
        LOGGER.warning('QF project manifest %s could not be read: %s', path, exc)
        return {}
    return data if isinstance(data, dict) else {}


def project_root() -> Path:
    path = project_manifest_path()
    return _root_for_manifest(path) if path is not None else ROOT


def page_pack_specs() -> dict:
    """Return the manifest's ``pages.packs`` mapping (pack -> resources)."""
    manifest = load_project_manifest()
    pages = manifest.get('pages') or {}
    if not isinstance(pages, dict):
        return {}
    packs = pages.get('packs') or {}
    return packs if isinstance(packs, dict) else {}


def pack_asset_paths(kind: str, names: list[str] | None = None) -> list[Path]:
    """Resolve pack-owned runtime resources in configured pack order.

    ``kind`` is ``'pages'`` (manifest key ``dir``) or ``'navigation'``
    (manifest key ``navigation``). Only paths that exist are returned, and
    duplicate directories are de-duplicated while preserving order.
    """
    key = 'dir' if kind == 'pages' else kind
    specs = page_pack_specs()
    root = project_root()
    result: list[Path] = []
    seen: set[Path] = set()
    for name in (names if names is not None else configured_packs()):
        spec = specs.get(name)
        if spec is None:
            continue
        if isinstance(spec, str):
            value = spec if kind == 'pages' else None
        elif isinstance(spec, dict):
            value = spec.get(key)
        else:
            value = None
        if not value:
            continue
        path = (root / value).resolve()
        if path in seen or not path.exists():
            continue
        seen.add(path)
        result.append(path)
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
