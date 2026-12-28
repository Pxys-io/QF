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
            'sales_order_ok', 'shipment_ok', 'shipment_transition_ok'):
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
                          ('u32', 1500), ('u32', 500)], True),
    ('warehouse_item_ok', [('u32', 3), ('u32', 5), ('u32', 100000000),
                          ('u32', 100000000), ('u32', 1000000000)], True),
    ('warehouse_item_ok', [('u32', 0), ('u32', 5), ('u32', 1000),
                          ('u32', 1500), ('u32', 500)], False),
    ('warehouse_item_ok', [('u32', 3), ('u32', 0), ('u32', 1000),
                          ('u32', 1500), ('u32', 500)], False),
    ('warehouse_item_ok', [('u32', 3), ('u32', 5), ('u32', 100000001),
                          ('u32', 1500), ('u32', 500)], False),
    ('warehouse_item_ok', [('u32', 3), ('u32', 5), ('u32', 1000),
                          ('u32', 100000001), ('u32', 500)], False),
    ('warehouse_item_ok', [('u32', 3), ('u32', 5), ('u32', 1000),
                          ('u32', 1500), ('u32', 1000000001)], False),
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
    ('warehouse_stock_ok', [('u32', 1000000000), ('u32', 2)], True),
    ('warehouse_stock_ok', [('u32', 0), ('u32', 0)], False),
    ('warehouse_stock_ok', [('u32', 1000000001), ('u32', 0)], False),
    ('warehouse_stock_ok', [('u32', 100), ('u32', 3)], False),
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
    # Page widget layout.
    ('page_widget_ok', [('u32', 0), ('u32', 1), ('u32', 1)], True),
    ('page_widget_ok', [('u32', 2), ('u32', 6), ('u32', 10)], True),
    ('page_widget_ok', [('u32', 5), ('u32', 12), ('u32', 5)], True),
    ('page_widget_ok', [('u32', 6), ('u32', 6), ('u32', 5)], False),
    ('page_widget_ok', [('u32', 0), ('u32', 0), ('u32', 5)], False),
    ('page_widget_ok', [('u32', 0), ('u32', 13), ('u32', 5)], False),
    ('page_widget_ok', [('u32', 0), ('u32', 6), ('u32', 0)], False),
    # Inventory receive.
    ('inventory_receive_ok', [('u32', 100), ('u32', 0), ('bool', True)], True),
    ('inventory_receive_ok', [('u32', 100000000), ('u32', 100000000),
                              ('bool', True)], True),
    ('inventory_receive_ok', [('u32', 0), ('u32', 100), ('bool', True)], False),
    ('inventory_receive_ok', [('u32', 100000001), ('u32', 100),
                              ('bool', True)], False),
    ('inventory_receive_ok', [('u32', 100), ('u32', 100000001),
                              ('bool', True)], False),
    ('inventory_receive_ok', [('u32', 100), ('u32', 100), ('bool', False)],
     False),
    # Inventory issue.
    ('inventory_issue_ok', [('u32', 1)], True),
    ('inventory_issue_ok', [('u32', 100000000)], True),
    ('inventory_issue_ok', [('u32', 0)], False),
    ('inventory_issue_ok', [('u32', 100000001)], False),
    # Inventory tracking.
    ('inventory_tracking_ok', [('bool', False), ('bool', False),
                              ('bool', False), ('bool', False),
                              ('bool', False), ('bool', False),
                              ('bool', False)], True),
    ('inventory_tracking_ok', [('bool', True), ('bool', True),
                              ('bool', True), ('bool', True),
                              ('bool', True), ('bool', True),
                              ('bool', True)], True),
    ('inventory_tracking_ok', [('bool', True), ('bool', False),
                              ('bool', False), ('bool', False),
                              ('bool', False), ('bool', False),
                              ('bool', False)], False),
    ('inventory_tracking_ok', [('bool', False), ('bool', True),
                              ('bool', True), ('bool', False),
                              ('bool', False), ('bool', False),
                              ('bool', False)], False),
    ('inventory_tracking_ok', [('bool', False), ('bool', False),
                              ('bool', True), ('bool', True),
                              ('bool', False), ('bool', False),
                              ('bool', False)], False),
    ('inventory_tracking_ok', [('bool', False), ('bool', False),
                              ('bool', False), ('bool', False),
                              ('bool', True), ('bool', False),
                              ('bool', False)], False),
    ('inventory_tracking_ok', [('bool', False), ('bool', False),
                              ('bool', False), ('bool', False),
                              ('bool', False), ('bool', True),
                              ('bool', False)], False),
    # Inventory availability.
    ('inventory_available_ok', [('u32', 100), ('u32', 100)], True),
    ('inventory_available_ok', [('u32', 100), ('u32', 200)], True),
    ('inventory_available_ok', [('u32', 0), ('u32', 100)], False),
    ('inventory_available_ok', [('u32', 101), ('u32', 100)], False),
    # Inventory reserve.
    ('inventory_reserve_ok', [('u32', 100), ('u32', 0), ('u32', 50)], True),
    ('inventory_reserve_ok', [('u32', 100), ('u32', 50), ('u32', 50)], True),
    ('inventory_reserve_ok', [('u32', 100), ('u32', 0), ('u32', 0)], False),
    ('inventory_reserve_ok', [('u32', 100000001), ('u32', 0),
                              ('u32', 1)], False),
    ('inventory_reserve_ok', [('u32', 100), ('u32', 80), ('u32', 21)], False),
    # Inventory release.
    ('inventory_release_ok', [('u32', 100), ('u32', 50), ('u32', 50)], True),
    ('inventory_release_ok', [('u32', 100), ('u32', 100), ('u32', 1)], True),
    ('inventory_release_ok', [('u32', 100), ('u32', 50), ('u32', 0)], False),
    ('inventory_release_ok', [('u32', 100), ('u32', 50), ('u32', 51)], False),
    ('inventory_release_ok', [('u32', 50), ('u32', 100), ('u32', 10)], False),
    # Inventory movement.
    ('inventory_movement_ok', [('u32', 100), ('u32', 30), ('u32', 70),
                              ('bool', True)], True),
    ('inventory_movement_ok', [('u32', 70), ('u32', 30), ('u32', 100),
                              ('bool', False)], True),
    ('inventory_movement_ok', [('u32', 100), ('u32', 0), ('u32', 100),
                              ('bool', False)], False),
    ('inventory_movement_ok', [('u32', 100000001), ('u32', 100000001),
                              ('u32', 0), ('bool', True)], False),
    ('inventory_movement_ok', [('u32', 100), ('u32', 30), ('u32', 80),
                              ('bool', True)], False),
    ('inventory_movement_ok', [('u32', 100), ('u32', 30), ('u32', 80),
                              ('bool', False)], False),
    # Inventory batch remaining.
    ('inventory_batch_remaining_ok', [('u32', 100), ('u32', 60),
                                      ('u32', 60)], True),
    ('inventory_batch_remaining_ok', [('u32', 100000000),
                                      ('u32', 100000000),
                                      ('u32', 0)], True),
    ('inventory_batch_remaining_ok', [('u32', 100), ('u32', 101),
                                      ('u32', 10)], False),
    ('inventory_batch_remaining_ok', [('u32', 100), ('u32', 50),
                                      ('u32', 51)], False),
    ('inventory_batch_remaining_ok', [('u32', 100000001), ('u32', 100),
                                      ('u32', 10)], False),
    # Inventory transfer.
    ('inventory_transfer_ok', [('u32', 100), ('u32', 100), ('u32', 100)],
     True),
    ('inventory_transfer_ok', [('u32', 100), ('u32', 100), ('u32', 0)],
     True),
    ('inventory_transfer_ok', [('u32', 0), ('u32', 0), ('u32', 0)], False),
    ('inventory_transfer_ok', [('u32', 100), ('u32', 101), ('u32', 0)],
     False),
    ('inventory_transfer_ok', [('u32', 100), ('u32', 50), ('u32', 51)],
     False),
    ('inventory_transfer_ok', [('u32', 100), ('u32', 50), ('u32', 10)],
     False),
    # Inventory count.
    ('inventory_count_ok', [('u32', 0), ('bool', True)], True),
    ('inventory_count_ok', [('u32', 100000000), ('bool', True)], True),
    ('inventory_count_ok', [('u32', 100), ('bool', False)], False),
    ('inventory_count_ok', [('u32', 100000001), ('bool', True)], False),
    # Inventory variance.
    ('inventory_variance_ok', [('u32', 100), ('u32', 70), ('u32', 30),
                              ('bool', True)], True),
    ('inventory_variance_ok', [('u32', 70), ('u32', 100), ('u32', 30),
                              ('bool', False)], True),
    ('inventory_variance_ok', [('u32', 100000001), ('u32', 0),
                              ('u32', 100000001), ('bool', True)], False),
    ('inventory_variance_ok', [('u32', 0), ('u32', 100000001),
                              ('u32', 100000001), ('bool', False)], False),
    ('inventory_variance_ok', [('u32', 100), ('u32', 70), ('u32', 40),
                              ('bool', True)], False),
    ('inventory_variance_ok', [('u32', 70), ('u32', 100), ('u32', 40),
                              ('bool', False)], False),
    ('inventory_variance_ok', [('u32', 70), ('u32', 100), ('u32', 30),
                              ('bool', True)], False),
    # Inventory return.
    ('inventory_return_ok', [('u32', 10), ('u32', 0), ('u32', 10),
                            ('bool', False)], True),
    ('inventory_return_ok', [('u32', 10), ('u32', 100), ('u32', 10),
                            ('bool', True)], True),
    ('inventory_return_ok', [('u32', 0), ('u32', 100), ('u32', 0),
                            ('bool', True)], False),
    ('inventory_return_ok', [('u32', 100000001), ('u32', 100000001),
                            ('u32', 0), ('bool', True)], False),
    ('inventory_return_ok', [('u32', 10), ('u32', 100), ('u32', 11),
                            ('bool', True)], False),
    ('inventory_return_ok', [('u32', 10), ('u32', 9), ('u32', 5),
                            ('bool', True)], False),
    # Inventory reorder.
    ('inventory_reorder_ok', [('u32', 10), ('u32', 5), ('u32', 10),
                              ('u32', 20)], True),
    ('inventory_reorder_ok', [('u32', 100000000), ('u32', 100000000),
                              ('u32', 0), ('u32', 1)], True),
    ('inventory_reorder_ok', [('u32', 100000001), ('u32', 0), ('u32', 0),
                              ('u32', 1)], False),
    ('inventory_reorder_ok', [('u32', 10), ('u32', 11), ('u32', 0),
                              ('u32', 1)], False),
    ('inventory_reorder_ok', [('u32', 10), ('u32', 5), ('u32', 4),
                              ('u32', 1)], False),
    ('inventory_reorder_ok', [('u32', 10), ('u32', 5), ('u32', 10),
                              ('u32', 0)], False),
    ('inventory_reorder_ok', [('u32', 10), ('u32', 5), ('u32', 10),
                              ('u32', 100000001)], False),
    # Inventory quarantine.
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 5), ('u32', 0),
                                ('u32', 0)], True),
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 10), ('u32', 0),
                                ('u32', 1)], True),
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 5), ('u32', 0),
                                ('u32', 3)], True),
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 5), ('u32', 1),
                                ('u32', 0)], True),
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 5), ('u32', 1),
                                ('u32', 1)], True),
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 5), ('u32', 1),
                                ('u32', 3)], True),
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 0), ('u32', 2),
                                ('u32', 2)], True),
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 5), ('u32', 3),
                                ('u32', 1)], True),
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 5), ('u32', 3),
                                ('u32', 3)], True),
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 11), ('u32', 0),
                                ('u32', 1)], False),
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 5), ('u32', 0),
                                ('u32', 2)], False),
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 5), ('u32', 1),
                                ('u32', 2)], False),
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 5), ('u32', 2),
                                ('u32', 0)], False),
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 5), ('u32', 2),
                                ('u32', 1)], False),
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 5), ('u32', 2),
                                ('u32', 3)], False),
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 5), ('u32', 3),
                                ('u32', 0)], False),
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 5), ('u32', 3),
                                ('u32', 2)], False),
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 5), ('u32', 4),
                                ('u32', 0)], False),
    ('inventory_quarantine_ok', [('u32', 10), ('u32', 5), ('u32', 0),
                                ('u32', 4)], False),
    # Inventory valuation.
    ('inventory_valuation_ok', [('u32', 100), ('u32', 50), ('u32', 1000),
                                ('u32', 50000)], True),
    ('inventory_valuation_ok', [('u32', 100), ('u32', 1),
                                ('u32', 100000000), ('u32', 100000000)], True),
    ('inventory_valuation_ok', [('u32', 100000000), ('u32', 100000000),
                                ('u32', 1), ('u32', 100000000)], True),
    ('inventory_valuation_ok', [('u32', 100), ('u32', 101), ('u32', 1000),
                                ('u32', 101000)], False),
    ('inventory_valuation_ok', [('u32', 100000001), ('u32', 0),
                                ('u32', 1000), ('u32', 0)], False),
    ('inventory_valuation_ok', [('u32', 100), ('u32', 1),
                                ('u32', 100000001), ('u32', 100000001)], False),
    ('inventory_valuation_ok', [('u32', 100), ('u32', 50), ('u32', 1000),
                                ('u32', 50100)], False),
    # Inventory unit of measure.
    ('inventory_uom_ok', [('u32', 1)], True),
    ('inventory_uom_ok', [('u32', 100000000)], True),
    ('inventory_uom_ok', [('u32', 0)], False),
    ('inventory_uom_ok', [('u32', 100000001)], False),
    # Inventory stocktake create.
    ('inventory_stocktake_create_ok', [('u32', 1), ('u32', 0)], True),
    ('inventory_stocktake_create_ok', [('u32', 5), ('u32', 2)], True),
    ('inventory_stocktake_create_ok', [('u32', 0), ('u32', 0)], False),
    ('inventory_stocktake_create_ok', [('u32', 1), ('u32', 3)], False),
    # Inventory stocktake approve.
    ('inventory_stocktake_approve_ok', [('u32', 1), ('bool', True)], True),
    ('inventory_stocktake_approve_ok', [('u32', 100), ('bool', True)], True),
    ('inventory_stocktake_approve_ok', [('u32', 0), ('bool', True)], False),
    ('inventory_stocktake_approve_ok', [('u32', 1), ('bool', False)], False),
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
    'warehouse.item.create': ('warehouse_item_ok', 5),
    'warehouse.item.update': ('warehouse_item_ok', 5),
    'warehouse.create': ('warehouse_ok', 2),
    'warehouse.location.create': ('warehouse_location_ok', 3),
    'warehouse.supplier.create': ('warehouse_partner_ok', 2),
    'warehouse.customer.create': ('warehouse_partner_ok', 2),
    'warehouse.stock.adjust': ('warehouse_stock_ok', 2),
    'warehouse.purchase_order.create': ('purchase_order_ok', 6),
    'warehouse.sales_order.create': ('sales_order_ok', 6),
    'warehouse.shipment.create': ('shipment_ok', 3),
    'warehouse.shipment.status': ('shipment_ok', 3),
    'warehouse.stock.receive': ('inventory_receive_ok', 3),
    'warehouse.stock.issue': ('inventory_issue_ok', 1),
    'warehouse.stock.reserve': ('inventory_issue_ok', 1),
    'warehouse.stock.release': ('id_ok', 1),
    'warehouse.transfer.create': ('inventory_transfer_ok', 3),
    'warehouse.transfer.receive': ('inventory_transfer_ok', 3),
    'warehouse.stocktake.create': ('inventory_stocktake_create_ok', 2),
    'warehouse.stocktake.count': ('inventory_count_ok', 2),
    'warehouse.stocktake.approve': ('inventory_stocktake_approve_ok', 2),
    'warehouse.return.create': ('inventory_return_ok', 4),
    'warehouse.return.receive': ('inventory_return_ok', 4),
    'warehouse.reorder.generate': ('id_ok', 1),
    'warehouse.stock.quarantine': ('id_ok', 1),
    'warehouse.uom.create': ('inventory_uom_ok', 1),
}
inventory_commands = [
    'warehouse.stock.receive', 'warehouse.stock.issue',
    'warehouse.stock.reserve', 'warehouse.stock.release',
    'warehouse.transfer.create', 'warehouse.transfer.receive',
    'warehouse.stocktake.create', 'warehouse.stocktake.count',
    'warehouse.stocktake.approve', 'warehouse.return.create',
    'warehouse.return.receive', 'warehouse.reorder.generate',
    'warehouse.stock.quarantine', 'warehouse.uom.create',
]
for name in inventory_commands:
    spec = commands.get(name)
    assert spec, f'missing inventory command {name}'
    assert spec.get('required'), name
    assert spec.get('validate'), name
    assert spec.get('steps'), name
    assert spec.get('law') in qf_bend.LAW_MODULE, (name, spec.get('law'))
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


assert guard_ok('warehouse.item.create', {
    'sku': 'SKU-1', 'name': 'Widget', 'unit_cost': '10',
    'sale_price': '15', 'reorder_level': '5'}) is True
assert guard_ok('warehouse.item.create', {
    'sku': '   ', 'name': 'Widget', 'unit_cost': '10'}) is False
assert guard_ok('warehouse.item.create', {
    'sku': 'SKU-1', 'name': 'Widget', 'unit_cost': '1000001'}) is False
assert guard_ok('warehouse.item.update', {
    'sku': 'SKU-1', 'name': 'Widget', 'unit_cost': '10',
    'sale_price': '15', 'reorder_level': '5'}) is True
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
# E2 inventory top-level payload laws refuse negative/zero quantities.
assert guard_ok('warehouse.stock.receive', {
    'quantity': '5', 'unit_cost': '10'}) is True
assert guard_ok('warehouse.stock.receive', {
    'quantity': '-5', 'unit_cost': '10'}) is False
assert guard_ok('warehouse.stock.receive', {
    'quantity': '5', 'unit_cost': '-1'}) is False
assert guard_ok('warehouse.stock.issue', {'quantity': '5'}) is True
assert guard_ok('warehouse.stock.issue', {'quantity': '-4'}) is False
assert guard_ok('warehouse.stock.reserve', {'quantity': '-3'}) is False
assert guard_ok('warehouse.transfer.create', {
    'quantity': '3'}) is True
assert guard_ok('warehouse.transfer.create', {
    'quantity': '0'}) is False
assert guard_ok('warehouse.stocktake.count', {
    'counted_quantity': '0'}) is True
assert guard_ok('warehouse.stocktake.count', {
    'counted_quantity': '-4'}) is False
assert guard_ok('warehouse.return.create', {
    'quantity': '2', 'return_type': 'customer'}) is True
assert guard_ok('warehouse.return.create', {
    'quantity': '-5', 'return_type': 'customer'}) is False
assert guard_ok('warehouse.uom.create', {'factor': '12'}) is True
assert guard_ok('warehouse.uom.create', {'factor': '-2'}) is False
assert guard_ok('warehouse.stocktake.approve', {
    'stocktake_id': '1'}) is True
assert guard_ok('warehouse.stocktake.approve', {
    'stocktake_id': '0'}) is False
def collect_inventory_laws(node, found=None):
    found = found if found is not None else set()
    if isinstance(node, dict):
        for key, value in node.items():
            if (key == 'law' and isinstance(value, str)
                    and value.startswith('inventory_')):
                found.add(value)
            else:
                collect_inventory_laws(value, found)
    elif isinstance(node, list):
        for item in node:
            collect_inventory_laws(item, found)
    return found


inventory_laws = [
    law for law in qf_bend.LAW_MODULE
    if law.startswith('inventory_') and law not in
    {'inventory_ok'}
]
assert len(inventory_laws) >= 18, inventory_laws
referenced_laws = collect_inventory_laws(commands)
missing_laws = sorted(set(inventory_laws) - referenced_laws)
assert not missing_laws, f'inventory laws not referenced in YAML: {missing_laws}'
print(f'OK {len(guarded)} warehouse commands are guarded by matching Bend laws')
print(f'OK all {len(inventory_laws)} E2 inventory laws are referenced by commands/steps')

print('BEND WAREHOUSE LAWS PASSED')
