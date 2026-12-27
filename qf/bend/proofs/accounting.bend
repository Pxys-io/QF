# Proof for the accounting domain laws.
import Base
import ../laws/accounting.bend as A

def proof() -> Bool:
  checks : List<Bool> = [
    # Journal line: exactly one side.
    A.journal_line_ok(10000, 0),
    A.journal_line_ok(0, 10000),
    Bool.not(A.journal_line_ok(10000, 10000)),
    Bool.not(A.journal_line_ok(0, 0)),
    Bool.not(A.journal_line_ok(2000000001, 0)),

    # Balanced journal.
    A.journal_balanced(10000, 10000, 2),
    A.journal_balanced(25050, 25050, 4),
    Bool.not(A.journal_balanced(10000, 9999, 2)),
    Bool.not(A.journal_balanced(0, 0, 2)),
    Bool.not(A.journal_balanced(10000, 10000, 1)),

    # Period status / posting / transitions.
    A.period_status_ok(0),
    A.period_status_ok(2),
    Bool.not(A.period_status_ok(3)),
    A.period_open_for_posting(0),
    Bool.not(A.period_open_for_posting(1)),
    Bool.not(A.period_open_for_posting(2)),
    A.period_transition_ok(0, 1),
    A.period_transition_ok(1, 2),
    A.period_transition_ok(2, 2),
    Bool.not(A.period_transition_ok(1, 0)),
    Bool.not(A.period_transition_ok(0, 2)),
    Bool.not(A.period_transition_ok(2, 0)),

    # Journal status transitions.
    A.journal_transition_ok(0, 1),
    A.journal_transition_ok(1, 2),
    Bool.not(A.journal_transition_ok(1, 0)),
    Bool.not(A.journal_transition_ok(2, 1)),

    # Allocation.
    A.allocation_ok(5000, 10000, 8000),
    A.allocation_ok(5000, 5000, 5000),
    Bool.not(A.allocation_ok(0, 10000, 8000)),
    Bool.not(A.allocation_ok(5001, 5000, 8000)),
    Bool.not(A.allocation_ok(8001, 10000, 8000)),

    # Payment amount.
    A.payment_amount_ok(1),
    A.payment_amount_ok(2000000000),
    Bool.not(A.payment_amount_ok(0)),

    # Document totals.
    A.document_totals_ok(10000, 1500, 11500, 5000, 6500),
    A.document_totals_ok(10000, 0, 10000, 10000, 0),
    Bool.not(A.document_totals_ok(10000, 1500, 11600, 5000, 6600)),
    Bool.not(A.document_totals_ok(10000, 1500, 11500, 12000, 0)),

    # Tax exclusive (10% of 100.00 = 10.00).
    A.tax_exclusive_ok(10000, 1000, 1000),
    # 15% of 99.99 = 14.9985 -> 15.00
    A.tax_exclusive_ok(9999, 1500, 1500),
    # zero rate
    A.tax_exclusive_ok(10000, 0, 0),
    Bool.not(A.tax_exclusive_ok(10000, 1000, 999)),
    Bool.not(A.tax_exclusive_ok(10000, 1000, 1001)),

    # Currency conversion: 100.00 EUR * 1.1000 = 110.00 USD
    A.currency_convert_ok(10000, 11000, 11000),
    # 33.33 * 1.2345 => 41.146185 -> 41.15
    A.currency_convert_ok(3333, 12345, 4115),
    Bool.not(A.currency_convert_ok(10000, 11000, 10999)),
    Bool.not(A.currency_convert_ok(10000, 0, 0)),

    # Revaluation.
    A.revaluation_ok(500, 500, 500),
    Bool.not(A.revaluation_ok(0, 0, 0)),
    Bool.not(A.revaluation_ok(500, 500, 400))
  ]
  List.all(&1, Bool, b => b, checks)
