# Proof for the accounting kernel domain laws.
import Base
import ../laws/accounting.bend as D

def proof() -> Bool:
  checks : List<Bool> = [
    # Master data.
    D.master_data_ok(1, 1),
    D.master_data_ok(10, 20),
    Bool.not(D.master_data_ok(0, 1)),
    Bool.not(D.master_data_ok(1, 0)),
    # Chart of accounts.
    D.account_ok(4, 9, 0, 0),
    D.account_ok(4, 9, 4, 1),
    Bool.not(D.account_ok(0, 9, 0, 0)),
    Bool.not(D.account_ok(4, 0, 0, 0)),
    Bool.not(D.account_ok(4, 9, 5, 0)),
    Bool.not(D.account_ok(4, 9, 0, 2)),
    # Fiscal periods.
    D.period_ok(2026, 1, 1, 2026, 12, 31, 0),
    D.period_ok(2026, 2, 1, 2026, 2, 1, 1),
    D.period_ok(2026, 1, 1, 2026, 12, 31, 2),
    Bool.not(D.period_ok(2026, 0, 1, 2026, 12, 31, 0)),
    Bool.not(D.period_ok(2026, 1, 1, 2026, 13, 31, 0)),
    Bool.not(D.period_ok(2026, 12, 31, 2026, 1, 1, 0)),
    Bool.not(D.period_ok(2026, 1, 1, 2026, 12, 31, 3)),
    Bool.not(D.period_ok(2026, 12, 31, 2025, 1, 1, 0)),
    # Period transitions.
    D.period_transition_ok(0, 1),
    D.period_transition_ok(0, 2),
    D.period_transition_ok(1, 2),
    D.period_transition_ok(2, 2),
    Bool.not(D.period_transition_ok(1, 0)),
    Bool.not(D.period_transition_ok(2, 0)),
    Bool.not(D.period_transition_ok(2, 1)),
    Bool.not(D.period_transition_ok(0, 3)),
    # Balanced journals.
    D.journal_balanced(10000, 10000, 2),
    D.journal_balanced(10000, 10000, 3),
    Bool.not(D.journal_balanced(0, 0, 2)),
    Bool.not(D.journal_balanced(10000, 9999, 2)),
    Bool.not(D.journal_balanced(10000, 10000, 1)),
    Bool.not(D.journal_balanced(10000, 10000, 0)),
    # Journal lines.
    D.journal_line_ok(100, 0),
    D.journal_line_ok(0, 100),
    Bool.not(D.journal_line_ok(0, 0)),
    Bool.not(D.journal_line_ok(100, 100)),
    # Journal transitions.
    D.journal_transition_ok(0, 1),
    D.journal_transition_ok(0, 3),
    D.journal_transition_ok(1, 2),
    D.journal_transition_ok(1, 3),
    D.journal_transition_ok(2, 2),
    D.journal_transition_ok(3, 3),
    Bool.not(D.journal_transition_ok(1, 0)),
    Bool.not(D.journal_transition_ok(2, 1)),
    Bool.not(D.journal_transition_ok(3, 0)),
    Bool.not(D.journal_transition_ok(0, 2)),
    # Invoice/bill reconciliation.
    D.invoice_amount_ok(10000, 1500, 11500, 0),
    D.invoice_amount_ok(10000, 1500, 11500, 11500),
    Bool.not(D.invoice_amount_ok(10000, 1500, 11501, 0)),
    Bool.not(D.invoice_amount_ok(10000, 1500, 11500, 11501)),
    Bool.not(D.invoice_amount_ok(0, 0, 0, 0)),
    # Tax codes.
    D.tax_ok(0, 0, 0),
    D.tax_ok(1500, 1, 3),
    D.tax_ok(10000, 0, 2),
    Bool.not(D.tax_ok(10001, 0, 0)),
    Bool.not(D.tax_ok(1500, 2, 0)),
    Bool.not(D.tax_ok(1500, 0, 4)),
    # Tax calculation reconciliation.
    D.tax_calc_ok(10000, 1500, 11500),
    D.tax_calc_ok(10000, 0, 10000),
    Bool.not(D.tax_calc_ok(10000, 1500, 11501)),
    Bool.not(D.tax_calc_ok(10000, 12000, 11500)),
    # Currency rates.
    D.currency_ok(10000),
    D.currency_ok(1),
    D.currency_ok(1000000000),
    Bool.not(D.currency_ok(0)),
    Bool.not(D.currency_ok(1000000001)),
    # Payments and allocations.
    D.payment_amount_ok(1),
    D.payment_amount_ok(500000),
    Bool.not(D.payment_amount_ok(0)),
    D.payment_alloc_ok(5000, 10000, 10000),
    D.payment_alloc_ok(10000, 10000, 10000),
    Bool.not(D.payment_alloc_ok(0, 10000, 10000)),
    Bool.not(D.payment_alloc_ok(10001, 10000, 10000)),
    Bool.not(D.payment_alloc_ok(10001, 20000, 10000))
  ]
  List.all(&1, Bool, b => b, checks)
