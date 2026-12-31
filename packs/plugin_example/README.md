# plugin_example

Minimal QF connector/capability plugin (P1.22) with no external SaaS or
network surface. It demonstrates:

- `qf-plugin.yaml` manifest with API/QF compatibility, permission declarations,
  config schema, and typed query/command request/response contracts.
- A Python entrypoint built on `hms.services.qf_plugin_sdk.Plugin`.
- A local `FixtureAdapter` connector for deterministic offline tests.
- Query (`example.ping`, `example.catalog`) and command (`example.touch`)
  capabilities plus a callable service (`example.health`) and local connector.

The plugin is discovered from `packs/` at boot when enabled, or loaded in
isolation with `PluginTestHarness`:

```python
from hms.services.qf_plugin_sdk import PluginTestHarness, make_actor

with PluginTestHarness(
        'packs/plugin_example',
        actor=make_actor(['plugin_example.view', 'plugin_example.manage'])) as h:
    assert h.query('example.ping', {'name': 'QF'})['message'].startswith('Hello')
    assert h.command('example.touch', {'item': 'alpha'})['touched'] is True
```
