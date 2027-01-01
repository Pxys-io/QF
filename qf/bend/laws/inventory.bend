# Inventory and pharmacy laws: stock batches, movements, dispense lines and
# medication administration.
#
# Stock is U32; the law states the explicit post-condition that a ledger
# movement may never leave a negative quantity, and that a dispense can never
# exceed the line remainder or the available stock.

import ./common.bend as C

# A dispense must be positive, no more than remains on the line and no more than
# the available stock.
def dispense_ok(+quantity: U32, remaining: U32, stock: U32) -> Bool:
  Bool.and(C.positive(quantity),
    Bool.and(U32.is_le(quantity, remaining), U32.is_le(quantity, stock)))

def stock_ok(quantity: U32) -> Bool:
  C.nonnegative(quantity)

# A received batch must not be expired and must have a sane reorder level.
def batch_ok(quantity: U32, expiry_year: U32,
             current_year: U32, reorder_level: U32) -> Bool:
  Bool.and(C.nonnegative(quantity),
    Bool.and(U32.is_ge(expiry_year, current_year),
      U32.is_le(reorder_level, 1000000)))

# Movement kind: 0 receive, 1 dispense, 2 adjust, 3 transfer.
def movement_ok(quantity: U32, resulting_stock: U32,
                kind_code: U32) -> Bool:
  Bool.and(C.positive(quantity),
    Bool.and(C.nonnegative(resulting_stock), C.enum_ok(kind_code, 3)))

# Dispense status: 0 pending, 1 prepared, 2 partial, 3 dispensed,
# 4 unavailable.  Dispensed can never exceed ordered.
def dispense_status_ok(status_code: U32, dispensed: U32,
                       ordered: U32) -> Bool:
  Bool.and(C.enum_ok(status_code, 4), U32.is_le(dispensed, ordered))

# Administration status: 0 given, 1 held, 2 refused, 3 missed.
def administration_ok(+dose: U32, ordered: U32, status_code: U32) -> Bool:
  Bool.and(C.positive(dose),
    Bool.and(U32.is_le(dose, ordered), C.enum_ok(status_code, 3)))

def medication_stock_ok(stock: U32, reorder_level: U32) -> Bool:
  Bool.and(C.nonnegative(stock), U32.is_le(reorder_level, 1000000))

def prescription_ok(+quantity: U32, duration_days: U32) -> Bool:
  Bool.and(Bool.and(U32.is_ge(quantity, 1), U32.is_le(quantity, 1000)),
    U32.is_le(duration_days, 365))

# Inventory depth (E2): traceability and valuation invariants.
# Tracking: a tracked item must carry the required batch/serial/expiry metadata.
def inventory_tracking_ok(+batch_len: U32, +serial_len: U32,
                         +expiry_year: U32, +current_year: U32,
                         +track_batch: U32, +track_serial: U32,
                         +track_expiry: U32) -> Bool:
  Bool.and(Bool.or(U32.is_eq(track_batch, 0), C.positive(batch_len)),
    Bool.and(Bool.or(U32.is_eq(track_serial, 0), C.positive(serial_len)),
      Bool.or(U32.is_eq(track_expiry, 0), U32.is_ge(expiry_year, current_year))))

# Valuation: total cost must equal quantity * unit cost.
def inventory_valuation_ok(+quantity: U32, +unit_cost_cents: U32,
                          +total_cents: U32) -> Bool:
  Bool.and(C.positive(quantity),
    U32.is_eq(total_cents, (quantity * unit_cost_cents : U32)))
