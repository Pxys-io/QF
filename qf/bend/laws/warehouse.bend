# Warehouse ERP domain laws: items, warehouses, locations, partners, stock,
# purchase orders, sales orders, shipments, shipments status transitions,
# movements, receipts, issues, reserves, releases, batches, transfers,
# stocktakes, returns, valuation and UOM conversions.
#
# Money is U32 in cents.  Order "quantity" is a whole integer unit count: to
# keep the multiplication in ``(quantity * unit_cost_cents : U32)`` total and
# overflow-free, quantity is capped at 40000 and unit cost/price at 100000
# cents ($1,000.00): 40000 * 100000 = 4,000,000,000 <= U32 max 4,294,967,295.

import ./common.bend as C

# Item catalogue: sku and name must be nonempty; unit cost and sale price are
# capped at $1,000,000.00 (100,000,000 cents); reorder level at $10,000,000.00
# (1,000,000,000 cents); costing 0 fifo, 1 weighted_average; reorder policy
# 0 reorder_point, 1 min_max; reorder quantity and safety stock capped at
# 1,000,000,000; lead days at 365.
def warehouse_item_ok(+sku_len: U32, +name_len: U32,
                      +unit_cost_cents: U32, +sale_price_cents: U32,
                      +reorder_level_cents: U32, +costing_code: U32,
                      +reorder_policy_code: U32, +reorder_qty_x100: U32,
                      +safety_x100: U32, +lead_days: U32) -> Bool:
  Bool.and(C.positive(sku_len),
    Bool.and(C.positive(name_len),
      Bool.and(U32.is_le(unit_cost_cents, 100000000),
        Bool.and(U32.is_le(sale_price_cents, 100000000),
          Bool.and(U32.is_le(reorder_level_cents, 1000000000),
            Bool.and(C.enum_ok(costing_code, 1),
              Bool.and(C.enum_ok(reorder_policy_code, 1),
                Bool.and(U32.is_le(reorder_qty_x100, 1000000000),
                  Bool.and(U32.is_le(safety_x100, 1000000000),
                    U32.is_le(lead_days, 365))))))))))

# A warehouse needs a nonempty code and name.
def warehouse_ok(+code_len: U32, +name_len: U32) -> Bool:
  Bool.and(C.positive(code_len), C.positive(name_len))

# A location belongs to a real warehouse and needs a nonempty code and name.
def warehouse_location_ok(warehouse_id: U32, +code_len: U32,
                          +name_len: U32) -> Bool:
  Bool.and(C.id_ok(warehouse_id),
    Bool.and(C.positive(code_len), C.positive(name_len)))

# Suppliers and customers need a nonempty code and name.
def warehouse_partner_ok(+code_len: U32, +name_len: U32) -> Bool:
  Bool.and(C.positive(code_len), C.positive(name_len))

# Stock adjustment: positive quantity in hundredths (1..1,000,000,000) and
# movement code 0 receipt, 1 issue, 2 adjust, 3 transfer.
def warehouse_stock_ok(+quantity_x100: U32, +movement_code: U32) -> Bool:
  Bool.and(C.positive(quantity_x100),
    Bool.and(U32.is_le(quantity_x100, 1000000000),
      C.enum_ok(movement_code, 3)))

# Purchase order: real supplier, warehouse and item ids; whole quantity
# 1..40000; unit cost <= 100000 cents; total == quantity * unit_cost_cents.
def purchase_order_ok(supplier_id: U32, warehouse_id: U32, item_id: U32,
                      +quantity: U32, +unit_cost_cents: U32,
                      +total_cents: U32) -> Bool:
  Bool.and(C.id_ok(supplier_id),
    Bool.and(C.id_ok(warehouse_id),
      Bool.and(C.id_ok(item_id),
        Bool.and(U32.is_ge(quantity, 1),
          Bool.and(U32.is_le(quantity, 40000),
            Bool.and(U32.is_le(unit_cost_cents, 100000),
              Bool.and(U32.is_le(total_cents, 4000000000),
                U32.is_eq(total_cents,
                          (quantity * unit_cost_cents : U32)))))))))

# Sales order: real customer, warehouse and item ids; whole quantity
# 1..40000; unit price <= 100000 cents; total == quantity * unit_price_cents.
def sales_order_ok(customer_id: U32, warehouse_id: U32, item_id: U32,
                   +quantity: U32, +unit_price_cents: U32,
                   +total_cents: U32) -> Bool:
  Bool.and(C.id_ok(customer_id),
    Bool.and(C.id_ok(warehouse_id),
      Bool.and(C.id_ok(item_id),
        Bool.and(U32.is_ge(quantity, 1),
          Bool.and(U32.is_le(quantity, 40000),
            Bool.and(U32.is_le(unit_price_cents, 100000),
              Bool.and(U32.is_le(total_cents, 4000000000),
                U32.is_eq(total_cents,
                          (quantity * unit_price_cents : U32)))))))))

# Shipment status: 0 pending, 1 shipped, 2 delivered, 3 cancelled.
def shipment_ok(sales_order_id: U32, warehouse_id: U32,
                +status_code: U32) -> Bool:
  Bool.and(C.id_ok(sales_order_id),
    Bool.and(C.id_ok(warehouse_id), C.enum_ok(status_code, 3)))

# Allowed shipment transitions: pending(0) -> shipped(1) | cancelled(3);
# shipped(1) -> delivered(2) | cancelled(3); delivered(2) -> delivered(2);
# cancelled(3) -> cancelled(3).
def shipment_transition_ok(+from_code: U32, +to_code: U32) -> Bool:
  Bool.or(
    Bool.or(
      Bool.and(U32.is_eq(from_code, 0),
        Bool.or(U32.is_eq(to_code, 1), U32.is_eq(to_code, 3))),
      Bool.and(U32.is_eq(from_code, 1),
        Bool.or(U32.is_eq(to_code, 2), U32.is_eq(to_code, 3)))),
    Bool.or(
      Bool.and(U32.is_eq(from_code, 2), U32.is_eq(to_code, 2)),
      Bool.and(U32.is_eq(from_code, 3), U32.is_eq(to_code, 3))))

# Stock movement: real item and location, positive bounded quantity.
def warehouse_move_ok(item_id: U32, location_id: U32,
                      +quantity_x100: U32) -> Bool:
  Bool.and(C.id_ok(item_id),
    Bool.and(C.id_ok(location_id),
      Bool.and(C.positive(quantity_x100),
        U32.is_le(quantity_x100, 1000000000))))

# Receipt: real item and location, positive bounded quantity and unit cost
# capped at $1,000,000 (100,000,000 cents).
def warehouse_receipt_ok(item_id: U32, location_id: U32,
                         +quantity_x100: U32,
                         +unit_cost_cents: U32) -> Bool:
  Bool.and(C.id_ok(item_id),
    Bool.and(C.id_ok(location_id),
      Bool.and(C.positive(quantity_x100),
        Bool.and(U32.is_le(quantity_x100, 1000000000),
          U32.is_le(unit_cost_cents, 100000000)))))

# Issue: real item and location, positive bounded quantity; on hand bounded,
# reserved <= on hand, and reserved + quantity <= on hand.
def warehouse_issue_ok(item_id: U32, location_id: U32,
                       +on_hand_x100: U32, +reserved_x100: U32,
                       +quantity_x100: U32) -> Bool:
  Bool.and(C.id_ok(item_id),
    Bool.and(C.id_ok(location_id),
      Bool.and(C.positive(quantity_x100),
        Bool.and(U32.is_le(quantity_x100, 1000000000),
          Bool.and(U32.is_le(on_hand_x100, 1000000000),
            Bool.and(U32.is_le(reserved_x100, on_hand_x100),
              U32.is_le((reserved_x100 + quantity_x100 : U32),
                        on_hand_x100)))))))

# Reserve: same availability constraints as issue.
def warehouse_reserve_ok(item_id: U32, location_id: U32,
                         +on_hand_x100: U32, +reserved_x100: U32,
                         +quantity_x100: U32) -> Bool:
  Bool.and(C.id_ok(item_id),
    Bool.and(C.id_ok(location_id),
      Bool.and(C.positive(quantity_x100),
        Bool.and(U32.is_le(quantity_x100, 1000000000),
          Bool.and(U32.is_le(on_hand_x100, 1000000000),
            Bool.and(U32.is_le(reserved_x100, on_hand_x100),
              U32.is_le((reserved_x100 + quantity_x100 : U32),
                        on_hand_x100)))))))

# Release: active reservation only, positive bounded quantity no greater than
# the reserved quantity.
def warehouse_release_ok(+active: Bool, +quantity_x100: U32,
                         +reserved_x100: U32) -> Bool:
  Bool.and(active,
    Bool.and(C.positive(quantity_x100),
      Bool.and(U32.is_le(quantity_x100, 1000000000),
        Bool.and(U32.is_le(reserved_x100, 1000000000),
          U32.is_le(quantity_x100, reserved_x100)))))

# Batch: positive bounded quantity not greater than remaining quantity.
def warehouse_batch_ok(+quantity_x100: U32, +remaining_x100: U32) -> Bool:
  Bool.and(C.positive(quantity_x100),
    Bool.and(U32.is_le(quantity_x100, 1000000000),
      Bool.and(U32.is_le(remaining_x100, 1000000000),
        U32.is_le(quantity_x100, remaining_x100))))

# Batch status: 0 active, 1 quarantined, 2 expired.
def warehouse_batch_status_ok(batch_id: U32, +status_code: U32) -> Bool:
  Bool.and(C.id_ok(batch_id), C.enum_ok(status_code, 2))

# Transfer: real distinct locations and positive bounded quantity.
def warehouse_transfer_ok(+from_location_id: U32, +to_location_id: U32,
                          +quantity_x100: U32) -> Bool:
  Bool.and(C.id_ok(from_location_id),
    Bool.and(C.id_ok(to_location_id),
      Bool.and(C.pair_distinct(from_location_id, to_location_id),
        Bool.and(C.positive(quantity_x100),
          U32.is_le(quantity_x100, 1000000000)))))

# Transfer status: draft 0, in_transit 1, received 2, cancelled 3.  Allowed
# transitions are only 0->1, 0->3 and 1->2.
def warehouse_transfer_transition_ok(+from_code: U32, +to_code: U32) -> Bool:
  Bool.or(
    Bool.and(U32.is_eq(from_code, 0),
      Bool.or(U32.is_eq(to_code, 1), U32.is_eq(to_code, 3))),
    Bool.and(U32.is_eq(from_code, 1), U32.is_eq(to_code, 2)))

# Stocktake: real location and nonempty number.
def warehouse_stocktake_ok(location_id: U32, +number_len: U32) -> Bool:
  Bool.and(C.id_ok(location_id), C.positive(number_len))

# Stocktake line: real item and bounded counted quantity (zero allowed).
def warehouse_stocktake_line_ok(item_id: U32, +counted_x100: U32) -> Bool:
  Bool.and(C.id_ok(item_id), U32.is_le(counted_x100, 1000000000))

# Stocktake status: draft 0, counting 1, approved 2.  Allowed transitions are
# only 0->1, 1->1 and 1->2.
def warehouse_stocktake_transition_ok(+from_code: U32, +to_code: U32) -> Bool:
  Bool.or(
    Bool.and(U32.is_eq(from_code, 0), U32.is_eq(to_code, 1)),
    Bool.and(U32.is_eq(from_code, 1),
      Bool.or(U32.is_eq(to_code, 1), U32.is_eq(to_code, 2))))

# Stocktake approval: bounded on hand, reserved and counted; reserved never
# exceeds on hand or the counted quantity.
def warehouse_stocktake_approve_ok(+on_hand_x100: U32, +reserved_x100: U32,
                                   +counted_x100: U32) -> Bool:
  Bool.and(U32.is_le(on_hand_x100, 1000000000),
    Bool.and(U32.is_le(reserved_x100, 1000000000),
      Bool.and(U32.is_le(counted_x100, 1000000000),
        Bool.and(U32.is_le(reserved_x100, on_hand_x100),
          U32.is_le(reserved_x100, counted_x100)))))

# Return: real item and location, positive bounded quantity, return type
# 0 customer or 1 supplier.
def warehouse_return_ok(item_id: U32, location_id: U32,
                        +quantity_x100: U32,
                        +return_type_code: U32) -> Bool:
  Bool.and(C.id_ok(item_id),
    Bool.and(C.id_ok(location_id),
      Bool.and(C.positive(quantity_x100),
        Bool.and(U32.is_le(quantity_x100, 1000000000),
          C.enum_ok(return_type_code, 1)))))

# Valuation: positive quantity and non-negative cost/value within U32-safe
# operational bounds.  Balance is checked at cent precision without overflow:
# the rounding tolerance is half a cent per whole unit (quantity_x100 / 200 + 1
# cents), covering multi-layer FIFO/weighted-average average unit costs while
# rejecting grossly mismatched values even for sub-dollar unit costs.
def warehouse_valuation_margin(+u: U32, +b: U32) -> U32:
  # ceil(u * b / 100) for b < 100, without overflowing U32.
  (((u / 100 : U32) * b : U32)
    + (((((u - (u / 100 : U32) * 100 : U32) * b : U32) + 99) / 100 : U32)) : U32)

def warehouse_valuation_le(+u: U32, +q: U32, +x: U32, +a: U32,
                           large: Bool) -> Bool:
  # True iff u * q <= 100 * x, computed without overflowing U32.
  # ``large`` is q >= 100 and ``a`` is q / 100; match on Bool avoids division
  # by zero while keeping the exact ceil(u*q/100) arithmetic.
  match large:
    case True{}:
      Bool.and(
        U32.is_le(u, (x / a : U32)),
        U32.is_le(
          ((u * a : U32)
            + warehouse_valuation_margin(u, (q - a * 100 : U32)) : U32),
          x))
    case False{}:
      U32.is_le(warehouse_valuation_margin(u, q), x)

def warehouse_valuation_ge(+u: U32, +q: U32, +v: U32, small: Bool) -> Bool:
  match small:
    case True{}:
      True{}
    case False{}:
      Bool.not(warehouse_valuation_le(
        u, q, ((v - (((q / 200 : U32) + 1) : U32) - 1) : U32),
        (q / 100 : U32), U32.is_ge(q, 100)))

def warehouse_valuation_ok(+quantity_x100: U32, +unit_cost_cents: U32,
                           +value_cents: U32) -> Bool:
  Bool.and(C.positive(quantity_x100),
    Bool.and(U32.is_le(quantity_x100, 1000000000),
      Bool.and(U32.is_le(unit_cost_cents, 100000000),
        Bool.and(U32.is_le(value_cents, 4000000000),
          Bool.and(
            warehouse_valuation_le(
              unit_cost_cents, quantity_x100,
              ((value_cents + (((quantity_x100 / 200 : U32) + 1) : U32)) : U32),
              (quantity_x100 / 100 : U32), U32.is_ge(quantity_x100, 100)),
            warehouse_valuation_ge(
              unit_cost_cents, quantity_x100, value_cents,
              U32.is_le(value_cents, (((quantity_x100 / 200 : U32) + 1) : U32))))))))

# UOM conversion: real item, nonempty from/to unit names, factor 1..1000000.
def warehouse_uom_ok(item_id: U32, +from_len: U32, +to_len: U32,
                     +factor_x1000: U32) -> Bool:
  Bool.and(C.id_ok(item_id),
    Bool.and(C.positive(from_len),
      Bool.and(C.positive(to_len),
        Bool.and(U32.is_ge(factor_x1000, 1),
          U32.is_le(factor_x1000, 1000000)))))

# Optional foreign key (0 means unset): bounded at 1,000,000,000.
def warehouse_optional_id_ok(id: U32) -> Bool:
  U32.is_le(id, 1000000000)

# Required foreign key: positive and bounded at 1,000,000,000.
def warehouse_reference_ok(+id: U32) -> Bool:
  Bool.and(C.positive(id), U32.is_le(id, 1000000000))
