"""Visual report builder parity test (issue #2 / P1.5).

Drives the standalone Page Studio over HTTP to prove an author can create a
report view with a query picker, KPI/table/chart sections, column formatting,
totals, drill-down links, parameters/filters, export/cache settings and a live
preview; and that the structured form and raw YAML round-trip the same model.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECTS = Path('/tmp/qf-reporting-builder-projects')
shutil.rmtree(PROJECTS, ignore_errors=True)
os.environ['QF_PROJECTS_DIR'] = str(PROJECTS)
os.environ['DATABASE_URL'] = os.environ.get(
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
                   data={'name': 'Report Studio', 'slug': 'report-studio'},
                   follow_redirects=False).status_code == 302
slug = 'report-studio'
skeleton = '''key: studio.reports
version: 1
status: draft
name: Report Studio
page:
  title: Report Studio
  tabs: []
views: {}
queries: {}
actions: {}
commands: {}
exports: {}
'''
assert client.post(f'/builder/{slug}/pages/new',
                   data={'filename': 'reports.yaml', 'page': skeleton},
                   follow_redirects=False).status_code == 302
base = f'/builder/{slug}/pages/reports.yaml/designer'


def save(section, data):
    response = client.post(f'{base}/{section}/save', data=data,
                           follow_redirects=False)
    assert response.status_code == 302, (section, response.status_code)
    return response


def page():
    return qf_builder.load_page(slug, 'reports.yaml')


# Query + export used by the report
save('query', {'key': 'studio.rows', 'mode': 'rows', 'model': 'User',
               'permission': 'view_items',
               'row_key[]': ['id', 'username', 'email'],
               'row_source[]': ['id', 'username', 'email'],
               'row_mode[]': ['field', 'field', 'field'],
               'row_format[]': ['', '', '']})
save('export', {'key': 'studio.csv', 'query': 'studio.rows',
                'format': 'xlsx', 'filename': 'users_report',
                'permission': 'view_items', 'title': 'Users report',
                'subtitle': 'All users', 'cache_ttl': '120',
                'max_rows': '500', 'async_only': '1',
                'pdf_yaml': '{orientation: landscape, footer: Users}',
                'print_yaml': '{footer: Users}',
                'columns_yaml': '- {key: username, label: Username, format: title}'})
saved_export = page()['exports']['studio.csv']
assert saved_export['format'] == 'xlsx'
assert saved_export['cache_ttl'] == 120 and saved_export['max_rows'] == 500
assert saved_export['async'] is True
assert saved_export['pdf']['orientation'] == 'landscape'
assert saved_export['print']['footer'] == 'Users'
print('OK report export authoring (formats, cache, max rows, async, PDF/print options)')

# Report view via structured fields
save('view', {'key': 'studio.report', 'type': 'report',
              'query': 'studio.rows', 'permission': 'view_items',
              'title': 'User report', 'subtitle': 'Studio authored',
              'export_key': 'studio.csv', 'default_export_format': 'xlsx',
              'cache_ttl': '60'})
view = page()['views']['studio.report']
assert view['type'] == 'report' and view['query'] == 'studio.rows'
assert view['export_key'] == 'studio.csv' and view['cache_ttl'] == 60
assert view['default_export_format'] == 'xlsx'
print('OK structured report view settings')

# Report parameters/filters through the visual editor
save('view_field', {'view_key': 'studio.report', 'list_key': 'filters',
                    'index': '', 'label': 'Search users', 'param': 'q',
                    'type': 'text', 'col': '3', 'placeholder': 'Username'})
save('view_field', {'view_key': 'studio.report', 'list_key': 'filters',
                    'index': '', 'label': 'Active', 'param': 'active',
                    'type': 'select', 'col': '2', 'default': '1',
                    'options_yaml': '[{value: "1", label: Active}, {value: "0", label: Inactive}]'})
filters = page()['views']['studio.report']['filters']
assert len(filters) == 2
assert filters[0] == {'label': 'Search users', 'param': 'q', 'type': 'text',
                      'col': 3, 'placeholder': 'Username'}
assert filters[1]['options'][0]['value'] == '1'
print('OK report parameters/filters structured editor')

# KPI section
save('view_field', {'view_key': 'studio.report', 'list_key': 'sections',
                    'index': '', 'key': 'summary', 'type': 'kpi',
                    'title': 'Summary',
                    'metrics_yaml': '- {key: total, label: Total users, agg: count}\n- {key: admins, label: Admins, expr: "count_where(rows, \'role_id\', 1)"}'})
# Table section with grouping, totals and rendered columns
save('view_field', {'view_key': 'studio.report', 'list_key': 'sections',
                    'index': '', 'key': 'users_table', 'type': 'table',
                    'title': 'Users', 'query': 'studio.rows',
                    'group_by': 'role_id', 'totals': '1', 'limit': '50',
                    'columns_yaml': '- {key: username, label: Username, format: title, total: true, drilldown: {page: staff.directory, params: {user_id: "$id"}}}\n- {key: id, label: ID, hidden: true}'})
# Chart section with config
save('view_field', {'view_key': 'studio.report', 'list_key': 'sections',
                    'index': '', 'key': 'user_chart', 'type': 'chart',
                    'title': 'Users chart', 'query': 'studio.rows',
                    'chart_type': 'line', 'label_key': 'username',
                    'value_key': 'id', 'color': '#198754'})
# Note section
save('view_field', {'view_key': 'studio.report', 'list_key': 'sections',
                    'index': '', 'key': 'note', 'type': 'note',
                    'text': 'Preview note'})
sections = page()['views']['studio.report']['sections']
assert [item['type'] for item in sections] == ['kpi', 'table', 'chart', 'note']
assert sections[0]['metrics'][0]['key'] == 'total'
assert sections[1]['group_by'] == 'role_id' and sections[1]['totals'] is True
assert sections[1]['columns'][0]['total'] is True
assert sections[1]['columns'][1]['hidden'] is True
assert sections[2]['chart_type'] == 'line'
assert sections[2]['label_key'] == 'username' and sections[2]['value_key'] == 'id'
print('OK report sections: KPI, grouped table, chart config and note')

# Column format/total/drilldown editor
save('view_field', {'view_key': 'studio.report', 'list_key': 'columns',
                    'index': '', 'key': 'username', 'label': 'Username',
                    'type': 'text', 'format': 'title', 'total': '1',
                    'width': '160',
                    'drilldown_yaml': '{page: staff.directory, params: {user_id: "$id"}}'})
columns = page()['views']['studio.report']['columns']
assert len(columns) == 1
column = columns[0]
assert column['key'] == 'username' and column['format'] == 'title'
assert column['total'] is True and column['width'] == '160'
assert column['drilldown'] == {'page': 'staff.directory',
                               'params': {'user_id': '$id'}}
print('OK column format/total/drill-down editor')

# Studio screens expose query picker, report panels, preview and lookup keys
html = client.get(f'{base}?section=views&edit=studio.report').get_data(as_text=True)
for marker in ('Report sections', 'Report parameters', 'Preview report',
               'Report export key', 'Cache TTL', 'studio.rows',
               'studio.csv', 'Users', 'user_chart'):
    assert marker in html, marker
html_section = client.get(
    f'{base}?section=views&view=studio.report&new=1&list_key=sections').get_data(as_text=True)
for marker in ('New report section', 'Chart type', 'Label / X key',
               'Value / Y key', 'KPI/metrics', 'Group by', 'Totals'):
    assert marker in html_section, marker
html_filter = client.get(
    f'{base}?section=views&view=studio.report&new=1&list_key=filters').get_data(as_text=True)
assert 'New report filter' in html_filter and 'Options query' in html_filter
html_column = client.get(
    f'{base}?section=views&view=studio.report&new=1&list_key=columns').get_data(as_text=True)
for marker in ('Drill-down link', 'Total', 'Money', 'Format'):
    assert marker in html_column, marker
print('OK Page Studio renders the visual report builder screens')

# Preview endpoint works without a materialised database (sample-data fallback)
preview = client.get(
    f'/builder/{slug}/pages/reports.yaml/designer/preview?view=studio.report')
assert preview.status_code == 200, preview.status_code
preview_html = preview.get_data(as_text=True)
for marker in ('report preview', 'User report', 'Summary', 'Total users',
               'Users chart', 'Users', 'Username', 'Preview note',
               'Search users', 'line', 'drill-down'):
    assert marker in preview_html, marker
assert 'Traceback' not in preview_html
bad_preview = client.get(
    f'/builder/{slug}/pages/reports.yaml/designer/preview?view=missing')
assert bad_preview.status_code == 302
print('OK report builder preview renders sections, filters, chart and drill-down markers')

# Raw YAML parity + unknown-key preservation
raw = page()
raw['views']['studio.report']['future_report_key'] = {'kept': True}
raw['views']['studio.report']['sections'][0]['future_section_key'] = 'kept'
response = client.post(f'/builder/{slug}/pages/reports.yaml',
                       data={'filename': 'reports.yaml',
                             'page': yaml.safe_dump(raw)},
                       follow_redirects=False)
assert response.status_code == 302
assert page()['views']['studio.report']['future_report_key'] == {'kept': True}
# Structured edit of the section must preserve the unknown key and section data
save('view_field', {'view_key': 'studio.report', 'list_key': 'sections',
                    'index': '0', 'key': 'summary', 'type': 'kpi',
                    'title': 'Summary edited',
                    'metrics_yaml': '- {key: total, label: Total users, agg: count}'})
edited = page()['views']['studio.report']
assert edited['sections'][0]['title'] == 'Summary edited'
assert edited['sections'][0]['future_section_key'] == 'kept'
assert edited['future_report_key'] == {'kept': True}
# Raw YAML edit and reload round-trip exactly
raw = page()
raw['views']['studio.report']['title'] = 'Raw edited report'
response = client.post(f'/builder/{slug}/pages/reports.yaml',
                       data={'filename': 'reports.yaml',
                             'page': yaml.safe_dump(raw)},
                       follow_redirects=False)
assert response.status_code == 302
assert page()['views']['studio.report']['title'] == 'Raw edited report'
assert page()['views']['studio.report']['sections'][0]['title'] == 'Summary edited'
print('OK raw YAML parity and unknown-key preservation for report definitions')

manifest = qf_builder.language_manifest()
assert not manifest['parity_errors'], manifest['parity_errors']
for key in ('report_section_keys', 'report_filter_keys', 'report_column_keys'):
    assert key in manifest and manifest[key]
assert 'export_key' in manifest['view_keys'] and 'sections' in manifest['view_keys']
assert 'total' in manifest['field_keys'] and 'drilldown' in manifest['field_keys']
assert 'max_rows' in manifest['export_keys']
validation = qf_builder.validate_project(slug)
assert validation['ok'], validation
print('OK language manifest and project validation cover the report builder')
print('REPORTING BUILDER TESTS PASSED')
