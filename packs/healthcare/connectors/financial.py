"""Financial Qrokflow commands."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from hms.capabilities.registry import WorkflowError, command
from hms.capabilities.registry import domain_command
from hms.extensions import db
from hms.models import Billing, Claim, ClaimLine, Payment
from packs.healthcare.services.billing import add_bill_line, recalculate_bill
from packs.healthcare.services.encounters import ensure_encounter, record_event
from hms.utils import (generate_invoice_number, generate_receipt_number,
                       has_permission, log_audit_event)


def _require(actor, permission):
    """Server-side guard for a money-handling command.

    The page action is also permission-gated, but a command can be reached from
    more than one action. This check keeps the separation of duties even when a
    caller submits the action endpoint directly.
    """
    if not has_permission(actor, permission):
        raise WorkflowError('You do not have permission to perform this action.')


def _list(data, key):
    value = data.get(key)
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _decimal(value, label):
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise WorkflowError(f'{label} must be a valid amount.') from exc


@domain_command('domain.finance', 'billing.invoice.create')
def create_bill(context, data):
    actor = context.get('actor')
    _require(actor, 'create_bill')
    patient_id = data.get('patient_id')
    if not patient_id:
        raise WorkflowError('Patient is required.')
    names = _list(data, 'service_name')
    amounts = _list(data, 'service_amount')
    quantities = _list(data, 'service_quantity')
    services = []
    total = Decimal('0.00')
    for index, name in enumerate(names):
        if not name:
            continue
        amount = _decimal(amounts[index] if index < len(amounts) else 0, 'Service amount')
        quantity = int(quantities[index] if index < len(quantities) and quantities[index] else 1)
        line_total = amount * quantity
        services.append({'name': name, 'amount': float(amount), 'quantity': quantity,
                         'total': float(line_total)})
        total += line_total
    if not services:
        raise WorkflowError('Add at least one billable service.')
    try:
        invoice_date = date.fromisoformat(
            data.get('invoice_date') or date.today().isoformat())
    except ValueError as exc:
        raise WorkflowError('Invoice date must use YYYY-MM-DD.') from exc
    encounter = ensure_encounter(int(patient_id), 'outpatient', data=data, actor=actor)
    bill = (Billing.query
            .filter_by(patient_id=int(patient_id), payment_status='draft')
            .order_by(Billing.id.desc()).first())
    if bill is None:
        bill = Billing(
            patient_id=int(patient_id),
            encounter_id=encounter.id,
            invoice_number=generate_invoice_number(),
            invoice_date=invoice_date,
            total_amount=0,
            due_date=invoice_date + timedelta(days=30),
            services=[],
            created_by=getattr(actor, 'id', None),
        )
        db.session.add(bill)
        db.session.flush()
    else:
        bill.invoice_date = invoice_date
        bill.due_date = invoice_date + timedelta(days=30)
        if not bill.encounter_id:
            bill.encounter_id = encounter.id
    for item in services:
        add_bill_line(bill, item['name'], item['amount'],
                      item.get('quantity', 1), code=item.get('code'))
    bill.invoice_date = invoice_date
    bill.due_date = invoice_date + timedelta(days=30)
    recalculate_bill(bill)
    record_event(encounter, 'invoice',
                 f'Invoice {bill.invoice_number} created.', actor)
    log_audit_event('billing', bill.id, 'CREATE', new_values={
        'invoice_number': bill.invoice_number,
        'patient_id': bill.patient_id,
        'encounter_id': encounter.id,
        'total_amount': float(bill.total_amount),
    }, user_id=getattr(actor, 'id', None))
    return {'bill_id': bill.id, 'patient_id': bill.patient_id,
            'encounter_id': encounter.id,
            'invoice_number': bill.invoice_number}


@domain_command('domain.finance', 'billing.invoice.payment')
def process_payment(context, data):
    actor = context.get('actor')
    _require(actor, 'process_payment')
    bill = db.session.get(Billing, int(data.get('bill_id') or 0))
    if bill is None:
        raise WorkflowError('Bill not found.')
    amount = _decimal(data.get('payment_amount'), 'Payment amount')
    if amount <= 0:
        raise WorkflowError('Payment amount must be greater than zero.')
    method = data.get('payment_method') or data.get('method') or 'cash'
    if method == 'deposit':
        balance = deposit_balance(bill.patient_id)
        if amount > balance:
            raise WorkflowError(
                f'Deposit balance is {balance:.2f}; {amount:.2f} requested.')
    old_paid = bill.paid_amount or Decimal('0')
    old_status = bill.payment_status
    bill.paid_amount = old_paid + amount
    if bill.paid_amount >= bill.total_amount:
        bill.payment_status = 'paid'
    elif bill.paid_amount > 0:
        bill.payment_status = 'partial'
    payment = Payment(
        patient_id=bill.patient_id, encounter_id=bill.encounter_id,
        bill_id=bill.id, direction='payment', amount=amount, method=method,
        payer_type=data.get('payer_type') or method,
        payer_name=data.get('payer_name'),
        payer_reference=data.get('payer_reference') or data.get('reference'),
        notes=data.get('notes'), receipt_number=generate_receipt_number(),
        created_by=getattr(actor, 'id', None))
    db.session.add(payment)
    db.session.flush()
    log_audit_event('billing', bill.id, 'PAYMENT',
                    old_values={'paid_amount': float(old_paid), 'payment_status': old_status},
                    new_values={'paid_amount': float(bill.paid_amount),
                                'payment_status': bill.payment_status,
                                'payment_amount': float(amount),
                                'payment_method': method,
                                'receipt_number': payment.receipt_number},
                    user_id=getattr(actor, 'id', None))
    return {'bill_id': bill.id, 'patient_id': bill.patient_id,
            'payment_id': payment.id,
            'receipt_number': payment.receipt_number,
            'balance': float(deposit_balance(bill.patient_id)),
            'message': f'Payment recorded. Receipt {payment.receipt_number}.'}


def deposit_balance(patient_id):
    """Current patient deposit balance."""
    from sqlalchemy import func
    deposits = db.session.query(
        func.coalesce(func.sum(Payment.amount), 0)).filter(
        Payment.patient_id == int(patient_id),
        Payment.direction == 'deposit').scalar() or 0
    applied = db.session.query(
        func.coalesce(func.sum(Payment.amount), 0)).filter(
        Payment.patient_id == int(patient_id),
        Payment.direction == 'payment',
        Payment.method == 'deposit').scalar() or 0
    refunds = db.session.query(
        func.coalesce(func.sum(Payment.amount), 0)).filter(
        Payment.patient_id == int(patient_id),
        Payment.direction == 'refund').scalar() or 0
    return Decimal(str(deposits)) - Decimal(str(applied)) - Decimal(str(refunds))


@domain_command('domain.finance', 'billing.deposit.receive')
def receive_deposit(context, data):
    actor = context.get('actor')
    _require(actor, 'manage_deposits')
    patient_id = data.get('patient_id')
    if not patient_id:
        raise WorkflowError('Patient is required.')
    amount = _decimal(data.get('amount'), 'Deposit amount')
    if amount <= 0:
        raise WorkflowError('Deposit amount must be greater than zero.')
    method = data.get('method') or 'cash'
    payment = Payment(
        patient_id=int(patient_id), direction='deposit', amount=amount,
        method=method, payer_type=data.get('payer_type') or method,
        payer_name=data.get('payer_name'), payer_reference=data.get('reference'),
        notes=data.get('notes'), receipt_number=generate_receipt_number(),
        created_by=getattr(actor, 'id', None))
    db.session.add(payment)
    db.session.flush()
    log_audit_event('payments', payment.id, 'CREATE',
                    new_values={'direction': 'deposit',
                                'amount': float(amount), 'method': method,
                                'patient_id': int(patient_id)},
                    user_id=getattr(actor, 'id', None))
    return {'payment_id': payment.id,
            'receipt_number': payment.receipt_number,
            'balance': float(deposit_balance(patient_id)),
            'message': f'Deposit received. Receipt {payment.receipt_number}.'}


@domain_command('domain.finance', 'billing.deposit.refund')
def refund_deposit(context, data):
    actor = context.get('actor')
    _require(actor, 'manage_deposits')
    patient_id = data.get('patient_id')
    if not patient_id:
        raise WorkflowError('Patient is required.')
    balance = deposit_balance(patient_id)
    amount = _decimal(data.get('amount') or balance, 'Refund amount')
    if amount <= 0 or amount > balance:
        raise WorkflowError(f'Refund must be between 0.01 and {balance:.2f}.')
    payment = Payment(
        patient_id=int(patient_id), direction='refund', amount=amount,
        method=data.get('method') or 'cash', payer_type='patient',
        payer_reference=data.get('reference'), notes=data.get('notes'),
        receipt_number=generate_receipt_number(),
        created_by=getattr(actor, 'id', None))
    db.session.add(payment)
    db.session.flush()
    return {'payment_id': payment.id,
            'receipt_number': payment.receipt_number,
            'balance': float(deposit_balance(patient_id)),
            'message': f'Refund issued. Receipt {payment.receipt_number}.'}


@domain_command('domain.finance', 'billing.invoice.update')
def update_bill(context, data):
    actor = context.get('actor')
    _require(actor, 'edit_bill')
    bill = db.session.get(Billing, int(data.get('bill_id') or 0))
    if bill is None:
        raise WorkflowError('Invoice not found.')
    names = _list(data, 'service_name')
    codes = _list(data, 'service_code')
    amounts = _list(data, 'service_amount')
    quantities = _list(data, 'service_quantity')
    services = []
    for index, name in enumerate(names):
        name = (name or '').strip()
        if not name:
            continue
        amount = _decimal(amounts[index] if index < len(amounts) else 0,
                          'Service price')
        try:
            quantity = int(quantities[index] if index < len(quantities) else 1)
        except (TypeError, ValueError) as exc:
            raise WorkflowError('Quantity must be a whole number.') from exc
        if quantity < 1:
            raise WorkflowError('Quantity must be at least 1.')
        code = (codes[index] if index < len(codes) else '').strip()
        services.append({'code': code, 'name': name,
                         'amount': float(amount), 'quantity': quantity,
                         'total': float(amount * quantity)})
    if not services:
        raise WorkflowError('Add at least one billable service.')
    try:
        invoice_date = date.fromisoformat(
            data.get('invoice_date') or bill.invoice_date.isoformat())
    except ValueError as exc:
        raise WorkflowError('Invoice date must use YYYY-MM-DD.') from exc
    bill.invoice_date = invoice_date
    bill.services = services
    recalculate_bill(bill)
    claim = Claim.query.filter_by(billing_id=bill.id).first()
    if claim is not None and claim.status in ('draft', 'ready', 'hold'):
        ClaimLine.query.filter_by(claim_id=claim.id).delete(
            synchronize_session=False)
        for item in services:
            db.session.add(ClaimLine(
                claim_id=claim.id, service_code=item.get('code'),
                description=item['name'], quantity=item['quantity'],
                unit_price=_decimal(item['amount']),
                total=_decimal(item['total']), trigger_source='invoice_edit'))
        claim.total_amount = _decimal(bill.total_amount)
    log_audit_event('billing', bill.id, 'UPDATE',
                    new_values={'total_amount': float(bill.total_amount),
                                'services': services,
                                'payment_status': bill.payment_status},
                    user_id=getattr(actor, 'id', None))
    return {'bill_id': bill.id, 'patient_id': bill.patient_id,
            'message': 'Invoice lines updated.'}
