"""Versioned connector/capability plugin runtime (issue #58, P1.22).

A plugin is a directory containing ``qf-plugin.yaml`` and a Python entrypoint.
The manifest declares the plugin identity, QF compatibility range, dependencies,
declared permissions, config schema/values, and every query/command/service/
connector/seeder/model the entrypoint provides.  The runtime discovers, loads,
enables, disables and invokes plugins atomically; a failed load leaves no
capability, model, seeder or wrapper registered.

Public compatibility surface for plugin authors lives in
:mod:`hms.services.qf_plugin_sdk`.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import inspect
import json
import logging
import os
import re
import shutil
import signal
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import yaml

from hms.services.qf_plugin_sdk import (
    API_VERSION,
    Plugin,
    PluginCompatibilityError,
    PluginConfigError,
    PluginConflictError,
    PluginDependencyError,
    PluginDisabledError,
    PluginDiscoveryError,
    PluginError,
    PluginExecutionError,
    PluginLoadError,
    PluginManifestError,
    PluginNotFoundError,
    PluginPermissionError,
    PluginSecurityError,
    PluginTimeoutError,
    PluginValidationError,
    PluginVersionError,
    validate_payload,
    validate_schema_definition,
)

LOGGER = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
MANIFEST_NAMES = ('qf-plugin.yaml', 'qf-plugin.yml')
DEFAULT_QF_COMPAT = '>=1.1,<2.0'
DEFAULT_TIMEOUT = 30.0
MAX_TIMEOUT = 300.0

NAME_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_-]{0,63}$')
CAPABILITY_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_.-]{0,127}$')
VERSION_RE = re.compile(
    r'^[0-9]+\.[0-9]+(?:\.[0-9]+)?(?:[A-Za-z0-9._-]{0,32})?$')
SEGMENT_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
SECRET_RE = re.compile(r'\$\{(env|secret):([A-Za-z_][A-Za-z0-9_]*)\}')
EXACT_SECRET_RE = re.compile(r'^(?:(env|secret):([A-Za-z_][A-Za-z0-9_]*)|\$\{(env|secret):([A-Za-z_][A-Za-z0-9_]*)\})$')

MANIFEST_KEYS = {
    'name', 'version', 'qf', 'api_version', 'sdk_version', 'entrypoint',
    'description', 'author', 'license', 'homepage', 'enabled',
    'dependencies', 'permissions', 'queries', 'commands', 'services',
    'connectors', 'seeders', 'models', 'config', 'config_schema',
    'config_defaults', 'timeout', 'metadata',
}
CAPABILITY_KEYS = {
    'description', 'input', 'output', 'schema', 'request', 'response',
    'permission', 'permissions', 'all_permissions', 'any_permissions',
    'timeout', 'version',
}

# ---------------------------------------------------------------------------
# Runtime registries (module-level, process local)
# ---------------------------------------------------------------------------

PLUGINS: dict[str, 'PluginHandle'] = {}
CAPABILITIES: dict[tuple[str, str], 'CapabilityRecord'] = {}
OWNERS: dict[tuple[str, str], str] = {}
HOOKS: dict[str, list[Callable[[dict], None]]] = {
    'lifecycle': [], 'before_call': [], 'after_call': [], 'error': [],
    'audit': [],
}
_LOAD_LOCK = threading.RLock()
_LOADED_ENV_SIGNATURE: tuple | None = None


@dataclass
class CapabilityRecord:
    kind: str
    name: str
    plugin: str
    handler: Callable
    meta: dict
    version: str
    permission: Any = None
    all_permissions: Any = None
    input_schema: Any = None
    output_schema: Any = None
    timeout: float | None = None
    description: str = ''

    def manifest_meta(self) -> dict:
        return {
            'kind': self.kind,
            'name': self.name,
            'plugin': self.plugin,
            'version': self.version,
            'description': self.description,
            'permission': self.permission,
            'timeout': self.timeout,
        }


@dataclass
class PluginHandle:
    name: str
    version: str
    path: Path
    manifest: dict
    instance: Any = None
    config: dict = field(default_factory=dict)
    capabilities: dict[str, CapabilityRecord] = field(default_factory=dict)
    services: dict[str, Callable] = field(default_factory=dict)
    connectors: dict[str, Any] = field(default_factory=dict)
    seeders: dict[str, Callable] = field(default_factory=dict)
    models: dict[str, Any] = field(default_factory=dict)
    newly_loaded: bool = False
    enabled: bool = True
    module_names: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------

def _read_yaml(path: Path, *, missing_ok: bool = False) -> dict:
    try:
        text = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        if missing_ok:
            return {}
        raise PluginManifestError(f'Manifest not found: {path}') from None
    except OSError as exc:
        raise PluginManifestError(f'Cannot read {path}: {exc}') from exc
    try:
        data = yaml.safe_load(text)
    except Exception as exc:
        raise PluginManifestError(f'Invalid YAML in {path}: {exc}') from exc
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise PluginManifestError(f'YAML root must be a mapping: {path}')
    return data


def _write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(
        yaml.safe_dump(data, sort_keys=False, allow_unicode=False, width=100),
        encoding='utf-8')
    os.replace(tmp, path)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(65536), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_join(root: Path, rel: str, *, purpose: str = 'path') -> Path:
    """Resolve *rel* under *root*, rejecting traversal, absolute paths and symlinks."""
    if not isinstance(rel, str) or not rel.strip():
        raise PluginSecurityError(f'Invalid empty {purpose}.')
    if '\x00' in rel or '\\' in rel:
        raise PluginSecurityError(f'Invalid {purpose}: {rel!r}')
    raw = Path(rel)
    if raw.is_absolute():
        raise PluginSecurityError(f'Absolute {purpose} is not allowed: {rel!r}')
    parts = raw.parts
    if not parts or any(part in ('', '.', '..') for part in parts):
        raise PluginSecurityError(
            f'Path traversal in {purpose} is not allowed: {rel!r}')
    root_resolved = root.resolve()
    cur = root_resolved
    for part in parts:
        cur = cur / part
        if cur.exists() and cur.is_symlink():
            real = cur.resolve(strict=True)
            try:
                real.relative_to(root_resolved)
            except ValueError:
                raise PluginSecurityError(
                    f'Symlink escapes plugin root for {purpose}: {rel!r}') from None
    candidate = (root_resolved / raw).resolve(strict=False)
    try:
        candidate.relative_to(root_resolved)
    except ValueError:
        raise PluginSecurityError(
            f'{purpose} escapes plugin root: {rel!r}') from None
    return candidate


def _normalize_string_list(value: Any, *, key: str,
                          mapping_keys: bool = False) -> list[str]:
    if value is None:
        return []
    if mapping_keys and isinstance(value, dict):
        items = list(value.keys())
    elif isinstance(value, list):
        items = value
    else:
        raise PluginManifestError(f'{key} must be a list of strings.')
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, str) or not item.strip():
            raise PluginManifestError(f'{key} entries must be non-empty strings.')
        name = item.strip()
        if not CAPABILITY_RE.fullmatch(name):
            raise PluginManifestError(
                f'{key} contains invalid name {name!r}.')
        if name not in seen:
            seen.add(name)
            out.append(name)
    return out


def _permission_names(spec: Any, *, path: str) -> list[str]:
    if not spec:
        return []
    if isinstance(spec, str):
        names = [spec]
    elif isinstance(spec, list):
        names = []
        for item in spec:
            if not isinstance(item, str) or not item.strip():
                raise PluginManifestError(
                    f'{path} must contain non-empty permission strings.')
            names.append(item.strip())
    elif isinstance(spec, dict):
        names = []
        for key in ('any', 'all'):
            if key in spec:
                names.extend(_permission_names(spec[key], path=f'{path}.{key}'))
        for key, value in spec.items():
            if key in ('any', 'all'):
                continue
            if not isinstance(key, str) or not key.strip():
                raise PluginManifestError(
                    f'{path} permission keys must be non-empty strings.')
            if value:
                names.append(key.strip())
    else:
        raise PluginManifestError(
            f'{path} must be a permission string, list or mapping.')
    return list(dict.fromkeys(names))


def _normalize_dependencies(value: Any) -> dict[str, str]:
    if value is None:
        return {}
    if isinstance(value, list):
        deps = {}
        for item in value:
            if not isinstance(item, str) or not item.strip():
                raise PluginManifestError(
                    'dependencies list entries must be non-empty strings.')
            deps[item.strip()] = '*'
        value = deps
    if not isinstance(value, dict):
        raise PluginManifestError('dependencies must be a mapping.')
    out: dict[str, str] = {}
    for name, spec in value.items():
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise PluginManifestError(
                f'dependencies contains invalid plugin name {name!r}.')
        if not isinstance(spec, str) or not spec.strip():
            raise PluginManifestError(
                f'dependency {name!r} must have a version constraint string.')
        try:
            from hms.services.qf_packs import version_satisfies
            version_satisfies('1.0.0', spec)
        except Exception as exc:
            raise PluginManifestError(
                f'dependency {name!r} has invalid version constraint '
                f'{spec!r}: {exc}') from exc
        out[name] = spec.strip()
    return out


def _normalize_capabilities(kind: str, value: Any, *,
                            declared_permissions: set[str],
                            manifest_timeout: float) -> dict[str, dict]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise PluginManifestError(f'{kind} must be a mapping of name to schema.')
    kind_singular = 'query' if kind == 'queries' else 'command'
    out: dict[str, dict] = {}
    for name, spec in value.items():
        if not isinstance(name, str) or not CAPABILITY_RE.fullmatch(name):
            raise PluginManifestError(
                f'{kind} contains invalid capability name {name!r}.')
        if spec is None:
            spec = {}
        if not isinstance(spec, dict):
            raise PluginManifestError(
                f'{kind}.{name} must be a mapping.')
        unknown = set(spec) - CAPABILITY_KEYS
        if unknown:
            raise PluginManifestError(
                f'{kind}.{name}: unknown key(s) {", ".join(sorted(unknown))}')
        input_schema = spec.get('input', spec.get('request',
                                                   spec.get('schema')))
        output_schema = spec.get('output', spec.get('response'))
        for label, schema in (('input', input_schema),
                              ('output', output_schema)):
            if schema is not None:
                try:
                    validate_schema_definition(
                        schema, f'{kind}.{name}.{label}', root=schema)
                except PluginManifestError:
                    raise
                except PluginError as exc:
                    raise PluginManifestError(
                        f'{kind}.{name}.{label}: {exc}') from exc
        permission = spec.get('permission')
        if permission is None:
            permission = spec.get('permissions')
        if permission is None:
            permission = spec.get('any_permissions')
        all_permissions = spec.get('all_permissions')
        perm_names = _permission_names(
            permission, path=f'{kind}.{name}.permission')
        perm_names += _permission_names(
            all_permissions, path=f'{kind}.{name}.all_permissions')
        for perm in perm_names:
            if perm not in declared_permissions:
                raise PluginManifestError(
                    f'{kind}.{name} declares permission {perm!r} which is not '
                    'listed in the manifest permissions.')
        timeout = spec.get('timeout', manifest_timeout)
        try:
            timeout = float(timeout)
        except (TypeError, ValueError) as exc:
            raise PluginManifestError(
                f'{kind}.{name}.timeout must be a number.') from exc
        if timeout <= 0 or timeout > MAX_TIMEOUT:
            raise PluginManifestError(
                f'{kind}.{name}.timeout must be > 0 and <= {MAX_TIMEOUT}.')
        version = spec.get('version', '')
        if version and not isinstance(version, str):
            raise PluginManifestError(
                f'{kind}.{name}.version must be a string.')
        out[name] = {
            'kind': kind_singular,
            'name': name,
            'description': str(spec.get('description') or ''),
            'input': input_schema,
            'output': output_schema,
            'permission': permission,
            'all_permissions': all_permissions,
            'timeout': timeout,
            'version': version,
        }
    return out


def _normalize_models(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, list):
        out = {}
        for item in value:
            if not isinstance(item, str) or not item.strip():
                raise PluginManifestError(
                    'models list entries must be non-empty strings.')
            out[item.strip()] = {'name': item.strip(), 'locator': None}
        return out
    if not isinstance(value, dict):
        raise PluginManifestError('models must be a mapping or list.')
    out: dict[str, Any] = {}
    for name, spec in value.items():
        if not isinstance(name, str) or not CAPABILITY_RE.fullmatch(name):
            raise PluginManifestError(f'invalid model name {name!r}.')
        if isinstance(spec, str):
            out[name] = {'name': name, 'locator': spec.strip()}
        elif isinstance(spec, dict):
            locator = spec.get('class') or spec.get('locator')
            module = spec.get('module')
            if module and locator and ':' not in locator:
                locator = f'{module}:{locator}'
            out[name] = {'name': name, 'locator': locator,
                         'spec': dict(spec)}
        else:
            raise PluginManifestError(
                f'models.{name} must be a locator string or mapping.')
    return out


def _parse_entrypoint(entrypoint: Any) -> tuple[str, str, list[str]]:
    """Validate and split ``module:attr`` without touching the filesystem."""
    if not isinstance(entrypoint, str) or not entrypoint.strip():
        raise PluginManifestError('entrypoint must be a non-empty string.')
    text = entrypoint.strip()
    if '\\' in text or text.startswith('/') or '\x00' in text:
        raise PluginSecurityError(
            f'Unsafe plugin entrypoint {entrypoint!r}.')
    if ':' in text:
        module_part, attr_part = text.split(':', 1)
    else:
        module_part, attr_part = text, 'register'
    module_part = module_part.strip()
    attr_part = attr_part.strip()
    if not module_part or not attr_part:
        raise PluginManifestError(
            f'entrypoint {entrypoint!r} must look like module:attribute.')
    if module_part.endswith('.py'):
        module_part = module_part[:-3]
    segments = module_part.split('.')
    if any(not SEGMENT_RE.fullmatch(segment) for segment in segments):
        raise PluginSecurityError(
            f'Unsafe plugin entrypoint module {module_part!r}.')
    attr_segments = attr_part.split('.')
    if any(not SEGMENT_RE.fullmatch(segment) for segment in attr_segments):
        raise PluginSecurityError(
            f'Unsafe plugin entrypoint attribute {attr_part!r}.')
    return module_part, attr_part, segments


def _normalize_manifest(raw: dict, *, source: Path | None = None) -> dict:
    if not isinstance(raw, dict):
        raise PluginManifestError('Manifest root must be a mapping.')
    unknown = set(raw) - MANIFEST_KEYS
    if unknown:
        raise PluginManifestError(
            f'Unknown plugin manifest key(s): {", ".join(sorted(unknown))}')
    name = raw.get('name')
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise PluginManifestError(
            f'Invalid plugin name {name!r}; expected [A-Za-z][A-Za-z0-9_-]{{0,63}}')
    version = raw.get('version')
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise PluginManifestError(f'Invalid plugin version {version!r}.')
    api_version = raw.get('api_version', raw.get('sdk_version', API_VERSION))
    if isinstance(api_version, str) and api_version.isdigit():
        api_version = int(api_version)
    if not isinstance(api_version, int) or isinstance(api_version, bool):
        raise PluginManifestError(
            f'api_version must be an integer (got {api_version!r}).')
    if api_version != API_VERSION:
        raise PluginCompatibilityError(
            f'Plugin {name} targets SDK API version {api_version}; '
            f'this QF runtime supports API version {API_VERSION}.',
            plugin=name)
    qf_compat = raw.get('qf', DEFAULT_QF_COMPAT)
    if not isinstance(qf_compat, str) or not qf_compat.strip():
        raise PluginManifestError('qf must be a version constraint string.')
    from hms.services.qf_packs import QF_VERSION, version_satisfies
    try:
        compat_ok = version_satisfies(QF_VERSION, qf_compat)
    except Exception as exc:
        raise PluginManifestError(
            f'Invalid qf compatibility constraint {qf_compat!r}: {exc}') from exc
    if not compat_ok:
        raise PluginCompatibilityError(
            f'Plugin {name} requires QF {qf_compat}, running {QF_VERSION}.',
            plugin=name)
    entrypoint = raw.get('entrypoint')
    _parse_entrypoint(entrypoint)
    enabled = raw.get('enabled', True)
    if not isinstance(enabled, bool):
        raise PluginManifestError('enabled must be a boolean.')
    permissions = raw.get('permissions')
    if isinstance(permissions, dict):
        permissions = _normalize_string_list(
            permissions, key='permissions', mapping_keys=True)
    else:
        permissions = _normalize_string_list(permissions, key='permissions')
    permission_set = set(permissions)
    timeout = raw.get('timeout', DEFAULT_TIMEOUT)
    try:
        timeout = float(timeout)
    except (TypeError, ValueError) as exc:
        raise PluginManifestError('timeout must be a number.') from exc
    if timeout <= 0 or timeout > MAX_TIMEOUT:
        raise PluginManifestError(
            f'timeout must be > 0 and <= {MAX_TIMEOUT}.')
    config_schema = raw.get('config_schema')
    if config_schema is not None:
        validate_schema_definition(config_schema, 'config_schema',
                                   root=config_schema)
    config_defaults = raw.get('config_defaults', raw.get('config')) or {}
    if config_defaults is not None and not isinstance(config_defaults, dict):
        raise PluginManifestError(
            'config/config_defaults must be a mapping.')
    dependencies = _normalize_dependencies(raw.get('dependencies'))
    queries = _normalize_capabilities(
        'queries', raw.get('queries'),
        declared_permissions=permission_set,
        manifest_timeout=timeout)
    commands = _normalize_capabilities(
        'commands', raw.get('commands'),
        declared_permissions=permission_set,
        manifest_timeout=timeout)
    services = raw.get('services') or []
    if isinstance(services, dict):
        services = _normalize_string_list(
            services, key='services', mapping_keys=True)
    else:
        services = _normalize_string_list(services, key='services')
    connectors = raw.get('connectors') or []
    if isinstance(connectors, dict):
        connectors = _normalize_string_list(
            connectors, key='connectors', mapping_keys=True)
    else:
        connectors = _normalize_string_list(connectors, key='connectors')
    seeders = raw.get('seeders') or []
    if isinstance(seeders, dict):
        seeders = _normalize_string_list(
            seeders, key='seeders', mapping_keys=True)
    else:
        seeders = _normalize_string_list(seeders, key='seeders')
    models = _normalize_models(raw.get('models'))
    manifest = {
        'name': name,
        'version': version,
        'api_version': api_version,
        'qf': qf_compat.strip(),
        'entrypoint': entrypoint.strip(),
        'description': str(raw.get('description') or ''),
        'author': raw.get('author'),
        'license': raw.get('license'),
        'homepage': raw.get('homepage'),
        'enabled': enabled,
        'dependencies': dependencies,
        'permissions': permissions,
        'queries': queries,
        'commands': commands,
        'services': services,
        'connectors': connectors,
        'seeders': seeders,
        'models': models,
        'config': copy.deepcopy(config_defaults),
        'config_schema': config_schema,
        'timeout': timeout,
        'metadata': raw.get('metadata') if isinstance(raw.get('metadata'), dict)
        else {},
    }
    if source is not None:
        manifest['source'] = str(source)
    return manifest


def load_manifest(plugin_path: str | Path) -> dict:
    """Load and validate a plugin manifest from a directory or file."""
    path = Path(plugin_path)
    if path.is_dir():
        found = [path / name for name in MANIFEST_NAMES if (path / name).is_file()]
        if not found:
            raise PluginManifestError(
                f'No qf-plugin.yaml found in {path}.')
        if len(found) > 1:
            raise PluginManifestError(
                f'Multiple plugin manifests found in {path}.')
        manifest_path = found[0]
    else:
        manifest_path = path
    raw = _read_yaml(manifest_path)
    return _normalize_manifest(raw, source=manifest_path)


def validate_manifest(plugin_path: str | Path) -> dict:
    """Validate a plugin manifest and its entrypoint location."""
    path = Path(plugin_path)
    if path.is_file():
        path = path.parent
    manifest = load_manifest(path)
    _entrypoint_path(path, manifest['entrypoint'])
    return manifest


# ---------------------------------------------------------------------------
# Config / secret resolution
# ---------------------------------------------------------------------------

def _deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if (isinstance(value, dict) and isinstance(out.get(key), dict)):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _apply_schema_defaults(value: Any, schema: Any) -> Any:
    if not isinstance(schema, dict):
        return value
    if value is None and 'default' in schema:
        return copy.deepcopy(schema['default'])
    if isinstance(value, dict) and isinstance(schema.get('properties'), dict):
        for key, subschema in schema['properties'].items():
            if key not in value and isinstance(subschema, dict) \
                    and 'default' in subschema:
                value[key] = copy.deepcopy(subschema['default'])
            elif key in value:
                value[key] = _apply_schema_defaults(value[key], subschema)
    if isinstance(value, list) and isinstance(schema.get('items'), dict):
        value = [_apply_schema_defaults(item, schema['items']) for item in value]
    return value


def resolve_config_refs(value: Any, *, path: str = 'config') -> Any:
    """Recursively resolve ``env:``/``secret:`` references in plugin config."""
    if isinstance(value, dict):
        return {key: resolve_config_refs(item, path=f'{path}.{key}')
                for key, item in value.items()}
    if isinstance(value, list):
        return [resolve_config_refs(item, path=f'{path}[{index}]')
                for index, item in enumerate(value)]
    if not isinstance(value, str):
        return value
    exact = EXACT_SECRET_RE.fullmatch(value.strip())
    if exact:
        kind = exact.group(1) or exact.group(3)
        var = exact.group(2) or exact.group(4)
        if var not in os.environ:
            raise PluginConfigError(
                f'{path}: missing {kind} reference {var!r}.',
                details={'variable': var, 'kind': kind})
        return os.environ[var]

    def replace(match):
        kind, var = match.group(1), match.group(2)
        if var not in os.environ:
            raise PluginConfigError(
                f'{path}: missing {kind} reference {var!r}.',
                details={'variable': var, 'kind': kind})
        return os.environ[var]

    return SECRET_RE.sub(replace, value)


def build_plugin_config(manifest: dict, *,
                        overrides: dict | None = None) -> dict:
    config = _merge_manifest_config(manifest)
    if overrides is not None:
        if not isinstance(overrides, dict):
            raise PluginConfigError('config overrides must be a mapping.')
        config = _deep_merge(config, overrides)
    schema = manifest.get('config_schema')
    if schema is not None:
        config = _apply_schema_defaults(config, schema)
    config = resolve_config_refs(config)
    if schema is not None:
        try:
            validate_payload(config, schema, root_schema=schema,
                             path='config', capability=f"{manifest['name']}.config")
        except PluginValidationError as exc:
            raise PluginConfigError(
                f'Invalid config for plugin {manifest["name"]}: {exc}',
                plugin=manifest['name']) from exc
    return config


def _merge_manifest_config(manifest: dict) -> dict:
    raw = manifest.get('config') or {}
    return copy.deepcopy(raw) if isinstance(raw, dict) else {}


# ---------------------------------------------------------------------------
# State / lockfile
# ---------------------------------------------------------------------------

def state_file_path(state_path: str | Path | None = None) -> Path:
    if state_path is not None:
        return Path(state_path)
    if os.environ.get('QF_PLUGIN_STATE'):
        return Path(os.environ['QF_PLUGIN_STATE'])
    project = os.environ.get('QF_PROJECT_ROOT') or os.environ.get('QF_APP_DIR')
    if project:
        return Path(project) / 'qf' / 'plugins.lock.yaml'
    return ROOT / 'qf' / 'plugins.lock.yaml'


def read_state(state_path: str | Path | None = None) -> dict:
    path = state_file_path(state_path)
    if not path.is_file():
        return {'version': 1, 'plugins': {}}
    data = _read_yaml(path)
    plugins = data.get('plugins') or {}
    if not isinstance(plugins, dict):
        raise PluginLoadError(f'Invalid plugin state file {path}: plugins must be a mapping.')
    for name, entry in plugins.items():
        if not isinstance(name, str) or not isinstance(entry, dict):
            raise PluginLoadError(f'Invalid plugin state entry {name!r} in {path}.')
    return {'version': data.get('version', 1), 'plugins': plugins}


def write_state(state: dict, state_path: str | Path | None = None) -> Path:
    path = state_file_path(state_path)
    _write_yaml(path, {'version': state.get('version', 1),
                       'plugins': state.get('plugins') or {}})
    return path


def _state_entry(state: dict, name: str) -> dict:
    entry = (state.get('plugins') or {}).get(name)
    return dict(entry) if isinstance(entry, dict) else {}


def _update_state(name: str, updates: dict, *,
                  state_path: str | Path | None = None) -> dict:
    state = read_state(state_path)
    plugins = state.setdefault('plugins', {})
    entry = dict(plugins.get(name) or {})
    entry.update(updates)
    plugins[name] = entry
    write_state(state, state_path)
    return entry


# ---------------------------------------------------------------------------
# Entrypoint loading (path confined, symlink safe)
# ---------------------------------------------------------------------------

def _entrypoint_path(root: Path, entrypoint: str) -> tuple[Path, str, str]:
    module_part, attr_part, segments = _parse_entrypoint(entrypoint)
    candidates = [
        Path(*segments).with_suffix('.py'),
        Path(*segments) / '__init__.py',
    ]
    last_security = None
    for rel in candidates:
        try:
            resolved = _safe_join(root, str(rel), purpose='entrypoint')
        except PluginSecurityError as exc:
            last_security = exc
            continue
        if resolved.is_file():
            return resolved, attr_part, module_part
    if last_security is not None:
        raise last_security
    raise PluginLoadError(
        f'Plugin entrypoint module {module_part!r} was not found under '
        f'{root}.', plugin=None)


def _load_module_from_file(root: Path, rel_path: Path, *,
                           module_prefix: str) -> tuple[Any, str]:
    safe = _safe_join(root, str(rel_path), purpose='module')
    if not safe.is_file():
        raise PluginLoadError(f'Plugin module not found: {rel_path}')
    digest = hashlib.sha256(str(safe).encode('utf-8')).hexdigest()[:12]
    module_name = f'_qf_plugin_{module_prefix}_{safe.stem}_{digest}'
    spec = importlib.util.spec_from_file_location(module_name, safe)
    if spec is None or spec.loader is None:
        raise PluginLoadError(f'Cannot import plugin module {rel_path}.')
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        sys.modules.pop(module_name, None)
        raise PluginLoadError(
            f'Failed to import plugin module {rel_path}: {exc}') from exc
    return module, module_name


def _resolve_attr(module: Any, attr_path: str) -> Any:
    value = module
    for part in attr_path.split('.'):
        if not hasattr(value, part):
            raise PluginLoadError(
                f'Plugin entrypoint attribute {attr_path!r} was not found.')
        value = getattr(value, part)
    return value


# ---------------------------------------------------------------------------
# Permissions, error mapping, hooks and timeout
# ---------------------------------------------------------------------------

class _TimeoutInterrupt(BaseException):
    """Injected into plugin code when the capability timeout expires."""


def _emit_event(event: str, payload: dict) -> None:
    record = {
        'event': event,
        'timestamp': datetime.now(timezone.utc).isoformat(),
        **payload,
    }
    if event.startswith('capability'):
        level = logging.WARNING if event.endswith('error') else logging.INFO
        LOGGER.log(level, 'plugin event %s plugin=%s capability=%s outcome=%s',
                   event, record.get('plugin'), record.get('capability'),
                   record.get('outcome'))
    else:
        LOGGER.info('plugin event %s plugin=%s', event, record.get('plugin'))
    for hook in list(HOOKS.get(event, [])):
        try:
            hook(dict(record))
        except Exception:
            LOGGER.exception('Plugin hook failed for event %s', event)
    if event != 'audit':
        for hook in list(HOOKS.get('audit', [])):
            try:
                hook(dict(record))
            except Exception:
                LOGGER.exception('Plugin audit hook failed for event %s', event)


def register_hook(event: str, callback: Callable[[dict], None]) -> None:
    if event not in HOOKS:
        raise PluginConfigError(f'Unknown plugin hook event {event!r}.')
    if not callable(callback):
        raise PluginConfigError('Plugin hook must be callable.')
    HOOKS[event].append(callback)


def clear_hooks(event: str | None = None) -> None:
    if event is None:
        for event in HOOKS:
            HOOKS[event].clear()
    else:
        HOOKS.setdefault(event, []).clear()


def permission_spec(source: Any) -> Any:
    """Extract only permission declarations from a spec/service entry."""
    if not isinstance(source, dict):
        return source or None
    keys = ('permission', 'permissions', 'all_permissions', 'any_permissions')
    extracted = {key: source[key] for key in keys if source.get(key)}
    return extracted or None


def _permission_allowed(actor: Any, spec: Any) -> bool:
    from hms.services.qf_permissions import permitted
    if isinstance(spec, dict):
        if spec.get('all_permissions'):
            return permitted(actor, spec['all_permissions'], 'all')
        if spec.get('any_permissions'):
            return permitted(actor, spec['any_permissions'], 'any')
        if spec.get('permissions'):
            return _permission_allowed(actor, spec['permissions'])
        if spec.get('permission'):
            return _permission_allowed(actor, spec['permission'])
        if 'all' in spec:
            return permitted(actor, spec['all'], 'all')
        if 'any' in spec:
            return permitted(actor, spec['any'], 'any')
        names = [key for key, value in spec.items() if value]
        return permitted(actor, names) if names else True
    return permitted(actor, spec)


def _enforce_permission_spec(actor: Any, spec: Any, *,
                             plugin: str | None,
                             capability: str | None,
                             label: str = 'plugin capability') -> None:
    if not spec:
        return
    if actor is None:
        raise PluginPermissionError(
            f'You do not have permission to run {label} {capability or ""}.'
            .replace('  ', ' ').strip(),
            plugin=plugin, capability=capability)
    if not _permission_allowed(actor, spec):
        raise PluginPermissionError(
            f'You do not have permission to run {label} {capability or ""}.'
            .replace('  ', ' ').strip(),
            plugin=plugin, capability=capability)


def _enforce_capability_permissions(actor: Any, record: CapabilityRecord, *,
                                    extra_specs: tuple = ()) -> None:
    specs = [record.permission]
    if record.all_permissions:
        specs.append({'all_permissions': record.all_permissions})
    specs.extend(extra_specs)
    for spec in specs:
        _enforce_permission_spec(actor, spec, plugin=record.plugin,
                                 capability=record.name)


def _run_with_timeout(func: Callable, timeout: float, *,
                      plugin: str, capability: str) -> Any:
    if not timeout or timeout <= 0:
        return func()
    if (hasattr(signal, 'SIGALRM') and hasattr(signal, 'setitimer')
            and threading.current_thread() is threading.main_thread()):
        old_handler = signal.getsignal(signal.SIGALRM)
        old_timer = signal.getitimer(signal.ITIMER_REAL)

        def _handler(signum, frame):
            raise _TimeoutInterrupt()

        signal.signal(signal.SIGALRM, _handler)
        signal.setitimer(signal.ITIMER_REAL, timeout)
        try:
            return func()
        except _TimeoutInterrupt:
            raise PluginTimeoutError(
                f'Plugin capability {capability!r} exceeded its '
                f'{timeout:g}s timeout.',
                plugin=plugin, capability=capability) from None
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, old_handler)
            if old_timer and old_timer[0] > 0:
                signal.setitimer(signal.ITIMER_REAL, old_timer[0],
                                 old_timer[1])

    box: dict[str, Any] = {}
    thread = threading.Thread(
        target=lambda: _thread_runner(func, box),
        name=f'qf-plugin-{plugin}-{capability}', daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        _inject_async_exception(thread, _TimeoutInterrupt)
        thread.join(0.5)
        raise PluginTimeoutError(
            f'Plugin capability {capability!r} exceeded its '
            f'{timeout:g}s timeout.',
            plugin=plugin, capability=capability)
    if 'error' in box:
        raise box['error']
    return box.get('result')


def _thread_runner(func: Callable, box: dict) -> None:
    try:
        box['result'] = func()
    except BaseException as exc:  # noqa: BLE001 - forwarded to caller
        box['error'] = exc


def _inject_async_exception(thread: threading.Thread, exc_type) -> None:
    if thread.ident is None:
        return
    try:
        import ctypes
        ctypes.pythonapi.PyThreadState_SetAsyncExc(
            ctypes.c_ulong(thread.ident), ctypes.py_object(exc_type))
    except Exception:
        pass


def _map_handler_error(exc: BaseException, *, plugin: str,
                       capability: str) -> PluginError:
    if isinstance(exc, PluginError):
        if exc.plugin is None:
            exc.plugin = plugin
        if exc.capability is None:
            exc.capability = capability
        return exc
    if isinstance(exc, _TimeoutInterrupt):
        return PluginTimeoutError(
            f'Plugin capability {capability!r} exceeded its timeout.',
            plugin=plugin, capability=capability)
    return PluginExecutionError(
        f'Plugin capability {capability!r} failed: {exc}',
        plugin=plugin, capability=capability,
        details={'type': type(exc).__name__})


def _validate_result_contract(value: Any, schema: Any, *, plugin: str,
                              capability: str) -> Any:
    if schema is not None:
        try:
            validate_payload(value, schema, root_schema=schema,
                             path='$', capability=capability)
        except PluginValidationError as exc:
            raise PluginValidationError(
                f'Plugin {plugin} capability {capability!r} returned a '
                f'response that violates its output schema: {exc}',
                plugin=plugin, capability=capability) from exc
    try:
        json.dumps(value)
    except (TypeError, ValueError) as exc:
        raise PluginValidationError(
            f'Plugin {plugin} capability {capability!r} returned a '
            f'non-JSON-serializable response: {exc}',
            plugin=plugin, capability=capability) from exc
    return value


# ---------------------------------------------------------------------------
# Registrar passed to plugin entrypoints
# ---------------------------------------------------------------------------

class PluginRegistrar:
    """Registration API exposed to plugin entrypoints as ``registry``."""

    def __init__(self, handle: PluginHandle, *,
                 snapshots: dict,
                 loaded_modules: list[str]):
        self.handle = handle
        self.plugin = handle.name
        self.config = copy.deepcopy(handle.config)
        self._snapshots = snapshots
        self._loaded_modules = loaded_modules

    def _declared(self, key: str, name: str, kind: str) -> dict:
        declared = self.handle.manifest.get(key) or {}
        if isinstance(declared, list):
            if name not in declared:
                raise PluginManifestError(
                    f'Plugin {self.plugin} registered undeclared {kind} '
                    f'{name!r}; add it to manifest {key}.',
                    plugin=self.plugin, capability=name)
            return {}
        if name not in declared:
            raise PluginManifestError(
                f'Plugin {self.plugin} registered undeclared {kind} '
                f'{name!r}; add it to manifest {key}.',
                plugin=self.plugin, capability=name)
        return declared[name] or {}

    def _validate_handler(self, name: str, func: Callable) -> None:
        if not callable(func):
            raise PluginLoadError(
                f'Plugin {self.plugin} capability {name!r} is not callable.',
                plugin=self.plugin, capability=name)
        if inspect.iscoroutinefunction(func):
            raise PluginLoadError(
                f'Plugin {self.plugin} capability {name!r} must be synchronous.',
                plugin=self.plugin, capability=name)
        try:
            inspect.signature(func).bind(None, {})
        except TypeError as exc:
            raise PluginLoadError(
                f'Plugin {self.plugin} capability {name!r} must accept '
                f'(context, payload): {exc}',
                plugin=self.plugin, capability=name) from exc

    def _register_capability(self, kind: str, name: str, func: Callable,
                             *, input=None, output=None, permission=None,
                             permissions=None, all_permissions=None,
                             any_permissions=None, timeout=None,
                             description=None, version=None) -> Callable:
        key = 'queries' if kind == 'query' else 'commands'
        if not isinstance(name, str) or not CAPABILITY_RE.fullmatch(name):
            raise PluginManifestError(
                f'Invalid {kind} capability name {name!r}.', plugin=self.plugin)
        declared = self._declared(key, name, kind)
        self._validate_handler(name, func)
        registry_key = (kind, name)
        if registry_key in CAPABILITIES or name in _global_registry(kind):
            owner = OWNERS.get(registry_key, 'core')
            raise PluginConflictError(
                f'Plugin {self.plugin} capability {kind} {name!r} conflicts '
                f'with an existing capability ({owner}).',
                plugin=self.plugin, capability=name)
        meta_schema = {
            'input': declared.get('input'),
            'output': declared.get('output'),
            'permission': declared.get('permission'),
            'all_permissions': declared.get('all_permissions'),
            'timeout': declared.get('timeout'),
            'version': declared.get('version'),
        }
        # Manifest schema is authoritative; decorator values may only fill
        # omitted manifest fields and must not silently disagree.
        supplied_permission = permission if permission is not None else permissions
        if supplied_permission is None and any_permissions is not None:
            supplied_permission = {'any': list(any_permissions)
                                   if isinstance(any_permissions, (list, tuple))
                                   else any_permissions}
        provided = {
            'input': input, 'output': output,
            'permission': supplied_permission,
            'all_permissions': all_permissions,
            'timeout': timeout,
            'version': version,
        }
        for field_name, value in provided.items():
            if value is None:
                continue
            expected = meta_schema.get(field_name)
            if field_name in ('input', 'output') and expected is None:
                validate_schema_definition(
                    value, f'{kind}.{name}.{field_name}', root=value)
            if expected is None:
                meta_schema[field_name] = value
            elif value != expected:
                raise PluginManifestError(
                    f'Plugin {self.plugin} capability {name!r} {field_name} '
                    'disagrees with its manifest declaration.',
                    plugin=self.plugin, capability=name)
        permission_value = meta_schema.get('permission')
        if permission_value:
            declared_permissions = set(self.handle.manifest.get('permissions') or [])
            for perm in _permission_names(
                    permission_value, path=f'{kind}.{name}.permission'):
                if perm not in declared_permissions:
                    raise PluginManifestError(
                        f'Plugin {self.plugin} capability {name!r} declares '
                        f'permission {perm!r} not listed in manifest '
                        'permissions.', plugin=self.plugin, capability=name)
        timeout_value = meta_schema.get('timeout')
        if timeout_value is None:
            timeout_value = self.handle.manifest.get('timeout', DEFAULT_TIMEOUT)
        record = CapabilityRecord(
            kind=kind,
            name=name,
            plugin=self.plugin,
            handler=func,
            meta=declared,
            version=str(meta_schema.get('version')
                        or self.handle.manifest['version']),
            permission=permission_value,
            all_permissions=meta_schema.get('all_permissions'),
            input_schema=meta_schema.get('input'),
            output_schema=meta_schema.get('output'),
            timeout=float(timeout_value),
            description=str(declared.get('description')
                            or description or ''),
        )
        CAPABILITIES[registry_key] = record
        OWNERS[registry_key] = self.plugin
        self.handle.capabilities[f'{kind}:{name}'] = record
        wrapper = self._make_wrapper(kind, name)
        snapshots = self._snapshots.setdefault('registries', {})
        registry = _global_registry(kind)
        key = (kind, name)
        if key not in snapshots:
            snapshots[key] = registry.get(name)
        registry[name] = wrapper
        return func

    def _make_wrapper(self, kind: str, name: str) -> Callable:
        plugin = self.plugin
        if kind == 'query':
            def _query(context, params=None):
                return call_capability('query', name, context, params or {},
                                       plugin=plugin)
            _query._qf_plugin = plugin
            return _query

        def _command(context, payload=None):
            return call_capability('command', name, context, payload or {},
                                   plugin=plugin)
        _command._qf_plugin = plugin
        return _command

    def query(self, name: str, **options) -> Callable:
        def decorator(func):
            return self._register_capability('query', name, func, **options)
        return decorator

    def command(self, name: str, **options) -> Callable:
        def decorator(func):
            return self._register_capability('command', name, func, **options)
        return decorator

    def register_query(self, name: str, func: Callable, **options) -> Callable:
        return self._register_capability('query', name, func, **options)

    def register_command(self, name: str, func: Callable, **options) -> Callable:
        return self._register_capability('command', name, func, **options)

    def service(self, name: str, func: Callable) -> Callable:
        if not isinstance(name, str) or not CAPABILITY_RE.fullmatch(name):
            raise PluginManifestError(
                f'Invalid service name {name!r}.', plugin=self.plugin)
        self._declared('services', name, 'service')
        if not callable(func):
            raise PluginLoadError(
                f'Plugin {self.plugin} service {name!r} is not callable.',
                plugin=self.plugin)
        if name in self.handle.services:
            raise PluginConflictError(
                f'Plugin {self.plugin} declares duplicate service {name!r}.',
                plugin=self.plugin, capability=name)
        self.handle.services[name] = func
        return func

    def connector(self, name: str, connector: Any) -> Any:
        if not isinstance(name, str) or not CAPABILITY_RE.fullmatch(name):
            raise PluginManifestError(
                f'Invalid connector name {name!r}.', plugin=self.plugin)
        self._declared('connectors', name, 'connector')
        if name in self.handle.connectors:
            raise PluginConflictError(
                f'Plugin {self.plugin} declares duplicate connector {name!r}.',
                plugin=self.plugin, capability=name)
        self.handle.connectors[name] = connector
        return connector

    def seeder(self, name: str, func: Callable) -> Callable:
        if not isinstance(name, str) or not CAPABILITY_RE.fullmatch(name):
            raise PluginManifestError(
                f'Invalid seeder name {name!r}.', plugin=self.plugin)
        self._declared('seeders', name, 'seeder')
        if not callable(func):
            raise PluginLoadError(
                f'Plugin {self.plugin} seeder {name!r} is not callable.',
                plugin=self.plugin)
        from hms.services import qf_seeders
        if name in qf_seeders.SEEDERS:
            raise PluginConflictError(
                f'Plugin {self.plugin} seeder {name!r} conflicts with an '
                'existing seeder.', plugin=self.plugin, capability=name)
        if name in self.handle.seeders:
            raise PluginConflictError(
                f'Plugin {self.plugin} declares duplicate seeder {name!r}.',
                plugin=self.plugin, capability=name)
        self._snapshots.setdefault('seeders', {})[name] = None
        self.handle.seeders[name] = func
        qf_seeders.register_seeder(name, func)
        return func

    def model(self, name: str, cls: Any) -> Any:
        if not isinstance(name, str) or not CAPABILITY_RE.fullmatch(name):
            raise PluginManifestError(
                f'Invalid model name {name!r}.', plugin=self.plugin)
        self._declared('models', name, 'model')
        if name in self.handle.models:
            raise PluginConflictError(
                f'Plugin {self.plugin} declares duplicate model {name!r}.',
                plugin=self.plugin, capability=name)
        self._register_model_object(name, cls)
        return cls

    def _register_model_object(self, name: str, cls: Any) -> None:
        if not isinstance(cls, type):
            raise PluginLoadError(
                f'Plugin {self.plugin} model {name!r} must be a class.',
                plugin=self.plugin, capability=name)
        from hms.services import qf_models
        if name in qf_models.MODELS:
            raise PluginConflictError(
                f'Plugin {self.plugin} model {name!r} conflicts with an '
                'existing model.', plugin=self.plugin, capability=name)
        qf_models.register_model(name, cls)
        self._snapshots.setdefault('models', {})[name] = None
        self.handle.models[name] = cls


def _global_registry(kind: str) -> dict:
    if kind == 'query':
        from hms.services.qf_queries import QUERIES
        return QUERIES
    from hms.capabilities.registry import COMMANDS
    return COMMANDS


# ---------------------------------------------------------------------------
# Load / unload / discovery
# ---------------------------------------------------------------------------

def _load_manifest_models(root: Path, manifest: dict, handle: PluginHandle,
                          registrar: PluginRegistrar,
                          entry_module: Any) -> None:
    models = manifest.get('models') or {}
    if not models:
        return
    for name, spec in models.items():
        if name in handle.models:
            continue
        locator = spec.get('locator') if isinstance(spec, dict) else None
        if locator and ':' in locator:
            rel_path, attr_path = locator.split(':', 1)
            if not rel_path.endswith('.py'):
                raise PluginSecurityError(
                    f'Model {name!r} locator must point to a .py file.')
            safe = _safe_join(root, rel_path, purpose='model module')
            module, module_name = _load_module_from_file(
                root, safe.relative_to(root.resolve()),
                module_prefix=manifest['name'])
            handle.module_names.append(module_name)
            cls = _resolve_attr(module, attr_path)
        else:
            attr_name = locator or name
            if entry_module is None or not hasattr(entry_module, attr_name):
                raise PluginLoadError(
                    f'Model {name!r} is not defined on the plugin entrypoint.',
                    plugin=manifest['name'], capability=name)
            cls = getattr(entry_module, attr_name)
        if name in handle.models:
            continue
        registrar._register_model_object(name, cls)


def _rollback_load(name: str, snapshots: dict, loaded_modules: list[str]) -> None:
    for (kind, cap_name), previous in list(snapshots.get('registries', {}).items()):
        registry = _global_registry(kind)
        if previous is None:
            registry.pop(cap_name, None)
        else:
            registry[cap_name] = previous
    for key in list(CAPABILITIES):
        if CAPABILITIES[key].plugin == name:
            CAPABILITIES.pop(key, None)
    for key in list(OWNERS):
        if OWNERS[key] == name:
            OWNERS.pop(key, None)
    try:
        from hms.services import qf_seeders
        for seeder_name in snapshots.get('seeders', {}):
            qf_seeders.SEEDERS.pop(seeder_name, None)
    except Exception:
        pass
    try:
        from hms.services import qf_models
        import hms.models as core_models
        for model_name in snapshots.get('models', {}):
            qf_models.MODELS.pop(model_name, None)
            if hasattr(core_models, model_name):
                delattr(core_models, model_name)
    except Exception:
        pass
    for module_name in loaded_modules:
        sys.modules.pop(module_name, None)


def _check_dependencies(manifest: dict) -> None:
    from hms.services.qf_packs import version_satisfies
    for dep_name, constraint in (manifest.get('dependencies') or {}).items():
        dep = PLUGINS.get(dep_name)
        if dep is None:
            raise PluginDependencyError(
                f'Plugin {manifest["name"]} depends on {dep_name} '
                f'{constraint}, which is not loaded.',
                plugin=manifest['name'],
                details={'dependency': dep_name, 'constraint': constraint})
        try:
            ok = version_satisfies(dep.version, constraint)
        except Exception as exc:
            raise PluginDependencyError(
                f'Plugin {manifest["name"]} has invalid dependency '
                f'constraint {constraint!r}: {exc}',
                plugin=manifest['name']) from exc
        if not ok:
            raise PluginDependencyError(
                f'Plugin {manifest["name"]} requires {dep_name} {constraint}; '
                f'loaded version is {dep.version}.',
                plugin=manifest['name'],
                details={'dependency': dep_name, 'constraint': constraint,
                         'loaded': dep.version})


def load_plugin(plugin_path: str | Path, *, state_path: str | Path | None = None,
                ignore_state: bool = False,
                config_overrides: dict | None = None,
                force: bool = False) -> PluginHandle:
    """Validate, configure and load a single plugin atomically."""
    with _LOAD_LOCK:
        source_path = Path(plugin_path)
        manifest = validate_manifest(source_path)
        root = source_path if source_path.is_dir() else source_path.parent
        root = root.resolve()
        name = manifest['name']
        existing = PLUGINS.get(name)
        if existing is not None:
            if (existing.path == root and existing.version == manifest['version']
                    and not config_overrides):
                existing.newly_loaded = False
                return existing
            raise PluginConflictError(
                f'Plugin {name} is already loaded from {existing.path} '
                f'(version {existing.version}).',
                plugin=name)
        state_entry: dict = {}
        if not ignore_state:
            state = read_state(state_path)
            state_entry = _state_entry(state, name)
            if state_entry.get('enabled') is False and not force:
                raise PluginDisabledError(
                    f'Plugin {name} is disabled in the plugin state file.',
                    plugin=name)
            pinned = state_entry.get('pinned_version')
            if pinned and str(pinned) != manifest['version']:
                raise PluginVersionError(
                    f'Plugin {name} is pinned to version {pinned}; '
                    f'manifest version is {manifest["version"]}.',
                    plugin=name,
                    details={'pinned': pinned, 'found': manifest['version']})
        _check_dependencies(manifest)
        state_config = state_entry.get('config') if isinstance(
            state_entry.get('config'), dict) else {}
        merged_overrides = _deep_merge(state_config,
                                       config_overrides or {}) \
            if config_overrides else (state_config or None)
        try:
            config = build_plugin_config(manifest, overrides=merged_overrides)
        except PluginError as exc:
            if exc.plugin is None:
                exc.plugin = name
            raise
        handle = PluginHandle(
            name=name, version=manifest['version'], path=root,
            manifest=manifest, config=config)
        snapshots: dict = {'registries': {}, 'seeders': {}, 'models': {}}
        loaded_modules: list[str] = []
        try:
            entry_file, attr_path, module_part = _entrypoint_path(
                root, manifest['entrypoint'])
            module, module_name = _load_module_from_file(
                root, entry_file.relative_to(root), module_prefix=name)
            loaded_modules.append(module_name)
            handle.module_names.append(module_name)
            attr = _resolve_attr(module, attr_path) if attr_path else module
            registrar = PluginRegistrar(
                handle, snapshots=snapshots, loaded_modules=loaded_modules)
            instance = None
            if inspect.isclass(attr):
                try:
                    instance = attr()
                except TypeError as exc:
                    raise PluginLoadError(
                        f'Plugin {name} entrypoint class {attr_path!r} '
                        f'cannot be constructed without arguments: {exc}',
                        plugin=name) from exc
                if not hasattr(instance, 'register') or not callable(
                        instance.register):
                    raise PluginLoadError(
                        f'Plugin {name} entrypoint class must define '
                        'register(registry).', plugin=name)
                if not isinstance(instance, Plugin) and not callable(
                        getattr(instance, 'register', None)):
                    raise PluginLoadError(
                        f'Plugin {name} entrypoint class must expose '
                        'register(registry).', plugin=name)
                instance.config = copy.deepcopy(config)
                instance.name = name
                instance.manifest = copy.deepcopy(manifest)
                for lifecycle in ('configure',):
                    hook = getattr(instance, lifecycle, None)
                    if callable(hook):
                        hook(copy.deepcopy(config))
                instance.register(registrar)
            elif callable(attr):
                attr(registrar)
            else:
                raise PluginLoadError(
                    f'Plugin {name} entrypoint {manifest["entrypoint"]!r} '
                    'is not callable.', plugin=name)
            _load_manifest_models(root, manifest, handle, registrar, module)
            _verify_declared(manifest, handle)
            for perms in (manifest.get('permissions') or [],):
                if perms:
                    try:
                        from hms.services.qf_permission_catalog import (
                            register_permission_group)
                        register_permission_group(
                            f'Plugin: {name}', list(perms))
                    except Exception:
                        LOGGER.exception('Could not register plugin permissions')
            handle.instance = instance
            handle.newly_loaded = True
            PLUGINS[name] = handle
            _emit_event('lifecycle', {
                'action': 'loaded', 'plugin': name, 'version': handle.version,
                'capabilities': sorted(handle.capabilities),
            })
            return handle
        except BaseException as exc:
            _rollback_load(name, snapshots, loaded_modules)
            for module_name in set(loaded_modules):
                sys.modules.pop(module_name, None)
            if isinstance(exc, PluginError):
                if exc.plugin is None:
                    exc.plugin = name
                _emit_event('lifecycle', {
                    'action': 'load_failed', 'plugin': name,
                    'error': str(exc), 'code': exc.code,
                })
                raise
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            wrapped = PluginLoadError(
                f'Plugin {name} failed to load: {exc}', plugin=name,
                details={'type': type(exc).__name__})
            _emit_event('lifecycle', {
                'action': 'load_failed', 'plugin': name,
                'error': str(wrapped), 'code': wrapped.code,
            })
            raise wrapped from exc


def _verify_declared(manifest: dict, handle: PluginHandle) -> None:
    name = manifest['name']
    for kind, key in (('query', 'queries'), ('command', 'commands')):
        declared = set((manifest.get(key) or {}).keys())
        registered = {record.name for record in handle.capabilities.values()
                      if record.kind == kind}
        missing = sorted(declared - registered)
        extra = sorted(registered - declared)
        if missing:
            raise PluginLoadError(
                f'Plugin {name} manifest declares {key} that were not '
                f'registered: {", ".join(missing)}',
                plugin=name, details={'missing': missing})
        if extra:
            raise PluginManifestError(
                f'Plugin {name} registered undeclared {key}: '
                f'{", ".join(extra)}', plugin=name)
    for key, label in (('services', 'service'),
                       ('connectors', 'connector'),
                       ('seeders', 'seeder'),
                       ('models', 'model')):
        declared = set(manifest.get(key) or ())
        registered = set(getattr(handle, key).keys())
        missing = sorted(declared - registered)
        extra = sorted(registered - declared)
        if missing:
            raise PluginLoadError(
                f'Plugin {name} manifest declares {label}(s) that were not '
                f'registered: {", ".join(missing)}',
                plugin=name, details={'missing': missing})
        if extra:
            raise PluginManifestError(
                f'Plugin {name} registered undeclared {label}(s): '
                f'{", ".join(extra)}', plugin=name)


def unload_plugin(name: str, *, state_path: str | Path | None = None) -> bool:
    with _LOAD_LOCK:
        handle = PLUGINS.get(name)
        if handle is None:
            return False
        if getattr(handle.instance, 'on_unload', None):
            try:
                handle.instance.on_unload()
            except Exception:
                LOGGER.exception('Plugin %s on_unload hook failed', name)
        for record in list(handle.capabilities.values()):
            registry = _global_registry(record.kind)
            current = registry.get(record.name)
            if getattr(current, '_qf_plugin', None) == name:
                registry.pop(record.name, None)
            CAPABILITIES.pop((record.kind, record.name), None)
            OWNERS.pop((record.kind, record.name), None)
        try:
            from hms.services import qf_seeders
            for seeder_name in handle.seeders:
                qf_seeders.SEEDERS.pop(seeder_name, None)
        except Exception:
            pass
        try:
            from hms.services import qf_models
            import hms.models as core_models
            for model_name, cls in handle.models.items():
                if qf_models.MODELS.get(model_name) is cls:
                    qf_models.MODELS.pop(model_name, None)
                if getattr(core_models, model_name, None) is cls:
                    delattr(core_models, model_name)
        except Exception:
            pass
        for module_name in handle.module_names:
            sys.modules.pop(module_name, None)
        PLUGINS.pop(name, None)
        _emit_event('lifecycle', {
            'action': 'unloaded', 'plugin': name, 'version': handle.version,
        })
        return True


def reset_plugins() -> list[str]:
    removed = []
    with _LOAD_LOCK:
        for name in list(reversed(list(PLUGINS))):
            if unload_plugin(name):
                removed.append(name)
    return removed


def _plugin_search_paths(paths=None) -> list[Path]:
    if paths is None:
        raw = os.environ.get('QF_PLUGIN_DIRS')
        if raw is not None:
            entries = [part.strip() for part in raw.split(os.pathsep)
                       if part.strip()]
        else:
            entries = []
            app_dir = os.environ.get('QF_APP_DIR')
            if app_dir:
                entries.extend([str(Path(app_dir) / 'packs'),
                                str(Path(app_dir) / 'plugins')])
            entries.append(str(ROOT / 'packs'))
    elif isinstance(paths, (str, Path)):
        entries = [str(paths)]
    else:
        entries = [str(path) for path in paths]
    out: list[Path] = []
    seen = set()
    for entry in entries:
        path = Path(entry).expanduser().resolve()
        if str(path) not in seen:
            seen.add(str(path))
            out.append(path)
    return out


def _candidate_plugin_dirs(search_paths: list[Path]) -> list[Path]:
    candidates: list[Path] = []
    seen = set()
    for base in search_paths:
        if base.is_file():
            options = [base]
        elif base.is_dir():
            options = []
            for manifest_name in MANIFEST_NAMES:
                if (base / manifest_name).is_file():
                    options.append(manifest_name)
                    break
            if options:
                options = [base]
            else:
                options = sorted(
                    child for child in base.iterdir()
                    if child.is_dir() and any(
                        (child / manifest_name).is_file()
                        for manifest_name in MANIFEST_NAMES))
        else:
            continue
        for option in options:
            resolved = option.resolve()
            key = str(resolved)
            if key not in seen:
                seen.add(key)
                candidates.append(resolved)
    return candidates


def _scan_plugins(paths=None) -> tuple[list[dict], list[PluginError]]:
    manifests: list[dict] = []
    errors: list[PluginError] = []
    seen_names: dict[str, Path] = {}
    for candidate in _candidate_plugin_dirs(_plugin_search_paths(paths)):
        try:
            manifest = load_manifest(candidate)
            root = candidate if candidate.is_dir() else candidate.parent
            _entrypoint_path(root, manifest['entrypoint'])
        except PluginError as exc:
            errors.append(exc)
            continue
        except Exception as exc:
            errors.append(PluginManifestError(
                f'Broken plugin manifest at {candidate}: {exc}'))
            continue
        name = manifest['name']
        if name in seen_names:
            errors.append(PluginDiscoveryError(
                f'Duplicate plugin name {name!r} found at '
                f'{seen_names[name]} and {root}.',
                plugin=name,
                details={'paths': [str(seen_names[name]), str(root)]}))
            continue
        seen_names[name] = root
        manifest['_plugin_path'] = str(root)
        manifests.append(manifest)
    manifests.sort(key=lambda item: item['name'].lower())
    return manifests, errors


def discover_plugins(paths=None) -> list[dict]:
    """Discover and validate plugin manifests; broken/duplicate plugins raise."""
    manifests, errors = _scan_plugins(paths)
    if errors:
        raise errors[0]
    return manifests


def _topo_sort(manifests: list[dict]) -> tuple[list[dict], list[PluginError]]:
    by_name = {item['name']: item for item in manifests}
    ordered: list[dict] = []
    visiting: set[str] = set()
    visited: set[str] = set()
    errors: list[PluginError] = []

    def visit(name: str, stack: list[str]):
        if name in visited:
            return
        if name in visiting:
            cycle = ' -> '.join(stack + [name])
            errors.append(PluginDependencyError(
                f'Plugin dependency cycle detected: {cycle}', plugin=name))
            return
        visiting.add(name)
        manifest = by_name.get(name)
        if manifest is None:
            visiting.discard(name)
            return
        for dep in (manifest.get('dependencies') or {}):
            if dep not in by_name:
                errors.append(PluginDependencyError(
                    f'Plugin {name} depends on missing plugin {dep!r}.',
                    plugin=name, details={'dependency': dep}))
                continue
            visit(dep, stack + [name])
        visiting.discard(name)
        visited.add(name)
        ordered.append(manifest)

    for item in manifests:
        visit(item['name'], [])
    return ordered, errors


def load_plugins(paths=None, *, state_path: str | Path | None = None,
                 strict: bool = True, force: bool = False,
                 config_overrides: dict | None = None) -> list[str]:
    """Discover and load enabled plugins in dependency order."""
    with _LOAD_LOCK:
        manifests, errors = _scan_plugins(paths)
        if errors and strict:
            raise errors[0]
        for error in errors:
            LOGGER.error('Plugin discovery rejected: %s', error)
        ordered, topo_errors = _topo_sort(manifests)
        if topo_errors:
            if strict:
                raise topo_errors[0]
            for error in topo_errors:
                LOGGER.error('Plugin dependency error: %s', error)
        try:
            state = read_state(state_path)
        except PluginError as exc:
            if strict:
                raise
            LOGGER.error('Plugin state rejected: %s', exc)
            state = {'version': 1, 'plugins': {}}
        env_raw = os.environ.get('QF_PLUGINS')
        env_names = None
        if env_raw is not None:
            env_names = {part.strip() for part in env_raw.split(',')
                         if part.strip()}
        loaded: list[str] = []
        for manifest in ordered:
            name = manifest['name']
            state_entry = _state_entry(state, name)
            if state_entry.get('enabled') is False:
                enabled = False
            elif state_entry.get('enabled') is True:
                enabled = True
            elif env_names is not None:
                enabled = name in env_names
            else:
                enabled = bool(manifest.get('enabled', True))
            if env_names is not None and name not in env_names:
                enabled = False
            if not enabled:
                continue
            overrides = (config_overrides or {}).get(name) \
                if isinstance(config_overrides, dict) else None
            try:
                handle = load_plugin(
                    manifest['_plugin_path'], state_path=state_path,
                    config_overrides=overrides, force=force)
                loaded.append(handle.name)
            except PluginError as exc:
                if strict:
                    raise
                LOGGER.error('Plugin %s rejected: %s', name, exc)
        return loaded


# ---------------------------------------------------------------------------
# Install / enable / disable / pin / config
# ---------------------------------------------------------------------------

def _validate_plugin_tree(root: Path) -> None:
    root = root.resolve()
    for path in root.rglob('*'):
        if path.is_symlink():
            target = path.resolve(strict=False)
            try:
                target.relative_to(root)
            except ValueError:
                raise PluginSecurityError(
                    f'Symlink escapes plugin directory: {path}') from None
            raise PluginSecurityError(
                f'Symlinks are not allowed in plugin packages: {path}')


def install_plugin(source: str | Path, root: str | Path | None = None, *,
                   state_path: str | Path | None = None,
                   enable: bool = True, overwrite: bool = False) -> dict:
    """Install a local plugin directory into ``<root>/packs/<name>``."""
    source_path = Path(source).resolve()
    if not source_path.is_dir():
        raise PluginDiscoveryError(
            f'Plugin source must be a directory: {source_path}')
    manifest = validate_manifest(source_path)
    _validate_plugin_tree(source_path)
    name = manifest['name']
    target_root = Path(root or os.environ.get('QF_PROJECT_ROOT')
                       or os.environ.get('QF_APP_DIR')
                       or Path.cwd()).resolve()
    packs_dir = target_root / 'packs'
    packs_dir.mkdir(parents=True, exist_ok=True)
    target = _safe_join(packs_dir, name, purpose='plugin install path')
    if target.exists():
        if not overwrite:
            try:
                existing = load_manifest(target)
            except PluginError as exc:
                raise PluginConflictError(
                    f'Plugin destination already exists: {target}',
                    plugin=name) from exc
            if existing.get('version') != manifest['version']:
                raise PluginConflictError(
                    f'Plugin {name} {existing.get("version")} is already '
                    f'installed at {target}; refusing to replace with '
                    f'{manifest["version"]} without overwrite.',
                    plugin=name)
        else:
            shutil.rmtree(target)

    def ignore(_directory, names):
        return [item for item in names
                if item in ('__pycache__', '.git', '.pytest_cache')]

    if not target.exists():
        shutil.copytree(source_path, target, ignore=ignore)
    _validate_plugin_tree(target)
    state = _update_state(name, {
        'version': manifest['version'],
        'enabled': bool(enable),
        'path': str(target),
    }, state_path=state_path)
    result = {
        'ok': True, 'name': name, 'version': manifest['version'],
        'path': str(target), 'enabled': bool(enable), 'state': state,
    }
    _emit_event('lifecycle', {
        'action': 'installed', 'plugin': name, 'version': manifest['version'],
        'enabled': bool(enable),
    })
    return result


def disable_plugin(name: str, *, state_path: str | Path | None = None,
                   unload: bool = True) -> dict:
    manifest = None
    handle = PLUGINS.get(name)
    if handle is not None:
        manifest = handle.manifest
    if unload:
        unload_plugin(name)
    elif handle is not None:
        handle.enabled = False
    updates = {'enabled': False}
    if manifest is not None:
        updates['version'] = manifest['version']
    entry = _update_state(name, updates, state_path=state_path)
    _emit_event('lifecycle', {'action': 'disabled', 'plugin': name})
    return entry


def enable_plugin(name: str | None = None, *, path: str | Path | None = None,
                  state_path: str | Path | None = None,
                  load: bool = True) -> PluginHandle | None:
    handle = PLUGINS.get(name) if name else None
    plugin_path = Path(path) if path is not None else (
        handle.path if handle is not None else None)
    manifest = None
    if plugin_path is not None:
        manifest = validate_manifest(plugin_path)
        name = manifest['name']
    elif name is not None:
        state = read_state(state_path)
        entry = _state_entry(state, name)
        if entry.get('path'):
            candidate = Path(entry['path'])
            if candidate.is_dir():
                plugin_path = candidate
                manifest = validate_manifest(plugin_path)
        if manifest is None:
            manifests, _ = _scan_plugins()
            match = next((item for item in manifests
                          if item['name'] == name), None)
            if match is not None:
                plugin_path = Path(match['_plugin_path'])
                manifest = match
    if not name:
        raise PluginNotFoundError('enable_plugin requires a plugin name or path.')
    if plugin_path is None and handle is None:
        raise PluginNotFoundError(
            f'Plugin {name!r} was not found in discovery paths.',
            plugin=name)
    updates = {'enabled': True}
    if manifest is not None:
        updates['version'] = manifest['version']
        updates['path'] = str(Path(plugin_path).resolve())
    loaded_handle = None
    if load:
        if handle is None:
            loaded_handle = load_plugin(
                plugin_path, state_path=state_path, force=True)
        else:
            handle.enabled = True
            loaded_handle = handle
    _update_state(name, updates, state_path=state_path)
    _emit_event('lifecycle', {'action': 'enabled', 'plugin': name})
    return loaded_handle


def pin_plugin(name: str, version: str | None = None, *,
               state_path: str | Path | None = None,
               path: str | Path | None = None) -> dict:
    handle = PLUGINS.get(name)
    plugin_path = Path(path) if path is not None else (
        handle.path if handle is not None else None)
    actual_version = None
    if handle is not None:
        actual_version = handle.version
    elif plugin_path is not None:
        manifest = validate_manifest(plugin_path)
        actual_version = manifest['version']
    else:
        manifests, _ = _scan_plugins()
        match = next((item for item in manifests
                      if item['name'] == name), None)
        if match is not None:
            actual_version = match['version']
            plugin_path = Path(match['_plugin_path'])
    if actual_version is None:
        raise PluginNotFoundError(
            f'Plugin {name!r} was not found for version pinning.', plugin=name)
    if version is None:
        version = actual_version
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise PluginVersionError(
            f'Invalid pinned version {version!r} for plugin {name}.',
            plugin=name)
    if version != actual_version:
        raise PluginVersionError(
            f'Cannot pin plugin {name} to {version}; available version is '
            f'{actual_version}.', plugin=name)
    updates = {'version': version, 'pinned_version': version}
    if plugin_path is not None:
        updates['path'] = str(Path(plugin_path).resolve())
    entry = _update_state(name, updates, state_path=state_path)
    _emit_event('lifecycle', {
        'action': 'pinned', 'plugin': name, 'version': version,
    })
    return entry


def set_plugin_config(name: str, config: dict, *,
                      state_path: str | Path | None = None) -> PluginHandle:
    if not isinstance(config, dict):
        raise PluginConfigError('Plugin config must be a mapping.')
    handle = PLUGINS.get(name)
    if handle is None:
        raise PluginNotFoundError(f'Plugin {name!r} is not loaded.', plugin=name)
    resolved = build_plugin_config(handle.manifest, overrides=config)
    handle.config = resolved
    if getattr(handle.instance, 'configure', None):
        handle.instance.configure(copy.deepcopy(resolved))
    _update_state(name, {'config': copy.deepcopy(config),
                         'version': handle.version},
                  state_path=state_path)
    return handle


def get_plugin(name: str) -> PluginHandle | None:
    return PLUGINS.get(name)


def plugin_names() -> list[str]:
    return sorted(PLUGINS)


def list_plugins() -> list[dict]:
    result = []
    for name in sorted(PLUGINS):
        handle = PLUGINS[name]
        result.append({
            'name': handle.name,
            'version': handle.version,
            'description': handle.manifest.get('description', ''),
            'path': str(handle.path),
            'enabled': handle.enabled,
            'queries': sorted(
                record.name for record in handle.capabilities.values()
                if record.kind == 'query'),
            'commands': sorted(
                record.name for record in handle.capabilities.values()
                if record.kind == 'command'),
            'services': sorted(handle.services),
            'connectors': sorted(handle.connectors),
            'seeders': sorted(handle.seeders),
            'models': sorted(handle.models),
            'permissions': list(handle.manifest.get('permissions') or []),
        })
    return result


def get_plugin_config(name: str | None) -> dict:
    if name is None:
        return {}
    handle = PLUGINS.get(name)
    if handle is None:
        raise PluginNotFoundError(f'Plugin {name!r} is not loaded.', plugin=name)
    return copy.deepcopy(handle.config)


def plugin_capability(name: str, kind: str | None = None):
    for (cap_kind, cap_name), record in CAPABILITIES.items():
        if cap_name == name and (kind is None or cap_kind == kind):
            return record
    return None


def has_capability(kind: str, name: str, *, plugin: str | None = None) -> bool:
    record = CAPABILITIES.get((kind, name))
    if record is None:
        return False
    return plugin is None or record.plugin == plugin


def is_plugin_name(name: Any) -> bool:
    return isinstance(name, str) and name in PLUGINS


def plugin_for_service(name: str) -> str | None:
    """Resolve a capability name to its owning plugin, if any."""
    for (kind, cap_name), record in CAPABILITIES.items():
        if cap_name == name:
            return record.plugin
    return None


def list_capabilities(plugin: str | None = None,
                      kind: str | None = None) -> list[dict]:
    result = []
    for (cap_kind, _name), record in sorted(CAPABILITIES.items()):
        if plugin is not None and record.plugin != plugin:
            continue
        if kind is not None and cap_kind != kind:
            continue
        result.append(record.manifest_meta())
    return result


# ---------------------------------------------------------------------------
# Capability invocation
# ---------------------------------------------------------------------------

def _lookup_capability(kind: str, name: str, *, plugin: str | None = None,
                       caller_service: str | None = None) -> CapabilityRecord:
    if kind not in ('query', 'command'):
        raise PluginNotFoundError(f'Unknown capability kind {kind!r}.')
    record = CAPABILITIES.get((kind, name))
    if record is None:
        raise PluginNotFoundError(
            f'Plugin {kind} {name!r} is not registered.',
            plugin=plugin, capability=name)
    if plugin is not None and record.plugin != plugin:
        raise PluginNotFoundError(
            f'Plugin {plugin} does not provide {kind} {name!r} '
            f'(provided by {record.plugin}).',
            plugin=plugin, capability=name)
    handle = PLUGINS.get(record.plugin)
    if handle is None or not handle.enabled:
        raise PluginDisabledError(
            f'Plugin {record.plugin} is not loaded or is disabled.',
            plugin=record.plugin, capability=name)
    return record


def call_capability(kind: str, name: str, context: dict | None,
                    payload: dict | None = None, *,
                    plugin: str | None = None,
                    permission_spec: Any = None,
                    service_permission: Any = None,
                    caller_service: str | None = None) -> Any:
    """Invoke a plugin query/command with permission, schema and error mapping."""
    record = _lookup_capability(kind, name, plugin=plugin,
                                caller_service=caller_service)
    handle = PLUGINS[record.plugin]
    context = context or {}
    payload = payload if payload is not None else {}
    actor = context.get('actor')
    _enforce_capability_permissions(
        actor, record,
        extra_specs=tuple(
            spec for spec in (service_permission, permission_spec) if spec))
    if record.input_schema is not None:
        try:
            validate_payload(payload, record.input_schema,
                             root_schema=record.input_schema, path='$',
                             capability=name)
        except PluginValidationError as exc:
            exc.plugin = record.plugin
            exc.capability = name
            raise
    actor_id = getattr(actor, 'id', None) if actor is not None else None
    base_event = {
        'plugin': record.plugin, 'version': handle.version,
        'capability': name, 'kind': kind, 'actor_id': actor_id,
    }
    if caller_service:
        base_event['service'] = caller_service
    _emit_event('before_call', {**base_event, 'outcome': 'invoking'})
    start = time.monotonic()
    try:
        plugin_context = dict(context)
        try:
            plugin_payload = copy.deepcopy(payload)
        except Exception:
            plugin_payload = dict(payload) if isinstance(payload, dict) else payload
        result = _run_with_timeout(
            lambda: record.handler(plugin_context, plugin_payload),
            record.timeout, plugin=record.plugin, capability=name)
        result = _validate_result_contract(
            result, record.output_schema, plugin=record.plugin,
            capability=name)
    except Exception as exc:
        mapped = _map_handler_error(
            exc, plugin=record.plugin, capability=name)
        duration = round((time.monotonic() - start) * 1000.0, 3)
        _emit_event('error', {
            **base_event, 'outcome': 'error', 'code': mapped.code,
            'error': str(mapped), 'duration_ms': duration,
        })
        if mapped is exc:
            raise mapped
        raise mapped from exc
    duration = round((time.monotonic() - start) * 1000.0, 3)
    _emit_event('after_call', {
        **base_event, 'outcome': 'ok', 'duration_ms': duration,
        'cache_hit': False,
    })
    return result


def call_service(name: str, context: dict | None = None,
                 payload: dict | None = None, *,
                 plugin: str | None = None) -> Any:
    """Invoke a plugin-registered service callable (``registry.service``)."""
    target_name = None
    target = None
    for candidate_name, handle in PLUGINS.items():
        if plugin is not None and candidate_name != plugin:
            continue
        if name in handle.services:
            target_name = candidate_name
            target = handle
            break
    if target is None:
        raise PluginNotFoundError(
            f'Plugin service {name!r} is not registered.',
            plugin=plugin, capability=name)
    if not target.enabled:
        raise PluginDisabledError(
            f'Plugin {target_name} is disabled.',
            plugin=target_name, capability=name)
    context = context or {}
    payload = payload if payload is not None else {}
    actor = context.get('actor')
    _emit_event('before_call', {
        'plugin': target_name, 'version': target.version,
        'capability': name, 'kind': 'service',
        'actor_id': getattr(actor, 'id', None) if actor is not None else None,
        'outcome': 'invoking',
    })
    start = time.monotonic()
    try:
        result = _run_with_timeout(
            lambda: target.services[name](context, payload),
            float(target.manifest.get('timeout', DEFAULT_TIMEOUT)),
            plugin=target_name, capability=name)
        json.dumps(result)
    except Exception as exc:
        mapped = _map_handler_error(exc, plugin=target_name, capability=name)
        _emit_event('error', {
            'plugin': target_name, 'version': target.version,
            'capability': name, 'kind': 'service',
            'actor_id': getattr(actor, 'id', None) if actor is not None else None,
            'outcome': 'error', 'code': mapped.code, 'error': str(mapped),
            'duration_ms': round((time.monotonic() - start) * 1000.0, 3),
        })
        if mapped is exc:
            raise mapped
        raise mapped from exc
    _emit_event('after_call', {
        'plugin': target_name, 'version': target.version,
        'capability': name, 'kind': 'service',
        'actor_id': getattr(actor, 'id', None) if actor is not None else None,
        'outcome': 'ok',
        'duration_ms': round((time.monotonic() - start) * 1000.0, 3),
    })
    return result


def dry_run_capability(kind: str, name: str, context: dict | None,
                       payload: dict | None = None, *,
                       plugin: str | None = None,
                       permission_spec: Any = None,
                       service_permission: Any = None) -> dict:
    """Validate capability existence, permissions and input schema without running."""
    record = _lookup_capability(kind, name, plugin=plugin)
    handle = PLUGINS[record.plugin]
    context = context or {}
    payload = payload if payload is not None else {}
    _enforce_capability_permissions(
        context.get('actor'), record,
        extra_specs=tuple(
            spec for spec in (service_permission, permission_spec) if spec))
    if record.input_schema is not None:
        validate_payload(payload, record.input_schema,
                         root_schema=record.input_schema, path='$',
                         capability=name)
    return {
        'valid': True,
        'dry_run': True,
        'kind': kind,
        'name': name,
        'plugin': record.plugin,
        'version': handle.version,
        'capability_version': record.version,
        'timeout': record.timeout,
        'permission_checked': bool(
            record.permission or service_permission or permission_spec),
    }


def call_plugin_service(kind: str, service_name: str, entry: dict,
                        context: dict, payload: dict, *,
                        outer_permission: Any = None) -> Any:
    """Dispatch a ``provider: plugin`` declarative service entry."""
    plugin = entry.get('plugin') or entry.get('service')
    capability = (entry.get('capability') or entry.get('service_name')
                  or service_name)
    service_permission = permission_spec(entry) or {}
    contract = entry.get('contract')
    if isinstance(contract, dict):
        for key, value in (permission_spec(contract) or {}).items():
            if value and key not in service_permission:
                service_permission[key] = value
    return call_capability(
        kind, capability, context, payload, plugin=plugin,
        service_permission=service_permission or None,
        permission_spec=permission_spec(outer_permission),
        caller_service=service_name)
