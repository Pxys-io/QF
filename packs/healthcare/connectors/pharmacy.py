"""Pharmacy stock, dispensing and stock-ledger capabilities."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import func

from hms.capabilities.registry import WorkflowError, command
from hms.capabilities.registry import domain_command
from hms.extensions import db
from hms.models import (Encounter, Medication, MedicationAdministration,
                        PharmacyDispense, PharmacyStock, PharmacyStockMovement,
                        ServiceQueue)
from packs.healthcare.services.dictionaries import ensure_medications
from packs.healthcare.services.encounters import record_event
from hms.utils import has_permission, log_audit_event


def _require(actor, permission,
             message='You do not have permission to perform this action.'):
    if actor is not None and not has_permission(actor, permission):
        raise WorkflowError(message)


def _medication(value):
    ensure_medications()
    if value in (None, ''):
        raise WorkflowError('Medication is required.')
    if str(value).isdigit():
        medication = db.session.get(Medication, int(value))
    else:
        medication = Medication.query.filter(
            func.lower(Medication.name) == str(value).strip().lower()).first()
    if medication is None:
        raise WorkflowError('Medication not found in the formulary.')
    return medication


def available_quantity(medication_id, dispensary=None):
    query = PharmacyStock.query.filter(PharmacyStock.medication_id == medication_id,
                                       PharmacyStock.quantity > 0)
    if dispensary:
        query = query.filter_by(dispensary=dispensary)
    return int(query.with_entities(
        func.coalesce(func.sum(PharmacyStock.quantity), 0)).scalar() or 0)


def _complete_pharmacy_queue(encounter_id):
    if not encounter_id:
        return
    entry = (ServiceQueue.query
             .filter_by(encounter_id=encounter_id, queue_type='pharmacy')
             .filter(ServiceQueue.status.in_(('waiting', 'called')))
             .order_by(ServiceQueue.arrival_time.desc()).first())
    if entry is None:
        return
    remaining = (PharmacyDispense.query
                 .filter(PharmacyDispense.encounter_id == encounter_id,
                         PharmacyDispense.status.in_(('pending', 'prepared',
                                                      'partial')))
                 .count())
    if remaining == 0:
        entry.status = 'completed'
        entry.completed_at = datetime.now()


@domain_command('domain.clinical', 'pharmacy.stock.receive')
def receive_stock(context, data):
    actor = context.get('actor')
    _require(actor, 'manage_pharmacy_stock')
    medication = _medication(data.get('medication_id') or data.get('medication_name'))
    try:
        quantity = int(data.get('quantity') or 0)
    except (TypeError, ValueError) as exc:
        raise WorkflowError('Quantity must be a whole number.') from exc
    if quantity <= 0:
        raise WorkflowError('Quantity must be greater than zero.')
    dispensary = (data.get('dispensary') or 'Main pharmacy').strip()
    batch = (data.get('batch') or '').strip() or None
    expiry = None
    if data.get('expiry_date'):
        try:
            expiry = date.fromisoformat(data['expiry_date'])
        except ValueError as exc:
            raise WorkflowError('Expiry must use YYYY-MM-DD.') from exc
    stock = (PharmacyStock.query
             .filter_by(medication_id=medication.id, dispensary=dispensary,
                        batch=batch, expiry_date=expiry)
             .first())
    if stock is None:
        stock = PharmacyStock(medication_id=medication.id,
                              dispensary=dispensary, batch=batch,
                              quantity=0, expiry_date=expiry,
                              reorder_level=int(data.get('reorder_level') or 10))
        db.session.add(stock)
        db.session.flush()
    stock.quantity = (stock.quantity or 0) + quantity
    if data.get('reorder_level'):
        stock.reorder_level = int(data['reorder_level'])
    db.session.add(PharmacyStockMovement(
        stock_id=stock.id, medication_id=medication.id, dispensary=dispensary,
        movement_type='receive', quantity=quantity,
        reference=f'stock:{stock.id}', notes=data.get('notes'),
        user_id=getattr(actor, 'id', None)))
    log_audit_event('pharmacy_stock', stock.id, 'CREATE',
                    new_values={'medication': medication.name,
                                'quantity': quantity, 'dispensary': dispensary},
                    user_id=getattr(actor, 'id', None))
    return {'stock_id': stock.id, 'medication_id': medication.id,
            'quantity': stock.quantity,
            'message': f'{quantity} {medication.name} received into {dispensary}.'}


@domain_command('domain.clinical', 'pharmacy.stock.adjust')
def adjust_stock(context, data):
    actor = context.get('actor')
    _require(actor, 'manage_pharmacy_stock')
    stock = db.session.get(PharmacyStock, int(data.get('stock_id') or 0))
    if stock is None:
        raise WorkflowError('Stock batch not found.')
    try:
        delta = int(data.get('delta') or 0)
    except (TypeError, ValueError) as exc:
        raise WorkflowError('Adjustment must be a whole number.') from exc
    if delta == 0:
        raise WorkflowError('Adjustment cannot be zero.')
    if (stock.quantity or 0) + delta < 0:
        raise WorkflowError('Adjustment would make stock negative.')
    if not (data.get('reason') or '').strip():
        raise WorkflowError('A reason is required for a stock adjustment.')
    stock.quantity = (stock.quantity or 0) + delta
    db.session.add(PharmacyStockMovement(
        stock_id=stock.id, medication_id=stock.medication_id,
        dispensary=stock.dispensary, movement_type='adjust', quantity=delta,
        reference=f'stock:{stock.id}', notes=data['reason'],
        user_id=getattr(actor, 'id', None)))
    log_audit_event('pharmacy_stock', stock.id, 'UPDATE',
                    new_values={'delta': delta, 'quantity': stock.quantity,
                                'reason': data['reason']},
                    user_id=getattr(actor, 'id', None))
    return {'stock_id': stock.id, 'quantity': stock.quantity,
            'message': 'Stock adjusted.'}


@domain_command('domain.clinical', 'pharmacy.dispense')
def dispense(context, data):
    actor = context.get('actor')
    _require(actor, 'dispense_medication')
    line = db.session.get(PharmacyDispense, int(data.get('dispense_id') or 0))
    if line is None:
        raise WorkflowError('Prescription line not found.')
    if line.status not in ('pending', 'prepared', 'partial'):
        raise WorkflowError('This prescription line is already closed.')
    remaining = max((line.quantity_ordered or 1) - (line.quantity_dispensed or 0), 0)
    if remaining <= 0:
        raise WorkflowError('Nothing remains to dispense.')
    try:
        quantity = int(data.get('quantity') or remaining)
    except (TypeError, ValueError) as exc:
        raise WorkflowError('Dispense quantity must be a whole number.') from exc
    if quantity <= 0 or quantity > remaining:
        raise WorkflowError(f'Dispense quantity must be between 1 and {remaining}.')
    dispensary = (data.get('dispensary') or line.dispensary
                  or 'Main pharmacy').strip()
    stock_query = (PharmacyStock.query
                   .filter(PharmacyStock.medication_id == line.medication_id,
                           PharmacyStock.quantity > 0)
                   .order_by(PharmacyStock.expiry_date.is_(None),
                             PharmacyStock.expiry_date, PharmacyStock.id))
    if dispensary:
        stock_query = stock_query.filter_by(dispensary=dispensary)
    batches = stock_query.all()
    available = sum(batch.quantity or 0 for batch in batches)
    if available < quantity:
        raise WorkflowError(
            f'Insufficient stock: {available} available, {quantity} requested.')
    left = quantity
    allocations = []
    for batch in batches:
        if left <= 0:
            break
        take = min(batch.quantity or 0, left)
        if take <= 0:
            continue
        batch.quantity = (batch.quantity or 0) - take
        left -= take
        allocations.append((batch, take))
        db.session.add(PharmacyStockMovement(
            stock_id=batch.id, medication_id=batch.medication_id,
            dispensary=batch.dispensary, movement_type='dispense',
            quantity=-take, reference=f'dispense:{line.id}',
            notes=data.get('notes'), user_id=getattr(actor, 'id', None)))
    line.quantity_dispensed = (line.quantity_dispensed or 0) + quantity
    line.status = ('dispensed'
                   if line.quantity_dispensed >= line.quantity_ordered else 'partial')
    line.dispensary = dispensary
    line.dispensed_by = getattr(actor, 'id', None)
    line.dispensed_at = datetime.now()
    if data.get('notes'):
        line.notes = data['notes']
    if line.encounter_id:
        encounter = db.session.get(Encounter, line.encounter_id)
        if encounter is not None:
            record_event(encounter, 'dispense',
                         f'{quantity} {line.medication_name} dispensed.', actor)
    _complete_pharmacy_queue(line.encounter_id)
    log_audit_event('pharmacy_dispenses', line.id, 'UPDATE',
                    new_values={'quantity': quantity, 'status': line.status,
                                'allocations': [(batch.id, take)
                                                for batch, take in allocations]},
                    user_id=getattr(actor, 'id', None))
    return {'dispense_id': line.id, 'status': line.status,
            'quantity_dispensed': line.quantity_dispensed,
            'message': (f'{quantity} {line.medication_name} dispensed.'
                        if line.status == 'dispensed'
                        else f'{quantity} dispensed; {remaining - quantity} remaining.')}


@domain_command('domain.clinical', 'pharmacy.mark_unavailable')
def mark_unavailable(context, data):
    _require(context.get('actor'), 'dispense_medication')
    line = db.session.get(PharmacyDispense, int(data.get('dispense_id') or 0))
    if line is None:
        raise WorkflowError('Prescription line not found.')
    if line.status == 'dispensed':
        raise WorkflowError('This line is already dispensed.')
    line.status = 'unavailable'
    line.notes = data.get('notes') or 'Unavailable at the pharmacy.'
    _complete_pharmacy_queue(line.encounter_id)
    return {'dispense_id': line.id, 'status': line.status,
            'message': 'Prescription marked unavailable.'}
