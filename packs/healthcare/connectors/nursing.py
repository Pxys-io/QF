"""Qrokflow commands for nursing orders and task logging."""
from __future__ import annotations

from datetime import date

from hms.capabilities.registry import WorkflowError, command
from hms.extensions import db
from hms.models import NursingOrder, Patient
from packs.healthcare.services.encounters import open_or_reuse_encounter
from hms.utils import has_permission, log_audit_event
from hms.capabilities.registry import domain_command


def _require(actor, permission,
             message='You do not have permission to perform this action.'):
    if actor is not None and not has_permission(actor, permission):
        raise WorkflowError(message)


def _date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise WorkflowError('Dates must use YYYY-MM-DD.') from exc


@domain_command('domain.clinical', 'nursing.order.create')
def create_order(context, data):
    actor = context.get('actor')
    _require(actor, 'order_nursing')
    patient = db.session.get(Patient, int(data.get('patient_id') or 0))
    if patient is None:
        raise WorkflowError('Patient not found.')
    title = (data.get('title') or '').strip()
    if not title:
        raise WorkflowError('Order title is required.')
    encounter = open_or_reuse_encounter(patient.id, 'outpatient',
                                        actor=actor)
    order = NursingOrder(
        patient_id=patient.id, encounter_id=encounter.id, title=title,
        instructions=(data.get('instructions') or '').strip() or None,
        frequency=(data.get('frequency') or '').strip() or None,
        start_date=_date(data.get('start_date')) or date.today(),
        end_date=_date(data.get('end_date')),
        status='active', ordered_by=getattr(actor, 'id', None))
    db.session.add(order)
    db.session.flush()
    log_audit_event('nursing_orders', order.id, 'CREATE',
                    new_values={'patient_id': patient.id, 'title': order.title},
                    user_id=getattr(actor, 'id', None))
    return {'order_id': order.id, 'patient_id': patient.id,
            'message': 'Nursing order created.'}
