# Proof for the warehouse ERP domain laws.
import Base
import ../laws/warehouse.bend as D

def proof() -> Bool:
  checks : List<Bool> = [
    # Item catalogue.
    D.warehouse_item_ok(3, 5, 1000, 1500, 500),
    D.warehouse_item_ok(1, 1, 0, 0, 0),
    D.warehouse_item_ok(1, 1, 100000000, 100000000, 1000000000),
    Bool.not(D.warehouse_item_ok(0, 5, 1000, 1500, 500)),
    Bool.not(D.warehouse_item_ok(3, 0, 1000, 1500, 500)),
    Bool.not(D.warehouse_item_ok(3, 5, 100000001, 1500, 500)),
    Bool.not(D.warehouse_item_ok(3, 5, 1000, 100000001, 500)),
    Bool.not(D.warehouse_item_ok(3, 5, 1000, 1500, 1000000001)),
    # Warehouse and location.
    D.warehouse_ok(3, 5),
    Bool.not(D.warehouse_ok(0, 5)),
    Bool.not(D.warehouse_ok(3, 0)),
    D.warehouse_location_ok(1, 3, 5),
    Bool.not(D.warehouse_location_ok(0, 3, 5)),
    Bool.not(D.warehouse_location_ok(1, 0, 5)),
    Bool.not(D.warehouse_location_ok(1, 3, 0)),
    # Partners.
    D.warehouse_partner_ok(2, 4),
    Bool.not(D.warehouse_partner_ok(0, 4)),
    Bool.not(D.warehouse_partner_ok(2, 0)),
    # Stock adjustment.
    D.warehouse_stock_ok(100, 0),
    D.warehouse_stock_ok(1000, 3),
    D.warehouse_stock_ok(1000000000, 3),
    Bool.not(D.warehouse_stock_ok(0, 0)),
    Bool.not(D.warehouse_stock_ok(1000000001, 0)),
    Bool.not(D.warehouse_stock_ok(100, 4)),
    # Purchase orders.
    D.purchase_order_ok(1, 2, 3, 10, 1000, 10000),
    D.purchase_order_ok(1, 2, 3, 10, 0, 0),
    D.purchase_order_ok(1, 2, 3, 1, 100000, 100000),
    D.purchase_order_ok(1, 2, 3, 40000, 100000, 4000000000),
    Bool.not(D.purchase_order_ok(0, 2, 3, 10, 1000, 10000)),
    Bool.not(D.purchase_order_ok(1, 0, 3, 10, 1000, 10000)),
    Bool.not(D.purchase_order_ok(1, 2, 0, 10, 1000, 10000)),
    Bool.not(D.purchase_order_ok(1, 2, 3, 0, 1000, 0)),
    Bool.not(D.purchase_order_ok(1, 2, 3, 40001, 100000, 4000000000)),
    Bool.not(D.purchase_order_ok(1, 2, 3, 10, 100001, 1000000)),
    Bool.not(D.purchase_order_ok(1, 2, 3, 10, 1000, 9999)),
    # Sales orders.
    D.sales_order_ok(1, 2, 3, 10, 1000, 10000),
    D.sales_order_ok(1, 2, 3, 10, 0, 0),
    D.sales_order_ok(1, 2, 3, 1, 100000, 100000),
    D.sales_order_ok(1, 2, 3, 40000, 100000, 4000000000),
    Bool.not(D.sales_order_ok(0, 2, 3, 10, 1000, 10000)),
    Bool.not(D.sales_order_ok(1, 0, 3, 10, 1000, 10000)),
    Bool.not(D.sales_order_ok(1, 2, 0, 10, 1000, 10000)),
    Bool.not(D.sales_order_ok(1, 2, 3, 0, 1000, 0)),
    Bool.not(D.sales_order_ok(1, 2, 3, 40001, 100000, 4000000000)),
    Bool.not(D.sales_order_ok(1, 2, 3, 10, 100001, 1000000)),
    Bool.not(D.sales_order_ok(1, 2, 3, 10, 1000, 9999)),
    # Shipment validity.
    D.shipment_ok(1, 2, 0),
    D.shipment_ok(1, 2, 3),
    Bool.not(D.shipment_ok(0, 2, 0)),
    Bool.not(D.shipment_ok(1, 0, 0)),
    Bool.not(D.shipment_ok(1, 2, 4)),
    # Shipment transitions.
    D.shipment_transition_ok(0, 1),
    D.shipment_transition_ok(0, 3),
    D.shipment_transition_ok(1, 2),
    D.shipment_transition_ok(1, 3),
    D.shipment_transition_ok(2, 2),
    D.shipment_transition_ok(3, 3),
    Bool.not(D.shipment_transition_ok(0, 0)),
    Bool.not(D.shipment_transition_ok(0, 2)),
    Bool.not(D.shipment_transition_ok(1, 0)),
    Bool.not(D.shipment_transition_ok(1, 1)),
    Bool.not(D.shipment_transition_ok(2, 0)),
    Bool.not(D.shipment_transition_ok(2, 1)),
    Bool.not(D.shipment_transition_ok(2, 3)),
    Bool.not(D.shipment_transition_ok(3, 0)),
    Bool.not(D.shipment_transition_ok(3, 1)),
    Bool.not(D.shipment_transition_ok(3, 2)),
    Bool.not(D.shipment_transition_ok(4, 4)),
    Bool.not(D.shipment_transition_ok(0, 4))
  ]
  List.all(&1, Bool, b => b, checks)
