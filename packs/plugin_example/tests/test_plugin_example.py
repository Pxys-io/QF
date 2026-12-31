"""Offline contract tests for the example plugin and fixture adapter.

Run directly with ``python packs/plugin_example/tests/test_plugin_example.py``.
"""
from __future__ import annotations

import sys
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parent.parent
ROOT = PLUGIN_DIR.parents[1]
sys.path.insert(0, str(ROOT))

from hms.services.qf_plugin_sdk import (  # noqa: E402
    PluginPermissionError,
    PluginTestHarness,
    PluginValidationError,
    make_actor,
)

actor = make_actor(['plugin_example.view', 'plugin_example.manage'])
with PluginTestHarness(PLUGIN_DIR, actor=actor) as harness:
    assert harness.query('example.ping', {'name': 'Test'}) == {
        'message': 'Hello from plugin_example, Test!',
        'plugin': 'plugin_example',
        'version': '1.0.0',
    }
    assert [item['key'] for item in
            harness.query('example.catalog', {})['items']] == ['alpha', 'beta']
    assert harness.command('example.touch', {'item': 'alpha'}) == {
        'item': 'alpha', 'count': 1, 'touched': True,
    }
    assert harness.dry_run('query', 'example.ping', {'name': 'x'})['valid']
    try:
        harness.query('example.ping', {}, actor=make_actor([]))
    except PluginPermissionError:
        pass
    else:
        raise AssertionError('missing permission was allowed')
    try:
        harness.command('example.touch', {'item': ''})
    except PluginValidationError:
        pass
    else:
        raise AssertionError('invalid payload was accepted')
print('PLUGIN_EXAMPLE TEST PASSED')
