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
    '/q/warehouse.shipments', '/q/warehouse.accounting',
    '/q/warehouse.accounting/trial_balance',
    '/q/warehouse.accounting/pnl',
    '/q/warehouse.accounting/balance_sheet',
    '/q/warehouse.accounting/accounts',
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
    po_id = po.id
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
    assert len(tables) == 63, tables
print('OK native shipment.create')

# Sales and purchase orders post to the generic accounting GL via QF actions.
so_page = client.get('/q/warehouse.sales_orders').get_data(as_text=True)
po_page = client.get('/q/warehouse.purchase_orders').get_data(as_text=True)
assert 'Post to GL' in so_page, 'sales-order row action to GL must be visible'
assert 'Post to GL' in po_page, 'purchase-order row action to GL must be visible'
assert f'name="source_id" value="{so_id}"' in so_page, 'row action must carry source_id'
assert f'name="source_id" value="{po_id}"' in po_page, 'row action must carry source_id'
assert 'name="amount" value="60' in so_page and 'name="amount" value="100' in po_page
assert 'name="entry_date" value="2026-12-02"' in so_page
assert 'name="document_type" value="sales_order"' in so_page
assert 'name="document_type" value="purchase_order"' in po_page
assert 'return confirm(' in so_page and 'return confirm(' in po_page
post('/q/warehouse.sales_orders/action/warehouse.sales_order.post_gl', {
    'source_id': str(so_id), 'amount': '60', 'entry_date': '2026-12-02',
    'memo': 'SO-1', 'document_type': 'sales_order',
})
post('/q/warehouse.purchase_orders/action/warehouse.purchase_order.post_gl', {
    'source_id': str(po_id), 'amount': '100', 'entry_date': '2026-12-02',
    'memo': 'PO-1', 'document_type': 'purchase_order',
})
JournalEntries = get_model('JournalEntries')
JournalLines = get_model('JournalLines')
GlAccounts = get_model('GlAccounts')
with app.app_context():
    journals = JournalEntries.query.order_by(JournalEntries.id.asc()).all()
    assert len(journals) == 2, journals
    assert {j.source_type for j in journals} == {'sales_order', 'purchase_order'}
    for entry in journals:
        assert entry.status == 'posted'
        assert float(entry.total_debit) == float(entry.total_credit)
        assert entry.memo in ('SO-1', 'PO-1')
        assert str(entry.entry_date) == '2026-12-02'
    sale = next(j for j in journals if j.source_type == 'sales_order')
    purchase = next(j for j in journals if j.source_type == 'purchase_order')
    assert sale.source_id == so_id and purchase.source_id == po_id
    assert float(sale.total_debit) == 60.0 and float(purchase.total_debit) == 100.0
    codes = {a.code: a for a in GlAccounts.query.all()}
    revenue = codes['4000']
    expense = codes['5000']
    receivable = codes['1100']
    payable = codes['2100']
    sale_lines = {l.account_id: (float(l.debit), float(l.credit))
                  for l in JournalLines.query.filter_by(entry_id=sale.id).all()}
    purchase_lines = {l.account_id: (float(l.debit), float(l.credit))
                      for l in JournalLines.query.filter_by(entry_id=purchase.id).all()}
    assert sale_lines[receivable.id] == (60.0, 0.0), sale_lines
    assert sale_lines[revenue.id] == (0.0, 60.0), sale_lines
    assert purchase_lines[expense.id] == (100.0, 0.0), purchase_lines
    assert purchase_lines[payable.id] == (0.0, 100.0), purchase_lines
    # Posting the same source document twice is refused (idempotency guard).
    from hms.services.qf_domain import call as domain_call
    try:
        domain_call('domain.finance', 'command', 'accounting.document.post',
                    {'actor': None, 'session': {}}, {
            'source_id': so_id, 'amount': '60', 'entry_date': '2026-12-02',
            'memo': 'SO-1', 'document_type': 'sales_order'})
        db.session.commit()
        raise AssertionError('duplicate GL posting accepted')
    except Exception as exc:
        db.session.rollback()
        assert 'already posted' in str(exc).lower(), exc
    assert JournalEntries.query.count() == 2
# The aliased Post-to-GL action obeys the Bend command-law gate too.
bad_post = client.post(
    '/q/warehouse.sales_orders/action/warehouse.sales_order.post_gl',
    data={'source_id': str(so_id), 'amount': '0', 'entry_date': '2026-12-02',
          'memo': 'BAD', 'document_type': 'sales_order'},
    follow_redirects=True)
assert bad_post.status_code == 200
bad_html = bad_post.get_data(as_text=True)
assert 'Traceback' not in bad_html
assert 'refused' in bad_html.lower() or 'positive' in bad_html.lower()
with app.app_context():
    assert JournalEntries.query.count() == 2
accounting_html = client.get('/q/warehouse.accounting/journals').get_data(as_text=True)
assert 'SO-1' in accounting_html and 'PO-1' in accounting_html
tb_html = client.get('/q/warehouse.accounting/trial_balance').get_data(as_text=True)
assert 'Revenue' in tb_html and 'Expense' in tb_html
assert 'Balanced' in tb_html
from hms.services.qf_domain import call as domain_call_query
with app.app_context():
    ctx = {'actor': None, 'session': {}}
    tb = domain_call_query('domain.finance', 'query', 'accounting.trial_balance', ctx, {})
    assert tb['balanced'] is True
    assert {r['code']: r['balance'] for r in tb['rows']} == {
        '1100': '60.00', '2100': '-100.00', '4000': '-60.00', '5000': '100.00'}
    pnl = domain_call_query('domain.finance', 'query', 'accounting.pnl', ctx, {})
    assert pnl['total_income'] == '60.00' and pnl['total_expense'] == '100.00'
    assert pnl['net_income'] == '-40.00'
    bs = domain_call_query('domain.finance', 'query', 'accounting.balance_sheet', ctx, {})
    assert bs['balanced'] is True and bs['total_assets'] == '60.00'
    assert bs['total_liabilities'] == '100.00' and bs['total_equity'] == '-40.00'
print('OK warehouse sale/purchase post to the generic accounting GL')

# Restricted warehouse user cannot post to GL.
from werkzeug.security import generate_password_hash  # noqa: E402
from hms.models import User  # noqa: E402
from hms.models import Role  # noqa: E402
with app.app_context():
    user_role = Role.query.filter_by(name='User').one()
    restricted = User.query.filter_by(username='warehouse_restricted').first()
    if restricted is None:
        restricted = User(username='warehouse_restricted',
                          email='warehouse_restricted@example.test',
                          first_name='Warehouse', last_name='Viewer',
                          password_hash=generate_password_hash('viewer123'),
                          role_id=user_role.id, active=True)
        db.session.add(restricted)
        db.session.commit()
viewer = app.test_client()
assert viewer.post('/auth/login',
                   data={'username': 'warehouse_restricted',
                         'password': 'viewer123'},
                   follow_redirects=False).status_code == 302
viewer_sales = viewer.get('/q/warehouse.sales_orders')
assert viewer_sales.status_code == 200
assert 'Post to GL' not in viewer_sales.get_data(as_text=True)
viewer.post('/q/warehouse.sales_orders/action/warehouse.sales_order.post_gl',
            data={'source_id': str(so_id), 'amount': '60',
                  'entry_date': '2026-12-02', 'memo': 'SO-1',
                  'document_type': 'sales_order'}, follow_redirects=True)
with app.app_context():
    assert JournalEntries.query.count() == 2
print('OK restricted warehouse user cannot post to GL')

# The example's declared accounting services validate cleanly.
from hms.services import qf_services  # noqa: E402
assert qf_services.validate(PROJECT / 'qf' / 'services') == []

# No warehouse Python connector was needed.
from hms.services.qf_domain import resolve  # noqa: E402
assert resolve('domain.clinical', 'command', 'warehouse.item.create') is None
assert resolve('domain.finance', 'command', 'warehouse.stock.adjust') is None
assert resolve('domain.finance', 'command', 'accounting.document.post') is not None
print('OK warehouse commands are pure QF (generic accounting capability reused)')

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
print('OK E2 inventory depth flows')

print('WAREHOUSE ERP TESTS PASSED')
