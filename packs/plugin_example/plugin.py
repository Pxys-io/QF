"""Example QF connector/capability plugin (issue #58, P1.22).

The plugin depends only on the public SDK and local fixtures; it performs no
network access and has no external SaaS surface.
"""
from __future__ import annotations

from pathlib import Path

from hms.services.qf_plugin_sdk import FixtureAdapter, Plugin

PLUGIN_VERSION = '1.0.0'


class ExamplePlugin(Plugin):
    def register(self, registry) -> None:
        fixtures = FixtureAdapter(
            source=Path(__file__).resolve().parent / 'fixtures' / 'example.yaml')

        @registry.query('example.ping')
        def ping(context, payload):
            greeting = self.config.get('greeting') or 'Hello'
            name = payload.get('name') or 'world'
            return {
                'message': f'{greeting}, {name}!',
                'plugin': 'plugin_example',
                'version': PLUGIN_VERSION,
            }

        @registry.query('example.catalog')
        def catalog(context, payload):
            return {'items': fixtures.list('items')}

        @registry.command('example.touch')
        def touch(context, payload):
            response = fixtures.call('touch', payload)
            count = payload.get('count', 1)
            return {
                'item': payload['item'],
                'count': int(count),
                'touched': bool(response.get('touched')),
            }

        def health(context, payload=None):
            return {'status': 'ok', 'plugin': 'plugin_example'}

        health._qf_plugin = 'plugin_example'
        registry.service('example.health', health)
        registry.connector('example.local', fixtures)
