"""Connector and capability plugin SDK for QF (P1.22 / issue #58)."""
from __future__ import annotations

import importlib
import importlib.util
import inspect
import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Callable, Iterable

LOGGER = logging.getLogger('qf.plugin')

QF_VERSION = '1.1.0'
try:
    import importlib.util as _iu
    _spec = _iu.spec_from_file_location('_qf_packs', str(__import__('pathlib').Path(__file__).resolve().parents[2] / 'services' / 'qf_packs.py'))
    # Actually qf_packs is under hms/services
except Exception:
    _spec = None
try:
    import importlib.util as _iu2
    from pathlib import Path as _P
    _sp = _P(__file__).resolve().parents[0] / 'qf_packs.py'
    _spec2 = _iu2.spec_from_file_location('_qf_packs2', str(_sp))
    _mod = _iu2.module_from_spec(_spec2)
    import sys as _sys
    _sys.modules['_qf_packs2'] = _mod
    _spec2.loader.exec_module(_mod)
    QF_VERSION = getattr(_mod, 'QF_VERSION', QF_VERSION)
    _QF_PACKS_MOD = _mod
except Exception:
    _QF_PACKS_MOD = None

NAME_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_.-]{0,63}$')
VERSION_RE = re.compile(r'^[0-9]+\.[0-9]+(?:\.[0-9]+)?(?:[A-Za-z0-9._-]{0,32})?$')
MANIFEST_FILENAMES = ('qf-plugin.yaml', 'qf-plugin.yml', 'plugin.yaml', 'plugin.yml',
                      'qf/plugin.yaml', 'qf/plugin.yml')


class PluginError(Exception):
    code = 'plugin_error'


class PluginManifestError(PluginError):
    code = 'plugin_manifest_error'


class PluginValidationError(PluginManifestError):
    code = 'plugin_validation_error'


class PluginCompatibilityError(PluginError):
    code = 'plugin_compatibility_error'


class PluginConflictError(PluginError):
    code = 'plugin_conflict_error'


class PluginNotFoundError(PluginError):
    code = 'plugin_not_found_error'


class PluginLoadError(PluginError):
    code = 'plugin_load_error'


class PluginTimeoutError(PluginError):
    code = 'plugin_timeout_error'


class PluginSchemaError(PluginError):
    code = 'plugin_schema_error'


class PluginPermissionError(PluginError):
    code = 'plugin_permission_error'


class PluginSecretError(PluginError):
    code = 'plugin_secret_error'


class PluginDependencyError(PluginError):
    code = 'plugin_dependency_error'


def _version_satisfies(version, spec):
    mod = globals().get('_QF_PACKS_MOD')
    if mod is not None and hasattr(mod, 'version_satisfies'):
        try:
            return mod.version_satisfies(version, spec)
        except Exception:
            pass
    if spec in (None, '', '*'):
        return True
    # minimal fallback
    return str(version) == str(spec).lstrip('=')


def validate_schema(value, schema, path=''):
    errors = []
    if schema is None:
        return errors
    if not isinstance(schema, dict):
        return [f'{path or "<root>"}: schema must be mapping']
    expected_type = schema.get('type')
    if expected_type is not None:
        type_map = {'null': type(None), 'boolean': bool, 'integer': int,
                    'number': (int, float), 'string': str, 'array': list, 'object': dict}
        types = expected_type if isinstance(expected_type, list) else [expected_type]
        ok_type = False
        for et in types:
            if et in type_map and not (et == 'integer' and isinstance(value, bool)):
                py = type_map[et]
                if isinstance(value, py):
                    ok_type = True
                    break
        if not ok_type:
            errors.append(f'{path or "<root>"}: expected {expected_type} got {type(value).__name__}')
    if 'enum' in schema and value not in schema['enum']:
        errors.append(f'{path or "<root>"}: value not in enum')
    if isinstance(value, str):
        if 'minLength' in schema and len(value) < schema['minLength']:
            errors.append(f'{path}: too short')
        if 'maxLength' in schema and len(value) > schema['maxLength']:
            errors.append(f'{path}: too long')
        if 'pattern' in schema:
            try:
                if re.search(schema['pattern'], value) is None:
                    errors.append(f'{path}: pattern mismatch')
            except re.error:
                errors.append(f'{path}: bad pattern')
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if 'minimum' in schema and value < schema['minimum']:
            errors.append(f'{path}: below minimum')
        if 'maximum' in schema and value > schema['maximum']:
            errors.append(f'{path}: above maximum')
    if isinstance(value, list):
        if 'minItems' in schema and len(value) < schema['minItems']:
            errors.append(f'{path}: too few items')
        if 'maxItems' in schema and len(value) > schema['maxItems']:
            errors.append(f'{path}: too many items')
        item_schema = schema.get('items')
        if item_schema is not None:
            for i, item in enumerate(value):
                errors.extend(validate_schema(item, item_schema, f'{path}[{i}]'))
    if isinstance(value, dict):
        props = schema.get('properties') or {}
        for key in schema.get('required') or []:
            if key not in value:
                errors.append(f'{path and path + "."}{key}: required')
        for key, val in value.items():
            if key in props:
                errors.extend(validate_schema(val, props[key], (path + "." + key) if path else key))
            elif schema.get('additionalProperties') is False:
                errors.append(f'{(path + "." + key) if path else key}: additional not allowed')
            elif isinstance(schema.get('additionalProperties'), dict):
                errors.extend(validate_schema(val, schema['additionalProperties'], (path + "." + key) if path else key))
    return errors


def _normalize_list(value, key):
    if value is None:
        return []
    if isinstance(value, list):
        return [str(x).strip() for x in value if str(x).strip()]
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, dict):
        return []
    raise PluginValidationError(f'manifest {key} must be list of strings')


def normalize_manifest(data, source='qf-plugin.yaml'):
    if not isinstance(data, dict):
        raise PluginValidationError(f'{source} root must be mapping')
    name = data.get('name')
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise PluginValidationError(f'{source}: invalid name {name!r}')
    version = data.get('version')
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise PluginValidationError(f'{source}: invalid version {version!r}')
    qf_spec = data.get('qf', data.get('qf_compat', '>=1.0,<2.0'))
    if not isinstance(qf_spec, str) or not qf_spec.strip():
        raise PluginValidationError(f'{source}: qf compat must be non-empty string')
    qf_spec = qf_spec.strip()
    deps = data.get('dependencies') or {}
    if deps is None:
        deps = {}
    if not isinstance(deps, dict):
        raise PluginValidationError(f'{source}: dependencies must be mapping')
    for k, v in deps.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise PluginValidationError(f'{source}: dependency values must be strings')

    provides = data.get('provides') or {}
    if provides is None:
        provides = {}
    if not isinstance(provides, dict):
        raise PluginValidationError(f'{source}: provides must be mapping')

    manifest = {
        'name': name.strip(),
        'version': version.strip(),
        'qf': qf_spec,
        'description': str(data.get('description', '') or ''),
        'dependencies': {str(k).strip(): str(v).strip() for k, v in deps.items()},
    }
    for kind in ('queries', 'commands', 'services', 'connectors', 'seeders', 'models', 'capabilities'):
        val = data.get(kind)
        if val is None:
            val = provides.get(kind)
        if val is None:
            val = provides.get(kind[:-1] if kind.endswith('s') else kind)
        if val is None:
            val = []
        manifest[kind] = _normalize_list(val, kind)

    manifest['permissions'] = _normalize_list(data.get('permissions', []), 'permissions')
    cs = data.get('config_schema', data.get('configSchema', {}))
    if cs is None:
        cs = {}
    if not isinstance(cs, dict):
        raise PluginValidationError(f'{source}: config_schema must be mapping')
    manifest['config_schema'] = cs
    cfg = data.get('config', {})
    if cfg is None:
        cfg = {}
    if not isinstance(cfg, dict):
        raise PluginValidationError(f'{source}: config must be mapping')
    manifest['config'] = cfg
    manifest['entrypoint'] = data.get('entrypoint', data.get('entry_point'))
    if manifest['entrypoint'] is not None and not isinstance(manifest['entrypoint'], str):
        raise PluginValidationError(f'{source}: entrypoint must be string')
    manifest['timeout'] = int(data.get('timeout', 30) or 30)
    if manifest['timeout'] < 1:
        raise PluginValidationError(f'{source}: timeout must be positive')
    md = data.get('metadata', {})
    if md is None:
        md = {}
    if not isinstance(md, dict):
        raise PluginValidationError(f'{source}: metadata must be mapping')
    try:
        json.dumps(md)
    except Exception as exc:
        raise PluginValidationError(f'{source}: metadata not JSON serializable: {exc}') from exc
    manifest['metadata'] = md
    manifest['provides'] = provides
    caps = []
    for kind in ('queries', 'commands', 'services', 'connectors', 'seeders'):
        caps.extend(manifest[kind])
    if len(caps) != len(set(caps)):
        raise PluginValidationError(f'{source}: duplicate capability names')
    return manifest


def load_manifest(path):
    p = Path(path)
    if p.is_dir():
        found = None
        for name in MANIFEST_FILENAMES:
            cand = p / name
            if cand.exists():
                found = cand
                break
        if found is None:
            for name in MANIFEST_FILENAMES:
                matches = list(p.rglob(name))
                if matches:
                    found = matches[0]
                    break
        if found is None:
            raise PluginManifestError(f'No plugin manifest in {p}')
        p = found
    if not p.is_file():
        raise PluginManifestError(f'Plugin manifest not found: {p}')
    try:
        import yaml
        data = yaml.safe_load(p.read_text(encoding='utf-8'))
    except Exception as exc:
        raise PluginManifestError(f'Invalid YAML {p}: {exc}') from exc
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise PluginManifestError(f'{p}: root must be mapping')
    manifest = normalize_manifest(data, source=str(p))
    manifest['root'] = str(p.parent.resolve())
    manifest['_source'] = str(p)
    return manifest


def manifest_compat_ok(manifest, qf_version=QF_VERSION):
    spec = manifest.get('qf') if isinstance(manifest, dict) else getattr(manifest, 'qf', None)
    return _version_satisfies(qf_version, spec)


# Registry state
_PLUGINS = {}
_PLUGIN_ORDER = []
_LOADED_MODULES = {}
_CAPABILITY_OWNERS = {}
_FALLBACK_QUERIES = {}
_FALLBACK_COMMANDS = {}
_AUDIT_HOOKS = []
_CONFIG_OVERRIDES = {}


def register_audit_hook(func):
    if func not in _AUDIT_HOOKS:
        _AUDIT_HOOKS.append(func)


def _audit(event, **payload):
    rec = {'event': event, 'timestamp': time.time(), **payload}
    LOGGER.info('plugin audit: %s', rec)
    for hook in list(_AUDIT_HOOKS):
        try:
            hook(rec)
        except Exception as exc:
            LOGGER.warning('plugin audit hook failed: %s', exc)


def _project_root():
    return Path(os.environ.get('QF_PROJECT_ROOT') or os.getcwd()).resolve()


def _plugin_dirs():
    dirs = []
    env = os.environ.get('QF_PLUGINS') or os.environ.get('QF_PLUGIN_PATH')
    if env:
        for part in env.split(os.pathsep):
            if part.strip():
                dirs.append(Path(part.strip()))
    for base in (_project_root(), Path(__file__).resolve().parents[2]):
        for sub in ('plugins', 'qf/plugins', 'packs'):
            p = base / sub
            if p.exists():
                dirs.append(p)
    out = []
    seen = set()
    for d in dirs:
        rp = str(d.resolve()) if d.exists() else str(d)
        if rp not in seen:
            seen.add(rp)
            out.append(d)
    return out


def discover_plugins(paths=None):
    search = list(paths) if paths is not None else _plugin_dirs()
    found = []
    seen_names = set()
    for base in search:
        base = Path(base)
        if not base.exists():
            continue
        candidates = []
        if base.is_file():
            candidates.append(base)
        else:
            for name in MANIFEST_FILENAMES:
                candidates.extend(base.rglob(name))
        for cand in candidates:
            try:
                m = load_manifest(cand)
            except Exception as exc:
                LOGGER.warning('skipping broken plugin manifest %s: %s', cand, exc)
                continue
            if m['name'] in seen_names:
                continue
            seen_names.add(m['name'])
            found.append(m)
    found.sort(key=lambda m: m['name'])
    return found


def _resolve_secret_ref(value, plugin_name):
    if isinstance(value, dict):
        if '$secret' in value or ('secret' in value and len(value) == 1):
            key = value.get('$secret', value.get('secret'))
            env_key = 'QF_PLUGIN_SECRET_' + plugin_name.upper().replace('-', '_').replace('.', '_') + '_' + str(key).upper()
            for ek in (env_key, 'QF_SECRET_' + str(key).upper(), str(key)):
                if ek in os.environ:
                    return os.environ[ek]
            raise PluginSecretError(f'plugin {plugin_name}: secret {key!r} not found')
        if '$env' in value:
            key = value['$env']
            if key in os.environ:
                return os.environ[key]
            raise PluginSecretError(f'plugin {plugin_name}: env {key!r} not set')
    if isinstance(value, str):
        def repl(m):
            var = m.group(1)
            if var in os.environ:
                return os.environ[var]
            raise PluginSecretError(f'plugin {plugin_name}: env {var!r} not set')
        try:
            return re.sub(r'\$\{([A-Za-z_][A-Za-z0-9_]*)\}', repl, value)
        except PluginSecretError:
            raise
    return value


def resolve_config(manifest, overrides=None):
    name = manifest['name']
    schema = manifest.get('config_schema') or {}
    raw = dict(manifest.get('config') or {})
    if overrides:
        raw.update(overrides)
    resolved = {}
    for k, v in raw.items():
        resolved[k] = _resolve_secret_ref(v, name)
    prefix = 'QF_PLUGIN_' + name.upper().replace('-', '_').replace('.', '_') + '_'
    for ek, ev in os.environ.items():
        if ek.startswith(prefix):
            key = ek[len(prefix):].lower()
            resolved[key] = ev
    errors = validate_schema(resolved, schema)
    if errors:
        raise PluginValidationError(f'plugin {name}: config validation failed: {"; ".join(errors)}')
    return resolved


def run_with_timeout(func, args=(), kwargs=None, timeout=30):
    kwargs = kwargs or {}
    if timeout is None or timeout <= 0:
        return func(*args, **kwargs)
    result = {'value': None, 'error': None}
    def target():
        try:
            result['value'] = func(*args, **kwargs)
        except BaseException as exc:
            result['error'] = exc
    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise PluginTimeoutError(f'plugin call timed out after {timeout}s')
    if result['error'] is not None:
        raise result['error']
    return result['value']


class PluginAPI:
    def __init__(self, plugin_name, manifest, config):
        self.plugin_name = plugin_name
        self.manifest = manifest
        self.config = config
        self.registered = []

    def register_query(self, name, func, *, input_schema=None, output_schema=None,
                       permission=None, permissions=None, timeout=None, description=''):
        self._register_capability('query', name, func, input_schema, output_schema,
                                  permission, permissions, timeout, description)

    def register_command(self, name, func, *, input_schema=None, output_schema=None,
                         permission=None, permissions=None, timeout=None, description=''):
        self._register_capability('command', name, func, input_schema, output_schema,
                                  permission, permissions, timeout, description)

    def register_service(self, name, func, *, kind='query', **kw):
        if kind == 'command':
            self.register_command(name, func, **kw)
        else:
            self.register_query(name, func, **kw)

    def register_connector(self, name, func, *, kind='query', **kw):
        self.register_service(name, func, kind=kind, **kw)

    def register_seeder(self, name, func):
        try:
            from hms.services.qf_seeders import register_seeder as rs
            rs(name, func)
        except Exception:
            pass
        self.registered.append({'kind': 'seeder', 'name': name})

    def register_provider(self, name, func):
        try:
            from hms.services.qf_context import register_provider as rp
            rp(name, func)
        except Exception:
            pass
        self.registered.append({'kind': 'provider', 'name': name})

    def config_value(self, key, default=None):
        return self.config.get(key, default)

    def secret(self, key, default=None):
        env_key = 'QF_PLUGIN_SECRET_' + self.plugin_name.upper().replace('-', '_').replace('.', '_') + '_' + str(key).upper()
        if env_key in os.environ:
            return os.environ[env_key]
        if 'QF_SECRET_' + str(key).upper() in os.environ:
            return os.environ['QF_SECRET_' + str(key).upper()]
        if key in os.environ:
            return os.environ[key]
        if default is not None:
            return default
        raise PluginSecretError(f'plugin {self.plugin_name}: secret {key!r} not found')

    def _register_capability(self, kind, name, func, input_schema, output_schema,
                             permission, permissions, timeout, description):
        if not isinstance(name, str) or not name.strip():
            raise PluginValidationError('capability name must be non-empty string')
        name = name.strip()
        if name in _CAPABILITY_OWNERS:
            raise PluginConflictError(f'capability {name!r} already registered by {_CAPABILITY_OWNERS[name]!r}')
        try:
            if kind == 'query':
                from hms.services.qf_queries import QUERIES
                if name in QUERIES:
                    raise PluginConflictError(f'query {name!r} already registered in core')
            else:
                from hms.capabilities.registry import COMMANDS
                if name in COMMANDS:
                    raise PluginConflictError(f'command {name!r} already registered in core')
        except PluginConflictError:
            raise
        except Exception:
            pass
        perms = []
        if permission:
            perms.append(permission)
        if permissions:
            perms.extend(list(permissions))
        manifest_perms = self.manifest.get('permissions') if isinstance(self.manifest, dict) else []
        if manifest_perms and perms:
            for perm in perms:
                if perm not in manifest_perms:
                    raise PluginPermissionError(f'plugin {self.plugin_name}: permission {perm!r} not declared')
        to = timeout if timeout is not None else self.manifest.get('timeout', 30)
        wrapped = self._wrap(name, kind, func, input_schema, output_schema, perms, to, description)
        if kind == 'query':
            try:
                from hms.services.qf_queries import QUERIES, PYTHON_QUERIES
                QUERIES[name] = wrapped
                PYTHON_QUERIES[name] = wrapped
            except Exception:
                _FALLBACK_QUERIES[name] = wrapped
        else:
            try:
                from hms.capabilities.registry import COMMANDS, PYTHON_COMMANDS
                COMMANDS[name] = wrapped
                PYTHON_COMMANDS[name] = wrapped
            except Exception:
                _FALLBACK_COMMANDS[name] = wrapped
            try:
                from hms.services.qf_domain import register as dreg
                dreg(f'plugin.{self.plugin_name}', 'command', name, wrapped)
            except Exception:
                pass
        _CAPABILITY_OWNERS[name] = self.plugin_name
        self.registered.append({'kind': kind, 'name': name})
        _audit('capability_registered', plugin=self.plugin_name, kind=kind, name=name)

    def _wrap(self, name, kind, func, input_schema, output_schema, perms, timeout, description):
        plugin_name = self.plugin_name

        def wrapped(context, payload=None):
            ctx = context or {}
            data = payload if payload is not None else {}
            try:
                if not is_enabled(plugin_name):
                    raise PluginError(f'plugin {plugin_name} is disabled')
            except NameError:
                pass
            actor = ctx.get('actor') if isinstance(ctx, dict) else None
            if perms and actor is not None:
                try:
                    from hms.services.qf_permissions import has_permission
                    for perm in perms:
                        if not has_permission(actor, perm):
                            raise PluginPermissionError(f'plugin {plugin_name}: missing permission {perm!r}')
                except ImportError:
                    pass
                except PluginPermissionError:
                    raise
                except Exception as exc:
                    LOGGER.warning('permission check unavailable: %s', exc)
            if input_schema is not None:
                errs = validate_schema(data, input_schema)
                if errs:
                    raise PluginSchemaError(f'plugin {plugin_name}.{name}: invalid input: {"; ".join(errs)}')
            dry_run = False
            if isinstance(ctx, dict):
                dry_run = bool(ctx.get('_dry_run') or (data or {}).get('_dry_run'))
            if dry_run:
                _audit('capability_dry_run', plugin=plugin_name, kind=kind, name=name)
                return {'dry_run': True, 'plugin': plugin_name, 'capability': name}
            def _call():
                if isinstance(ctx, dict):
                    ctx.setdefault('_plugin', plugin_name)
                    ctx.setdefault('_plugin_config', self.config)
                return func(ctx, data)
            try:
                result = run_with_timeout(_call, timeout=timeout)
            except PluginTimeoutError:
                _audit('capability_timeout', plugin=plugin_name, kind=kind, name=name)
                raise
            except PluginError:
                raise
            except Exception as exc:
                _audit('capability_error', plugin=plugin_name, kind=kind, name=name, error=str(exc))
                raise PluginError(f'plugin {plugin_name}.{name}: {exc}') from exc
            if output_schema is not None:
                errs = validate_schema(result, output_schema)
                if errs:
                    LOGGER.warning('plugin %s.%s output schema mismatch: %s', plugin_name, name, errs)
            _audit('capability_called', plugin=plugin_name, kind=kind, name=name)
            return result

        wrapped.__name__ = f'{plugin_name}.{name}'
        wrapped.__plugin__ = plugin_name
        wrapped.__capability__ = name
        wrapped.__kind__ = kind
        return wrapped


def _load_entrypoint(manifest, api):
    root = Path(manifest.get('root') if isinstance(manifest, dict) else getattr(manifest, 'root', None) or '.')
    entry = manifest.get('entrypoint')
    loaded = False
    errors = []
    if entry and ':' in entry:
        modname, attr = entry.split(':', 1)
        path = root / (modname + '.py')
        if path.exists():
            try:
                spec = importlib.util.spec_from_file_location(f'qf_plugin_{manifest["name"]}_{modname}', path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                _LOADED_MODULES[manifest['name']] = module
                target = getattr(module, attr, None)
                if callable(target):
                    if inspect.isclass(target):
                        instance = target(manifest, api)
                        if hasattr(instance, 'register'):
                            instance.register(api)
                    else:
                        target(api)
                    loaded = True
            except PluginError:
                raise
            except Exception as exc:
                errors.append(str(exc))
    if not loaded:
        for modfile in ('plugin.py', '__init__.py', 'main.py'):
            path = root / modfile
            if not path.exists():
                continue
            try:
                spec = importlib.util.spec_from_file_location(f'qf_plugin_{manifest["name"]}', path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                _LOADED_MODULES[manifest['name']] = module
                reg = getattr(module, 'register', None)
                if callable(reg):
                    reg(api)
                    loaded = True
                    break
                for cls_name in ('Plugin', 'QFPlugin', 'CapabilityPlugin'):
                    cls = getattr(module, cls_name, None)
                    if inspect.isclass(cls):
                        instance = cls(manifest, api)
                        if hasattr(instance, 'register'):
                            instance.register(api)
                        loaded = True
                        break
                if loaded:
                    break
            except PluginError:
                raise
            except Exception as exc:
                errors.append(str(exc))
    if not loaded and entry and not ':' in entry:
        path = root / (entry + '.py')
        if path.exists():
            try:
                spec = importlib.util.spec_from_file_location(f'qf_plugin_{manifest["name"]}', path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                _LOADED_MODULES[manifest['name']] = module
                reg = getattr(module, 'register', None)
                if callable(reg):
                    reg(api)
                    loaded = True
            except PluginError:
                raise
            except Exception as exc:
                errors.append(str(exc))
    if not loaded and errors:
        raise PluginLoadError(f'plugin {manifest["name"]}: failed to load entrypoint: {"; ".join(errors)}')


def _topological_sort(manifests):
    by_name = {m['name']: m for m in manifests}
    visited = set()
    temp = set()
    order = []
    def visit(m):
        name = m['name']
        if name in visited:
            return
        if name in temp:
            raise PluginDependencyError(f'circular plugin dependency at {name!r}')
        temp.add(name)
        for dep in (m.get('dependencies') or {}):
            if dep in by_name:
                visit(by_name[dep])
        temp.discard(name)
        visited.add(name)
        order.append(m)
    for m in sorted(manifests, key=lambda x: x['name']):
        visit(m)
    return order


def load_plugin(source, config_overrides=None, enable=True):
    manifest = source
    if not isinstance(source, dict):
        manifest = load_manifest(source)
    if isinstance(manifest, dict) and 'root' not in manifest:
        manifest = dict(manifest)
        manifest['root'] = '.'
    if not isinstance(manifest, dict):
        raise PluginValidationError('manifest must be mapping')
    name = manifest['name']
    if not manifest_compat_ok(manifest, QF_VERSION):
        raise PluginCompatibilityError(f'plugin {name} {manifest["version"]} requires QF {manifest["qf"]!r}, running {QF_VERSION}')
    for dep, spec in (manifest.get('dependencies') or {}).items():
        dl = str(dep).lower()
        if dl in ('qf', 'qf-core', 'core', 'qf_core'):
            if not _version_satisfies(QF_VERSION, spec):
                raise PluginCompatibilityError(f'plugin {name}: QF dependency {spec!r} not satisfied by {QF_VERSION}')
        else:
            if dep not in _PLUGINS:
                raise PluginDependencyError(f'plugin {name}: missing dependency {dep!r}')
            if not _PLUGINS[dep].get('enabled', True):
                raise PluginDependencyError(f'plugin {name}: dependency {dep!r} is disabled')
            if not _version_satisfies(_PLUGINS[dep].get('version'), spec):
                raise PluginCompatibilityError(f'plugin {name}: dependency {dep!r} version {_PLUGINS[dep].get("version")!r} does not satisfy {spec!r}')
    if name in _PLUGINS and _PLUGINS[name].get('enabled'):
        raise PluginConflictError(f'plugin {name!r} already loaded')
    try:
        cfg = resolve_config(manifest, (config_overrides or _CONFIG_OVERRIDES.get(name)))
    except PluginError:
        raise
    except Exception as exc:
        raise PluginValidationError(f'plugin {name}: config resolution failed: {exc}') from exc
    api = PluginAPI(name, manifest, cfg)
    try:
        _load_entrypoint(manifest, api)
    except PluginError:
        raise
    except Exception as exc:
        raise PluginLoadError(f'plugin {name}: entrypoint failed: {exc}') from exc
    record = {
        'name': name,
        'version': manifest['version'],
        'manifest': manifest,
        'config': cfg,
        'enabled': bool(enable),
        'loaded_at': time.time(),
        'capabilities': list(api.registered),
        'pinned_version': manifest['version'],
    }
    _PLUGINS[name] = record
    if name not in _PLUGIN_ORDER:
        _PLUGIN_ORDER.append(name)
    _audit('plugin_loaded', plugin=name, version=manifest['version'], enabled=enable)
    if enable:
        _audit('plugin_enabled', plugin=name)
    return {'ok': True, 'name': name, 'version': manifest['version'], 'enabled': record['enabled'],
            'capabilities': record['capabilities']}


def load_plugins(sources=None, paths=None, enable=True):
    if sources is None:
        manifests = discover_plugins(paths)
    else:
        manifests = []
        for s in sources:
            manifests.append(load_manifest(s) if not isinstance(s, dict) else s)
    ordered = _topological_sort(manifests)
    results = []
    for m in ordered:
        results.append(load_plugin(m, enable=enable))
    return results


def enable_plugin(name):
    if name not in _PLUGINS:
        raise PluginNotFoundError(f'plugin {name!r} not loaded')
    rec = _PLUGINS[name]
    manifest = rec['manifest']
    if not manifest_compat_ok(manifest, QF_VERSION):
        raise PluginCompatibilityError(f'plugin {name} incompatible with QF {QF_VERSION}')
    for dep in (manifest.get('dependencies') or {}):
        if dep in _PLUGINS and not _PLUGINS[dep].get('enabled', True):
            raise PluginDependencyError(f'plugin {name} requires disabled dependency {dep!r}')
    rec['enabled'] = True
    _audit('plugin_enabled', plugin=name)
    return {'name': name, 'enabled': True}


def disable_plugin(name):
    if name not in _PLUGINS:
        raise PluginNotFoundError(f'plugin {name!r} not loaded')
    dependents = [n for n, r in _PLUGINS.items()
                  if n != name and name in (r['manifest'].get('dependencies') or {})
                  and r.get('enabled', True)]
    if dependents:
        raise PluginConflictError(f'cannot disable plugin {name!r}; required by: {", ".join(sorted(dependents))}')
    _PLUGINS[name]['enabled'] = False
    _audit('plugin_disabled', plugin=name)
    return {'name': name, 'enabled': False}


def pin_plugin(name, version=None):
    if name not in _PLUGINS:
        raise PluginNotFoundError(f'plugin {name!r} not loaded')
    rec = _PLUGINS[name]
    if version is not None and version != rec['version']:
        raise PluginConflictError(f'plugin {name!r} pinned to {rec["version"]!r}, requested {version!r}')
    rec['pinned_version'] = rec['version']
    return {'name': name, 'pinned_version': rec['pinned_version']}


def list_plugins():
    return [{'name': r['name'], 'version': r['version'], 'enabled': r['enabled'],
             'capabilities': r['capabilities'], 'pinned_version': r.get('pinned_version')}
            for r in _PLUGINS.values()]


def get_plugin(name):
    if name not in _PLUGINS:
        raise PluginNotFoundError(f'plugin {name!r} not loaded')
    return _PLUGINS[name]


def plugin_info(name):
    return get_plugin(name)


def is_enabled(name):
    return _PLUGINS.get(name, {}).get('enabled', False)


def unload_plugin(name):
    if name not in _PLUGINS:
        raise PluginNotFoundError(f'plugin {name!r} not loaded')
    for cap, owner in list(_CAPABILITY_OWNERS.items()):
        if owner == name:
            try:
                from hms.services.qf_queries import QUERIES, PYTHON_QUERIES
                QUERIES.pop(cap, None)
                PYTHON_QUERIES.pop(cap, None)
                _FALLBACK_QUERIES.pop(cap, None)
            except Exception:
                pass
            try:
                from hms.capabilities.registry import COMMANDS, PYTHON_COMMANDS
                COMMANDS.pop(cap, None)
                PYTHON_COMMANDS.pop(cap, None)
                _FALLBACK_COMMANDS.pop(cap, None)
            except Exception:
                pass
            del _CAPABILITY_OWNERS[cap]
    del _PLUGINS[name]
    if name in _PLUGIN_ORDER:
        _PLUGIN_ORDER.remove(name)
    _LOADED_MODULES.pop(name, None)
    _audit('plugin_unloaded', plugin=name)
    return {'name': name, 'unloaded': True}


def reset_plugins():
    for name in list(_PLUGINS.keys()):
        unload_plugin(name)
    _PLUGINS.clear()
    _PLUGIN_ORDER.clear()
    _LOADED_MODULES.clear()
    _CAPABILITY_OWNERS.clear()
    _CONFIG_OVERRIDES.clear()


class DryRunHarness:
    def __init__(self, plugin_name=None):
        self.plugin_name = plugin_name
        self.calls = []

    def run(self, name, context=None, payload=None):
        ctx = dict(context or {})
        ctx['_dry_run'] = True
        self.calls.append({'name': name, 'context': ctx, 'payload': payload or {}})
        try:
            from hms.services.qf_queries import QUERIES
            if name in QUERIES:
                return QUERIES[name](ctx, payload or {})
        except Exception:
            pass
        if name in _FALLBACK_QUERIES:
            return _FALLBACK_QUERIES[name](ctx, payload or {})
        try:
            from hms.capabilities.registry import COMMANDS
            if name in COMMANDS:
                return COMMANDS[name](ctx, payload or {})
        except Exception:
            pass
        if name in _FALLBACK_COMMANDS:
            return _FALLBACK_COMMANDS[name](ctx, payload or {})
        raise PluginNotFoundError(f'capability {name!r} not registered')


class MockCapability:
    def __init__(self, name, return_value=None, side_effect=None):
        self.name = name
        self.return_value = return_value
        self.side_effect = side_effect
        self.calls = []

    def __call__(self, context, payload=None):
        self.calls.append((context, payload))
        if self.side_effect:
            raise self.side_effect
        return self.return_value


class LocalFixtureAdapter:
    def __init__(self, fixtures=None):
        if isinstance(fixtures, (str, Path)):
            p = Path(fixtures)
            if p.is_file():
                import yaml
                self.fixtures = yaml.safe_load(p.read_text()) or {}
            elif p.is_dir():
                self.fixtures = {}
                for f in p.glob('*.yaml'):
                    import yaml
                    self.fixtures.update(yaml.safe_load(f.read_text()) or {})
            else:
                self.fixtures = {}
        else:
            self.fixtures = fixtures or {}

    def get(self, key, default=None):
        return self.fixtures.get(key, default)

    def query(self, name, context=None, params=None):
        return self.fixtures.get(name, None)


class QFPlugin:
    name = None
    version = None

    def __init__(self, manifest, api):
        self.manifest = manifest if isinstance(manifest, dict) else dict(manifest)
        self.api = api
        if not self.name:
            self.name = self.manifest.get('name')
        if not self.version:
            self.version = self.manifest.get('version')

    def register(self, api):
        raise NotImplementedError

    def configure(self, config):
        pass

    def health(self):
        return {'ok': True, 'name': self.name, 'version': self.version}


Plugin = QFPlugin
PluginBase = QFPlugin
CapabilityPlugin = QFPlugin


def service_entry_for_plugin(plugin_name, capability, kind='query'):
    return {'kind': kind, 'provider': 'plugin', 'plugin': plugin_name,
            'capability': capability, 'permission': None}


# Aliases for alternate naming
PluginManifest = dict
PluginLoader = None


def load_plugin_manifest(path):
    return load_manifest(path)


__all__ = [
    'QFPlugin', 'Plugin', 'PluginBase', 'CapabilityPlugin', 'PluginAPI',
    'DryRunHarness', 'MockCapability', 'LocalFixtureAdapter',
    'PluginError', 'PluginManifestError', 'PluginValidationError', 'PluginCompatibilityError',
    'PluginConflictError', 'PluginNotFoundError', 'PluginLoadError', 'PluginTimeoutError',
    'PluginSchemaError', 'PluginPermissionError', 'PluginSecretError', 'PluginDependencyError',
    'normalize_manifest', 'load_manifest', 'manifest_compat_ok', 'validate_schema',
    'resolve_config', 'run_with_timeout', 'discover_plugins', 'load_plugin', 'load_plugins',
    'enable_plugin', 'disable_plugin', 'pin_plugin', 'list_plugins', 'get_plugin', 'plugin_info',
    'is_enabled', 'unload_plugin', 'reset_plugins', 'register_audit_hook',
    'service_entry_for_plugin', 'QF_VERSION',
]


def run_query(name, context=None, params=None):
    context = context or {}
    params = params or {}
    try:
        from hms.services.qf_queries import run_query as _rq
        return _rq(name, context, params)
    except Exception as exc:
        if name in _FALLBACK_QUERIES:
            try:
                return _FALLBACK_QUERIES[name](context, params)
            except Exception:
                raise
        # If capability is registered by a plugin, surface original error
        if name in _CAPABILITY_OWNERS:
            raise
        raise PluginNotFoundError(f'query {name!r} not registered') from exc


def run_command(name, context=None, data=None):
    context = context or {}
    data = data or {}
    try:
        from hms.capabilities.registry import run_command as _rc
        return _rc(name, context, data)
    except Exception as exc:
        if name in _FALLBACK_COMMANDS:
            try:
                return _FALLBACK_COMMANDS[name](context, data)
            except Exception:
                raise
        if name in _CAPABILITY_OWNERS:
            raise
        raise PluginNotFoundError(f'command {name!r} not registered') from exc
