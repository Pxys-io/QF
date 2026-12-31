"""Public SDK for QF connector/capability plugins (issue #58, P1.22).

Third-party packs and isolated agents build against this module.  It defines
the stable error taxonomy, the typed capability schema validator, the plugin
base class, a local-only fixture adapter and a pure dry-run/mock test harness.

The runtime that discovers, validates, loads/unloads and invokes plugins lives
in :mod:`hms.services.qf_plugins`.  Keeping the runtime import out of this
module lets plugin code import the SDK without booting Flask or touching a
database.
"""
from __future__ import annotations

import copy
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from hms.capabilities.registry import WorkflowError

API_VERSION = 1

# ---------------------------------------------------------------------------
# Error taxonomy (stable codes; all errors map into QF WorkflowError)
# ---------------------------------------------------------------------------


class PluginError(WorkflowError):
    """Base class for every plugin error with a stable machine-readable code."""

    code = 'plugin.error'

    def __init__(self, message: str, *, plugin: str | None = None,
                 capability: str | None = None,
                 details: dict | None = None):
        super().__init__(message)
        self.plugin = plugin
        self.capability = capability
        self.details = dict(details or {})

    def to_dict(self) -> dict:
        payload = {
            'code': self.code,
            'error': str(self),
            'plugin': self.plugin,
            'capability': self.capability,
        }
        if self.details:
            payload['details'] = self.details
        return payload


class PluginManifestError(PluginError):
    code = 'plugin.manifest_invalid'


class PluginValidationError(PluginError):
    """Request/response or schema validation failure."""

    code = 'plugin.validation_error'


class PluginDiscoveryError(PluginError):
    code = 'plugin.discovery_error'


class PluginCompatibilityError(PluginError):
    code = 'plugin.incompatible'


class PluginDependencyError(PluginError):
    code = 'plugin.dependency_error'


class PluginConflictError(PluginError):
    code = 'plugin.conflict'


class PluginPermissionError(PluginError):
    code = 'plugin.permission_denied'


class PluginTimeoutError(PluginError):
    code = 'plugin.timeout'


class PluginExecutionError(PluginError):
    code = 'plugin.execution_error'


class PluginConfigError(PluginError):
    code = 'plugin.config_error'


class PluginLoadError(PluginError):
    code = 'plugin.load_error'


class PluginSecurityError(PluginError):
    code = 'plugin.security_error'


class PluginNotFoundError(PluginError):
    code = 'plugin.not_found'


class PluginVersionError(PluginError):
    code = 'plugin.version_mismatch'


class PluginDisabledError(PluginError):
    code = 'plugin.disabled'


# ---------------------------------------------------------------------------
# Schema validation (typed request/response contract)
# ---------------------------------------------------------------------------

_SCHEMA_TYPES = {
    'object', 'array', 'string', 'integer', 'number', 'boolean', 'null',
}
_SCHEMA_ANNOTATIONS = {
    'title', 'description', 'examples', 'default', 'secret', '$id',
    '$schema', 'deprecated', 'readOnly', 'writeOnly',
}
_SCHEMA_KEYWORDS = {
    'type', 'properties', 'required', 'additionalProperties', 'items',
    'enum', 'const', 'minimum', 'maximum', 'exclusiveMinimum',
    'exclusiveMaximum', 'minLength', 'maxLength', 'pattern', 'minItems',
    'maxItems', 'uniqueItems', 'minProperties', 'maxProperties', 'anyOf',
    'oneOf', 'allOf', 'not', 'nullable', '$ref', '$defs', 'definitions',
    'format', 'multipleOf',
}


def _is_number(value) -> bool:
    return (isinstance(value, (int, float))
            and not isinstance(value, bool))


def _matches_type(value, expected: str) -> bool:
    if expected == 'object':
        return isinstance(value, dict)
    if expected == 'array':
        return isinstance(value, (list, tuple))
    if expected == 'string':
        return isinstance(value, str)
    if expected == 'integer':
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == 'number':
        return _is_number(value)
    if expected == 'boolean':
        return isinstance(value, bool)
    if expected == 'null':
        return value is None
    return False


def _resolve_ref(ref: str, root: dict) -> Any:
    if not isinstance(ref, str) or not ref.startswith('#/'):
        raise PluginValidationError(
            f'Unsupported schema $ref {ref!r}; only local refs are allowed.')
    node: Any = root
    for raw_part in ref[2:].split('/'):
        part = raw_part.replace('~1', '/').replace('~0', '~')
        if isinstance(node, dict) and part in node:
            node = node[part]
        else:
            raise PluginValidationError(f'Unresolved schema $ref {ref!r}.')
    return node


def validate_schema_definition(schema: Any, path: str = '$', *,
                               root: dict | None = None) -> None:
    """Validate a declarative JSON-schema subset used by plugin contracts."""
    if isinstance(schema, bool):
        return
    if not isinstance(schema, dict):
        raise PluginManifestError(
            f'{path}: schema must be a mapping or boolean.')
    if root is None:
        root = schema
    unknown = set(schema) - _SCHEMA_KEYWORDS - _SCHEMA_ANNOTATIONS
    # Allow x-* extension metadata but reject misspelled keywords so authors
    # catch broken contracts at manifest validation time.
    bad = sorted(key for key in unknown if not str(key).startswith('x-'))
    if bad:
        raise PluginManifestError(
            f'{path}: unknown schema keyword(s): {", ".join(bad)}')
    if 'type' in schema:
        expected = schema['type']
        values = expected if isinstance(expected, list) else [expected]
        if not values or any(value not in _SCHEMA_TYPES for value in values):
            raise PluginManifestError(
                f'{path}: invalid schema type {expected!r}.')
    if 'properties' in schema:
        props = schema['properties']
        if not isinstance(props, dict):
            raise PluginManifestError(f'{path}.properties must be a mapping.')
        for name, subschema in props.items():
            if not isinstance(name, str) or not name:
                raise PluginManifestError(
                    f'{path}.properties keys must be non-empty strings.')
            validate_schema_definition(
                subschema, f'{path}.properties.{name}', root=root)
    if 'required' in schema:
        required = schema['required']
        if (not isinstance(required, list)
                or any(not isinstance(item, str) or not item
                       for item in required)):
            raise PluginManifestError(
                f'{path}.required must be a list of non-empty strings.')
    if 'additionalProperties' in schema:
        extra = schema['additionalProperties']
        if not isinstance(extra, (bool, dict)):
            raise PluginManifestError(
                f'{path}.additionalProperties must be a boolean or schema.')
        if isinstance(extra, dict):
            validate_schema_definition(
                extra, f'{path}.additionalProperties', root=root)
    if 'items' in schema:
        items = schema['items']
        if isinstance(items, list):
            for index, item in enumerate(items):
                validate_schema_definition(
                    item, f'{path}.items[{index}]', root=root)
        else:
            validate_schema_definition(items, f'{path}.items', root=root)
    if 'enum' in schema:
        if not isinstance(schema['enum'], list) or not schema['enum']:
            raise PluginManifestError(
                f'{path}.enum must be a non-empty list.')
    if 'pattern' in schema:
        if not isinstance(schema['pattern'], str):
            raise PluginManifestError(f'{path}.pattern must be a string.')
        try:
            re.compile(schema['pattern'])
        except re.error as exc:
            raise PluginManifestError(
                f'{path}.pattern is not a valid regular expression: {exc}')
    for key in ('minimum', 'maximum', 'exclusiveMinimum',
                'exclusiveMaximum', 'multipleOf'):
        if key in schema and not _is_number(schema[key]):
            raise PluginManifestError(f'{path}.{key} must be a number.')
    for key in ('minLength', 'maxLength', 'minItems', 'maxItems',
                'minProperties', 'maxProperties'):
        if key in schema:
            value = schema[key]
            if (not isinstance(value, int) or isinstance(value, bool)
                    or value < 0):
                raise PluginManifestError(
                    f'{path}.{key} must be a non-negative integer.')
    for key in ('anyOf', 'oneOf', 'allOf'):
        if key in schema:
            branches = schema[key]
            if not isinstance(branches, list) or not branches:
                raise PluginManifestError(
                    f'{path}.{key} must be a non-empty list.')
            for index, branch in enumerate(branches):
                validate_schema_definition(
                    branch, f'{path}.{key}[{index}]', root=root)
    if 'not' in schema:
        validate_schema_definition(schema['not'], f'{path}.not', root=root)
    for key in ('$defs', 'definitions'):
        if key in schema:
            defs = schema[key]
            if not isinstance(defs, dict):
                raise PluginManifestError(f'{path}.{key} must be a mapping.')
            for name, subschema in defs.items():
                validate_schema_definition(
                    subschema, f'{path}.{key}.{name}', root=root)
    if '$ref' in schema:
        ref = schema['$ref']
        if not isinstance(ref, str) or not ref.startswith('#/'):
            raise PluginManifestError(
                f'{path}.$ref must be a local JSON pointer reference.')
        _resolve_ref(ref, root)


def _schema_error(path: str, message: str,
                  capability: str | None = None) -> PluginValidationError:
    return PluginValidationError(
        f'{path}: {message}', capability=capability)


def validate_payload(value: Any, schema: Any, *, root_schema: dict | None = None,
                     path: str = '$', capability: str | None = None) -> Any:
    """Validate *value* against the contract schema, returning it unchanged.

    Supports the documented JSON-schema subset with local ``$ref`` only.
    Raises :class:`PluginValidationError` with an exact value path on failure.
    """
    root = root_schema if root_schema is not None else (
        schema if isinstance(schema, dict) else {})
    if schema is True or schema is None:
        return value
    if schema is False:
        raise _schema_error(path, 'no value is allowed here', capability)
    if not isinstance(schema, dict):
        raise _schema_error(path, 'schema must be a mapping', capability)

    if '$ref' in schema:
        ref_schema = _resolve_ref(schema['$ref'], root)
        validate_payload(value, ref_schema, root_schema=root, path=path,
                         capability=capability)
        siblings = {key: item for key, item in schema.items()
                    if key != '$ref'}
        if siblings:
            validate_payload(value, siblings, root_schema=root, path=path,
                             capability=capability)
        return value

    if value is None and schema.get('nullable') is True:
        return value

    if 'type' in schema:
        allowed = schema['type']
        allowed = allowed if isinstance(allowed, list) else [allowed]
        if not any(_matches_type(value, name) for name in allowed):
            raise _schema_error(
                path,
                f'expected {" or ".join(allowed)}, got {type(value).__name__}',
                capability)

    if 'allOf' in schema:
        for index, branch in enumerate(schema['allOf']):
            validate_payload(value, branch, root_schema=root,
                             path=path, capability=capability)
    if 'anyOf' in schema:
        failures = []
        for branch in schema['anyOf']:
            try:
                validate_payload(value, branch, root_schema=root, path=path,
                                 capability=capability)
                break
            except PluginValidationError as exc:
                failures.append(str(exc))
        else:
            raise _schema_error(
                path, 'value does not match any allowed schema', capability)
    if 'oneOf' in schema:
        matches = 0
        for branch in schema['oneOf']:
            try:
                validate_payload(value, branch, root_schema=root, path=path,
                                 capability=capability)
                matches += 1
            except PluginValidationError:
                pass
        if matches != 1:
            raise _schema_error(
                path, f'value must match exactly one schema (matched {matches})',
                capability)
    if 'not' in schema:
        try:
            validate_payload(value, schema['not'], root_schema=root, path=path,
                             capability=capability)
        except PluginValidationError:
            pass
        else:
            raise _schema_error(path, 'value matches a forbidden schema',
                                capability)

    if 'enum' in schema:
        if not any(value == item and type(value) is type(item)
                   for item in schema['enum']):
            raise _schema_error(
                path, f'value must be one of {schema["enum"]!r}', capability)
    if 'const' in schema and value != schema['const']:
        raise _schema_error(
            path, f'value must equal {schema["const"]!r}', capability)

    if _is_number(value):
        if 'minimum' in schema and value < schema['minimum']:
            raise _schema_error(
                path, f'value must be >= {schema["minimum"]}', capability)
        if 'maximum' in schema and value > schema['maximum']:
            raise _schema_error(
                path, f'value must be <= {schema["maximum"]}', capability)
        if 'exclusiveMinimum' in schema and value <= schema['exclusiveMinimum']:
            raise _schema_error(
                path, f'value must be > {schema["exclusiveMinimum"]}',
                capability)
        if 'exclusiveMaximum' in schema and value >= schema['exclusiveMaximum']:
            raise _schema_error(
                path, f'value must be < {schema["exclusiveMaximum"]}',
                capability)
        if 'multipleOf' in schema and schema['multipleOf']:
            quotient = value / schema['multipleOf']
            if abs(quotient - round(quotient)) > 1e-9:
                raise _schema_error(
                    path, f'value must be a multiple of {schema["multipleOf"]}',
                    capability)

    if isinstance(value, str):
        if 'minLength' in schema and len(value) < schema['minLength']:
            raise _schema_error(
                path, f'string must be at least {schema["minLength"]} characters',
                capability)
        if 'maxLength' in schema and len(value) > schema['maxLength']:
            raise _schema_error(
                path, f'string must be at most {schema["maxLength"]} characters',
                capability)
        if 'pattern' in schema and re.search(schema['pattern'], value) is None:
            raise _schema_error(
                path, f'string does not match pattern {schema["pattern"]!r}',
                capability)
        fmt = schema.get('format')
        if fmt == 'date' and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            raise _schema_error(path, 'string must be an ISO date', capability)
        if fmt == 'date-time' and 'T' not in value:
            raise _schema_error(path, 'string must be an ISO date-time',
                                capability)
        if fmt == 'email' and '@' not in value:
            raise _schema_error(path, 'string must be an email address',
                                capability)

    if isinstance(value, (list, tuple)):
        if 'minItems' in schema and len(value) < schema['minItems']:
            raise _schema_error(
                path, f'array must contain at least {schema["minItems"]} items',
                capability)
        if 'maxItems' in schema and len(value) > schema['maxItems']:
            raise _schema_error(
                path, f'array must contain at most {schema["maxItems"]} items',
                capability)
        if schema.get('uniqueItems'):
            seen = []
            for item in value:
                if item in seen:
                    raise _schema_error(
                        path, 'array items must be unique', capability)
                seen.append(item)
        items = schema.get('items')
        if isinstance(items, list):
            for index, (item, item_schema) in enumerate(zip(value, items)):
                validate_payload(item, item_schema, root_schema=root,
                                 path=f'{path}[{index}]', capability=capability)
        elif items is not None:
            for index, item in enumerate(value):
                validate_payload(item, items, root_schema=root,
                                 path=f'{path}[{index}]', capability=capability)

    if isinstance(value, dict):
        required = schema.get('required') or []
        for name in required:
            if name not in value:
                raise _schema_error(
                    path, f'missing required field {name!r}', capability)
        props = schema.get('properties') or {}
        for name, item in value.items():
            child_path = f'{path}.{name}'
            if name in props:
                validate_payload(item, props[name], root_schema=root,
                                 path=child_path, capability=capability)
            elif schema.get('additionalProperties') is False:
                raise _schema_error(
                    path, f'unexpected field {name!r}', capability)
            elif isinstance(schema.get('additionalProperties'), dict):
                validate_payload(item, schema['additionalProperties'],
                                 root_schema=root, path=child_path,
                                 capability=capability)
        if 'minProperties' in schema and len(value) < schema['minProperties']:
            raise _schema_error(
                path, f'object must have at least {schema["minProperties"]} fields',
                capability)
        if 'maxProperties' in schema and len(value) > schema['maxProperties']:
            raise _schema_error(
                path, f'object must have at most {schema["maxProperties"]} fields',
                capability)

    return value


# ---------------------------------------------------------------------------
# Plugin base class, fixture adapter and test harness
# ---------------------------------------------------------------------------


class Plugin:
    """Base class for a plugin entrypoint.

    Subclasses implement :meth:`register` and receive a registrar exposing
    ``query``/``command`` decorators plus ``service``/``connector``/``seeder``/
    ``model`` registration helpers.  The manifest is the contract: every
    declared query, command, service, connector, seeder and model must be
    registered with the exact name and every registered capability must be
    declared.
    """

    api_version = API_VERSION

    def register(self, registry) -> None:  # pragma: no cover - interface
        raise NotImplementedError


class FixtureAdapter:
    """Local-only fixture adapter for plugin tests and offline examples.

    It loads JSON/YAML fixtures from a local mapping or file and never opens a
    network connection.  It is intentionally small so plugins can swap it for
    a real external connector without changing their contract tests.
    """

    def __init__(self, fixtures: Any = None, *, source: str | Path | None = None):
        self._fixtures: dict = {}
        if source is not None:
            self._fixtures = self._load_file(Path(source))
        elif isinstance(fixtures, dict):
            self._fixtures = copy.deepcopy(fixtures)
        elif fixtures is not None:
            raise PluginConfigError('FixtureAdapter fixtures must be a mapping.')

    @staticmethod
    def _load_file(path: Path) -> dict:
        if not path.is_file():
            raise PluginConfigError(f'Fixture file not found: {path}')
        if path.suffix.lower() == '.json':
            import json
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
            except Exception as exc:
                raise PluginConfigError(f'Invalid JSON fixture {path}: {exc}') from exc
        else:
            try:
                import yaml
                data = yaml.safe_load(path.read_text(encoding='utf-8'))
            except Exception as exc:
                raise PluginConfigError(f'Invalid YAML fixture {path}: {exc}') from exc
        if not isinstance(data, dict):
            raise PluginConfigError(f'Fixture root must be a mapping: {path}')
        return data

    def lookup(self, key: str, default=None):
        if isinstance(self._fixtures.get('items'), dict) and key in self._fixtures['items']:
            return copy.deepcopy(self._fixtures['items'][key])
        if key in self._fixtures:
            return copy.deepcopy(self._fixtures[key])
        if default is not None:
            return copy.deepcopy(default)
        raise PluginExecutionError(f'No fixture entry for {key!r}.')

    def list(self, key: str = 'items'):
        value = self._fixtures.get(key)
        if isinstance(value, dict):
            return [
                {'key': name, **(entry if isinstance(entry, dict) else {'value': entry})}
                for name, entry in sorted(value.items())
            ]
        if isinstance(value, list):
            return copy.deepcopy(value)
        return []

    def call(self, operation: str, payload: dict | None = None) -> dict:
        """Return a deterministic local response for *operation*.

        A fixture file may contain ``operations: {name: {response: ...}}`` or a
        plain response mapping under ``operations.name``.
        """
        operations = self._fixtures.get('operations') or {}
        if isinstance(operations, dict) and operation in operations:
            response = operations[operation]
            if isinstance(response, dict) and 'response' in response:
                response = response['response']
            result = copy.deepcopy(response)
            if isinstance(result, dict) and payload is not None:
                if result.get('echo'):
                    result['echo'] = copy.deepcopy(payload)
            return result
        raise PluginExecutionError(
            f"Fixture adapter has no operation {operation!r}.")


def make_actor(permissions=(), *, actor_id: int = 1, admin: bool = False,
               role_name: str = 'PluginTestRole') -> SimpleNamespace:
    """Build a minimal actor object for permission-aware plugin tests."""
    perms = {str(name): True for name in permissions}
    role = SimpleNamespace(
        name=role_name,
        is_db_admin=bool(admin),
        permissions=perms,
        table_permissions={},
        module_permissions={},
    )
    return SimpleNamespace(id=actor_id, role=role)


class PluginTestHarness:
    """Pure dry-run/mock harness for a plugin directory.

    Loads the plugin into the runtime with an isolated temporary state file,
    provides capability calls with a fake actor, and unloads on exit.  It needs
    no external SaaS, network or database.
    """

    def __init__(self, plugin_path: str | Path, *,
                 actor: SimpleNamespace | None = None,
                 config_overrides: dict | None = None):
        self.plugin_path = Path(plugin_path)
        self.actor = actor
        self.config_overrides = config_overrides
        self.name: str | None = None
        self._loaded_by_harness = False
        self._temp_dir = None

    def __enter__(self):
        import tempfile

        from hms.services import qf_plugins

        self._temp_dir = tempfile.TemporaryDirectory(prefix='qf-plugin-test-')
        state_path = Path(self._temp_dir.name) / 'plugins.lock.yaml'
        handle = qf_plugins.load_plugin(
            self.plugin_path, state_path=state_path, ignore_state=True,
            config_overrides=self.config_overrides)
        self.name = handle.name
        self._loaded_by_harness = handle.newly_loaded
        return self

    def __exit__(self, exc_type, exc, tb):
        from hms.services import qf_plugins

        try:
            if self.name and self._loaded_by_harness:
                qf_plugins.unload_plugin(self.name)
        finally:
            if self._temp_dir is not None:
                self._temp_dir.cleanup()
                self._temp_dir = None
        return False

    def _context(self, actor=None) -> dict:
        selected = actor if actor is not None else self.actor
        return {'actor': selected, 'session': {}}

    def query(self, name: str, payload: dict | None = None, *,
              actor=None) -> Any:
        from hms.services import qf_plugins
        return qf_plugins.call_capability(
            'query', name, self._context(actor), payload or {})

    def command(self, name: str, payload: dict | None = None, *,
                actor=None) -> Any:
        from hms.services import qf_plugins
        return qf_plugins.call_capability(
            'command', name, self._context(actor), payload or {})

    def dry_run(self, kind: str, name: str, payload: dict | None = None, *,
                actor=None) -> dict:
        """Validate existence, permission and input schema without executing."""
        from hms.services import qf_plugins
        return qf_plugins.dry_run_capability(
            kind, name, self._context(actor), payload or {})

    def config(self) -> dict:
        from hms.services import qf_plugins
        return qf_plugins.get_plugin_config(self.name)

    def capabilities(self, kind: str | None = None) -> list[dict]:
        from hms.services import qf_plugins
        return qf_plugins.list_capabilities(self.name, kind=kind)


__all__ = [
    'API_VERSION', 'FixtureAdapter', 'Plugin', 'PluginTestHarness',
    'make_actor', 'validate_payload', 'validate_schema_definition',
    'PluginError', 'PluginManifestError', 'PluginValidationError',
    'PluginDiscoveryError', 'PluginCompatibilityError', 'PluginDependencyError',
    'PluginConflictError', 'PluginPermissionError', 'PluginTimeoutError',
    'PluginExecutionError', 'PluginConfigError', 'PluginLoadError',
    'PluginSecurityError', 'PluginNotFoundError', 'PluginVersionError',
    'PluginDisabledError',
]
