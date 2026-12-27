"""Warehouse ERP inventory-depth acceptance tests.

Runs the QF-only warehouse example on an isolated SQLite database and drives
the full receive -> reserve -> issue -> transfer -> stocktake -> return ->
reorder lifecycle through Qrokflow action endpoints. Proves ledger/valuation
invariants, batch/serial/expiry traceability, fail-closed validation, state
idempotency and the lock primitive under concurrency.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
from datetime import date, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PROJECT = ROOT / 'examples' / 'warehouse_erp'
DB = Path('/tmp/warehouse-inventory-test.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB) + suffix).unlink(missing_ok=True)
LOCK_DIR = Path('/tmp/warehouse-inventory-locks')
LOCK_DIR.mkdir(parents=True, exist_ok=True)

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
for stray in ('QF_APP_DIR',):
    ENV.pop(stray, None)
os.environ.update(ENV)

subprocess.run([sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
               cwd=ROOT, env=ENV, check=True, capture_output=True)

sys.path.insert(0, str(ROOT))
from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.services.qf_models import get_model  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False


def login_client():
    client = app.test_client()
    response = client.post('/auth/login',
                           data={'username': 'admin', 'password': 'admin123'},
                           follow_redirects=False)
    assert response.status_code == 302, response.status_code
    return client


client = login_client()


def post_ok(page: str, action: str, data: dict):
    response = client.post(f'/q/{page}/action/{action}', data=data,
                           follow_redirects=False)
    assert response.status_code == 302, (page, action, response.status_code,
                                         response.get_data(as_text=True)[:400])
    return response


def post_refused(page: str, action: str, data: dict, needle: str = ''):
    response = client.post(f'/q/{page}/action/{action}', data=data,
                           follow_redirects=False)
    assert response.status_code < 500, (page, action, response.status_code)
    body = response.get_data(as_text=True)
    assert 'Traceback' not in body
    if needle:
        assert needle.lower() in body.lower(), (page, action, needle, body[:400])
    return body


def get_page(path: str) -> str:
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
    body = response.get_data(as_text=True)
    assert 'Traceback' not in body, path
    return body


def query_json(name: str, params: str = ''):
    response = client.get(f'/q/api/query/{name}' + (f'?{params}' if params else ''))
    assert response.status_code == 200, (name, response.status_code,
                                         response.get_data(as_text=True)[:300])
    return response.get_json()


def query_rows(name: str, params: str = '') -> list:
    data = query_json(name, params)
    if isinstance(data, dict):
        return data.get('rows', [])
    return data


# ---------------------------------------------------------------------------
# 1. Declarative contract: commands guarded, UI bound, pages render.
# ---------------------------------------------------------------------------
global_doc = yaml.safe_load(
    (PROJECT / 'pages' / '_global.yaml').read_text(encoding='utf-8')) or {}
commands = global_doc.get('commands') or {}
depth_commands = [
    'warehouse.stock.receive', 'warehouse.stock.issue',
    'warehouse.stock.adjust', 'warehouse.stock.reserve',
    'warehouse.stock.release', 'warehouse.transfer.create',
    'warehouse.transfer.ship', 'warehouse.transfer.receive',
    'warehouse.stocktake.create', 'warehouse.stocktake.count',
    'warehouse.stocktake.approve', 'warehouse.return.create',
    'warehouse.batch.status', 'warehouse.reorder.generate',
    'warehouse.uom_conversion.create', 'warehouse.item.create',
    'warehouse.item.update',
]
for name in depth_commands:
    spec = commands.get(name)
    assert spec, f'missing warehouse command {name}'
    for key in ('law', 'law_args', 'required', 'validate', 'law_message'):
        assert key in spec, (name, key)
    assert spec['validate'], f'{name} has no validation rules'
    assert spec['law_message'], name
print(f'OK {len(depth_commands)} inventory commands declare law, required and validate')

import hms.services.qf_bend as qf_bend  # noqa: E402
for name in depth_commands:
    assert qf_bend.LAW_MODULE.get(commands[name]['law']), (
        name, commands[name]['law'])

# Every action is bound to a view and every page action link resolves.
pages = {}
for path in sorted((PROJECT / 'pages').glob('*.yaml')):
    if path.name.startswith('_'):
        continue
    document = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    pages[document['key']] = document
for key, document in pages.items():
    views = document.get('views') or {}
    bound_actions = {view.get('action') for view in views.values()}
    for action_key in (document.get('actions') or {}):
        assert action_key in bound_actions, (
            f'action {action_key} on {key} is unreachable from any form view')
    for action in ((document.get('page') or {}).get('actions') or []):
        target = action.get('page')
        if target:
            assert target in pages, (key, target)
            if action.get('tab'):
                targets = [tab.get('key') for tab in
                           (pages[target].get('page') or {}).get('tabs') or []]
                assert action['tab'] in targets, (key, target, action['tab'])

for key, document in pages.items():
    get_page(f'/q/{key}')
    for tab in (document.get('page') or {}).get('tabs') or []:
        get_page(f"/q/{key}/{tab['key']}")
print(f'OK {len(pages)} warehouse pages and every tab render; all actions are bound')

# ---------------------------------------------------------------------------
# 2. Seed master data including item extensions and UoM conversions.
# ---------------------------------------------------------------------------
post_ok('warehouse.warehouses', 'warehouse.create',
        {'code': 'WH1', 'name': 'Main', 'city': 'Addis', 'country': 'ET',
         'is_active': '1'})
for code in ('A', 'B'):
    post_ok('warehouse.warehouses', 'warehouse.location.create',
            {'warehouse_id': '1', 'code': code, 'name': f'Location {code}',
             'zone': code, 'bin': '1', 'is_active': '1'})

item_payloads = {
    'FIFO': {
        'sku': 'FIFO-1', 'name': 'FIFO Widget', 'uom': 'unit',
        'unit_cost': '10', 'sale_price': '15', 'reorder_level': '5',
        'costing_method': 'fifo', 'reorder_policy': 'reorder_point',
        'reorder_quantity': '0', 'safety_stock': '0', 'lead_time_days': '1',
        'is_active': '1'},
    'WA': {
        'sku': 'WA-1', 'name': 'Weighted Widget', 'uom': 'unit',
        'unit_cost': '10', 'sale_price': '15', 'reorder_level': '5',
        'costing_method': 'weighted_average', 'reorder_policy': 'min_max',
        'reorder_quantity': '8', 'safety_stock': '3', 'lead_time_days': '2',
        'is_active': '1'},
    'BATCH': {
        'sku': 'BAT-1', 'name': 'Batch Widget', 'uom': 'box',
        'unit_cost': '7', 'sale_price': '12', 'reorder_level': '2',
        'costing_method': 'fifo', 'track_batch': '1', 'track_expiry': '1',
        'is_active': '1'},
    'SERIAL': {
        'sku': 'SER-1', 'name': 'Serial Widget', 'uom': 'unit',
        'unit_cost': '50', 'sale_price': '80', 'reorder_level': '0',
        'costing_method': 'fifo', 'track_serial': '1', 'is_active': '1'},
    'LOW': {
        'sku': 'LOW-1', 'name': 'Low Stock Widget', 'uom': 'unit',
        'unit_cost': '4', 'sale_price': '8', 'reorder_level': '5',
        'reorder_quantity': '12', 'costing_method': 'fifo', 'is_active': '1'},
    'HEALTHY': {
        'sku': 'OK-1', 'name': 'Healthy Widget', 'uom': 'unit',
        'unit_cost': '3', 'sale_price': '5', 'reorder_level': '1',
        'costing_method': 'fifo', 'is_active': '1'},
    'WA2': {
        'sku': 'WA-2', 'name': 'Multi Weighted Widget', 'uom': 'unit',
        'unit_cost': '10', 'sale_price': '15', 'reorder_level': '0',
        'costing_method': 'weighted_average', 'is_active': '1'},
    'FIFO2': {
        'sku': 'FIFO-2', 'name': 'Multi FIFO Widget', 'uom': 'unit',
        'unit_cost': '10', 'sale_price': '15', 'reorder_level': '0',
        'costing_method': 'fifo', 'is_active': '1'},
    'BIG': {
        'sku': 'BIG-1', 'name': 'High Value Widget', 'uom': 'unit',
        'unit_cost': '2000', 'sale_price': '2500', 'reorder_level': '0',
        'costing_method': 'fifo', 'is_active': '1'},
    'SER2': {
        'sku': 'SER-2', 'name': 'Second Serial Widget', 'uom': 'unit',
        'unit_cost': '50', 'sale_price': '80', 'reorder_level': '0',
        'costing_method': 'fifo', 'track_serial': '1', 'is_active': '1'},
    'MM': {
        'sku': 'MM-1', 'name': 'Min Max Widget', 'uom': 'unit',
        'unit_cost': '4', 'sale_price': '8', 'reorder_level': '5',
        'reorder_policy': 'min_max', 'safety_stock': '3',
        'reorder_quantity': '0', 'costing_method': 'fifo', 'is_active': '1'},
    'CONCT': {
        'sku': 'CONC-2', 'name': 'Concurrent Transfer Widget', 'uom': 'unit',
        'unit_cost': '3', 'sale_price': '5', 'reorder_level': '0',
        'costing_method': 'fifo', 'is_active': '1'},
    'PENNY': {
        'sku': 'PENNY-1', 'name': 'Penny Widget', 'uom': 'unit',
        'unit_cost': '0.01', 'sale_price': '1', 'reorder_level': '0',
        'costing_method': 'fifo', 'is_active': '1'},
    'CENT': {
        'sku': 'CENT-1', 'name': 'Sub-cent Widget', 'uom': 'unit',
        'unit_cost': '0.335', 'sale_price': '1', 'reorder_level': '0',
        'costing_method': 'fifo', 'is_active': '1'},
    'BSER': {
        'sku': 'BSER-1', 'name': 'Batch Serial Widget', 'uom': 'unit',
        'unit_cost': '60', 'sale_price': '100', 'reorder_level': '0',
        'costing_method': 'fifo', 'track_batch': '1', 'track_serial': '1',
        'is_active': '1'},
    'LOWZERO': {
        'sku': 'LOWZERO-1', 'name': 'Never Stocked Widget', 'uom': 'unit',
        'unit_cost': '4', 'sale_price': '8', 'reorder_level': '5',
        'reorder_quantity': '0', 'costing_method': 'fifo', 'is_active': '1'},
}
for payload in item_payloads.values():
    post_ok('warehouse.items', 'warehouse.item.create', payload)

Items = get_model('Items')
Locations = get_model('Locations')
StockLevels = get_model('StockLevels')
StockMovements = get_model('StockMovements')
ValuationLayers = get_model('ValuationLayers')
StockBatches = get_model('StockBatches')
StockSerials = get_model('StockSerials')
StockReservations = get_model('StockReservations')
StockTransfers = get_model('StockTransfers')
Stocktakes = get_model('Stocktakes')
StocktakeLines = get_model('StocktakeLines')
StockReturns = get_model('StockReturns')
PurchaseRequisitions = get_model('PurchaseRequisitions')
InventoryPostings = get_model('InventoryPostings')
ItemUomConversions = get_model('ItemUomConversions')

with app.app_context():
    items = {item.sku: item.id for item in Items.query.all()}
    locations = {loc.code: loc.id for loc in Locations.query.all()}
    wa = Items.query.filter_by(sku='WA-1').one()
    assert wa.costing_method == 'weighted_average'
    assert wa.reorder_policy == 'min_max'
    assert wa.reorder_quantity == 8 and wa.safety_stock == 3
    assert wa.lead_time_days == 2
    batch_item = Items.query.filter_by(sku='BAT-1').one()
    assert batch_item.track_batch is True and batch_item.track_expiry is True
    serial_item = Items.query.filter_by(sku='SER-1').one()
    assert serial_item.track_serial is True

post_ok('warehouse.items', 'warehouse.uom_conversion.create',
        {'item_id': str(items['WA-1']), 'from_uom': 'box',
         'to_uom': 'unit', 'factor': '12'})
with app.app_context():
    assert ItemUomConversions.query.filter_by(
        item_id=items['WA-1'], from_uom='box', to_uom='unit').one().factor == 12
assert query_rows('warehouse.uom_conversions')
print('OK item extensions, UoM conversion and master data persisted')

# Duplicate SKU is a friendly workflow error, never an HTTP 500.
dup_body = post_refused('warehouse.items', 'warehouse.item.create',
                        {'sku': 'FIFO-1', 'name': 'Duplicate', 'uom': 'unit',
                         'is_active': '1'}, needle='already exists')
assert 'Traceback' not in dup_body and 'Item Id' not in dup_body
with app.app_context():
    assert Items.query.filter_by(sku='FIFO-1').count() == 1
# New item form leaves batch tracking unchecked by default.
new_item_form = get_page('/q/warehouse.items/new')
assert 'name="track_batch"' in new_item_form
_track_tag = re.search(r'<input[^>]*name="track_batch"[^>]*>', new_item_form)
assert _track_tag and 'checked' not in _track_tag.group(0), _track_tag.group(0) if _track_tag else None
print('OK duplicate SKU is friendly and new items default to untracked')


def stock_for(sku: str, location_code: str):
    with app.app_context():
        item_id = items[sku]
        location_id = locations[location_code]
        stock = StockLevels.query.filter_by(
            item_id=item_id, location_id=location_id).first()
        return (stock.quantity, stock.reserved_quantity) if stock else (0.0, 0.0)


# ---------------------------------------------------------------------------
# 3. Negative/invalid commands fail closed and leave state untouched.
# ---------------------------------------------------------------------------
before = stock_for('FIFO-1', 'A')
post_refused('warehouse.stock', 'warehouse.stock.receive',
             {'item_id': str(items['FIFO-1']), 'location_id': str(locations['A']),
              'quantity': '-5'})
post_refused('warehouse.stock', 'warehouse.stock.receive',
             {'item_id': str(items['FIFO-1']), 'location_id': str(locations['A']),
              'quantity': 'abc'})
post_refused('warehouse.stock', 'warehouse.stock.receive',
             {'item_id': str(items['FIFO-1']), 'location_id': str(locations['A']),
              'quantity': 'Infinity'}, needle='greater than zero')
post_refused('warehouse.stock', 'warehouse.stock.receive',
             {'item_id': str(items['FIFO-1']), 'location_id': str(locations['A']),
              'quantity': '1', 'unit_cost': 'Infinity'},
             needle='unit cost cannot be negative')
post_refused('warehouse.stock', 'warehouse.stock.adjust',
             {'item_id': str(items['FIFO-1']), 'location_id': str(locations['A']),
              'quantity': '1', 'movement_type': 'issue',
              'unit_cost': 'Infinity'}, needle='unit cost cannot be negative')
post_refused('warehouse.returns', 'warehouse.return.create',
             {'return_number': 'RET-INF', 'return_type': 'supplier',
              'item_id': str(items['FIFO-1']), 'location_id': str(locations['A']),
              'quantity': '1', 'unit_cost': 'Infinity'},
             needle='unit cost cannot be negative')
post_refused('warehouse.items', 'warehouse.item.create',
             {'sku': 'BAD-EXPIRY', 'name': 'Expiry without batch',
              'uom': 'unit', 'track_expiry': '1', 'track_batch': '0',
              'costing_method': 'fifo', 'is_active': '1'},
             needle='requires batch tracking')
post_refused('warehouse.stock', 'warehouse.stock.issue',
             {'item_id': str(items['FIFO-1']), 'location_id': str(locations['A']),
              'quantity': '-4'})
post_refused('warehouse.stock', 'warehouse.stock.reserve',
             {'item_id': str(items['FIFO-1']), 'location_id': str(locations['A']),
              'quantity': '-3'})
post_refused('warehouse.stock', 'warehouse.stock.adjust',
             {'item_id': str(items['FIFO-1']), 'location_id': str(locations['A']),
              'quantity': '-2', 'movement_type': 'adjustment'})
post_refused('warehouse.returns', 'warehouse.return.create',
             {'return_number': 'RET-NEG', 'return_type': 'customer',
              'item_id': str(items['FIFO-1']), 'location_id': str(locations['A']),
              'quantity': '-5'})
post_refused('warehouse.transfers', 'warehouse.transfer.create',
             {'transfer_number': '   ', 'item_id': str(items['FIFO-1']),
              'from_location_id': str(locations['A']),
              'to_location_id': str(locations['B']), 'quantity': '1'},
             needle='transfer number is required')
assert stock_for('FIFO-1', 'A') == before
with app.app_context():
    assert StockReturns.query.filter_by(return_number='RET-NEG').count() == 0
    assert StockTransfers.query.count() == 0
print('OK negative/malformed stock commands fail closed')

# ---------------------------------------------------------------------------
# 4. FIFO and weighted-average valuation lifecycle + COGS postings.
# ---------------------------------------------------------------------------
for cost in ('10', '20'):
    post_ok('warehouse.stock', 'warehouse.stock.receive',
            {'item_id': str(items['FIFO-1']),
             'location_id': str(locations['A']), 'quantity': '10',
             'unit_cost': cost, 'reference': 'FIFO-IN'})
assert stock_for('FIFO-1', 'A')[0] == 20
post_refused('warehouse.stock', 'warehouse.stock.issue',
             {'item_id': str(items['FIFO-1']),
              'location_id': str(locations['A']), 'quantity': '999'},
             needle='exceeds')
with app.app_context():
    assert StockLevels.query.filter_by(
        item_id=items['FIFO-1'], location_id=locations['A']).one().quantity == 20
post_ok('warehouse.stock', 'warehouse.stock.issue',
        {'item_id': str(items['FIFO-1']), 'location_id': str(locations['A']),
         'quantity': '15', 'reference': 'FIFO-OUT'})
with app.app_context():
    stock = StockLevels.query.filter_by(
        item_id=items['FIFO-1'], location_id=locations['A']).one()
    layers = ValuationLayers.query.filter_by(
        item_id=items['FIFO-1'], location_id=locations['A']).order_by(
        ValuationLayers.id).all()
    movement = StockMovements.query.filter_by(
        item_id=items['FIFO-1'], movement_type='issue').one()
    posting = InventoryPostings.query.filter_by(
        movement_id=movement.id).one()
    assert abs(stock.quantity - 5) < 1e-9
    assert abs(layers[0].quantity_remaining) < 1e-9
    assert abs(layers[1].quantity_remaining - 5) < 1e-9
    assert abs(layers[1].value_remaining - 100) < 1e-9
    assert abs(movement.quantity + 15) < 1e-9
    assert abs(movement.value_amount + 200) < 1e-9
    assert movement.unit_cost > 0
    assert posting.posting_type == 'cogs' and abs(posting.amount - 200) < 1e-9
print('OK FIFO valuation, COGS posting and negative issue refusal')

for cost in ('10', '20'):
    post_ok('warehouse.stock', 'warehouse.stock.receive',
            {'item_id': str(items['WA-1']),
             'location_id': str(locations['A']), 'quantity': '10',
             'unit_cost': cost, 'reference': 'WA-IN'})
post_ok('warehouse.stock', 'warehouse.stock.issue',
        {'item_id': str(items['WA-1']), 'location_id': str(locations['A']),
         'quantity': '15', 'reference': 'WA-OUT'})
with app.app_context():
    stock = StockLevels.query.filter_by(
        item_id=items['WA-1'], location_id=locations['A']).one()
    layers = ValuationLayers.query.filter_by(
        item_id=items['WA-1'], location_id=locations['A']).all()
    movement = StockMovements.query.filter_by(
        item_id=items['WA-1'], movement_type='issue').one()
    assert abs(stock.quantity - 5) < 1e-9
    assert abs(movement.value_amount + 225) < 1e-9
    assert abs(sum(layer.quantity_remaining for layer in layers) - 5) < 1e-9
    assert abs(sum(layer.value_remaining for layer in layers) - 75) < 1e-9
print('OK weighted-average costing and valuation layers')

# Multi-layer FIFO and weighted-average issues with rounded average costs.
for sku, layers in (('FIFO-2', [('4', '10'), ('2', '12')]),
                    ('WA-2', [('10', '10'), ('5', '20'), ('7', '30')])):
    for qty, cost in layers:
        post_ok('warehouse.stock', 'warehouse.stock.receive',
                {'item_id': str(items[sku]), 'location_id': str(locations['A']),
                 'quantity': qty, 'unit_cost': cost})
post_ok('warehouse.stock', 'warehouse.stock.issue',
        {'item_id': str(items['FIFO-2']), 'location_id': str(locations['A']),
         'quantity': '6', 'reference': 'FIFO2-OUT'})
post_ok('warehouse.stock', 'warehouse.stock.issue',
        {'item_id': str(items['WA-2']), 'location_id': str(locations['A']),
         'quantity': '4', 'reference': 'WA2-OUT'})
with app.app_context():
    fifo2 = StockMovements.query.filter_by(item_id=items['FIFO-2'],
                                           movement_type='issue').one()
    wa2 = StockMovements.query.filter_by(item_id=items['WA-2'],
                                         movement_type='issue').one()
    assert abs(fifo2.value_amount + 64) < 1e-9, fifo2.value_amount
    assert abs(wa2.value_amount + 74.55) < 1e-6, wa2.value_amount
    wa2_layers = ValuationLayers.query.filter_by(item_id=items['WA-2'],
                                                 location_id=locations['A']).all()
    assert abs(sum(l.quantity_remaining for l in wa2_layers) - 18) < 1e-9
    assert abs(sum(l.value_remaining for l in wa2_layers) - 335.45) < 1e-6

# Large quantity / high unit cost bounds stay consistent with item & receipt laws.
post_ok('warehouse.stock', 'warehouse.stock.receive',
        {'item_id': str(items['BIG-1']), 'location_id': str(locations['A']),
         'quantity': '1', 'reference': 'BIG-DEFAULT'})
post_ok('warehouse.stock', 'warehouse.stock.receive',
        {'item_id': str(items['BIG-1']), 'location_id': str(locations['A']),
         'quantity': '500', 'unit_cost': '1', 'reference': 'BIG-500'})
with app.app_context():
    big_rows = StockMovements.query.filter_by(item_id=items['BIG-1']).order_by(
        StockMovements.id).all()
    assert len(big_rows) == 2
    assert abs(big_rows[0].unit_cost - 2000) < 1e-9
    assert abs(big_rows[1].quantity - 500) < 1e-9
    assert abs(StockLevels.query.filter_by(
        item_id=items['BIG-1'], location_id=locations['A']).one().quantity - 501) < 1e-9
print('OK multi-layer valuation rounding and wide unit-cost/quantity bounds')

# Fractional FIFO consumption must consume each layer's value balance exactly,
# with no cent drift or over-consumption across repeated partial issues.
for sku, receipt_qty, issue_qty, issue_count, expected_value in (
        ('PENNY-1', '3', '0.5', 6, 0.03),
        ('CENT-1', '3', '1', 3, 1.01)):
    post_ok('warehouse.stock', 'warehouse.stock.receive',
            {'item_id': str(items[sku]), 'location_id': str(locations['A']),
             'quantity': receipt_qty})
    for index in range(issue_count):
        post_ok('warehouse.stock', 'warehouse.stock.issue',
                {'item_id': str(items[sku]), 'location_id': str(locations['A']),
                 'quantity': issue_qty, 'reference': f'{sku}-OUT-{index}'})
    with app.app_context():
        layers = ValuationLayers.query.filter_by(
            item_id=items[sku], location_id=locations['A']).all()
        issues = StockMovements.query.filter_by(
            item_id=items[sku], location_id=locations['A'],
            movement_type='issue').all()
        total_issue_value = -sum(m.value_amount for m in issues)
        assert abs(total_issue_value - expected_value) < 1e-9, (
            sku, total_issue_value)
        assert abs(sum(l.quantity_remaining for l in layers)) < 1e-9, sku
        assert abs(sum(l.value_remaining for l in layers)) < 1e-9, sku
print('OK fractional FIFO consumption preserves exact layer/ledger value')

# ---------------------------------------------------------------------------
# 5. Batches, serials and expiry traceability.
# ---------------------------------------------------------------------------
soon = (date.today() + timedelta(days=10)).isoformat()
post_ok('warehouse.stock', 'warehouse.stock.receive',
        {'item_id': str(items['BAT-1']), 'location_id': str(locations['A']),
         'quantity': '5', 'batch_number': 'B-1', 'lot_number': 'L-1',
         'expiry_date': soon, 'reference': 'BATCH-IN'})
post_refused('warehouse.stock', 'warehouse.stock.receive',
             {'item_id': str(items['BAT-1']), 'location_id': str(locations['A']),
              'quantity': '2', 'batch_number': 'B-OLD',
              'expiry_date': (date.today() - timedelta(days=2)).isoformat()},
             needle='quarantine')
post_ok('warehouse.stock', 'warehouse.stock.issue',
        {'item_id': str(items['BAT-1']), 'location_id': str(locations['A']),
         'quantity': '2', 'batch_number': 'B-1', 'reference': 'BATCH-OUT'})
post_refused('warehouse.stock', 'warehouse.stock.issue',
             {'item_id': str(items['BAT-1']), 'location_id': str(locations['A']),
              'quantity': '9', 'batch_number': 'B-1'},
             needle='batch')
with app.app_context():
    batch = StockBatches.query.filter_by(batch_number='B-1').one()
    assert abs(batch.quantity_remaining - 3) < 1e-9
    batch_id = batch.id
assert any(row.get('batch_number') == 'B-1'
           for row in query_rows('warehouse.expiring_batches'))
assert any(row.get('batch_number') == 'B-1'
           for row in query_rows('warehouse.batch_trace',
                                 f'batch_id={batch_id}'))
ledger_batch_rows = query_rows('warehouse.stock_ledger', f'batch_id={batch_id}')
assert ledger_batch_rows and all(int(row.get('batch_id') or 0) == batch_id
                                 for row in ledger_batch_rows)
layer_batch_rows = query_rows('warehouse.valuation_layers',
                              f'batch_id={batch_id}')
assert layer_batch_rows and all(int(row.get('batch_id') or 0) == batch_id
                                for row in layer_batch_rows)
post_ok('warehouse.batches', 'warehouse.batch.status',
        {'batch_id': str(batch_id), 'status': 'quarantined'})
post_refused('warehouse.stock', 'warehouse.stock.issue',
             {'item_id': str(items['BAT-1']), 'location_id': str(locations['A']),
              'quantity': '1', 'batch_number': 'B-1'},
             needle='not active')
post_refused('warehouse.stock', 'warehouse.stock.adjust',
             {'item_id': str(items['BAT-1']), 'location_id': str(locations['A']),
              'quantity': '1', 'movement_type': 'issue'},
             needle='tracked items must be adjusted')
post_ok('warehouse.batches', 'warehouse.batch.status',
        {'batch_id': str(batch_id), 'status': 'active'})

post_ok('warehouse.stock', 'warehouse.stock.receive',
        {'item_id': str(items['SER-1']), 'location_id': str(locations['A']),
         'quantity': '1', 'serial_number': 'SER-0001'})
post_ok('warehouse.stock', 'warehouse.stock.issue',
        {'item_id': str(items['SER-1']), 'location_id': str(locations['A']),
         'quantity': '1', 'serial_number': 'SER-0001'})
with app.app_context():
    serial = StockSerials.query.filter_by(serial_number='SER-0001').one()
    assert serial.status == 'issued'
assert any(row.get('serial_number') == 'SER-0001'
           for row in query_rows('warehouse.serials'))
print('OK batch quantity law, expiry query, quarantine and serial traceability')

# Batch-specific valuation layers must be consumed independently.
post_ok('warehouse.stock', 'warehouse.stock.receive',
        {'item_id': str(items['BAT-1']), 'location_id': str(locations['B']),
         'quantity': '5', 'unit_cost': '10', 'batch_number': 'BA',
         'expiry_date': soon, 'reference': 'BA-IN'})
post_ok('warehouse.stock', 'warehouse.stock.receive',
        {'item_id': str(items['BAT-1']), 'location_id': str(locations['B']),
         'quantity': '5', 'unit_cost': '20', 'batch_number': 'BB',
         'expiry_date': soon, 'reference': 'BB-IN'})
post_ok('warehouse.stock', 'warehouse.stock.issue',
        {'item_id': str(items['BAT-1']), 'location_id': str(locations['B']),
         'quantity': '1', 'batch_number': 'BB', 'reference': 'BB-OUT'})
with app.app_context():
    ba = StockBatches.query.filter_by(batch_number='BA').one()
    bb = StockBatches.query.filter_by(batch_number='BB').one()
    mov = StockMovements.query.filter_by(reference='BB-OUT').one()
    ba_layer = ValuationLayers.query.filter_by(batch_id=ba.id).one()
    bb_layer = ValuationLayers.query.filter_by(batch_id=bb.id).one()
    assert abs(mov.unit_cost - 20) < 1e-9 and abs(mov.value_amount + 20) < 1e-9
    assert abs(ba_layer.quantity_remaining - 5) < 1e-9
    assert abs(bb_layer.quantity_remaining - 4) < 1e-9

# Batch lifecycle: depleted batches revive on receive, quarantine is preserved.
post_ok('warehouse.stock', 'warehouse.stock.receive',
        {'item_id': str(items['BAT-1']), 'location_id': str(locations['A']),
         'quantity': '2', 'unit_cost': '5', 'batch_number': 'BX',
         'expiry_date': soon})
post_ok('warehouse.stock', 'warehouse.stock.issue',
        {'item_id': str(items['BAT-1']), 'location_id': str(locations['A']),
         'quantity': '2', 'batch_number': 'BX'})
with app.app_context():
    assert StockBatches.query.filter_by(batch_number='BX').one().status == 'depleted'
post_ok('warehouse.stock', 'warehouse.stock.receive',
        {'item_id': str(items['BAT-1']), 'location_id': str(locations['A']),
         'quantity': '3', 'unit_cost': '6', 'batch_number': 'BX',
         'expiry_date': soon})
with app.app_context():
    bx = StockBatches.query.filter_by(batch_number='BX').one()
    assert bx.status == 'active' and abs(bx.quantity_remaining - 3) < 1e-9
post_ok('warehouse.stock', 'warehouse.stock.receive',
        {'item_id': str(items['BAT-1']), 'location_id': str(locations['A']),
         'quantity': '4', 'unit_cost': '5', 'batch_number': 'BQ',
         'expiry_date': soon})
post_ok('warehouse.stock', 'warehouse.stock.receive',
        {'item_id': str(items['BAT-1']), 'location_id': str(locations['A']),
         'quantity': '1', 'unit_cost': '5', 'batch_number': 'BQ',
         'expiry_date': soon, 'quarantine': '1'})
with app.app_context():
    assert StockBatches.query.filter_by(batch_number='BQ').one().status == 'quarantined'
post_refused('warehouse.stock', 'warehouse.stock.issue',
             {'item_id': str(items['BAT-1']), 'location_id': str(locations['A']),
              'quantity': '1', 'batch_number': 'BQ'}, needle='not active')

# Serial ownership is checked across transfers and returns.
post_ok('warehouse.stock', 'warehouse.stock.receive',
        {'item_id': str(items['SER-2']), 'location_id': str(locations['A']),
         'quantity': '1', 'serial_number': 'SER-0002'})
post_refused('warehouse.transfers', 'warehouse.transfer.create',
             {'transfer_number': 'SER-XFER', 'item_id': str(items['SER-1']),
              'from_location_id': str(locations['A']),
              'to_location_id': str(locations['B']), 'quantity': '1',
              'serial_number': 'SER-0002'}, needle='this item')
post_refused('warehouse.returns', 'warehouse.return.create',
             {'return_number': 'SER-RET-BAD', 'return_type': 'customer',
              'item_id': str(items['SER-2']),
              'location_id': str(locations['A']), 'quantity': '1',
              'serial_number': 'SER-0001'}, needle='this item')
post_ok('warehouse.returns', 'warehouse.return.create',
        {'return_number': 'SER-RET-OK', 'return_type': 'customer',
         'item_id': str(items['SER-1']), 'location_id': str(locations['A']),
         'quantity': '1', 'serial_number': 'SER-0001'})
post_refused('warehouse.returns', 'warehouse.return.create',
             {'return_number': 'SER-RET-BAD2', 'return_type': 'supplier',
              'item_id': str(items['SER-1']),
              'location_id': str(locations['A']), 'quantity': '1',
              'serial_number': 'SER-0002'}, needle='this item')
with app.app_context():
    serial = StockSerials.query.filter_by(serial_number='SER-0001').one()
    assert serial.status == 'in_stock' and serial.item_id == items['SER-1']
# An in-transit or returned serial cannot be hijacked by a customer return.
post_ok('warehouse.transfers', 'warehouse.transfer.create',
        {'transfer_number': 'SER-OK-XFER', 'item_id': str(items['SER-2']),
         'from_location_id': str(locations['A']),
         'to_location_id': str(locations['B']), 'quantity': '1',
         'serial_number': 'SER-0002'})
with app.app_context():
    ser_xfer_id = StockTransfers.query.filter_by(
        transfer_number='SER-OK-XFER').one().id
post_ok('warehouse.transfers', 'warehouse.transfer.ship',
        {'transfer_id': str(ser_xfer_id)})
post_refused('warehouse.returns', 'warehouse.return.create',
             {'return_number': 'SER-INTRANSIT-RET', 'return_type': 'customer',
              'item_id': str(items['SER-2']),
              'location_id': str(locations['B']), 'quantity': '1',
              'serial_number': 'SER-0002'}, needle='issued to a customer')
post_ok('warehouse.transfers', 'warehouse.transfer.receive',
        {'transfer_id': str(ser_xfer_id)})
post_ok('warehouse.returns', 'warehouse.return.create',
        {'return_number': 'SER-SUP-RET', 'return_type': 'supplier',
         'item_id': str(items['SER-2']), 'location_id': str(locations['B']),
         'quantity': '1', 'serial_number': 'SER-0002'})
post_refused('warehouse.returns', 'warehouse.return.create',
             {'return_number': 'SER-RETURNED-RET', 'return_type': 'customer',
              'item_id': str(items['SER-2']),
              'location_id': str(locations['A']), 'quantity': '1',
              'serial_number': 'SER-0002'}, needle='issued to a customer')
# A serial belongs to exactly one batch; a batch/serial mismatch is refused.
post_ok('warehouse.stock', 'warehouse.stock.receive',
        {'item_id': str(items['BSER-1']), 'location_id': str(locations['A']),
         'quantity': '1', 'batch_number': 'SB-1', 'serial_number': 'SB-S1'})
post_ok('warehouse.stock', 'warehouse.stock.receive',
        {'item_id': str(items['BSER-1']), 'location_id': str(locations['A']),
         'quantity': '1', 'batch_number': 'SB-2', 'serial_number': 'SB-S2'})
post_refused('warehouse.stock', 'warehouse.stock.issue',
             {'item_id': str(items['BSER-1']), 'location_id': str(locations['A']),
              'quantity': '1', 'batch_number': 'SB-2',
              'serial_number': 'SB-S1'}, needle='another batch')
post_ok('warehouse.stock', 'warehouse.stock.issue',
        {'item_id': str(items['BSER-1']), 'location_id': str(locations['A']),
         'quantity': '1', 'batch_number': 'SB-1', 'serial_number': 'SB-S1'})
print('OK batch-specific valuation, batch status lifecycle and serial ownership guards')

# ---------------------------------------------------------------------------
# 6. Reservations: double release safety and transfer reserved guard.
# ---------------------------------------------------------------------------
post_ok('warehouse.stock', 'warehouse.stock.receive',
        {'item_id': str(items['FIFO-1']), 'location_id': str(locations['B']),
         'quantity': '10', 'unit_cost': '10', 'reference': 'TR-INIT'})
with app.app_context():
    fifo_at_b = StockLevels.query.filter_by(
        item_id=items['FIFO-1'], location_id=locations['B']).one()
    # Add a second FIFO layer? Existing FIFO at B has 10@10.
post_ok('warehouse.stock', 'warehouse.stock.reserve',
        {'item_id': str(items['FIFO-1']), 'location_id': str(locations['B']),
         'quantity': '5', 'reference': 'R-HOLD'})
with app.app_context():
    hold = StockReservations.query.filter_by(reference='R-HOLD').one()
    hold_id = hold.id
# A second reservation keeps 3 reserved so only 2 units are available.
post_ok('warehouse.stock', 'warehouse.stock.reserve',
        {'item_id': str(items['FIFO-1']), 'location_id': str(locations['B']),
         'quantity': '3', 'reference': 'R-KEEP'})
with app.app_context():
    keep = StockReservations.query.filter_by(reference='R-KEEP').one()
    keep_id = keep.id
post_ok('warehouse.transfers', 'warehouse.transfer.create',
        {'transfer_number': 'TR-RES', 'item_id': str(items['FIFO-1']),
         'from_location_id': str(locations['B']),
         'to_location_id': str(locations['A']), 'quantity': '5'})
with app.app_context():
    transfer = StockTransfers.query.filter_by(transfer_number='TR-RES').one()
    tr_res_id = transfer.id
post_refused('warehouse.transfers', 'warehouse.transfer.ship',
             {'transfer_id': str(tr_res_id)}, needle='unreserved')
with app.app_context():
    assert db.session.get(StockTransfers, tr_res_id).status == 'draft'
    assert StockLevels.query.filter_by(
        item_id=items['FIFO-1'], location_id=locations['B']).one().quantity == 10
# Duplicate number refuses cleanly.
post_refused('warehouse.transfers', 'warehouse.transfer.create',
             {'transfer_number': 'TR-RES', 'item_id': str(items['FIFO-1']),
              'from_location_id': str(locations['B']),
              'to_location_id': str(locations['A']), 'quantity': '1'},
             needle='already exists')
post_ok('warehouse.stock', 'warehouse.stock.release',
        {'reservation_id': str(hold_id)})
post_refused('warehouse.stock', 'warehouse.stock.release',
             {'reservation_id': str(hold_id)}, needle='active')
with app.app_context():
    stock_b = StockLevels.query.filter_by(
        item_id=items['FIFO-1'], location_id=locations['B']).one()
    assert abs(stock_b.reserved_quantity - 3) < 1e-9
    assert db.session.get(StockReservations, keep_id).status == 'active'
post_ok('warehouse.stock', 'warehouse.stock.release',
        {'reservation_id': str(keep_id)})
# Transfer lifecycle B -> A with valuation layers moved.
post_refused('warehouse.transfers', 'warehouse.transfer.receive',
             {'transfer_id': str(tr_res_id)}, needle='in-transit')
post_ok('warehouse.transfers', 'warehouse.transfer.ship',
        {'transfer_id': str(tr_res_id)})
with app.app_context():
    transfer = db.session.get(StockTransfers, tr_res_id)
    assert transfer.status == 'in_transit'
    assert abs(transfer.value_amount - 50) < 1e-9
    stock_b = StockLevels.query.filter_by(
        item_id=items['FIFO-1'], location_id=locations['B']).one()
    assert abs(stock_b.quantity - 5) < 1e-9
assert query_json('warehouse.transfers_board')['lanes']
post_ok('warehouse.transfers', 'warehouse.transfer.receive',
        {'transfer_id': str(tr_res_id)})
with app.app_context():
    transfer = db.session.get(StockTransfers, tr_res_id)
    assert transfer.status == 'received'
    assert abs(StockLevels.query.filter_by(
        item_id=items['FIFO-1'], location_id=locations['B']).one().quantity - 5) < 1e-9
    assert abs(StockLevels.query.filter_by(
        item_id=items['FIFO-1'], location_id=locations['A']).one().quantity - 10) < 1e-9
post_refused('warehouse.transfers', 'warehouse.transfer.receive',
             {'transfer_id': str(tr_res_id)}, needle='in-transit')
print('OK reservations, double-release guard, reserved transfer check and transfer lifecycle')

# ---------------------------------------------------------------------------
# 7. Stocktake count/approve: ledger adjustment, idempotency and stale guard.
# ---------------------------------------------------------------------------
post_ok('warehouse.stocktakes', 'warehouse.stocktake.create',
        {'stocktake_number': 'ST-1', 'location_id': str(locations['A'])})
with app.app_context():
    st1 = Stocktakes.query.filter_by(stocktake_number='ST-1').one()
    st1_id = st1.id
post_refused('warehouse.stocktakes', 'warehouse.stocktake.count',
             {'stocktake_id': str(st1_id), 'item_id': str(items['WA-1']),
              'counted_quantity': '-4'}, needle='negative')
post_refused('warehouse.stocktakes', 'warehouse.stocktake.count',
             {'stocktake_id': str(st1_id), 'item_id': str(items['BAT-1']),
              'counted_quantity': '1'}, needle='tracked items cannot be counted')
post_refused('warehouse.stocktakes', 'warehouse.stocktake.approve',
             {'stocktake_id': str(st1_id)}, needle='counting')
count_response = post_ok('warehouse.stocktakes', 'warehouse.stocktake.count',
                         {'stocktake_id': str(st1_id),
                          'item_id': str(items['WA-1']),
                          'counted_quantity': '3'})
assert f'stocktake_id={st1_id}' in count_response.headers['Location']
# Stale line: change stock after count; approval must refuse, then recount.
post_ok('warehouse.stock', 'warehouse.stock.receive',
        {'item_id': str(items['WA-1']), 'location_id': str(locations['A']),
         'quantity': '1', 'unit_cost': '50', 'reference': 'STALE'})
post_refused('warehouse.stocktakes', 'warehouse.stocktake.approve',
             {'stocktake_id': str(st1_id)}, needle='recount')
post_ok('warehouse.stocktakes', 'warehouse.stocktake.count',
        {'stocktake_id': str(st1_id), 'item_id': str(items['WA-1']),
         'counted_quantity': '3'})
post_ok('warehouse.stocktakes', 'warehouse.stocktake.approve',
        {'stocktake_id': str(st1_id)})
with app.app_context():
    stock = StockLevels.query.filter_by(
        item_id=items['WA-1'], location_id=locations['A']).one()
    assert abs(stock.quantity - 3) < 1e-9
    layers = ValuationLayers.query.filter_by(
        item_id=items['WA-1'], location_id=locations['A']).all()
    assert abs(sum(layer.quantity_remaining for layer in layers) - 3) < 1e-9
    adjustment = StockMovements.query.filter_by(
        item_id=items['WA-1'], source_type='stocktake').one()
    assert adjustment.quantity < 0 and adjustment.value_amount < 0
    assert adjustment.unit_cost > 0
    assert db.session.get(Stocktakes, st1_id).status == 'approved'
post_refused('warehouse.stocktakes', 'warehouse.stocktake.approve',
             {'stocktake_id': str(st1_id)}, needle='counting')
post_refused('warehouse.stocktakes', 'warehouse.stocktake.count',
             {'stocktake_id': str(st1_id), 'item_id': str(items['WA-1']),
              'counted_quantity': '9'}, needle='approved')
# Count a stock item with no existing stock line -> creates level + layer + movement.
post_ok('warehouse.stocktakes', 'warehouse.stocktake.create',
        {'stocktake_number': 'ST-2', 'location_id': str(locations['B'])})
with app.app_context():
    st2_id = Stocktakes.query.filter_by(stocktake_number='ST-2').one().id
post_ok('warehouse.stocktakes', 'warehouse.stocktake.count',
        {'stocktake_id': str(st2_id), 'item_id': str(items['LOW-1']),
         'counted_quantity': '2'})
post_ok('warehouse.stocktakes', 'warehouse.stocktake.approve',
        {'stocktake_id': str(st2_id)})
with app.app_context():
    stock = StockLevels.query.filter_by(
        item_id=items['LOW-1'], location_id=locations['B']).one()
    assert abs(stock.quantity - 2) < 1e-9
    assert ValuationLayers.query.filter_by(
        item_id=items['LOW-1'], location_id=locations['B']).count() == 1
    assert StockMovements.query.filter_by(
        item_id=items['LOW-1'], source_type='stocktake').count() == 1
# Stocktake count zero on a multi-layer weighted-average item.
post_ok('warehouse.stocktakes', 'warehouse.stocktake.create',
        {'stocktake_number': 'ST-0', 'location_id': str(locations['A'])})
with app.app_context():
    st0_id = Stocktakes.query.filter_by(stocktake_number='ST-0').one().id
post_ok('warehouse.stocktakes', 'warehouse.stocktake.count',
        {'stocktake_id': str(st0_id), 'item_id': str(items['WA-2']),
         'counted_quantity': '0'})
post_ok('warehouse.stocktakes', 'warehouse.stocktake.approve',
        {'stocktake_id': str(st0_id)})
with app.app_context():
    stock = StockLevels.query.filter_by(
        item_id=items['WA-2'], location_id=locations['A']).one()
    assert abs(stock.quantity) < 1e-9
    layers = ValuationLayers.query.filter_by(
        item_id=items['WA-2'], location_id=locations['A']).all()
    assert abs(sum(l.quantity_remaining for l in layers)) < 1e-9
    assert abs(sum(l.value_remaining for l in layers)) < 1e-6
    adj = StockMovements.query.filter_by(
        item_id=items['WA-2'], source_type='stocktake').one()
    assert abs(adj.value_amount + 335.45) < 1e-6, adj.value_amount
print('OK stocktake approve adjustment, no-stock handling, zero-count, stale/idempotency guards')

# ---------------------------------------------------------------------------
# 8. Returns and reorder requisition generation.
# ---------------------------------------------------------------------------
post_ok('warehouse.returns', 'warehouse.return.create',
        {'return_number': 'RET-C1', 'return_type': 'customer',
         'item_id': str(items['WA-1']), 'location_id': str(locations['A']),
         'quantity': '2', 'unit_cost': '10', 'reason': 'Damaged box'})
post_ok('warehouse.returns', 'warehouse.return.create',
        {'return_number': 'RET-S1', 'return_type': 'supplier',
         'item_id': str(items['BAT-1']), 'location_id': str(locations['A']),
         'quantity': '1', 'batch_number': 'B-1', 'reason': 'Expired soon'})
post_refused('warehouse.returns', 'warehouse.return.create',
             {'return_number': 'RET-S1', 'return_type': 'supplier',
              'item_id': str(items['BAT-1']), 'location_id': str(locations['A']),
              'quantity': '1', 'batch_number': 'B-1'}, needle='already exists')
with app.app_context():
    assert abs(StockLevels.query.filter_by(
        item_id=items['WA-1'], location_id=locations['A']).one().quantity - 5) < 1e-9
    assert abs(StockBatches.query.filter_by(batch_number='B-1').one().quantity_remaining - 2) < 1e-9
    assert StockReturns.query.count() == 4
    assert InventoryPostings.query.filter_by(posting_type="return_out").count() == 2

# Min/max policy suggestion is consistent between query and generated PR.
post_ok('warehouse.stock', 'warehouse.stock.receive',
        {'item_id': str(items['MM-1']), 'location_id': str(locations['B']),
         'quantity': '1', 'unit_cost': '4', 'reference': 'MM-IN'})
# Lookup rows expose flat item/location labels and meaningful details.
low_rows = query_rows('warehouse.low_stock')
low_skus = {row['sku'] for row in low_rows}
assert 'LOW-1' in low_skus and 'OK-1' not in low_skus, low_skus
assert all(row.get('item_name') and row.get('location_name') for row in low_rows)
mm_rows = query_rows('warehouse.reorder_suggestions',
                     f'location_id={locations["B"]}')
assert mm_rows and all(int(row.get('location_id')) == locations['B']
                       for row in mm_rows), mm_rows
mm_row = next(row for row in mm_rows if row.get('sku') == 'MM-1')
assert abs(float(mm_row['suggested_quantity']) - 9) < 1e-9, mm_row
expiring_rows = query_rows('warehouse.expiring_batches')
assert expiring_rows and all(row.get('item_name') and row.get('location_name')
                             for row in expiring_rows)
ledger_rows_preview = query_rows('warehouse.stock_ledger')
assert ledger_rows_preview and all(row.get('item_name') and row.get('location_name')
                                   for row in ledger_rows_preview)
low_page = get_page('/q/warehouse.stock/low_stock')
assert 'Low Stock Widget' in low_page and 'Location B' in low_page
assert 'Item Id' not in low_page and 'Location Id' not in low_page
stock_page = get_page('/q/warehouse.stock')
assert 'FIFO Widget' in stock_page and 'Location A' in stock_page
post_ok('warehouse.reorder', 'warehouse.reorder.generate',
        {'location_id': str(locations['B'])})
with app.app_context():
    count_first = PurchaseRequisitions.query.count()
    assert count_first >= 1
    assert PurchaseRequisitions.query.filter_by(
        item_id=items['LOW-1'], location_id=locations['B'],
        status='draft').count() == 1
    assert PurchaseRequisitions.query.filter_by(
        item_id=items['LOWZERO-1'], location_id=locations['B'],
        status='draft').count() == 1
    mm_pr = PurchaseRequisitions.query.filter_by(
        item_id=items['MM-1'], location_id=locations['B'],
        status='draft').one()
    assert abs(mm_pr.quantity - 9) < 1e-9, mm_pr.quantity
    assert 'Min Max Widget' in (mm_pr.notes or '')
post_ok('warehouse.reorder', 'warehouse.reorder.generate',
        {'location_id': str(locations['B'])})
with app.app_context():
    assert PurchaseRequisitions.query.count() == count_first
print('OK customer/supplier returns, low-stock/UI labels, min/max reorder and idempotent requisitions')

# ---------------------------------------------------------------------------
# 10. Concurrency through the lock primitive: reserve vs issue on same stock.
# ---------------------------------------------------------------------------
post_ok('warehouse.stock', 'warehouse.stock.receive',
        {'item_id': str(items['OK-1']), 'location_id': str(locations['A']),
         'quantity': '10', 'unit_cost': '3', 'reference': 'CONC'})
concurrent_results = []
concurrent_lock = threading.Lock()
barrier = threading.Barrier(2)


def concurrent_action(kind: str):
    worker = login_client()
    barrier.wait()
    if kind == 'reserve':
        response = worker.post(
            '/q/warehouse.stock/action/warehouse.stock.reserve',
            data={'item_id': str(items['OK-1']),
                  'location_id': str(locations['A']), 'quantity': '6',
                  'reference': 'CONC-R'})
    else:
        response = worker.post(
            '/q/warehouse.stock/action/warehouse.stock.issue',
            data={'item_id': str(items['OK-1']),
                  'location_id': str(locations['A']), 'quantity': '6',
                  'reference': 'CONC-I'})
    with concurrent_lock:
        concurrent_results.append((kind, response.status_code))


threads = [threading.Thread(target=concurrent_action, args=(kind,))
           for kind in ('reserve', 'issue')]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join()
assert sorted(code for _, code in concurrent_results) == [200, 302], concurrent_results
with app.app_context():
    stock = StockLevels.query.filter_by(
        item_id=items['OK-1'], location_id=locations['A']).one()
    assert abs(stock.quantity - stock.reserved_quantity - 4) < 1e-6, (
        stock.quantity, stock.reserved_quantity)
print('OK concurrency lock serialized reserve vs issue (one winner)')

# Concurrent transfer ship/receive and reservation release refresh under lock.
post_ok('warehouse.stock', 'warehouse.stock.receive',
        {'item_id': str(items['CONC-2']), 'location_id': str(locations['B']),
         'quantity': '10', 'unit_cost': '3', 'reference': 'CONC-TR'})
post_ok('warehouse.transfers', 'warehouse.transfer.create',
        {'transfer_number': 'TR-CONC', 'item_id': str(items['CONC-2']),
         'from_location_id': str(locations['B']),
         'to_location_id': str(locations['A']), 'quantity': '2'})
with app.app_context():
    tr_conc = StockTransfers.query.filter_by(transfer_number='TR-CONC').one()
    tr_conc_id = tr_conc.id


def concurrent_post(page: str, action: str, data: dict):
    out = []
    out_lock = threading.Lock()
    gate = threading.Barrier(2)

    def worker():
        cl = login_client()
        gate.wait()
        response = cl.post(f'/q/{page}/action/{action}', data=data)
        with out_lock:
            out.append(response.status_code)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return sorted(out)


assert concurrent_post('warehouse.transfers', 'warehouse.transfer.ship',
                       {'transfer_id': str(tr_conc_id)}) == [200, 302]
with app.app_context():
    tr_conc = db.session.get(StockTransfers, tr_conc_id)
    assert tr_conc.status == 'in_transit'
    assert StockMovements.query.filter_by(
        movement_type='transfer_out', source_id=tr_conc_id).count() == 1
    assert abs(StockLevels.query.filter_by(
        item_id=items['CONC-2'], location_id=locations['B']).one().quantity - 8) < 1e-9
assert concurrent_post('warehouse.transfers', 'warehouse.transfer.receive',
                       {'transfer_id': str(tr_conc_id)}) == [200, 302]
with app.app_context():
    assert StockMovements.query.filter_by(
        movement_type='transfer_in', source_id=tr_conc_id).count() == 1
    assert abs(StockLevels.query.filter_by(
        item_id=items['CONC-2'], location_id=locations['A']).one().quantity - 2) < 1e-9

# Concurrent double release of one reservation leaves the other reservation intact.
post_ok('warehouse.stock', 'warehouse.stock.reserve',
        {'item_id': str(items['CONC-2']), 'location_id': str(locations['A']),
         'quantity': '1', 'reference': 'CONC-R1'})
post_ok('warehouse.stock', 'warehouse.stock.reserve',
        {'item_id': str(items['CONC-2']), 'location_id': str(locations['A']),
         'quantity': '1', 'reference': 'CONC-R2'})
with app.app_context():
    r1 = StockReservations.query.filter_by(reference='CONC-R1').one()
    r2 = StockReservations.query.filter_by(reference='CONC-R2').one()
    r1_id, r2_id = r1.id, r2.id
assert concurrent_post('warehouse.stock', 'warehouse.stock.release',
                       {'reservation_id': str(r1_id)}) == [200, 302]
with app.app_context():
    stock = StockLevels.query.filter_by(
        item_id=items['CONC-2'], location_id=locations['A']).one()
    assert db.session.get(StockReservations, r1_id).status == 'released'
    assert db.session.get(StockReservations, r2_id).status == 'active'
    assert abs(stock.reserved_quantity - 1) < 1e-9
post_ok('warehouse.stock', 'warehouse.stock.release',
        {'reservation_id': str(r2_id)})
print('OK concurrent transfer ship/receive and reservation release refresh under lock')

# Concurrent transfer ship vs stock issue on the same stock dimension: the
# nested stock lock stays held until the outer transaction commits, so only
# one of the two 5-unit claims against the 8 units at B can succeed.
post_ok('warehouse.transfers', 'warehouse.transfer.create',
        {'transfer_number': 'TR-CONC-LOCK', 'item_id': str(items['CONC-2']),
         'from_location_id': str(locations['B']),
         'to_location_id': str(locations['A']), 'quantity': '5'})
with app.app_context():
    tr_lock_id = StockTransfers.query.filter_by(
        transfer_number='TR-CONC-LOCK').one().id
mixed_results = []
mixed_lock = threading.Lock()
mixed_gate = threading.Barrier(2)


def mixed_worker(page: str, action: str, data: dict):
    worker = login_client()
    mixed_gate.wait()
    response = worker.post(f'/q/{page}/action/{action}', data=data)
    with mixed_lock:
        mixed_results.append(response.status_code)


threads = [
    threading.Thread(target=mixed_worker,
                     args=('warehouse.transfers', 'warehouse.transfer.ship',
                           {'transfer_id': str(tr_lock_id)})),
    threading.Thread(target=mixed_worker,
                     args=('warehouse.stock', 'warehouse.stock.issue',
                           {'item_id': str(items['CONC-2']),
                            'location_id': str(locations['B']),
                            'quantity': '5', 'reference': 'CONC-LOCK-I'})),
]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join()
assert sorted(mixed_results) == [200, 302], mixed_results
with app.app_context():
    tr_lock = db.session.get(StockTransfers, tr_lock_id)
    stock_b = StockLevels.query.filter_by(
        item_id=items['CONC-2'], location_id=locations['B']).one()
    assert abs(stock_b.quantity - 3) < 1e-9, stock_b.quantity
    if tr_lock.status == 'in_transit':
        assert StockMovements.query.filter_by(
            movement_type='transfer_out', source_id=tr_lock_id).count() == 1
        assert StockMovements.query.filter_by(
            reference='CONC-LOCK-I').count() == 0
    else:
        assert tr_lock.status == 'draft', tr_lock.status
        assert StockMovements.query.filter_by(
            reference='CONC-LOCK-I').count() == 1
        assert StockMovements.query.filter_by(
            movement_type='transfer_out', source_id=tr_lock_id).count() == 0
print('OK concurrent transfer ship vs stock issue serialized on the stock lock')

# Concurrent reorder generation is serialized: both calls succeed cleanly and
# never create duplicate draft requisitions or colliding document numbers.
assert concurrent_post('warehouse.reorder', 'warehouse.reorder.generate',
                       {'location_id': str(locations['A'])}) == [302, 302]
with app.app_context():
    draft_pairs = [(req.item_id, req.location_id) for req in
                   PurchaseRequisitions.query.filter_by(status='draft').all()]
    assert len(draft_pairs) == len(set(draft_pairs)), draft_pairs
print('OK concurrent reorder generation is idempotent under the global lock')

# ---------------------------------------------------------------------------
# 9. Ledger / valuation reports reconcile after concurrent writes too.
# ---------------------------------------------------------------------------
with app.app_context():
    stocks = StockLevels.query.all()
    for stock in stocks:
        movements = StockMovements.query.filter_by(
            item_id=stock.item_id, location_id=stock.location_id).all()
        layers = ValuationLayers.query.filter_by(
            item_id=stock.item_id, location_id=stock.location_id).all()
        assert abs(sum(m.quantity for m in movements) - stock.quantity) < 1e-6, (
            stock.item_id, stock.location_id, stock.quantity,
            sum(m.quantity for m in movements))
        assert abs(sum(layer.quantity_remaining for layer in layers) - stock.quantity) < 1e-6
        if not stock.item_id in (items['LOW-1'],):
            pass
    movement_qty = sum(m.quantity for m in StockMovements.query.all())
    stock_qty = sum(s.quantity for s in StockLevels.query.all())
    assert abs(movement_qty - stock_qty) < 1e-6
    movement_value = sum(m.value_amount for m in StockMovements.query.all())
    layer_value = sum(layer.value_remaining for layer in ValuationLayers.query.all())
    assert abs(movement_value - layer_value) < 1e-3, (movement_value, layer_value)
    ledger_rows = query_rows('warehouse.stock_ledger')
    assert len(ledger_rows) == StockMovements.query.count()
    layer_rows = query_rows('warehouse.valuation_layers')
    assert len(layer_rows) == ValuationLayers.query.count()
summary = query_json('warehouse.valuation_summary')
assert abs(float(summary['inventory_value']) - layer_value) < 1e-3, summary
print('OK stock on hand, movements, valuation layers and reports reconcile')

print('WAREHOUSE INVENTORY DEPTH TESTS PASSED')
