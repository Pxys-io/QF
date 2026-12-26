# Proof for the finance domain laws.
import Base
import ../laws/finance.bend as D

def proof() -> Bool:
  checks : List<Bool> = [
    # Payments and refunds.
    D.payment_ok(50, 180, 100),
    D.payment_ok(80, 180, 100),
    Bool.not(D.payment_ok(0, 180, 100)),
    Bool.not(D.payment_ok(81, 180, 100)),
    Bool.not(D.payment_ok(50, 180, 181)),
    D.refund_ok(20, 100),
    D.refund_ok(100, 100),
    Bool.not(D.refund_ok(0, 100)),
    Bool.not(D.refund_ok(101, 100)),
    D.deposit_ok(20, 100),
    Bool.not(D.deposit_ok(0, 100)),
    Bool.not(D.deposit_ok(101, 100)),
    # Invoice reconciliation.
    D.invoice_ok(300, 100, 3, 300),
    D.invoice_ok(0, 0, 0, 0),
    Bool.not(D.invoice_ok(300, 100, 0, 300)),
    Bool.not(D.invoice_ok(300, 100, 3, 299)),
    Bool.not(D.invoice_ok(300, 301, 3, 300)),
    Bool.not(D.invoice_ok(0, 0, 1, 0)),
    D.invoice_line_ok(3, 100, 300),
    Bool.not(D.invoice_line_ok(0, 100, 0)),
    Bool.not(D.invoice_line_ok(3, 0, 0)),
    Bool.not(D.invoice_line_ok(3, 100, 299)),
    # Claim reconciliation and lines.
    D.claim_ok(300, 300, 200),
    Bool.not(D.claim_ok(300, 299, 200)),
    Bool.not(D.claim_ok(300, 300, 301)),
    D.claim_line_ok(2, 50, 100),
    Bool.not(D.claim_line_ok(0, 50, 0)),
    Bool.not(D.claim_line_ok(2, 0, 0)),
    Bool.not(D.claim_line_ok(2, 50, 99)),
    D.claim_response_ok(200, 300, 4),
    D.claim_response_ok(300, 300, 6),
    Bool.not(D.claim_response_ok(301, 300, 4)),
    Bool.not(D.claim_response_ok(200, 300, 7)),
    # Claim status transitions.
    D.claim_transition_ok(0, 1),
    D.claim_transition_ok(0, 5),
    D.claim_transition_ok(0, 6),
    D.claim_transition_ok(1, 2),
    D.claim_transition_ok(1, 5),
    D.claim_transition_ok(1, 6),
    D.claim_transition_ok(2, 3),
    D.claim_transition_ok(2, 4),
    D.claim_transition_ok(2, 5),
    D.claim_transition_ok(3, 2),
    D.claim_transition_ok(3, 6),
    D.claim_transition_ok(5, 1),
    D.claim_transition_ok(5, 2),
    D.claim_transition_ok(5, 6),
    Bool.not(D.claim_transition_ok(0, 2)),
    Bool.not(D.claim_transition_ok(4, 0)),
    Bool.not(D.claim_transition_ok(2, 1)),
    Bool.not(D.claim_transition_ok(6, 0)),
    Bool.not(D.claim_transition_ok(1, 1)),
    # Prior auth, charge rules and payers.
    D.prior_auth_ok(0, 0),
    D.prior_auth_ok(100, 4),
    Bool.not(D.prior_auth_ok(100, 5)),
    D.charge_ok(0, 1),
    D.charge_ok(500, 1000),
    Bool.not(D.charge_ok(0, 0)),
    Bool.not(D.charge_ok(0, 1001)),
    D.payer_ok(5),
    Bool.not(D.payer_ok(0))
  ]
  List.all(&1, Bool, b => b, checks)
