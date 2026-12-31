"""QF visual builder end-to-end test.

Creates an isolated project, edits identity/schema/relations/permissions/pages,
validates, applies the project schema/migrations, and writes a data row.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = Path('/tmp/qf-builder-test-projects')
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
response = client.post('/builder/auth/login',
                       data={'username': 'admin', 'password': 'admin123'},
                       follow_redirects=False)
assert response.status_code == 302, response.status_code

assert client.get('/builder').status_code == 200
response = client.post('/builder/projects',
                       data={'name': 'Builder Test', 'slug': 'builder-test'},
                       follow_redirects=False)
assert response.status_code == 302
slug = 'builder-test'
project = qf_builder.project_summary(slug)
assert project['tables'] >= 26
print('OK create project', slug)

# Connector/capability plugin services are authorable in the Services screen.
response = client.post(f'/builder/{slug}/services/new', data={
    'name': 'demo.plugin', 'kind': 'query', 'provider': 'plugin',
    'description': 'Builder plugin service', 'plugin': 'plugin_example',
    'capability': 'example.ping', 'permission': 'plugin_example.view',
    'save': '1',
}, follow_redirects=False)
assert response.status_code == 302, response.status_code
entry = qf_builder.load_service(slug, 'demo.plugin')
assert entry and entry['provider'] == 'plugin'
assert entry['plugin'] == 'plugin_example'
assert entry['capability'] == 'example.ping'
services_html = client.get(f'/builder/{slug}/services').get_data(as_text=True)
assert 'demo.plugin' in services_html and 'plugin_example' in services_html
assert '1 plugin' in services_html
response = client.post(f'/builder/{slug}/services/demo.plugin', data={
    'name': 'demo.plugin', 'kind': 'query', 'provider': 'plugin',
    'description': 'Edited plugin service', 'plugin': 'plugin_example',
    'capability': 'example.catalog', 'permission': 'plugin_example.view',
    'save': '1',
}, follow_redirects=False)
assert response.status_code == 302
assert qf_builder.load_service(slug, 'demo.plugin')['capability'] == \
    'example.catalog'
response = client.post(f'/builder/{slug}/services/build', data={},
                       follow_redirects=False)
assert response.status_code == 302
lock_text = (PROJECTS / slug / 'qf' / 'services.lock.yaml').read_text()
assert 'plugin: 1' in lock_text, lock_text
assert 'example.catalog' in lock_text
response = client.post(f'/builder/{slug}/services/demo.plugin/delete',
                       data={}, follow_redirects=False)
assert response.status_code == 302
assert qf_builder.load_service(slug, 'demo.plugin') is None
print('OK plugin service create/edit/build/delete in Services screen')

response = client.post(f'/builder/{slug}/identity', data={
    'name': 'Builder Test', 'short_name': 'BT', 'tagline': 'Built in QF',
    'icon': 'fas fa-cube', 'login_title': 'Builder Test',
    'login_subtitle': 'Sign in', 'show_default_credentials': '1',
}, follow_redirects=False)
assert response.status_code == 302
assert 'Builder Test' in (PROJECTS / slug / 'app.yaml').read_text()
print('OK identity saved')

response = client.post(f'/builder/{slug}/tables/app/new/save', data={
    'table': 'products', 'original': '', 'pack': 'app',
    'col_name[]': ['id', 'sku', 'name', 'price'],
    'col_type[]': ['integer', 'string(60)', 'string(160)', 'float'],
    'col_pk[]': ['1', '', '', ''],
    'col_nullable[]': ['1', '', '', ''],
    'col_unique[]': ['', '1', '', ''],
    'col_default[]': ['', '', '', '0'],
    'indexes': '[]', 'foreign_keys': '[]', 'unique_constraints': '[]',
}, follow_redirects=False)
assert response.status_code == 302
assert qf_builder.load_table(slug, 'products') is not None
print('OK table designer saved columns')

response = client.post(f'/builder/{slug}/relations', data={
    'name': 'product_parent', 'type': 'belongs_to', 'from_table': 'products',
    'to_table': 'products', 'foreign_key': 'id', 'pack': 'app',
}, follow_redirects=False)
assert response.status_code == 302
assert 'product_parent' in qf_builder.load_relations(slug)
print('OK relation designer')

response = client.post(f'/builder/{slug}/permissions', data={
    'generate': '1',
}, follow_redirects=False)
assert response.status_code == 302
perms = qf_builder.load_permissions(slug)
assert 'products' in perms['crud']['tables']
assert 'products' in perms['rules']['rules']
print('OK CRUD + rule registry generated')

page = '''key: app.products
version: 1
status: published
name: Products
page:
  title: Products
  tabs:
    - {key: list, label: Products, view: products.list, default: true}
views:
  products.list:
    type: list
    query: app.products
queries:
  app.products:
    model: Products
    rows: {id: id, sku: sku, name: name, price: price}
'''
response = client.post(f'/builder/{slug}/pages/new',
                       data={'filename': 'products.yaml', 'page': page},
                       follow_redirects=False)
assert response.status_code == 302
assert qf_builder.load_page(slug, 'products.yaml')['key'] == 'app.products'
print('OK page designer saved a page')

validation = qf_builder.validate_project(slug)
assert validation['ok'], validation
print('OK project validation')

response = client.post(f'/builder/{slug}/migrations/apply', data={},
                       follow_redirects=False)
assert response.status_code == 302
rows = qf_builder.list_rows(slug, 'products')
assert rows['columns'] == ['id', 'sku', 'name', 'price']
response = client.post(f'/builder/{slug}/data/products/insert', data={
    'sku': 'P-1', 'name': 'Widget', 'price': '5',
}, follow_redirects=False)
assert response.status_code == 302
rows = qf_builder.list_rows(slug, 'products')
assert rows['total'] == 1 and rows['rows'][0]['sku'] == 'P-1'
print('OK schema apply + data explorer insert')

exported = qf_builder.export_project(slug)
assert exported and exported[:2] == b'PK'
print('OK project export')

client.post(f'/builder/{slug}/delete', follow_redirects=False)
assert not (PROJECTS / slug).exists()
print('OK project delete')
print('QF BUILDER TESTS PASSED')
