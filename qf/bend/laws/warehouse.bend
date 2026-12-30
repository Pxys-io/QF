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

# Batch/lot: nonempty batch number, quantity received positive, expiry not before current year.
def warehouse_batch_ok(+batch_len: U32, +quantity_x100: U32,
                      +expiry_year: U32, +current_year: U32) -> Bool:
  Bool.and(C.positive(batch_len),
    Bool.and(C.positive(quantity_x100),
      U32.is_ge(expiry_year, current_year)))

# Transfer: real from/to locations (distinct), positive quantity.
def warehouse_transfer_ok(from_location_id: U32, to_location_id: U32,
                          +quantity_x100: U32) -> Bool:
  Bool.and(C.pair_distinct(from_location_id, to_location_id),
    C.positive(quantity_x100))

# Reservation: real item/location, positive quantity.
def warehouse_reservation_ok(item_id: U32, location_id: U32,
                            +quantity_x100: U32) -> Bool:
  Bool.and(C.id_ok(item_id),
    Bool.and(C.id_ok(location_id), C.positive(quantity_x100)))

# Stocktake: real warehouse, nonempty number.
def warehouse_stocktake_ok(warehouse_id: U32, +number_len: U32) -> Bool:
  Bool.and(C.id_ok(warehouse_id), C.positive(number_len))

# Return/RMA: real location/item, positive quantity.
def warehouse_return_ok(location_id: U32, item_id: U32,
                        +quantity_x100: U32) -> Bool:
  Bool.and(C.id_ok(location_id),
    Bool.and(C.id_ok(item_id), C.positive(quantity_x100)))

# Reorder suggestion: real item/location, positive suggested quantity.
def warehouse_reorder_ok(item_id: U32, location_id: U32,
                        +quantity_x100: U32) -> Bool:
  Bool.and(C.id_ok(item_id),
    Bool.and(C.id_ok(location_id), C.positive(quantity_x100)))
