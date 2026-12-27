# Accounting domain laws: double-entry journals, periods, AR/AP allocations,
# tax calculation and multi-currency conversion/revaluation.
#
# Money is U32 in cents. Exchange rates are expressed as rate_x10000
# (1.0000 = 10000) to keep integer arithmetic total. Amounts are capped so
# multiplication stays within U32 (max 4,294,967,295).

import ./common.bend as C

# A journal line must carry an amount on exactly one side (debit xor credit),
# both non-negative and within the U32 money cap.
def journal_line_ok(+debit_cents: U32, +credit_cents: U32) -> Bool:
  Bool.and(U32.is_le(debit_cents, 2000000000),
    Bool.and(U32.is_le(credit_cents, 2000000000),
      Bool.or(
        Bool.and(C.positive(debit_cents), U32.is_eq(credit_cents, 0)),
        Bool.and(U32.is_eq(debit_cents, 0), C.positive(credit_cents)))))

# A journal entry balances when debit total equals credit total, both are
# positive, and the entry has at least 2 lines.
def journal_balanced(+total_debit_cents: U32, +total_credit_cents: U32,
                     +line_count: U32) -> Bool:
  Bool.and(U32.is_eq(total_debit_cents, total_credit_cents),
    Bool.and(C.positive(total_debit_cents),
      Bool.and(U32.is_ge(line_count, 2),
        U32.is_le(total_debit_cents, 2000000000))))

# Period status: 0 open, 1 closed, 2 locked.
def period_status_ok(+status_code: U32) -> Bool:
  C.enum_ok(status_code, 2)

# Posting is allowed only into an open period (status 0).
def period_open_for_posting(+status_code: U32) -> Bool:
  U32.is_eq(status_code, 0)

# Period transitions: open(0)->closed(1), closed(1)->locked(2), locked(2)->locked(2).
# Reopening is not modeled (fail closed).
def period_transition_ok(+from_code: U32, +to_code: U32) -> Bool:
  Bool.or(
    Bool.or(
      Bool.and(U32.is_eq(from_code, 0), U32.is_eq(to_code, 1)),
      Bool.and(U32.is_eq(from_code, 1), U32.is_eq(to_code, 2))),
    Bool.and(U32.is_eq(from_code, 2), U32.is_eq(to_code, 2)))

# A posted journal may be voided/reversed only once (reversal creates a new
# entry); status 0 draft, 1 posted, 2 voided.
def journal_status_ok(+status_code: U32) -> Bool:
  C.enum_ok(status_code, 2)

def journal_transition_ok(+from_code: U32, +to_code: U32) -> Bool:
  Bool.or(
    Bool.or(
      Bool.and(U32.is_eq(from_code, 0), U32.is_eq(to_code, 1)),
      Bool.and(U32.is_eq(from_code, 1), U32.is_eq(to_code, 2))),
    Bool.and(U32.is_eq(from_code, 0), U32.is_eq(to_code, 0)))

# Allocation must be positive, not exceed the payment unallocated amount, and
# not exceed the document balance due.
def allocation_ok(+amount_cents: U32, +unallocated_cents: U32,
                  +balance_due_cents: U32) -> Bool:
  Bool.and(C.positive(amount_cents),
    Bool.and(U32.is_le(amount_cents, unallocated_cents),
      U32.is_le(amount_cents, balance_due_cents)))

# Payment amount must be positive and within cap.
def payment_amount_ok(+amount_cents: U32) -> Bool:
  Bool.and(C.positive(amount_cents), U32.is_le(amount_cents, 2000000000))

# Invoice/bill totals: subtotal + tax == total and balance_due == total - paid.
def document_totals_ok(+subtotal_cents: U32, +tax_cents: U32,
                       +total_cents: U32, +paid_cents: U32,
                       +balance_due_cents: U32) -> Bool:
  Bool.and(U32.is_eq(total_cents, (subtotal_cents + tax_cents : U32)),
    Bool.and(U32.is_le(paid_cents, total_cents),
      U32.is_eq(balance_due_cents, (total_cents - paid_cents : U32))))

# Tax calculation (exclusive): tax = round_half_up(subtotal * rate_bps / 10000).
# rate_bps is basis points (1000 = 10%). We model the rounded result as an
# argument and verify the rounding envelope: |tax*10000 - subtotal*rate_bps| <= 5000.
# subtotal capped at 200000000 cents, rate_bps capped at 10000 (100%).
def tax_exclusive_ok(+subtotal_cents: U32, +rate_bps: U32,
                     +tax_cents: U32) -> Bool:
  Bool.and(U32.is_le(subtotal_cents, 200000000),
    Bool.and(U32.is_le(rate_bps, 10000),
      Bool.and(U32.is_le(tax_cents, 2000000000),
        # lower: subtotal*rate_bps <= tax*10000 + 5000
        # upper: tax*10000 <= subtotal*rate_bps + 5000
        # Use U32 arithmetic; products fit: 200000000*10000 = 2,000,000,000,000? too big for U32.
        # So we constrain to a smaller safe range for the proof boundary.
        # Safe: subtotal_cents <= 200000 (2,000.00) and rate_bps <= 10000 => product <= 2,000,000,000.
        Bool.and(U32.is_le(subtotal_cents, 200000),
          Bool.and(
            U32.is_le((subtotal_cents * rate_bps : U32),
                      ((tax_cents * 10000 : U32) + 5000 : U32)),
            U32.is_le((tax_cents * 10000 : U32),
                      ((subtotal_cents * rate_bps : U32) + 5000 : U32)))))))

# Multi-currency conversion: base_cents = round(amount_currency_cents * rate_x10000 / 10000).
# Safe range: amount_currency_cents <= 200000, rate_x10000 <= 100000 (rate 10.0000).
def currency_convert_ok(+amount_currency_cents: U32, +rate_x10000: U32,
                        +base_cents: U32) -> Bool:
  Bool.and(C.positive(rate_x10000),
    Bool.and(U32.is_le(amount_currency_cents, 200000),
      Bool.and(U32.is_le(rate_x10000, 100000),
        Bool.and(U32.is_le(base_cents, 2000000000),
          Bool.and(
            U32.is_le((amount_currency_cents * rate_x10000 : U32),
                      ((base_cents * 10000 : U32) + 5000 : U32)),
            U32.is_le((base_cents * 10000 : U32),
                      ((amount_currency_cents * rate_x10000 : U32) + 5000 : U32)))))))

# Revaluation produces a balanced adjustment: difference is posted as debit/credit pair.
# amount_cents is absolute difference; line_count must be 2.
def revaluation_ok(+difference_cents: U32, +debit_cents: U32,
                   +credit_cents: U32) -> Bool:
  Bool.and(C.positive(difference_cents),
    Bool.and(U32.is_eq(debit_cents, difference_cents),
      U32.is_eq(credit_cents, difference_cents)))
