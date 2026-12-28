# Warehouse ERP domain laws: items, warehouses, locations, partners, stock,
# purchase orders, sales orders, shipments and shipment status transitions.
#
# Money is U32 in cents.  Order "quantity" is a whole integer unit count: to
# keep the multiplication in ``(quantity * unit_cost_cents : U32)`` total and
# overflow-free, quantity is capped at 40000 and unit cost/price at 100000
# cents ($1,000.00): 40000 * 100000 = 4,000,000,000 <= U32 max 4,294,967,295.

import ./common.bend as C

# Item catalogue: sku and name must be nonempty; unit cost and sale price are
# capped at $1,000,000.00 (100,000,000 cents); reorder level at $10,000,000.00
# (1,000,000,000 cents).
def warehouse_item_ok(+sku_len: U32, +name_len: U32,
                      +unit_cost_cents: U32, +sale_price_cents: U32,
                      +reorder_level_cents: U32) -> Bool:
  Bool.and(C.positive(sku_len),
    Bool.and(C.positive(name_len),
      Bool.and(U32.is_le(unit_cost_cents, 100000000),
        Bool.and(U32.is_le(sale_price_cents, 100000000),
          U32.is_le(reorder_level_cents, 1000000000)))))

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
      C.enum_ok(movement_code, 2)))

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

# Inventory receipt: positive quantity <= 100,000,000 hundredths and
# unit cost <= 100,000,000 cents.
def inventory_receive_ok(+quantity_x100: U32, +unit_cost_cents: U32,
                         cost_nonnegative: Bool) -> Bool:
  Bool.and(C.positive(quantity_x100),
    Bool.and(U32.is_le(quantity_x100, 100000000),
      Bool.and(U32.is_le(unit_cost_cents, 100000000), cost_nonnegative)))

# Inventory issue: positive quantity <= 100,000,000 hundredths.
def inventory_issue_ok(+quantity_x100: U32) -> Bool:
  Bool.and(C.positive(quantity_x100),
    U32.is_le(quantity_x100, 100000000))

# Inventory tracking implications: tracking a dimension requires its value,
# an expiry date must be valid, and serial tracking requires batch tracking.
def inventory_tracking_ok(track_batch: Bool, +has_batch: Bool,
                          +track_serial: Bool, has_serial: Bool,
                          track_expiry: Bool, +has_expiry: Bool,
                          expiry_valid: Bool) -> Bool:
  Bool.and(Bool.or(Bool.not(track_batch), has_batch),
    Bool.and(Bool.or(Bool.not(track_serial), has_serial),
      Bool.and(Bool.or(Bool.not(track_expiry), has_expiry),
        Bool.and(Bool.or(Bool.not(has_expiry), expiry_valid),
          Bool.or(Bool.not(track_serial), has_batch)))))

# Requested quantity must be positive and available stock must cover it.
def inventory_available_ok(+requested_x100: U32,
                           available_x100: U32) -> Bool:
  Bool.and(C.positive(requested_x100),
    U32.is_le(requested_x100, available_x100))

# Reservation: positive delta, capped quantity, and reserved + delta <= quantity.
def inventory_reserve_ok(+quantity_x100: U32, reserved_x100: U32,
                         +delta_x100: U32) -> Bool:
  Bool.and(C.positive(delta_x100),
    Bool.and(U32.is_le(quantity_x100, 100000000),
      U32.is_le((reserved_x100 + delta_x100 : U32), quantity_x100)))

# Release: positive delta <= reserved <= quantity.
def inventory_release_ok(quantity_x100: U32, +reserved_x100: U32,
                         +delta_x100: U32) -> Bool:
  Bool.and(C.positive(delta_x100),
    Bool.and(U32.is_le(delta_x100, reserved_x100),
      U32.is_le(reserved_x100, quantity_x100)))

# Stock movement: outbound means before == quantity + after; inbound means
# after == before + quantity.
def inventory_movement_ok(+before_x100: U32, +quantity_x100: U32,
                          +after_x100: U32, +outbound: Bool) -> Bool:
  Bool.and(C.positive(quantity_x100),
    Bool.and(U32.is_le(quantity_x100, 100000000),
      Bool.or(
        Bool.and(outbound,
          U32.is_eq(before_x100, (quantity_x100 + after_x100 : U32))),
        Bool.and(Bool.not(outbound),
          U32.is_eq(after_x100, (before_x100 + quantity_x100 : U32))))))

# Batch remaining: remaining <= batch_qty, take <= remaining, capped batch.
def inventory_batch_remaining_ok(+batch_qty_x100: U32,
                                 +remaining_x100: U32,
                                 take_x100: U32) -> Bool:
  Bool.and(U32.is_le(remaining_x100, batch_qty_x100),
    Bool.and(U32.is_le(take_x100, remaining_x100),
      U32.is_le(batch_qty_x100, 100000000)))

# Transfer: dispatched <= quantity, received <= dispatched, and a partial
# dispatch cannot have any receipt.
def inventory_transfer_ok(+quantity_x100: U32, +dispatched_x100: U32,
                          +received_x100: U32) -> Bool:
  Bool.and(C.positive(quantity_x100),
    Bool.and(U32.is_le(quantity_x100, 100000000),
      Bool.and(U32.is_le(dispatched_x100, quantity_x100),
        Bool.and(U32.is_le(received_x100, dispatched_x100),
          Bool.or(U32.is_eq(received_x100, 0),
            U32.is_eq(dispatched_x100, quantity_x100))))))

# Stock count: nonnegative counted quantity <= 100,000,000.
def inventory_count_ok(counted_x100: U32, nonnegative: Bool) -> Bool:
  Bool.and(nonnegative, U32.is_le(counted_x100, 100000000))

# Variance: loss means expected == counted + variance; otherwise
# counted == expected + variance.
def inventory_variance_ok(+expected_x100: U32, +counted_x100: U32,
                          +variance_x100: U32, +is_loss: Bool) -> Bool:
  Bool.and(U32.is_le(expected_x100, 100000000),
    Bool.and(U32.is_le(counted_x100, 100000000),
      Bool.or(
        Bool.and(is_loss,
          U32.is_eq(expected_x100, (counted_x100 + variance_x100 : U32))),
        Bool.and(Bool.not(is_loss),
          U32.is_eq(counted_x100, (expected_x100 + variance_x100 : U32))))))

# Return: received <= quantity; supplier returns cannot exceed availability.
def inventory_return_ok(+quantity_x100: U32, available_x100: U32,
                        received_x100: U32, is_supplier: Bool) -> Bool:
  Bool.and(C.positive(quantity_x100),
    Bool.and(U32.is_le(quantity_x100, 100000000),
      Bool.and(U32.is_le(received_x100, quantity_x100),
        Bool.or(Bool.not(is_supplier),
          U32.is_le(quantity_x100, available_x100)))))

# Reorder: reserved <= on_hand and available <= reorder level (expressed as
# on_hand <= reserved + reorder_level), with valid order quantity.
def inventory_reorder_ok(+on_hand_x100: U32, +reserved_x100: U32,
                         reorder_level_x100: U32,
                         +order_qty_x100: U32) -> Bool:
  Bool.and(U32.is_le(on_hand_x100, 100000000),
    Bool.and(U32.is_le(reserved_x100, on_hand_x100),
      Bool.and(U32.is_le(on_hand_x100,
                         (reserved_x100 + reorder_level_x100 : U32)),
        Bool.and(C.positive(order_qty_x100),
          U32.is_le(order_qty_x100, 100000000)))))

# Quarantine status: 0 available, 1 quarantined, 2 depleted, 3 expired.
# Transitions: 0/1 -> 0,1,3; 2 -> 2; 3 -> 1,3.
def inventory_quarantine_ok(quantity_x100: U32, +remaining_x100: U32,
                            +from_code: U32, +to_code: U32) -> Bool:
  Bool.and(U32.is_le(remaining_x100, quantity_x100),
    Bool.and(C.enum_ok(from_code, 3),
      Bool.and(C.enum_ok(to_code, 3),
        Bool.or(
          Bool.or(
            Bool.and(U32.is_eq(from_code, 0),
              Bool.or(Bool.or(U32.is_eq(to_code, 0),
                              U32.is_eq(to_code, 1)),
                      U32.is_eq(to_code, 3))),
            Bool.and(U32.is_eq(from_code, 1),
              Bool.or(Bool.or(U32.is_eq(to_code, 0),
                              U32.is_eq(to_code, 1)),
                      U32.is_eq(to_code, 3)))),
          Bool.or(
            Bool.and(U32.is_eq(from_code, 2), U32.is_eq(to_code, 2)),
            Bool.and(U32.is_eq(from_code, 3),
              Bool.or(U32.is_eq(to_code, 1),
                      U32.is_eq(to_code, 3))))))))

# Inventory valuation: remaining <= quantity, quantity and unit cost capped,
# and total_cost_x10000 agrees with remaining_x100 * unit_cost_cents within
# the cent-rounding tolerance (remaining_x100 == 0.01 per unit * 10000).
def inventory_valuation_ok(+quantity_x100: U32, +remaining_x100: U32,
                           +unit_cost_cents: U32,
                           +total_cost_x10000: U32) -> Bool:
  Bool.and(U32.is_le(remaining_x100, quantity_x100),
    Bool.and(U32.is_le(quantity_x100, 100000000),
      Bool.and(U32.is_le(unit_cost_cents, 100000000),
        Bool.and(U32.is_le(total_cost_x10000,
                           ((remaining_x100 * unit_cost_cents : U32) + remaining_x100 : U32)),
                 U32.is_le((remaining_x100 * unit_cost_cents : U32),
                           (total_cost_x10000 + remaining_x100 : U32))))))

# Unit-of-measure conversion factor: positive <= 100,000,000 hundredths.
def inventory_uom_ok(+factor_x100: U32) -> Bool:
  Bool.and(C.positive(factor_x100),
    U32.is_le(factor_x100, 100000000))

# Stocktake create: valid location id and status code 0..2.
def inventory_stocktake_create_ok(location_id: U32,
                                  status_code: U32) -> Bool:
  Bool.and(C.id_ok(location_id), C.enum_ok(status_code, 2))

# Stocktake approve: valid stocktake id and approved flag true.
def inventory_stocktake_approve_ok(stocktake_id: U32,
                                   approved: Bool) -> Bool:
  Bool.and(C.id_ok(stocktake_id), approved)
