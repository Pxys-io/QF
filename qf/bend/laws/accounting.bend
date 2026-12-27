# Accounting kernel domain laws: master data, fiscal periods, balanced
# double-entry journals, tax/money invariants, currency rates and payment
# allocations.  Money amounts are U32 cents; rates use 1/10000 units.

import ./common.bend as C

def ymd_code(+year: U32, +month: U32, +day: U32) -> U32:
  (((year * 10000 : U32) + (month * 100 : U32)) + day : U32)

def master_data_ok(+code_len: U32, +name_len: U32) -> Bool:
  Bool.and(C.positive(code_len), C.positive(name_len))

# Account types: 0 asset, 1 liability, 2 equity, 3 income, 4 expense.
# Normal balance: 0 debit, 1 credit.
def account_ok(+code_len: U32, +name_len: U32, +type_code: U32,
               +normal_code: U32) -> Bool:
  Bool.and(C.positive(code_len),
    Bool.and(C.positive(name_len),
      Bool.and(C.enum_ok(type_code, 4), C.enum_ok(normal_code, 1))))

# Fiscal period dates are valid calendar-shaped dates and start <= end.
# Status: 0 open, 1 closed, 2 locked.
def period_ok(+sy: U32, +sm: U32, +sd: U32, +ey: U32, +em: U32, +ed: U32,
              +status_code: U32) -> Bool:
  Bool.and(C.date_ok(sy, sm, sd),
    Bool.and(C.date_ok(ey, em, ed),
      Bool.and(U32.is_le(ymd_code(sy, sm, sd), ymd_code(ey, em, ed)),
        C.enum_ok(status_code, 2))))

# Allowed period transitions: open -> closed/locked, closed -> locked,
# locked -> locked.  Reopening a closed period is not allowed.
def period_transition_ok(+from_code: U32, +to_code: U32) -> Bool:
  Bool.or(
    Bool.or(
      Bool.and(U32.is_eq(from_code, 0), U32.is_eq(to_code, 1)),
      Bool.and(U32.is_eq(from_code, 0), U32.is_eq(to_code, 2))),
    Bool.or(
      Bool.and(U32.is_eq(from_code, 1), U32.is_eq(to_code, 2)),
      Bool.and(U32.is_eq(from_code, 2), U32.is_eq(to_code, 2))))

# A journal posting needs at least two lines and total debits == credits > 0.
def journal_balanced(+debit_cents: U32, +credit_cents: U32,
                     +line_count: U32) -> Bool:
  Bool.and(C.positive(debit_cents),
    Bool.and(U32.is_eq(debit_cents, credit_cents),
      U32.is_ge(line_count, 2)))

# Each line carries exactly one side: debit XOR credit, strictly positive.
def journal_line_ok(+debit_cents: U32, +credit_cents: U32) -> Bool:
  Bool.or(
    Bool.and(C.positive(debit_cents), U32.is_eq(credit_cents, 0)),
    Bool.and(C.positive(credit_cents), U32.is_eq(debit_cents, 0)))

# Journal status: 0 draft, 1 posted, 2 reversed, 3 voided.
# Posted entries may be reversed or voided; reversed/voided are terminal.
def journal_transition_ok(+from_code: U32, +to_code: U32) -> Bool:
  Bool.or(
    Bool.or(
      Bool.and(U32.is_eq(from_code, 0),
        Bool.or(U32.is_eq(to_code, 1), U32.is_eq(to_code, 3))),
      Bool.and(U32.is_eq(from_code, 1),
        Bool.or(U32.is_eq(to_code, 2), U32.is_eq(to_code, 3)))),
    Bool.or(
      Bool.and(U32.is_eq(from_code, 2), U32.is_eq(to_code, 2)),
      Bool.and(U32.is_eq(from_code, 3), U32.is_eq(to_code, 3))))

# Invoice/bill totals reconcile: total == net + tax, paid <= total, and a
# positive invoice is required for a posting.
def invoice_amount_ok(+net_cents: U32, +tax_cents: U32, +total_cents: U32,
                      +paid_cents: U32) -> Bool:
  Bool.and(C.positive(total_cents),
    Bool.and(U32.is_le(paid_cents, total_cents),
      U32.is_eq(total_cents, (net_cents + tax_cents : U32))))

# Tax rate 0..100% (10000 basis points), kind 0 exclusive / 1 inclusive,
# rounding 0 half_up, 1 half_even, 2 up, 3 down.
def tax_ok(+rate_bps: U32, +kind_code: U32, +rounding_code: U32) -> Bool:
  Bool.and(U32.is_le(rate_bps, 10000),
    Bool.and(C.enum_ok(kind_code, 1), C.enum_ok(rounding_code, 3)))

# Tax calculation reconciliation: gross == net + tax and tax <= gross.
def tax_calc_ok(+net_cents: U32, +tax_cents: U32, +gross_cents: U32) -> Bool:
  Bool.and(U32.is_le(tax_cents, gross_cents),
    U32.is_eq(gross_cents, (net_cents + tax_cents : U32)))

# Exchange rate is positive (1/10000 units) and bounded to avoid overflow.
def currency_ok(+rate_x10000: U32) -> Bool:
  Bool.and(C.positive(rate_x10000),
    U32.is_le(rate_x10000, 1000000000))

def payment_amount_ok(+amount_cents: U32) -> Bool:
  C.positive(amount_cents)

# A payment allocation is positive and cannot exceed either the invoice
# outstanding balance or the payment's unallocated balance.
def payment_alloc_ok(+amount_cents: U32, +outstanding_cents: U32,
                     +unallocated_cents: U32) -> Bool:
  Bool.and(C.positive(amount_cents),
    Bool.and(U32.is_le(amount_cents, outstanding_cents),
      U32.is_le(amount_cents, unallocated_cents)))
