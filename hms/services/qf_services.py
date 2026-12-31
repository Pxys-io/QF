"""Declarative QF services.

A service is a named query or command stored in the project itself:

    qf/services/*.yaml
    services:
      financial.deposit_balance:
        kind: query
        provider: qf          # qf | connector
        permission: view_billing
        spec:                  # any QF query/command spec
          compose: ...
        result:                # optional output mapping
          balance: "totals.deposits - totals.applied - totals.refunds"

`provider: qf` executes entirely through the QF language. `provider: connector`
is an explicit migration marker for a service still backed by a Python
connector; it is visible and editable in the builder instead of being hidden in
Python.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
KINDS = ('query', 'command')
PROVIDERS = ('qf', 'connector', 'plugin')
_CACHE: dict[str, tuple[tuple, dict]] = {}


class QFServiceError(Exception):
    """A declarative service definition is invalid."""


def services_dir() -> Path:
    value = os.environ.get('QF_SERVICES_DIR')
    if value:
        return Path(value).resolve()
    if os.environ.get('QF_APP_DIR'):
        return Path(os.environ['QF_APP_DIR']).resolve() / 'qf' / 'services'
    if os.environ.get('QF_DB_DIR'):
        return Path(os.environ['QF_DB_DIR']).resolve().parent / 'services'
    return ROOT / 'qf' / 'services'


def _signature(folder: Path) -> tuple:
    if not folder.is_dir():
        return ()
    parts = []
    for path in sorted(folder.glob('*.yaml')) + sorted(folder.glob('*.yml')):
        try:
            stat = path.stat()
            parts.append((str(path), stat.st_mtime_ns, stat.st_size))
        except OSError:
            parts.append((str(path), 0, 0))
    return tuple(parts)


def load_services(folder: str | Path | None = None) -> dict[str, dict]:
    base = Path(folder).resolve() if folder is not None else services_dir()
    signature = _signature(base)
    key = str(base)
    cached = _CACHE.get(key)
    if cached and cached[0] == signature:
        return cached[1]
    services: dict[str, dict] = {}
    for path in sorted(base.glob('*.yaml')) + sorted(base.glob('*.yml')):
        with path.open(encoding='utf-8') as handle:
            data = yaml.load(handle, Loader=LOADER) or {}
        if not isinstance(data, dict):
            raise QFServiceError(f'{path}: top level must be a mapping')
        entries = data.get('services') or {}
        if not isinstance(entries, dict):
            raise QFServiceError(f'{path}: services must be a mapping')
        for name, entry in entries.items():
            name = str(name).strip()
            if name in services:
                raise QFServiceError(f'{path}: duplicate service {name!r}')
            if not isinstance(entry, dict):
                raise QFServiceError(f'{path}:{name}: service must be a mapping')
            services[name] = {**entry, '_source': path.name}
    _CACHE[key] = (signature, services)
    return services


def resolve(name: str, kind: str | None = None) -> dict | None:
    entry = load_services().get(name)
    if entry is None:
        return None
    entry_kind = entry.get('kind', 'query')
    if entry_kind == 'both':
        if kind not in ('query', 'command'):
            return entry
        if entry.get('provider') == 'plugin':
            return {**entry, 'kind': kind}
        spec_key = 'command_spec' if kind == 'command' else 'spec'
        if not entry.get(spec_key):
            return None
        return {**entry, 'kind': kind, 'spec': entry[spec_key]}
    if kind and entry_kind != kind:
        return None
    return entry


EXTERNAL_SERVICES = {'clinical.codes', 'clinical.code_systems'}


def is_external(name: str, entry: dict) -> bool:
    return bool(entry.get('external')) or name in EXTERNAL_SERVICES


def internal_connectors(services: dict | None = None) -> list[str]:
    services = services if services is not None else load_services()
    return sorted(name for name, entry in services.items()
                  if entry.get('provider') == 'connector'
                  and not is_external(name, entry))


def validate_definition(name: str, entry: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(entry, dict):
        return [f'{name}: service must be a mapping']
    kind = entry.get('kind', 'query')
    if kind not in KINDS + ('both',):
        errors.append(f'{name}: kind must be query, command or both')
    provider = entry.get('provider', 'qf')
    if provider not in PROVIDERS:
        errors.append(f'{name}: provider must be qf, connector or plugin')
    if provider == 'qf':
        if kind == 'both':
            for key in ('spec', 'command_spec'):
                if not isinstance(entry.get(key), dict) or not entry[key]:
                    errors.append(f'{name}: provider qf both needs {key} mapping')
        elif not isinstance(entry.get('spec'), dict) or not entry['spec']:
            errors.append(f'{name}: provider qf needs a spec mapping')
    elif provider == 'plugin':
        if not entry.get('plugin') and not entry.get('service'):
            errors.append(f'{name}: plugin needs a plugin name')
        for key in ('plugin', 'service', 'capability', 'service_name'):
            if key in entry and (not isinstance(entry[key], str)
                                 or not entry[key].strip()):
                errors.append(f'{name}: {key} must be a non-empty string')
    else:
        if not entry.get('service'):
            errors.append(f'{name}: connector needs a service/domain')
    if entry.get('result') is not None and not isinstance(entry['result'], dict):
        errors.append(f'{name}: result must be a mapping')
    return errors


def validate(folder: str | Path | None = None) -> list[str]:
    services = load_services(folder)
    errors: list[str] = []
    for name, entry in services.items():
        errors.extend(validate_definition(name, entry))
    return errors


def _apply_result(mapping: dict | None, result: Any, context: dict,
                  payload: dict) -> Any:
    if not mapping:
        return result
    from hms.services.qf_language import safe_eval
    scope = {'result': result, 'params': payload, 'context': context}
    if isinstance(result, dict):
        scope.update(result)
    output = {}
    for key, source in mapping.items():
        if isinstance(source, dict):
            if 'expr' in source:
                output[key] = safe_eval(source['expr'], scope)
            elif 'param' in source:
                output[key] = payload.get(source['param'], source.get('default'))
            else:
                output[key] = source.get('value')
        elif isinstance(source, str):
            output[key] = safe_eval(source, scope)
        else:
            output[key] = source
    return output


def _service_spec(entry: dict) -> dict:
    spec = dict(entry.get('spec') or {})
    for key in ('permission', 'permissions', 'all_permissions',
                'any_permissions', 'db_guard'):
        if key in entry and key not in spec:
            spec[key] = entry[key]
    return spec


def _connector_spec(name: str, entry: dict) -> dict:
    spec = {'service': entry.get('service') or 'domain.system',
            'service_name': entry.get('service_name') or name}
    spec.update(entry.get('contract') or {})
    return spec


def _apply_plugin_command_contract(spec: dict, context: dict,
                                   data: dict) -> dict:
    if not any(key in spec for key in ('defaults', 'required', 'validate')):
        return data
    from hms.services.qf_language import (
        QFLanguageError, _command_value, expression_scope, safe_eval)
    params = dict(data)
    for key, source in (spec.get('defaults') or {}).items():
        if data.get(key) in (None, ''):
            data[key] = _command_value(source, data, params, context, {})
    missing = [name for name in (spec.get('required') or [])
               if data.get(name) in (None, '')]
    if missing:
        raise QFLanguageError(
            'Missing required fields: ' + ', '.join(missing) + '.')
    scope = expression_scope(data=data, params=params, context=context)
    for rule in spec.get('validate') or []:
        if not safe_eval(rule.get('expr'), scope):
            raise QFLanguageError(rule.get('message', 'Validation failed.'))
    return data


def _call_plugin_service(kind: str, service_name: str, entry: dict,
                         context: dict, payload: dict,
                         outer_permission: dict | None = None) -> Any:
    from hms.services import qf_plugins
    return qf_plugins.call_plugin_service(
        kind, service_name, entry, context or {}, payload or {},
        outer_permission=outer_permission)


def query_override(spec: dict, context: dict,
                   params: dict) -> tuple[bool, Any]:
    """Return a declarative result when this query names a qf service."""
    name = (spec or {}).get('service_name')
    if not name:
        return False, None
    entry = resolve(name, 'query')
    if entry is None:
        return False, None
    provider = entry.get('provider', 'qf')
    params = dict(params or {})
    session = (context or {}).get('session') or {}
    if params.get('patient_id') in (None, '') and session.get('patient_context_id'):
        params['patient_id'] = session['patient_context_id']
    if provider == 'plugin':
        result = _call_plugin_service(
            'query', name, entry, context, params, outer_permission=spec)
        return True, _apply_result(entry.get('result'), result, context, params)
    if provider != 'qf':
        return False, None
    from hms.services.qf_language import run_query_spec
    result = run_query_spec(_service_spec(entry), context, params,
                                _skip_service=True)
    return True, _apply_result(entry.get('result'), result, context, params)


def command_override(spec: dict, context: dict,
                     data: dict) -> tuple[bool, Any]:
    name = (spec or {}).get('service_name')
    if not name:
        return False, None
    entry = resolve(name, 'command')
    if entry is None:
        return False, None
    provider = entry.get('provider', 'qf')
    if provider == 'plugin':
        data = _apply_plugin_command_contract(spec, context, data)
        result = _call_plugin_service(
            'command', name, entry, context, data, outer_permission=spec)
        return True, _apply_result(entry.get('result'), result, context, data)
    if provider != 'qf':
        return False, None
    from hms.services.qf_language import run_command_spec
    result = run_command_spec(_service_spec(entry), context, data,
                              _skip_service=True)
    return True, _apply_result(entry.get('result'), result, context, data)


def run_query(name: str, context: dict, params: dict | None = None, *,
              outer_permission: dict | None = None):
    entry = resolve(name, 'query')
    if entry is None:
        raise QFServiceError(f'unknown query service {name!r}')
    params = dict(params or {})
    session = (context or {}).get('session') or {}
    if params.get('patient_id') in (None, '') and session.get('patient_context_id'):
        params['patient_id'] = session['patient_context_id']
    if entry.get('provider') == 'plugin':
        result = _call_plugin_service(
            'query', name, entry, context, params,
            outer_permission=outer_permission)
    elif entry.get('provider') == 'connector':
        from hms.services.qf_language import run_query_spec
        result = run_query_spec(_connector_spec(name, entry), context, params,
                                _skip_service=True)
    else:
        from hms.services.qf_language import run_query_spec
        result = run_query_spec(_service_spec(entry), context, params,
                                _skip_service=True)
    return _apply_result(entry.get('result'), result, context, params)


def run_command(name: str, context: dict, data: dict | None = None, *,
                outer_permission: dict | None = None):
    entry = resolve(name, 'command')
    if entry is None:
        raise QFServiceError(f'unknown command service {name!r}')
    data = data or {}
    provider = entry.get('provider', 'qf')
    if provider == 'plugin':
        result = _call_plugin_service(
            'command', name, entry, context, data,
            outer_permission=outer_permission)
    else:
        from hms.capabilities.registry import WorkflowError
        from hms.services.qf_bend import BendError, validate_command
        try:
            validate_command(name, data)
        except BendError as exc:
            raise WorkflowError(str(exc)) from exc
        if provider == 'connector':
            from hms.services.qf_language import run_command_spec
            result = run_command_spec(_connector_spec(name, entry), context,
                                      data, _skip_service=True)
        else:
            from hms.services.qf_language import run_command_spec
            result = run_command_spec(_service_spec(entry), context, data,
                                      _skip_service=True)
    return _apply_result(entry.get('result'), result, context, data)
