"""QF step engine and primitives.

A service can be written as a list of declarative steps in the project YAML:

    spec:
      steps:
        - find: {model: Patient, where: [{field: id, value: {param: patient_id}}], as: patient}
        - create: {model: Appointment, fields: {...}, as: appointment}
        - return: {appointment_id: "@appointment.id"}

The step engine is a QF language primitive: the engine only knows how to read,
create, update, aggregate and link records. All business decisions - which
model, which field, which condition, which transition - stay in the project
file. Small parameterised primitives cover cross-cutting operations (encounter
resolution, queueing, numbering, audit and events) so they do not need a
service-specific Python function.
"""
from __future__ import annotations

import hashlib
import os
import threading
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from hms.extensions import db
from hms.capabilities.registry import WorkflowError

_MISSING = object()
_PATIENT_LOCK = threading.Lock()


class StepError(WorkflowError):
    """A declarative step failed."""


# ---------------------------------------------------------------------------
# Value resolution
# ---------------------------------------------------------------------------

def _dotted(value, path: str):
    if value is None or not path:
        return value
    for part in str(path).split('.'):
        if part == '':
            continue
        if isinstance(value, dict):
            value = value.get(part, _MISSING)
        else:
            try:
                value = getattr(value, part)
            except AttributeError:
                value = _MISSING
        if value is _MISSING:
            return None
    return value


def resolve(source, scope: dict):
    """Resolve a project value against the step scope."""
    if isinstance(source, dict):
        if 'expr' in source:
            return _eval(source['expr'], scope)
        if 'param' in source:
            return scope.get('data', {}).get(source['param'], source.get('default'))
        if 'data' in source:
            return scope.get('data', {}).get(source['data'], source.get('default'))
        if 'step' in source:
            value = scope.get('steps', {}).get(source['step'])
            return _dotted(value, source.get('field', ''))
        if 'path' in source:
            return _dotted(scope, source['path'])
        if 'value' in source:
            return source['value']
        if 'now' in source:
            return datetime.now()
        if 'today' in source:
            return date.today()
        return {key: resolve(value, scope) for key, value in source.items()}
    if isinstance(source, str):
        if source.startswith('@'):
            return _dotted(scope.get('steps', {}), source[1:])
        if source.startswith('$'):
            return _dotted(scope.get('data', {}), source[1:])
        if source.startswith('='):
            return source[1:]
        return source
    return source


def _eval(expression, scope):
    from hms.services.qf_language import safe_eval
    eval_scope = {
        'data': scope.get('data', {}),
        'params': scope.get('data', {}),
        'context': scope.get('context', {}),
        'steps': scope.get('steps', {}),
        'step': scope.get('steps', {}),
        'vars': scope.get('vars', {}),
        'result': scope.get('result', {}),
    }
    eval_scope.update(scope.get('steps', {}))
    eval_scope.update(scope.get('vars', {}))
    return safe_eval(expression, eval_scope)


def _value(source, scope):
    value = resolve(source, scope)
    if isinstance(value, str) and value in ('', 'None'):
        return None
    return value


# ---------------------------------------------------------------------------
# Model / query helpers
# ---------------------------------------------------------------------------

def _model(name: str):
    from hms.services.qf_language import _model as model_for
    model = model_for(name)
    if model is None:
        raise StepError(f'unknown model {name!r}')
    return model


def _column(model, field):
    if '.' in field:
        first, rest = field.split('.', 1)
        relation = getattr(model, first, None)
        if relation is not None:
            target = getattr(relation.property, 'mapper', None)
            if target is not None:
                target_model = target.class_
                return getattr(target_model, rest)
    return getattr(model, field)


def _filter(model, query, item, scope):
    field = item.get('field')
    op = str(item.get('op') or 'eq').lower()
    value = _value(item.get('value'), scope)
    column = _column(model, field)
    if op in ('eq', '='):
        return query.filter(column == value)
    if op in ('ne', '!='):
        return query.filter(column != value)
    if op in ('gt', '>'):
        return query.filter(column > value)
    if op in ('gte', '>='):
        return query.filter(column >= value)
    if op in ('lt', '<'):
        return query.filter(column < value)
    if op in ('lte', '<='):
        return query.filter(column <= value)
    if op == 'like':
        return query.filter(column.ilike(f'%{value}%'))
    if op == 'in':
        return query.filter(column.in_(value or []))
    if op == 'not_in':
        return query.filter(~column.in_(value or []))
    if op == 'null':
        return query.filter(column.is_(None))
    if op == 'not_null':
        return query.filter(column.isnot(None))
    raise StepError(f'unknown filter operator {op!r}')


def _build_query(model_name, config, scope):
    from sqlalchemy import or_
    model = _model(model_name)
    query = db.session.query(model)
    for item in config.get('where') or config.get('filters') or []:
        query = _filter(model, query, item, scope)
    fields = config.get('search') or []
    term = scope.get('data', {}).get(config.get('search_param', 'q'))
    if fields and term:
        clauses = [_column(model, name).ilike(f'%{term}%') for name in fields]
        query = query.filter(or_(*clauses))
    for item in config.get('order') or []:
        column = _column(model, item.get('field'))
        query = query.order_by(column.desc()
                               if str(item.get('dir', 'asc')).lower() == 'desc'
                               else column.asc())
    if config.get('limit'):
        query = query.limit(int(config['limit']))
    return model, query


def _select(record, fields):
    if fields is None:
        return record
    if isinstance(fields, str):
        return getattr(record, fields, None)
    out = {}
    for key, path in fields.items():
        out[key] = _dotted(record, path)
    return out


def _record_result(record, config, scope):
    select = config.get('select')
    if select is None:
        return record
    if isinstance(select, dict):
        return {key: resolve({'step': config['_as'], 'field': path}, scope)
                if False else _dotted(record, path)
                for key, path in select.items()}
    return getattr(record, select, None)


# ---------------------------------------------------------------------------
# Generic primitives
# ---------------------------------------------------------------------------

def _as_list(data, key):
    value = data.get(key)
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _may(actor, permission):
    from hms.utils import has_permission
    return bool(has_permission(actor, permission))


def _medical_payload_values(data, actor):
    vitals = {key: data.get(key) for key in
              ('blood_pressure', 'heart_rate', 'pulse', 'respiratory_rate',
               'temperature', 'weight', 'height', 'pain_score', 'spo2',
               'oxygen_saturation', 'gcs')
              if data.get(key)} if _may(actor, 'record_vitals') else {}
    diagnosis = []
    if data.get('primary_diagnosis'):
        diagnosis.append({'type': 'primary', 'system': 'ICD-10-CM',
                          'description': data['primary_diagnosis'],
                          'code': data.get('primary_diagnosis_code')})
    if data.get('secondary_diagnosis'):
        diagnosis.append({'type': 'secondary', 'system': 'ICD-10-CM',
                          'description': data['secondary_diagnosis'],
                          'code': data.get('secondary_diagnosis_code')})
    procedures = []
    descriptions = _as_list(data, 'procedure_description')
    codes = _as_list(data, 'procedure_code')
    systems = _as_list(data, 'procedure_system')
    notes = _as_list(data, 'procedure_notes')
    for index, description in enumerate(descriptions):
        if not (description or '').strip():
            continue
        procedures.append({
            'system': systems[index] if index < len(systems) and systems[index] else 'ichi',
            'code': (codes[index] if index < len(codes) else '').strip(),
            'description': description.strip(),
            'notes': (notes[index] if index < len(notes) else '').strip()})
    treatment_codes = []
    descriptions = _as_list(data, 'treatment_code_description')
    codes = _as_list(data, 'treatment_code')
    notes = _as_list(data, 'treatment_code_notes')
    for index, description in enumerate(descriptions):
        if not (description or '').strip():
            continue
        treatment_codes.append({
            'system': 'ICHI',
            'code': (codes[index] if index < len(codes) else '').strip(),
            'description': description.strip(),
            'notes': (notes[index] if index < len(notes) else '').strip()})
    medications = []
    if _may(actor, 'prescribe_medication'):
        names = _as_list(data, 'medication_name')
        dosages = _as_list(data, 'medication_dosage')
        routes = _as_list(data, 'medication_route')
        frequencies = _as_list(data, 'medication_frequency')
        durations = _as_list(data, 'medication_duration')
        quantities = _as_list(data, 'medication_quantity')
        instructions = _as_list(data, 'medication_instructions')
        for index, name in enumerate(names):
            if not (name or '').strip():
                continue
            try:
                quantity = int(quantities[index] or 1) if index < len(quantities) else 1
            except (TypeError, ValueError):
                quantity = 1
            medications.append({
                'name': name.strip(),
                'dosage': dosages[index] if index < len(dosages) else '',
                'route': routes[index] if index < len(routes) else '',
                'frequency': frequencies[index] if index < len(frequencies) else '',
                'duration': durations[index] if index < len(durations) else '',
                'instructions': instructions[index] if index < len(instructions) else '',
                'quantity': max(quantity, 1)})
    payload = {}
    if data.get('primary_diagnosis') or data.get('secondary_diagnosis'):
        payload['diagnosis'] = diagnosis
    if procedures:
        payload['procedures'] = procedures
    if treatment_codes:
        payload['treatment_codes'] = treatment_codes
    if medications:
        payload['medications'] = medications
    if vitals:
        payload['vital_signs'] = vitals
    return payload


def _apply_patient_details(patient, data):
    address = {key: value for key, value in {
        'street': data.get('address_street') or data.get('street_address'),
        'city': data.get('address_city') or data.get('city'),
        'state': data.get('address_state') or data.get('state'),
        'zip_code': data.get('address_zip_code') or data.get('zip_code'),
        'country': data.get('address_country') or data.get('country'),
    }.items() if value}
    emergency = {key: value for key, value in {
        'name': data.get('emergency_name'),
        'relationship': data.get('emergency_relationship'),
        'phone': data.get('emergency_phone'),
        'email': data.get('emergency_email'),
    }.items() if value}
    insurance = {key: value for key, value in {
        'provider': data.get('insurance_provider'),
        'policy_number': data.get('insurance_policy_number') or data.get('insurance_policy'),
        'group_number': data.get('insurance_group_number') or data.get('insurance_group'),
        'member_id': data.get('insurance_member_id'),
    }.items() if value}
    patient.address = address or None
    patient.emergency_contact = emergency or None
    patient.insurance_info = insurance or None
    if 'codeword' in data:
        patient.codeword = (data.get('codeword') or '').strip() or None


_DAY_NAMES = {'monday': 0, 'mon': 0, '0': 0, 'tuesday': 1, 'tue': 1, '1': 1,
              'wednesday': 2, 'wed': 2, '2': 2, 'thursday': 3, 'thu': 3, '3': 3,
              'friday': 4, 'fri': 4, '4': 4, 'saturday': 5, 'sat': 5, '5': 5,
              'sunday': 6, 'sun': 6, '6': 6}


def _parse_schedule(text):
    import yaml
    from datetime import time
    if not text or not text.strip():
        return {'slot_minutes': None, 'weekly': {}, 'exceptions': {}}
    data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        raise ValueError('The schedule must be a YAML mapping.')
    unknown = set(data) - {'slot_minutes', 'weekly', 'exceptions', 'timezone', 'notes'}
    if unknown:
        raise ValueError('Unknown keys: ' + ', '.join(sorted(unknown)))

    def parse_range(value):
        if not isinstance(value, str) or '-' not in value:
            raise ValueError(f'Invalid time range {value!r}.')
        start_text, end_text = [part.strip() for part in value.split('-', 1)]
        start = time.fromisoformat(start_text)
        end = time.fromisoformat(end_text)
        if start >= end:
            raise ValueError(f'Range {value!r} must end after it starts.')
        return start, end

    def parse_ranges(value):
        if value is None:
            return []
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            raise ValueError('A day must be a list of "HH:MM-HH:MM" strings.')
        return [parse_range(item) for item in value]

    slot = data.get('slot_minutes')
    if slot is not None:
        slot = int(slot)
        if not 5 <= slot <= 240:
            raise ValueError('slot_minutes must be between 5 and 240.')
    weekly = {}
    for day_name, ranges in (data.get('weekly') or {}).items():
        key = str(day_name).strip().lower()
        if key not in _DAY_NAMES:
            raise ValueError(f'Unknown weekday {day_name!r}.')
        weekly[_DAY_NAMES[key]] = parse_ranges(ranges)
    exceptions = {}
    for day_text, ranges in (data.get('exceptions') or {}).items():
        exceptions[date.fromisoformat(str(day_text))] = parse_ranges(ranges)
    return {'slot_minutes': slot, 'weekly': weekly, 'exceptions': exceptions}


def _sessions_for_date(clinic, day):
    from hms.services.qf_models import get_model
    from datetime import time
    ClinicHoliday = get_model('ClinicHoliday')
    if ClinicHoliday.query.filter_by(clinic_id=clinic.id, holiday_date=day).first():
        return []
    if clinic.schedule_yaml:
        try:
            schedule = _parse_schedule(clinic.schedule_yaml)
        except ValueError:
            schedule = None
        if schedule:
            if day in schedule['exceptions']:
                return schedule['exceptions'][day]
            if schedule['weekly']:
                return schedule['weekly'].get(day.weekday(), [])
    working_days = clinic.working_days or '0,1,2,3,4'
    if str(day.weekday()) not in [item.strip() for item in working_days.split(',')]:
        return []
    try:
        start = time.fromisoformat(clinic.open_time or '09:00')
        end = time.fromisoformat(clinic.close_time or '17:00')
    except ValueError:
        return []
    return [(start, end)] if start < end else []


def _slot_minutes_for(clinic):
    if clinic.schedule_yaml:
        try:
            parsed = _parse_schedule(clinic.schedule_yaml)
            if parsed['slot_minutes']:
                return parsed['slot_minutes']
        except ValueError:
            pass
    return clinic.slot_minutes or 30


def _default_schedule_yaml(clinic):
    if clinic.schedule_yaml:
        return clinic.schedule_yaml
    days = []
    for index, name in enumerate(['monday', 'tuesday', 'wednesday', 'thursday',
                                  'friday', 'saturday', 'sunday']):
        if str(index) in (clinic.working_days or '0,1,2,3,4'):
            days.append(f'  {name}: ["{clinic.open_time or "09:00"}-{clinic.close_time or "17:00"}"]')
    return ('slot_minutes: %d\nweekly:\n%s\nexceptions:\n'
            '  "2026-12-25": []   # closed all day\n' % (
                clinic.slot_minutes or 30, '\n'.join(days)))


def _patient_payer_id(patient):
    info = patient.insurance_info or {}
    payer_name = info.get('payer') or info.get('provider')
    if payer_name:
        from hms.services.qf_models import get_model
        Payer = get_model('Payer')
        payer = Payer.query.filter(Payer.name.ilike(str(payer_name))).first()
        if payer is not None:
            return payer.id
    return None


def _truthy(value):
    return str(value).lower() in ('y', 'yes', 'true', '1', 'on')


def _meta_table(data):
    from hms.services.qf_models import get_model
    MetaTable = get_model('MetaTable')
    table = (db.session.get(MetaTable, int(data['table_id']))
             if data.get('table_id') else
             MetaTable.query.filter_by(name=data.get('table')).first())
    if table is None:
        raise StepError('Table not found.')
    return table


def _record_payload_for(table, data, record=None, files=None):
    import json
    payload = {}
    for field in table.fields:
        if field.is_deleted:
            continue
        value = data.get(field.name)
        if field.field_type in ('file', 'image', 'video'):
            upload = (files or {}).get(field.name)
            if upload is not None and getattr(upload, 'filename', ''):
                from hms.services.storage import store_upload
                config = field.field_config or {}
                info = store_upload(
                    upload, folder=config.get('storage_folder', 'uploads'),
                    naming_convention=config.get('naming_convention', 'timestamp_uuid'),
                    prefix=config.get('filename_prefix', ''),
                    allowed_extensions=config.get('allowed_extensions'),
                    max_size_mb=config.get('max_file_size', 10))
                payload[field.name] = info['path']
            else:
                payload[field.name] = getattr(record, field.name, None) if record else None
        elif field.field_type in ('json', 'drawing_annotation'):
            if value in (None, ''):
                payload[field.name] = None
            elif isinstance(value, (dict, list)):
                payload[field.name] = value
            else:
                try:
                    payload[field.name] = json.loads(value)
                except ValueError:
                    payload[field.name] = value
        elif field.field_type == 'boolean':
            payload[field.name] = _truthy(value)
        elif field.field_type in ('integer', 'number'):
            payload[field.name] = int(value) if value not in (None, '') else None
        elif field.field_type in ('float', 'decimal'):
            payload[field.name] = float(value) if value not in (None, '') else None
        elif field.field_type == 'foreign_key':
            payload[field.name] = int(value) if value not in (None, '') else None
        elif value == '':
            payload[field.name] = None
        else:
            payload[field.name] = value
    return payload


def _primitive(name, args, scope):
    data = scope.get('data', {})
    context = scope.get('context', {})
    actor = context.get('actor')
    actor_id = getattr(actor, 'id', None)

    if name == 'ensure_encounter':
        from hms.services.qf_models import get_model
        Encounter, EncounterEvent = get_model('Encounter'), get_model('EncounterEvent')
        patient_id = int(resolve(args.get('patient_id'), scope))
        encounter_type = resolve(args.get('encounter_type'), scope) or 'outpatient'
        payload = {**data, **{k: resolve(v, scope) for k, v in
                             (args.get('data') or {}).items()}}
        encounter_id = payload.get('encounter_id') or resolve(args.get('encounter_id'), scope)
        if encounter_id:
            encounter = db.session.get(Encounter, int(encounter_id))
            if encounter is None:
                raise StepError('Encounter not found.')
            if encounter.patient_id != patient_id:
                raise StepError('Encounter belongs to another patient.')
            return encounter
        doctor_id = resolve(args.get('doctor_id'), scope)
        department_id = resolve(args.get('department_id'), scope)
        doctor_id = int(doctor_id) if doctor_id not in (None, '') else None
        department_id = (int(department_id)
                         if department_id not in (None, '') else None)
        if args.get('reuse', True):
            active = ('active', 'triaged', 'in_consultation', 'admitted')
            query = Encounter.query.filter(
                Encounter.patient_id == patient_id,
                Encounter.status.in_(active),
                Encounter.encounter_type == encounter_type)
            existing = query.order_by(Encounter.created_at.desc(),
                                      Encounter.id.desc()).first()
            if existing is not None:
                if doctor_id and not existing.doctor_id:
                    existing.doctor_id = int(doctor_id)
                if department_id and not existing.department_id:
                    existing.department_id = int(department_id)
                db.session.flush()
                return existing
        prefixes = {'outpatient': 'OPD', 'home_consultation': 'HOME',
                    'er': 'ER', 'inpatient': 'ADM'}
        prefix = prefixes.get(encounter_type, 'ENC')
        today = datetime.now().strftime('%Y%m%d')
        base = f'{prefix}-{today}-'
        last = (Encounter.query.filter(Encounter.encounter_number.like(base + '%'))
                .order_by(Encounter.id.desc()).first())
        sequence = 1
        if last:
            try:
                sequence = int(last.encounter_number.rsplit('-', 1)[-1]) + 1
            except (ValueError, IndexError):
                sequence = Encounter.query.count() + 1
        encounter = Encounter(
            encounter_number=f'{base}{sequence:04d}',
            patient_id=patient_id, encounter_type=encounter_type,
            status='active',
            doctor_id=doctor_id,
            department_id=department_id,
            chief_complaint=resolve(args.get('chief_complaint'), scope),
            notes=resolve(args.get('notes'), scope), created_by=actor_id)
        db.session.add(encounter)
        db.session.flush()
        db.session.add(EncounterEvent(
            encounter_id=encounter.id, event_type='started',
            message=f'{encounter_type.replace("_", " ").title()} encounter opened.',
            user_id=actor_id))
        db.session.flush()
        return encounter

    if name == 'enqueue':
        from hms.services.qf_models import get_model
        ServiceQueue = get_model('ServiceQueue')
        patient_id = int(resolve(args.get('patient_id'), scope))
        encounter_id = resolve(args.get('encounter_id'), scope)
        queue_type = resolve(args.get('queue_type'), scope) or 'opd'
        existing = (ServiceQueue.query
                    .filter(ServiceQueue.patient_id == patient_id,
                            ServiceQueue.encounter_id == encounter_id,
                            ServiceQueue.queue_type == queue_type,
                            ServiceQueue.status.in_(('waiting', 'called')))
                    .order_by(ServiceQueue.arrival_time.desc()).first())
        priority = resolve(args.get('priority'), scope) or 'routine'
        if existing is not None:
            if priority in ('urgent', 'stat', 'emergency') and                     existing.priority not in ('urgent', 'stat', 'emergency'):
                existing.priority = priority
            existing.__dict__['created'] = False
            return existing
        entry = ServiceQueue(
            patient_id=patient_id, encounter_id=encounter_id,
            queue_type=queue_type,
            service_area_id=resolve(args.get('service_area_id'), scope),
            priority=priority, status='waiting',
            notes=resolve(args.get('notes'), scope))
        db.session.add(entry)
        db.session.flush()
        entry.__dict__['created'] = True
        return entry

    if name == 'next_number':
        from hms.utils import generate_patient_number
        prefix = resolve(args.get('prefix'), scope)
        model = _model(args.get('model') or 'Encounter')
        field = args.get('field') or 'encounter_number'
        if args.get('patient'):
            return generate_patient_number()
        today = datetime.now().strftime('%Y%m%d')
        base = f'{prefix}-{today}-'
        last = (db.session.query(model)
                .filter(getattr(model, field).like(base + '%'))
                .order_by(model.id.desc()).first())
        sequence = 1
        if last:
            try:
                sequence = int(getattr(last, field).rsplit('-', 1)[-1]) + 1
            except (ValueError, IndexError):
                sequence = db.session.query(model).count() + 1
        return f'{base}{sequence:04d}'

    if name == 'auto_charge':
        from hms.services.qf_models import get_model
        Patient, Claim, ClaimLine, ServiceCatalog, ChargeRule, PriorAuthorization = (
            get_model('Patient'), get_model('Claim'), get_model('ClaimLine'),
            get_model('ServiceCatalog'), get_model('ChargeRule'),
            get_model('PriorAuthorization'))
        patient_id = resolve(args.get('patient_id'), scope)
        if not patient_id:
            return {'charged': False}
        patient = db.session.get(Patient, int(patient_id))
        if patient is None:
            return {'charged': False}
        from hms.services.qf_seeders import run_seeder
        run_seeder('rcm')
        trigger = str(resolve(args.get('trigger_key'), scope) or '')
        charge_rule = ChargeRule.query.filter_by(trigger_key=trigger,
                                                 is_active=True).first()
        if charge_rule is None:
            charge_rule = ChargeRule.query.filter_by(
                trigger_key=f'service:{trigger}', is_active=True).first()
        code = (charge_rule.service_code if charge_rule is not None
                else (trigger[8:] if trigger.startswith('service:') else trigger))
        service = ServiceCatalog.query.filter_by(code=code).first()
        description = (resolve(args.get('description'), scope)
                       or (service.name if service else code) or 'Service')
        if service is None and description:
            service = (ServiceCatalog.query
                       .filter(ServiceCatalog.name.ilike(f'%{description}%'))
                       .order_by(ServiceCatalog.id).first())
        if service is not None:
            code = service.code
        amount = float(resolve(args.get('amount'), scope)
                       or (service.unit_price if service else 0) or 0)
        quantity = int(resolve(args.get('quantity'), scope) or 1)
        claim = (Claim.query
                 .filter(Claim.patient_id == patient.id,
                         Claim.status.in_(('draft', 'ready', 'hold')))
                 .order_by(Claim.id.desc()).first())
        if claim is None:
            today = datetime.now().strftime('%Y%m%d')
            base = f'CLM-{today}-'
            last = (Claim.query.filter(Claim.claim_number.like(base + '%'))
                    .order_by(Claim.id.desc()).first())
            sequence = 1
            if last:
                try:
                    sequence = int(last.claim_number.rsplit('-', 1)[-1]) + 1
                except (ValueError, IndexError):
                    sequence = Claim.query.count() + 1
            claim = Claim(claim_number=f'{base}{sequence:04d}',
                          patient_id=patient.id,
                          payer_id=_patient_payer_id(patient),
                          status='draft', total_amount=0, approved_amount=0,
                          created_by=actor_id)
            db.session.add(claim)
            db.session.flush()
        total = amount * quantity
        db.session.add(ClaimLine(claim_id=claim.id, service_code=code,
                                 description=description, quantity=quantity,
                                 unit_price=amount, total=total,
                                 trigger_source='auto'))
        claim.total_amount = Decimal(str(claim.total_amount or 0)) + Decimal(str(total))
        if not claim.billing_id:
            bill = _primitive('billing_draft', {'patient_id': patient.id}, scope)
            _primitive('billing_line', {'bill_id': bill.id, 'label': description,
                                        'amount': amount, 'quantity': quantity,
                                        'code': code}, scope)
        rule = ChargeRule.query.filter_by(trigger_key=f'service:{code}',
                                          requires_auth=True,
                                          is_active=True).first() or (
            charge_rule if charge_rule is not None and charge_rule.requires_auth
            else None)
        if rule is not None:
            auth = (PriorAuthorization.query
                    .filter_by(patient_id=patient.id, service_code=code,
                               status='approved').first())
            if auth is None:
                db.session.add(PriorAuthorization(
                    patient_id=patient.id, payer_id=claim.payer_id,
                    service_code=code, service_name=description,
                    status='pending', amount=total, created_by=actor_id))
        db.session.flush()
        return {'claim_id': claim.id, 'charged': True}

    if name == 'audit':
        from hms.utils import log_audit_event
        values = {key: _value(source, scope)
                  for key, source in (args.get('values') or {}).items()}
        log_audit_event(resolve(args.get('table'), scope),
                        resolve(args.get('record_id'), scope) or 0,
                        resolve(args.get('action'), scope) or 'UPDATE',
                        new_values=values, user_id=actor_id)
        return {'audited': True}

    if name == 'event':
        from hms.services.events import record_event
        from hms.services.qf_models import get_model
        Encounter = get_model('Encounter')
        encounter_id = resolve(args.get('encounter_id'), scope)
        encounter = (db.session.get(Encounter, int(encounter_id))
                     if encounter_id else None)
        if encounter is not None:
            record_event(encounter, resolve(args.get('type'), scope) or 'event',
                         str(resolve(args.get('message'), scope) or ''), actor)
        return {'recorded': encounter is not None}

    if name == 'deposit_balance':
        from sqlalchemy import func
        from hms.services.qf_models import get_model
        Payment = get_model('Payment')
        patient_id = resolve(args.get('patient_id'), scope)
        if not patient_id:
            return 0
        deposits = db.session.query(func.coalesce(func.sum(Payment.amount), 0)).filter(
            Payment.patient_id == int(patient_id),
            Payment.direction == 'deposit').scalar() or 0
        applied = db.session.query(func.coalesce(func.sum(Payment.amount), 0)).filter(
            Payment.patient_id == int(patient_id),
            Payment.direction == 'payment',
            Payment.method == 'deposit').scalar() or 0
        refunds = db.session.query(func.coalesce(func.sum(Payment.amount), 0)).filter(
            Payment.patient_id == int(patient_id),
            Payment.direction == 'refund').scalar() or 0
        return float(deposits) - float(applied) - float(refunds)

    if name == 'merge_patients':
        from hms.services.qf_models import get_model
        Patient = get_model('Patient')
        target = db.session.get(Patient, int(resolve(args.get('target'), scope)))
        duplicate = db.session.get(Patient, int(resolve(args.get('duplicate'), scope)))
        if target is None or duplicate is None:
            raise StepError('Choose both the surviving and duplicate patient.')
        if target.id == duplicate.id:
            raise StepError('Choose two different patients.')
        from hms.services.qf_bend import check_law
        if not check_law('merge_ok', [('u32', target.id),
                                      ('u32', duplicate.id)]):
            raise StepError('Bend refused the patient merge.')
        tables = ['Encounter', 'Appointment', 'MedicalRecord', 'LaboratoryTest',
                  'RadiologyOrder', 'BloodRequest', 'PharmacyDispense', 'Billing',
                  'Payment', 'Claim', 'PriorAuthorization', 'Referral',
                  'ServiceQueue', 'ResultView', 'ClinicalCertificate',
                  'PatientProfileEntry', 'ChatRoom', 'WorkflowInstance']
        moved = {}
        for table in tables:
            model = get_model(table)
            if model is None:
                continue
            count = (db.session.query(model)
                     .filter(model.patient_id == duplicate.id)
                     .update({'patient_id': target.id}, synchronize_session=False))
            if count:
                moved[table] = count
        Bed = get_model('Bed')
        released = (db.session.query(Bed)
                    .filter(Bed.patient_id == duplicate.id)
                    .update({'status': 'available', 'patient_id': None,
                             'encounter_id': None}, synchronize_session=False))
        if released:
            moved['Beds'] = released
        Billing = get_model('Billing')
        drafts = (Billing.query.filter_by(patient_id=target.id,
                                          payment_status='draft')
                  .order_by(Billing.id).all())
        if len(drafts) > 1:
            keeper = drafts[0]
            for extra in drafts[1:]:
                if float(extra.paid_amount or 0) > 0:
                    continue
                services = list(keeper.services or []) + list(extra.services or [])
                keeper.services = services
                keeper.total_amount = sum(float(item.get('total') or 0)
                                          for item in services)
                db.session.delete(extra)
                moved['Draft invoices combined'] = moved.get(
                    'Draft invoices combined', 0) + 1
        duplicate.is_active = False
        db.session.flush()
        return {'moved': moved, 'duplicate': duplicate.id, 'target': target.id}

    if name == 'number':
        kind = resolve(args.get('kind'), scope)
        from hms.utils import (generate_invoice_number,
                               generate_patient_number,
                               generate_receipt_number)
        if kind == 'patient':
            return generate_patient_number()
        if kind == 'invoice':
            return generate_invoice_number()
        if kind == 'receipt':
            return generate_receipt_number()
        if kind == 'claim':
            from hms.services.qf_models import get_model
            Claim = get_model('Claim')
            today = datetime.now().strftime('%Y%m%d')
            base = f'CLM-{today}-'
            last = (Claim.query.filter(Claim.claim_number.like(base + '%'))
                    .order_by(Claim.id.desc()).first())
            sequence = 1
            if last:
                try:
                    sequence = int(last.claim_number.rsplit('-', 1)[-1]) + 1
                except (ValueError, IndexError):
                    sequence = Claim.query.count() + 1
            return f'{base}{sequence:04d}'
        return None

    if name == 'billing_draft':
        from hms.services.qf_models import get_model
        Billing, Patient = get_model('Billing'), get_model('Patient')
        patient = db.session.get(Patient, int(resolve(args.get('patient_id'), scope)))
        encounter_id = resolve(args.get('encounter_id'), scope)
        bill = (Billing.query.filter_by(patient_id=patient.id,
                                        payment_status='draft')
                .order_by(Billing.id.desc()).first())
        if bill is not None:
            if encounter_id and not bill.encounter_id:
                bill.encounter_id = encounter_id
            return bill
        from hms.utils import generate_invoice_number
        bill = Billing(patient_id=patient.id, encounter_id=encounter_id,
                       invoice_number=generate_invoice_number(),
                       invoice_date=date.today(), total_amount=0,
                       paid_amount=0, payment_status='draft',
                       due_date=date.today() + timedelta(days=30),
                       services=[], created_by=actor_id)
        db.session.add(bill)
        db.session.flush()
        return bill

    if name == 'billing_line':
        from hms.services.qf_models import get_model
        Billing = get_model('Billing')
        bill = db.session.get(Billing, int(resolve(args.get('bill_id'), scope)))
        name = resolve(args.get('label') or args.get('name'), scope)
        price = Decimal(str(resolve(args.get('amount'), scope) or 0))
        quantity = max(int(resolve(args.get('quantity'), scope) or 1), 1)
        code = resolve(args.get('code'), scope) or ''
        services = list(bill.services or [])
        for item in services:
            if ((item.get('code') or '') == code and item.get('name') == name
                    and Decimal(str(item.get('amount') or 0)) == price):
                item['quantity'] = int(item.get('quantity') or 0) + quantity
                item['total'] = float(price * item['quantity'])
                break
        else:
            services.append({'code': code, 'name': name, 'amount': float(price),
                             'quantity': quantity, 'total': float(price * quantity)})
        bill.services = services
        total = sum((Decimal(str(item.get('total') or 0)) for item in services),
                    Decimal('0'))
        bill.total_amount = total
        paid = Decimal(str(bill.paid_amount or 0))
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
        db.session.flush()
        return bill

    if name == 'billing_recalc':
        from hms.services.qf_models import get_model
        Billing = get_model('Billing')
        bill = db.session.get(Billing, int(resolve(args.get('bill_id'), scope)))
        services = list(bill.services or [])
        total = sum((Decimal(str(item.get('total') or 0)) for item in services),
                    Decimal('0'))
        bill.services = services
        bill.total_amount = total
        paid = Decimal(str(bill.paid_amount or 0))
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
        db.session.flush()
        return bill

    if name == 'bill_services':
        names = data.get('service_name') or []
        if not isinstance(names, list):
            names = [names]
        amounts = data.get('service_amount') or []
        if not isinstance(amounts, list):
            amounts = [amounts]
        quantities = data.get('service_quantity') or []
        if not isinstance(quantities, list):
            quantities = [quantities]
        codes = data.get('service_code') or []
        if not isinstance(codes, list):
            codes = [codes]
        services = []
        total = 0.0
        for index, name in enumerate(names):
            if not (name or '').strip():
                continue
            amount = float(amounts[index] or 0) if index < len(amounts) else 0.0
            try:
                quantity = int(quantities[index] or 1)                     if index < len(quantities) else 1
            except (TypeError, ValueError):
                quantity = 1
            quantity = max(quantity, 1)
            code = (codes[index] if index < len(codes) else '') or ''
            line_total = amount * quantity
            services.append({'code': str(code).strip(), 'name': name.strip(),
                             'amount': amount, 'quantity': quantity,
                             'total': line_total})
            total += line_total
        return {'services': services, 'total': total}

    if name == 'claim_lines':
        from hms.services.qf_models import get_model
        Billing, Claim, ClaimLine = (get_model('Billing'), get_model('Claim'),
                                     get_model('ClaimLine'))
        bill = db.session.get(Billing, int(resolve(args.get('bill_id'), scope) or 0))
        claim = Claim.query.filter_by(billing_id=bill.id).first() if bill else None
        if claim is not None and claim.status in ('draft', 'ready', 'hold'):
            ClaimLine.query.filter_by(claim_id=claim.id).delete(
                synchronize_session=False)
            for item in resolve(args.get('services'), scope) or []:
                name = item.get('name') or item.get('description') or 'Service'
                quantity = int(item.get('quantity') or 1)
                unit_price = Decimal(str(item.get('amount') or item.get('unit_price') or 0))
                total = Decimal(str(item.get('total') or (unit_price * quantity)))
                db.session.add(ClaimLine(
                    claim_id=claim.id, service_code=item.get('code'),
                    description=name, quantity=quantity,
                    unit_price=unit_price, total=total,
                    trigger_source='invoice_edit'))
            claim.total_amount = bill.total_amount
            db.session.flush()
        return claim

    if name == 'medical_payload':
        return _medical_payload_values(data, actor)

    if name == 'dispense_lines':
        from hms.services.qf_models import get_model
        from hms.services.qf_seeders import run_seeder
        MedicalRecord, Medication, PharmacyDispense = (
            get_model('MedicalRecord'), get_model('Medication'),
            get_model('PharmacyDispense'))
        run_seeder('medications')
        record = db.session.get(MedicalRecord,
                                int(resolve(args.get('record_id'), scope)))
        for item in (record.medications or []) if record else []:
            name = (item.get('name') or '').strip()
            if not name:
                continue
            medication = Medication.query.filter(
                db.func.lower(Medication.name) == name.lower()).first()
            db.session.add(PharmacyDispense(
                patient_id=record.patient_id,
                encounter_id=record.encounter_id,
                medical_record_id=record.id,
                medication_id=medication.id if medication else None,
                medication_name=name,
                dosage=item.get('dosage'), route=item.get('route'),
                frequency=item.get('frequency'), duration=item.get('duration'),
                instructions=item.get('instructions'),
                quantity_ordered=max(int(item.get('quantity') or 1), 1),
                quantity_dispensed=0, status='pending'))
        db.session.flush()
        return {'created': True}

    if name == 'reset_dispense':
        from hms.services.qf_models import get_model
        MedicalRecord, PharmacyDispense = (get_model('MedicalRecord'),
                                            get_model('PharmacyDispense'))
        record = db.session.get(MedicalRecord,
                                int(resolve(args.get('record_id'), scope)))
        if record is not None:
            PharmacyDispense.query.filter_by(
                medical_record_id=record.id, status='pending').delete(
                    synchronize_session=False)
            db.session.flush()
        return {'reset': True}

    if name == 'complete_pharmacy_queue':
        from hms.services.qf_models import get_model
        ServiceQueue, PharmacyDispense = (get_model('ServiceQueue'),
                                          get_model('PharmacyDispense'))
        encounter_id = resolve(args.get('encounter_id'), scope)
        if not encounter_id:
            return {'completed': False}
        entry = (ServiceQueue.query
                 .filter_by(encounter_id=encounter_id, queue_type='pharmacy')
                 .filter(ServiceQueue.status.in_(('waiting', 'called')))
                 .first())
        remaining = (PharmacyDispense.query
                     .filter(PharmacyDispense.encounter_id == encounter_id,
                             PharmacyDispense.status.in_(('pending', 'prepared',
                                                          'partial')))
                     .count())
        if entry is not None and remaining == 0:
            entry.status = 'completed'
            entry.completed_at = datetime.now()
            db.session.flush()
            return {'completed': True}
        return {'completed': False}

    if name == 'chat_room':
        from hms.services.qf_models import get_model
        Patient, Encounter, ChatRoom, ChatMessage, ChatParticipant = (
            get_model('Patient'), get_model('Encounter'), get_model('ChatRoom'),
            get_model('ChatMessage'), get_model('ChatParticipant'))
        patient = db.session.get(Patient, int(resolve(args.get('patient_id'), scope)))
        encounter_id = resolve(args.get('encounter_id'), scope)
        encounter = (db.session.get(Encounter, int(encounter_id))
                     if encounter_id else None)
        if encounter is None:
            encounter = _primitive('ensure_encounter',
                                   {'patient_id': patient.id,
                                    'encounter_type': 'outpatient'}, scope)
        room = (ChatRoom.query.filter_by(patient_id=patient.id,
                                         encounter_id=encounter.id if encounter else None)
                .order_by(ChatRoom.id.desc()).first())
        if room is None:
            room = ChatRoom(name=f'{patient.first_name} {patient.last_name}',
                            room_type='patient', patient_id=patient.id,
                            encounter_id=encounter.id if encounter else None,
                            created_by=actor_id)
            db.session.add(room)
            db.session.flush()
            db.session.add(ChatMessage(room_id=room.id, user_id=actor_id,
                                       body='Room created for this visit.',
                                       message_type='system'))
            db.session.add(ChatParticipant(room_id=room.id, user_id=actor_id))
            db.session.flush()
        return room

    if name == 'chat_post':
        from hms.services.qf_models import get_model
        ChatRoom, ChatMessage = get_model('ChatRoom'), get_model('ChatMessage')
        room = db.session.get(ChatRoom, int(resolve(args.get('room_id'), scope)))
        if room is None:
            raise StepError('Chat room not found.')
        body = (resolve(args.get('body'), scope) or '').strip()
        if not body:
            raise StepError('Type a message before sending.')
        message = ChatMessage(room_id=room.id, user_id=actor_id, body=body,
                              message_type='text')
        db.session.add(message)
        room.last_message_at = datetime.now()
        db.session.flush()
        return message

    if name == 'reports_builder':
        from hms.services.qf_models import get_model
        from hms.services.qf_dynamic import get_table_data
        MetaTable = get_model('MetaTable')
        table_name = data.get('table')
        if not table_name:
            return {}
        table = MetaTable.query.filter_by(name=table_name, is_active=True).first()
        if table is None:
            return {}
        filters = {}
        if data.get('filter_field') and data.get('filter_value'):
            filters[data['filter_field']] = data['filter_value']
        records, total = get_table_data(table_name, filters,
                                        int(data.get('page') or 1),
                                        int(data.get('per_page') or 100))
        field_names = [field.name for field in table.fields
                       if not field.is_deleted]
        requested = [name.strip() for name in (data.get('fields') or '').split(',')
                     if name.strip()]
        if requested:
            field_names = [name for name in field_names if name in requested]
        rows = []
        for record in records:
            item = {}
            for name in field_names:
                value = getattr(record, name, '')
                item[name] = value.isoformat() if hasattr(value, 'isoformat') else value
            rows.append(item)
        sort_field = data.get('sort_field')
        if sort_field and sort_field in field_names:
            rows.sort(key=lambda row: str(row.get(sort_field, '')),
                      reverse=(data.get('sort_order') or 'ASC').upper() == 'DESC')
        return {'table': table.display_name, 'total': total,
                'filter': data.get('filter_value') or '-', 'rows': rows}

    if name == 'workflow_instance':
        from hms.services.qf_models import get_model
        WorkflowInstance, WorkflowTask = (get_model('WorkflowInstance'),
                                          get_model('WorkflowTask'))
        instance = (db.session.get(WorkflowInstance, int(data['instance_id']))
                    if data.get('instance_id') else None)
        if instance is None:
            return {}
        task = (WorkflowTask.query.filter_by(instance_id=instance.id,
                                             status='pending')
                .order_by(WorkflowTask.id.desc()).first())
        definition = instance.definition.definition or {}
        step = definition.get('steps', {}).get(task.step_key, {}) if task else {}
        return {'workflow': instance.definition.name if instance.definition else instance.workflow_key,
                'version': instance.workflow_version,
                'patient': (f'{instance.patient.first_name} {instance.patient.last_name}'
                            if instance.patient else '-'),
                'encounter': (instance.encounter.encounter_number
                              if instance.encounter else '-'),
                'current_step': instance.current_step, 'status': instance.status,
                'task_id': task.id if task else None,
                'task': task.step_key if task else '-',
                'task_name': step.get('name') if task else '-',
                'task_status': task.status if task else '-',
                'context': instance.context,
                'events': [{'when': event.created_at.isoformat() if event.created_at else None,
                            'event': event.event_type, 'from_step': event.from_step,
                            'to_step': event.to_step, 'payload': event.payload}
                           for event in instance.events]}

    if name == 'workflow_task':
        from hms.services.qf_models import get_model
        WorkflowTask = get_model('WorkflowTask')
        task = (db.session.get(WorkflowTask, int(data['task_id']))
                if data.get('task_id') else None)
        if task is None:
            return {}
        definition = task.instance.definition.definition or {}
        step = definition.get('steps', {}).get(task.step_key, {})
        return {'task_id': task.id, 'instance': task.instance_id,
                'workflow': task.instance.definition.name if task.instance.definition else '-',
                'step': task.step_key, 'name': step.get('name', task.step_key),
                'role': task.role, 'instructions': step.get('instructions'),
                'status': task.status, 'data': task.data}

    if name == 'workflow_task_fields':
        from hms.services.qf_models import get_model
        WorkflowTask = get_model('WorkflowTask')
        task = (db.session.get(WorkflowTask, int(data['task_id']))
                if data.get('task_id') else None)
        if task is None:
            return []
        definition = task.instance.definition.definition or {}
        step = definition.get('steps', {}).get(task.step_key, {})
        fields = []
        for field in (step.get('form') or {}).get('fields', []):
            fields.append({'name': field.get('name'),
                           'label': field.get('label', field.get('name')),
                           'type': field.get('type') or field.get('widget') or 'text',
                           'required': field.get('required', False),
                           'options': field.get('options'),
                           'value': (task.data or {}).get(field.get('name'))})
        return fields

    if name == 'workflow_widgets':
        from hms.services.qf_models import get_model
        QrokflowWidget = get_model('QrokflowWidget')
        from packs.core_platform.widgets import BUILTIN_WIDGETS
        rows = [{'key': item['key'], 'name': item['name'],
                 'category': item['category'],
                 'description': item.get('description'), 'status': 'builtin'}
                for item in BUILTIN_WIDGETS]
        rows += [{'id': item.id, 'key': item.key, 'name': item.name,
                  'category': item.category, 'description': item.description,
                  'status': item.status}
                 for item in QrokflowWidget.query.order_by(QrokflowWidget.name).all()]
        return rows

    if name == 'workflow_complete':
        from hms.services.qf_models import get_model
        from hms.services.qf_workflow import submit_task
        WorkflowTask = get_model('WorkflowTask')
        task = db.session.get(WorkflowTask, int(data.get('task_id') or 0))
        if task is None:
            raise StepError('Workflow task not found.')
        if task.status != 'pending':
            raise StepError('Workflow task is not pending.')
        definition = task.instance.definition.definition or {}
        step = definition.get('steps', {}).get(task.step_key, {})
        payload = {}
        for field in (step.get('form') or {}).get('fields', []):
            name = field.get('name')
            if not name:
                continue
            widget = field.get('widget') or field.get('type') or 'text'
            if widget == 'checkbox':
                payload[name] = bool(data.get(name))
            else:
                payload[name] = data.get(name, '')
            if field.get('required') and payload[name] in ('', None):
                raise StepError(f'{field.get("label", name)} is required.')
        from hms.services.qf_bend import check_law
        if not check_law('workflow_transition_ok', [('u32', 0), ('u32', 2)]):
            raise StepError('Bend refused the workflow task transition.')
        instance = submit_task(task.id, actor, payload)
        return {'instance_id': instance.id, 'message': 'Step completed.'}

    if name == 'workflow_widget_save':
        from hms.services.qf_models import get_model
        QrokflowWidget = get_model('QrokflowWidget')
        widget = (db.session.get(QrokflowWidget, int(data['widget_id']))
                  if data.get('widget_id') else None)
        if widget is None:
            widget = QrokflowWidget()
            db.session.add(widget)
        widget.key = (data.get('key') or '').strip()
        widget.name = (data.get('name') or '').strip()
        widget.category = (data.get('category') or 'custom').strip()
        widget.description = data.get('description')
        widget.status = data.get('status') or 'draft'
        widget.html_template = data.get('html_template') or ''
        widget.css = data.get('css') or ''
        widget.js = data.get('js') or ''
        widget.csp = data.get('csp') or ''
        try:
            widget.height = int(data.get('height') or 320)
        except (TypeError, ValueError):
            widget.height = 320
        import json
        try:
            widget.preview_data = json.loads(data.get('preview_data') or '{}')
        except ValueError as exc:
            raise StepError('Preview data must be valid JSON.') from exc
        widget.created_by = widget.created_by or actor_id
        db.session.flush()
        return {'widget_id': widget.id, 'message': 'Widget saved.'}

    if name == 'core_table_save':
        from hms.services.qf_models import get_model
        from hms.services.qf_dynamic import create_physical_table
        MetaTable = get_model('MetaTable')
        table = (db.session.get(MetaTable, int(data['table_id']))
                 if data.get('table_id') else None)
        if table is None:
            import re
            name = (data.get('name') or '').strip()
            if not re.fullmatch(r'[a-z][a-z0-9_]{0,62}', name or '') \
                    or name.startswith('sqlite_'):
                raise StepError('Table name must start with a lowercase letter '
                                'and contain only letters, numbers and underscores.')
            if MetaTable.query.filter_by(name=name).first():
                raise StepError('A table with this name already exists.')
            table = MetaTable(name=name, created_by=actor_id)
            db.session.add(table)
        if not (data.get('display_name') or '').strip():
            raise StepError('Display name is required.')
        table.display_name = data['display_name']
        table.module_name = data.get('module_name') or table.module_name or 'custom'
        table.description = data.get('description')
        table.is_active = _truthy(data.get('is_active', 'y'))
        table.audit_enabled = _truthy(data.get('audit_enabled', 'y'))
        table.soft_delete_enabled = _truthy(data.get('soft_delete_enabled', 'y'))
        table.updated_by = actor_id
        db.session.commit()
        if not data.get('table_id'):
            create_physical_table(table)
        return {'table_id': table.id, 'table': table.name}

    if name == 'core_table_sync':
        from hms.services.qf_models import get_model
        from hms.services.qf_dynamic import create_physical_table
        MetaTable = get_model('MetaTable')
        created = sum(1 for table in MetaTable.query.all()
                      if create_physical_table(table))
        return {'message': f'{created} physical table(s) synced.'}

    if name == 'core_field_save':
        from hms.services.qf_models import get_model
        from hms.services.qf_dynamic import migrate_table_structure
        MetaField = get_model('MetaField')
        table = _meta_table(data)
        field = (db.session.get(MetaField, int(data['field_id']))
                 if data.get('field_id') else None)
        import re
        name = (data.get('name') or '').strip()
        if not re.fullmatch(r'[a-z][a-z0-9_]{0,62}', name or ''):
            raise StepError('Field name must start with a lowercase letter and contain only letters, numbers and underscores.')
        duplicate = MetaField.query.filter(
            MetaField.table_id == table.id, MetaField.name == name,
            MetaField.is_deleted.is_(False))
        if field is not None:
            duplicate = duplicate.filter(MetaField.id != field.id)
        if duplicate.first():
            raise StepError('A field with this name already exists in this table.')
        if field is None:
            field = MetaField(table_id=table.id, name=name)
            db.session.add(field)
        if not (data.get('display_name') or '').strip():
            raise StepError('Display name is required.')
        field.name = name
        field.display_name = data['display_name']
        field.field_type = data.get('field_type') or 'string'
        field.max_length = int(data['max_length']) if data.get('max_length') else None
        field.is_nullable = _truthy(data.get('is_nullable', 'y'))
        field.is_unique = _truthy(data.get('is_unique'))
        default = data.get('default_value')
        if field.field_type == 'boolean':
            default = 'true' if _truthy(default) else 'false'
        field.default_value = default
        field.display_order = int(data.get('display_order') or 0)
        field.is_searchable = _truthy(data.get('is_searchable', 'y'))
        field.is_visible_in_list = _truthy(data.get('is_visible_in_list', 'y'))
        field.is_visible_in_form = _truthy(data.get('is_visible_in_form', 'y'))
        field.help_text = data.get('help_text')
        is_fk = field.field_type == 'foreign_key'
        field.related_table_id = int(data['related_table_id']) if is_fk and data.get('related_table_id') else None
        field.display_field = data.get('display_field') if is_fk else None
        field.relationship_type = (data.get('relationship_type') or 'many_to_one') if is_fk else None
        config = dict(field.field_config or {})
        if field.field_type in ('file', 'image', 'video'):
            config.update({
                'storage_folder': data.get('storage_folder') or 'uploads',
                'naming_convention': data.get('naming_convention') or 'timestamp_uuid',
                'filename_prefix': (data.get('filename_prefix') or '').strip(),
                'max_file_size': int(data.get('max_file_size') or 10)})
            raw = (data.get('allowed_extensions') or '').strip()
            if raw:
                config['allowed_extensions'] = [ext.strip().lower().lstrip('.')
                                                for ext in raw.split(',') if ext.strip()]
        elif field.field_type == 'drawing_annotation':
            config.update({'canvas_width': int(data.get('canvas_width') or 800),
                           'canvas_height': int(data.get('canvas_height') or 600),
                           'drawing_tools': data.get('drawing_tools') or 'pen,highlighter,text,line,square,circle,eraser',
                           'base_image_url': (data.get('base_image_url') or '').strip()})
        elif field.field_type == 'json':
            raw = (data.get('json_fields') or '').strip()
            if raw:
                import json
                try:
                    config['schema'] = json.loads(raw)
                except ValueError as exc:
                    raise StepError('JSON sub-fields must be valid JSON.') from exc
        field.field_config = config or None
        db.session.commit()
        migrate_table_structure(table)
        return {'table_id': table.id, 'field_id': field.id, 'table': table.name}

    if name == 'core_field_delete':
        from hms.services.qf_models import get_model
        from hms.services.qf_dynamic import soft_delete_field
        MetaField = get_model('MetaField')
        field = db.session.get(MetaField, int(data.get('field_id') or 0))
        if field is None:
            raise StepError('Field not found.')
        table_id = field.table_id
        if not soft_delete_field(table_id, field.name):
            raise StepError('Could not delete field.')
        return {'table_id': table_id, 'field_id': field.id,
                'message': f'Field "{field.display_name}" deleted.'}

    if name == 'core_field_form':
        from hms.services.qf_models import get_model
        MetaField = get_model('MetaField')
        field = (db.session.get(MetaField, int(data['field_id']))
                 if data.get('field_id') else None)
        if field is None:
            return {'is_nullable': 'y', 'is_searchable': 'y',
                    'is_visible_in_list': 'y', 'is_visible_in_form': 'y',
                    'display_order': 0}
        config = field.field_config or {}
        return {'table_id': field.table_id, 'field_id': field.id,
                'name': field.name, 'display_name': field.display_name,
                'field_type': field.field_type, 'max_length': field.max_length,
                'is_nullable': 'y' if field.is_nullable else '',
                'is_unique': 'y' if field.is_unique else '',
                'default_value': field.default_value,
                'display_order': field.display_order,
                'is_searchable': 'y' if field.is_searchable else '',
                'is_visible_in_list': 'y' if field.is_visible_in_list else '',
                'is_visible_in_form': 'y' if field.is_visible_in_form else '',
                'help_text': field.help_text,
                'related_table_id': field.related_table_id,
                'display_field': field.display_field,
                'relationship_type': field.relationship_type,
                'storage_folder': config.get('storage_folder', 'uploads'),
                'naming_convention': config.get('naming_convention', 'timestamp_uuid'),
                'filename_prefix': config.get('filename_prefix', ''),
                'allowed_extensions': ','.join(config.get('allowed_extensions') or []),
                'max_file_size': config.get('max_file_size', 10),
                'canvas_width': config.get('canvas_width', 800),
                'canvas_height': config.get('canvas_height', 600),
                'drawing_tools': config.get('drawing_tools', ''),
                'base_image_url': config.get('base_image_url', ''),
                'json_fields': ''}

    if name == 'core_foreign_options':
        from hms.services.qf_models import get_model
        from hms.services.qf_dynamic import get_dynamic_model
        MetaField, MetaTable = get_model('MetaField'), get_model('MetaTable')
        table_name = data.get('table_name') or data.get('table')
        display_field = data.get('display_field')
        if not table_name and data.get('field_name'):
            field = MetaField.query.filter_by(name=data['field_name']).first()
            if field and field.related_table:
                table_name = field.related_table.name
                display_field = field.display_field
        if not table_name:
            return []
        table = MetaTable.query.filter_by(name=table_name).first()
        model = get_dynamic_model(table_name)
        if table is None or model is None:
            return []
        fields = [name.strip() for name in (display_field or '').split(',') if name.strip()]
        if not fields:
            fields = [field.name for field in table.fields
                      if field.is_visible_in_list and not field.is_deleted][:2]
        options = []
        for record in model.query.limit(int(data.get('limit') or 500)).all():
            label = ' · '.join(str(getattr(record, name, '')) for name in fields
                               if getattr(record, name, '') not in (None, ''))
            options.append({'id': record.id, 'label': label or f'#{record.id}'})
        return options

    if name == 'core_record_create':
        from hms.services.qf_dynamic import create_table_record
        table = _meta_table(data)
        payload = _record_payload_for(table, data, files=context.get('files'))
        payload['created_by'] = actor_id
        payload['updated_by'] = actor_id
        record = create_table_record(table.name, payload)
        return {'table': table.name, 'table_id': table.id, 'record_id': record.id}

    if name == 'core_record_update':
        from hms.services.qf_dynamic import get_dynamic_model, update_table_record
        table = _meta_table(data)
        record_id = int(data.get('record_id') or 0)
        model = get_dynamic_model(table.name)
        record = db.session.get(model, record_id)
        if record is None:
            raise StepError('Record not found.')
        payload = _record_payload_for(table, data, record=record, files=context.get('files'))
        payload['updated_by'] = actor_id
        update_table_record(table.name, record_id, payload)
        return {'table': table.name, 'table_id': table.id, 'record_id': record_id}

    if name == 'core_record_delete':
        from hms.services.qf_dynamic import soft_delete_record
        table = _meta_table(data)
        record_id = int(data.get('record_id') or 0)
        if not soft_delete_record(table.name, record_id, actor_id):
            raise StepError('Could not delete record.')
        return {'table': table.name, 'table_id': table.id,
                'record_id': record_id, 'message': 'Record deleted.'}

    if name == 'form_defaults_create':
        from hms.services.qf_models import get_model
        MetaTable, FormTemplate, FormField = (get_model('MetaTable'),
                                              get_model('FormTemplate'),
                                              get_model('FormField'))
        mapping = {'string': 'text', 'text': 'textarea', 'integer': 'number',
                   'float': 'number', 'decimal': 'number', 'boolean': 'checkbox',
                   'date': 'date', 'datetime': 'datetime', 'json': 'json_subform',
                   'file': 'file'}
        created = []
        for table in MetaTable.query.filter_by(is_active=True,
                                               is_system_table=True).all():
            if FormTemplate.query.filter_by(table_id=table.id,
                                            is_default=True).first():
                continue
            template = FormTemplate(
                name=f'{table.name}_default',
                display_name=f'Default {table.display_name} Form',
                description=f'Auto-generated default form for {table.display_name}',
                table_id=table.id, is_default=True, form_config={},
                created_by=actor_id, updated_by=actor_id)
            db.session.add(template)
            db.session.flush()
            for field in sorted(table.fields, key=lambda item: item.display_order):
                if field.is_deleted or field.name in (
                        'id', 'created_at', 'updated_at', 'created_by', 'updated_by',
                        'is_deleted', 'deleted_at', 'deleted_by'):
                    continue
                db.session.add(FormField(
                    template_id=template.id,
                    field_type=mapping.get(field.field_type, 'text'),
                    name=field.name, label=field.display_name,
                    help_text=field.help_text, is_required=not field.is_nullable,
                    display_order=field.display_order,
                    table_field_mapping=field.name))
            created.append(template.name)
        return {'created': len(created),
                'message': f'Created {len(created)} default forms.'}

    if name == 'form_field_save':
        import re
        from hms.services.qf_models import get_model
        FormTemplate, FormField, FormSection = (
            get_model('FormTemplate'), get_model('FormField'),
            get_model('FormSection'))
        template = (db.session.get(FormTemplate, int(data['form_id']))
                    if data.get('form_id') else
                    FormTemplate.query.filter_by(name=data.get('form')).first())
        if template is None:
            raise StepError('Form not found.')
        field = (db.session.get(FormField, int(data['field_id']))
                 if data.get('field_id') else None)
        name = (data.get('name') or '').strip()
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,62}', name or ''):
            raise StepError('Field name must start with a lowercase letter and contain only letters, numbers and underscores.')
        duplicate = FormField.query.filter_by(template_id=template.id, name=name)
        if field is not None:
            duplicate = duplicate.filter(FormField.id != field.id)
        if duplicate.first():
            raise StepError('A field with this name already exists in this form.')
        if field is None:
            field = FormField(template_id=template.id, name=name)
            db.session.add(field)
        if not (data.get('label') or '').strip():
            raise StepError('Field label is required.')
        field.name = name
        field.label = data['label']
        field.field_type = data.get('field_type') or 'text'
        field.placeholder = data.get('placeholder')
        field.help_text = data.get('help_text')
        field.is_required = _truthy(data.get('is_required'))
        field.display_order = int(data.get('display_order') or 0)
        field.is_visible = _truthy(data.get('is_visible', 'y'))
        field.table_field_mapping = data.get('table_field_mapping') or None
        field.validation_rules = {}
        field.field_config = {}
        section_id = data.get('section_id')
        if section_id not in (None, '', '0'):
            section = db.session.get(FormSection, int(section_id))
            if section and section.template_id == template.id:
                field.section_id = section.id
        db.session.flush()
        return {'form_id': template.id, 'field_id': field.id,
                'message': 'Field saved.'}

    if name == 'form_field_form':
        from hms.services.qf_models import get_model
        FormField = get_model('FormField')
        row = (db.session.get(FormField, int(data['field_id']))
               if data.get('field_id') else None)
        if row is None:
            return {'form_id': data.get('form_id'), 'is_visible': 'y',
                    'display_order': 0}
        config = row.field_config or {}
        validation = row.validation_rules or {}
        return {'form_id': row.template_id,
                'table_id': row.template.table_id if row.template else None,
                'field_id': row.id, 'name': row.name, 'label': row.label,
                'field_type': row.field_type, 'placeholder': row.placeholder,
                'help_text': row.help_text,
                'is_required': 'y' if row.is_required else '',
                'display_order': row.display_order,
                'is_visible': 'y' if row.is_visible else '',
                'table_field_mapping': row.table_field_mapping,
                'section_id': row.section_id,
                'min_length': validation.get('min_length'),
                'max_length': validation.get('max_length'),
                'min_value': validation.get('min_value'),
                'max_value': validation.get('max_value'),
                'regex_pattern': validation.get('regex'),
                'default_value': config.get('default_value'),
                'allow_multiple': 'y' if config.get('allow_multiple') else '',
                'file_types': ','.join(config.get('file_types') or []),
                'max_file_size': config.get('max_file_size', 10),
                'dropdown_source_table': '',
                'dropdown_display_field': config.get('display_field'),
                'dropdown_value_field': config.get('value_field'),
                'dropdown_options': '\n'.join(config.get('options') or []),
                'json_fields': '',
                'base_image_url': config.get('base_image_url', ''),
                'drawing_tools': ','.join(config.get('drawing_tools') or []),
                'canvas_width': config.get('canvas_width', 800),
                'canvas_height': config.get('canvas_height', 600),
                'stroke_colors': ','.join(config.get('stroke_colors') or [])}

    if name == 'form_render_fields':
        from hms.services.qf_models import get_model
        FormTemplate = get_model('FormTemplate')
        template = (db.session.get(FormTemplate, int(data['form_id']))
                    if data.get('form_id') else None)
        if template is None:
            return []
        mapping = {'text': 'text', 'email': 'email', 'number': 'number',
                   'date': 'date', 'datetime': 'datetime-local',
                   'textarea': 'textarea', 'checkbox': 'checkbox',
                   'radio': 'select', 'dropdown': 'select',
                   'list_values': 'multiselect', 'file': 'file',
                   'image': 'file', 'video': 'file',
                   'drawing_annotation': 'textarea', 'json_subform': 'textarea'}
        fields = []
        for field in sorted(template.fields, key=lambda item: item.display_order):
            if not field.is_visible:
                continue
            config = field.field_config or {}
            item = {'key': field.name, 'label': field.label,
                    'type': mapping.get(field.field_type, 'text'),
                    'required': field.is_required,
                    'placeholder': field.placeholder, 'help': field.help_text,
                    'value': config.get('default_value'),
                    'section': field.section.name if field.section else template.display_name,
                    'icon': 'fas fa-file-lines'}
            if field.field_type in ('dropdown', 'radio', 'list_values'):
                item['options'] = [{'value': option, 'label': option}
                                   for option in config.get('options') or []]
            fields.append(item)
        return fields

    if name == 'form_submit':
        import json
        from hms.services.qf_models import get_model
        from hms.services.qf_dynamic import create_table_record
        FormTemplate, FormSubmission, FormFieldValue, MetaTable = (
            get_model('FormTemplate'), get_model('FormSubmission'),
            get_model('FormFieldValue'), get_model('MetaTable'))
        template = (db.session.get(FormTemplate, int(data['form_id']))
                    if data.get('form_id') else
                    FormTemplate.query.filter_by(name=data.get('form')).first())
        if template is None:
            raise StepError('Form not found.')
        errors = []
        submission_data = {}
        field_values = {}
        for field in template.fields:
            if not field.is_visible:
                continue
            value = data.get(field.name)
            if field.is_required and value in (None, ''):
                errors.append(f'{field.label} is required.')
                continue
            if field.field_type == 'checkbox':
                submission_data[field.name] = _truthy(value)
                field_values[field.id] = {'value': str(_truthy(value))}
            elif field.field_type in ('json_subform', 'drawing_annotation') and value:
                try:
                    submission_data[field.name] = json.loads(value)
                except ValueError:
                    submission_data[field.name] = value
                field_values[field.id] = {'value': value}
            else:
                submission_data[field.name] = value
                field_values[field.id] = {'value': value}
        if errors:
            raise StepError(' '.join(errors))
        from hms.services.qf_bend import check_law
        visible = [field for field in template.fields if field.is_visible]
        provided = sum(1 for field in visible
                       if data.get(field.name) not in (None, ''))
        required = sum(1 for field in visible if field.is_required)
        if not check_law('form_submission_ok',
                         [('u32', template.id), ('u32', provided),
                          ('u32', required)]):
            raise StepError('Bend refused the form submission.')
        submission = FormSubmission(template_id=template.id,
                                    submission_data=submission_data,
                                    submitted_by=actor_id, status='submitted')
        db.session.add(submission)
        db.session.flush()
        table_record_id = None
        if template.table_id:
            table = db.session.get(MetaTable, template.table_id)
            if table:
                table_data = {}
                for field in template.fields:
                    if field.table_field_mapping and field.name in submission_data:
                        table_data[field.table_field_mapping] = submission_data[field.name]
                if table_data:
                    table_data['created_by'] = actor_id
                    table_data['updated_by'] = actor_id
                    record = create_table_record(table.name, table_data)
                    table_record_id = record.id
                    submission.related_record_id = record.id
        for field_id, values in field_values.items():
            db.session.add(FormFieldValue(submission_id=submission.id,
                                          field_id=field_id, value=values.get('value')))
        db.session.flush()
        return {'submission_id': submission.id, 'form_id': template.id,
                'record_id': table_record_id,
                'table': (db.session.get(MetaTable, template.table_id).name
                          if template.table_id and db.session.get(MetaTable, template.table_id)
                          else None),
                'message': 'Form submitted successfully.'}

    if name == 'permission_catalog':
        from hms.services.qf_permission_catalog import PERMISSION_GROUPS
        return [{'value': permission,
                 'label': permission.replace('_', ' ').title() + f' · {group}'}
                for group, permissions in PERMISSION_GROUPS.items()
                for permission in permissions]

    if name == 'password_hash':
        from werkzeug.security import generate_password_hash
        return generate_password_hash(resolve(args.get('password'), scope)
                                     or 'password123')

    if name == 'permission_check':
        from hms.utils import has_permission
        return bool(has_permission(actor, resolve(args.get('permission'), scope)))

    if name == 'active_admin_count':
        from hms.services.qf_models import get_model
        User, Role = get_model('User'), get_model('Role')
        return (User.query.join(Role)
                .filter(db.func.lower(Role.name) == 'admin',
                        User.active.is_(True)).count())

    if name == 'menu_items':
        from hms.services.qf_models import get_model
        MenuItem = get_model('MenuItem')

        def resolve_url(action_type, target):
            if not target:
                return '#'
            return f'/q/{target}' if action_type == 'page' else target

        def tree(parent_id=None):
            return [{'id': row.id, 'name': row.name,
                     'display_name': row.display_name, 'icon': row.icon,
                     'menu_type': row.menu_type,
                     'action_type': row.action_type,
                     'action_target': row.action_target,
                     'permissions': row.permissions, 'active': row.is_active,
                     'url': resolve_url(row.action_type, row.action_target),
                     'children': tree(row.id)}
                    for row in MenuItem.query.order_by(
                        MenuItem.sort_order, MenuItem.name).all()
                    if row.parent_id == parent_id]
        return {'menu_items': tree()}

    if name == 'role_permissions':
        from hms.models import Role
        from hms.services.qf_permission_catalog import ALL_PERMISSIONS

        def truthy(value):
            return str(value).lower() in ('y', 'yes', 'true', '1', 'on')

        permissions = {perm: truthy(data.get(f'perm_{perm}'))
                       for perm in ALL_PERMISSIONS}
        table_permissions = {}
        for key, value in data.items():
            if key.startswith('table_') and truthy(value):
                parts = key[6:].split('_', 1)
                if len(parts) == 2:
                    table_permissions.setdefault(parts[0], {})[parts[1]] = True
        module_permissions = {}
        for key, value in data.items():
            if key.startswith('module_') and truthy(value):
                rest = key[7:]
                for suffix in ('_read', '_write', '_delete', '_form_submit',
                               '_form_accept'):
                    if rest.endswith(suffix):
                        module_permissions.setdefault(
                            rest[:-len(suffix)], {})[suffix[1:]] = True
                        break
        return {'permissions': permissions,
                'table_permissions': table_permissions,
                'module_permissions': module_permissions,
                'is_db_admin': truthy(data.get('is_db_admin'))}

    if name == 'vitals_payload':
        values = {}
        for field in ('blood_pressure', 'heart_rate', 'temperature',
                      'respiratory_rate', 'oxygen_saturation', 'gcs', 'weight'):
            value = data.get(field)
            if isinstance(value, str):
                value = value.strip()
            if value not in (None, ''):
                values[field] = value
        return values or None

    if name == 'merge_vitals':
        from hms.services.qf_models import get_model
        Encounter = get_model('Encounter')
        encounter = db.session.get(Encounter,
                                   int(resolve(args.get('encounter_id'), scope) or 0))
        values = resolve(args.get('values'), scope) or {}
        if encounter is not None and values:
            encounter.vital_signs = {**(encounter.vital_signs or {}), **values}
            db.session.flush()
        return encounter

    if name == 'encounter_timeline':
        from hms.services.qf_models import get_model
        Encounter, EncounterEvent = get_model('Encounter'), get_model('EncounterEvent')
        encounter = (db.session.get(Encounter, int(data['encounter_id']))
                     if data.get('encounter_id') else None)
        if encounter is None:
            return []
        events = []
        for event in (EncounterEvent.query.filter_by(encounter_id=encounter.id)
                      .order_by(EncounterEvent.created_at.desc()).limit(200).all()):
            events.append({'label': event.event_type.replace('_', ' ').title(),
                           'detail': event.message or '',
                           'created_at': event.created_at.isoformat() if event.created_at else None,
                           'kind': 'event', 'url': None})
        for model_name, kind, label_field in (
                ('MedicalRecord', 'clinical', 'chief_complaint'),
                ('LaboratoryTest', 'laboratory', 'test_type'),
                ('RadiologyOrder', 'radiology', 'modality'),
                ('BloodRequest', 'blood', 'blood_type'),
                ('Billing', 'billing', 'invoice_number'),
                ('Referral', 'referral', 'direction'),
                ('ResultView', 'result', 'result_type')):
            model = get_model(model_name)
            if model is None:
                continue
            for row in model.query.filter_by(encounter_id=encounter.id).all():
                when = (getattr(row, 'created_at', None)
                        or getattr(row, 'visit_date', None)
                        or getattr(row, 'test_date', None))
                events.append({'label': f'{kind.title()}: {getattr(row, label_field, "") or model_name}',
                               'detail': getattr(row, 'status', '') or '',
                               'created_at': when.isoformat() if when else None,
                               'kind': kind, 'url': None})
        events.sort(key=lambda item: item['created_at'] or '', reverse=True)
        return events

    if name == 'seed':
        from hms.services.qf_seeders import run_seeder
        run_seeder(resolve(args.get('seed_name') or args.get('name'), scope))
        return {'seeded': True}

    if name == 'allocate_stock':
        from hms.services.qf_models import get_model
        PharmacyStockMovement = get_model('PharmacyStockMovement')
        batches = resolve(args.get('batches'), scope) or []
        remaining = int(resolve(args.get('quantity'), scope) or 0)
        reference = resolve(args.get('reference'), scope)
        notes = resolve(args.get('notes'), scope)
        allocations = []
        for batch in batches:
            if remaining <= 0:
                break
            take = min(int(batch.quantity or 0), remaining)
            if take <= 0:
                continue
            batch.quantity = int(batch.quantity or 0) - take
            remaining -= take
            allocations.append({'stock_id': batch.id, 'quantity': take})
            db.session.add(PharmacyStockMovement(
                stock_id=batch.id, medication_id=batch.medication_id,
                dispensary=batch.dispensary, movement_type='dispense',
                quantity=-take, reference=reference, notes=notes,
                user_id=actor_id))
        db.session.flush()
        return {'allocations': allocations, 'allocated': sum(
            item['quantity'] for item in allocations)}

    if name == 'bend_booking_guard':
        from hms.services.qf_bend import BendError, assert_free
        from hms.services.qf_models import get_model
        Appointment = get_model('Appointment')
        doctor_id = resolve(args.get('doctor_id'), scope)
        start = resolve(args.get('start'), scope)
        duration = int(resolve(args.get('duration'), scope) or 30)
        exclude_id = resolve(args.get('exclude_id'), scope)
        if not doctor_id or not start:
            raise StepError('Clinician and start time are required for the Bend guard.')
        if not isinstance(start, datetime):
            try:
                start = datetime.fromisoformat(str(start))
            except ValueError as exc:
                raise StepError('The Bend guard needs a valid start time.') from exc
        day_start = start.replace(hour=0, minute=0, second=0, microsecond=0)
        query = Appointment.query.filter(
            Appointment.doctor_id == int(doctor_id),
            Appointment.appointment_date >= day_start,
            Appointment.appointment_date < day_start + timedelta(days=1),
            Appointment.status.notin_(('cancelled', 'completed', 'no_show')))
        if exclude_id:
            try:
                query = query.filter(Appointment.id != int(exclude_id))
            except (TypeError, ValueError):
                pass
        existing = [{'doctor': int(doctor_id),
                     'start': appt.appointment_date.hour * 60
                     + appt.appointment_date.minute,
                     'duration': int(appt.duration_minutes or 30)}
                    for appt in query.all()
                    if appt.appointment_date is not None]
        candidate = {'doctor': int(doctor_id),
                     'start': start.hour * 60 + start.minute,
                     'duration': duration}
        try:
            return assert_free(candidate, existing)
        except BendError as exc:
            raise StepError(str(exc)) from exc

    if name == 'bend_law':
        from hms.services.qf_bend import BendError, check_law
        law = resolve(args.get('law'), scope)
        rendered = []
        for item in args.get('args') or []:
            kind = resolve(item.get('type'), scope) or 'u32'
            value = resolve(item.get('value'), scope)
            rendered.append((kind, value))
        try:
            ok = check_law(law, rendered)
        except BendError as exc:
            raise StepError(str(exc)) from exc
        if not ok:
            raise StepError(str(resolve(args.get('message'), scope)
                                or f'Bend law {law} refused this write.'))
        return {'ok': True, 'law': law}

    if name == 'lab_selections':
        group_urgency = data.get('group_urgency') or 'routine'
        group_notes = (data.get('group_notes') or '').strip()
        selections = []
        raw = data.get('tests__selected') or []
        if not isinstance(raw, list):
            raw = [raw]
        for index in raw:
            index = str(index)
            test_type = (data.get(f'tests__value_{index}') or '').strip()
            if not test_type:
                continue
            selections.append({
                'test_type': test_type,
                'urgency': data.get(f'tests__urgency_{index}') or group_urgency,
                'notes': (data.get(f'tests__notes_{index}') or '').strip(),
            })
        if not selections:
            tests = data.get('test_type') or []
            if not isinstance(tests, list):
                tests = [tests]
            urgencies = data.get('item_urgency') or []
            if not isinstance(urgencies, list):
                urgencies = [urgencies]
            notes = data.get('item_notes') or []
            if not isinstance(notes, list):
                notes = [notes]
            for index, test_type in enumerate(tests):
                if not (test_type or '').strip():
                    continue
                selections.append({
                    'test_type': test_type.strip(),
                    'urgency': urgencies[index] if index < len(urgencies)
                    and urgencies[index] else group_urgency,
                    'notes': (notes[index] if index < len(notes) else '').strip(),
                })
        for item in selections:
            parts = [part for part in (item.get('notes'), group_notes) if part]
            item['notes'] = ' | '.join(parts)
        return selections

    if name == 'medication_list':
        names = data.get('medication_name') or []
        if not isinstance(names, list):
            names = [names]
        fields = {}
        for key in ('medication_dosage', 'medication_route', 'medication_frequency',
                    'medication_duration', 'medication_quantity',
                    'medication_instructions'):
            value = data.get(key) or []
            fields[key] = value if isinstance(value, list) else [value]
        medications = []
        for index, name in enumerate(names):
            if not (name or '').strip():
                continue
            try:
                quantity = int(fields['medication_quantity'][index] or 1) \
                    if index < len(fields['medication_quantity']) else 1
            except (TypeError, ValueError):
                quantity = 1
            medications.append({
                'name': name.strip(),
                'dosage': fields['medication_dosage'][index]
                if index < len(fields['medication_dosage']) else '',
                'route': fields['medication_route'][index]
                if index < len(fields['medication_route']) else '',
                'frequency': fields['medication_frequency'][index]
                if index < len(fields['medication_frequency']) else '',
                'duration': fields['medication_duration'][index]
                if index < len(fields['medication_duration']) else '',
                'instructions': fields['medication_instructions'][index]
                if index < len(fields['medication_instructions']) else '',
                'quantity': max(quantity, 1),
            })
        return medications

    if name == 'chat_thread':
        from hms.services.qf_models import get_model
        ChatRoom, Encounter = get_model('ChatRoom'), get_model('Encounter')
        room = (db.session.get(ChatRoom, int(data['room_id']))
                if data.get('room_id') else None)
        patient_id = data.get('patient_id')
        if room is None and patient_id:
            encounter = (Encounter.query.filter(
                Encounter.patient_id == int(patient_id),
                Encounter.status.in_(('active', 'triaged', 'in_consultation',
                                      'admitted')))
                .order_by(Encounter.created_at.desc()).first())
            if encounter is not None:
                room = ChatRoom.query.filter_by(encounter_id=encounter.id).first()
            if room is None:
                room = (ChatRoom.query.filter_by(patient_id=int(patient_id))
                        .order_by(ChatRoom.id.desc()).first())
        if room is None:
            return {'room_id': None, 'messages': [], 'members': [],
                    'patient_id': int(patient_id) if patient_id else None}
        messages = [{'id': message.id,
                     'author': (f'{message.author.first_name} {message.author.last_name}'
                                if message.author else 'System'),
                     'body': message.body,
                     'type': message.message_type or 'text',
                     'when': message.created_at.isoformat() if message.created_at else None,
                     'own': bool(actor_id) and message.user_id == actor_id}
                    for message in room.messages]
        members = []
        for member in getattr(room, 'members', []) or []:
            members.append({'id': getattr(member, 'id', None),
                            'name': getattr(member, 'name', ''),
                            'role': getattr(member, 'role', '')})
        return {'room_id': room.id, 'name': room.name,
                'patient_id': room.patient_id,
                'patient': (f'{room.patient.first_name} {room.patient.last_name}'
                            if room.patient else '-'),
                'encounter': (room.encounter.encounter_number
                              if room.encounter else '-'),
                'members': members, 'messages': messages,
                'can_post': bool(actor_id),
                'last_message_at': (room.last_message_at.isoformat()
                                    if room.last_message_at else None)}

    if name == 'appointment_conflict':
        from hms.services.qf_models import get_model
        Appointment = get_model('Appointment')
        start = resolve(args.get('start'), scope)
        duration = int(resolve(args.get('duration'), scope) or 30)
        exclude_id = resolve(args.get('exclude_id'), scope)
        end = start + timedelta(minutes=duration)
        day_start = start.replace(hour=0, minute=0, second=0, microsecond=0)
        query = Appointment.query.filter(
            Appointment.doctor_id == int(resolve(args.get('doctor_id'), scope)),
            Appointment.appointment_date >= day_start,
            Appointment.appointment_date < day_start + timedelta(days=1),
            Appointment.status.in_(['scheduled', 'confirmed', 'in_progress', 'blocked']))
        if exclude_id:
            query = query.filter(Appointment.id != int(exclude_id))
        for existing in query.all():
            existing_end = existing.appointment_date + timedelta(
                minutes=existing.duration_minutes or 30)
            if existing.appointment_date < end and existing_end > start:
                raise StepError('That doctor already has an appointment in this slot.')
        return {'ok': True}

    if name == 'appointment_times':
        from hms.services.qf_models import get_model
        Appointment, User, Clinic = (get_model('Appointment'), get_model('User'),
                                     get_model('Clinic'))
        doctor_id = data.get('doctor_id')
        date_str = data.get('date') or data.get('appointment_date')
        if not doctor_id or not date_str:
            return []
        try:
            day = date.fromisoformat(date_str)
            doctor = db.session.get(User, int(doctor_id))
            clinic = (db.session.get(Clinic, int(data['clinic_id']))
                      if data.get('clinic_id') else
                      (db.session.get(Clinic, doctor.department_id)
                       if doctor and doctor.department_id else None))
            if clinic:
                slot_minutes = _slot_minutes_for(clinic)
                sessions = _sessions_for_date(clinic, day)
            else:
                slot_minutes = 30
                sessions = ([(datetime.min.time().replace(hour=9),
                              datetime.min.time().replace(hour=17))]
                            if day.weekday() < 5 else [])
            day_start = datetime.combine(day, datetime.min.time())
            booked = Appointment.query.filter(
                Appointment.doctor_id == int(doctor_id),
                Appointment.appointment_date >= day_start,
                Appointment.appointment_date < day_start + timedelta(days=1),
                Appointment.status.in_(['scheduled', 'confirmed', 'in_progress', 'blocked'])
            ).all()
            slots = []
            for session_start, session_end in sessions:
                current = datetime.combine(day, session_start)
                end_time = datetime.combine(day, session_end)
                while current < end_time:
                    available = True
                    for appointment in booked:
                        appt_end = appointment.appointment_date + timedelta(
                            minutes=appointment.duration_minutes or slot_minutes)
                        if appointment.appointment_date <= current < appt_end:
                            available = False
                            break
                    if available:
                        slots.append(current.strftime('%H:%M'))
                    current += timedelta(minutes=slot_minutes)
            return slots
        except Exception:
            return []

    if name == 'schedule_validate':
        try:
            _parse_schedule(resolve(args.get('text'), scope))
            return {'ok': True, 'message': 'Schedule is valid.'}
        except ValueError as exc:
            return {'ok': False, 'message': str(exc)}

    if name == 'schedule_preview':
        from hms.services.qf_models import get_model
        Clinic = get_model('Clinic')
        clinic = db.session.get(Clinic, int(resolve(args.get('clinic_id'), scope)))
        days = int(resolve(args.get('days'), scope) or 7)
        preview = []
        for offset in range(days):
            day = date.today() + timedelta(days=offset)
            preview.append({'date': day.isoformat(),
                            'sessions': [f'{start.strftime("%H:%M")}-{end.strftime("%H:%M")}'
                                         for start, end in _sessions_for_date(clinic, day)]})
        return preview

    if name == 'sessions_for_date':
        from hms.services.qf_models import get_model
        Clinic = get_model('Clinic')
        clinic = db.session.get(Clinic, int(resolve(args.get('clinic_id'), scope)))
        day = resolve(args.get('date'), scope)
        if isinstance(day, str):
            day = date.fromisoformat(day)
        return _sessions_for_date(clinic, day)

    if name == 'slot_minutes':
        from hms.services.qf_models import get_model
        Clinic = get_model('Clinic')
        clinic = db.session.get(Clinic, int(resolve(args.get('clinic_id'), scope)))
        return _slot_minutes_for(clinic)

    if name == 'default_schedule':
        from hms.services.qf_models import get_model
        Clinic = get_model('Clinic')
        clinic = db.session.get(Clinic, int(resolve(args.get('clinic_id'), scope)))
        return _default_schedule_yaml(clinic)

    if name == 'create_patient':
        from hms.utils import generate_patient_number
        from hms.services.qf_models import get_model
        Patient = get_model('Patient')
        with _PATIENT_LOCK:
            number = generate_patient_number()
            patient = Patient(
                patient_number=number,
                medical_record_number=f'MR{number[3:]}',
                first_name=(data.get('first_name') or '').strip(),
                last_name=(data.get('last_name') or '').strip(),
                date_of_birth=resolve(args.get('date_of_birth'), scope),
                gender=data.get('gender'),
                phone=data.get('phone'),
                email=data.get('email'),
                is_active=True,
                created_by=actor_id)
            db.session.add(patient)
            db.session.flush()
            # Commit while holding the numbering lock so a concurrent
            # registration cannot select the same MRN before this row is
            # visible to its session.
            db.session.commit()
        _apply_patient_details(patient, data)
        db.session.flush()
        return patient

    if name == 'patient_details':
        from hms.services.qf_models import get_model
        Patient = get_model('Patient')
        patient = db.session.get(Patient, int(resolve(args.get('patient_id'), scope)))
        if patient is not None:
            _apply_patient_details(patient, data)
            db.session.flush()
        return patient

    if name == 'related_records':
        from hms.services.qf_dynamic import get_all_related_records_for_patient
        groups = []
        hidden = {'id', 'patient_id', 'is_deleted', 'created_at', 'updated_at',
                  'created_by', 'updated_by'}
        for name, payload in get_all_related_records_for_patient(
                int(resolve(args.get('patient_id'), scope))).items():
            records = payload['records']
            columns = [column for column in records[0].keys()
                       if column not in hidden] if records else []
            groups.append({
                'name': name,
                'display_name': payload.get('display_name') or name.replace('_', ' ').title(),
                'count': payload.get('count', len(records)),
                'columns': columns,
                'rows': records,
            })
        return groups

    if name == 'merge_preview':
        from hms.services.qf_models import get_model
        Patient = get_model('Patient')
        target = db.session.get(Patient, int(resolve(args.get('patient_id'), scope) or 0))
        duplicate = db.session.get(Patient, int(resolve(args.get('duplicate_id'), scope) or 0))
        if target is None or duplicate is None or target.id == duplicate.id:
            return {}
        tables = [('Encounter', 'Visits'), ('Appointment', 'Appointments'),
                  ('MedicalRecord', 'Medical records'),
                  ('LaboratoryTest', 'Laboratory orders'),
                  ('RadiologyOrder', 'Imaging orders'),
                  ('BloodRequest', 'Blood requests'),
                  ('PharmacyDispense', 'Dispense lines'),
                  ('Billing', 'Invoices'), ('Payment', 'Payments'),
                  ('Claim', 'Claims'), ('PriorAuthorization', 'Prior authorizations'),
                  ('Referral', 'Referrals'), ('ServiceQueue', 'Queue entries'),
                  ('ResultView', 'Result views'),
                  ('ClinicalCertificate', 'Certificates'),
                  ('PatientProfileEntry', 'Clinical profile entries'),
                  ('ChatRoom', 'Chat rooms'),
                  ('WorkflowInstance', 'Workflow instances')]
        rows = []
        for model_name, label in tables:
            model = get_model(model_name)
            if model is None:
                continue
            rows.append({'domain': label,
                         'surviving': model.query.filter_by(patient_id=target.id).count(),
                         'duplicate': model.query.filter_by(patient_id=duplicate.id).count()})
        Bed = get_model('Bed')
        rows.append({'domain': 'Beds occupied',
                     'surviving': Bed.query.filter_by(patient_id=target.id).count(),
                     'duplicate': Bed.query.filter_by(patient_id=duplicate.id).count()})
        return {'surviving_patient': f'{target.first_name} {target.last_name}',
                'surviving_number': target.patient_number,
                'duplicate_patient': f'{duplicate.first_name} {duplicate.last_name}',
                'duplicate_number': duplicate.patient_number,
                'action': 'The duplicate is deactivated; it is not deleted.',
                'records': rows}

    if name == 'merge_counts':
        from hms.services.qf_models import get_model
        counts = {}
        tables = [('Encounter', 'Visits'), ('Appointment', 'Appointments'),
                  ('MedicalRecord', 'Medical records'),
                  ('LaboratoryTest', 'Laboratory orders'),
                  ('RadiologyOrder', 'Imaging orders'),
                  ('BloodRequest', 'Blood requests'),
                  ('PharmacyDispense', 'Dispense lines'),
                  ('Billing', 'Invoices'), ('Payment', 'Payments'),
                  ('Claim', 'Claims'), ('PriorAuthorization', 'Prior authorizations'),
                  ('Referral', 'Referrals'), ('ServiceQueue', 'Queue entries'),
                  ('ResultView', 'Result views'),
                  ('ClinicalCertificate', 'Certificates'),
                  ('PatientProfileEntry', 'Clinical profile entries'),
                  ('ChatRoom', 'Chat rooms'),
                  ('WorkflowInstance', 'Workflow instances')]
        patient_id = int(resolve(args.get('patient_id'), scope))
        for model_name, label in tables:
            model = get_model(model_name)
            if model is not None:
                counts[model.__tablename__] = {
                    'label': label,
                    'count': model.query.filter_by(patient_id=patient_id).count()}
        Bed = get_model('Bed')
        counts['beds'] = {'label': 'Beds occupied',
                          'count': Bed.query.filter_by(patient_id=patient_id).count()}
        return counts

    if name == 'workflow_start':
        from hms.services.qf_workflow import (published_definition,
                                                           start_workflow)
        key = resolve(args.get('key'), scope)
        definition = published_definition(key) if key else None
        if definition is None:
            raise StepError('Workflow is not published.')
        patient_id = resolve(args.get('patient_id'), scope)
        instance = start_workflow(key, actor,
                                  patient_id=int(patient_id) if patient_id else None,
                                  context={})
        instance.__dict__['definition_name'] = definition.name
        return instance

    if name == 'workflow_cancel':
        from hms.services.qf_workflow import cancel_instance
        instance_id = int(resolve(args.get('instance_id'), scope) or 0)
        cancel_instance(instance_id, actor)
        return {'instance_id': instance_id}

    if name == 'workflow_submit':
        from hms.services.qf_workflow import submit_task
        return submit_task(int(resolve(args.get('task_id'), scope) or 0),
                           actor, resolve(args.get('payload'), scope) or {})

    if name == 'dynamic_create':
        from hms.services.qf_dynamic import create_table_record
        return create_table_record(resolve(args.get('table'), scope),
                                   resolve(args.get('payload'), scope) or {})

    if name == 'dynamic_update':
        from hms.services.qf_dynamic import update_table_record
        update_table_record(resolve(args.get('table'), scope),
                            int(resolve(args.get('record_id'), scope) or 0),
                            resolve(args.get('payload'), scope) or {})
        return {'updated': True}

    if name == 'dynamic_delete':
        from hms.services.qf_dynamic import soft_delete_record
        return {'deleted': soft_delete_record(
            resolve(args.get('table'), scope),
            int(resolve(args.get('record_id'), scope) or 0), actor_id)}

    if name == 'dynamic_query':
        from hms.services.qf_dynamic import get_table_data
        records, total = get_table_data(
            resolve(args.get('table'), scope),
            resolve(args.get('filters'), scope) or {},
            int(resolve(args.get('page'), scope) or 1),
            int(resolve(args.get('per_page'), scope) or 100))
        return {'records': records, 'total': total}

    # -- Enterprise authentication primitives (issue #6) -------------------
    if name == 'auth_provider_save':
        from hms.services import qf_auth
        provider_id = resolve(args.get('provider_id'), scope) or data.get('provider_id')
        provider = None
        if provider_id not in (None, ''):
            provider = qf_auth.find_provider(provider_id)
            if provider is None:
                raise StepError('Authentication provider not found.')
        payload = {key: value for key, value in dict(data).items()
                   if not str(key).startswith('_')}
        try:
            provider = qf_auth.save_provider(context.get('actor'), payload,
                                              provider=provider)
        except qf_auth.AuthError as exc:
            raise StepError(exc.message) from exc
        return {'provider_id': provider.id,
                'message': f'Authentication provider "{provider.name}" saved.'}

    if name == 'auth_provider_test':
        from hms.services import qf_auth
        provider = qf_auth.find_provider(
            resolve(args.get('provider_id'), scope) or data.get('provider_id'))
        if provider is None:
            raise StepError('Authentication provider not found.')
        actor = context.get('actor')
        if not qf_auth.is_admin_actor(actor):
            raise StepError('Administrator permission is required.')
        try:
            result = qf_auth.test_provider(provider, actor)
        except qf_auth.AuthError as exc:
            raise StepError(exc.message) from exc
        return {'ok': result.get('ok'),
                'message': result.get('message') or 'Provider tested.'}

    if name == 'auth_provider_delete':
        from hms.services import qf_auth
        from hms.models import UserAuthIdentity
        from hms.utils import log_audit_event
        provider = qf_auth.find_provider(
            resolve(args.get('provider_id'), scope) or data.get('provider_id'))
        if provider is None:
            raise StepError('Authentication provider not found.')
        if not qf_auth.is_admin_actor(context.get('actor')):
            raise StepError('Administrator permission is required.')
        if UserAuthIdentity.query.filter_by(provider_id=provider.id).first():
            provider.enabled = False
            db.session.flush()
            log_audit_event('auth_providers', provider.id, 'UPDATE',
                            new_values={'enabled': False},
                            user_id=getattr(context.get('actor'), 'id', None))
            return {'message': 'Provider has linked identities; it was disabled instead of deleted.'}
        log_audit_event('auth_providers', provider.id, 'DELETE',
                        new_values={'slug': provider.slug},
                        user_id=getattr(context.get('actor'), 'id', None))
        db.session.delete(provider)
        db.session.flush()
        return {'message': 'Authentication provider deleted.'}

    if name == 'auth_service_account_save':
        from hms.services import qf_auth
        from hms.models import Role, ServiceAccount
        from hms.utils import log_audit_event
        import re as _re
        actor = context.get('actor')
        if not qf_auth.is_admin_actor(actor):
            raise StepError('Administrator permission is required.')
        account_id = (resolve(args.get('service_account_id'), scope)
                      or data.get('service_account_id'))
        account = None
        if account_id not in (None, ''):
            try:
                account = db.session.get(ServiceAccount, int(account_id))
            except (TypeError, ValueError, OverflowError):
                account = None
            if account is None:
                raise StepError('Service account not found.')
        name = (resolve(args.get('name'), scope) or data.get('name') or '').strip()
        slug = (resolve(args.get('slug'), scope) or data.get('slug')
                or data.get('key') or '').strip().lower()
        if not name or not slug:
            raise StepError('Name and slug are required.')
        if not _re.fullmatch(r'[a-z][a-z0-9_-]{1,60}', slug):
            raise StepError('Slug must start with a letter and use lower-case letters, digits, dashes or underscores.')
        conflict = ServiceAccount.query.filter_by(slug=slug).first()
        if conflict is not None and (account is None or conflict.id != account.id):
            raise StepError('A service account with this slug already exists.')
        role_id = (resolve(args.get('role_id'), scope)
                   or data.get('role_id'))
        try:
            role = db.session.get(Role, int(role_id))
        except (TypeError, ValueError, OverflowError):
            role = None
        if role is None:
            raise StepError('A valid role is required.')
        active = resolve(args.get('active'), scope)
        if active is None:
            active = data.get('active', data.get('is_active', 'y'))
        active_value = str(active).lower() in ('y', 'yes', 'true', '1', 'on')
        if account is None:
            account = ServiceAccount(created_by=getattr(actor, 'id', None))
            db.session.add(account)
        account.name = name
        account.slug = slug
        account.role_id = role.id
        account.description = resolve(args.get('description'), scope) if args.get('description') is not None else data.get('description')
        account.active = active_value
        db.session.flush()
        log_audit_event('service_accounts', account.id,
                        'CREATE' if account_id in (None, '') else 'UPDATE',
                        new_values={'name': account.name, 'slug': account.slug,
                                    'role_id': account.role_id,
                                    'active': account.active},
                        user_id=getattr(actor, 'id', None))
        return {'service_account_id': account.id,
                'message': f'Service account "{account.name}" saved.'}

    if name == 'auth_token_mint':
        from hms.services import qf_auth
        try:
            result = qf_auth.mint_token(context.get('actor'), dict(data))
        except qf_auth.AuthError as exc:
            raise StepError(exc.message) from exc
        raw = result.get('token')
        if raw:
            result = dict(result)
            result['message'] = (
                f'Token created: {raw} — copy it now; it will not be shown '
                'again.')
        return result

    if name == 'auth_token_revoke':
        from hms.services import qf_auth
        token_id = resolve(args.get('token_id'), scope) or data.get('token_id')
        try:
            token_id = int(token_id)
        except (TypeError, ValueError, OverflowError):
            raise StepError('Token is required.')
        try:
            result = qf_auth.revoke_token(context.get('actor'), token_id)
        except qf_auth.AuthError as exc:
            raise StepError(exc.message) from exc
        return {'message': result.get('message', 'Token revoked.'),
                'token_id': token_id}

    if name == 'auth_two_factor_reset':
        from hms.services import qf_auth
        from hms.models import RecoveryCode, User, UserTwoFactor
        from hms.utils import log_audit_event
        actor = context.get('actor')
        if not qf_auth.is_admin_actor(actor):
            raise StepError('Administrator permission is required.')
        user_id = (resolve(args.get('user_id'), scope) or data.get('user_id'))
        try:
            target = db.session.get(User, int(user_id))
        except (TypeError, ValueError, OverflowError):
            target = None
        if target is None:
            raise StepError('User not found.')
        UserTwoFactor.query.filter_by(user_id=target.id).delete(
            synchronize_session=False)
        RecoveryCode.query.filter_by(user_id=target.id).delete(
            synchronize_session=False)
        db.session.flush()
        log_audit_event('user_two_factor', target.id, 'TWO_FACTOR_RESET',
                        new_values={'user_id': target.id},
                        user_id=getattr(actor, 'id', None))
        return {'message': f'Two-factor authentication reset for {target.username}.'}

    raise StepError(f'unknown QF primitive {name!r}')


# ---------------------------------------------------------------------------
# Step execution
# ---------------------------------------------------------------------------

def _record_payload(record, fields, scope):
    for key, source in (fields or {}).items():
        value = resolve(source, scope)
        setattr(record, key, value)


def _run_step(step, scope):
    if not isinstance(step, dict):
        raise StepError('a step must be a mapping')
    data = scope.get('data', {})
    context = scope.get('context', {})
    actor_id = getattr(context.get('actor'), 'id', None)

    kind = step.get('type') or step.get('op')
    for candidate in ('find', 'first', 'count', 'sum', 'create', 'update',
                      'upsert', 'delete', 'soft_delete', 'service', 'query',
                      'primitive', 'if', 'foreach', 'map', 'sort', 'filter', 'group', 'with_lock', 'set', 'assert', 'return',
                      'session', 'each'):
        if candidate in step:
            kind = candidate
            config = step[candidate]
            break
    else:
        if kind is None:
            raise StepError(f'unknown step {step!r}')
        config = step

    if isinstance(config, str):
        config = {'name': config}
    config = config or {}
    as_name = step.get('as') or config.get('as')

    if kind == 'set':
        for key, source in config.items():
            scope.setdefault('vars', {})[key] = resolve(source, scope)
        if as_name:
            scope.setdefault('vars', {})[as_name] = scope['vars']
        return scope.get('vars')

    if kind == 'assert':
        if not _eval(config.get('expr'), scope):
            message = config.get('message')
            if isinstance(message, dict):
                message = resolve(message, scope)
            raise StepError(message or 'Assertion failed.')
        return True

    if kind == 'if':
        branch = config.get('then') if _eval(config.get('expr'), scope) else config.get('else')
        return run_steps({'steps': branch or []}, context, data, scope)

    if kind == 'foreach':
        items = _value(config.get('items'), scope) or []
        name = config.get('as') or 'item'
        results = []
        for index, item in enumerate(items):
            scope.setdefault('vars', {})[name] = item
            scope['vars'][f'{name}_index'] = index
            results.append(run_steps({'steps': config.get('steps') or []},
                                      context, data, scope))
        if as_name:
            scope.setdefault('steps', {})[as_name] = results
        return results

    if kind == 'find':
        model, query = _build_query(config.get('model'), config, scope)
        if config.get('first', True):
            record = query.first()
            result = _record_result(record, config, scope) if record else None
        else:
            records = query.all()
            result = [_record_result(record, config, scope)
                      for record in records]
        if as_name:
            scope.setdefault('steps', {})[as_name] = result
        return result

    if kind == 'count':
        model, query = _build_query(config.get('model'), config, scope)
        result = query.count()
        if as_name:
            scope.setdefault('steps', {})[as_name] = result
        return result

    if kind == 'sum':
        from sqlalchemy import func
        model, query = _build_query(config.get('model'), config, scope)
        if config.get('expr'):
            total = 0.0
            for record in query.all():
                item_scope = dict(scope)
                item_scope['record'] = record
                total += float(_eval(config['expr'], item_scope) or 0)
            result = total
        else:
            column = _column(model, config.get('field'))
            result = float(query.with_entities(
                func.coalesce(func.sum(column), 0)).scalar() or 0)
        if as_name:
            scope.setdefault('steps', {})[as_name] = result
        return result

    if kind == 'create':
        model = _model(config['model'])
        record = model()
        _record_payload(record, config.get('fields'), scope)
        for key, source in (config.get('set') or {}).items():
            setattr(record, key, resolve(source, scope))
        db.session.add(record)
        db.session.flush()
        result = _record_result(record, config, scope) if config.get('select') else record
        if as_name:
            scope.setdefault('steps', {})[as_name] = result
        return result

    if kind in ('update', 'upsert', 'soft_delete', 'delete'):
        model = _model(config['model'])
        lookup = config.get('lookup') or {}
        record = None
        if lookup:
            record_id = _value(lookup.get('id') or lookup.get('param'), scope)
            if record_id in (None, '') and lookup.get('param'):
                record_id = data.get(lookup['param'])
            if record_id not in (None, ''):
                record = db.session.get(model, int(record_id))
        if record is None and config.get('where'):
            _, query = _build_query(config['model'], config, scope)
            record = query.first()
        if record is None and kind == 'upsert':
            match = {key: _value(source, scope)
                     for key, source in (config.get('match') or {}).items()}
            if match:
                record = model.query.filter_by(**match).first()
        if record is None and kind == 'upsert':
            record = model()
            _record_payload(record, config.get('match'), scope)
            db.session.add(record)
        if record is None and config.get('many') and kind in ('delete', 'soft_delete'):
            _, bulk_query = _build_query(config['model'], config, scope)
            records = bulk_query.all()
            for item in records:
                if kind == 'soft_delete':
                    setattr(item, config.get('active_field', 'is_active'), False)
                else:
                    db.session.delete(item)
            db.session.flush()
            result = {'deleted': len(records)}
            if as_name:
                scope.setdefault('steps', {})[as_name] = result
            return result
        if record is None:
            if config.get('optional'):
                return None
            raise StepError(config.get('not_found') or 'Record not found.')
        if kind in ('delete', 'soft_delete'):
            if kind == 'soft_delete':
                setattr(record, config.get('active_field', 'is_active'), False)
            else:
                db.session.delete(record)
            db.session.flush()
            result = {'id': record.id, 'deleted': True}
        else:
            _record_payload(record, config.get('fields') or config.get('set'), scope)
            db.session.flush()
            result = _record_result(record, config, scope) if config.get('select') else record
        if as_name:
            scope.setdefault('steps', {})[as_name] = result
        return result

    if kind == 'service':
        from hms.services import qf_services
        name = config.get('name')
        entry = qf_services.resolve(name)
        if entry is None:
            raise StepError(f'unknown service {name!r}')
        if entry.get('provider') != 'qf':
            raise StepError(
                f'service {name!r} is still a connector; migrate it to qf first')
        params = resolve(config.get('params') or {}, scope)
        if entry.get('kind', 'query') == 'command':
            result = qf_services.run_command(name, context, params)
        else:
            result = qf_services.run_query(name, context, params)
        if as_name:
            scope.setdefault('steps', {})[as_name] = result
        return result

    if kind == 'query':
        from hms.services.qf_language import run_query_spec
        spec = config.get('spec') or {k: v for k, v in config.items()
                                      if k not in ('as',)}
        params = resolve(config.get('params') or {}, scope)
        result = run_query_spec(spec, context, params)
        if as_name:
            scope.setdefault('steps', {})[as_name] = result
        return result

    if kind == 'primitive':
        name = config.get('name')
        args = {key: value for key, value in config.items()
                if key not in ('name', 'as')}
        result = _primitive(name, args, scope)
        if as_name:
            scope.setdefault('steps', {})[as_name] = result
        return result

    if kind == 'session':
        from flask import has_request_context, session as flask_session
        state = config or {}
        if has_request_context():
            for key, source in (state.get('set') or {}).items():
                flask_session[key] = _value(source, scope)
            for key in state.get('clear') or []:
                flask_session.pop(key, None)
        return {'session': True}

    if kind == 'map':
        items = _value(config.get('items'), scope) or []
        name = config.get('as') or 'item'
        mapped = []
        for index, item in enumerate(items):
            scope.setdefault('vars', {})[name] = item
            scope['vars'][f'{name}_index'] = index
            if config.get('steps'):
                child = run_steps({'steps': config['steps']}, context, data, scope)
                mapped.append(child.get('value', child) if isinstance(child, dict)
                              else child)
            else:
                mapped.append({key: _value(source, scope)
                               for key, source in (config.get('fields') or {}).items()})
        scope.setdefault('steps', {})[config.get('into') or 'mapped'] = mapped
        return mapped

    if kind == 'sort':
        items = list(_value(config.get('items'), scope) or [])
        field = config.get('by') or config.get('field')
        reverse = str(config.get('dir', 'asc')).lower() == 'desc'
        items.sort(key=lambda item: (_dotted(item, field) is None,
                                     str(_dotted(item, field) or '')),
                   reverse=reverse)
        if as_name:
            scope.setdefault('steps', {})[as_name] = items
        return items

    if kind == 'filter':
        items = _value(config.get('items'), scope) or []
        name = config.get('as') or 'item'
        kept = []
        for item in items:
            scope.setdefault('vars', {})[name] = item
            if _eval(config.get('expr'), scope):
                kept.append(item)
        out_name = config.get('into') or as_name
        if out_name:
            scope.setdefault('steps', {})[out_name] = kept
        return kept

    if kind == 'group':
        items = _value(config.get('items'), scope) or []
        by = config.get('by') or 'id'
        sum_field = config.get('sum')
        groups = {}
        for item in items:
            key = _dotted(item, by)
            bucket = groups.setdefault(key, {'group': key, 'count': 0,
                                             'sum': 0.0})
            bucket['count'] += 1
            if sum_field:
                bucket['sum'] += float(_dotted(item, sum_field) or 0)
        mapped = []
        for bucket in groups.values():
            row = {}
            for out_key, source in (config.get('rows') or {}).items():
                row[out_key] = bucket.get(source) if isinstance(source, str) else source
            mapped.append(row)
        if as_name:
            scope.setdefault('steps', {})[as_name] = mapped
        return mapped

    if kind == 'with_lock':
        import fcntl
        from pathlib import Path as _Path
        key = str(_value(config.get('key'), scope) or 'default')
        lock_dir = _Path(os.environ.get(
            'QF_LOCK_DIR', _Path(__file__).resolve().parents[2] / 'instance' / 'bend-locks'))
        lock_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(key.encode('utf-8')).hexdigest()[:32]
        lock_path = lock_dir / f'{digest}.lock'
        with lock_path.open('a+') as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                result = run_steps({'steps': config.get('steps') or []},
                                   context, data, scope)
                if config.get('commit', True):
                    db.session.commit()
                return result
            except Exception:
                db.session.rollback()
                raise
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    if kind == 'return':
        return {'__return__': {key: _value(source, scope)
                               for key, source in config.items()}}

    return None


def run_steps(spec: dict, context: dict, data: dict, scope: dict | None = None):
    scope = scope or {}
    scope.setdefault('context', context)
    scope.setdefault('data', data or {})
    scope.setdefault('params', data or {})
    scope.setdefault('steps', {})
    scope.setdefault('vars', {})
    results = []
    for step in spec.get('steps') or []:
        result = _run_step(step, scope)
        if isinstance(result, dict) and '__return__' in result:
            return result['__return__']
        results.append(result)
    if spec.get('returns'):
        name = spec['returns']
        value = resolve(name if str(name).startswith(('@', '$')) else '@' + name,
                        scope)
        if value is None and not str(name).startswith(('@', '$')):
            value = scope.get('vars', {}).get(name)
        return value
    if spec.get('return'):
        return {key: _value(source, scope)
                for key, source in spec['return'].items()}
    if len(results) == 1:
        result = results[0]
        if hasattr(result, '__tablename__'):
            return {'id': getattr(result, 'id', None)}
        return result if isinstance(result, dict) else {'result': result}
    return {'results': results}
