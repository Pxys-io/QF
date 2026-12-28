"""Warehouse ERP inventory depth lifecycle test (issue #12 / E2).

Runs the example warehouse project on an isolated SQLite database and proves:
- receive / transfer / reserve / issue / return lifecycle with quantities,
  valuation layers and COGS accounting hooks;
- stocktake count + approval adjustment;
- negative stock, negative counts and over-allocation fail closed;
- batch/serial/expiry traceability, quarantine, low-stock and expiry alerts;
- reorder suggestions -> purchase requisition generation;
- concurrent issue via the with_lock primitive never oversells.
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
import threading
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJECT = ROOT / 'examples' / 'warehouse_erp'
TMP_DIR = Path(tempfile.mkdtemp(prefix='warehouse-erp-inventory-'))
DB = TMP_DIR / 'inventory.db'
LOCK_DIR = TMP_DIR / 'locks'
atexit.register(shutil.rmtree, TMP_DIR, ignore_errors=True)

ENV = {
    **os.environ,
    'QF_DB_DIR': str(PROJECT / 'qf' / 'db'),
    'QF_DB_MANIFEST': str(PROJECT / 'qf' / 'db' / 'manifest.yaml'),
    'QF_PAGES_DIR': str(PROJECT / 'pages'),
    'QF_PACKS': 'core_platform',
    'QF_SEED_PROFILE': 'warehouse',
    'DATABASE_URL': f'sqlite:///{DB}',
    'QF_AUTO_MIGRATE': '0',
    'QF_LOCK_DIR': str(LOCK_DIR),
    'TZ': 'UTC',
}
os.environ.update(ENV)
import subprocess  # noqa: E402
subprocess.run([sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
               cwd=ROOT, env=ENV, check=True, capture_output=True)

sys.path.insert(0, str(ROOT))
from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.services.qf_models import get_model  # noqa: E402
from hms.capabilities.registry import COMMANDS  # noqa: E402
from hms.models import User  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
assert client.post('/auth/login', data={'username': 'admin',
                                        'password': 'admin123'},
                   follow_redirects=False).status_code == 302

Items = get_model('Items')
Warehouses = get_model('Warehouses')
Locations = get_model('Locations')
StockLevels = get_model('StockLevels')
StockMovements = get_model('StockMovements')
StockBatches = get_model('StockBatches')
ValuationLayers = get_model('ValuationLayers')
StockReservations = get_model('StockReservations')
StockTransfers = get_model('StockTransfers')
Stocktakes = get_model('Stocktakes')
StocktakeLines = get_model('StocktakeLines')
StockReturns = get_model('StockReturns')
PurchaseRequisitions = get_model('PurchaseRequisitions')
AccountingPostings = get_model('AccountingPostings')
UomConversions = get_model('UomConversions')


def post_ok(path: str, data: dict) -> None:
    response = client.post(path, data=data, follow_redirects=False)
    assert response.status_code == 302, (path, response.status_code,
                                         response.get_data(as_text=True)[:300])


def post_refused(path: str, data: dict) -> None:
    response = client.post(path, data=data, follow_redirects=False)
    assert response.status_code != 500, (path, response.status_code)
    body = response.get_data(as_text=True)
    if response.status_code == 302:
        raise AssertionError(f'{path} accepted unsafe payload {data}')
    assert 'Traceback' not in body, body[:400]
    assert response.status_code in (200, 400), response.status_code


def level(item_id: int, location_id: int):
    return StockLevels.query.filter_by(item_id=item_id,
                                       location_id=location_id).first()


def assert_consistent(label: str = '') -> None:
    """Quantity, valuation and ledger invariants."""
    levels = StockLevels.query.all()
    stock_units = sum(float(row.quantity or 0) for row in levels)
    ledger_units = sum(float(row.quantity or 0) for row in StockMovements.query.all())
    layers = ValuationLayers.query.all()
    valuation_units = sum(float(row.remaining_quantity or 0) for row in layers)
    valuation_value = sum(float(row.remaining_quantity or 0) *
                          float(row.unit_cost or 0) for row in layers)
    batches = StockBatches.query.all()
    batch_units = sum(float(row.remaining_quantity or 0) for row in batches)
    for row in levels:
        assert float(row.quantity or 0) >= -1e-9, (label, row.id, row.quantity)
        assert float(row.reserved_quantity or 0) >= -1e-9, (
            label, row.id, row.reserved_quantity)
        assert float(row.reserved_quantity or 0) <= float(row.quantity or 0) + 1e-9, (
            label, row.id, row.quantity, row.reserved_quantity)
    for batch in batches:
        assert float(batch.quantity or 0) >= -1e-9, (label, batch.id)
        assert -1e-9 <= float(batch.remaining_quantity or 0) <= float(batch.quantity or 0) + 1e-9, (
            label, batch.batch_no, batch.quantity, batch.remaining_quantity)
    for layer in layers:
        assert -1e-9 <= float(layer.remaining_quantity or 0) <= float(layer.quantity or 0) + 1e-9, (
            label, layer.id, layer.quantity, layer.remaining_quantity)
        assert abs(float(layer.total_cost or 0) -
                   float(layer.remaining_quantity or 0) * float(layer.unit_cost or 0)) < 0.011, (
            label, layer.id, layer.total_cost, layer.remaining_quantity,
            layer.unit_cost)
    assert abs(stock_units - valuation_units) < 1e-6, (
        label, 'stock vs valuation units', stock_units, valuation_units)
    assert abs(stock_units - ledger_units) < 1e-6, (
        label, 'stock vs ledger units', stock_units, ledger_units)
    assert abs(stock_units - batch_units) < 1e-6, (
        label, 'stock vs batch remaining', stock_units, batch_units)
    report = run_query('warehouse.valuation_report')
    assert abs(float(report['quantity_variance'] or 0)) < 1e-6, report
    assert abs(float(report['ledger_variance'] or 0)) < 1e-6, report
    assert abs(float(report['valuation_value'] or 0) - valuation_value) < 0.011, (
        report, valuation_value)


def run_query(name: str, params: dict | None = None):
    response = client.get('/q/api/query/' + name,
                          query_string=params or {})
    assert response.status_code == 200, (name, response.status_code,
                                         response.get_data(as_text=True)[:300])
    return response.get_json()


# ---------------------------------------------------------------------------
# Seed masters through native QF actions
# ---------------------------------------------------------------------------
post_ok('/q/warehouse.warehouses/action/warehouse.create', {
    'code': 'WHI1', 'name': 'Inventory Warehouse', 'is_active': '1'})
with app.app_context():
    warehouse_id = Warehouses.query.filter_by(code='WHI1').one().id

post_ok('/q/warehouse.warehouses/action/warehouse.location.create', {
    'warehouse_id': str(warehouse_id), 'code': 'IA1', 'name': 'Aisle A Bin 1',
    'zone': 'A', 'aisle': '1', 'bin': '1', 'is_active': '1'})
post_ok('/q/warehouse.warehouses/action/warehouse.location.create', {
    'warehouse_id': str(warehouse_id), 'code': 'IA2', 'name': 'Aisle B Bin 2',
    'zone': 'B', 'aisle': '2', 'bin': '2', 'is_active': '1'})
with app.app_context():
    loc_a = Locations.query.filter_by(code='IA1').one().id
    loc_b = Locations.query.filter_by(code='IA2').one().id

post_ok('/q/warehouse.items/action/warehouse.item.create', {
    'sku': 'INV-1', 'name': 'Inventory Widget', 'uom': 'unit',
    'unit_cost': '10', 'sale_price': '20', 'reorder_level': '5',
    'reorder_quantity': '12', 'costing_method': 'fifo', 'is_active': '1'})
post_ok('/q/warehouse.items/action/warehouse.item.create', {
    'sku': 'SER-1', 'name': 'Serialised Pump', 'uom': 'unit',
    'unit_cost': '15', 'sale_price': '30', 'reorder_level': '0',
    'costing_method': 'fifo', 'track_batch': '1', 'track_serial': '1',
    'track_expiry': '1', 'is_active': '1'})
post_ok('/q/warehouse.items/action/warehouse.item.create', {
    'sku': 'WAV-1', 'name': 'Weighted Valve', 'uom': 'unit',
    'unit_cost': '10', 'sale_price': '25', 'reorder_level': '0',
    'costing_method': 'weighted_average', 'is_active': '1'})
post_ok('/q/warehouse.items/action/warehouse.item.create', {
    'sku': 'LOW-1', 'name': 'Low Stock Bolt', 'uom': 'unit',
    'unit_cost': '4', 'sale_price': '8', 'reorder_level': '5',
    'reorder_quantity': '12', 'costing_method': 'fifo', 'is_active': '1'})
post_ok('/q/warehouse.items/action/warehouse.item.create', {
    'sku': 'RES-1', 'name': 'Reservation Widget', 'uom': 'unit',
    'unit_cost': '10', 'sale_price': '20', 'reorder_level': '0',
    'costing_method': 'fifo', 'is_active': '1'})
post_ok('/q/warehouse.items/action/warehouse.item.create', {
    'sku': 'EXP-1', 'name': 'Expiry Widget', 'uom': 'unit',
    'unit_cost': '5', 'sale_price': '10', 'reorder_level': '0',
    'costing_method': 'fifo', 'is_active': '1'})
with app.app_context():
    item_id = Items.query.filter_by(sku='INV-1').one().id
    serial_item_id = Items.query.filter_by(sku='SER-1').one().id
    weighted_item_id = Items.query.filter_by(sku='WAV-1').one().id
    low_item_id = Items.query.filter_by(sku='LOW-1').one().id
    res_item_id = Items.query.filter_by(sku='RES-1').one().id
    exp_item_id = Items.query.filter_by(sku='EXP-1').one().id
print('OK masters seeded through native QF actions')

future = (date.today() + timedelta(days=365)).isoformat()
soon = (date.today() + timedelta(days=20)).isoformat()
past = (date.today() - timedelta(days=1)).isoformat()

# ---------------------------------------------------------------------------
# Receive two FIFO layers, refusal of negative receive
# ---------------------------------------------------------------------------
post_ok('/q/warehouse.stock/action/warehouse.stock.receive', {
    'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '10',
    'unit_cost': '10', 'batch_no': 'B1', 'expiry_date': future,
    'reference': 'RCV-1'})
post_ok('/q/warehouse.stock/action/warehouse.stock.receive', {
    'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '5',
    'unit_cost': '20', 'batch_no': 'B2', 'expiry_date': soon,
    'reference': 'RCV-2'})
with app.app_context():
    assert level(item_id, loc_a).quantity == 15
    assert StockBatches.query.filter_by(item_id=item_id).count() == 2
    assert ValuationLayers.query.filter_by(item_id=item_id).count() == 2
    assert AccountingPostings.query.filter_by(entry_type='inventory_receipt').count() == 2
    post_refused('/q/warehouse.stock/action/warehouse.stock.receive', {
        'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '-5',
        'unit_cost': '10', 'batch_no': 'NEG'})
    post_refused('/q/warehouse.stock/action/warehouse.stock.receive', {
        'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': 'abc',
        'unit_cost': '10', 'batch_no': 'BAD'})
    post_refused('/q/warehouse.stock/action/warehouse.stock.receive', {
        'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '1',
        'unit_cost': '10', 'expiry_date': 'not-a-date'})
    assert level(item_id, loc_a).quantity == 15
    assert StockBatches.query.filter_by(batch_no='NEG').count() == 0
    assert StockBatches.query.filter_by(batch_no='BAD').count() == 0
    assert StockBatches.query.filter_by(item_id=item_id).count() == 2
    assert_consistent('receive')
print('OK receive creates batches, ledger, valuation layers and receipt postings')

# ---------------------------------------------------------------------------
# Reserve, over-reserve/negative refusal, issue with FIFO COGS, release
# ---------------------------------------------------------------------------
post_ok('/q/warehouse.stock/action/warehouse.stock.reserve', {
    'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '4',
    'reference': 'SO-1'})
with app.app_context():
    assert level(item_id, loc_a).reserved_quantity == 4
    reservation_id = StockReservations.query.filter_by(reference='SO-1').one().id
    post_refused('/q/warehouse.stock/action/warehouse.stock.reserve', {
        'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '-3'})
    post_refused('/q/warehouse.stock/action/warehouse.stock.reserve', {
        'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '100'})
    assert level(item_id, loc_a).reserved_quantity == 4
    assert_consistent('reserve')
print('OK reservation invariants and negative/over-reserve refusal')

post_ok('/q/warehouse.stock/action/warehouse.stock.issue', {
    'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '6',
    'reservation_id': str(reservation_id), 'reference': 'SHIP-1'})
with app.app_context():
    row = level(item_id, loc_a)
    assert row.quantity == 9 and row.reserved_quantity == 0, (row.quantity, row.reserved_quantity)
    assert db.session.get(StockReservations, reservation_id).status == 'fulfilled'
    cogs = AccountingPostings.query.filter_by(entry_type='cogs_issue').one()
    assert abs(cogs.amount - 60) < 0.01, cogs.amount  # 6 units @ first FIFO layer $10
    b1 = StockBatches.query.filter_by(batch_no='B1').one()
    b2 = StockBatches.query.filter_by(batch_no='B2').one()
    assert b1.remaining_quantity == 4 and b2.remaining_quantity == 5, (
        b1.remaining_quantity, b2.remaining_quantity)
    layers = ValuationLayers.query.filter_by(item_id=item_id).order_by(
        ValuationLayers.id).all()
    assert [layer.remaining_quantity for layer in layers] == [4, 5], layers
    post_refused('/q/warehouse.stock/action/warehouse.stock.issue', {
        'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '-4'})
    post_refused('/q/warehouse.stock/action/warehouse.stock.issue', {
        'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '1000',
        'reference': 'OVER-ISSUE'})
    assert level(item_id, loc_a).quantity == 9
    assert_consistent('issue')
print('OK issue consumes FIFO batches/layers, posts COGS and refuses negative stock')

post_ok('/q/warehouse.stock/action/warehouse.stock.reserve', {
    'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '2',
    'reference': 'SO-2'})
with app.app_context():
    reservation_id = StockReservations.query.filter_by(reference='SO-2').one().id
post_ok('/q/warehouse.stock/action/warehouse.stock.release', {
    'reservation_id': str(reservation_id)})
with app.app_context():
    assert level(item_id, loc_a).reserved_quantity == 0
    assert_consistent('release')
print('OK reservation release restores available stock')

# Full and partial reservation fulfilment
post_ok('/q/warehouse.stock/action/warehouse.stock.receive', {
    'item_id': str(res_item_id), 'location_id': str(loc_a), 'quantity': '10',
    'unit_cost': '10', 'batch_no': 'RES-B1', 'reference': 'RES-R1'})
post_ok('/q/warehouse.stock/action/warehouse.stock.reserve', {
    'item_id': str(res_item_id), 'location_id': str(loc_a), 'quantity': '10',
    'reference': 'RES-FULL'})
with app.app_context():
    res_full = StockReservations.query.filter_by(reference='RES-FULL').one()
    res_full_id = res_full.id
post_ok('/q/warehouse.stock/action/warehouse.stock.issue', {
    'item_id': str(res_item_id), 'location_id': str(loc_a), 'quantity': '10',
    'reservation_id': str(res_full_id), 'reference': 'RES-SHIP'})
with app.app_context():
    res_level = level(res_item_id, loc_a)
    assert res_level.quantity == 0 and res_level.reserved_quantity == 0
    res_full = db.session.get(StockReservations, res_full_id)
    assert res_full.status == 'fulfilled' and res_full.quantity == 0
    res_posting = AccountingPostings.query.filter_by(reference='RES-SHIP').one()
    assert abs(res_posting.amount - 100) < 0.01, res_posting.amount
    assert_consistent('full reservation fulfilment')
post_ok('/q/warehouse.stock/action/warehouse.stock.receive', {
    'item_id': str(res_item_id), 'location_id': str(loc_a), 'quantity': '5',
    'unit_cost': '10', 'batch_no': 'RES-B2', 'reference': 'RES-R2'})
post_ok('/q/warehouse.stock/action/warehouse.stock.reserve', {
    'item_id': str(res_item_id), 'location_id': str(loc_a), 'quantity': '4',
    'reference': 'RES-PART'})
with app.app_context():
    res_part = StockReservations.query.filter_by(reference='RES-PART').one()
    res_part_id = res_part.id
post_ok('/q/warehouse.stock/action/warehouse.stock.issue', {
    'item_id': str(res_item_id), 'location_id': str(loc_a), 'quantity': '2',
    'reservation_id': str(res_part_id), 'reference': 'RES-PART-SHIP'})
with app.app_context():
    res_level = level(res_item_id, loc_a)
    assert res_level.quantity == 3 and abs(res_level.reserved_quantity - 2) < 1e-9
    res_part = db.session.get(StockReservations, res_part_id)
    assert res_part.status == 'active' and res_part.quantity == 2
post_ok('/q/warehouse.stock/action/warehouse.stock.release', {
    'reservation_id': str(res_part_id)})
with app.app_context():
    res_level = level(res_item_id, loc_a)
    assert res_level.quantity == 3 and res_level.reserved_quantity == 0
    assert db.session.get(StockReservations, res_part_id).status == 'released'
    assert_consistent('partial reservation fulfilment')
print('OK full and partial reservation fulfilment releases and decrements reservations')

# ---------------------------------------------------------------------------
# Transfer with in-transit state, balanced movements and conserved valuation
# ---------------------------------------------------------------------------
post_refused('/q/warehouse.transfers/action/warehouse.transfer.create', {
    'item_id': str(item_id), 'from_location_id': str(loc_a),
    'to_location_id': str(loc_b), 'quantity': '-3', 'reference': 'TR-NEG'})
post_refused('/q/warehouse.transfers/action/warehouse.transfer.create', {
    'item_id': str(item_id), 'from_location_id': str(loc_a),
    'to_location_id': str(loc_b), 'quantity': '999', 'reference': 'TR-OVER'})
with app.app_context():
    assert level(item_id, loc_a).quantity == 9
    assert StockTransfers.query.count() == 0
post_ok('/q/warehouse.transfers/action/warehouse.transfer.create', {
    'item_id': str(item_id), 'from_location_id': str(loc_a),
    'to_location_id': str(loc_b), 'quantity': '3', 'reference': 'TR-1'})
with app.app_context():
    transfer = StockTransfers.query.filter_by(reference='TR-1').one()
    transfer_id = transfer.id
    assert transfer.status == 'in_transit'
    assert transfer.dispatched_quantity == 3 and transfer.received_quantity == 0
    assert level(item_id, loc_a).quantity == 6
    assert level(item_id, loc_b) is None
    assert_consistent('transfer in transit')
post_ok('/q/warehouse.transfers/action/warehouse.transfer.receive', {
    'transfer_id': str(transfer_id)})
with app.app_context():
    transfer = db.session.get(StockTransfers, transfer_id)
    assert transfer.status == 'received' and transfer.received_quantity == 3
    assert level(item_id, loc_a).quantity == 6
    assert level(item_id, loc_b).quantity == 3
    post_refused('/q/warehouse.transfers/action/warehouse.transfer.receive', {
        'transfer_id': str(transfer_id)})
    assert_consistent('transfer received')
print('OK transfer in-transit/dispatch/receive conserves quantity and valuation')

# ---------------------------------------------------------------------------
# Returns and RMA flows
# ---------------------------------------------------------------------------
with app.app_context():
    before_return = level(item_id, loc_a).quantity
    post_refused('/q/warehouse.returns/action/warehouse.return.create', {
        'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '-5',
        'return_type': 'customer'})
    post_refused('/q/warehouse.returns/action/warehouse.return.create', {
        'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '1',
        'return_type': 'customer', 'unit_cost': '-5'})
    assert level(item_id, loc_a).quantity == before_return

post_ok('/q/warehouse.returns/action/warehouse.return.create', {
    'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '2',
    'return_type': 'customer', 'batch_no': 'RET-1', 'expiry_date': future,
    'reference': 'SO-1', 'reason': 'customer return'})
with app.app_context():
    assert level(item_id, loc_a).quantity == 8
    assert StockReturns.query.filter_by(return_type='customer').count() == 1
    assert AccountingPostings.query.filter_by(entry_type='customer_return').count() == 1
    assert_consistent('customer return')

with app.app_context():
    post_refused('/q/warehouse.returns/action/warehouse.return.create', {
        'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '999',
        'return_type': 'supplier', 'reference': 'PO-OVER'})
    assert level(item_id, loc_a).quantity == 8
post_ok('/q/warehouse.returns/action/warehouse.return.create', {
    'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '1',
    'return_type': 'supplier', 'reference': 'PO-1', 'reason': 'wrong item'})
with app.app_context():
    assert level(item_id, loc_a).quantity == 7
    assert AccountingPostings.query.filter_by(entry_type='return_to_supplier').count() == 1
    assert_consistent('supplier return')
print('OK customer/supplier returns post stock, valuation and accounting hooks')

post_ok('/q/warehouse.returns/action/warehouse.return.create', {
    'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '1',
    'return_type': 'customer', 'batch_no': 'RET-2', 'expiry_date': future,
    'reference': 'SO-2', 'defer': '1'})
with app.app_context():
    pending = StockReturns.query.filter_by(status='requested').one()
    pending_id = pending.id
    assert level(item_id, loc_a).quantity == 7
post_ok('/q/warehouse.returns/action/warehouse.return.receive', {
    'return_id': str(pending_id)})
with app.app_context():
    assert level(item_id, loc_a).quantity == 8
    assert db.session.get(StockReturns, pending_id).status == 'received'
post_ok('/q/warehouse.returns/action/warehouse.return.receive', {
    'return_id': str(pending_id)})
with app.app_context():
    assert level(item_id, loc_a).quantity == 8
    assert_consistent('deferred return')
print('OK requested RMA receipt is idempotent and receives once')

post_ok('/q/warehouse.returns/action/warehouse.return.create', {
    'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '1',
    'return_type': 'supplier', 'defer': '1', 'reference': 'PO-DEF',
    'reason': 'deferred supplier RMA'})
with app.app_context():
    sup_rma = StockReturns.query.filter_by(reference='PO-DEF').one()
    sup_rma_id = sup_rma.id
    assert level(item_id, loc_a).quantity == 8
post_ok('/q/warehouse.returns/action/warehouse.return.receive', {
    'return_id': str(sup_rma_id)})
with app.app_context():
    assert level(item_id, loc_a).quantity == 7
    sup_rma = db.session.get(StockReturns, sup_rma_id)
    assert sup_rma.status == 'received'
    assert AccountingPostings.query.filter_by(
        entry_type='return_to_supplier',
        reference=sup_rma.return_number).count() == 1
    assert_consistent('deferred supplier return')
post_ok('/q/warehouse.returns/action/warehouse.return.receive', {
    'return_id': str(sup_rma_id)})
with app.app_context():
    assert level(item_id, loc_a).quantity == 7
    assert_consistent('deferred supplier return idempotent')
print('OK deferred supplier RMA consumes stock, batches and valuation layers')

# ---------------------------------------------------------------------------
# Tracked item: batch/serial/expiry validation, quarantine and expiry
# ---------------------------------------------------------------------------
with app.app_context():
    post_refused('/q/warehouse.stock/action/warehouse.stock.receive', {
        'item_id': str(serial_item_id), 'location_id': str(loc_a),
        'quantity': '5', 'unit_cost': '15'})
    post_refused('/q/warehouse.stock/action/warehouse.stock.receive', {
        'item_id': str(serial_item_id), 'location_id': str(loc_a),
        'quantity': '5', 'unit_cost': '15', 'batch_no': 'SER1',
        'serial_no': 'SN1', 'expiry_date': past})
    assert level(serial_item_id, loc_a) is None

post_ok('/q/warehouse.stock/action/warehouse.stock.receive', {
    'item_id': str(serial_item_id), 'location_id': str(loc_a),
    'quantity': '5', 'unit_cost': '15', 'batch_no': 'SER1',
    'lot_no': 'LOT1', 'serial_no': 'SN1', 'expiry_date': soon,
    'reference': 'RCV-SER'})
with app.app_context():
    batch = StockBatches.query.filter_by(serial_no='SN1').one()
    batch_id = batch.id
post_refused('/q/warehouse.stock/action/warehouse.stock.quarantine', {
    'batch_id': str(batch_id), 'status': 'bogus'})
post_ok('/q/warehouse.stock/action/warehouse.stock.quarantine', {
    'batch_id': str(batch_id), 'status': 'quarantined'})
with app.app_context():
    assert db.session.get(StockBatches, batch_id).status == 'quarantined'
    post_refused('/q/warehouse.stock/action/warehouse.stock.issue', {
        'item_id': str(serial_item_id), 'location_id': str(loc_a),
        'quantity': '1'})
    assert level(serial_item_id, loc_a).quantity == 5
post_ok('/q/warehouse.stock/action/warehouse.stock.quarantine', {
    'batch_id': str(batch_id), 'status': 'available'})
post_ok('/q/warehouse.stock/action/warehouse.stock.issue', {
    'item_id': str(serial_item_id), 'location_id': str(loc_a),
    'quantity': '1', 'reference': 'SHIP-SER'})
with app.app_context():
    assert_level = level(serial_item_id, loc_a).quantity
    assert assert_level == 4
    assert db.session.get(StockBatches, batch_id).remaining_quantity == 4
    assert_consistent('tracked item')
print('OK tracked batch/serial/expiry validation, quarantine and issue work')

post_ok('/q/warehouse.stock/action/warehouse.stock.quarantine', {
    'batch_id': str(batch_id), 'status': 'expired'})
with app.app_context():
    assert db.session.get(StockBatches, batch_id).status == 'expired'
    post_refused('/q/warehouse.stock/action/warehouse.stock.issue', {
        'item_id': str(serial_item_id), 'location_id': str(loc_a),
        'quantity': '1'})
    assert level(serial_item_id, loc_a).quantity == 4
post_refused('/q/warehouse.stock/action/warehouse.stock.quarantine', {
    'batch_id': str(batch_id), 'status': 'available'})
with app.app_context():
    assert db.session.get(StockBatches, batch_id).status == 'expired'
post_ok('/q/warehouse.stock/action/warehouse.stock.quarantine', {
    'batch_id': str(batch_id), 'status': 'quarantined'})
post_ok('/q/warehouse.stock/action/warehouse.stock.quarantine', {
    'batch_id': str(batch_id), 'status': 'available'})
print('OK expired batches are blocked from issue and follow quarantine transitions')

post_ok('/q/warehouse.returns/action/warehouse.return.create', {
    'item_id': str(serial_item_id), 'location_id': str(loc_a), 'quantity': '1',
    'return_type': 'customer', 'defer': '1', 'reference': 'RMA-NOTRACK'})
with app.app_context():
    rma_missing = StockReturns.query.filter_by(reference='RMA-NOTRACK').one()
    rma_missing_id = rma_missing.id
post_refused('/q/warehouse.returns/action/warehouse.return.receive', {
    'return_id': str(rma_missing_id)})
with app.app_context():
    assert level(serial_item_id, loc_a).quantity == 4
    assert db.session.get(StockReturns, rma_missing_id).status == 'requested'
print('OK deferred tracked RMA requires batch/serial/expiry before receipt')

post_ok('/q/warehouse.returns/action/warehouse.return.create', {
    'item_id': str(serial_item_id), 'location_id': str(loc_a), 'quantity': '1',
    'return_type': 'customer', 'defer': '1', 'batch_no': 'RMA-SER',
    'serial_no': 'SN2', 'expiry_date': future, 'unit_cost': '15',
    'reference': 'RMA-VALID'})
with app.app_context():
    rma_valid = StockReturns.query.filter_by(reference='RMA-VALID').one()
    rma_valid_id = rma_valid.id
post_ok('/q/warehouse.returns/action/warehouse.return.receive', {
    'return_id': str(rma_valid_id)})
with app.app_context():
    assert level(serial_item_id, loc_a).quantity == 5
    assert db.session.get(StockReturns, rma_valid_id).status == 'received'
    assert StockBatches.query.filter_by(batch_no='RMA-SER').count() == 1
    assert_consistent('deferred tracked return')
print('OK deferred tracked RMA receipt validates traceability and receives once')

# Elapsed expiry date blocks issue; stocktake cannot write below quarantined stock.
post_ok('/q/warehouse.stock/action/warehouse.stock.receive', {
    'item_id': str(exp_item_id), 'location_id': str(loc_a), 'quantity': '4',
    'unit_cost': '5', 'batch_no': 'EXP-B1', 'expiry_date': future,
    'reference': 'EXP-R1'})
with app.app_context():
    exp_batch = StockBatches.query.filter_by(batch_no='EXP-B1').one()
    exp_batch_id = exp_batch.id
    exp_batch.expiry_date = date.today() - timedelta(days=1)
    db.session.commit()
post_refused('/q/warehouse.stock/action/warehouse.stock.issue', {
    'item_id': str(exp_item_id), 'location_id': str(loc_a),
    'quantity': '1'})
with app.app_context():
    assert level(exp_item_id, loc_a).quantity == 4
    assert_consistent('expired by date blocked')
print('OK elapsed expiry date blocks issue and availability')

post_ok('/q/warehouse.stock/action/warehouse.stock.quarantine', {
    'batch_id': str(exp_batch_id), 'status': 'quarantined'})
post_ok('/q/warehouse.stocktakes/action/warehouse.stocktake.create', {
    'location_id': str(loc_a), 'item_id': str(exp_item_id),
    'notes': 'quarantine guard'})
with app.app_context():
    q_st = Stocktakes.query.filter_by(status='counting').order_by(
        Stocktakes.id.desc()).first()
    q_st_id = q_st.id
post_ok('/q/warehouse.stocktakes/action/warehouse.stocktake.count', {
    'stocktake_id': str(q_st_id), 'item_id': str(exp_item_id),
    'counted_quantity': '1'})
with app.app_context():
    post_refused('/q/warehouse.stocktakes/action/warehouse.stocktake.approve', {
        'stocktake_id': str(q_st_id)})
    assert db.session.get(Stocktakes, q_st_id).status == 'pending_approval'
    assert level(exp_item_id, loc_a).quantity == 4
    assert_consistent('stocktake below quarantine refused')
post_ok('/q/warehouse.stocktakes/action/warehouse.stocktake.count', {
    'stocktake_id': str(q_st_id), 'item_id': str(exp_item_id),
    'counted_quantity': '4'})
post_ok('/q/warehouse.stocktakes/action/warehouse.stocktake.approve', {
    'stocktake_id': str(q_st_id)})
with app.app_context():
    assert db.session.get(Stocktakes, q_st_id).status == 'approved'
    assert level(exp_item_id, loc_a).quantity == 4
    assert_consistent('quarantine stocktake recovery')
print('OK stocktake cannot reduce stock below quarantined/expired quantity')

post_ok('/q/warehouse.stock/action/warehouse.stock.receive', {
    'item_id': str(exp_item_id), 'location_id': str(loc_a), 'quantity': '2',
    'unit_cost': '8', 'batch_no': 'EXP-B2', 'expiry_date': future,
    'reference': 'EXP-R2'})
post_ok('/q/warehouse.stock/action/warehouse.stock.issue', {
    'item_id': str(exp_item_id), 'location_id': str(loc_a), 'quantity': '1',
    'reference': 'EXP-ISS'})
with app.app_context():
    assert level(exp_item_id, loc_a).quantity == 5
    assert StockBatches.query.filter_by(batch_no='EXP-B1').one().remaining_quantity == 4
    assert StockBatches.query.filter_by(batch_no='EXP-B2').one().remaining_quantity == 1
    exp_posting = AccountingPostings.query.filter_by(reference='EXP-ISS').one()
    assert abs(exp_posting.amount - 8) < 0.01, exp_posting.amount
    assert_consistent('blocked batch skipped in FIFO costing')
print('OK blocked batches are skipped by both FIFO batches and valuation layers')

# ---------------------------------------------------------------------------
# Weighted average costing
# ---------------------------------------------------------------------------
post_ok('/q/warehouse.stock/action/warehouse.stock.receive', {
    'item_id': str(weighted_item_id), 'location_id': str(loc_a),
    'quantity': '10', 'unit_cost': '10', 'batch_no': 'WA1',
    'reference': 'WA-R1'})
post_ok('/q/warehouse.stock/action/warehouse.stock.receive', {
    'item_id': str(weighted_item_id), 'location_id': str(loc_a),
    'quantity': '10', 'unit_cost': '20', 'batch_no': 'WA2',
    'reference': 'WA-R2'})
with app.app_context():
    item = db.session.get(Items, weighted_item_id)
    assert abs(float(item.average_cost or 0) - 15) < 0.01, item.average_cost
    pool = ValuationLayers.query.filter_by(item_id=weighted_item_id).all()
    assert len(pool) == 1 and pool[0].method == 'weighted_average'
    assert abs(float(pool[0].unit_cost) - 15) < 0.01
    assert abs(float(pool[0].remaining_quantity) - 20) < 0.01
    assert_consistent('weighted receive')
post_ok('/q/warehouse.stock/action/warehouse.stock.issue', {
    'item_id': str(weighted_item_id), 'location_id': str(loc_a),
    'quantity': '5', 'reference': 'WA-ISS'})
with app.app_context():
    posting = AccountingPostings.query.filter_by(reference='WA-ISS').one()
    assert abs(posting.amount - 75) < 0.01, posting.amount
    assert level(weighted_item_id, loc_a).quantity == 15
    pool = ValuationLayers.query.filter_by(item_id=weighted_item_id).one()
    assert abs(float(pool.remaining_quantity) - 15) < 0.01
    assert abs(float(pool.total_cost) - 225) < 0.01
    assert_consistent('weighted issue')
print('OK weighted-average costing revalues the pool and posts COGS')

post_ok('/q/warehouse.returns/action/warehouse.return.create', {
    'item_id': str(weighted_item_id), 'location_id': str(loc_a),
    'quantity': '1', 'return_type': 'customer', 'batch_no': 'WA-RET',
    'expiry_date': future, 'unit_cost': '15', 'reason': 'warranty'})
with app.app_context():
    pool = ValuationLayers.query.filter_by(item_id=weighted_item_id).one()
    assert abs(float(pool.remaining_quantity) - 16) < 0.01, pool.remaining_quantity
    assert abs(float(pool.total_cost) - 240) < 0.01, pool.total_cost
    assert_consistent('weighted return')
print('OK weighted-average return keeps the pool valuation consistent')

post_ok('/q/warehouse.stocktakes/action/warehouse.stocktake.create', {
    'location_id': str(loc_a), 'item_id': str(weighted_item_id),
    'notes': 'weighted cycle count'})
with app.app_context():
    wa_st = Stocktakes.query.filter_by(status='counting').order_by(
        Stocktakes.id.desc()).first()
    wa_st_id = wa_st.id
    wa_expected = float(wa_st.expected_total)
post_ok('/q/warehouse.stocktakes/action/warehouse.stocktake.count', {
    'stocktake_id': str(wa_st_id), 'item_id': str(weighted_item_id),
    'counted_quantity': str(wa_expected + 1)})
post_ok('/q/warehouse.stocktakes/action/warehouse.stocktake.approve', {
    'stocktake_id': str(wa_st_id)})
with app.app_context():
    pool = ValuationLayers.query.filter_by(item_id=weighted_item_id).one()
    assert abs(float(pool.remaining_quantity) - 17) < 0.01, pool.remaining_quantity
    assert abs(float(pool.total_cost) - 255) < 0.01, pool.total_cost
    assert_consistent('weighted stocktake')
print('OK weighted-average stocktake approval keeps the pool valuation consistent')

post_ok('/q/warehouse.returns/action/warehouse.return.create', {
    'item_id': str(weighted_item_id), 'location_id': str(loc_a),
    'quantity': '1', 'return_type': 'customer', 'batch_no': 'WA-DEF',
    'expiry_date': future, 'unit_cost': '15', 'defer': '1',
    'reference': 'RMA-WA'})
with app.app_context():
    wa_rma = StockReturns.query.filter_by(reference='RMA-WA').one()
    wa_rma_id = wa_rma.id
post_ok('/q/warehouse.returns/action/warehouse.return.receive', {
    'return_id': str(wa_rma_id)})
with app.app_context():
    pools = ValuationLayers.query.filter_by(
        item_id=weighted_item_id, method='weighted_average').all()
    assert len(pools) == 1, pools
    pool = pools[0]
    assert abs(float(pool.remaining_quantity) - 18) < 0.01, pool.remaining_quantity
    assert abs(float(pool.total_cost) - 270) < 0.01, pool.total_cost
    assert ValuationLayers.query.filter_by(
        item_id=weighted_item_id, method='fifo').count() == 0
    assert_consistent('deferred weighted return')
print('OK deferred weighted-average return updates the single cost pool')

post_ok('/q/warehouse.stock/action/warehouse.stock.receive', {
    'item_id': str(weighted_item_id), 'location_id': str(loc_b),
    'quantity': '5', 'unit_cost': '20', 'batch_no': 'WA-LB1',
    'reference': 'WA-LB1'})
post_ok('/q/warehouse.stock/action/warehouse.stock.receive', {
    'item_id': str(weighted_item_id), 'location_id': str(loc_a),
    'quantity': '5', 'unit_cost': '30', 'batch_no': 'WA-LA2',
    'reference': 'WA-LA2'})
with app.app_context():
    pools = ValuationLayers.query.filter_by(
        item_id=weighted_item_id, method='weighted_average').order_by(
        ValuationLayers.location_id).all()
    assert len(pools) == 2, pools
    pool_a = next(row for row in pools if row.location_id == loc_a)
    pool_b = next(row for row in pools if row.location_id == loc_b)
    expected_avg = (18 * 15 + 5 * 30) / 23
    assert abs(float(pool_b.remaining_quantity) - 5) < 0.01
    assert abs(float(pool_b.unit_cost) - 20) < 0.01
    assert abs(float(pool_b.total_cost) - 100) < 0.01
    assert abs(float(pool_a.remaining_quantity) - 23) < 0.01
    assert abs(float(pool_a.unit_cost) - expected_avg) < 0.01
    assert abs(float(pool_a.total_cost) - 23 * expected_avg) < 0.02
    assert_consistent('multi-location weighted average')
print('OK weighted-average pools revalue per location, not from a global average')

# ---------------------------------------------------------------------------
# Stocktake count, negative refusal, approval and adjustment
# ---------------------------------------------------------------------------
with app.app_context():
    expected = level(item_id, loc_a).quantity
post_ok('/q/warehouse.stocktakes/action/warehouse.stocktake.create', {
    'location_id': str(loc_a), 'item_id': str(item_id), 'notes': 'cycle count'})
with app.app_context():
    stocktake = Stocktakes.query.filter_by(status='counting').order_by(
        Stocktakes.id.desc()).first()
    stocktake_id = stocktake.id
    assert stocktake.expected_total == expected
    post_refused('/q/warehouse.stocktakes/action/warehouse.stocktake.count', {
        'stocktake_id': str(stocktake_id), 'item_id': str(item_id),
        'counted_quantity': '-4'})
    post_refused('/q/warehouse.stocktakes/action/warehouse.stocktake.approve', {
        'stocktake_id': str(stocktake_id)})
    assert db.session.get(Stocktakes, stocktake_id).status == 'counting'
    assert level(item_id, loc_a).quantity == expected
post_ok('/q/warehouse.stocktakes/action/warehouse.stocktake.count', {
    'stocktake_id': str(stocktake_id), 'item_id': str(item_id),
    'counted_quantity': str(expected + 1)})
with app.app_context():
    stocktake = db.session.get(Stocktakes, stocktake_id)
    assert stocktake.status == 'pending_approval'
    assert stocktake.variance_total == 1
post_ok('/q/warehouse.stocktakes/action/warehouse.stocktake.approve', {
    'stocktake_id': str(stocktake_id)})
with app.app_context():
    stocktake = db.session.get(Stocktakes, stocktake_id)
    assert stocktake.status == 'approved' and stocktake.approved_at is not None
    assert level(item_id, loc_a).quantity == expected + 1
    movement = StockMovements.query.filter_by(
        movement_type='stocktake', reference=stocktake.count_number).one()
    assert movement.quantity == 1
    assert AccountingPostings.query.filter_by(
        entry_type='stocktake_adjustment',
        reference=stocktake.count_number).count() == 1
    post_refused('/q/warehouse.stocktakes/action/warehouse.stocktake.approve', {
        'stocktake_id': str(stocktake_id)})
    assert_consistent('stocktake')
print('OK stocktake negative count refused and approved variance applied')

post_ok('/q/warehouse.stock/action/warehouse.stock.reserve', {
    'item_id': str(item_id), 'location_id': str(loc_a), 'quantity': '5',
    'reference': 'SO-RES-LOCK'})
with app.app_context():
    guard_qty = level(item_id, loc_a).quantity
    assert level(item_id, loc_a).reserved_quantity == 5
post_ok('/q/warehouse.stocktakes/action/warehouse.stocktake.create', {
    'location_id': str(loc_a), 'item_id': str(item_id), 'notes': 'reserved guard'})
with app.app_context():
    guard_st = Stocktakes.query.filter_by(status='counting').order_by(
        Stocktakes.id.desc()).first()
    guard_st_id = guard_st.id
post_ok('/q/warehouse.stocktakes/action/warehouse.stocktake.count', {
    'stocktake_id': str(guard_st_id), 'item_id': str(item_id),
    'counted_quantity': '2'})
with app.app_context():
    post_refused('/q/warehouse.stocktakes/action/warehouse.stocktake.approve', {
        'stocktake_id': str(guard_st_id)})
    assert db.session.get(Stocktakes, guard_st_id).status == 'pending_approval'
    assert level(item_id, loc_a).quantity == guard_qty
    assert level(item_id, loc_a).reserved_quantity == 5
    assert_consistent('stocktake below reservations refused')
post_ok('/q/warehouse.stocktakes/action/warehouse.stocktake.count', {
    'stocktake_id': str(guard_st_id), 'item_id': str(item_id),
    'counted_quantity': str(guard_qty)})
post_ok('/q/warehouse.stocktakes/action/warehouse.stocktake.approve', {
    'stocktake_id': str(guard_st_id)})
with app.app_context():
    guard_res = StockReservations.query.filter_by(reference='SO-RES-LOCK').one()
    guard_res_id = guard_res.id
post_ok('/q/warehouse.stock/action/warehouse.stock.release', {
    'reservation_id': str(guard_res_id)})
with app.app_context():
    assert level(item_id, loc_a).quantity == guard_qty
    assert level(item_id, loc_a).reserved_quantity == 0
    assert db.session.get(Stocktakes, guard_st_id).status == 'approved'
    assert_consistent('stocktake reserved guard recovery')
print('OK stocktake cannot reduce stock below active reservations')

post_ok('/q/warehouse.stocktakes/action/warehouse.stocktake.create', {
    'location_id': str(loc_a), 'item_id': str(res_item_id), 'notes': 'loss count'})
with app.app_context():
    loss_st = Stocktakes.query.filter_by(status='counting').order_by(
        Stocktakes.id.desc()).first()
    loss_st_id = loss_st.id
post_ok('/q/warehouse.stocktakes/action/warehouse.stocktake.count', {
    'stocktake_id': str(loss_st_id), 'item_id': str(res_item_id),
    'counted_quantity': '2'})
post_ok('/q/warehouse.stocktakes/action/warehouse.stocktake.approve', {
    'stocktake_id': str(loss_st_id)})
with app.app_context():
    assert level(res_item_id, loc_a).quantity == 2
    loss_movement = StockMovements.query.filter_by(
        movement_type='stocktake',
        reference=db.session.get(Stocktakes, loss_st_id).count_number).one()
    assert loss_movement.quantity == -1
    loss_posting = AccountingPostings.query.filter_by(
        entry_type='stocktake_adjustment',
        reference=db.session.get(Stocktakes, loss_st_id).count_number).one()
    assert abs(loss_posting.amount - 10) < 0.01, loss_posting.amount
    assert_consistent('stocktake loss approved')
print('OK approved stocktake loss consumes batches, layers and posts the adjustment')

# ---------------------------------------------------------------------------
# Low stock, expiring batches, reorder requisition generation, UOM
# ---------------------------------------------------------------------------
post_ok('/q/warehouse.stock/action/warehouse.stock.receive', {
    'item_id': str(low_item_id), 'location_id': str(loc_a), 'quantity': '2',
    'unit_cost': '4', 'batch_no': 'LOW-B1', 'expiry_date': soon,
    'reference': 'RCV-LOW'})
low_rows = run_query('warehouse.low_stock')
assert any(row['sku'] == 'LOW-1' for row in low_rows), low_rows
low_row = [row for row in low_rows if row['sku'] == 'LOW-1'][0]
assert abs(float(low_row['available']) - 2) < 0.01
assert abs(float(low_row['suggested_qty']) - 12) < 0.01
expiring = run_query('warehouse.expiring_batches')
assert any(row['batch_no'] == 'LOW-B1' for row in expiring), expiring
assert any(row['batch_no'] == 'SER1' for row in expiring), expiring
assert not any(row['batch_no'] == 'B1' for row in expiring), expiring
print('OK low-stock and expiring-batch alerts report the right batches')

post_refused('/q/warehouse.inventory/action/warehouse.reorder.generate', {
    'warehouse_id': str(warehouse_id), 'item_id': 'abc'})
post_refused('/q/warehouse.inventory/action/warehouse.reorder.generate', {
    'warehouse_id': str(warehouse_id), 'supplier_id': '99999'})
with app.app_context():
    assert PurchaseRequisitions.query.count() == 0
post_ok('/q/warehouse.inventory/action/warehouse.reorder.generate', {
    'warehouse_id': str(warehouse_id), 'item_id': str(low_item_id),
    'notes': 'auto reorder'})
with app.app_context():
    pr = PurchaseRequisitions.query.filter_by(item_id=low_item_id).one()
    assert pr.quantity == 12 and pr.status == 'draft' and pr.source == 'reorder'
print('OK reorder suggestion generation validates ids and creates a draft purchase requisition')

post_ok('/q/warehouse.inventory/action/warehouse.uom.create', {
    'item_id': str(item_id), 'from_uom': 'box', 'to_uom': 'unit',
    'factor': '12'})
with app.app_context():
    assert UomConversions.query.filter_by(from_uom='box', to_uom='unit').count() == 1
    post_refused('/q/warehouse.inventory/action/warehouse.uom.create', {
        'item_id': str(item_id), 'from_uom': 'unit', 'to_uom': 'box',
        'factor': '-2'})
    post_refused('/q/warehouse.inventory/action/warehouse.uom.create', {
        'item_id': str(item_id), 'from_uom': 'box', 'to_uom': 'unit',
        'factor': '12'})
    assert UomConversions.query.count() == 1
print('OK UoM conversion create validates factor, duplicates and persists')

post_ok('/q/warehouse.inventory/action/warehouse.uom.create', {
    'from_uom': 'pallet', 'to_uom': 'box', 'factor': '24'})
with app.app_context():
    global_uom = UomConversions.query.filter_by(
        from_uom='pallet', to_uom='box').one()
    assert global_uom.item_id is None and global_uom.factor == 24
    post_refused('/q/warehouse.inventory/action/warehouse.uom.create', {
        'from_uom': 'pallet', 'to_uom': 'box', 'factor': '24'})
    assert UomConversions.query.count() == 2
print('OK global UoM conversion persists without an item and refuses duplicates')

# ---------------------------------------------------------------------------
# Reports, ledger dimensions and rendered QF pages/widgets
# ---------------------------------------------------------------------------
rows = run_query('warehouse.stock_dimensions')
assert rows and all(row.get('item_name') for row in rows), rows
filtered = run_query('warehouse.stock_dimensions', {'warehouse_id': warehouse_id})
assert filtered and all(row.get('warehouse_name') == 'Inventory Warehouse'
                        for row in filtered), filtered
assert run_query('warehouse.stock_dimensions', {'warehouse_id': 999}) == []
ledger = run_query('warehouse.stock_ledger')
assert any(row.get('warehouse_name') == 'Inventory Warehouse' for row in ledger), ledger
assert any(row.get('movement_type') == 'transfer_out' for row in ledger)
assert any(row.get('movement_type') == 'transfer_in' for row in ledger)
postings = run_query('warehouse.accounting_postings')
assert any(row['entry_type'] == 'inventory_transfer_out' for row in postings)
assert any(row['entry_type'] == 'inventory_transfer_in' for row in postings)
assert run_query('warehouse.reservations')
for path in ('/', '/q/warehouse.inventory', '/q/warehouse.inventory/low',
             '/q/warehouse.inventory/expiring', '/q/warehouse.inventory/valuation',
             '/q/warehouse.transfers', '/q/warehouse.transfers/board',
             '/q/warehouse.stocktakes', '/q/warehouse.returns',
             '/q/warehouse.stock'):
    response = client.get(path)
    body = response.get_data(as_text=True)
    assert response.status_code == 200, (path, response.status_code)
    assert 'Traceback' not in body, path
home = client.get('/').get_data(as_text=True)
assert 'Low stock' in home and 'Expiring batches' in home
assert 'Open stocktakes' in home and 'Stock valuation' in home
assert 'Low Stock Bolt' in home
print('OK inventory reports, ledger dimensions, postings and pages/widgets render')

# ---------------------------------------------------------------------------
# Concurrency: ten parallel issues against five units never oversell
# ---------------------------------------------------------------------------
post_ok('/q/warehouse.stock/action/warehouse.stock.receive', {
    'item_id': str(low_item_id), 'location_id': str(loc_b), 'quantity': '5',
    'unit_cost': '4', 'batch_no': 'CONC-1', 'reference': 'RCV-CONC'})
with app.app_context():
    admin_id = User.query.filter_by(username='admin').one().id
    conc_before = level(low_item_id, loc_b).quantity
assert conc_before == 5

outcomes: list[tuple[bool, str]] = []
lock = threading.Lock()


def issue_worker(index: int) -> None:
    with app.app_context():
        actor = db.session.get(User, admin_id)
        try:
            COMMANDS['warehouse.stock.issue'](
                {'actor': actor, 'session': {}},
                {'item_id': str(low_item_id), 'location_id': str(loc_b),
                 'quantity': '1', 'reference': f'CONC-ISS-{index}'})
            value = (True, '')
        except Exception as exc:  # expected refusals once stock runs out
            db.session.rollback()
            value = (False, str(exc))
        with lock:
            outcomes.append(value)


threads = [threading.Thread(target=issue_worker, args=(i,))
           for i in range(10)]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join()
with app.app_context():
    successes = sum(1 for ok, _ in outcomes if ok)
    failures = [message for ok, message in outcomes if not ok]
    assert successes == 5, outcomes
    assert failures, outcomes
    assert all(any(word in message.lower() for word in
                   ('available', 'stock', 'refused', 'quantity', 'bend'))
               for message in failures), failures
    assert level(low_item_id, loc_b).quantity == 0
    assert StockBatches.query.filter_by(batch_no='CONC-1').one().remaining_quantity == 0
    assert_consistent('concurrent issue')
print('OK ten concurrent issues against five units sell exactly five (lock primitive)')

# Disable the legacy adjust quick path's issue bypass check: adjust issue is safe too.
post_refused('/q/warehouse.stock/action/warehouse.stock.adjust', {
    'item_id': str(low_item_id), 'location_id': str(loc_b), 'quantity': '3',
    'movement_type': 'issue', 'reference': 'ADJ-ISSUE'})
with app.app_context():
    assert level(low_item_id, loc_b).quantity == 0
print('OK legacy stock.adjust issue routes through safe issue command')

post_ok('/q/warehouse.stock/action/warehouse.stock.adjust', {
    'item_id': str(serial_item_id), 'location_id': str(loc_a), 'quantity': '1',
    'unit_cost': '15', 'movement_type': 'receipt', 'batch_no': 'ADJ-SER',
    'serial_no': 'SN3', 'expiry_date': future, 'reference': 'ADJ-TRACK'})
with app.app_context():
    assert level(serial_item_id, loc_a).quantity == 6
    assert StockBatches.query.filter_by(batch_no='ADJ-SER').count() == 1
    assert_consistent('tracked adjust receipt')
print('OK legacy stock.adjust receives tracked items through the safe receive path')

print('WAREHOUSE INVENTORY DEPTH TESTS PASSED')
