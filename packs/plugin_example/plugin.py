"""Example plugin entrypoint."""
from __future__ import annotations


def register(api):
    greeting = api.config_value('greeting', 'hello')

    def echo(context, params):
        name = (params or {}).get('name', 'world')
        # schema enforcement declared at registration
        return {'message': f'{greeting}, {name}!', 'plugin': 'plugin_example'}

    def touch(context, data):
        return {'touched': True, 'id': (data or {}).get('id'), 'plugin': 'plugin_example'}

    api.register_query(
        'plugin_example.echo', echo,
        input_schema={'type': 'object', 'properties': {'name': {'type': 'string'}},
                     'required': []},
        output_schema={'type': 'object', 'properties': {'message': {'type': 'string'}}},
        permission='view_patients',
    )
    api.register_command(
        'plugin_example.touch', touch,
        input_schema={'type': 'object', 'properties': {'id': {'type': ['string', 'integer', 'null']}}},
        permission='view_patients',
    )
