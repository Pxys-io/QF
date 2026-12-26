# Finance domain laws: invoices, lines, payments, deposits, refunds, claims,
# prior authorizations and charge rules.
#
# Money is U32, so negativity is impossible by construction.  The laws enforce
# the remaining invariants: positive movements, paid <= total, refund <=
# balance, line total == quantity * unit price, and header/line reconciliation.

import ./common.bend as C

# A payment must be positive, the bill not overpaid, and the payment not exceed
# the outstanding balance.
def payment_ok(+amount: U32, +total: U32, +paid: U32) -> Bool:
  Bool.and(C.positive(amount),
    Bool.and(U32.is_le(paid, total),
      U32.is_le(amount, U32.sub(total, paid))))

# A refund must be positive and no more than the available balance.
def refund_ok(+amount: U32, +balance: U32) -> Bool:
  Bool.and(C.positive(amount), U32.is_le(amount, balance))

def deposit_ok(+amount: U32, balance: U32) -> Bool:
  Bool.and(C.positive(amount), U32.is_le(amount, balance))

# Header total must equal the sum of its lines.  A nonzero invoice needs at
# least one line; a zero invoice must have no lines.  Paid never exceeds total.
def invoice_ok(+total: U32, +paid: U32, +line_count: U32,
               +sum_lines: U32) -> Bool:
  Bool.and(U32.is_le(paid, total),
    Bool.and(U32.is_eq(sum_lines, total),
      Bool.or(Bool.and(U32.is_eq(total, 0), U32.is_eq(line_count, 0)),
              Bool.and(U32.is_gt(total, 0), C.positive(line_count)))))

def invoice_line_ok(+quantity: U32, +unit_price: U32, +total: U32) -> Bool:
  Bool.and(C.positive(quantity),
    Bool.and(C.positive(unit_price),
      U32.is_eq(total, (quantity * unit_price : U32))))

def claim_ok(+total: U32, +sum_lines: U32, +approved: U32) -> Bool:
  Bool.and(U32.is_eq(sum_lines, total), U32.is_le(approved, total))

def claim_line_ok(+quantity: U32, +unit_price: U32, +total: U32) -> Bool:
  Bool.and(C.positive(quantity),
    Bool.and(C.positive(unit_price),
      U32.is_eq(total, (quantity * unit_price : U32))))

def claim_response_ok(approved: U32, total: U32, status_code: U32) -> Bool:
  Bool.and(U32.is_le(approved, total), C.enum_ok(status_code, 6))

# Claim status: 0 draft, 1 ready, 2 submitted, 3 denied, 4 paid, 5 hold,
# 6 void.  Only forward/explicit recovery transitions are allowed.
def claim_transition_ok(+from_code: U32, +to_code: U32) -> Bool:
  Bool.or(
    Bool.or(
      Bool.and(U32.is_eq(from_code, 0),
        Bool.or(U32.is_eq(to_code, 1),
          Bool.or(U32.is_eq(to_code, 5), U32.is_eq(to_code, 6)))),
      Bool.and(U32.is_eq(from_code, 1),
        Bool.or(U32.is_eq(to_code, 2),
          Bool.or(U32.is_eq(to_code, 5), U32.is_eq(to_code, 6))))),
    Bool.or(
      Bool.or(
        Bool.and(U32.is_eq(from_code, 2),
          Bool.or(U32.is_eq(to_code, 3),
            Bool.or(U32.is_eq(to_code, 4), U32.is_eq(to_code, 5)))),
        Bool.and(U32.is_eq(from_code, 3),
          Bool.or(U32.is_eq(to_code, 2), U32.is_eq(to_code, 6)))),
      Bool.and(U32.is_eq(from_code, 5),
        Bool.or(U32.is_eq(to_code, 1),
          Bool.or(U32.is_eq(to_code, 2), U32.is_eq(to_code, 6))))))

def prior_auth_ok(amount: U32, status_code: U32) -> Bool:
  Bool.and(C.nonnegative(amount), C.enum_ok(status_code, 4))

def charge_ok(amount: U32, +quantity: U32) -> Bool:
  Bool.and(C.nonnegative(amount),
    Bool.and(U32.is_ge(quantity, 1), U32.is_le(quantity, 1000)))

def payer_ok(+name_len: U32) -> Bool:
  C.positive(name_len)
