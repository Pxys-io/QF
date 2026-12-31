# QF connector and capability plugin SDK (P1.22)

Plugins are versioned, local capability packages that extend Qrokflow without
adding page-specific routes, templates or Python feature modules. A plugin
declares its queries, commands, services, connectors, seeders and models in a
`qf-plugin.yaml` manifest, implements them against the public SDK in
`hms/services/qf_plugin_sdk.py`, and is discovered/loaded by the generic
runtime in `hms/services/qf_plugins.py`.

The reference implementation is [`packs/plugin_example`](../packs/plugin_example):
it has no network or external SaaS surface and uses local YAML fixtures.

## 1. Package layout and manifest

```text
my_plugin/
  qf-plugin.yaml        # required contract and declarations
  plugin.py             # entrypoint module (any safe relative module path)
  fixtures/data.yaml    # optional local fixtures
  README.md
```

`qf-plugin.yaml` (or `qf-plugin.yml`) is a strict mapping. Unknown keys,
unknown capability keys, invalid capability names and misspelled schema
keywords are rejected at manifest validation time.

| Key | Required | Meaning |
|---|---|---|
| `name` | yes | Plugin identity, `[A-Za-z][A-Za-z0-9_-]{0,63}`; unique across discovery roots. |
| `version` | yes | Semantic-style version (`1`, `1.0` or `1.0.0` with optional suffix). |
| `api_version` | no | SDK API version; defaults to `1` and must equal `API_VERSION`. `sdk_version` is accepted as an alias. |
| `qf` | no | QF compatibility range checked with `qf_packs.version_satisfies`; default `>=1.1,<2.0`. An incompatible range is a `PluginCompatibilityError`. |
| `entrypoint` | yes | Safe relative module path + attribute, e.g. `plugin.py:ExamplePlugin` or `plugin.py:register`. Traversal, absolute paths, backslashes, NULs and symlinked escapes are rejected. |
| `description`, `author`, `license`, `homepage`, `metadata` | no | Documentation/metadata only. |
| `enabled` | no | Default enabled state (boolean, default `true`). |
| `dependencies` | no | Mapping `plugin-name -> version range` resolved before load (see section 5). |
| `permissions` | no | List of permission names, or mapping `permission -> human description`. Every permission used by a capability must be listed here. |
| `queries`, `commands` | no | Mapping `capability-name -> capability contract` (section 3). |
| `services`, `connectors`, `seeders` | no | Lists (or mapping keys) of names the entrypoint will register. |
| `models` | no | Mapping or list of model names/locators; declared models may be resolved from the entrypoint or a relative module locator. |
| `config`, `config_defaults` | no | Default config mapping (section 4). |
| `config_schema` | no | Typed schema for the resolved config; validated after defaults and secret resolution. |
| `timeout` | no | Default capability timeout in seconds, `> 0` and `<= 300` (default `30`). |

Each query/command contract accepts:
`description`, `input` (aliases `schema`, `request`), `output` (alias
`response`), `permission` (aliases `permissions`, `any_permissions`),
`all_permissions`, `timeout`, `version`.

The manifest is authoritative: a decorator may fill an omitted field, but it
cannot disagree with a declared schema, permission, timeout or version. The
runtime also verifies that every declared query/command/service/connector/
seeder/model is registered and that no undeclared capability is registered.

Example (`packs/plugin_example/qf-plugin.yaml`):

```yaml
name: plugin_example
version: 1.0.0
api_version: 1
qf: ">=1.1,<2.0"
entrypoint: plugin.py:ExamplePlugin
enabled: true
permissions:
  plugin_example.view: View example plugin data
  plugin_example.manage: Run example plugin commands
config_schema:
  type: object
  additionalProperties: false
  properties:
    greeting: {type: string, default: Hello from plugin_example}
    token: {type: string, default: ""}
queries:
  example.ping:
    permission: plugin_example.view
    input:
      type: object
      additionalProperties: false
      properties:
        name: {type: string, minLength: 1, maxLength: 64}
    output:
      type: object
      required: [message, plugin, version]
      properties:
        message: {type: string}
        plugin: {type: string}
        version: {type: string}
commands:
  example.touch:
    permission: plugin_example.manage
    input:
      type: object
      additionalProperties: false
      required: [item]
      properties:
        item: {type: string, minLength: 1}
    output:
      type: object
      required: [item, count, touched]
services: [example.health]
connectors: [example.local]
config:
  greeting: Hello from plugin_example
  token: ""
```

## 2. Entrypoint and registration API

Subclass `Plugin` (or expose a `register(registry)` function) and register
handlers synchronously with `(context, payload)` signatures:

```python
from hms.services.qf_plugin_sdk import Plugin

class ExamplePlugin(Plugin):
    def register(self, registry):
        @registry.query('example.ping')
        def ping(context, payload):
            return {'message': 'pong'}

        @registry.command('example.touch')
        def touch(context, payload):
            return {'touched': True}

        def health(context, payload=None):
            return {'status': 'ok'}
        registry.service('example.health', health)
        registry.connector('example.local', object())
```

`registry` is `qf_plugins.PluginRegistrar` with:

| Method | Purpose |
|---|---|
| `query(name, **options)` / `command(name, **options)` | Decorators registering a capability handler; returns the handler. |
| `register_query(name, func, **options)` / `register_command(name, func, **options)` | Non-decorator equivalents. |
| `service(name, func)` | Register a callable service (`qf_plugins.call_service`). |
| `connector(name, connector)` | Register a connector object for local fixtures or an external adapter. |
| `seeder(name, func)` | Register a `qf_seeders` seeder (available to `ensure:`). |
| `model(name, cls)` | Register a model class in `qf_models.MODELS` and `hms.models`. |

Handlers must be synchronous, JSON-serializable in their return value, and
must accept `context` and `payload`. Queries/commands are also wrapped into the
generic `QUERIES`/`COMMANDS` registries for QF pages; plugin capabilities are
kept out of the legacy `PYTHON_QUERIES`/`PYTHON_COMMANDS` registries so the
builder does not classify them as migration debt.

## 3. Typed schema contracts and validation

`input` and `output` use a documented JSON-schema subset, validated up front by
`validate_schema_definition` and at runtime by `validate_payload`:

- types: `object`, `array`, `string`, `integer`, `number`, `boolean`, `null`;
  `type` may be a list; `nullable: true` allows `null`;
- object: `properties`, `required`, `additionalProperties` (boolean or schema),
  `minProperties`, `maxProperties`;
- array: `items` (schema or tuple form), `minItems`, `maxItems`, `uniqueItems`;
- string: `minLength`, `maxLength`, `pattern`, `format` (`date`, `date-time`,
  `email`);
- number: `minimum`, `maximum`, `exclusiveMinimum`, `exclusiveMaximum`,
  `multipleOf`;
- composition: `const`, `enum`, `allOf`, `anyOf`, `oneOf`, `not`, local
  `$ref` / `$defs` / `definitions` (no remote references);
- annotations: `title`, `description`, `examples`, `default`, `secret`,
  `deprecated`, `readOnly`, `writeOnly`, `x-*`.

Request payloads are validated before the handler runs; response payloads are
validated after it returns. Failures raise `PluginValidationError` (`code:
plugin.validation_error`) with a JSON-path style message such as
`$.item: string must be at least 1 characters`.

## 4. Configuration and secrets

The effective config is resolved in this order:

1. manifest `config` / `config_defaults`;
2. runtime overrides (`config_overrides` at load, or `set_plugin_config`);
3. schema defaults from `config_schema`;
4. recursive secret resolution over strings, lists and nested objects.

Secret reference syntax:

- `env:VAR` or `${env:VAR}` — entire string becomes the environment variable
  value; an embedded `prefix-${env:VAR}-suffix` is interpolated;
- `secret:VAR` or `${secret:VAR}` — resolved from the environment variable
  (the runtime treats it as a secret-backed lookup and never logs values).

A missing reference fails closed with `PluginConfigError` (`plugin.config_error`)
and no partial plugin load. The resolved config is validated against
`config_schema` and is available as `self.config` inside `Plugin` subclasses
and via `get_plugin_config`. Overrides persisted by `set_plugin_config` are
merged over manifest defaults on subsequent loads.

## 5. Discovery, dependencies, enable/disable and pinning

### Discovery and boot

`hms.create_app()` and `create_builder_app()` call `qf_plugins.load_plugins
(strict=False)` before schema migration/page-runtime validation. A broken
optional plugin is logged and skipped; core boot and pages never fail because
of a plugin. `register_page_runtime()` also calls the loader defensively for
code paths that construct a runtime directly.

Search paths, in order:

- `QF_PLUGIN_DIRS` (colon-separated list) when set;
- otherwise `<QF_APP_DIR>/packs`, `<QF_APP_DIR>/plugins`, then the repository
  `packs/` directory.

`QF_PLUGINS` (comma-separated names) filters the discovered set when set.
`__pycache__` directories are ignored. Plugins are loaded in dependency order
via topological sort; duplicate plugin names across roots, invalid/broken
manifests, missing entrypoints, load failures and undeclared registrations are
reported as typed errors. `discover_plugins` is strict; `load_plugins
(..., strict=True)` raises the first error after leaving no partial state,
while `strict=False` records the error and continues with healthy plugins.

### Dependencies

`dependencies` maps plugin name to a version range:

```yaml
dependencies:
  plugin_example: ">=1.0,<2.0"
```

Dependencies must already be loaded (or be loaded earlier in the same
discovery batch) and satisfy the range. Missing plugins, unsatisfied versions
and dependency cycles raise `PluginDependencyError`; a failed dependent load
rolls back completely.

### Conflicts and atomic rollback

A query/command name already owned by a core registry entry or another plugin
raises `PluginConflictError` (`plugin.conflict`). Models, seeders and services
also reject duplicate/conflicting names. Before a load, the runtime snapshots
the generic registries, seeder registry, model registry, `sys.modules` entries
and `hms.models` attributes. Any failure restores every snapshot, removes
temp modules and leaves no stale owner or disabled handle.

### Install, enable, disable, pin, state

Persistent state lives in `qf/plugins.lock.yaml` for a project or the
`QF_PLUGIN_STATE` path (default repository `qf/plugins.lock.yaml`):

```python
from hms.services import qf_plugins

qf_plugins.install_plugin('path/to/plugin', root=project, enable=True,
                          overwrite=False)
qf_plugins.load_plugins([project / 'packs'])
qf_plugins.disable_plugin('plugin_example')
qf_plugins.enable_plugin('plugin_example')
qf_plugins.pin_plugin('plugin_example')            # pin current version
qf_plugins.pin_plugin('plugin_example', '1.0.0')   # must match available
qf_plugins.unload_plugin('plugin_example')
```

- `install_plugin` validates manifest/entrypoint confinement and copies the
  plugin directory into `<root>/packs/<name>` (skipping caches); reinstalling
  the same version is idempotent, while a different version requires
  `overwrite=True` or raises `PluginConflictError`.
- `disable_plugin` unloads and marks state disabled; subsequent discovery skips
  it. `enable_plugin` loads before persisting the enabled state.
- `pin_plugin` records `pinned_version` in state. Loading a plugin whose
  manifest version (or installed state version) differs raises
  `PluginVersionError` (`plugin.version_mismatch`).
- `unload_plugin` removes capabilities, wrappers, models, seeders and loaded
  modules for that plugin while preserving other plugins.

### Security boundary

Entrypoints and model locators must stay inside the plugin root. Paths are
resolved and checked before import; `..` segments, absolute paths, Windows
separators and symlinked files that resolve outside the plugin root raise
`PluginSecurityError` before execution. Plugins are trusted local code once
loaded; the SDK does not sandbox Python execution.

## 6. Calling plugins from QF services and pages

Declarative services can bind to plugin capabilities using `provider: plugin`:

```yaml
services:
  example.ping_service:
    kind: query
    provider: plugin
    plugin: plugin_example
    capability: example.ping
    permission: plugin_example.view
    result:
      message: result.message

  example.touch_service:
    kind: command
    provider: plugin
    plugin: plugin_example
    capability: example.touch
    permission: plugin_example.manage
    required: [item]
```

- `plugin` (or `service`) names the loaded plugin;
- `capability` (or `service_name`) names the query/command capability;
- `result` maps the capability result to the service response;
- service-level `permission` / `permissions` / `all_permissions` /
  `any_permissions` are enforced in addition to the capability's own
  permission;
- outer YAML command contracts (`defaults`, `required`, `validate`) run before
  the plugin handler; outer query wrappers/actions also pass their permission
  spec into capability invocation;
- plugin `provider: plugin` commands bypass Bend laws because Bend validates
  QF command writes, not arbitrary external plugin contracts; QF-engine
  (`provider: qf`) commands remain Bend-validated.

Query/command specs may also use `service:` or `service_name:` to reference
either a plugin-registered wrapper or a declarative plugin service. If the
named service is not a plugin/engine binding, the language falls back to an
exact registered plugin capability name. Inline specs can alternatively provide
`plugin:` + optional `capability:` (or `service_name:`).

Permissions are fail-closed: a missing actor, missing permission, or a
permission not declared consistently in manifest and capability is denied with
`PluginPermissionError`. `enable/disable` state is also checked at call time
(`PluginDisabledError`). Calls from `run_query_spec`/`run_command_spec` honor
outer permission specs; `run_query`/`run_command` enforce service-level and
capability-level permissions.

## 7. Errors, timeouts, logging and hooks

All plugin errors derive from `PluginError` (itself a QF `WorkflowError`) and
carry `plugin`, `capability`, `details`, `to_dict()` and a stable `code`:

| Class | Code |
|---|---|
| `PluginManifestError` | `plugin.manifest_invalid` |
| `PluginValidationError` | `plugin.validation_error` |
| `PluginDiscoveryError` | `plugin.discovery_error` |
| `PluginCompatibilityError` | `plugin.incompatible` |
| `PluginDependencyError` | `plugin.dependency_error` |
| `PluginConflictError` | `plugin.conflict` |
| `PluginPermissionError` | `plugin.permission_denied` |
| `PluginTimeoutError` | `plugin.timeout` |
| `PluginExecutionError` | `plugin.execution_error` |
| `PluginConfigError` | `plugin.config_error` |
| `PluginLoadError` | `plugin.load_error` |
| `PluginSecurityError` | `plugin.security_error` |
| `PluginNotFoundError` | `plugin.not_found` |
| `PluginVersionError` | `plugin.version_mismatch` |
| `PluginDisabledError` | `plugin.disabled` |

Timeouts are per capability (contract `timeout`) falling back to the manifest
timeout. On the main thread the runtime uses `SIGALRM` where available; in
worker threads (or when signals are unusable) it runs the handler in a daemon
thread and injects a `BaseException` into the worker so busy Python loops are
interrupted, then raises `PluginTimeoutError`. Unhandled handler exceptions map
to `PluginExecutionError` with the original exception type in `details`. Both
successful and failed calls emit lifecycle/call/error events and audit entries
through `LOGGER` and `register_hook`:

```python
qf_plugins.register_hook('before_call', callback)
qf_plugins.register_hook('after_call', callback)
qf_plugins.register_hook('error', callback)
qf_plugins.register_hook('lifecycle', callback)
```

Event payloads include plugin, version, capability, kind, actor id, outcome,
duration in milliseconds and error code where applicable.

## 8. Dry-run, fixture adapter and test harness

`hms.services.qf_plugin_sdk` is importable without Flask or a database:

- `PluginTestHarness(plugin_path, actor=..., config_overrides=...)` loads a
  plugin into an isolated temporary state file and unloads it on exit.
  Methods: `query(name, payload, actor=None)`, `command(...)`, `dry_run(kind,
  name, payload)` (validates existence, permissions and input schema without
  running the handler), `config()`, `capabilities(kind=None)`.
- `make_actor(permissions, actor_id=1, admin=False)` builds a minimal actor
  object for permission-aware tests.
- `FixtureAdapter({...})` or `FixtureAdapter(source=path)` loads local
  YAML/JSON mappings and provides `lookup(key)`, `list(key='items')` and
  deterministic `call(operation, payload)` responses; it never opens a network
  connection.
- `validate_schema_definition(schema)` and `validate_payload(value, schema)`
  validate contracts standalone.
- `dry_run_capability(kind, name, context, payload)` is the runtime entry point
  behind the harness `dry_run`.

Example:

```python
from hms.services.qf_plugin_sdk import PluginTestHarness, make_actor

actor = make_actor(['plugin_example.view', 'plugin_example.manage'])
with PluginTestHarness('packs/plugin_example', actor=actor) as h:
    assert h.query('example.ping', {'name': 'QF'})['message'] == \
        'Hello from plugin_example, QF!'
    assert h.dry_run('command', 'example.touch', {'item': 'alpha'})['valid']
```

The example plugin's own contract test lives at
`packs/plugin_example/tests/test_plugin_example.py`; the full acceptance and
FSO-defect regression suite is `tests/qf_plugins.py` (run by
`tests/run_all.sh`).

## 9. Builder support

The visual builder's Services screen treats `provider: plugin` as a first-class
provider:

- the service list shows a plugin badge, plugin/capability names and lock counts
  (`declarative`, `connector`, `plugin`);
- the service editor offers `plugin` in the provider selector and fields for
  `plugin` and `capability`; save validates through `qf_services
  .validate_definition`;
- running a plugin service invokes the generic `run_qf_service.py` helper with
  the same plugin runtime (the builder boot loads enabled plugins).

## 10. Verification

```bash
/tmp/qf-venv/bin/python tests/qf_plugins.py
/tmp/qf-venv/bin/python packs/plugin_example/tests/test_plugin_example.py
```

`tests/qf_plugins.py` covers manifest/schema validation, boot/install/enable/
disable integration, fail-closed permissions, service and capability permission
consistency, entrypoint/path confinement, duplicate/discovery errors, atomic
rollback, version pinning, model registration, recursive config secrets,
timeout interruption on both the signal and worker-thread paths, hooks/audit,
dry-run/fixtures and YAML service dispatch.
