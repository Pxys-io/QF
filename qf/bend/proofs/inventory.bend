# Proof for the inventory and pharmacy laws.
import Base
import ../laws/inventory.bend as D

def proof() -> Bool:
  checks : List<Bool> = [
    D.dispense_ok(2, 5, 10),
    D.dispense_ok(5, 5, 5),
    Bool.not(D.dispense_ok(0, 5, 10)),
    Bool.not(D.dispense_ok(6, 5, 10)),
    Bool.not(D.dispense_ok(2, 5, 1)),
    D.stock_ok(0),
    D.stock_ok(100),
    D.batch_ok(100, 2027, 2026, 10),
    D.batch_ok(0, 2026, 2026, 0),
    Bool.not(D.batch_ok(100, 2025, 2026, 10)),
    Bool.not(D.batch_ok(100, 2027, 2026, 1000001)),
    D.movement_ok(5, 50, 0),
    D.movement_ok(5, 0, 3),
    Bool.not(D.movement_ok(0, 50, 0)),
    Bool.not(D.movement_ok(5, 50, 4)),
    D.dispense_status_ok(0, 0, 5),
    D.dispense_status_ok(3, 5, 5),
    Bool.not(D.dispense_status_ok(5, 2, 5)),
    Bool.not(D.dispense_status_ok(3, 6, 5)),
    D.administration_ok(1, 2, 0),
    D.administration_ok(2, 2, 3),
    Bool.not(D.administration_ok(0, 2, 0)),
    Bool.not(D.administration_ok(3, 2, 0)),
    Bool.not(D.administration_ok(1, 2, 4)),
    D.medication_stock_ok(0, 0),
    D.medication_stock_ok(100, 10),
    Bool.not(D.medication_stock_ok(100, 1000001)),
    D.prescription_ok(1, 0),
    D.prescription_ok(1000, 365),
    Bool.not(D.prescription_ok(0, 0)),
    Bool.not(D.prescription_ok(1001, 0)),
    Bool.not(D.prescription_ok(1, 366)),
    D.inventory_tracking_ok(5, 3, 2027, 2026, 1, 1, 1),
    D.inventory_tracking_ok(0, 0, 2026, 2026, 0, 0, 0),
    Bool.not(D.inventory_tracking_ok(0, 3, 2027, 2026, 1, 1, 1)),
    Bool.not(D.inventory_tracking_ok(5, 0, 2027, 2026, 1, 1, 1)),
    Bool.not(D.inventory_tracking_ok(5, 3, 2025, 2026, 1, 0, 1)),
    D.inventory_valuation_ok(10, 1000, 10000),
    D.inventory_valuation_ok(1, 100000, 100000),
    Bool.not(D.inventory_valuation_ok(10, 1000, 9999)),
    Bool.not(D.inventory_valuation_ok(0, 1000, 0))
  ]
  List.all(&1, Bool, b => b, checks)
