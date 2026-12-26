"""Warehouse ERP widget dashboard test.

Runs the warehouse example project with an isolated SQLite database and proves
the rendered `/` dashboard is a QF widget grid (metric KPIs, list rows, quick
action links, chart canvas and a shared `_shared.yaml` widget) while native
warehouse command flows still work.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PROJECT = ROOT / 'examples' / 'warehouse_erp'
DB = Path('/tmp/warehouse-erp-widgets-test.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB) + suffix).unlink(missing_ok=True)

ENV = {
    **os.environ,
    'QF_DB_DIR': str(PROJECT / 'qf' / 'db'),
    'QF_DB_MANIFEST': str(PROJECT / 'qf' / 'db' / 'manifest.yaml'),
    'QF_PAGES_DIR': str(PROJECT / 'pages'),
    'QF_PACKS': 'core_platform',
    'QF_SEED_PROFILE': 'warehouse',
    'DATABASE_URL': f'sqlite:///{DB}',
    'QF_AUTO_MIGRATE': '0',
    'TZ': 'UTC',
}
for stray in ('QF_APP_DIR',):
    ENV.pop(stray, None)
os.environ.update(ENV)

subprocess.run([sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
               cwd=ROOT, env=ENV, check=True, capture_output=True, text=True)

sys.path.insert(0, str(ROOT))
from app import app  # noqa: E402
from hms.services.qf_models import get_model  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()

assert client.get('/auth/login').status_code == 200
login = client.post('/auth/login',
                    data={'username': 'admin', 'password': 'admin123'},
                    follow_redirects=False)
assert login.status_code == 302, login.status_code


def post_action(path: str, data: dict):
    response = client.post(path, data=data, follow_redirects=False)
    assert response.status_code == 302, (path, response.status_code)
    return response


# Seed representative warehouse data through the native command actions.
post_action('/q/warehouse.items/action/warehouse.item.create', {
    'sku': 'WGT-1', 'name': 'Widget Bolt', 'uom': 'unit', 'unit_cost': '10',
    'sale_price': '15', 'reorder_level': '5', 'is_active': '1',
})
post_action('/q/warehouse.warehouses/action/warehouse.create', {
    'code': 'WGW1', 'name': 'Widget Warehouse', 'city': 'Addis',
    'country': 'ET', 'is_active': '1',
})
Items = get_model('Items')
Warehouses = get_model('Warehouses')
Suppliers = get_model('Suppliers')
Customers = get_model('Customers')
with app.app_context():
    item_id = Items.query.filter_by(sku='WGT-1').one().id
    warehouse_id = Warehouses.query.filter_by(code='WGW1').one().id
post_action('/q/warehouse.warehouses/action/warehouse.location.create', {
    'warehouse_id': str(warehouse_id), 'code': 'WA1', 'name': 'Aisle A Bin 1',
    'zone': 'A', 'aisle': '1', 'bin': '1', 'is_active': '1',
})
Locations = get_model('Locations')
with app.app_context():
    location_id = Locations.query.filter_by(code='WA1').one().id
post_action('/q/warehouse.stock/action/warehouse.stock.adjust', {
    'item_id': str(item_id), 'location_id': str(location_id),
    'quantity': '25', 'movement_type': 'receipt', 'reference': 'INIT',
})
post_action('/q/warehouse.partners/action/warehouse.supplier.create', {
    'code': 'WSUP1', 'name': 'Widget Supplies', 'is_active': '1',
})
post_action('/q/warehouse.partners/action/warehouse.customer.create', {
    'code': 'WCUS1', 'name': 'Widget Customer', 'is_active': '1',
})
with app.app_context():
    supplier_id = Suppliers.query.filter_by(code='WSUP1').one().id
    customer_id = Customers.query.filter_by(code='WCUS1').one().id
post_action('/q/warehouse.purchase_orders/action/warehouse.purchase_order.create', {
    'po_number': 'WPO-1', 'supplier_id': str(supplier_id),
    'warehouse_id': str(warehouse_id), 'item_id': str(item_id),
    'quantity': '10', 'unit_cost': '10', 'order_date': '2026-12-02',
})
post_action('/q/warehouse.sales_orders/action/warehouse.sales_order.create', {
    'so_number': 'WSO-1', 'customer_id': str(customer_id),
    'warehouse_id': str(warehouse_id), 'item_id': str(item_id),
    'quantity': '3', 'unit_price': '20', 'order_date': '2026-12-02',
})
SalesOrders = get_model('SalesOrders')
with app.app_context():
    so_id = SalesOrders.query.filter_by(so_number='WSO-1').one().id
post_action('/q/warehouse.shipments/action/warehouse.shipment.create', {
    'shipment_number': 'WSHP-1', 'sales_order_id': str(so_id),
    'warehouse_id': str(warehouse_id), 'carrier': 'FastCo',
    'ship_date': '2026-12-03',
})
print('OK warehouse flows seed data through native actions')

# ---------------------------------------------------------------------------
# Parse the example definitions to know which widgets to expect
# ---------------------------------------------------------------------------
pages_dir = PROJECT / 'pages'
shared_path = pages_dir / '_shared.yaml'
home_path = pages_dir / 'home_dashboard.yaml'
assert shared_path.is_file(), 'warehouse _shared.yaml with widgets is missing'
home_data = yaml.safe_load(home_path.read_text(encoding='utf-8')) or {}
shared_data = yaml.safe_load(shared_path.read_text(encoding='utf-8')) or {}
shared_widgets = shared_data.get('widgets') or {}
assert isinstance(shared_widgets, dict) and shared_widgets, \
    '_shared.yaml must declare shared widgets'
home_widgets = home_data.get('widgets') or {}


def collect_widget_defs(node, out):
    if isinstance(node, dict):
        if node.get('type') in {'metric', 'list', 'chart', 'detail',
                                'quick_actions', 'custom'}:
            out.append(node)
        for value in node.values():
            collect_widget_defs(value, out)
    elif isinstance(node, list):
        for value in node:
            collect_widget_defs(value, out)


defs = []
collect_widget_defs(home_data.get('views') or {}, defs)
for entry in (home_widgets.values() if isinstance(home_widgets, dict) else []):
    if isinstance(entry, dict):
        defs.append(entry)
for entry in shared_widgets.values():
    if isinstance(entry, dict):
        defs.append(entry)
types = {item.get('type') for item in defs}
assert {'metric', 'list', 'quick_actions', 'chart'} <= types, types


def contains_string(node, target):
    if isinstance(node, str):
        return node == target
    if isinstance(node, dict):
        return any(contains_string(value, target)
                   for value in node.values())
    if isinstance(node, list):
        return any(contains_string(value, target) for value in node)
    return False


search_root = {key: value for key, value in home_data.items()
               if key != 'widgets'}
used_shared = [
    key for key in shared_widgets
    if key not in home_widgets and contains_string(search_root, key)
]
assert used_shared, 'home_dashboard.yaml must reference a shared _shared.yaml widget'
shared_title = None
for key in used_shared:
    definition = shared_widgets[key]
    if isinstance(definition, dict):
        shared_title = definition.get('title') or definition.get('subtitle')
        if shared_title:
            break
assert shared_title, f'shared widgets {used_shared} need a rendered title'

# ---------------------------------------------------------------------------
# Rendered `/` widget dashboard
# ---------------------------------------------------------------------------
response = client.get('/')
assert response.status_code == 200, response.status_code
body = response.get_data(as_text=True)
assert 'Traceback' not in body
assert any(marker in body for marker in
           ('qf-widget', 'widget-grid', 'data-qf-widget', 'data-widget')), \
    'dashboard must render QF widget grid markup'

# Metric labels/values from warehouse.dashboard
metric_defs = [item for item in defs
               if item.get('type') == 'metric'
               and item.get('query') == 'warehouse.dashboard']
assert metric_defs, 'dashboard needs metric widgets backed by warehouse.dashboard'
dashboard_json = client.get('/q/api/query/warehouse.dashboard')
assert dashboard_json.status_code == 200
summary = dashboard_json.get_json()
for item in metric_defs:
    title = item.get('title')
    if title:
        assert title in body, f'metric title {title!r} missing from dashboard'
    value_key = item.get('value')
    if isinstance(value_key, str) and value_key in summary:
        expected_value = summary[value_key]
        try:
            expected_text = str(int(float(expected_value)))
        except (TypeError, ValueError):
            expected_text = str(expected_value)
        assert expected_text in body, (value_key, expected_text)

# List rows from warehouse.items
list_defs = [item for item in defs
             if item.get('type') == 'list'
             and item.get('query') == 'warehouse.items']
assert list_defs, 'dashboard needs a list widget backed by warehouse.items'
assert 'Widget Bolt' in body, 'warehouse.items list row missing from dashboard'
columns = list_defs[0].get('columns') or []
column_keys = {col.get('key') if isinstance(col, dict) else col
               for col in columns}
if 'sku' in column_keys:
    assert 'WGT-1' in body, 'warehouse.items SKU missing from dashboard'

# Quick action links to warehouse pages
quick_defs = [item for item in defs if item.get('type') == 'quick_actions']
assert quick_defs, 'dashboard needs a quick_actions widget'
action_count = 0
for item in quick_defs:
    title = item.get('title')
    if title:
        assert title in body, f'quick actions title {title!r} missing'
    for action in item.get('actions') or []:
        if not isinstance(action, dict):
            continue
        action_count += 1
        label = action.get('label')
        if label:
            assert label in body, f'quick action label {label!r} missing'
        if action.get('page'):
            assert str(action['page']).startswith('warehouse.'), action
            expected = f"/q/{action['page']}"
            if action.get('tab'):
                expected += f"/{action['tab']}"
            assert expected in body, f'quick action link {expected!r} missing'
        elif action.get('url'):
            assert str(action['url']) in body, action['url']
assert action_count, 'quick_actions widget has no actions'

# Chart canvas + shared widget
assert '<canvas' in body, 'chart widget must render a Chart.js canvas'
assert shared_title in body, f'shared widget {shared_title!r} not rendered'

for leaked in ('Blood Bank', 'Medical records', 'Appointments', 'HealthOS',
               'Revenue cycle', 'Clinical catalogs'):
    assert leaked not in body, f'hospital leakage: {leaked}'
print('OK warehouse dashboard renders widget grid, metrics, list, actions, chart and shared widget')

# ---------------------------------------------------------------------------
# Existing warehouse flow still works after the widget dashboard renders
# ---------------------------------------------------------------------------
post_action('/q/warehouse.items/action/warehouse.item.create', {
    'sku': 'WGT-2', 'name': 'Second Widget', 'uom': 'unit', 'unit_cost': '5',
    'sale_price': '8', 'reorder_level': '2', 'is_active': '1',
})
with app.app_context():
    created = Items.query.filter_by(sku='WGT-2').one()
    assert created.name == 'Second Widget'
body_after = client.get('/').get_data(as_text=True)
assert 'Second Widget' in body_after, 'widget list must reflect the new item'
print('OK warehouse item create flow still persists and renders')
print('WAREHOUSE ERP WIDGET TESTS PASSED')
