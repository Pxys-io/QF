"""QF visual builder widget coverage test.

Proves the standalone Page Studio exposes the widget vocabulary, renders the
Widgets designer section, saves structured and YAML-mode widget definitions to
the page's top-level ``widgets`` mapping, preserves unknown YAML keys and
deletes widgets.

Runs against an isolated seeded SQLite DB and isolated projects directory.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = Path('/tmp/qf-builder-widgets-projects')
DB = Path('/tmp/qf-builder-widgets.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB) + suffix).unlink(missing_ok=True)
shutil.rmtree(PROJECTS, ignore_errors=True)

ENV = {
    **os.environ,
    'QF_PROJECTS_DIR': str(PROJECTS),
    'DATABASE_URL': f'sqlite:///{DB}',
    'QF_AUTO_MIGRATE': '0',
    'TZ': 'UTC',
}
for stray in ('QF_PAGES_DIR', 'QF_APP_DIR', 'QF_DB_DIR', 'QF_DB_MANIFEST',
              'QF_SEED_PROFILE', 'QF_PACKS'):
    ENV.pop(stray, None)
os.environ.update(ENV)

subprocess.run([sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
               cwd=ROOT, env=ENV, check=True, capture_output=True, text=True)

sys.path.insert(0, str(ROOT))
from qf_builder_app import create_builder_app  # noqa: E402
from hms.services import qf_builder  # noqa: E402

# ---------------------------------------------------------------------------
# Language manifest advertises the widget vocabulary and coverage
# ---------------------------------------------------------------------------
widget_types = set(qf_builder.WIDGET_TYPES)
expected_types = {'metric', 'list', 'chart', 'detail', 'quick_actions', 'custom', 'search'}
assert widget_types == expected_types, widget_types
manifest = qf_builder.language_manifest()
assert set(manifest.get('widget_types') or []) == expected_types, \
    manifest.get('widget_types')
widget_keys = manifest.get('widget_keys')
assert isinstance(widget_keys, list) and widget_keys, widget_keys
assert {'type', 'title', 'query', 'col', 'permission'} <= set(widget_keys), \
    widget_keys
assert not manifest.get('parity_errors'), manifest.get('parity_errors')
assert any('widget' in str(row.get('language', '')).lower()
           for row in manifest.get('coverage') or []), manifest.get('coverage')
print('OK builder WIDGET_TYPES and language manifest include widgets')

app = create_builder_app()
app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
assert client.post('/builder/auth/login',
                   data={'username': 'admin', 'password': 'admin123'},
                   follow_redirects=False).status_code == 302
assert client.get('/builder').status_code == 200
assert client.post('/builder/projects',
                   data={'name': 'Widget Studio', 'slug': 'widgets'},
                   follow_redirects=False).status_code == 302
slug = 'widgets'
print('OK builder project created against isolated DB')

page_yaml = '''key: widgets.studio
version: 1
status: draft
name: Widget Studio
description: Widget builder page.
page:
  title: Widget Studio
  tabs:
    - {key: main, label: Main, view: widgets.main}
views:
  widgets.main:
    type: list
    query: widgets.list
    columns:
      - {key: username, label: Username}
queries:
  widgets.list:
    model: User
    rows: {id: id, username: username}
    paginate: false
actions: {}
commands: {}
'''
response = client.post(f'/builder/{slug}/pages/new',
                       data={'filename': 'studio.yaml', 'page': page_yaml},
                       follow_redirects=False)
assert response.status_code == 302, response.status_code
assert qf_builder.load_page(slug, 'studio.yaml')['key'] == 'widgets.studio'
base = f'/builder/{slug}/pages/studio.yaml/designer'


def page():
    return qf_builder.load_page(slug, 'studio.yaml')


def get_designer(query: str = '') -> str:
    response = client.get(f'{base}?{query}' if query else base)
    assert response.status_code == 200, (query, response.status_code)
    body = response.get_data(as_text=True)
    assert 'Traceback' not in body
    return body


body = get_designer('section=widgets')
assert 'Widgets' in body and 'section=widgets' in body, \
    'Page Studio sidebar must link to the Widgets section'
print('OK Page Studio renders the Widgets section and sidebar link')

# ---------------------------------------------------------------------------
# Structured widget save
# ---------------------------------------------------------------------------
response = client.post(f'{base}/widget/save', data={
    'key': 'kpi_users',
    'type': 'metric',
    'title': 'Total users',
    'subtitle': 'All accounts',
    'icon': 'fas fa-users',
    'query': 'widgets.list',
    'permission': 'view_dashboard',
    'col': '4',
    'link_page': 'widgets.studio',
    'url': '',
    'original': '',
}, follow_redirects=False)
assert response.status_code == 302, response.status_code
saved = page()
assert 'widgets' in saved and 'kpi_users' in saved['widgets'], saved.get('widgets')
widget = saved['widgets']['kpi_users']
assert widget.get('type') == 'metric'
assert widget.get('title') == 'Total users'
assert widget.get('subtitle') == 'All accounts' or \
    widget.get('description') == 'All accounts'
assert widget.get('icon') == 'fas fa-users'
assert widget.get('query') == 'widgets.list'
assert widget.get('permission') == 'view_dashboard'
assert int(widget.get('col', 0)) == 4
link = widget.get('link') or {}
assert link.get('page') == 'widgets.studio' or \
    widget.get('link_page') == 'widgets.studio'
print('OK structured widget save writes page top-level widgets mapping')

# Editing an existing key via `original` updates in place.
response = client.post(f'{base}/widget/save', data={
    'key': 'kpi_users',
    'type': 'metric',
    'title': 'Total users updated',
    'subtitle': 'All accounts',
    'icon': 'fas fa-users',
    'query': 'widgets.list',
    'permission': 'view_dashboard',
    'col': '6',
    'link_page': 'widgets.studio',
    'url': '',
    'original': 'kpi_users',
}, follow_redirects=False)
assert response.status_code == 302, response.status_code
saved = page()
assert saved['widgets']['kpi_users']['title'] == 'Total users updated'
assert int(saved['widgets']['kpi_users']['col']) == 6
assert list(saved['widgets']).count('kpi_users') == 1
print('OK structured widget edit via original updates the widget')

# View-level widget wiring is editable through the structured view form.
response = client.post(f'{base}/view/save', data={
    'key': 'widgets.main',
    'original': 'widgets.main',
    'type': 'list',
    'query': 'widgets.list',
    'permission': 'view_dashboard',
    'title': 'Main',
    'widgets_yaml': '- kpi_users\n- {widget: kpi_users, col: 6}',
}, follow_redirects=False)
assert response.status_code == 302, response.status_code
saved_view = page()['views']['widgets.main']
assert saved_view['widgets'] == ['kpi_users',
                                 {'widget': 'kpi_users', 'col': 6}], saved_view
view_designer = get_designer('section=views&edit=widgets.main')
assert 'Widgets (YAML list)' in view_designer
assert 'kpi_users' in view_designer
print('OK view form wires and orders view widgets through widgets_yaml')

response = client.post(f'{base}/header_widgets/save',
                       data={'header_widgets_yaml': '- kpi_users'},
                       follow_redirects=False)
assert response.status_code == 302, response.status_code
assert page()['page']['header_widgets'] == ['kpi_users']
assert 'Header widgets' in get_designer('section=tabs')
print('OK header widgets editor saves page.header_widgets')

designer = get_designer('section=widgets')
assert 'kpi_users' in designer and 'Total users updated' in designer
print('OK Widgets designer lists saved widget key')

# ---------------------------------------------------------------------------
# YAML-mode save and unknown key preservation
# ---------------------------------------------------------------------------
response = client.post(f'{base}/widget/save', data={
    'key': 'yaml_widget',
    'original': '',
    'yaml_mode': '1',
    'spec_yaml': (
        'key: yaml_widget\n'
        'type: metric\n'
        'title: YAML widget\n'
        'query: widgets.list\n'
        'value: total\n'
        'col: 6\n'
        'custom_widget_key: keep-me\n'
    ),
}, follow_redirects=False)
assert response.status_code == 302, response.status_code
saved = page()
assert 'yaml_widget' in saved['widgets'], saved.get('widgets')
yaml_widget = saved['widgets']['yaml_widget']
assert yaml_widget.get('type') == 'metric'
assert yaml_widget.get('title') == 'YAML widget'
assert yaml_widget.get('custom_widget_key') == 'keep-me', yaml_widget
print('OK YAML-mode widget save preserves unknown keys')

# Full-YAML edit of the same widget also keeps unknown keys.
response = client.post(f'{base}/widget/save', data={
    'key': 'yaml_widget',
    'original': 'yaml_widget',
    'yaml_mode': '1',
    'spec_yaml': (
        'key: yaml_widget\n'
        'type: metric\n'
        'title: YAML widget v2\n'
        'query: widgets.list\n'
        'col: 3\n'
        'custom_widget_key: keep-me\n'
        'another_unknown: 42\n'
    ),
}, follow_redirects=False)
assert response.status_code == 302, response.status_code
yaml_widget = page()['widgets']['yaml_widget']
assert yaml_widget.get('title') == 'YAML widget v2'
assert yaml_widget.get('custom_widget_key') == 'keep-me'
assert yaml_widget.get('another_unknown') == 42
print('OK YAML-mode widget edit preserves extra keys')

# ---------------------------------------------------------------------------
# Widget delete
# ---------------------------------------------------------------------------
response = client.post(f'{base}/widget/delete', data={'key': 'yaml_widget'},
                       follow_redirects=False)
assert response.status_code == 302, response.status_code
saved = page()
assert 'yaml_widget' not in (saved.get('widgets') or {})
assert 'kpi_users' in saved['widgets']
print('OK widget delete removes only the requested widget')

validation = qf_builder.validate_project(slug)
assert validation['ok'], validation
assert 'kpi_users' in qf_builder.load_page(slug, 'studio.yaml')['widgets']
print('OK project validates after widget authoring')
print('QF BUILDER WIDGET TESTS PASSED')
