"""Warehouse ERP QF-only project test.

This proves the template can run a new vertical with **no warehouse Python
connector**: tables/relations/permissions/pages/commands are YAML, and the QF
engine generates the ORM models.

Run from the repo root:
    .venv/bin/python tests/warehouse_erp.py
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJECT = ROOT / 'examples' / 'warehouse_erp'
DB = Path('/tmp/warehouse-erp-test.db')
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
}
os.environ.update(ENV)

subprocess.run([sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
               cwd=ROOT, env=ENV, check=True, capture_output=True)

sys.path.insert(0, str(ROOT))
from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.services.qf_models import get_model  # noqa: E402
from sqlalchemy import text  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
login_html = client.get('/auth/login').get_data(as_text=True)
assert 'Warehouse ERP' in login_html, 'login must use the QF app identity'
assert 'HealthOS' not in login_html, 'login must not show the hospital identity'
print('OK QF login identity is warehouse-branded')

response = client.post('/auth/login',
                       data={'username': 'admin', 'password': 'admin123'},
                       follow_redirects=False)
assert response.status_code == 302, response.status_code

PAGES = [
    '/', '/q/warehouse.items', '/q/warehouse.warehouses',
    '/q/warehouse.stock', '/q/warehouse.partners',
    '/q/warehouse.purchase_orders', '/q/warehouse.sales_orders',
    '/q/warehouse.shipments',
]
for path in PAGES:
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
print('OK warehouse pages render', len(PAGES))

items_html = client.get('/q/warehouse.items').get_data(as_text=True)
assert 'Inventory' in items_html, 'QF navigation must show warehouse groups'
for bad in ('Blood Bank', 'Medical records', 'Patients', 'Appointments',
            'Revenue cycle', 'Clinical catalogs'):
    assert bad not in items_html, f'hospital navigation leaked: {bad}'
print('OK QF navigation is warehouse-only (no hospital links)')


def post(path: str, data: dict) -> None:
    response = client.post(path, data=data, follow_redirects=False)
    assert response.status_code == 302, (path, response.status_code)


post('/q/warehouse.items/action/warehouse.item.create', {
    'sku': 'SKU-1', 'name': 'Widget', 'uom': 'unit', 'unit_cost': '10',
    'sale_price': '15', 'reorder_level': '5', 'is_active': '1',
})
Items = get_model('Items')
with app.app_context():
    item = Items.query.filter_by(sku='SKU-1').one()
    item_id = item.id
print('OK native item.create')

post('/q/warehouse.warehouses/action/warehouse.create', {
    'code': 'WH1', 'name': 'Main Warehouse', 'city': 'Addis',
    'country': 'ET', 'is_active': '1',
})
Warehouses = get_model('Warehouses')
with app.app_context():
    warehouse = Warehouses.query.filter_by(code='WH1').one()
    warehouse_id = warehouse.id
print('OK native warehouse.create')

post('/q/warehouse.warehouses/action/warehouse.location.create', {
    'warehouse_id': str(warehouse_id), 'code': 'A1', 'name': 'Aisle A Bin 1',
    'zone': 'A', 'aisle': '1', 'bin': '1', 'is_active': '1',
})
Locations = get_model('Locations')
with app.app_context():
    location = Locations.query.filter_by(code='A1').one()
    location_id = location.id
print('OK native location.create')

post('/q/warehouse.partners/action/warehouse.supplier.create', {
    'code': 'SUP1', 'name': 'ACME Supplies', 'is_active': '1',
})
post('/q/warehouse.partners/action/warehouse.customer.create', {
    'code': 'CUS1', 'name': 'Customer One', 'is_active': '1',
})
Suppliers = get_model('Suppliers')
Customers = get_model('Customers')
with app.app_context():
    supplier_id = Suppliers.query.filter_by(code='SUP1').one().id
    customer_id = Customers.query.filter_by(code='CUS1').one().id
print('OK native supplier/customer create')

post('/q/warehouse.stock/action/warehouse.stock.adjust', {
    'item_id': str(item_id), 'location_id': str(location_id),
    'quantity': '25', 'movement_type': 'receipt', 'reference': 'INIT',
})
StockLevels = get_model('StockLevels')
StockMovements = get_model('StockMovements')
with app.app_context():
    stock = StockLevels.query.filter_by(item_id=item_id,
                                        location_id=location_id).one()
    assert stock.quantity == 25
    assert StockMovements.query.filter_by(item_id=item_id).count() == 1
print('OK native stock.adjust upsert + movement child')

post('/q/warehouse.purchase_orders/action/warehouse.purchase_order.create', {
    'po_number': 'PO-1', 'supplier_id': str(supplier_id),
    'warehouse_id': str(warehouse_id), 'item_id': str(item_id),
    'quantity': '10', 'unit_cost': '10', 'order_date': '2026-12-02',
})
PurchaseOrders = get_model('PurchaseOrders')
with app.app_context():
    po = PurchaseOrders.query.filter_by(po_number='PO-1').one()
    assert po.total_amount == 100
print('OK native purchase_order.create')

post('/q/warehouse.sales_orders/action/warehouse.sales_order.create', {
    'so_number': 'SO-1', 'customer_id': str(customer_id),
    'warehouse_id': str(warehouse_id), 'item_id': str(item_id),
    'quantity': '3', 'unit_price': '20', 'order_date': '2026-12-02',
})
SalesOrders = get_model('SalesOrders')
with app.app_context():
    so = SalesOrders.query.filter_by(so_number='SO-1').one()
    assert so.total_amount == 60
    so_id = so.id
print('OK native sales_order.create')

post('/q/warehouse.shipments/action/warehouse.shipment.create', {
    'shipment_number': 'SHP-1', 'sales_order_id': str(so_id),
    'warehouse_id': str(warehouse_id), 'carrier': 'FastCo',
    'ship_date': '2026-12-03',
})
Shipments = get_model('Shipments')
with app.app_context():
    assert Shipments.query.filter_by(shipment_number='SHP-1').count() == 1
    tables = [row[0] for row in db.session.execute(
        text("select name from sqlite_master where type='table'"))]
    assert 'clinics' not in tables, 'healthcare pack must not be loaded'
    assert 'warehouses' in tables and 'items' in tables
    assert len(tables) == 37, tables
print('OK native shipment.create')

# No warehouse Python connector was needed.
from hms.services.qf_domain import resolve  # noqa: E402
assert resolve('domain.clinical', 'command', 'warehouse.item.create') is None
assert resolve('domain.finance', 'command', 'warehouse.stock.adjust') is None
print('OK warehouse commands are pure QF (no Python connector)')
print('WAREHOUSE ERP TESTS PASSED')

# ---------------------------------------------------------------------------
# Accounting demo: sale/purchase posting to GL (reuses QF accounting tables).
# ---------------------------------------------------------------------------
from hms.services.qf_services import run_command, run_query  # noqa: E402

with app.app_context():
    seed = run_command('warehouse.accounting.seed_demo', {'actor': None, 'session': {}}, {})
    assert seed['ok'] is True

    # Sale posting to GL
    sale = run_command('warehouse.accounting.post_sale',
                       {'actor': None, 'session': {}},
                       {'sales_order_id': so_id, 'entry_date': '2026-01-10'})
    assert sale['entry_number'] == f'JE-SO-{so_id}', sale
    assert float(sale['amount']) == 30.0, sale

    # Purchase posting to GL
    purchase = run_command('warehouse.accounting.post_purchase',
                           {'actor': None, 'session': {}},
                           {'purchase_order_id': po_id, 'entry_date': '2026-01-11'})
    assert purchase['entry_number'] == f'JE-PO-{po_id}', purchase
    assert float(purchase['amount']) == 50.0, purchase

    journals = run_query('warehouse.accounting.journals', {'actor': None, 'session': {}}, {})
    assert len(journals) == 2, journals
    assert all(float(j['total_debit']) == float(j['total_credit']) for j in journals)

    tb = run_query('warehouse.accounting.trial_balance', {'actor': None, 'session': {}}, {})
    posted = set(tb['posted_entry_ids'])
    lines = [l for l in tb['lines'] if l['journal_entry_id'] in posted]
    total_debit = round(sum(float(l['debit'] or 0) for l in lines), 2)
    total_credit = round(sum(float(l['credit'] or 0) for l in lines), 2)
    assert total_debit == total_credit == 80.0, (total_debit, total_credit)

    accounts = {a['code']: a for a in tb['accounts']}
    balances = {}
    for a in tb['accounts']:
        aid = a['id']
        d = round(sum(float(l['debit'] or 0) for l in lines if l['account_id'] == aid), 2)
        c = round(sum(float(l['credit'] or 0) for l in lines if l['account_id'] == aid), 2)
        if a['normal_balance'] == 'debit':
            balances[a['code']] = round(d - c, 2)
        else:
            balances[a['code']] = round(c - d, 2)
    assert balances['1200'] == 30.0, balances  # AR from sale
    assert balances['4000'] == 30.0, balances  # Revenue
    assert balances['1300'] == 50.0, balances  # Inventory
    assert balances['2000'] == 50.0, balances  # AP

print('OK warehouse sale/purchase posted to GL and trial balance reconciles')

# Accounting page renders
response = client.get('/q/warehouse.accounting')
assert response.status_code == 200, response.status_code
body = response.get_data(as_text=True)
assert 'JE-SO-' in body and 'JE-PO-' in body
print('OK warehouse accounting page renders journals')
print('WAREHOUSE ERP QF TEST PASSED')
