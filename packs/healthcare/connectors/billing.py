"""Billing capabilities used by Qrokflow definitions."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from hms.extensions import db
from hms.models import Billing
from hms.utils import generate_invoice_number, has_permission
from hms.capabilities.registry import command, WorkflowError
from hms.capabilities.registry import domain_command


def _require(actor, permission):
    if not has_permission(actor, permission):
        raise WorkflowError('You do not have permission to perform this action.')


def _decimal(value, field: str) -> Decimal:
    try:
        return Decimal(str(value or '0'))
    except (InvalidOperation, ValueError) as exc:
        raise WorkflowError(f'{field} must be a valid amount.') from exc


@domain_command('domain.finance', 'billing.create')
def create_bill(context: dict, data: dict) -> dict:
    _require(context.get('actor'), 'create_bill')
    patient = context.get('patient')
    if patient is None:
        raise WorkflowError('A patient is required before billing.')

    service_name = (data.get('service_name') or '').strip()
    if not service_name:
        raise WorkflowError('A service or fee description is required.')

    amount = _decimal(data.get('service_amount'), 'Service amount')
    quantity = int(data.get('service_quantity') or 1)
    total = amount * quantity
    paid = _decimal(data.get('payment_amount'), 'Payment amount')
    if paid < 0:
        raise WorkflowError('Payment amount cannot be negative.')
    if paid > total:
        raise WorkflowError('Payment cannot exceed the total amount.')

    invoice_date = data.get('invoice_date') or date.today().isoformat()
    try:
        invoice_date = date.fromisoformat(invoice_date)
    except ValueError as exc:
        raise WorkflowError('Invoice date must use YYYY-MM-DD.') from exc

    bill = Billing(
        patient_id=patient.id,
        invoice_number=generate_invoice_number(),
        invoice_date=invoice_date,
        due_date=invoice_date + timedelta(days=30),
        total_amount=total,
        paid_amount=paid,
        payment_status='paid' if paid >= total else ('partial' if paid > 0 else 'pending'),
        services=[{
            'name': service_name,
            'amount': float(amount),
            'quantity': quantity,
            'total': float(total),
        }],
        created_by=getattr(context.get('actor'), 'id', None),
    )
    db.session.add(bill)
    db.session.flush()
    return {
        'bill_id': bill.id,
        'invoice_number': bill.invoice_number,
        'balance': float(total - paid),
    }
