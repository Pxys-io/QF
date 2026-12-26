"""FMOH feature capabilities exposed as Qrokflow page actions."""
from __future__ import annotations

from datetime import date, datetime

from hms.capabilities.registry import WorkflowError, command
from hms.extensions import db
from hms.models import (Bed, BloodRequest, ClinicalCertificate, Encounter,
                        MedicalRecord, Patient, RadiologyExam, RadiologyOrder,
                        Referral, ResultView, ServiceQueue, VitalObservation)
from packs.healthcare.services.encounters import ensure_encounter, record_event
from packs.healthcare.services.queue import enqueue
from hms.utils import has_permission, log_audit_event
from hms.capabilities.registry import domain_command


def _patient(data):
    patient = db.session.get(Patient, int(data.get('patient_id') or 0))
    if patient is None:
        raise WorkflowError('Patient is required.')
    return patient


def _int(value, label):
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise WorkflowError(f'{label} is required.') from exc


def _require(actor, permission):
    """Re-check a command capability on submit, never trusting the form."""
    if not has_permission(actor, permission):
        raise WorkflowError('You do not have permission to perform this action.')


@domain_command('domain.clinical', 'referral.create')
def create_referral(context, data):
    actor = context.get('actor')
    _require(actor, 'create_referral')
    direction = data.get('direction') or 'in'
    if direction not in ('in', 'out', 'feedback'):
        raise WorkflowError('Unsupported referral direction.')
    patient = db.session.get(Patient, int(data['patient_id'])) if data.get('patient_id') else None
    if direction == 'in' and patient is None and not data.get('patient_name'):
        raise WorkflowError('Patient name is required.')
    if direction != 'in' and patient is None:
        raise WorkflowError('A registered patient is required for referral out/feedback.')
    if direction in ('in', 'out') and not data.get('facility'):
        raise WorkflowError('Facility is required.')
    encounter = (ensure_encounter(patient.id, 'outpatient', data=data, actor=actor)
                 if patient else None)
    referral = Referral(
        direction=direction,
        patient_id=patient.id if patient else None,
        encounter_id=(int(data['encounter_id']) if data.get('encounter_id')
                      else (encounter.id if encounter else None)),
        patient_name=data.get('patient_name') or (
            f'{patient.first_name} {patient.last_name}' if patient else None),
        facility=data.get('facility'),
        referral_number=data.get('referral_number'),
        referral_date=(datetime.fromisoformat(data['referral_date'])
                       if data.get('referral_date') else datetime.now()),
        mode=data.get('mode') or 'routine',
        emergency=str(data.get('emergency')).lower() in ('y', 'yes', 'true', '1', 'on'),
        communication_flag=str(data.get('communication_flag')).lower() in
                           ('y', 'yes', 'true', '1', 'on'),
        findings=data.get('findings'),
        diagnosis=data.get('diagnosis'),
        treatment=data.get('treatment'),
        reason=data.get('reason'),
        followed_by=data.get('followed_by'),
        parent_referral_id=int(data['parent_referral_id']) if data.get('parent_referral_id') else None,
        created_by=getattr(actor, 'id', None),
    )
    db.session.add(referral)
    db.session.flush()
    log_audit_event('referrals', referral.id, 'CREATE',
                    new_values={'direction': direction, 'facility': referral.facility},
                    user_id=getattr(actor, 'id', None))
    return {'referral_id': referral.id, 'message': 'Referral recorded.'}


@domain_command('domain.clinical', 'queue.add')
def add_queue(context, data):
    actor = context.get('actor')
    _require(actor, 'add_queue')
    patient = _patient(data)
    encounter = ensure_encounter(patient.id, data.get('encounter_type') or 'outpatient',
                                 data=data, actor=actor)
    from packs.healthcare.services.queue import enqueue
    queue, created = enqueue(
        patient.id, encounter.id, data.get('queue_type') or 'opd',
        service_area_id=(int(data['service_area_id'])
                         if data.get('service_area_id') else None),
        priority=data.get('priority') or 'routine', notes=data.get('notes'))
    return {'queue_id': queue.id, 'created': created,
            'message': 'Patient queued.' if created else 'Patient already in this queue.'}


@domain_command('domain.clinical', 'radiology.order')
def order_radiology(context, data):
    actor = context.get('actor')
    patient = _patient(data)
    encounter = ensure_encounter(patient.id, 'outpatient', data=data, actor=actor)
    exam = (db.session.get(RadiologyExam, int(data['exam_id']))
            if data.get('exam_id') else None)
    appointment = None
    if data.get('appointment_date'):
        try:
            appointment = date.fromisoformat(data['appointment_date'])
        except ValueError as exc:
            raise WorkflowError('Appointment date must use YYYY-MM-DD.') from exc
    if exam is not None:
        day = appointment or date.today()
        if exam.quota_per_day:
            booked = (RadiologyOrder.query
                      .filter_by(exam_id=exam.id, appointment_date=day)
                      .filter(RadiologyOrder.status != 'cancelled').count())
            if booked >= exam.quota_per_day:
                raise WorkflowError(
                    f'Daily quota for {exam.name} is full '
                    f'({exam.quota_per_day} booked on {day.isoformat()}).')
    modality = exam.modality if exam else (data.get('modality') or 'X-ray')
    body_part = exam.body_part if exam else (data.get('body_part') or '').strip()
    if not body_part:
        raise WorkflowError('Select an examination or enter a body part.')
    order = RadiologyOrder(
        patient_id=patient.id,
        encounter_id=encounter.id,
        exam_id=exam.id if exam else None,
        modality=modality,
        body_part=body_part,
        urgency=data.get('urgency') or 'routine',
        appointment_date=appointment,
        notes=data.get('notes'),
        ordered_by=getattr(actor, 'id', None),
    )
    db.session.add(order)
    db.session.flush()
    enqueue(patient.id, encounter.id, 'radiology', priority=order.urgency or 'routine')
    return {'radiology_id': order.id, 'encounter_id': encounter.id,
            'message': f'{exam.name if exam else body_part} ordered.'}


@domain_command('domain.clinical', 'blood.request')
def request_blood(context, data):
    actor = context.get('actor')
    _require(actor, 'request_blood')
    patient = _patient(data)
    encounter = ensure_encounter(patient.id, 'outpatient', data=data, actor=actor)
    request = BloodRequest(
        patient_id=patient.id,
        encounter_id=encounter.id,
        blood_type=data.get('blood_type') or 'O+',
        product=data.get('product') or 'packed cells',
        units=int(data.get('units') or 1),
        urgency=data.get('urgency') or 'routine',
        availability=data.get('availability') or 'unknown',
        notes=data.get('notes'),
        requested_by=getattr(actor, 'id', None),
    )
    db.session.add(request)
    db.session.flush()
    enqueue(patient.id, encounter.id, 'bloodbank', priority=request.urgency or 'routine')
    return {'blood_request_id': request.id, 'encounter_id': encounter.id,
            'message': 'Blood product requested.'}


@domain_command('domain.clinical', 'result.record')
def record_result_view(context, data):
    actor = context.get('actor')
    _require(actor, 'record_result')
    patient = _patient(data)
    encounter = ensure_encounter(patient.id, 'outpatient', data=data, actor=actor)
    view = ResultView(
        patient_id=patient.id,
        encounter_id=encounter.id,
        result_type=data.get('result_type') or 'laboratory',
        result_reference=data.get('result_reference') or '',
        notification_sent=str(data.get('notification_sent')).lower() in
                          ('y', 'yes', 'true', '1', 'on'),
        viewed=True,
        provenance=data.get('provenance'),
        notes=data.get('notes'),
        viewed_by=getattr(actor, 'id', None),
    )
    db.session.add(view)
    db.session.flush()
    return {'result_view_id': view.id, 'message': 'Result access recorded.'}


def _vital_number(data, key, label, low, high, cast=float, required=False):
    raw = data.get(key)
    if raw in (None, ''):
        if required:
            raise WorkflowError(f'{label} is required.')
        return None
    try:
        value = cast(float(raw))
    except (TypeError, ValueError) as exc:
        raise WorkflowError(f'{label} must be a number.') from exc
    if value < low or value > high:
        raise WorkflowError(f'{label} must be between {low} and {high}.')
    return value


@domain_command('domain.clinical', 'vitals.record')
def record_vitals(context, data):
    actor = context.get('actor')
    patient = _patient(data)
    systolic = _vital_number(data, 'systolic', 'Systolic pressure', 40, 300, int)
    diastolic = _vital_number(data, 'diastolic', 'Diastolic pressure', 20, 200, int)
    if systolic is None or diastolic is None:
        bp = str(data.get('blood_pressure') or '').split('/')
        if len(bp) == 2:
            try:
                systolic = int(bp[0])
                diastolic = int(bp[1])
            except (TypeError, ValueError):
                systolic = diastolic = None
        if systolic is None or diastolic is None:
            raise WorkflowError('Blood pressure is required (systolic/diastolic).')
        if not (40 <= systolic <= 300 and 20 <= diastolic <= 200):
            raise WorkflowError('Blood pressure is outside a plausible range.')
    if systolic <= diastolic:
        raise WorkflowError('Systolic pressure must be higher than diastolic.')
    temperature = _vital_number(data, 'temperature', 'Temperature', 25, 45)
    pulse = _vital_number(data, 'pulse', 'Pulse', 20, 250, int) or \
        _vital_number(data, 'heart_rate', 'Pulse', 20, 250, int)
    respiratory_rate = _vital_number(data, 'respiratory_rate',
                                     'Respiratory rate', 5, 80, int)
    spo2 = _vital_number(data, 'spo2', 'SpO2', 0, 100, int)
    weight = _vital_number(data, 'weight', 'Weight', 0.5, 500)
    height = _vital_number(data, 'height', 'Height', 20, 300)
    pain_score = _vital_number(data, 'pain_score', 'Pain score', 0, 10, int)
    gcs = _vital_number(data, 'gcs', 'GCS', 3, 15, int)
    measured_at = datetime.now()
    if data.get('measured_at'):
        try:
            measured_at = datetime.fromisoformat(str(data['measured_at']))
        except ValueError as exc:
            raise WorkflowError('Measurement time must be a valid date/time.') from exc
    encounter = ensure_encounter(patient.id, 'outpatient', data=data, actor=actor)
    observation = VitalObservation(
        patient_id=patient.id, encounter_id=encounter.id,
        measured_at=measured_at, temperature=temperature, pulse=pulse,
        respiratory_rate=respiratory_rate, systolic=systolic,
        diastolic=diastolic, spo2=spo2, weight=weight, height=height,
        pain_score=pain_score, gcs=gcs, notes=data.get('notes'),
        recorded_by=getattr(actor, 'id', None))
    db.session.add(observation)
    vitals = {
        'blood_pressure': f'{systolic}/{diastolic}',
        'systolic': systolic, 'diastolic': diastolic,
        'temperature': temperature, 'pulse': pulse,
        'heart_rate': pulse, 'respiratory_rate': respiratory_rate,
        'spo2': spo2, 'weight': weight, 'height': height,
        'pain_score': pain_score, 'gcs': gcs,
    }
    vitals = {key: value for key, value in vitals.items()
              if value not in (None, '')}
    record = MedicalRecord(
        patient_id=patient.id, encounter_id=encounter.id,
        doctor_id=getattr(actor, 'id', None),
        chief_complaint=data.get('chief_complaint') or 'Vital signs',
        vital_signs=vitals, notes=data.get('notes'))
    db.session.add(record)
    db.session.flush()
    summary = f'BP {systolic}/{diastolic}'
    if temperature is not None:
        summary += f', temp {temperature}°C'
    if spo2 is not None:
        summary += f', SpO2 {spo2}%'
    record_event(encounter, 'vitals', f'Vital signs recorded: {summary}.', actor)
    log_audit_event('vital_observations', observation.id, 'CREATE',
                    new_values={'blood_pressure': f'{systolic}/{diastolic}',
                                'pulse': pulse, 'temperature': temperature,
                                'spo2': spo2},
                    user_id=getattr(actor, 'id', None))
    return {'observation_id': observation.id, 'record_id': record.id,
            'patient_id': patient.id, 'encounter_id': encounter.id,
            'message': 'Vital signs recorded.'}


