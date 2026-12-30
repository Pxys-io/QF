# Accounting domain laws: balanced double-entry journals, period control,
# allocations and tax/amount sanity.
#
# Money is modeled as U32 integer units (smallest currency unit / cents) for
# proof purposes, matching the existing finance laws. Negativity is impossible
# by construction; these laws enforce balance, period validity and allocation
# safety.

import ./common.bend as C

# A posted journal must be balanced: debits == credits, positive, and at least
# two lines (one debit, one credit) represented by line_count > 1.
def journal_balanced_ok(+debit: U32, +credit: U32, +line_count: U32) -> Bool:
  Bool.and(C.positive(debit),
    Bool.and(U32.is_eq(debit, credit),
      U32.is_gt(line_count, 1)))

# A journal may be voided/reversed only when it is currently posted (status 1)
# and has a positive balanced amount.
def journal_reversal_ok(+status_code: U32, +debit: U32, +credit: U32) -> Bool:
  Bool.and(U32.is_eq(status_code, 1),
    Bool.and(C.positive(debit), U32.is_eq(debit, credit)))

# Period must be open (status 0=open) for posting; closed/locked periods refuse.
def period_open_ok(+status_code: U32) -> Bool:
  U32.is_eq(status_code, 0)

# Period close is allowed only from open (0) to closed (1).
def period_close_ok(+from_code: U32, +to_code: U32) -> Bool:
  Bool.and(U32.is_eq(from_code, 0), U32.is_eq(to_code, 1))

# Period reopen is allowed only from closed (1) to open (0).
def period_reopen_ok(+from_code: U32, +to_code: U32) -> Bool:
  Bool.and(U32.is_eq(from_code, 1), U32.is_eq(to_code, 0))

# Allocation must be positive and not exceed the outstanding amount.
def allocation_ok(+amount: U32, +outstanding: U32) -> Bool:
  Bool.and(C.positive(amount), U32.is_le(amount, outstanding))

# Rounded tax bounds: tax is between zero and the base (inclusive) or any
# non-negative amount (U32 excludes negatives). Used for all tax calculations
# including half-up/half-even/down rounding.
def tax_bounds_ok(+base: U32, +tax: U32) -> Bool:
  U32.is_le(tax, base)

# Tax amount must equal rounded(rate_bp * base / 10000) represented as an exact
# integer relation: tax * 10000 == base * rate_bp (basis points) for proof.
def tax_ok(+base: U32, +rate_bp: U32, +tax: U32) -> Bool:
  Bool.and(C.nonnegative(base),
    Bool.and(C.nonnegative(tax),
      U32.is_eq((tax * 10000 : U32), (base * rate_bp : U32))))

# Currency conversion: converted == amount * rate when rate is represented as an
# integer factor scaled by 10000 (amount * rate_bp / 10000).
def fx_convert_ok(+amount: U32, +rate_bp: U32, +converted: U32) -> Bool:
  Bool.and(C.nonnegative(amount),
    Bool.and(C.positive(rate_bp),
      U32.is_eq((converted * 10000 : U32), (amount * rate_bp : U32))))
