"""QF visual builder language-parity test.

Proves the Page Studio can author every QF language surface through the HTTP
builder routes: all view types, query modes, command operations, field types,
tabs/subtabs, page actions, actions, exports, field sets and fragments.

Run from the repo root:
    DATABASE_URL=sqlite:////tmp/parity.db .venv/bin/python tests/qf_builder_parity.py
"""
from __future__ import annotations

import os
import shutil
import sys
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = Path('/tmp/qf-builder-parity-projects')
shutil.rmtree(PROJECTS, ignore_errors=True)
os.environ['QF_PROJECTS_DIR'] = str(PROJECTS)
os.environ['DATABASE_URL'] = os.environ.get(
    'DATABASE_URL', f'sqlite:///{ROOT / "instance" / "test-suite.db"}')
os.environ['QF_AUTO_MIGRATE'] = '0'

sys.path.insert(0, str(ROOT))
from qf_builder_app import create_builder_app  # noqa: E402
from hms.services import qf_builder  # noqa: E402

app = create_builder_app()
app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
assert client.post('/builder/auth/login',
                   data={'username': 'admin', 'password': 'admin123'},
                   follow_redirects=False).status_code == 302

assert client.get('/builder').status_code == 200
response = client.post('/builder/projects',
                       data={'name': 'Parity Studio', 'slug': 'parity'},
                       follow_redirects=False)
assert response.status_code == 302
slug = 'parity'
print('OK project created')

response = client.post(f'/builder/{slug}/pages/create',
                       data={'name': 'Blank page', 'key': 'parity.blank'},
                       follow_redirects=False)
assert response.status_code == 302
assert qf_builder.load_page(slug, 'parity_blank.yaml')['key'] == 'parity.blank'
client.post(f'/builder/{slug}/pages/parity_blank.yaml/delete',
            follow_redirects=False)
print('OK visual new-page flow')

skeleton = '''key: parity.studio
version: 1
status: draft
name: Parity Studio
description: Every QF language surface.
page:
  title: Parity Studio
  tabs: []
views: {}
queries: {}
actions: {}
commands: {}
'''
response = client.post(f'/builder/{slug}/pages/new',
                       data={'filename': 'studio.yaml', 'page': skeleton},
                       follow_redirects=False)
assert response.status_code == 302
base = f'/builder/{slug}/pages/studio.yaml/designer'


def save(section: str, data: dict):
    response = client.post(f'{base}/{section}/save', data=data,
                           follow_redirects=False)
    assert response.status_code == 302, (section, response.status_code)
    return response


def page():
    return qf_builder.load_page(slug, 'studio.yaml')


def render(query: str):
    response = client.get(f'{base}?{query}')
    assert response.status_code == 200, (query, response.status_code)
    return response.get_data(as_text=True)


# ---------------------------------------------------------------------------
# Metadata / tabs / header actions
# ---------------------------------------------------------------------------
save('meta', {'key': 'parity.studio', 'name': 'Parity Studio', 'status':
              'published', 'version': '1', 'title': 'Parity Studio',
              'subtitle': 'Everything', 'description': 'Parity page',
              'icon': 'fas fa-flask'})
print('OK metadata')

# Views must exist before a tab can point at them; create a list view.
save('view', {'key': 'parity.list', 'type': 'list', 'query': 'parity.rows',
              'permission': 'view_items', 'layout': 'table'})
save('tab', {'key': 'overview', 'label': 'Overview', 'icon': 'fas fa-table',
             'view': 'parity.list', 'permission': 'view_items', 'default': '1'})
save('tab', {'key': 'nested', 'label': 'Nested', 'view': 'parity.list',
             'subtabs_yaml': '- {key: sub, label: Sub, view: parity.list}'})
save('page_action', {'label': 'Open list', 'type': 'link',
                     'icon': 'fas fa-list', 'page': 'parity.studio',
                     'tab': 'overview', 'variant': 'primary',
                     'permission': 'view_items'})
assert len(page()['page']['tabs']) == 2
assert page()['page']['tabs'][1]['subtabs'][0]['key'] == 'sub'
assert page()['page']['actions'][0]['label'] == 'Open list'
print('OK tabs, subtabs and header actions')

# ---------------------------------------------------------------------------
# Queries: every mode
# ---------------------------------------------------------------------------
query_modes = {
    'rows': {'row_key[]': ['id', 'name'], 'row_source[]': ['id', 'username'],
             'row_mode[]': ['field', 'field'], 'row_format[]': ['', '']},
    'single': {'mode_yaml': '{lookup: {param: id}}'},
    'summary': {'mode_yaml': '{total: {model: User}}'},
    'compose': {'mode_yaml': '{base: {model: User, rows: {id: id}}}'},
    'switch': {'mode_yaml': '{param: kind, cases: {all: {model: User, rows: {id: id}}}}'},
    'series': {'mode_yaml': '{model: User, x: created_at, metrics: [{field: id, key: users}]}'},
    'union': {'mode_yaml': '{sources: [{model: User, rows: {id: id}}]}'},
    'board': {'mode_yaml': '{model: User, group_by: role_id, lanes: []}'},
    'expand': {'mode_yaml': '{model: User, fields: {name: username}}'},
    'aggregate': {'mode_yaml': '{model: User, group_by: role_id}'},
    'context': {'mode_yaml': '{model: User, lookup: {param: id}}'},
    'constant': {'mode_yaml': '{greeting: hello}'},
    'service': {'service': 'core_platform'},
    'dynamic_fields': {'mode_yaml': '{model: User, lookup: {param: id}}'},
}
for mode, extra in query_modes.items():
    data = {
        'key': f'parity.{mode}', 'mode': mode, 'model': 'User',
        'permission': 'view_items', 'search': 'username,email',
        'search_param': 'q', 'limit': '50',
        'filter_field[]': ['is_active', ''],
        'filter_op[]': ['eq', 'eq'],
        'filter_param[]': ['', ''],
        'filter_value[]': ['true', ''],
        'filter_default[]': ['', ''],
        'filter_skip[]': ['', ''],
        'filter_context[]': ['', ''],
        'order_field[]': ['username', ''],
        'order_dir[]': ['asc', 'asc'],
    }
    data.update(extra)
    save('query', data)
saved = page()['queries']
assert set(query_modes) <= {key.split('.', 1)[1] for key in saved}
for mode in query_modes:
    assert f'parity.{mode}' in saved
    if mode not in ('rows', 'service'):
        expected = 'single' if mode == 'single' else mode
        assert expected in saved[f'parity.{mode}'], (mode, saved[f'parity.{mode}'])
assert saved['parity.rows']['rows']['name'] == 'username'
assert saved['parity.rows']['filters'][0] == {
    'field': 'is_active', 'op': 'eq', 'value': True}
assert saved['parity.rows']['order'][0] == {'field': 'username', 'dir': 'asc'}
print('OK all 14 query modes')

# ---------------------------------------------------------------------------
# Commands: every operation
# ---------------------------------------------------------------------------
command_specs = {
    'create': {'model': 'User', 'command_field[]': ['username', 'email'],
               'command_source[]': ['username', 'email'],
               'command_kind[]': ['field', 'field'],
               'required': 'username,email',
               'defaults_yaml': '{is_active: true}',
               'audit_yaml': '{table: users, fields: [username, email]}'},
    'update': {'model': 'User', 'lookup_yaml': '{field: user_id}',
               'command_field[]': ['email'],
               'command_source[]': ['email'],
               'command_kind[]': ['field']},
    'upsert': {'model': 'User', 'upsert': '1', 'upsert_key_yaml': '',
               'command_field[]': ['username', 'email'],
               'command_source[]': ['username', 'email'],
               'command_kind[]': ['field', 'field']},
    'delete': {'model': 'User', 'lookup_yaml': '{field: user_id}'},
    'soft_delete': {'model': 'User', 'lookup_yaml': '{field: user_id}',
                    'active_field_yaml': 'is_active'},
    'settings': {'settings_yaml': '- {key: parity_title, label: Parity title}'},
    'service': {'service': 'core_platform', 'service_name': 'parity_command'},
}
for operation, extra in command_specs.items():
    data = {'key': f'parity.{operation}', 'operation': operation,
            'permission': 'manage_items'}
    data.update(extra)
    save('command', data)
saved = page()['commands']
for operation, extra in command_specs.items():
    name = f'parity.{operation}'
    assert name in saved
    assert saved[name]['operation'] == operation
assert saved['parity.create']['fields']['username'] == 'username'
assert saved['parity.create']['defaults'] == {'is_active': True}
assert saved['parity.settings']['settings'][0]['key'] == 'parity_title'
print('OK all 7 command operations')

# ---------------------------------------------------------------------------
# Actions: linked command, inline command_spec, permissions, YAML mode
# ---------------------------------------------------------------------------
save('action', {'key': 'parity.submit', 'command': 'parity.create',
                'permission': 'manage_items', 'required': 'username,email',
                'message': 'Saved.', 'redirect_page': 'parity.studio',
                'redirect_tab': 'overview',
                'redirect_params_yaml': '{user_id: "$id"}'})
save('action', {'key': 'parity.inline', 'command_spec_yaml':
                '{operation: create, model: User, fields: {username: username}}',
                'all_permissions': 'manage_items,admin'})
save('action', {'key': 'parity.raw', 'yaml_mode': '1', 'spec_yaml':
                '{command: parity.create, permission: manage_items, '
                'message: Raw mode, redirect: {page: parity.studio}}'})
saved = page()['actions']
assert saved['parity.submit']['redirect'] == {
    'page': 'parity.studio', 'tab': 'overview', 'params': {'user_id': '$id'}}
assert saved['parity.inline']['command_spec']['operation'] == 'create'
assert saved['parity.inline']['all_permissions'] == ['manage_items', 'admin']
assert saved['parity.raw']['message'] == 'Raw mode'
print('OK actions, inline specs and YAML mode')

# ---------------------------------------------------------------------------
# Views: every type
# ---------------------------------------------------------------------------
view_types = ['dashboard', 'list', 'detail', 'timeline', 'board', 'report',
              'custom', 'workflow', 'form', 'related', 'print', 'widget',
              'chart', 'thread', 'page_index', 'patient_chart', 'grouped']
for view_type in view_types:
    data = {'key': f'parity.{view_type}', 'type': view_type,
            'query': 'parity.rows', 'permission': 'view_items',
            'title': view_type.title()}
    if view_type == 'form':
        data['action'] = 'parity.submit'
        data['submit'] = 'Save'
        data['cancel_page'] = 'parity.studio'
    if view_type == 'list':
        data.update({'search_param': 'q', 'search_placeholder': 'Search',
                     'layout': 'table', 'row_page': 'parity.studio',
                     'row_param': 'id', 'empty': 'Nothing here',
                     'filters_yaml': '- {label: Active, param: active, '
                                     'type: select, col: 2, options: '
                                     '[{value: "1", label: Active}]}',
                     'row_actions_yaml': '- {label: Open, page: parity.studio}'})
    if view_type == 'detail':
        data['details_yaml'] = '{summary: [{label: Name, field: name}], text: []}'
    if view_type == 'board':
        data['group_by'] = 'status'
    if view_type == 'chart':
        data['charts_yaml'] = '[{key: users, label: Users, type: bar, query: parity.series}]'
    if view_type == 'dashboard':
        data['sections_yaml'] = '[{title: Users, query: parity.summary}]'
    save('view', data)
saved = page()['views']
assert {f'parity.{item}' for item in view_types} <= set(saved)
assert {view['type'] for view in saved.values()} >= set(view_types)
assert saved['parity.form']['action'] == 'parity.submit'
assert saved['parity.list']['search']['param'] == 'q'
assert saved['parity.detail']['details']['summary'][0]['field'] == 'name'
print('OK all 15 view types')

# ---------------------------------------------------------------------------
# Fields: every field type plus a reusable definition
# ---------------------------------------------------------------------------
field_types = ['text', 'textarea', 'number', 'email', 'tel', 'url',
               'password', 'date', 'time', 'datetime-local', 'select',
               'multiselect', 'autocomplete', 'checkbox', 'checkbox_group',
               'radio', 'file', 'repeater', 'selection_rows', 'static',
               'hidden']
for index, field_type in enumerate(field_types):
    data = {'view_key': 'parity.form', 'list_key': 'fields', 'index': '',
            'field_kind': 'field', 'key': f'field_{index}', 'label': field_type,
            'type': field_type, 'col': '6', 'section': 'All fields'}
    if field_type in ('select', 'multiselect', 'radio', 'checkbox_group'):
        data['options_yaml'] = '[{value: one, label: One}, {value: two, label: Two}]'
    save('view_field', data)
save('view_field', {'view_key': 'parity.form', 'list_key': 'fields',
                    'index': '', 'field_kind': 'use',
                    'use_name': 'parity_label',
                    'with_yaml': '{label: Reused, section: Reused}'})
fields = page()['views']['parity.form']['fields']
assert len(fields) == len(field_types) + 1
assert {item.get('type') for item in fields} >= set(field_types)
assert fields[-1] == {'use': 'parity_label',
                      'with': {'label': 'Reused', 'section': 'Reused'}}
# Field permission rules and fixed values
save('view_field', {'view_key': 'parity.form', 'list_key': 'fields',
                    'index': '0', 'field_kind': 'field', 'key': 'field_0',
                    'label': 'text', 'type': 'text',
                    'permission_yaml': 'view_items',
                    'edit_permission_yaml': '{all: [manage_items, view_items]}',
                    'field_rules_yaml': '[{permission: manage_items, '
                                        'edit: true, required: true}]'})
field = page()['views']['parity.form']['fields'][0]
assert field['permission'] == 'view_items'
assert field['edit_permission'] == {'all': ['manage_items', 'view_items']}
assert field['field_rules'][0]['permission'] == 'manage_items'
print('OK all 21 field types and field permissions')

# ---------------------------------------------------------------------------
# Fragment + global query/command
# ---------------------------------------------------------------------------
response = client.post(f'/builder/{slug}/fragments/new',
                       data={'filename': 'shared.yaml'},
                       follow_redirects=False)
assert response.status_code == 302
fragment = {
    'definitions': {
        'parity_label': {
            'params': {'label': 'Name', 'section': 'Shared'},
            'value': {'key': 'shared_name', 'label': '{{ label }}',
                      'type': 'text', 'section': '{{ section }}'},
        }
    },
    'queries': {'parity.global': {'model': 'User', 'rows': {'id': 'id'}}},
    'commands': {'parity.global_create': {'operation': 'create',
                                          'model': 'User',
                                          'fields': {'username': 'username'}}},
}
import yaml  # noqa: E402
response = client.post(f'/builder/{slug}/fragments/_shared.yaml',
                       data={'fragment': yaml.safe_dump(fragment)},
                       follow_redirects=False)
assert response.status_code == 302
assert qf_builder.load_fragment(slug, '_shared.yaml')['definitions'][
    'parity_label']['params']['label'] == 'Name'
assert client.get(f'/builder/{slug}/fragments').status_code == 200
assert client.get(f'/builder/{slug}/fragments/_shared.yaml').status_code == 200
save('view', {'key': 'parity.global_view', 'type': 'list',
              'query': 'parity.global', 'permission': 'view_items'})
assert qf_builder.validate_project(slug)['ok']
print('OK fragment definitions, global queries and commands')

# ---------------------------------------------------------------------------
# Structured navigation, table designer, field rules and migrations
# ---------------------------------------------------------------------------
assert client.get(f'/builder/{slug}/navigation').status_code == 200
response = client.post(f'/builder/{slug}/navigation', data={
    'item_group[]': ['Workspace', 'Workspace', 'Inventory'],
    'item_group_icon[]': ['fas fa-house', 'fas fa-house',
                          'fas fa-boxes-stacked'],
    'item_label[]': ['Dashboard', 'Items', 'Stock'],
    'item_icon[]': ['fas fa-gauge', 'fas fa-box', 'fas fa-layer-group'],
    'item_page[]': ['parity.studio', 'parity.studio', 'parity.studio'],
    'item_tab[]': ['', 'overview', ''],
    'item_url[]': ['', '', ''],
    'item_permission[]': ['view_items', 'view_items', 'view_items'],
    'item_all_permissions[]': ['', '', ''],
    'item_params[]': ['', '', ''],
}, follow_redirects=False)
assert response.status_code == 302
groups = qf_builder.load_project(slug)['navigation']['navigation']['groups']
assert [group['label'] for group in groups] == ['Workspace', 'Inventory']
assert [item['label'] for item in groups[0]['items']] == ['Dashboard', 'Items']
assert groups[0]['items'][1]['tab'] == 'overview'
raw_nav = {'navigation': {'groups': [{'label': 'Raw group',
                                      'icon': 'fas fa-code',
                                      'items': [{'label': 'Raw item',
                                                 'page': 'parity.studio'}]}]}}
response = client.post(f'/builder/{slug}/navigation/raw',
                       data={'navigation': yaml.safe_dump(raw_nav)},
                       follow_redirects=False)
assert response.status_code == 302
raw_groups = qf_builder.load_project(slug)['navigation']['navigation']['groups']
assert raw_groups[0]['label'] == 'Raw group'
assert raw_groups[0]['items'][0]['label'] == 'Raw item'
print('OK structured and raw navigation editors')

assert client.get(f'/builder/{slug}/tables/app/parity_items').status_code == 200
response = client.post(f'/builder/{slug}/tables/app/parity_items/save', data={
    'table': 'parity_items', 'original': '', 'pack': 'app',
    'description': 'Parity items',
    'col_name[]': ['id', 'sku', 'status', 'cost'],
    'col_type[]': ['integer', 'string(40)', 'string(40)', 'numeric(12,2)'],
    'col_pk[]': ['1', '', '', ''], 'col_auto[]': ['1', '', '', ''],
    'col_nullable[]': ['1', '', '', ''],
    'col_unique[]': ['', '1', '', ''],
    'col_index[]': ['', '', '1', ''],
    'col_default[]': ['', '', '', '0'],
    'col_server_default[]': ['', '', 'draft', ''],
    'indexes': '[]', 'foreign_keys': '[]', 'unique_constraints': '[]',
}, follow_redirects=False)
assert response.status_code == 302
spec = qf_builder.load_table(slug, 'parity_items')['spec']
assert spec['description'] == 'Parity items'
assert spec['columns']['sku']['unique'] is True
assert spec['columns']['status']['index'] is True
assert spec['columns']['status']['server_default'] == 'draft'
print('OK table designer: description, index and server default')

response = client.post(f'/builder/{slug}/permissions/fields', data={
    'field_key[]': ['parity_items.cost', ''],
    'field_read[]': ["actor.has('view_items')", ''],
    'field_write[]': ["actor.has('manage_items')", ''],
}, follow_redirects=False)
assert response.status_code == 302
assert qf_builder.load_permissions(slug)['rules']['fields'][
    'parity_items.cost']['read'] == "actor.has('view_items')"
assert client.get(f'/builder/{slug}/permissions').status_code == 200
print('OK field-rule editor')

assert client.get(f'/builder/{slug}/manifest').status_code == 200
manifest = qf_builder.load_manifest(slug)
response = client.post(f'/builder/{slug}/manifest',
                       data={'manifest': yaml.safe_dump(manifest)},
                       follow_redirects=False)
assert response.status_code == 302
assert qf_builder.load_manifest(slug)['packs']['app']['tables'] == ['app.yaml']
print('OK DB manifest editor')

assert client.get(f'/builder/{slug}/migrations').status_code == 200
response = client.post(f'/builder/{slug}/migrations/new',
                       data={'name': 'parity index'},
                       follow_redirects=False)
assert response.status_code == 302
migrations_dir = PROJECTS / slug / 'qf' / 'db' / 'migrations'
new_file = sorted(migrations_dir.glob('0002-*.yaml'))[0]
assert client.get(f'/builder/{slug}/migrations/{new_file.name}').status_code == 200
migration = yaml.safe_load(new_file.read_text())
migration['operations'] = [{'type': 'create_index',
                            'table': 'parity_items',
                            'index': {'name': 'ix_parity_items_status',
                                      'columns': ['status']}}]
response = client.post(f'/builder/{slug}/migrations/{new_file.name}',
                       data={'migration': yaml.safe_dump(migration)},
                       follow_redirects=False)
assert response.status_code == 302
assert len(qf_builder.load_migration(slug, new_file.name)['operations']) == 1
response = client.post(
    f'/builder/{slug}/migrations/{new_file.name}/delete',
    follow_redirects=False)
assert response.status_code == 302
assert not new_file.exists()
print('OK migration editor: create, validate, save and delete')

# The structured table/field additions remain valid for the rest of the test.
assert qf_builder.validate_project(slug)['ok']

# ---------------------------------------------------------------------------
# Exports and field sets
# ---------------------------------------------------------------------------
for fmt in ('csv', 'xlsx', 'json', 'pdf', 'print'):
    save('export', {'key': f'parity.{fmt}', 'query': 'parity.rows',
                    'format': fmt, 'filename': f'parity.{fmt}',
                    'permission': 'view_items'})
save('field_set', {'key': 'parity_fields',
                   'fields_yaml': '[{key: one, label: One, type: text, col: 6}]'})
assert set(page()['exports']) == {f'parity.{fmt}' for fmt in
                                  ('csv', 'xlsx', 'json', 'pdf', 'print')}
assert page()['field_sets']['parity_fields'][0]['key'] == 'one'
print('OK all export formats and field sets')

# ---------------------------------------------------------------------------
# Raw YAML round-trip and unknown-key preservation
# ---------------------------------------------------------------------------
page_doc = page()
page_doc['queries']['parity.rows']['future_language_key'] = {'kept': True}
response = client.post(f'/builder/{slug}/pages/studio.yaml',
                       data={'filename': 'studio.yaml',
                             'page': yaml.safe_dump(page_doc)},
                       follow_redirects=False)
assert response.status_code == 302
# Edit through the structured form; the unknown key must survive.
save('query', {'key': 'parity.rows', 'mode': 'rows', 'model': 'User',
               'permission': 'view_items',
               'row_key[]': ['id'], 'row_source[]': ['id'],
               'row_mode[]': ['field'], 'row_format[]': ['']})
assert page()['queries']['parity.rows']['future_language_key'] == {'kept': True}
print('OK raw YAML round-trip and unknown-key preservation')

# ---------------------------------------------------------------------------
# Validation + every Studio screen
# ---------------------------------------------------------------------------
validation = qf_builder.validate_project(slug)
assert validation['ok'], validation
manifest = qf_builder.language_manifest()
assert not manifest['parity_errors'], manifest['parity_errors']
assert set(view_types) == set(manifest['view_types'])
assert set(query_modes) == set(manifest['query_modes'])
assert set(command_specs) == set(manifest['command_operations'])
assert set(field_types) <= set(manifest['field_types'])
print('OK project validation and language parity manifest')

screens = ['overview', 'tabs', 'page_actions', 'views', 'actions', 'queries',
           'commands', 'exports', 'field_sets', 'widgets']
for section in screens:
    assert render(f'section={section}') is not None
asked = {
    'section=views&new=1': 'New view',
    'section=views&edit=parity.form': 'parity.form',
    'section=views&view=parity.form&new=1&list_key=fields': 'New field',
    'section=views&view=parity.form&index=0&list_key=fields': 'Edit field',
    'section=tabs&new=1': 'New tab',
    'section=page_actions&new=1': 'New header action',
    'section=actions&edit=parity.submit': 'parity.submit',
    'section=queries&edit=parity.rows': 'parity.rows',
    'section=commands&edit=parity.create': 'parity.create',
    'section=exports&edit=parity.csv': 'parity.csv',
    'section=field_sets&edit=parity_fields': 'parity_fields',
}
for query, marker in asked.items():
    html = render(query)
    assert marker in html, (query, marker)
# Every element editor must render, not just the representative examples.
parity_page = page()
for key in parity_page['queries']:
    render(f'section=queries&edit={key}')
for key in parity_page['commands']:
    render(f'section=commands&edit={key}')
for key, view in parity_page['views'].items():
    render(f'section=views&edit={key}')
    for index in range(len(view.get('fields') or [])):
        render(f'section=views&view={key}&index={index}&list_key=fields')
    for index in range(len(view.get('columns') or [])):
        render(f'section=views&view={key}&index={index}&list_key=columns')
print('OK all Page Studio screens and element editors render')

response = client.post(f'{base}/validate', follow_redirects=False)
assert response.status_code == 302
assert qf_builder.validate_project(slug)['ok']
exported = qf_builder.export_project(slug)
assert exported[:2] == b'PK'
response = client.post('/builder/import',
                       data={'archive': (BytesIO(exported), 'parity.zip'),
                             'name': 'Imported Parity'},
                       content_type='multipart/form-data',
                       follow_redirects=False)
assert response.status_code == 302
assert qf_builder.project_summary('imported-parity')['tables'] >= 26
client.post('/builder/imported-parity/delete', follow_redirects=False)
assert not (PROJECTS / 'imported-parity').exists()
print('OK page validation, export and import')

# Boolean `search: true` (the scaffolded list default) must render in Page
# Studio instead of assuming the search option is a mapping.
bool_page = page()
bool_page['views']['parity.list']['search'] = True
response = client.post(f'/builder/{slug}/pages/studio.yaml',
                       data={'filename': 'studio.yaml',
                             'page': yaml.safe_dump(bool_page)},
                       follow_redirects=False)
assert response.status_code == 302
bool_html = render('section=views&edit=parity.list')
assert 'name="search_param"' in bool_html
assert 'value="q"' in bool_html
print('OK boolean search:true view renders in Page Studio')
print('QF BUILDER LANGUAGE PARITY PASSED')
