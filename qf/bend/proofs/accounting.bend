# Proof for the accounting domain laws.
import Base
import ../laws/accounting.bend as A

def proof() -> Bool:
  checks : List<Bool> = [
    # Balanced journals.
    A.journal_balanced_ok(100, 100, 2),
    A.journal_balanced_ok(250, 250, 4),
    Bool.not(A.journal_balanced_ok(100, 99, 2)),
    Bool.not(A.journal_balanced_ok(0, 0, 2)),
    Bool.not(A.journal_balanced_ok(100, 100, 1)),
    # Reversal / void.
    A.journal_reversal_ok(1, 100, 100),
    Bool.not(A.journal_reversal_ok(0, 100, 100)),
    Bool.not(A.journal_reversal_ok(1, 100, 99)),
    # Period control.
    A.period_open_ok(0),
    Bool.not(A.period_open_ok(1)),
    A.period_close_ok(0, 1),
    Bool.not(A.period_close_ok(1, 1)),
    Bool.not(A.period_close_ok(0, 0)),
    A.period_reopen_ok(1, 0),
    Bool.not(A.period_reopen_ok(0, 0)),
    Bool.not(A.period_reopen_ok(1, 1)),
    # Allocations.
    A.allocation_ok(50, 100),
    A.allocation_ok(100, 100),
    Bool.not(A.allocation_ok(0, 100)),
    Bool.not(A.allocation_ok(101, 100)),
    # Tax / FX (basis-point exact relation).
    A.tax_bounds_ok(1000, 150),
    Bool.not(A.tax_bounds_ok(1000, 1001)),
    A.tax_bounds_ok(0, 0),
    A.tax_ok(1000, 1500, 150),
    Bool.not(A.tax_ok(1000, 1500, 151)),
    A.fx_convert_ok(100, 15000, 150),
    Bool.not(A.fx_convert_ok(100, 15000, 151))
  ]
  List.all(&1, Bool, b => b, checks)
