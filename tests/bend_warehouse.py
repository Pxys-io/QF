"""Bend warehouse ERP and page-widget law harness.

DB-free: proves the extended domain-law suite, checks every new law directly
through ``qf_bend.check_law``, verifies the declarative warehouse guards, and
confirms the existing 83-command law registry is unchanged.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hms.services import qf_bend  # noqa: E402
from hms.services.qf_language import safe_eval  # noqa: E402

BEND_DIR = ROOT / 'qf' / 'bend'
binary = qf_bend.bend_bin()
assert binary, 'Bend is required: install it with the bend-lang.com installer'
assert qf_bend.available(), qf_bend.status()
assert qf_bend.LAW_FILES.get('warehouse') == BEND_DIR / 'laws' / 'warehouse.bend'
assert qf_bend.PAGE_WIDGET_KIND == {
    'metric': 0, 'list': 1, 'chart': 2, 'detail': 3,
    'quick_actions': 4, 'custom': 5,
}
for law in ('warehouse_item_ok', 'warehouse_ok', 'warehouse_location_ok',
            'warehouse_partner_ok', 'warehouse_stock_ok', 'purchase_order_ok',
            'sales_order_ok', 'shipment_ok', 'shipment_transition_ok',
            'warehouse_move_ok', 'warehouse_receipt_ok', 'warehouse_issue_ok',
            'warehouse_reserve_ok', 'warehouse_release_ok',
            'warehouse_batch_ok', 'warehouse_batch_status_ok',
            'warehouse_transfer_ok', 'warehouse_transfer_transition_ok',
            'warehouse_stocktake_ok', 'warehouse_stocktake_line_ok',
            'warehouse_stocktake_transition_ok',
            'warehouse_stocktake_approve_ok', 'warehouse_return_ok',
            'warehouse_valuation_ok', 'warehouse_uom_ok',
            'warehouse_optional_id_ok', 'warehouse_reference_ok'):
    assert qf_bend.LAW_MODULE.get(law) == 'Wh', law
assert qf_bend.LAW_MODULE.get('page_widget_ok') == 'Pl'
print('OK warehouse and page-widget law modules are registered')

# ---------------------------------------------------------------------------
# 1. Pure proof.
# ---------------------------------------------------------------------------
proof = subprocess.run([binary, 'PROOF.bend'], cwd=BEND_DIR,
                       capture_output=True, text=True, timeout=120,
                       env={**os.environ, 'BEND_NO_TELEMETRY': '1'})
assert proof.returncode == 0, (proof.stdout, proof.stderr)
assert 'PROOF OK' in proof.stdout, proof.stdout
print('OK Bend domain proof with warehouse laws: PROOF.bend')

# ---------------------------------------------------------------------------
# 2. Direct law checks: accepted and refused cases for every new law.
# ---------------------------------------------------------------------------
law_cases = [
    # Item catalogue.
    ('warehouse_item_ok', [('u32', 3), ('u32', 5), ('u32', 1000),
                          ('u32', 1500), ('u32', 500), ('u32', 0),
                          ('u32', 0), ('u32', 100), ('u32', 50),
                          ('u32', 7)], True),
    ('warehouse_item_ok', [('u32', 1), ('u32', 1), ('u32', 100000000),
                          ('u32', 100000000), ('u32', 1000000000),
                          ('u32', 1), ('u32', 1), ('u32', 1000000000),
                          ('u32', 1000000000), ('u32', 365)], True),
    ('warehouse_item_ok', [('u32', 0), ('u32', 5), ('u32', 1000),
                          ('u32', 1500), ('u32', 500), ('u32', 0),
                          ('u32', 0), ('u32', 100), ('u32', 50),
                          ('u32', 7)], False),
    ('warehouse_item_ok', [('u32', 3), ('u32', 0), ('u32', 1000),
                          ('u32', 1500), ('u32', 500), ('u32', 0),
                          ('u32', 0), ('u32', 100), ('u32', 50),
                          ('u32', 7)], False),
    ('warehouse_item_ok', [('u32', 3), ('u32', 5), ('u32', 100000001),
                          ('u32', 1500), ('u32', 500), ('u32', 0),
                          ('u32', 0), ('u32', 100), ('u32', 50),
                          ('u32', 7)], False),
    ('warehouse_item_ok', [('u32', 3), ('u32', 5), ('u32', 1000),
                          ('u32', 100000001), ('u32', 500), ('u32', 0),
                          ('u32', 0), ('u32', 100), ('u32', 50),
                          ('u32', 7)], False),
    ('warehouse_item_ok', [('u32', 3), ('u32', 5), ('u32', 1000),
                          ('u32', 1500), ('u32', 1000000001), ('u32', 0),
                          ('u32', 0), ('u32', 100), ('u32', 50),
                          ('u32', 7)], False),
    ('warehouse_item_ok', [('u32', 3), ('u32', 5), ('u32', 1000),
                          ('u32', 1500), ('u32', 500), ('u32', 2),
                          ('u32', 0), ('u32', 100), ('u32', 50),
                          ('u32', 7)], False),
    ('warehouse_item_ok', [('u32', 3), ('u32', 5), ('u32', 1000),
                          ('u32', 1500), ('u32', 500), ('u32', 0),
                          ('u32', 2), ('u32', 100), ('u32', 50),
                          ('u32', 7)], False),
    ('warehouse_item_ok', [('u32', 3), ('u32', 5), ('u32', 1000),
                          ('u32', 1500), ('u32', 500), ('u32', 0),
                          ('u32', 0), ('u32', 1000000001), ('u32', 50),
                          ('u32', 7)], False),
    ('warehouse_item_ok', [('u32', 3), ('u32', 5), ('u32', 1000),
                          ('u32', 1500), ('u32', 500), ('u32', 0),
                          ('u32', 0), ('u32', 100), ('u32', 1000000001),
                          ('u32', 7)], False),
    ('warehouse_item_ok', [('u32', 3), ('u32', 5), ('u32', 1000),
                          ('u32', 1500), ('u32', 500), ('u32', 0),
                          ('u32', 0), ('u32', 100), ('u32', 50),
                          ('u32', 366)], False),
    # Warehouse and location.
    ('warehouse_ok', [('u32', 3), ('u32', 5)], True),
    ('warehouse_ok', [('u32', 0), ('u32', 5)], False),
    ('warehouse_ok', [('u32', 3), ('u32', 0)], False),
    ('warehouse_location_ok', [('u32', 1), ('u32', 3), ('u32', 5)], True),
    ('warehouse_location_ok', [('u32', 0), ('u32', 3), ('u32', 5)], False),
    ('warehouse_location_ok', [('u32', 1), ('u32', 0), ('u32', 5)], False),
    ('warehouse_location_ok', [('u32', 1), ('u32', 3), ('u32', 0)], False),
    # Partners.
    ('warehouse_partner_ok', [('u32', 2), ('u32', 4)], True),
    ('warehouse_partner_ok', [('u32', 0), ('u32', 4)], False),
    ('warehouse_partner_ok', [('u32', 2), ('u32', 0)], False),
    # Stock adjustments.
    ('warehouse_stock_ok', [('u32', 100), ('u32', 0)], True),
    ('warehouse_stock_ok', [('u32', 1000000000), ('u32', 3)], True),
    ('warehouse_stock_ok', [('u32', 0), ('u32', 0)], False),
    ('warehouse_stock_ok', [('u32', 1000000001), ('u32', 0)], False),
    ('warehouse_stock_ok', [('u32', 100), ('u32', 4)], False),
    # Purchase orders.
    ('purchase_order_ok', [('u32', 1), ('u32', 2), ('u32', 3),
                          ('u32', 10), ('u32', 1000), ('u32', 10000)], True),
    ('purchase_order_ok', [('u32', 1), ('u32', 2), ('u32', 3),
                          ('u32', 40000), ('u32', 100000),
                          ('u32', 4000000000)], True),
    ('purchase_order_ok', [('u32', 0), ('u32', 2), ('u32', 3),
                          ('u32', 10), ('u32', 1000), ('u32', 10000)], False),
    ('purchase_order_ok', [('u32', 1), ('u32', 0), ('u32', 3),
                          ('u32', 10), ('u32', 1000), ('u32', 10000)], False),
    ('purchase_order_ok', [('u32', 1), ('u32', 2), ('u32', 0),
                          ('u32', 10), ('u32', 1000), ('u32', 10000)], False),
    ('purchase_order_ok', [('u32', 1), ('u32', 2), ('u32', 3),
                          ('u32', 0), ('u32', 1000), ('u32', 0)], False),
    ('purchase_order_ok', [('u32', 1), ('u32', 2), ('u32', 3),
                          ('u32', 40001), ('u32', 100000),
                          ('u32', 4000000000)], False),
    ('purchase_order_ok', [('u32', 1), ('u32', 2), ('u32', 3),
                          ('u32', 10), ('u32', 100001), ('u32', 1000000)],
     False),
    ('purchase_order_ok', [('u32', 1), ('u32', 2), ('u32', 3),
                          ('u32', 10), ('u32', 1000), ('u32', 9999)], False),
    # Sales orders.
    ('sales_order_ok', [('u32', 1), ('u32', 2), ('u32', 3),
                       ('u32', 10), ('u32', 1000), ('u32', 10000)], True),
    ('sales_order_ok', [('u32', 1), ('u32', 2), ('u32', 3),
                       ('u32', 40000), ('u32', 100000),
                       ('u32', 4000000000)], True),
    ('sales_order_ok', [('u32', 0), ('u32', 2), ('u32', 3),
                       ('u32', 10), ('u32', 1000), ('u32', 10000)], False),
    ('sales_order_ok', [('u32', 1), ('u32', 0), ('u32', 3),
                       ('u32', 10), ('u32', 1000), ('u32', 10000)], False),
    ('sales_order_ok', [('u32', 1), ('u32', 2), ('u32', 0),
                       ('u32', 10), ('u32', 1000), ('u32', 10000)], False),
    ('sales_order_ok', [('u32', 1), ('u32', 2), ('u32', 3),
                       ('u32', 0), ('u32', 1000), ('u32', 0)], False),
    ('sales_order_ok', [('u32', 1), ('u32', 2), ('u32', 3),
                       ('u32', 40001), ('u32', 100000),
                       ('u32', 4000000000)], False),
    ('sales_order_ok', [('u32', 1), ('u32', 2), ('u32', 3),
                       ('u32', 10), ('u32', 100001), ('u32', 1000000)],
     False),
    ('sales_order_ok', [('u32', 1), ('u32', 2), ('u32', 3),
                       ('u32', 10), ('u32', 1000), ('u32', 9999)], False),
    # Shipments and transitions.
    ('shipment_ok', [('u32', 1), ('u32', 2), ('u32', 0)], True),
    ('shipment_ok', [('u32', 1), ('u32', 2), ('u32', 3)], True),
    ('shipment_ok', [('u32', 0), ('u32', 2), ('u32', 0)], False),
    ('shipment_ok', [('u32', 1), ('u32', 0), ('u32', 0)], False),
    ('shipment_ok', [('u32', 1), ('u32', 2), ('u32', 4)], False),
    ('shipment_transition_ok', [('u32', 0), ('u32', 1)], True),
    ('shipment_transition_ok', [('u32', 0), ('u32', 3)], True),
    ('shipment_transition_ok', [('u32', 1), ('u32', 2)], True),
    ('shipment_transition_ok', [('u32', 1), ('u32', 3)], True),
    ('shipment_transition_ok', [('u32', 2), ('u32', 2)], True),
    ('shipment_transition_ok', [('u32', 3), ('u32', 3)], True),
    ('shipment_transition_ok', [('u32', 0), ('u32', 0)], False),
    ('shipment_transition_ok', [('u32', 0), ('u32', 2)], False),
    ('shipment_transition_ok', [('u32', 1), ('u32', 0)], False),
    ('shipment_transition_ok', [('u32', 1), ('u32', 1)], False),
    ('shipment_transition_ok', [('u32', 2), ('u32', 0)], False),
    ('shipment_transition_ok', [('u32', 2), ('u32', 3)], False),
    ('shipment_transition_ok', [('u32', 3), ('u32', 1)], False),
    ('shipment_transition_ok', [('u32', 4), ('u32', 4)], False),
    # Stock movement.
    ('warehouse_move_ok', [('u32', 1), ('u32', 2), ('u32', 100)], True),
    ('warehouse_move_ok', [('u32', 1), ('u32', 2), ('u32', 1000000000)],
     True),
    ('warehouse_move_ok', [('u32', 0), ('u32', 2), ('u32', 100)], False),
    ('warehouse_move_ok', [('u32', 1), ('u32', 0), ('u32', 100)], False),
    ('warehouse_move_ok', [('u32', 1), ('u32', 2), ('u32', 0)], False),
    ('warehouse_move_ok', [('u32', 1), ('u32', 2), ('u32', 1000000001)],
     False),
    # Receipts.
    ('warehouse_receipt_ok', [('u32', 1), ('u32', 2), ('u32', 100),
                             ('u32', 0)], True),
    ('warehouse_receipt_ok', [('u32', 1), ('u32', 2), ('u32', 1000000000),
                             ('u32', 100000000)], True),
    ('warehouse_receipt_ok', [('u32', 0), ('u32', 2), ('u32', 100),
                             ('u32', 1000)], False),
    ('warehouse_receipt_ok', [('u32', 1), ('u32', 0), ('u32', 100),
                             ('u32', 1000)], False),
    ('warehouse_receipt_ok', [('u32', 1), ('u32', 2), ('u32', 0),
                             ('u32', 1000)], False),
    ('warehouse_receipt_ok', [('u32', 1), ('u32', 2), ('u32', 1000000001),
                             ('u32', 1000)], False),
    ('warehouse_receipt_ok', [('u32', 1), ('u32', 2), ('u32', 100),
                             ('u32', 100000001)], False),
    # Issues.
    ('warehouse_issue_ok', [('u32', 1), ('u32', 2), ('u32', 1000),
                           ('u32', 200), ('u32', 300)], True),
    ('warehouse_issue_ok', [('u32', 1), ('u32', 2), ('u32', 1000000000),
                           ('u32', 0), ('u32', 1000000000)], True),
    ('warehouse_issue_ok', [('u32', 0), ('u32', 2), ('u32', 1000),
                           ('u32', 200), ('u32', 300)], False),
    ('warehouse_issue_ok', [('u32', 1), ('u32', 0), ('u32', 1000),
                           ('u32', 200), ('u32', 300)], False),
    ('warehouse_issue_ok', [('u32', 1), ('u32', 2), ('u32', 1000),
                           ('u32', 200), ('u32', 0)], False),
    ('warehouse_issue_ok', [('u32', 1), ('u32', 2), ('u32', 1000),
                           ('u32', 200), ('u32', 1000000001)], False),
    ('warehouse_issue_ok', [('u32', 1), ('u32', 2), ('u32', 1000000001),
                           ('u32', 200), ('u32', 300)], False),
    ('warehouse_issue_ok', [('u32', 1), ('u32', 2), ('u32', 1000),
                           ('u32', 1001), ('u32', 100)], False),
    ('warehouse_issue_ok', [('u32', 1), ('u32', 2), ('u32', 1000),
                           ('u32', 600), ('u32', 500)], False),
    # Reserves.
    ('warehouse_reserve_ok', [('u32', 1), ('u32', 2), ('u32', 1000),
                             ('u32', 200), ('u32', 300)], True),
    ('warehouse_reserve_ok', [('u32', 1), ('u32', 2), ('u32', 1000000000),
                             ('u32', 0), ('u32', 1000000000)], True),
    ('warehouse_reserve_ok', [('u32', 0), ('u32', 2), ('u32', 1000),
                             ('u32', 200), ('u32', 300)], False),
    ('warehouse_reserve_ok', [('u32', 1), ('u32', 0), ('u32', 1000),
                             ('u32', 200), ('u32', 300)], False),
    ('warehouse_reserve_ok', [('u32', 1), ('u32', 2), ('u32', 1000),
                             ('u32', 200), ('u32', 0)], False),
    ('warehouse_reserve_ok', [('u32', 1), ('u32', 2), ('u32', 1000),
                             ('u32', 200), ('u32', 1000000001)], False),
    ('warehouse_reserve_ok', [('u32', 1), ('u32', 2), ('u32', 1000000001),
                             ('u32', 200), ('u32', 300)], False),
    ('warehouse_reserve_ok', [('u32', 1), ('u32', 2), ('u32', 1000),
                             ('u32', 1001), ('u32', 100)], False),
    ('warehouse_reserve_ok', [('u32', 1), ('u32', 2), ('u32', 1000),
                             ('u32', 600), ('u32', 500)], False),
    # Releases.
    ('warehouse_release_ok', [('bool', True), ('u32', 100), ('u32', 500)],
     True),
    ('warehouse_release_ok', [('bool', True), ('u32', 500), ('u32', 500)],
     True),
    ('warehouse_release_ok', [('bool', False), ('u32', 100), ('u32', 500)],
     False),
    ('warehouse_release_ok', [('bool', True), ('u32', 0), ('u32', 500)],
     False),
    ('warehouse_release_ok', [('bool', True), ('u32', 1000000001),
                             ('u32', 1000000000)], False),
    ('warehouse_release_ok', [('bool', True), ('u32', 100),
                             ('u32', 1000000001)], False),
    ('warehouse_release_ok', [('bool', True), ('u32', 600), ('u32', 500)],
     False),
    # Batches.
    ('warehouse_batch_ok', [('u32', 100), ('u32', 500)], True),
    ('warehouse_batch_ok', [('u32', 1000000000), ('u32', 1000000000)],
     True),
    ('warehouse_batch_ok', [('u32', 0), ('u32', 500)], False),
    ('warehouse_batch_ok', [('u32', 1000000001), ('u32', 1000000000)],
     False),
    ('warehouse_batch_ok', [('u32', 100), ('u32', 1000000001)], False),
    ('warehouse_batch_ok', [('u32', 600), ('u32', 500)], False),
    ('warehouse_batch_status_ok', [('u32', 1), ('u32', 0)], True),
    ('warehouse_batch_status_ok', [('u32', 1), ('u32', 2)], True),
    ('warehouse_batch_status_ok', [('u32', 0), ('u32', 0)], False),
    ('warehouse_batch_status_ok', [('u32', 1), ('u32', 3)], False),
    # Transfers and their transitions.
    ('warehouse_transfer_ok', [('u32', 1), ('u32', 2), ('u32', 100)],
     True),
    ('warehouse_transfer_ok', [('u32', 1), ('u32', 2), ('u32', 1000000000)],
     True),
    ('warehouse_transfer_ok', [('u32', 0), ('u32', 2), ('u32', 100)], False),
    ('warehouse_transfer_ok', [('u32', 1), ('u32', 0), ('u32', 100)], False),
    ('warehouse_transfer_ok', [('u32', 1), ('u32', 1), ('u32', 100)], False),
    ('warehouse_transfer_ok', [('u32', 1), ('u32', 2), ('u32', 0)], False),
    ('warehouse_transfer_ok', [('u32', 1), ('u32', 2), ('u32', 1000000001)],
     False),
    ('warehouse_transfer_transition_ok', [('u32', 0), ('u32', 1)], True),
    ('warehouse_transfer_transition_ok', [('u32', 0), ('u32', 3)], True),
    ('warehouse_transfer_transition_ok', [('u32', 1), ('u32', 2)], True),
    ('warehouse_transfer_transition_ok', [('u32', 0), ('u32', 0)], False),
    ('warehouse_transfer_transition_ok', [('u32', 0), ('u32', 2)], False),
    ('warehouse_transfer_transition_ok', [('u32', 1), ('u32', 0)], False),
    ('warehouse_transfer_transition_ok', [('u32', 1), ('u32', 1)], False),
    ('warehouse_transfer_transition_ok', [('u32', 1), ('u32', 3)], False),
    ('warehouse_transfer_transition_ok', [('u32', 2), ('u32', 2)], False),
    ('warehouse_transfer_transition_ok', [('u32', 3), ('u32', 3)], False),
    ('warehouse_transfer_transition_ok', [('u32', 4), ('u32', 4)], False),
    # Stocktakes.
    ('warehouse_stocktake_ok', [('u32', 1), ('u32', 3)], True),
    ('warehouse_stocktake_ok', [('u32', 0), ('u32', 3)], False),
    ('warehouse_stocktake_ok', [('u32', 1), ('u32', 0)], False),
    ('warehouse_stocktake_line_ok', [('u32', 1), ('u32', 0)], True),
    ('warehouse_stocktake_line_ok', [('u32', 1), ('u32', 1000000000)],
     True),
    ('warehouse_stocktake_line_ok', [('u32', 0), ('u32', 500)], False),
    ('warehouse_stocktake_line_ok', [('u32', 1), ('u32', 1000000001)],
     False),
    ('warehouse_stocktake_transition_ok', [('u32', 0), ('u32', 1)], True),
    ('warehouse_stocktake_transition_ok', [('u32', 1), ('u32', 1)], True),
    ('warehouse_stocktake_transition_ok', [('u32', 1), ('u32', 2)], True),
    ('warehouse_stocktake_transition_ok', [('u32', 0), ('u32', 0)], False),
    ('warehouse_stocktake_transition_ok', [('u32', 0), ('u32', 2)], False),
    ('warehouse_stocktake_transition_ok', [('u32', 1), ('u32', 0)], False),
    ('warehouse_stocktake_transition_ok', [('u32', 2), ('u32', 0)], False),
    ('warehouse_stocktake_transition_ok', [('u32', 2), ('u32', 2)], False),
    ('warehouse_stocktake_transition_ok', [('u32', 3), ('u32', 3)], False),
    ('warehouse_stocktake_approve_ok', [('u32', 1000), ('u32', 500),
                                       ('u32', 500)], True),
    ('warehouse_stocktake_approve_ok', [('u32', 1000000000),
                                       ('u32', 1000000000),
                                       ('u32', 1000000000)], True),
    ('warehouse_stocktake_approve_ok', [('u32', 1000000001), ('u32', 0),
                                       ('u32', 800)], False),
    ('warehouse_stocktake_approve_ok', [('u32', 1000), ('u32', 1000000001),
                                       ('u32', 1000000001)], False),
    ('warehouse_stocktake_approve_ok', [('u32', 1000), ('u32', 0),
                                       ('u32', 1000000001)], False),
    ('warehouse_stocktake_approve_ok', [('u32', 100), ('u32', 200),
                                       ('u32', 300)], False),
    ('warehouse_stocktake_approve_ok', [('u32', 500), ('u32', 300),
                                       ('u32', 200)], False),
    # Returns.
    ('warehouse_return_ok', [('u32', 1), ('u32', 2), ('u32', 100),
                            ('u32', 0)], True),
    ('warehouse_return_ok', [('u32', 1), ('u32', 2), ('u32', 100),
                            ('u32', 1)], True),
    ('warehouse_return_ok', [('u32', 0), ('u32', 2), ('u32', 100),
                            ('u32', 0)], False),
    ('warehouse_return_ok', [('u32', 1), ('u32', 0), ('u32', 100),
                            ('u32', 0)], False),
    ('warehouse_return_ok', [('u32', 1), ('u32', 2), ('u32', 0),
                            ('u32', 0)], False),
    ('warehouse_return_ok', [('u32', 1), ('u32', 2), ('u32', 1000000001),
                            ('u32', 0)], False),
    ('warehouse_return_ok', [('u32', 1), ('u32', 2), ('u32', 100),
                            ('u32', 2)], False),
    # Valuation (rounded-average tolerance).
    ('warehouse_valuation_ok', [('u32', 1500), ('u32', 1333),
                              ('u32', 20000)], True),
    ('warehouse_valuation_ok', [('u32', 400), ('u32', 1864),
                              ('u32', 7455)], True),
    ('warehouse_valuation_ok', [('u32', 600), ('u32', 1067),
                              ('u32', 6400)], True),
    ('warehouse_valuation_ok', [('u32', 100), ('u32', 0), ('u32', 0)], True),
    ('warehouse_valuation_ok', [('u32', 50000), ('u32', 100),
                              ('u32', 50000)], True),
    ('warehouse_valuation_ok', [('u32', 100), ('u32', 200000),
                              ('u32', 200000)], True),
    ('warehouse_valuation_ok', [('u32', 1000000), ('u32', 100000),
                              ('u32', 1000000000)], True),
    ('warehouse_valuation_ok', [('u32', 1000000000), ('u32', 0),
                              ('u32', 0)], True),
    ('warehouse_valuation_ok', [('u32', 0), ('u32', 1333), ('u32', 0)],
     False),
    ('warehouse_valuation_ok', [('u32', 1000000001), ('u32', 1333),
                              ('u32', 0)], False),
    ('warehouse_valuation_ok', [('u32', 1500), ('u32', 100000001),
                              ('u32', 20000)], False),
    ('warehouse_valuation_ok', [('u32', 1500), ('u32', 1333),
                              ('u32', 4000000001)], False),
    ('warehouse_valuation_ok', [('u32', 1500), ('u32', 1333),
                              ('u32', 40000000)], False),
    ('warehouse_valuation_ok', [('u32', 1500), ('u32', 1333),
                              ('u32', 10000)], False),
    ('warehouse_valuation_ok', [('u32', 100), ('u32', 100), ('u32', 0)],
     False),
    ('warehouse_valuation_ok', [('u32', 100), ('u32', 1), ('u32', 100)],
     False),
    # UOM conversions.
    ('warehouse_uom_ok', [('u32', 1), ('u32', 1), ('u32', 1), ('u32', 1)],
     True),
    ('warehouse_uom_ok', [('u32', 1), ('u32', 3), ('u32', 2), ('u32', 1000000)],
     True),
    ('warehouse_uom_ok', [('u32', 0), ('u32', 1), ('u32', 1), ('u32', 1)],
     False),
    ('warehouse_uom_ok', [('u32', 1), ('u32', 0), ('u32', 1), ('u32', 1)],
     False),
    ('warehouse_uom_ok', [('u32', 1), ('u32', 1), ('u32', 0), ('u32', 1)],
     False),
    ('warehouse_uom_ok', [('u32', 1), ('u32', 1), ('u32', 1), ('u32', 0)],
     False),
    ('warehouse_uom_ok', [('u32', 1), ('u32', 1), ('u32', 1),
                        ('u32', 1000001)], False),
    # Optional and required references.
    ('warehouse_optional_id_ok', [('u32', 0)], True),
    ('warehouse_optional_id_ok', [('u32', 1000000000)], True),
    ('warehouse_optional_id_ok', [('u32', 1000000001)], False),
    ('warehouse_reference_ok', [('u32', 1)], True),
    ('warehouse_reference_ok', [('u32', 1000000000)], True),
    ('warehouse_reference_ok', [('u32', 0)], False),
    ('warehouse_reference_ok', [('u32', 1000000001)], False),
    # Page widget layout.
    ('page_widget_ok', [('u32', 0), ('u32', 1), ('u32', 1)], True),
    ('page_widget_ok', [('u32', 2), ('u32', 6), ('u32', 10)], True),
    ('page_widget_ok', [('u32', 5), ('u32', 12), ('u32', 5)], True),
    ('page_widget_ok', [('u32', 6), ('u32', 6), ('u32', 5)], False),
    ('page_widget_ok', [('u32', 0), ('u32', 0), ('u32', 5)], False),
    ('page_widget_ok', [('u32', 0), ('u32', 13), ('u32', 5)], False),
    ('page_widget_ok', [('u32', 0), ('u32', 6), ('u32', 0)], False),
]
for law, args, expected in law_cases:
    observed = qf_bend.check_law(law, args)
    assert observed is expected, (law, args, observed, expected)
print(f'OK {len(law_cases)} warehouse/page-widget law checks match proof outcomes')

# ---------------------------------------------------------------------------
# 3. Existing command law registry is untouched and still enforced.
# ---------------------------------------------------------------------------
assert len(qf_bend.COMMAND_LAWS) == 83, len(qf_bend.COMMAND_LAWS)
assert 'warehouse.item.create' not in qf_bend.COMMAND_LAWS
assert 'warehouse.shipment.status' not in qf_bend.COMMAND_LAWS
status = qf_bend.status()
assert status['commands'] == 83 and status['available'] is True
assert status['modules']['warehouse'] == str(BEND_DIR / 'laws' / 'warehouse.bend')
for name, payload in [
    ('billing.deposit.receive', {'patient_id': 1, 'amount': 7}),
    ('workflow.task.complete', {'task_id': 1, 'status': 'completed'}),
    ('pharmacy.stock.adjust', {'stock_id': 1, 'delta': 5,
                               'resulting_stock': 50, 'kind': 'adjust'}),
]:
    result = qf_bend.validate_command(name, payload)
    assert result['ok'] is True and result['law'] == qf_bend.law_for(name)
for name, payload in [
    ('workflow.task.complete', {'task_id': 1, 'status': 5}),
    ('pharmacy.dispense', {'quantity': 9, 'remaining': 4, 'available': 10}),
    ('billing.deposit.refund', {'patient_id': 1, 'amount': 101,
                               'balance': 100}),
]:
    try:
        qf_bend.validate_command(name, payload)
    except qf_bend.BendError:
        continue
    raise AssertionError(f'Bend accepted unsafe payload for {name}: {payload}')
print('OK existing 83-command law registry and validation are unaffected')

# ---------------------------------------------------------------------------
# 4. Warehouse YAML guards are wired and their expressions match the laws.
# ---------------------------------------------------------------------------
global_path = ROOT / 'examples' / 'warehouse_erp' / 'pages' / '_global.yaml'
document = yaml.safe_load(global_path.read_text(encoding='utf-8')) or {}
commands = document.get('commands') or {}
guarded = {
    'warehouse.item.create': ('warehouse_item_ok', 10),
    'warehouse.item.update': ('warehouse_item_ok', 10),
    'warehouse.create': ('warehouse_ok', 2),
    'warehouse.location.create': ('warehouse_location_ok', 3),
    'warehouse.supplier.create': ('warehouse_partner_ok', 2),
    'warehouse.customer.create': ('warehouse_partner_ok', 2),
    'warehouse.stock.adjust': ('warehouse_stock_ok', 2),
    'warehouse.purchase_order.create': ('purchase_order_ok', 6),
    'warehouse.sales_order.create': ('sales_order_ok', 6),
    'warehouse.shipment.create': ('shipment_ok', 3),
    'warehouse.shipment.status': ('shipment_ok', 3),
    'warehouse.stock.receive': ('warehouse_receipt_ok', 4),
    'warehouse.stock.issue': ('warehouse_move_ok', 3),
    'warehouse.stock.reserve': ('warehouse_move_ok', 3),
    'warehouse.stock.release': ('warehouse_reference_ok', 1),
    'warehouse.transfer.create': ('warehouse_transfer_ok', 3),
    'warehouse.transfer.ship': ('warehouse_reference_ok', 1),
    'warehouse.transfer.receive': ('warehouse_reference_ok', 1),
    'warehouse.stocktake.create': ('warehouse_stocktake_ok', 2),
    'warehouse.stocktake.count': ('warehouse_stocktake_line_ok', 2),
    'warehouse.stocktake.approve': ('warehouse_reference_ok', 1),
    'warehouse.return.create': ('warehouse_return_ok', 4),
    'warehouse.batch.status': ('warehouse_batch_status_ok', 2),
    'warehouse.reorder.generate': ('warehouse_optional_id_ok', 1),
    'warehouse.uom_conversion.create': ('warehouse_uom_ok', 4),
}
for name, (law, arity) in guarded.items():
    spec = commands.get(name)
    assert spec, f'missing warehouse command {name}'
    assert spec.get('law') == law, (name, spec.get('law'), law)
    assert spec.get('law_args') and len(spec['law_args']) == arity, (
        name, spec.get('law_args'))
    assert spec.get('law_message'), name


def guard_args(name, payload):
    spec = commands[name]
    args = []
    for item in spec['law_args']:
        kind = item.get('type') or 'u32'
        raw = item.get('value')
        if isinstance(raw, dict) and 'source' in raw:
            args.append((kind, 'source'))
        elif isinstance(raw, dict) and 'expr' in raw:
            args.append((kind, safe_eval(raw['expr'], {'data': payload,
                                                       'params': payload,
                                                       'context': {}})))
        else:
            args.append((kind, raw))
    return args


def guard_ok(name, payload):
    args = guard_args(name, payload)
    if any(value == 'source' for _, value in args):
        return None
    return qf_bend.check_law(commands[name]['law'], args)


item_payload = {
    'sku': 'SKU-1', 'name': 'Widget', 'unit_cost': '10',
    'sale_price': '15', 'reorder_level': '5',
    'costing_method': 'fifo', 'reorder_policy': 'reorder_point',
    'reorder_quantity': '10', 'safety_stock': '5', 'lead_time_days': '7'}
assert guard_ok('warehouse.item.create', item_payload) is True
assert guard_ok('warehouse.item.create', {
    **item_payload, 'sku': '   '}) is False
assert guard_ok('warehouse.item.create', {
    **item_payload, 'name': '   '}) is False
assert guard_ok('warehouse.item.create', {
    **item_payload, 'unit_cost': '1000001'}) is False
assert guard_ok('warehouse.item.create', {
    **item_payload, 'sale_price': '1000001'}) is False
assert guard_ok('warehouse.item.create', {
    **item_payload, 'reorder_level': '10000001'}) is False
assert guard_ok('warehouse.item.create', {
    **item_payload, 'costing_method': 'lifo'}) is False
assert guard_ok('warehouse.item.create', {
    **item_payload, 'costing_method': 'weighted_average'}) is True
assert guard_ok('warehouse.item.create', {
    **item_payload, 'reorder_policy': 'bogus'}) is False
assert guard_ok('warehouse.item.create', {
    **item_payload, 'reorder_policy': 'min_max'}) is True
assert guard_ok('warehouse.item.create', {
    **item_payload, 'reorder_quantity': '10000001'}) is False
assert guard_ok('warehouse.item.create', {
    **item_payload, 'safety_stock': '10000001'}) is False
assert guard_ok('warehouse.item.create', {
    **item_payload, 'lead_time_days': '366'}) is False
assert guard_ok('warehouse.item.update', item_payload) is True
assert guard_ok('warehouse.item.update', {
    **item_payload, 'costing_method': 'lifo'}) is False
assert guard_ok('warehouse.item.update', {
    **item_payload, 'lead_time_days': '366'}) is False
assert guard_ok('warehouse.create', {'code': 'WH1', 'name': 'Main'}) is True
assert guard_ok('warehouse.create', {'code': '', 'name': 'Main'}) is False
assert guard_ok('warehouse.location.create', {
    'warehouse_id': '1', 'code': 'A1', 'name': 'Aisle A'}) is True
assert guard_ok('warehouse.location.create', {
    'warehouse_id': '0', 'code': 'A1', 'name': 'Aisle A'}) is False
assert guard_ok('warehouse.supplier.create', {
    'code': 'SUP1', 'name': 'ACME'}) is True
assert guard_ok('warehouse.customer.create', {
    'code': '', 'name': 'ACME'}) is False
assert guard_ok('warehouse.stock.adjust', {
    'quantity': '25', 'movement_type': 'receipt'}) is True
assert guard_ok('warehouse.stock.adjust', {
    'quantity': '5', 'movement_type': 'adjustment'}) is True
assert guard_ok('warehouse.stock.adjust', {
    'quantity': '0', 'movement_type': 'receipt'}) is False
assert guard_ok('warehouse.stock.adjust', {
    'quantity': '5', 'movement_type': 'teleport'}) is False
assert guard_ok('warehouse.purchase_order.create', {
    'supplier_id': '1', 'warehouse_id': '1', 'item_id': '1',
    'quantity': '10', 'unit_cost': '10'}) is True
assert guard_ok('warehouse.purchase_order.create', {
    'supplier_id': '1', 'warehouse_id': '1', 'item_id': '1',
    'quantity': '0', 'unit_cost': '10'}) is False
assert guard_ok('warehouse.purchase_order.create', {
    'supplier_id': '1', 'warehouse_id': '1', 'item_id': '1',
    'quantity': '10', 'unit_cost': '1000.01'}) is False
assert guard_ok('warehouse.sales_order.create', {
    'customer_id': '1', 'warehouse_id': '1', 'item_id': '1',
    'quantity': '3', 'unit_price': '20'}) is True
assert guard_ok('warehouse.sales_order.create', {
    'customer_id': '1', 'warehouse_id': '1', 'item_id': '1',
    'quantity': '40001', 'unit_price': '20'}) is False
assert guard_ok('warehouse.shipment.create', {
    'sales_order_id': '1', 'warehouse_id': '1'}) is True
assert guard_ok('warehouse.shipment.create', {
    'sales_order_id': '0', 'warehouse_id': '1'}) is False
assert guard_args('warehouse.shipment.status', {'shipment_id': '1',
                                                'status': 'shipped'}) == [
    ('u32', 'source'), ('u32', 'source'), ('u32', 1)]
assert guard_args('warehouse.shipment.status', {'shipment_id': '1',
                                                'status': 'bogus'})[-1] == (
    'u32', 4)
print(f'OK {len(guarded)} warehouse commands are guarded by matching Bend laws')

print('BEND WAREHOUSE LAWS PASSED')
