"""Connector/capability plugin SDK and runtime tests (issue #58, P1.22).

Covers the acceptance contract plus every FSO blocking defect:
- YAML service definitions call plugin queries/commands without Bend laws.
- Boot discovery/load/enable/disable is wired into create_app.
- Permissions fail closed and enforce both capability and service permissions.
- Entrypoints are confined to the plugin root (traversal + symlink escape).
- Broken loads roll back completely, broken manifests/duplicates fail clearly.
- Version pinning, models, nested config secrets and hard timeouts are enforced.
- Public SDK schema validation, fixture adapter and dry-run harness work offline.
"""
from __future__ import annotations

import copy
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_TMP_ROOT = Path(tempfile.mkdtemp(prefix='qf-plugin-tests-'))
os.environ['DATABASE_URL'] = f'sqlite:///{_TMP_ROOT / "plugins.db"}'
os.environ['QF_AUTO_MIGRATE'] = '0'
os.environ['QF_PACKS'] = ''
os.environ.pop('QF_PLUGINS', None)
os.environ.pop('QF_PLUGIN_DIRS', None)
os.environ.pop('QF_PLUGIN_STATE', None)
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from hms.services import qf_models, qf_plugins, qf_services  # noqa: E402
from hms.services.qf_plugin_sdk import (  # noqa: E402
    FixtureAdapter, Plugin, PluginCompatibilityError, PluginConfigError,
    PluginConflictError, PluginDependencyError, PluginDiscoveryError,
    PluginExecutionError, PluginLoadError, PluginManifestError,
    PluginNotFoundError, PluginPermissionError, PluginSecurityError,
    PluginTestHarness, PluginTimeoutError, PluginValidationError,
    PluginVersionError, make_actor, validate_payload,
    validate_schema_definition,
)
from hms.services.qf_language import (  # noqa: E402
    QFLanguageError, run_command_spec, run_query_spec,
)
from hms.services.qf_queries import (  # noqa: E402
    PYTHON_QUERIES, QUERIES, run_query as run_registered_query,
)
from hms.capabilities.registry import (  # noqa: E402
    COMMANDS, PYTHON_COMMANDS, run_command as run_registered_command,
)


def ok(message: str) -> None:
    print(f'OK {message}')


def expect(exc_type, fn, *, contains: str | None = None):
    try:
        fn()
    except exc_type as exc:
        if contains is not None:
            assert contains in str(exc), (contains, str(exc))
        return exc
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f'expected {exc_type.__name__}, got {type(exc).__name__}: {exc}'
        ) from exc
    raise AssertionError(f'expected {exc_type.__name__}, nothing was raised')


DEFAULT_BODY = '''
def register(registry):
    @registry.query('demo.ping')
    def ping(context, payload):
        return {'ok': True, 'name': payload.get('name', 'plugin')}

    @registry.command('demo.touch')
    def touch(context, payload):
        return {'ok': True, 'item': payload.get('item', 'x')}
'''


def write_plugin(base: Path, name: str = 'demo', version: str = '1.0.0', *,
                 manifest_extra: dict | None = None,
                 manifest: dict | None = None,
                 body: str | None = None,
                 files: dict[str, str] | None = None) -> Path:
    folder = base / name
    folder.mkdir(parents=True, exist_ok=True)
    if manifest is None:
        manifest = {
            'name': name,
            'version': version,
            'api_version': 1,
            'qf': '>=1.1,<2.0',
            'description': f'{name} test plugin',
            'entrypoint': 'plugin.py:register',
            'permissions': ['demo.view', 'demo.manage'],
            'queries': {
                'demo.ping': {
                    'permission': 'demo.view',
                    'input': {
                        'type': 'object',
                        'additionalProperties': False,
                        'properties': {'name': {'type': 'string'}},
                    },
                    'output': {'type': 'object'},
                },
            },
            'commands': {
                'demo.touch': {
                    'permission': 'demo.manage',
                    'input': {
                        'type': 'object',
                        'additionalProperties': False,
                        'properties': {'item': {'type': 'string'}},
                    },
                    'output': {'type': 'object'},
                },
            },
        }
        if manifest_extra:
            manifest = copy.deepcopy(manifest)
            manifest.update(manifest_extra)
    (folder / 'qf-plugin.yaml').write_text(
        yaml.safe_dump(manifest, sort_keys=False), encoding='utf-8')
    if body is not None or not (folder / 'plugin.py').exists():
        (folder / 'plugin.py').write_text(
            DEFAULT_BODY if body is None else body, encoding='utf-8')
    for rel, content in (files or {}).items():
        target = folder / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding='utf-8')
    return folder


def service_dir(services: dict) -> Path:
    folder = _TMP_ROOT / f'services-{next(tempfile._get_candidate_names())}'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'services.yaml').write_text(
        yaml.safe_dump({'services': services}, sort_keys=False),
        encoding='utf-8')
    os.environ['QF_SERVICES_DIR'] = str(folder)
    qf_services._CACHE.clear()
    return folder


# ---------------------------------------------------------------------------
# 1. Public SDK: schema validation, fixture adapter, error taxonomy
# ---------------------------------------------------------------------------
schema = {
    '$defs': {
        'point': {
            'type': 'object',
            'required': ['x', 'y'],
            'additionalProperties': False,
            'properties': {
                'x': {'type': 'number', 'minimum': 0},
                'y': {'type': 'integer'},
            },
        },
    },
    'type': 'object',
    'required': ['point', 'label'],
    'additionalProperties': False,
    'properties': {
        'point': {'$ref': '#/$defs/point'},
        'label': {'type': 'string', 'minLength': 2, 'pattern': '^[a-z]+$'},
        'tags': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 2},
        'kind': {'enum': ['a', 'b']},
    },
}
validate_schema_definition(schema)
validate_payload({'point': {'x': 1.5, 'y': 2}, 'label': 'ab', 'tags': ['t'],
                  'kind': 'a'}, schema)
err = expect(PluginValidationError,
             lambda: validate_payload(
                 {'point': {'x': -1, 'y': 'no'}, 'label': 'A'},
                 schema, capability='demo'))
assert err.code == 'plugin.validation_error'
expect(PluginManifestError,
       lambda: validate_schema_definition(
           {'type': 'object', 'properties': {'x': {'typo': 1}}}))
expect(PluginManifestError,
       lambda: validate_schema_definition({'type': 'wat'}))

fixtures = FixtureAdapter({'items': {'a': {'label': 'Alpha'}},
                           'operations': {'echo': {'response': {'ok': True}}}})
assert fixtures.lookup('a') == {'label': 'Alpha'}
assert fixtures.list('items') == [{'key': 'a', 'label': 'Alpha'}]
assert fixtures.call('echo') == {'ok': True}
expect(PluginExecutionError, lambda: fixtures.call('missing'))
ok('SDK schema validation, fixture adapter and error taxonomy')

# ---------------------------------------------------------------------------
# 2. Example plugin: harness, dry-run, registry wrappers, permissions, errors
# ---------------------------------------------------------------------------
actor = make_actor(['plugin_example.view', 'plugin_example.manage'])
example = ROOT / 'packs' / 'plugin_example'
with PluginTestHarness(example, actor=actor) as h:
    assert h.name == 'plugin_example'
    result = h.query('example.ping', {'name': 'QF'})
    assert result == {
        'message': 'Hello from plugin_example, QF!',
        'plugin': 'plugin_example',
        'version': '1.0.0',
    }, result
    catalog = h.query('example.catalog', {})
    assert [item['key'] for item in catalog['items']] == ['alpha', 'beta']
    touched = h.command('example.touch', {'item': 'alpha', 'count': 2})
    assert touched == {'item': 'alpha', 'count': 2, 'touched': True}, touched
    assert h.dry_run('command', 'example.touch', {'item': 'alpha'})['valid']
    assert h.config()['greeting'] == 'Hello from plugin_example'
    caps = h.capabilities()
    assert {item['name'] for item in caps} == {
        'example.ping', 'example.catalog', 'example.touch'}
    service = qf_plugins.call_service('example.health', {'actor': actor})
    assert service == {'status': 'ok', 'plugin': 'plugin_example'}
    # Registered in the generic registries for pages, but not Python connector
    # registries that the builder materialises as legacy connector services.
    assert 'example.ping' in QUERIES
    assert 'example.ping' not in PYTHON_QUERIES
    assert 'example.touch' in COMMANDS
    assert 'example.touch' not in PYTHON_COMMANDS
    assert run_registered_query('example.ping', {'actor': actor},
                                {'name': 'Registry'})['message'].startswith(
        'Hello from plugin_example')
    assert run_registered_command('example.touch', {'actor': actor},
                                  {'item': 'z'})['item'] == 'z'
    # Permissions fail closed (actor None or missing permission).
    expect(PluginPermissionError,
           lambda: qf_plugins.call_capability(
               'query', 'example.ping', {'actor': None, 'session': {}}, {}))
    expect(PluginPermissionError,
           lambda: h.query('example.ping', {}, actor=make_actor(['other'])))
    expect(PluginPermissionError,
           lambda: h.command('example.touch', {'item': 'a'},
                             actor=make_actor(['plugin_example.view'])))
    # Request schema validation happens before the handler runs.
    err = expect(PluginValidationError,
                 lambda: h.command('example.touch', {'item': ''}))
    assert '$.item' in str(err)
    expect(PluginValidationError,
           lambda: h.query('example.ping', {'unknown': True}))
    expect(PluginNotFoundError,
           lambda: qf_plugins.call_capability('query', 'missing', {}, {}))
    # Dry-run validates without executing; a bad payload is rejected.
    expect(PluginValidationError,
           lambda: h.dry_run('command', 'example.touch', {'item': 123}))
    assert qf_plugins.plugin_for_service('example.ping') == 'plugin_example'
    assert qf_plugins.has_capability('query', 'example.ping')
    info = qf_plugins.list_plugins()
    assert info[0]['services'] == ['example.health']
    assert info[0]['connectors'] == ['example.local']
assert 'example.ping' not in QUERIES and 'example.touch' not in COMMANDS
assert not qf_plugins.plugin_names()
ok('example plugin harness, dry-run, registry wrappers and fail-closed permissions')

# ---------------------------------------------------------------------------
# 3. YAML service definitions call plugin capabilities (no Bend law needed)
# ---------------------------------------------------------------------------
service_dir({
    'example.ping_service': {
        'kind': 'query', 'provider': 'plugin', 'plugin': 'plugin_example',
        'capability': 'example.ping', 'permission': 'plugin_example.view',
        'result': {'message': 'result.message'},
    },
    'example.touch_service': {
        'kind': 'command', 'provider': 'plugin', 'plugin': 'plugin_example',
        'capability': 'example.touch', 'permission': 'plugin_example.manage',
    },
    'example.touch_service_extra': {
        'kind': 'command', 'provider': 'plugin', 'plugin': 'plugin_example',
        'capability': 'example.touch', 'permission': 'plugin_example.extra',
    },
})
assert qf_services.validate() == []
expect(PluginNotFoundError,
       lambda: qf_services.run_query('example.ping_service',
                                     {'actor': actor}, {'name': 'NoPlugin'}))
with PluginTestHarness(example, actor=actor) as h:
    assert qf_services.run_query(
        'example.ping_service', {'actor': actor}, {'name': 'Svc'}
    ) == {'message': 'Hello from plugin_example, Svc!'}
    assert qf_services.run_command(
        'example.touch_service', {'actor': actor}, {'item': 'a'}
    ) == {'item': 'a', 'count': 1, 'touched': True}
    assert run_query_spec(
        {'key': 'wrap.q', 'service_name': 'example.ping_service'},
        {'actor': actor}, {'name': 'Wrap'})['message'].endswith('Wrap!')
    assert run_command_spec(
        {'service_name': 'example.touch_service', 'required': ['item']},
        {'actor': actor}, {'item': 'wrap'})['item'] == 'wrap'
    expect(QFLanguageError,
           lambda: run_command_spec(
               {'service_name': 'example.touch_service',
                'required': ['item']}, {'actor': actor}, {}))
    assert run_query_spec(
        {'key': 'inline.q', 'service': 'example.ping_service',
         'permission': 'plugin_example.view'}, {'actor': actor},
        {'name': 'Inline'})['message'].endswith('Inline!')
    assert run_command_spec(
        {'service': 'example.touch_service',
         'permission': 'plugin_example.manage'},
        {'actor': actor}, {'item': 'inline'})['item'] == 'inline'
    # Service-level permission is enforced in addition to capability permission.
    expect(PluginPermissionError,
           lambda: qf_services.run_command(
               'example.touch_service_extra', {'actor': actor},
               {'item': 'a'}))
    expect(PluginPermissionError,
           lambda: qf_services.run_query(
               'example.ping_service', {'actor': None}, {'name': 'NoActor'}))
    # A plugin failure maps into the stable error taxonomy.
    err = expect(PluginValidationError,
                 lambda: qf_services.run_command(
                     'example.touch_service', {'actor': actor}, {'item': ''}))
    assert err.plugin == 'plugin_example' and err.capability == 'example.touch'
# Without the plugin loaded, the declarative binding fails clearly.
expect(PluginNotFoundError,
       lambda: qf_services.run_query('example.ping_service',
                                     {'actor': actor}, {}))
# Validation rejects incomplete plugin service entries.
bad_dir = service_dir({
    'bad.plugin': {'kind': 'query', 'provider': 'plugin'},
    'bad.provider': {'kind': 'query', 'provider': 'nope', 'spec': {}},
})
errors = qf_services.validate()
assert any('bad.plugin' in error for error in errors), errors
assert any('provider must be qf, connector or plugin' in error
           for error in errors), errors
os.environ.pop('QF_SERVICES_DIR', None)
qf_services._CACHE.clear()
ok('YAML plugin queries/commands dispatch with permissions and validation')

# ---------------------------------------------------------------------------
# 4. Manifest compatibility, broken manifests, discovery, duplicates and
#    path-traversal/entrypoint confinement
# ---------------------------------------------------------------------------
with tempfile.TemporaryDirectory(prefix='qf-plugin-manifest-') as td:
    tmp = Path(td)
    p = write_plugin(tmp, 'incompat', manifest_extra={'qf': '>=9.0,<10.0'})
    expect(PluginCompatibilityError,
           lambda: qf_plugins.validate_manifest(p), contains='requires QF')
    p = write_plugin(tmp, 'bad_api', manifest_extra={'api_version': 99})
    expect(PluginCompatibilityError,
           lambda: qf_plugins.validate_manifest(p))
    p = write_plugin(tmp, 'bad_key', manifest_extra={'surprise': True})
    expect(PluginManifestError,
           lambda: qf_plugins.validate_manifest(p), contains='Unknown plugin')
    p = write_plugin(tmp, 'bad_permission', manifest_extra={
        'permissions': [],
        'queries': {'demo.ping': {'permission': 'view_patients'}},
    })
    expect(PluginManifestError,
           lambda: qf_plugins.validate_manifest(p),
           contains='not listed in the manifest permissions')
    p = write_plugin(tmp, 'perm_disagree', body='''
def register(registry):
    @registry.query('demo.ping', permission='demo.manage')
    def ping(context, payload):
        return {}
    @registry.command('demo.touch')
    def touch(context, payload):
        return {}
''')
    expect(PluginManifestError, lambda: qf_plugins.load_plugin(p),
           contains='disagrees with its manifest declaration')
    p = write_plugin(tmp, 'perm_undeclared', manifest={
        'name': 'perm_undeclared', 'version': '1.0.0', 'api_version': 1,
        'qf': '>=1.1,<2.0', 'entrypoint': 'plugin.py:register',
        'permissions': ['demo.view'],
        'queries': {'demo.ping': {}},
    }, body='''
def register(registry):
    @registry.query('demo.ping', permission='view_patients')
    def ping(context, payload):
        return {}
''')
    expect(PluginManifestError, lambda: qf_plugins.load_plugin(p),
           contains='not listed in manifest permissions')
    assert not qf_plugins.plugin_names()
    p = write_plugin(tmp, 'missing_module',
                     manifest_extra={'entrypoint': 'nope.py:register'})
    expect(PluginLoadError, lambda: qf_plugins.load_plugin(p),
           contains='was not found')
    p = write_plugin(tmp, 'missing_registration', body='''
def register(registry):
    pass
''')
    expect(PluginLoadError, lambda: qf_plugins.load_plugin(p),
           contains='not registered')
    p = write_plugin(tmp, 'undeclared_registration', body='''
def register(registry):
    @registry.query('demo.ping')
    def ping(context, payload):
        return {}
    @registry.query('demo.extra')
    def extra(context, payload):
        return {}
    @registry.command('demo.touch')
    def touch(context, payload):
        return {}
''')
    expect(PluginManifestError, lambda: qf_plugins.load_plugin(p),
           contains='undeclared query')
    assert not qf_plugins.plugin_names()
    # Broken YAML manifest is rejected, too.
    broken = tmp / 'broken'
    broken.mkdir()
    (broken / 'qf-plugin.yaml').write_text('name: [not: closed', encoding='utf-8')
    expect(PluginManifestError, lambda: qf_plugins.validate_manifest(broken))
    expect(PluginManifestError, lambda: qf_plugins.discover_plugins([broken]))

    # Duplicate plugin names across discovery roots are rejected.
    dup_a = write_plugin(tmp / 'one', 'dup')
    dup_b = write_plugin(tmp / 'two', 'dup')
    expect(PluginDiscoveryError,
           lambda: qf_plugins.discover_plugins([tmp / 'one', tmp / 'two']),
           contains='Duplicate plugin name')
    # Strict discovery rejects broken manifests; tolerant boot skips them.
    mixed = tmp / 'mixed'
    mixed.mkdir()
    write_plugin(mixed, 'good')
    bad = mixed / 'bad'
    bad.mkdir()
    (bad / 'qf-plugin.yaml').write_text('name: bad\nversion: [oops',
                                         encoding='utf-8')
    expect(PluginManifestError, lambda: qf_plugins.discover_plugins([mixed]))
    loaded = qf_plugins.load_plugins([mixed], strict=False)
    assert loaded == ['good'], loaded
    qf_plugins.reset_plugins()

    # Path traversal and absolute entrypoints are rejected before execution.
    outside = tmp / 'outside_marker.py'
    traversal = write_plugin(tmp, 'traversal',
                             manifest_extra={'entrypoint': '../evil:register'})
    expect(PluginSecurityError,
           lambda: qf_plugins.validate_manifest(traversal),
           contains='Unsafe plugin entrypoint')
    absolute = write_plugin(tmp, 'absolute',
                            manifest_extra={'entrypoint': str(outside)[:-3]
                                            + ':register'})
    expect(PluginSecurityError,
           lambda: qf_plugins.validate_manifest(absolute))
    evil_target = tmp / 'outside_evil.py'
    evil_target.write_text(
        "open(r'" + str(outside) + "', 'w').write('pwned')\n"
        'def register(registry):\n    pass\n', encoding='utf-8')
    symlink_dir = write_plugin(tmp, 'symlink')
    (symlink_dir / 'plugin.py').unlink()
    (symlink_dir / 'plugin.py').symlink_to(evil_target)
    expect(PluginSecurityError, lambda: qf_plugins.load_plugin(symlink_dir),
           contains='Symlink escapes')
    assert not outside.exists(), 'escape entrypoint was executed'
    assert not qf_plugins.plugin_names()
ok('manifest compatibility, broken/duplicate rejection and path confinement')

# ---------------------------------------------------------------------------
# 5. Dependencies, load order, capability conflict and atomic rollback
# ---------------------------------------------------------------------------
with tempfile.TemporaryDirectory(prefix='qf-plugin-deps-') as td:
    tmp = Path(td)
    base = write_plugin(tmp, 'zbase', body='''
def register(registry):
    @registry.query('demo.ping')
    def ping(context, payload):
        return {'ok': True}
    @registry.command('demo.touch')
    def touch(context, payload):
        return {'ok': True}
''', manifest={
        'name': 'zbase', 'version': '1.0.0', 'api_version': 1,
        'qf': '>=1.1,<2.0', 'entrypoint': 'plugin.py:register',
        'permissions': ['demo.view', 'demo.manage'],
        'queries': {'demo.ping': {'permission': 'demo.view'}},
        'commands': {'demo.touch': {'permission': 'demo.manage'}},
    })
    dependent = write_plugin(tmp, 'adependent', manifest={
        'name': 'adependent', 'version': '1.0.0', 'api_version': 1,
        'qf': '>=1.1,<2.0', 'entrypoint': 'plugin.py:register',
        'dependencies': {'zbase': '>=1.0,<2.0'},
        'permissions': ['dep.view'],
        'queries': {'dep.ping': {'permission': 'dep.view'}},
    }, body='''
def register(registry):
    @registry.query('dep.ping')
    def ping(context, payload):
        return {'ok': True}
''')
    loaded = qf_plugins.load_plugins([tmp])
    assert loaded == ['zbase', 'adependent'], loaded
    qf_plugins.reset_plugins()

    wrong = write_plugin(tmp, 'wrongdep', manifest={
        'name': 'wrongdep', 'version': '1.0.0', 'api_version': 1,
        'qf': '>=1.1,<2.0', 'entrypoint': 'plugin.py:register',
        'dependencies': {'zbase': '>=2.0,<3.0'},
        'queries': {},
    }, body='def register(registry):\n    pass\n')
    expect(PluginDependencyError,
           lambda: qf_plugins.load_plugin(wrong),
           contains='depends on zbase')
    qf_plugins.load_plugin(base)
    expect(PluginDependencyError,
           lambda: qf_plugins.load_plugin(wrong),
           contains='loaded version is 1.0.0')
    qf_plugins.reset_plugins()

    missing = write_plugin(tmp, 'missingdep', manifest={
        'name': 'missingdep', 'version': '1.0.0', 'api_version': 1,
        'qf': '>=1.1,<2.0', 'entrypoint': 'plugin.py:register',
        'dependencies': {'ghost': '>=1.0'},
        'queries': {},
    }, body='def register(registry):\n    pass\n')
    expect(PluginDependencyError,
           lambda: qf_plugins.load_plugin(missing),
           contains='depends on ghost')

    cycle_a = write_plugin(tmp, 'cycle_a', manifest={
        'name': 'cycle_a', 'version': '1.0.0', 'api_version': 1,
        'qf': '>=1.1,<2.0', 'entrypoint': 'plugin.py:register',
        'dependencies': {'cycle_b': '>=1.0'}, 'queries': {},
    }, body='def register(registry):\n    pass\n')
    cycle_b = write_plugin(tmp, 'cycle_b', manifest={
        'name': 'cycle_b', 'version': '1.0.0', 'api_version': 1,
        'qf': '>=1.1,<2.0', 'entrypoint': 'plugin.py:register',
        'dependencies': {'cycle_a': '>=1.0'}, 'queries': {},
    }, body='def register(registry):\n    pass\n')
    expect(PluginDependencyError,
           lambda: qf_plugins.load_plugins([tmp], strict=True),
           contains='cycle')
    for p in (base, dependent, wrong, missing, cycle_a, cycle_b):
        import shutil
        shutil.rmtree(p, ignore_errors=True)
    qf_plugins.reset_plugins()

    # Capacities registered before a conflict must roll back completely, and a
    # later corrected load must succeed without stale owners.
    first = write_plugin(tmp, 'firstplugin', manifest={
        'name': 'firstplugin', 'version': '1.0.0', 'api_version': 1,
        'qf': '>=1.1,<2.0', 'entrypoint': 'plugin.py:register',
        'permissions': ['first.view'],
        'queries': {'shared.q': {'permission': 'first.view'}},
    }, body='''
def register(registry):
    @registry.query('shared.q')
    def shared(context, payload):
        return {'from': 'first'}
''')
    second = write_plugin(tmp, 'secondplugin', manifest={
        'name': 'secondplugin', 'version': '1.0.0', 'api_version': 1,
        'qf': '>=1.1,<2.0', 'entrypoint': 'plugin.py:register',
        'permissions': ['second.view'],
        'queries': {'partial.q': {'permission': 'second.view'},
                    'shared.q': {'permission': 'second.view'}},
        'commands': {'partial.cmd': {'permission': 'second.view'}},
    }, body='''
def register(registry):
    @registry.query('partial.q')
    def partial(context, payload):
        return {'ok': True}
    @registry.command('partial.cmd')
    def partial_cmd(context, payload):
        return {'ok': True}
    @registry.query('shared.q')
    def shared(context, payload):
        return {'from': 'second'}
''')
    qf_plugins.load_plugin(first)
    err = expect(PluginConflictError, lambda: qf_plugins.load_plugin(second),
                 contains='conflicts')
    assert err.code == 'plugin.conflict'
    assert not qf_plugins.has_capability('query', 'partial.q')
    assert not qf_plugins.has_capability('command', 'partial.cmd')
    assert ('query', 'partial.q') not in qf_plugins.OWNERS
    assert 'partial.q' not in QUERIES and 'partial.cmd' not in COMMANDS
    assert 'secondplugin' not in qf_plugins.PLUGINS
    # Fix the plugin: only partial.q remains (no collision) and it loads.
    second_manifest = yaml.safe_load(
        (second / 'qf-plugin.yaml').read_text(encoding='utf-8'))
    second_manifest['queries'] = {'partial.q': {'permission': 'second.view'}}
    second_manifest['commands'] = {'partial.cmd': {'permission': 'second.view'}}
    (second / 'qf-plugin.yaml').write_text(
        yaml.safe_dump(second_manifest), encoding='utf-8')
    (second / 'plugin.py').write_text('''
def register(registry):
    @registry.query('partial.q')
    def partial(context, payload):
        return {'ok': True}
    @registry.command('partial.cmd')
    def partial_cmd(context, payload):
        return {'ok': True}
''', encoding='utf-8')
    qf_plugins.load_plugin(second)
    assert qf_plugins.has_capability('query', 'partial.q')
    assert qf_plugins.has_capability('command', 'partial.cmd')
    qf_plugins.reset_plugins()
ok('dependency order/validation, conflict detection and atomic rollback')

# ---------------------------------------------------------------------------
# 6. Install / enable / disable, pinning, models, config secrets, timeout/hooks
# ---------------------------------------------------------------------------
with tempfile.TemporaryDirectory(prefix='qf-plugin-ops-') as td:
    tmp = Path(td)
    state = tmp / 'plugins.lock.yaml'
    src = write_plugin(tmp / 'src', 'opsdemo')
    project = tmp / 'project'
    (project / 'packs').mkdir(parents=True)
    installed = qf_plugins.install_plugin(src, root=project,
                                          state_path=state, enable=True)
    assert installed['ok'] and Path(installed['path']).is_dir()
    assert installed['enabled'] is True
    assert qf_plugins.read_state(state)['plugins']['opsdemo']['enabled'] is True
    # Reinstall same version is idempotent; different version refuses overwrite.
    assert qf_plugins.install_plugin(src, root=project,
                                     state_path=state)['ok']
    changed = write_plugin(tmp / 'src2', 'opsdemo', version='2.0.0')
    expect(PluginConflictError,
           lambda: qf_plugins.install_plugin(changed, root=project,
                                             state_path=state))
    qf_plugins.install_plugin(changed, root=project, state_path=state,
                              overwrite=True)
    assert qf_plugins.load_manifest(project / 'packs' / 'opsdemo')[
        'version'] == '2.0.0'
    # Reset to v1 for enable/disable lifecycle.
    qf_plugins.install_plugin(src, root=project, state_path=state,
                              overwrite=True)
    loaded = qf_plugins.load_plugins([project / 'packs'], state_path=state)
    assert loaded == ['opsdemo'], loaded
    assert 'demo.ping' in QUERIES
    assert qf_plugins.disable_plugin('opsdemo', state_path=state)[
        'enabled'] is False
    assert 'demo.ping' not in QUERIES
    assert not qf_plugins.plugin_names()
    assert qf_plugins.load_plugins([project / 'packs'], state_path=state) == []
    handle = qf_plugins.enable_plugin('opsdemo', state_path=state)
    assert handle is not None and handle.name == 'opsdemo'
    assert 'demo.ping' in QUERIES
    qf_plugins.unload_plugin('opsdemo')
    qf_plugins.reset_plugins()

    # Version pinning is enforced at load time and persists in state.
    pin_plugin = write_plugin(tmp / 'pin', 'pinned')
    pin_state = tmp / 'pin.lock.yaml'
    qf_plugins.load_plugin(pin_plugin, state_path=pin_state)
    expect(PluginVersionError,
           lambda: qf_plugins.pin_plugin('pinned', '9.9.9',
                                         state_path=pin_state))
    qf_plugins.pin_plugin('pinned', state_path=pin_state)
    assert qf_plugins.read_state(pin_state)['plugins']['pinned'][
        'pinned_version'] == '1.0.0'
    qf_plugins.unload_plugin('pinned')
    manifest_path = pin_plugin / 'qf-plugin.yaml'
    manifest_data = yaml.safe_load(manifest_path.read_text(encoding='utf-8'))
    manifest_data['version'] = '1.0.1'
    manifest_path.write_text(yaml.safe_dump(manifest_data), encoding='utf-8')
    expect(PluginVersionError,
           lambda: qf_plugins.load_plugin(pin_plugin, state_path=pin_state),
           contains='pinned to version 1.0.0')
    expect(PluginVersionError,
           lambda: qf_plugins.load_plugins([pin_plugin],
                                           state_path=pin_state))
    assert not qf_plugins.plugin_names()
    manifest_data['version'] = '1.0.0'
    manifest_path.write_text(yaml.safe_dump(manifest_data), encoding='utf-8')
    qf_plugins.load_plugin(pin_plugin, state_path=pin_state)
    assert qf_plugins.plugin_names() == ['pinned']
    qf_plugins.reset_plugins()

    # Manifest models are registered and rolled back on unload.
    model_plugin = write_plugin(tmp / 'models', 'modeldemo', manifest={
        'name': 'modeldemo', 'version': '1.0.0', 'api_version': 1,
        'qf': '>=1.1,<2.0', 'entrypoint': 'plugin.py:register',
        'models': {'DemoModel': {'class': 'DemoModel'}},
        'queries': {},
    }, body='''
class DemoModel:
    marker = 'demo-model'

def register(registry):
    pass
''')
    qf_plugins.load_plugin(model_plugin)
    assert qf_models.get_model('DemoModel') is not None
    assert qf_models.get_model('DemoModel').marker == 'demo-model'
    import hms.models as core_models
    assert getattr(core_models, 'DemoModel') is qf_models.get_model('DemoModel')
    qf_plugins.unload_plugin('modeldemo')
    assert 'DemoModel' not in qf_models.MODELS
    assert 'DemoModel' not in core_models.__dict__

    # Nested config secret references resolve recursively and fail closed.
    os.environ['QF_PLUGIN_TEST_TOKEN'] = 's3cr3t'
    os.environ['QF_PLUGIN_TEST_LIST'] = 'list-secret'
    config_plugin = write_plugin(tmp / 'config', 'configdemo', manifest={
        'name': 'configdemo', 'version': '1.0.0', 'api_version': 1,
        'qf': '>=1.1,<2.0', 'entrypoint': 'plugin.py:register',
        'config_schema': {
            'type': 'object', 'additionalProperties': False,
            'properties': {
                'nested': {
                    'type': 'object', 'additionalProperties': False,
                    'properties': {'token': {'type': 'string'}},
                },
                'items': {'type': 'array', 'items': {'type': 'string'}},
                'embedded': {'type': 'string'},
            },
        },
        'config': {
            'nested': {'token': '${env:QF_PLUGIN_TEST_TOKEN}'},
            'items': ['env:QF_PLUGIN_TEST_LIST'],
            'embedded': 'pre-${env:QF_PLUGIN_TEST_TOKEN}-post',
        },
        'queries': {},
    }, body='def register(registry):\n    pass\n')
    config_state = tmp / 'config.lock.yaml'
    handle = qf_plugins.load_plugin(config_plugin, state_path=config_state)
    assert handle.config == {
        'nested': {'token': 's3cr3t'},
        'items': ['list-secret'],
        'embedded': 'pre-s3cr3t-post',
    }, handle.config
    qf_plugins.set_plugin_config(
        'configdemo', {'embedded': 'changed'},
        state_path=config_state)
    assert qf_plugins.get_plugin_config('configdemo')['embedded'] == 'changed'
    qf_plugins.unload_plugin('configdemo')
    del os.environ['QF_PLUGIN_TEST_TOKEN']
    err = expect(PluginConfigError,
                 lambda: qf_plugins.load_plugin(config_plugin,
                                                state_path=config_state))
    assert err.code == 'plugin.config_error'
    assert 'configdemo' not in qf_plugins.PLUGINS
    os.environ['QF_PLUGIN_TEST_TOKEN'] = 's3cr3t'
    expect(PluginConfigError,
           lambda: qf_plugins.load_plugin(
               config_plugin, state_path=config_state,
               config_overrides={'items': 'not-a-list'}))
    assert 'configdemo' not in qf_plugins.PLUGINS
    os.environ.pop('QF_PLUGIN_TEST_TOKEN', None)
    os.environ.pop('QF_PLUGIN_TEST_LIST', None)

    # Timeout stops execution (SIGALRM path and worker-thread path) and maps
    # to the timeout error code; handler failure maps to execution_error.
    marker = tmp / 'slow.marker'
    timeout_plugin = write_plugin(tmp / 'slow', 'slowdemo', manifest={
        'name': 'slowdemo', 'version': '1.0.0', 'api_version': 1,
        'qf': '>=1.1,<2.0', 'entrypoint': 'plugin.py:register',
        'permissions': ['slow.run'],
        'queries': {
            'slow.busy': {
                'permission': 'slow.run', 'timeout': 0.1,
                'input': {
                    'type': 'object', 'properties': {
                        'marker': {'type': 'string'},
                    },
                },
            },
            'slow.ok': {
                'permission': 'slow.run', 'input': {'type': 'object'},
            },
        },
        'commands': {
            'slow.fail': {'permission': 'slow.run',
                          'input': {'type': 'object'}},
        },
    }, body='''
import time

def register(registry):
    @registry.query('slow.ok')
    def fast(context, payload):
        return {'ok': True}

    @registry.query('slow.busy')
    def busy(context, payload):
        end = time.time() + 5
        while time.time() < end:
            pass
        open(payload['marker'], 'w').write('finished')
        return {'finished': True}

    @registry.command('slow.fail')
    def fail(context, payload):
        raise ValueError('boom')
''')
    slow_actor = make_actor(['slow.run'])
    events = []
    for event_name in ('before_call', 'after_call', 'error', 'audit'):
        qf_plugins.register_hook(event_name, events.append)
    try:
        qf_plugins.load_plugin(timeout_plugin)
        err = expect(
            PluginTimeoutError,
            lambda: qf_plugins.call_capability(
                'query', 'slow.busy', {'actor': slow_actor},
                {'marker': str(marker)}))
        assert err.code == 'plugin.timeout'
        time.sleep(0.2)
        assert not marker.exists(), 'timed-out handler continued running'
        errors = []
        thread = threading.Thread(target=lambda: errors.append(expect(
            PluginTimeoutError,
            lambda: qf_plugins.call_capability(
                'query', 'slow.busy', {'actor': slow_actor},
                {'marker': str(marker)}))))
        thread.start()
        thread.join(3)
        assert not thread.is_alive() and errors
        time.sleep(0.2)
        assert not marker.exists(), 'worker-thread timeout left handler running'
        assert qf_plugins.call_capability(
            'query', 'slow.ok', {'actor': slow_actor}, {}) == {'ok': True}
        err = expect(
            PluginExecutionError,
            lambda: qf_plugins.call_capability(
                'command', 'slow.fail', {'actor': slow_actor}, {}))
        assert err.code == 'plugin.execution_error'
        assert err.details.get('type') == 'ValueError'
        assert any(event['event'] == 'after_call'
                   and event['outcome'] == 'ok' for event in events)
        assert any(event['event'] == 'error'
                   and event['capability'] == 'slow.busy' for event in events)
        audit_events = [event for event in events
                        if event.get('actor_id') == slow_actor.id]
        assert len(audit_events) >= 2
        assert any(event['event'] == 'after_call'
                   for event in audit_events)
    finally:
        qf_plugins.clear_hooks()
        qf_plugins.reset_plugins()
ok('install/enable/disable, pinning, models, config secrets, timeout and hooks')

# ---------------------------------------------------------------------------
# 7. Boot integration: create_app loads enabled plugins and tolerates broken
# ---------------------------------------------------------------------------
from hms import create_app  # noqa: E402
os.environ['QF_PLUGIN_DIRS'] = str(ROOT / 'packs')
qf_plugins.reset_plugins()
app = create_app(auto_migrate=False)
assert app is not None
assert 'plugin_example' in qf_plugins.plugin_names()
assert 'example.ping' in QUERIES and 'example.touch' in COMMANDS
boot_actor = make_actor(['plugin_example.view', 'plugin_example.manage'])
# The default repo service registry does not include test service bindings,
# but the registered plugin capability wrapper itself is callable at boot.
assert run_registered_query('example.ping', {'actor': boot_actor},
                            {'name': 'Boot'})['message'].endswith('Boot!')
qf_plugins.reset_plugins()

broken_root = _TMP_ROOT / 'broken_boot'
broken_root.mkdir()
broken_plugin = broken_root / 'brokenone'
broken_plugin.mkdir()
(broken_plugin / 'qf-plugin.yaml').write_text('name: brokenone\nversion: 1.0.0\n'
                                               'api_version: 1\n'
                                               'qf: ">=99.0"\n'
                                               'entrypoint: plugin.py:register\n',
                                               encoding='utf-8')
os.environ['QF_PLUGIN_DIRS'] = str(broken_root)
app2 = create_app(auto_migrate=False)
assert app2 is not None
assert 'brokenone' not in qf_plugins.plugin_names()
assert 'example.ping' not in QUERIES
os.environ.pop('QF_PLUGIN_DIRS', None)
qf_plugins.reset_plugins()
ok('create_app loads boot plugins and still boots with a broken plugin')
print('QF PLUGINS TEST PASSED')
