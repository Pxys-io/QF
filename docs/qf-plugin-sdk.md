# QF Connector and Capability Plugin SDK (P1.22)

Plugins are versioned connector/capability packs that extend QF without
touching core. The runtime lives in `hms/services/qf_plugin.py` (aliases:
`qf_plugin_sdk`, `qf_plugins`, `qf_capability_plugin`, `plugin`, `plugin_sdk`,
`capability_plugin`).

## Manifest (`qf-plugin.yaml`)

```yaml
name: my_plugin
version: 1.0.0
qf: ">=1.0,<2.0"
description: Example plugin
dependencies: {}
permissions:
  - view_patients
config_schema:
  type: object
  properties:
    greeting: { type: string }
  additionalProperties: false
config:
  greeting: "hello"
entrypoint: plugin:register
queries:
  - my_plugin.echo
commands:
  - my_plugin.touch
services: []
connectors: []
seeders: []
models: []
capabilities: []
timeout: 30
metadata: {}
```

Fields: `name`, `version`, `qf`/`qf_compat`, `description`, `dependencies`,
`queries`, `commands`, `services`, `connectors`, `seeders`, `models`,
`capabilities`, `permissions`, `config_schema`/`configSchema`, `config`,
`entrypoint`/`entry_point`, `timeout`, `metadata`. Capabilities may also be
nested under `provides:`.

## Entrypoint protocol

A plugin module exposes either `register(api)` or a class `Plugin`/`QFPlugin`/
`CapabilityPlugin` with a `register(api)` method. Base class `QFPlugin`
(`Plugin`, `PluginBase`, `CapabilityPlugin`) is provided.

```python
def register(api):
    api.register_query("my_plugin.echo", echo,
                      input_schema={...}, output_schema={...},
                      permission="view_patients")
    api.register_command("my_plugin.touch", touch, ...)
```

`PluginAPI` methods: `register_query`, `register_command`, `register_service`,
`register_connector`, `register_seeder`, `register_provider`, `config_value`,
`secret`.

## Discovery and loading

- `discover_plugins(paths=None)` scans plugin directories.
- `load_plugin(source, config_overrides=None, enable=True)` loads one plugin.
- `load_plugins(sources=None, paths=None, enable=True)` loads many in
  dependency order.
- `enable_plugin`, `disable_plugin`, `pin_plugin`, `unload_plugin`,
  `reset_plugins`, `list_plugins`, `get_plugin`, `plugin_info`, `is_enabled`.

## Schema validation

JSON-Schema-like validation via `validate_schema(value, schema)`. Input is
validated before execution; invalid input raises `PluginSchemaError`. Output
mismatches are logged.

## Permissions

Each capability may declare `permission`/`permissions`. Manifest must declare
all used permissions. Missing permission raises `PluginPermissionError`.

## Secrets and config

Config supports `$secret`, `$env`, `${ENV}` references. `resolve_config`
validates against `config_schema`. `PluginAPI.secret(key)` resolves
`QF_PLUGIN_<NAME>_<KEY>` env vars.

## Errors

`PluginError`, `PluginManifestError`, `PluginValidationError`,
`PluginCompatibilityError`, `PluginConflictError`, `PluginNotFoundError`,
`PluginLoadError`, `PluginTimeoutError`, `PluginSchemaError`,
`PluginPermissionError`, `PluginSecretError`, `PluginDependencyError`.

## Test harness

- `DryRunHarness` runs a capability in dry-run mode.
- `MockCapability` records calls and returns canned values.
- `LocalFixtureAdapter` loads YAML fixtures for offline tests.

## Services integration

QF services (`qf/services/*.yaml`) can reference a plugin:

```yaml
services:
  my.echo:
    kind: query
    provider: plugin
    plugin: my_plugin
    capability: my_plugin.echo
```

## Compatibility

`QF_VERSION` is compared against manifest `qf` spec using
`version_satisfies`. Incompatible versions raise
`PluginCompatibilityError`.

## Core boot without plugin

Core never imports a plugin at startup; missing plugins are skipped and logged.
