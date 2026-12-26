"""Revenue-cycle management (RCM) basics.

Flow
----
appointment / lab / procedure event
        -> automatic charge capture on a draft claim
        -> claim scrubbing (eligibility, duplicates, prior authorization)
        -> submission
        -> payer response (approved / denied / partial)
        -> resubmission or invoice + payment

The module deliberately keeps payer communication manual: clinical staff record
the payer response after checking the clearing-house/portal. That is the useful
"basic RCM" scope without pretending to be a clearing house.
"""
from __future__ import annotations

import logging
from datetime import datetime, date, timedelta
from decimal import Decimal

from hms.extensions import db
from hms.models import (Billing, ChargeRule, Claim, ClaimEvent, ClaimLine, Payer,
                        Patient, PriorAuthorization, ServiceCatalog)
from packs.healthcare.services.billing import (add_bill_line, ensure_draft_bill,
                                  recalculate_bill)
from packs.healthcare.services.dictionaries import ensure_service_catalog
from packs.healthcare.services.encounters import find_open_encounter

log = logging.getLogger(__name__)

CLAIM_OPEN_STATUSES = ('draft', 'hold', 'ready')
CLAIM_SUBMITTABLE = ('draft', 'hold', 'ready', 'resubmitted')
CLAIM_DENIED = ('denied', 'partially_paid')


def _d(value) -> Decimal:
    return Decimal(str(value or 0))


def _money(value) -> float:
    return float(Decimal(str(value or 0)))


def ensure_rcm_seed() -> None:
    """Seed self-pay/standard payers and event-to-service charge rules."""
    try:
        if not Payer.query.first():
            db.session.add_all([
                Payer(name='Self-pay', code='SELF', contact='Patient responsibility'),
                Payer(name='National Health Insurance', code='NAT', contact='Public payer'),
                Payer(name='Private Insurance', code='PRIV', contact='Private payer'),
            ])
            db.session.commit()
        if not ChargeRule.query.first():
            rules = [
                ('appointment:consultation', 'CONS-OPD', False),
                ('appointment:follow_up', 'CONS-OPD', False),
                ('appointment:routine_checkup', 'CONS-OPD', False),
                ('appointment:emergency', 'CONS-ER', False),
                ('appointment:specialist', 'CONS-SPEC', False),
                ('appointment:procedure', 'PROC-IV', False),
                ('lab:Complete Blood Count (CBC)', 'LAB-CBC', False),
                ('lab:Basic Metabolic Panel', 'LAB-BMP', False),
                ('lab:Comprehensive Metabolic Panel', 'LAB-CMP', False),
                ('lab:Lipid Panel', 'LAB-LIPID', False),
                ('lab:HbA1c', 'LAB-HBA1C', False),
                ('lab:Thyroid Function Tests', 'LAB-TSH', False),
                ('lab:Urinalysis', 'LAB-URINE', False),
                ('procedure:imaging', 'IMG-XRAY', False),
                ('service:IMG-CT', 'IMG-CT', True),
                ('service:IMG-MRI', 'IMG-MRI', True),
                ('service:ADM-ICU', 'ADM-ICU', True),
                ('service:ER-RESUS', 'ER-RESUS', False),
            ]
            for trigger, code, auth in rules:
                rule = ChargeRule(trigger_key=trigger, service_code=code, requires_auth=auth)
                db.session.add(rule)
            db.session.commit()
        ensure_service_catalog()
    except Exception:
        db.session.rollback()
        log.exception('Could not seed RCM dictionaries')


def _patient_payer(patient: Patient) -> Payer:
    insurance = patient.insurance_info or {}
    if isinstance(insurance, str):
        insurance = {}
    candidate = (insurance.get('payer') or insurance.get('provider') or
                 insurance.get('company') or insurance.get('insurance_company') or '').strip()
    if candidate:
        payer = Payer.query.filter(db.func.lower(Payer.name) == candidate.lower()).first()
        if payer:
            return payer
    return Payer.query.filter_by(code='SELF').first()


def _next_claim_number() -> str:
    today = datetime.now().strftime('%Y%m%d')
    prefix = f'CLM-{today}-'
    last = (Claim.query.filter(Claim.claim_number.like(prefix + '%'))
            .order_by(Claim.id.desc()).first())
    seq = 1
    if last:
        try:
            seq = int(last.claim_number.rsplit('-', 1)[-1]) + 1
        except ValueError:
            seq = Claim.query.count() + 1
    return f'{prefix}{seq:04d}'


def _sync_invoice(claim: Claim) -> None:
    """Keep an already-generated invoice aligned with later added charges."""
    if not claim.billing_id:
        return
    bill = db.session.get(Billing, claim.billing_id)
    if not bill:
        return
    bill.total_amount = _d(claim.total_amount)
    bill.services = [{
        'code': line.service_code,
        'name': line.description,
        'amount': _money(line.unit_price),
        'quantity': line.quantity,
        'total': _money(line.total),
    } for line in claim.lines]


def _event(claim: Claim, event_type: str, message: str, status: str | None = None,
           user_id: int | None = None) -> None:
    db.session.add(ClaimEvent(claim_id=claim.id, event_type=event_type,
                              message=message, status=status or claim.status,
                              user_id=user_id))


def _resolve_service(trigger_key: str, description: str = '', unit_price=None):
    ensure_rcm_seed()
    rule = (ChargeRule.query.filter_by(trigger_key=trigger_key, is_active=True).first()
            or ChargeRule.query.filter_by(trigger_key=f'service:{trigger_key}', is_active=True).first())
    service = None
    if rule:
        service = ServiceCatalog.query.filter_by(code=rule.service_code).first()
    if not service and description:
        service = (ServiceCatalog.query
                   .filter(ServiceCatalog.name.ilike(f'%{description}%'))
                   .order_by(ServiceCatalog.id).first())
    if service:
        return service, _d(service.unit_price), bool(rule and rule.requires_auth)
    return None, _d(unit_price), False


def get_open_claim(patient: Patient, user_id: int | None = None) -> Claim:
    ensure_rcm_seed()
    claim = (Claim.query.filter(Claim.patient_id == patient.id,
                                Claim.status.in_(CLAIM_OPEN_STATUSES))
             .order_by(Claim.id.desc()).first())
    if claim:
        return claim
    claim = Claim(claim_number=_next_claim_number(), patient_id=patient.id,
                  payer_id=_patient_payer(patient).id, status='draft',
                  total_amount=0, approved_amount=0, created_by=user_id)
    db.session.add(claim)
    db.session.flush()
    _event(claim, 'created', 'Draft claim opened by automatic charge capture.', user_id=user_id)
    db.session.commit()
    return claim


def _ensure_auth_request(patient: Patient, service, amount: Decimal,
                         user_id: int | None = None) -> PriorAuthorization | None:
    existing = (PriorAuthorization.query
                .filter_by(patient_id=patient.id, service_code=service.code,
                           status='pending').first())
    if existing:
        return existing
    auth = PriorAuthorization(patient_id=patient.id, payer_id=_patient_payer(patient).id,
                              service_code=service.code, service_name=service.name,
                              status='pending', amount=amount, created_by=user_id,
                              notes='Auto-requested by RCM charge capture.')
    db.session.add(auth)
    return auth


def capture_charge(patient: Patient, trigger_key: str, description: str = '',
                   quantity: int = 1, user_id: int | None = None,
                   unit_price=None, claim: Claim | None = None) -> Claim | None:
    """Add a billable service to the patient's open claim.

    Never let charge-capture errors break clinical work; they are logged and
    surfaced on the claim instead.
    """
    try:
        ensure_rcm_seed()
        service, price, needs_auth = _resolve_service(trigger_key, description, unit_price)
        code = service.code if service else 'CUSTOM'
        name = service.name if service else (description or trigger_key)
        quantity = max(1, int(quantity or 1))
        price = _d(unit_price) if unit_price is not None else price
        line_total = price * quantity

        claim = claim or get_open_claim(patient, user_id)
        line = next((l for l in claim.lines
                     if l.service_code == code and l.description == name
                     and _d(l.unit_price) == price), None)
        if line:
            line.quantity += quantity
            line.total = _d(line.unit_price) * line.quantity
        else:
            claim.lines.append(ClaimLine(service_code=code, description=name,
                                         quantity=quantity, unit_price=price,
                                         total=line_total, trigger_source=trigger_key))
        claim.total_amount = sum((_d(l.total) for l in claim.lines), Decimal('0'))
        if claim.billing_id:
            _sync_invoice(claim)
        else:
            encounter = find_open_encounter(patient.id)
            bill = ensure_draft_bill(
                patient, encounter.id if encounter else None, user_id)
            add_bill_line(bill, name, price, quantity, code=code)
        _event(claim, 'charge_captured',
               f'{name} × {quantity} captured from {trigger_key}.', user_id=user_id)
        if needs_auth and service:
            _ensure_auth_request(patient, service, claim.total_amount, user_id)
            _event(claim, 'auth_requested',
                   f'Prior authorization requested for {service.name}.', user_id=user_id)
        db.session.commit()
        return claim
    except Exception:
        db.session.rollback()
        log.exception('Automatic charge capture failed for %s', trigger_key)
        return None


def scrub_claim(claim: Claim, user_id: int | None = None) -> tuple[bool, list[str]]:
    issues: list[str] = []
    if not claim.lines:
        issues.append('Claim has no service lines.')
    if _d(claim.total_amount) <= 0:
        issues.append('Claim total is zero — price the service lines.')
    if not claim.payer:
        issues.append('No payer is attached to the claim.')

    duplicate = (Claim.query
                 .filter(Claim.id != claim.id, Claim.patient_id == claim.patient_id,
                         Claim.total_amount == claim.total_amount,
                         Claim.status.in_(('submitted', 'pending', 'approved')),
                         Claim.submitted_at >= datetime.now() - timedelta(days=2))
                 .first())
    if duplicate:
        issues.append(f'Possible duplicate of {duplicate.claim_number}.')

    for line in claim.lines:
        rule = ChargeRule.query.filter_by(trigger_key=f'service:{line.service_code}',
                                          requires_auth=True, is_active=True).first()
        if not rule:
            continue
        auth = (PriorAuthorization.query
                .filter_by(patient_id=claim.patient_id, service_code=line.service_code,
                           status='approved')
                .order_by(PriorAuthorization.id.desc()).first())
        if not auth or (auth.valid_until and auth.valid_until < date.today()):
            issues.append(f'Prior authorization required for {line.description}.')

    claim.scrub_notes = '\n'.join(issues) if issues else 'All checks passed.'
    claim.status = 'hold' if issues else 'ready'
    _event(claim, 'scrubbed', claim.scrub_notes, user_id=user_id)
    db.session.commit()
    return not issues, issues


def submit_claim(claim: Claim, user_id: int | None = None) -> tuple[bool, list[str]]:
    if claim.status not in CLAIM_SUBMITTABLE:
        return False, [f'Claim status {claim.status} cannot be submitted.']
    ok, issues = scrub_claim(claim, user_id)
    if not ok:
        return False, issues
    claim.status = 'submitted'
    claim.submitted_at = datetime.now()
    _event(claim, 'submitted', 'Claim submitted to payer.', user_id=user_id)
    db.session.commit()
    # Automatic billing: the patient invoice is created as soon as the claim
    # is accepted for submission.
    try:
        generate_invoice(claim, user_id)
    except Exception:
        db.session.rollback()
        log.exception('Could not auto-generate invoice for claim %s', claim.claim_number)
    return True, []


def record_response(claim: Claim, status: str, approved_amount=0,
                    denial_reason: str = '', user_id: int | None = None) -> None:
    if status not in ('pending', 'approved', 'partially_paid', 'denied'):
        raise ValueError('Unsupported claim response status')
    claim.status = status
    claim.approved_amount = _d(approved_amount)
    claim.denial_reason = denial_reason or None
    claim.last_response_at = datetime.now()
    _event(claim, 'payer_response',
           f'Payer response: {status}. Approved {_money(claim.approved_amount):.2f}. '
           f'{denial_reason or ""}', user_id=user_id)
    db.session.commit()


def resubmit_claim(claim: Claim, reason: str, user_id: int | None = None) -> tuple[bool, str]:
    if claim.status not in CLAIM_DENIED:
        return False, 'Only denied or partially paid claims can be resubmitted.'
    claim.resubmission_count = (claim.resubmission_count or 0) + 1
    claim.status = 'resubmitted'
    claim.scrub_notes = reason or 'Resubmitted after correction.'
    claim.denial_reason = None
    claim.submitted_at = datetime.now()
    _event(claim, 'resubmitted',
           f'Resubmission #{claim.resubmission_count}: {reason or "correction applied"}',
           user_id=user_id)
    db.session.commit()
    return True, 'Claim marked for resubmission.'


def _replace_claim_lines(claim: Claim, services: list[dict]) -> None:
    """Make the patient bill the source of truth for an open claim."""
    ClaimLine.query.filter_by(claim_id=claim.id).delete(synchronize_session=False)
    db.session.flush()
    for item in services:
        db.session.add(ClaimLine(
            claim_id=claim.id, service_code=item.get('code'),
            description=item.get('name') or 'Service',
            quantity=int(item.get('quantity') or 1),
            unit_price=_d(item.get('amount')),
            total=_d(item.get('total')), trigger_source='invoice'))
    claim.total_amount = sum((_d(item.get('total')) for item in services),
                             Decimal('0'))


def generate_invoice(claim: Claim, user_id: int | None = None) -> Billing:
    if claim.billing_id:
        return db.session.get(Billing, claim.billing_id)
    from hms.utils import generate_invoice_number
    claim_services = [{
        'code': line.service_code,
        'name': line.description,
        'amount': _money(line.unit_price),
        'quantity': line.quantity,
        'total': _money(line.total),
    } for line in claim.lines]
    bill = (Billing.query
            .filter_by(patient_id=claim.patient_id, payment_status='draft')
            .order_by(Billing.id.desc()).first())
    if bill is None:
        bill = Billing(patient_id=claim.patient_id,
                       invoice_number=generate_invoice_number(),
                       invoice_date=date.today(),
                       total_amount=0, paid_amount=0,
                       payment_status='pending',
                       due_date=date.today() + timedelta(days=30),
                       services=[], created_by=user_id)
        db.session.add(bill)
        db.session.flush()
    if not bill.services:
        bill.services = claim_services
    bill.invoice_date = date.today()
    bill.due_date = date.today() + timedelta(days=30)
    recalculate_bill(bill)
    # The patient-facing bill is the source of truth at invoice time.
    _replace_claim_lines(claim, bill.services)
    claim.billing_id = bill.id
    if bill.payment_status == 'draft' and _d(bill.total_amount) > 0:
        bill.payment_status = 'pending'
    _event(claim, 'invoice_generated',
           f'Invoice {bill.invoice_number} generated for {_money(bill.total_amount):.2f}.',
           user_id=user_id)
    db.session.commit()
    return bill


def request_prior_auth(patient: Patient, service_code: str, service_name: str,
                       amount=0, notes: str = '', user_id: int | None = None) -> PriorAuthorization:
    ensure_rcm_seed()
    auth = PriorAuthorization(patient_id=patient.id, payer_id=_patient_payer(patient).id,
                              service_code=service_code, service_name=service_name,
                              status='pending', amount=_d(amount), notes=notes,
                              created_by=user_id)
    db.session.add(auth)
    db.session.commit()
    return auth


def decide_prior_auth(auth: PriorAuthorization, status: str,
                      auth_number: str = '', valid_until=None,
                      notes: str = '', user_id: int | None = None) -> None:
    if status not in ('approved', 'denied', 'expired'):
        raise ValueError('Unsupported authorization status')
    auth.status = status
    auth.auth_number = auth_number or auth.auth_number
    auth.decided_at = datetime.now()
    auth.valid_until = valid_until
    if notes:
        auth.notes = notes
    db.session.commit()


def rcm_summary() -> dict:
    ensure_rcm_seed()
    rows = Claim.query.all()
    submitted = [c for c in rows if c.status in ('submitted', 'pending', 'approved', 'partially_paid')]
    denied = [c for c in rows if c.status == 'denied']
    return {
        'draft_claims': sum(1 for c in rows if c.status in CLAIM_OPEN_STATUSES),
        'submitted_claims': len(submitted),
        'denied_claims': len(denied),
        'resubmissions': sum((c.resubmission_count or 0) for c in rows),
        'billed_total': sum(_money(c.total_amount) for c in submitted),
        'approved_total': sum(_money(c.approved_amount) for c in submitted),
        'denied_total': sum(_money(c.total_amount) for c in denied),
        'pending_auths': PriorAuthorization.query.filter_by(status='pending').count(),
        'open_ar': sum(_money(c.total_amount) - _money(c.approved_amount)
                       for c in submitted if c.status in ('submitted', 'pending')),
    }


def create_claim(patient: Patient, payer: Payer | None,
                 billing: Billing | None = None,
                 user_id: int | None = None,
                 notes: str | None = None) -> Claim:
    """Create a draft claim, optionally copying an invoice's service lines."""
    ensure_rcm_seed()
    if billing is not None and billing.patient_id != patient.id:
        raise ValueError('The invoice belongs to another patient.')
    if billing is not None:
        existing = Claim.query.filter_by(billing_id=billing.id).first()
        if existing is not None:
            raise ValueError(
                f'Invoice {billing.invoice_number} already has claim '
                f'{existing.claim_number}.')
    claim = Claim(
        claim_number=_next_claim_number(),
        patient_id=patient.id,
        payer_id=payer.id if payer else _patient_payer(patient).id,
        billing_id=billing.id if billing else None,
        status='draft', total_amount=0, approved_amount=0,
        created_by=user_id)
    db.session.add(claim)
    db.session.flush()
    if billing is not None:
        for item in (billing.services or []):
            name = item.get('name') or item.get('description') or 'Service'
            quantity = int(item.get('quantity') or 1)
            unit_price = _d(item.get('amount') or item.get('unit_price'))
            total = _d(item.get('total') or (unit_price * quantity))
            db.session.add(ClaimLine(
                claim_id=claim.id, service_code=item.get('code'),
                description=name, quantity=quantity,
                unit_price=unit_price, total=total,
                trigger_source='invoice'))
            claim.total_amount = _d(claim.total_amount) + total
    _event(claim, 'created',
           notes or ('Draft claim created from invoice '
                     f'{billing.invoice_number}.' if billing
                     else 'Draft claim created manually.'),
           user_id=user_id)
    db.session.flush()
    return claim
