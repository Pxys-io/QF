"""Battle test: every documented QF language key survives the UI builder.

The parity test covers every enum/variant (view types, query modes, command
operations, field types). This test covers the long tail of language keys by
round-tripping an element containing every documented key through the HTTP
builder in full-YAML mode, then reloading it from disk.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = Path('/tmp/qf-builder-battle-projects')
shutil.rmtree(PROJECTS, ignore_errors=True)
os.environ['QF_PROJECTS_DIR'] = str(PROJECTS)
os.environ.setdefault(
    'DATABASE_URL', f'sqlite:///{ROOT / "instance" / "test-suite.db"}')
os.environ['QF_AUTO_MIGRATE'] = '0'
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402
from qf_builder_app import create_builder_app  # noqa: E402
from hms.services import qf_builder  # noqa: E402

app = create_builder_app()
app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
assert client.post('/builder/auth/login',
                   data={'username': 'admin', 'password': 'admin123'},
                   follow_redirects=False).status_code == 302
assert client.post('/builder/projects',
                   data={'name': 'Battle', 'slug': 'battle'},
                   follow_redirects=False).status_code == 302
slug = 'battle'
page = '''key: battle.keys
version: 1
status: draft
name: Battle
page:
  title: Battle
  tabs: []
views: {}
queries: {}
actions: {}
commands: {}
'''
assert client.post(f'/builder/{slug}/pages/new',
                   data={'filename': 'keys.yaml', 'page': page},
                   follow_redirects=False).status_code == 302
base = f'/builder/{slug}/pages/keys.yaml/designer'
manifest = qf_builder.language_manifest()


def save(section, data):
    response = client.post(f'{base}/{section}/save', data=data,
                           follow_redirects=False)
    assert response.status_code == 302, (section, response.status_code)


def get_page():
    return qf_builder.load_page(slug, 'keys.yaml')


def all_keys(keys):
    value = {}
    for key in keys:
        if key in ('params', 'defaults', 'set', 'hidden', 'context',
                   'context_values', 'options', 'key', 'lookup', 'unique',
                   'audit', 'session', 'result', 'redirect', 'with'):
            value[key] = {'battle': True}
        elif key in ('fields', 'columns', 'subtabs', 'filters', 'order',
                     'search', 'required', 'all_permissions',
                     'any_permissions', 'validate', 'children', 'events',
                     'settings', 'row_actions', 'row_links', 'charts',
                     'sections', 'tabs', 'field_rules', 'fill',
                     'options_params', 'redirect_params'):
            value[key] = []
        elif key in ('default', 'required', 'readonly', 'hidden', 'multiple',
                     'sortable', 'free_text', 'live', 'upsert', 'distinct',
                     'rows_only', 'paginate', 'primary_key'):
            value[key] = True
        else:
            value[key] = 'battle'
    return value


# A project page needs something for every section to hang off.
save('query', {'key': 'battle.query', 'mode': 'rows', 'model': 'User',
               'row_key[]': ['id'], 'row_source[]': ['id'],
               'row_mode[]': ['field'], 'row_format[]': ['']})
save('command', {'key': 'battle.command', 'operation': 'create',
                 'model': 'User'})
save('action', {'key': 'battle.action', 'command': 'battle.command'})
save('view', {'key': 'battle.view', 'type': 'form',
              'action': 'battle.action'})
save('export', {'key': 'battle.export', 'query': 'battle.query'})
save('field_set', {'key': 'battle.fields',
                   'fields_yaml': '[{key: one, label: One, type: text}]'})
save('tab', {'key': 'battle', 'label': 'Battle', 'view': 'battle.view'})

# Save an element containing every documented key, via YAML mode.
tab_spec = all_keys(manifest['tab_keys'])
tab_spec.update({'key': 'battle', 'label': 'Battle', 'view': 'battle.view'})
save('tab', {'original': 'battle', 'key': 'battle', 'yaml_mode': '1',
             'spec_yaml': yaml.safe_dump(tab_spec)})
assert set(manifest['tab_keys']) <= set(get_page()['page']['tabs'][0])

view_spec = all_keys(manifest['view_keys'])
view_spec.update({'type': 'form', 'action': 'battle.action'})
save('view', {'original': 'battle.view', 'key': 'battle.view',
              'yaml_mode': '1', 'spec_yaml': yaml.safe_dump(view_spec)})
assert set(manifest['view_keys']) <= set(get_page()['views']['battle.view'])

query_spec = all_keys(manifest['query_keys'])
query_spec.update({'model': 'User'})
save('query', {'original': 'battle.query', 'key': 'battle.query',
               'yaml_mode': '1', 'spec_yaml': yaml.safe_dump(query_spec)})
assert set(manifest['query_keys']) <= set(get_page()['queries']['battle.query'])

command_spec = all_keys(manifest['command_keys'])
command_spec.update({'operation': 'create', 'model': 'User'})
save('command', {'original': 'battle.command', 'key': 'battle.command',
                 'yaml_mode': '1',
                 'spec_yaml': yaml.safe_dump(command_spec)})
assert set(manifest['command_keys']) <= set(
    get_page()['commands']['battle.command'])

action_spec = all_keys(manifest['action_keys'])
save('action', {'original': 'battle.action', 'key': 'battle.action',
                'yaml_mode': '1', 'spec_yaml': yaml.safe_dump(action_spec)})
assert set(manifest['action_keys']) <= set(
    get_page()['actions']['battle.action'])

export_spec = all_keys(manifest['export_keys'])
export_spec.update({'query': 'battle.query', 'format': 'csv'})
save('export', {'original': 'battle.export', 'key': 'battle.export',
                'yaml_mode': '1', 'spec_yaml': yaml.safe_dump(export_spec)})
assert set(manifest['export_keys']) <= set(
    get_page()['exports']['battle.export'])

field_spec = all_keys(manifest['field_keys'])
field_spec.update({'key': 'battle_field', 'type': 'text'})
save('view_field', {'view_key': 'battle.view', 'list_key': 'fields',
                    'index': '', 'yaml_mode': '1',
                    'spec_yaml': yaml.safe_dump(field_spec)})
assert set(manifest['field_keys']) <= set(
    get_page()['views']['battle.view']['fields'][0])

print('OK every documented tab/view/query/command/action/export/field key round-trips')

# CSRF is enforced end to end: use a real token for login and project creation.
secure = create_builder_app()
secure_client = secure.test_client()
login_html = secure_client.get('/builder/auth/login').get_data(as_text=True)
token = re.search(r'name="csrf_token" value="([^"]+)"', login_html).group(1)
assert secure_client.post('/builder/auth/login',
                          data={'username': 'admin', 'password': 'admin123',
                                'csrf_token': token},
                          follow_redirects=False).status_code == 302
dashboard = secure_client.get('/builder').get_data(as_text=True)
token = re.search(r'name="csrf_token" value="([^"]+)"', dashboard).group(1)
assert secure_client.post('/builder/projects',
                          data={'name': 'CSRF Battle', 'slug': 'csrf-battle',
                                'csrf_token': token},
                          follow_redirects=False).status_code == 302
assert secure_client.post('/builder/csrf-battle/delete',
                          data={'csrf_token': token},
                          follow_redirects=False).status_code == 302
print('OK CSRF-protected login and project lifecycle')

# The current HMS application imports through the HTTP route and validates.
response = client.post('/builder/import-current',
                       data={'name': 'Battle HMS', 'slug': 'battle-hms'},
                       follow_redirects=False)
assert response.status_code == 302
assert qf_builder.validate_project('battle-hms')['ok']
assert qf_builder.project_summary('battle-hms')['pages'] == 43
print('OK current HMS QF app imports through the UI route')
print('QF BUILDER BATTLE TEST PASSED')
