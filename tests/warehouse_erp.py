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
    assert len(tables) == 47, tables
print('OK native shipment.create')

# No warehouse Python connector was needed.
from hms.services.qf_domain import resolve  # noqa: E402
assert resolve('domain.clinical', 'command', 'warehouse.item.create') is None
assert resolve('domain.finance', 'command', 'warehouse.stock.adjust') is None
print('OK warehouse commands are pure QF (no Python connector)')

# E2 inventory depth smoke: receive, transfer, reserve, issue, return, stocktake, reorder.
post('/q/warehouse.stock/action/warehouse.stock.receive', {
    'item_id': str(item_id), 'location_id': str(location_id),
    'quantity': '5', 'batch_number': 'B-DEPTH', 'unit_cost': '10',
})
post('/q/warehouse.warehouses/action/warehouse.location.create', {
    'warehouse_id': str(warehouse_id), 'code': 'B2', 'name': 'B aisle 2', 'is_active': '1',
})
Locations = get_model('Locations')
with app.app_context():
    loc2_id = Locations.query.filter_by(code='B2').one().id
post('/q/warehouse.stock/action/warehouse.transfer.create', {
    'transfer_number': 'TRF-DEPTH', 'item_id': str(item_id),
    'from_location_id': str(location_id), 'to_location_id': str(loc2_id), 'quantity': '2',
})
StockTransfers = get_model('StockTransfers')
with app.app_context():
    tid = StockTransfers.query.filter_by(transfer_number='TRF-DEPTH').one().id
post('/q/warehouse.stock/action/warehouse.transfer.ship', {'transfer_id': str(tid)})
post('/q/warehouse.stock/action/warehouse.transfer.receive', {'transfer_id': str(tid)})
post('/q/warehouse.stock/action/warehouse.stock.reserve', {
    'item_id': str(item_id), 'location_id': str(location_id), 'quantity': '1', 'reference': 'DEPTH',
})
StockReservations = get_model('StockReservations')
with app.app_context():
    rid = StockReservations.query.order_by(StockReservations.id.desc()).first().id
post('/q/warehouse.stock/action/warehouse.stock.release', {'reservation_id': str(rid)})
post('/q/warehouse.stock/action/warehouse.stock.issue', {
    'item_id': str(item_id), 'location_id': str(location_id), 'quantity': '1', 'reference': 'DEPTH-ISSUE',
})
post('/q/warehouse.stock/action/warehouse.return.create', {
    'rma_number': 'RMA-DEPTH', 'location_id': str(location_id), 'item_id': str(item_id),
    'quantity': '1', 'reason': 'damaged', 'return_type': 'customer',
})
post('/q/warehouse.stock/action/warehouse.stocktake.create', {
    'stocktake_number': 'ST-DEPTH', 'warehouse_id': str(warehouse_id),
})
Stocktakes = get_model('Stocktakes')
with app.app_context():
    sid = Stocktakes.query.filter_by(stocktake_number='ST-DEPTH').one().id
post('/q/warehouse.stock/action/warehouse.stocktake.count', {
    'stocktake_id': str(sid), 'item_id': str(item_id), 'location_id': str(location_id),
    'counted_quantity': '30',
})
post('/q/warehouse.stock/action/warehouse.stocktake.approve', {'stocktake_id': str(sid)})
post('/q/warehouse.stock/action/warehouse.reorder.suggest', {
    'item_id': str(item_id), 'location_id': str(location_id), 'suggested_quantity': '7', 'reason': 'low',
})

# Tracked item transfer preserves batch/serial/expiry metadata end to end.
post('/q/warehouse.items/action/warehouse.item.create', {
    'sku': 'TRACK-1', 'name': 'Tracked Widget', 'uom': 'unit', 'unit_cost': '10',
    'track_batch': '1', 'track_serial': '1', 'track_expiry': '1', 'is_active': '1',
})
Items = get_model('Items')
with app.app_context():
    tracked_item_id = Items.query.filter_by(sku='TRACK-1').one().id
post('/q/warehouse.stock/action/warehouse.stock.receive', {
    'item_id': str(tracked_item_id), 'location_id': str(location_id),
    'quantity': '3', 'batch_number': 'TRK-BATCH', 'lot_number': 'TRK-SERIAL',
    'expiry_date': '2027-06-01', 'unit_cost': '10',
})
StockBatches = get_model('StockBatches')
with app.app_context():
    tracked_batch_id = StockBatches.query.filter_by(batch_number='TRK-BATCH').one().id
post('/q/warehouse.warehouses/action/warehouse.location.create', {
    'warehouse_id': str(warehouse_id), 'code': 'T2', 'name': 'Tracked aisle 2', 'is_active': '1',
})
Locations = get_model('Locations')
with app.app_context():
    tracked_loc2_id = Locations.query.filter_by(code='T2').one().id
post('/q/warehouse.stock/action/warehouse.transfer.create', {
    'transfer_number': 'TRF-TRACKED', 'item_id': str(tracked_item_id),
    'from_location_id': str(location_id), 'to_location_id': str(tracked_loc2_id),
    'quantity': '2', 'batch_id': str(tracked_batch_id),
})
StockTransfers = get_model('StockTransfers')
with app.app_context():
    tracked_tid = StockTransfers.query.filter_by(transfer_number='TRF-TRACKED').one().id
post('/q/warehouse.stock/action/warehouse.transfer.ship', {'transfer_id': str(tracked_tid)})
post('/q/warehouse.stock/action/warehouse.transfer.receive', {'transfer_id': str(tracked_tid)})
with app.app_context():
    dest_batch = StockBatches.query.filter_by(location_id=tracked_loc2_id,
                                            batch_number='TRK-BATCH').one()
    assert dest_batch.lot_number == 'TRK-SERIAL', dest_batch.lot_number
    assert dest_batch.expiry_date is not None
    assert dest_batch.quantity_remaining == 2
    ValuationLayers = get_model('ValuationLayers')
    assert ValuationLayers.query.filter_by(location_id=tracked_loc2_id,
                                          batch_id=dest_batch.id).count() == 1
print('OK tracked transfer preserves batch/serial/expiry and valuation')

# Fail-closed: tracked item transfer without source batch metadata is refused.
post('/q/warehouse.items/action/warehouse.item.create', {
    'sku': 'TRACK-2', 'name': 'Tracked Widget 2', 'uom': 'unit', 'unit_cost': '10',
    'track_batch': '1', 'track_serial': '1', 'track_expiry': '1', 'is_active': '1',
})
with app.app_context():
    tracked2_item_id = Items.query.filter_by(sku='TRACK-2').one().id
before = 0
with app.app_context():
    before = StockTransfers.query.count()
response = client.post('/q/warehouse.stock/action/warehouse.transfer.create', data={
    'transfer_number': 'TRF-TRACKED-FAIL', 'item_id': str(tracked2_item_id),
    'from_location_id': str(location_id), 'to_location_id': str(tracked_loc2_id),
    'quantity': '1',
}, follow_redirects=False)
with app.app_context():
    assert StockTransfers.query.count() == before, 'fail-closed transfer created a row'
print('OK tracked transfer without source batch is fail-closed')

# Stocktake approval does not create tracking-incomplete STK-LOT batches.
Stocktakes = get_model('Stocktakes')
StocktakeLines = get_model('StocktakeLines')
post('/q/warehouse.stock/action/warehouse.stocktake.create', {
    'stocktake_number': 'ST-TRACKED', 'warehouse_id': str(warehouse_id),
})
with app.app_context():
    tracked_sid = Stocktakes.query.filter_by(stocktake_number='ST-TRACKED').one().id
post('/q/warehouse.stock/action/warehouse.stocktake.count', {
    'stocktake_id': str(tracked_sid), 'item_id': str(item_id),
    'location_id': str(location_id), 'counted_quantity': '999',
})
post('/q/warehouse.stock/action/warehouse.stocktake.approve', {'stocktake_id': str(tracked_sid)})
with app.app_context():
    bad = StockBatches.query.filter(StockBatches.batch_number.like('STK-%')).count()
    assert bad == 0, bad
print('OK stocktake approval creates no tracking-incomplete batches')

print('OK E2 inventory depth flows')
print('WAREHOUSE ERP TESTS PASSED')
