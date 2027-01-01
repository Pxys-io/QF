"""Plugin SDK tests (P1.22)."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import importlib.util
_spec = importlib.util.spec_from_file_location('qf_plugin', ROOT / 'hms' / 'services' / 'qf_plugin.py')
P = importlib.util.module_from_spec(_spec)
assert _spec and _spec.loader
sys.modules['qf_plugin'] = P
_spec.loader.exec_module(P)

def ok(name):
    print(f'OK {name}')


# Manifest validation
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    bad = tmp / 'bad'
    bad.mkdir()
    (bad / 'qf-plugin.yaml').write_text('name: 123\nversion: 1.0.0\n', encoding='utf-8')
    try:
        P.load_manifest(bad)
        raise SystemExit('bad manifest should fail')
    except P.PluginManifestError:
        pass
    ok('broken manifest rejected')

# Incompatible QF version
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    src = tmp / 'plug'
    src.mkdir()
    (src / 'qf-plugin.yaml').write_text(
        'name: badqf\nversion: 1.0.0\nqf: ">=9.0,<10.0"\n', encoding='utf-8')
    (src / 'plugin.py').write_text('def register(api):\n    pass\n', encoding='utf-8')
    try:
        P.load_plugin(src)
        raise SystemExit('incompat should fail')
    except P.PluginCompatibilityError:
        pass
    ok('incompatible QF version rejected')

# Duplicate capability
P.reset_plugins()
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    src = tmp / 'dup1'
    src.mkdir()
    (src / 'qf-plugin.yaml').write_text(
        'name: dup1\nversion: 1.0.0\nqueries: [dup.cap]\nentrypoint: plugin:register\n', encoding='utf-8')
    (src / 'plugin.py').write_text(
        'def register(api):\n    api.register_query("dup.cap", lambda c,p: {"ok": True})\n', encoding='utf-8')
    P.load_plugin(src)
    src2 = tmp / 'dup2'
    src2.mkdir()
    (src2 / 'qf-plugin.yaml').write_text(
        'name: dup2\nversion: 1.0.0\nqueries: [dup.cap]\nentrypoint: plugin:register\n', encoding='utf-8')
    (src2 / 'plugin.py').write_text(
        'def register(api):\n    api.register_query("dup.cap", lambda c,p: {"ok": True})\n', encoding='utf-8')
    try:
        P.load_plugin(src2)
        raise SystemExit('duplicate should fail')
    except P.PluginConflictError:
        pass
    ok('duplicate capability rejected')

# Load example plugin
P.reset_plugins()
example = ROOT / 'packs' / 'plugin_example'
res = P.load_plugin(example)
assert res['ok'] is True
assert res['name'] == 'plugin_example'
assert P.is_enabled('plugin_example') is True
ok('example plugin loads and enables')

# Schema validation
try:
    P.run_query('plugin_example.echo', {}, {'name': 123})
    raise SystemExit('schema should fail')
except P.PluginSchemaError:
    pass
ok('input schema validation rejects bad type')

# Successful query
out = P.run_query('plugin_example.echo', {}, {'name': 'alice'})
assert out['message'] == 'hello from plugin, alice!'
ok('plugin query callable with schema validation')

# Dry-run harness
h = P.DryRunHarness()
dr = h.run('plugin_example.echo', {}, {'name': 'bob'})
assert dr['dry_run'] is True
ok('dry-run harness works')

# Command
cout = P.run_command('plugin_example.touch', {}, {'id': 5})
assert cout['touched'] is True
ok('plugin command callable')

# Disable/enable
P.disable_plugin('plugin_example')
assert P.is_enabled('plugin_example') is False
P.enable_plugin('plugin_example')
assert P.is_enabled('plugin_example') is True
ok('enable/disable works')

# Pinning
pin = P.pin_plugin('plugin_example')
assert pin['pinned_version'] == '1.0.0'
ok('version pinning works')

# Local fixture adapter
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    (tmp / 'f.yaml').write_text('plugin_example.echo: {hello: world}\n', encoding='utf-8')
    adapter = P.LocalFixtureAdapter(tmp)
    assert adapter.get('plugin_example.echo') == {'hello': 'world'}
    ok('local fixture adapter works')

ok('core boots without plugin (module loadable via importlib)')

print('ALL PLUGIN TESTS PASSED')
