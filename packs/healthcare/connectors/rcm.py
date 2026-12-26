"""Revenue-cycle Qrokflow commands."""
from __future__ import annotations

from hms.capabilities.registry import WorkflowError, command
from hms.extensions import db
from hms.models import Billing, Claim, Payer, ServiceCatalog
from packs.healthcare.services.rcm import (CLAIM_OPEN_STATUSES, _event, _replace_claim_lines,
                              capture_charge, create_claim, ensure_rcm_seed,
                              generate_invoice, record_response,
                              request_prior_auth, resubmit_claim, scrub_claim,
                              submit_claim)
from hms.utils import has_permission
from hms.capabilities.registry import domain_command


def _require(actor, permission):
    """Revenue-cycle commands are re-gated on submit, not only on render."""
    if not has_permission(actor, permission):
        raise WorkflowError('You do not have permission to perform this action.')


def _claim(data):
    claim = db.session.get(Claim, int(data.get('claim_id') or 0))
    if claim is None:
        raise WorkflowError('Claim not found.')
    return claim


@domain_command('domain.finance', 'rcm.claim.charge')
def claim_charge(context, data):
    _require(context.get('actor'), 'create_bill')
    claim = _claim(data)
    service = ServiceCatalog.query.filter_by(code=data.get('service_code')).first()
    if service is None:
        raise WorkflowError('Unknown service code.')
    capture_charge(claim.patient, f'service:{service.code}', service.name,
                   quantity=int(data.get('quantity') or 1),
                   user_id=getattr(context.get('actor'), 'id', None), claim=claim)
    return {'claim_id': claim.id, 'message': f'{service.name} added to the claim.'}


@domain_command('domain.finance', 'rcm.claim.scrub')
def claim_scrub(context, data):
    _require(context.get('actor'), 'manage_claims')
    claim = _claim(data)
    ok, issues = scrub_claim(claim, getattr(context.get('actor'), 'id', None))
    if not ok:
        raise WorkflowError('Scrubbing found: ' + '; '.join(issues))
    return {'claim_id': claim.id, 'message': 'Claim passed scrubbing.'}


@domain_command('domain.finance', 'rcm.claim.submit')
def claim_submit(context, data):
    _require(context.get('actor'), 'manage_claims')
    claim = _claim(data)
    ok, issues = submit_claim(claim, getattr(context.get('actor'), 'id', None))
    if not ok:
        raise WorkflowError('Cannot submit: ' + '; '.join(issues))
    return {'claim_id': claim.id, 'message': 'Claim submitted.'}


@domain_command('domain.finance', 'rcm.claim.response')
def claim_response(context, data):
    _require(context.get('actor'), 'manage_claims')
    claim = _claim(data)
    record_response(claim, data.get('status', 'pending'),
                    data.get('approved_amount') or 0,
                    data.get('denial_reason', ''),
                    getattr(context.get('actor'), 'id', None))
    return {'claim_id': claim.id,
            'message': f'Payer response recorded: {data.get("status")}.'}


@domain_command('domain.finance', 'rcm.claim.resubmit')
def claim_resubmit(context, data):
    _require(context.get('actor'), 'manage_claims')
    claim = _claim(data)
    ok, message = resubmit_claim(claim, data.get('reason', ''),
                                 getattr(context.get('actor'), 'id', None))
    if not ok:
        raise WorkflowError(message)
    return {'claim_id': claim.id, 'message': message}


@domain_command('domain.finance', 'rcm.claim.invoice')
def claim_invoice(context, data):
    _require(context.get('actor'), 'create_bill')
    claim = _claim(data)
    bill = generate_invoice(claim, getattr(context.get('actor'), 'id', None))
    return {'claim_id': claim.id, 'bill_id': bill.id,
            'message': f'Invoice {bill.invoice_number} generated.'}




@domain_command('domain.finance', 'rcm.claim.create')
def claim_create(context, data):
    _require(context.get('actor'), 'create_bill')
    from hms.models import Billing, Patient
    ensure_rcm_seed()
    patient = db.session.get(Patient, int(data.get('patient_id') or 0))
    if patient is None:
        raise WorkflowError('Patient is required.')
    payer = (db.session.get(Payer, int(data['payer_id']))
             if data.get('payer_id') else None)
    billing = (db.session.get(Billing, int(data['billing_id']))
               if data.get('billing_id') else None)
    try:
        claim = create_claim(patient, payer, billing,
                             getattr(context.get('actor'), 'id', None),
                             data.get('notes'))
    except ValueError as exc:
        raise WorkflowError(str(exc)) from exc
    return {'claim_id': claim.id, 'claim_number': claim.claim_number,
            'message': f'Claim {claim.claim_number} created.'}




@domain_command('domain.finance', 'rcm.claim.from_bill')
def claim_from_bill(context, data):
    _require(context.get('actor'), 'create_bill')
    bill = db.session.get(Billing, int(data.get('bill_id') or 0))
    if bill is None:
        raise WorkflowError('Invoice not found.')
    existing = Claim.query.filter_by(billing_id=bill.id).first()
    if existing is not None:
        return {'claim_id': existing.id, 'claim_number': existing.claim_number,
                'message': f'Claim {existing.claim_number} already exists for this invoice.'}
    # Reuse the patient's open draft claim rather than creating a parallel one.
    existing = (Claim.query
                .filter(Claim.patient_id == bill.patient_id,
                        Claim.billing_id.is_(None),
                        Claim.status.in_(CLAIM_OPEN_STATUSES))
                .order_by(Claim.id.desc()).first())
    if existing is not None:
        _replace_claim_lines(existing, bill.services or [])
        existing.billing_id = bill.id
        _event(existing, 'invoice_transferred',
               f'Invoice {bill.invoice_number} transferred to the claim.',
               user_id=getattr(context.get('actor'), 'id', None))
        return {'claim_id': existing.id, 'claim_number': existing.claim_number,
                'message': f'Invoice transferred to claim {existing.claim_number}.'}
    payer = (db.session.get(Payer, int(data['payer_id']))
             if data.get('payer_id') else None)
    try:
        claim = create_claim(bill.patient, payer, bill,
                             getattr(context.get('actor'), 'id', None),
                             data.get('notes'))
    except ValueError as exc:
        raise WorkflowError(str(exc)) from exc
    return {'claim_id': claim.id, 'claim_number': claim.claim_number,
            'message': f'Invoice transferred to claim {claim.claim_number}.'}


@domain_command('domain.finance', 'rcm.auth.request')
def auth_request(context, data):
    _require(context.get('actor'), 'create_bill')
    ensure_rcm_seed()
    from hms.models import Patient
    patient = db.session.get(Patient, int(data.get('patient_id') or 0))
    if patient is None:
        raise WorkflowError('Patient is required.')
    service = ServiceCatalog.query.filter_by(code=data.get('service_code')).first()
    auth = request_prior_auth(
        patient, data.get('service_code') or 'CUSTOM',
        service.name if service else data.get('service_name', 'Service'),
        amount=data.get('amount') or 0, notes=data.get('notes', ''),
        user_id=getattr(context.get('actor'), 'id', None))
    return {'auth_id': auth.id,
            'message': f'Prior authorization #{auth.id} requested.'}
