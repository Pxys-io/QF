"""Patient billing helpers: one open draft invoice per patient/visit."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from hms.extensions import db
from hms.models import Billing, Patient
from hms.utils import generate_invoice_number


def _decimal(value) -> Decimal:
    try:
        return Decimal(str(value or 0))
    except Exception:
        return Decimal('0')


def recalculate_bill(bill: Billing) -> None:
    services = list(bill.services or [])
    total = sum((_decimal(item.get('total')) for item in services), Decimal('0'))
    bill.services = services
    bill.total_amount = total
    paid = _decimal(bill.paid_amount)
    if bill.payment_status == 'draft' and paid <= 0:
        bill.payment_status = 'draft'
    elif total <= 0:
        bill.payment_status = 'draft' if paid <= 0 else 'paid'
    elif paid >= total:
        bill.payment_status = 'paid'
    elif paid > 0:
        bill.payment_status = 'partial'
    else:
        bill.payment_status = 'pending'


def ensure_draft_bill(patient: Patient, encounter_id: int | None = None,
                      user_id: int | None = None) -> Billing:
    """Return the patient's open draft bill, creating one when needed."""
    bill = (Billing.query
            .filter_by(patient_id=patient.id, payment_status='draft')
            .order_by(Billing.id.desc()).first())
    if bill is not None:
        if encounter_id and not bill.encounter_id:
            bill.encounter_id = encounter_id
        return bill
    bill = Billing(
        patient_id=patient.id,
        encounter_id=encounter_id,
        invoice_number=generate_invoice_number(),
        invoice_date=date.today(),
        total_amount=0,
        paid_amount=0,
        payment_status='draft',
        due_date=date.today() + timedelta(days=30),
        services=[],
        created_by=user_id,
    )
    db.session.add(bill)
    db.session.flush()
    return bill


def add_bill_line(bill: Billing, name: str, unit_price, quantity: int = 1,
                  code: str | None = None) -> None:
    """Merge a charge into the draft bill and recompute the total."""
    services = list(bill.services or [])
    price = _decimal(unit_price)
    quantity = max(int(quantity or 1), 1)
    for item in services:
        if ((item.get('code') or '') == (code or '')
                and item.get('name') == name
                and _decimal(item.get('amount')) == price):
            item['quantity'] = int(item.get('quantity') or 0) + quantity
            item['total'] = float(price * item['quantity'])
            break
    else:
        services.append({'code': code or '', 'name': name,
                         'amount': float(price), 'quantity': quantity,
                         'total': float(price * quantity)})
    bill.services = services
    recalculate_bill(bill)
