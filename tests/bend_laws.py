"""Exhaustive Bend domain-law harness.

Proves the pure law suite, the explicit command->law registry, unsafe payload
refusal in every domain, concurrent double-bed allocation, and fail-closed
behaviour when Bend is missing.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault('DATABASE_URL', f'sqlite:///{ROOT / "instance" / "test-suite.db"}')
os.environ['QF_AUTO_MIGRATE'] = '0'
sys.path.insert(0, str(ROOT))

from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.models import Bed, Patient, User  # noqa: E402
from hms.services import qf_bend, qf_services  # noqa: E402

BEND_DIR = ROOT / 'qf' / 'bend'
binary = qf_bend.bend_bin()
assert binary, 'Bend is required: install it with the bend-lang.com installer'
assert qf_bend.available(), qf_bend.status()

# ---------------------------------------------------------------------------
# 1. Pure proof.
# ---------------------------------------------------------------------------
proof = subprocess.run([binary, 'PROOF.bend'], cwd=BEND_DIR,
                       capture_output=True, text=True, timeout=120,
                       env={**os.environ, 'BEND_NO_TELEMETRY': '1'})
assert proof.returncode == 0, (proof.stdout, proof.stderr)
assert 'PROOF OK' in proof.stdout, proof.stdout
print('OK Bend domain proof: PROOF.bend')

# ---------------------------------------------------------------------------
# 2. Every command has an explicit law; no generic fallback.
# ---------------------------------------------------------------------------
services = qf_services.load_services()
commands = sorted(name for name, entry in services.items()
                  if entry.get('provider', 'qf') == 'qf'
                  and entry.get('kind') in ('command', 'both'))
assert commands, 'no command services found'
assert len(commands) == 106, len(commands)
assert set(commands) == set(qf_bend.COMMAND_LAWS), (
    set(commands) ^ set(qf_bend.COMMAND_LAWS))
assert len(set(qf_bend.COMMAND_LAWS.values())) >= 40, set(
    qf_bend.COMMAND_LAWS.values())
assert 'generic' not in qf_bend.COMMAND_LAWS.values()
for name in commands:
    law = qf_bend.law_for(name)
    assert law and law != 'generic', (name, law)
try:
    qf_bend.law_for('not.a.command')
except qf_bend.BendError:
    pass
else:
    raise AssertionError('an unmapped command must be refused')
print(f'OK {len(commands)} commands map to explicit domain laws, no generic')

# ---------------------------------------------------------------------------
# 3. Safe payloads across every command (mapping + extraction do not crash).
# ---------------------------------------------------------------------------
safe_payloads = {
    'appointment.create': {'patient_id': 1, 'doctor_id': 1,
                           'appointment_date': '2031-01-15',
                           'appointment_time': '09:00',
                           'duration_minutes': 30},
    'appointment.update': {'appointment_id': 1, 'doctor_id': 1,
                           'appointment_date': '2031-01-16',
                           'appointment_time': '10:00',
                           'duration_minutes': 30},
    'bed.assign': {'bed_id': 1, 'patient_id': 1, 'status': 'available'},
    'billing.create': {'patient_id': 1, 'amount': 100, 'quantity': 2,
                       'total': 200},
    'billing.deposit.receive': {'patient_id': 1, 'amount': 50},
    'billing.deposit.refund': {'patient_id': 1, 'amount': 20, 'balance': 100},
    'billing.invoice.create': {'patient_id': 1, 'service_name': ['A'],
                               'service_amount': [100],
                               'service_quantity': [2],
                               'service_total': [200],
                               'total_amount': 200, 'paid_amount': 0},
    'billing.invoice.payment': {'bill_id': 1, 'payment_amount': 50,
                                'total_amount': 180, 'paid_amount': 100},
    'blood.request': {'patient_id': 1, 'units': 2, 'blood_type': 'O+'},
    'chat.message.send': {'room_id': 1, 'body': 'hello'},
    'clinic.save': {'name': 'Main', 'slot_minutes': 30},
    'core.table.save': {'name': 'vitals', 'fields': [{'name': 'x'}]},
    'emergency.encounter.create': {'patient_id': 1,
                                   'encounter_type': 'outpatient'},
    'forms.field.save': {'label': 'Name', 'field_type': 1},
    'forms.submit': {'form_id': 1, 'values': {'a': 'b'}, 'required': 1},
    'lab.create': {'patient_id': 1, 'test_type': 'CBC'},
    'leave.create': {'doctor_id': 1, 'start': '09:00', 'duration': 60},
    'medical_record.create': {'patient_id': 1, 'encounter_id': 1,
                              'diagnosis': ['x'], 'medications': ['y']},
    'medication.bulk': {'patient_id': 1, 'medication_name': ['Paracetamol'],
                        'medication_quantity': [10],
                        'medication_duration': [5]},
    'nursing.order.create': {'patient_id': 1, 'priority': 'urgent',
                             'status': 'ordered'},
    'patient.merge': {'target': 1, 'duplicate': 2},
    'patient.merge.preview': {'target': 1, 'duplicate': 2},
    'patient.profile.save': {'patient_id': 1, 'category': 'note',
                             'value': 'x'},
    'patient.register': {'first_name': 'A', 'last_name': 'B',
                         'date_of_birth': '1990-01-01', 'gender': 'F'},
    'patient.set_context': {'patient_id': 1},
    'patient.update': {'patient_id': 1, 'first_name': 'A',
                       'last_name': 'B', 'date_of_birth': '1990-01-01'},
    'pharmacy.dispense': {'quantity': 2, 'remaining': 5, 'available': 10},
    'pharmacy.mark_unavailable': {'dispense_id': 1, 'quantity_ordered': 5},
    'pharmacy.stock.adjust': {'stock_id': 1, 'delta': 5,
                              'resulting_stock': 50, 'kind': 'adjust'},
    'pharmacy.stock.receive': {'medication_id': 1, 'quantity': 10,
                               'expiry_date': '2027-01-01',
                               'reorder_level': 10},
    'queue.add': {'patient_id': 1, 'priority': 'routine', 'status': 'waiting'},
    'radiology.order': {'patient_id': 1, 'exam_type': 'X-ray',
                        'urgency': 'routine'},
    'rcm.auth.request': {'patient_id': 1, 'amount': 100, 'status': 'pending'},
    'rcm.claim.charge': {'claim_id': 1, 'quantity': 2, 'unit_price': 50,
                         'total': 100},
    'rcm.claim.create': {'patient_id': 1, 'total_amount': 100,
                         'approved_amount': 50},
    'rcm.claim.response': {'claim_id': 1, 'approved_amount': 50,
                           'total_amount': 100, 'status': 'paid'},
    'rcm.claim.submit': {'claim_id': 1},
    'referral.create': {'patient_id': 1, 'direction': 'outbound',
                        'reason': 'specialist'},
    'result.record': {'patient_id': 1, 'result_id': 2},
    'room.save': {'ward_id': 1, 'capacity': 2},
    'staff.user.create': {'username': 'nurse', 'role_id': 1},
    'staff.user.update': {'user_id': 1, 'username': 'nurse', 'role_id': 1},
    'system.role.permissions': {'role_id': 1, 'name': 'Doctor',
                                'permissions': ['view_patients']},
    'vitals.record': {'patient_id': 1, 'systolic': 120, 'diastolic': 80,
                      'pulse': 70},
    'ward.save': {'name': 'Ward A', 'capacity': 10, 'occupied': 2},
    'workflow.cancel': {'instance_id': 1},
    'workflow.start': {'key': 'admission', 'patient_id': 1},
    'workflow.task.complete': {'task_id': 1, 'status': 'completed'},
    'workflow.widget.save': {'name': 'Widget', 'kind': 'html'},
    # Accounting kernel.
    'accounting.account.create': {'code': '1000', 'name': 'Cash',
                                  'account_type': 'asset',
                                  'normal_balance': 'debit'},
    'accounting.account.update': {'account_id': 1, 'code': '1000',
                                  'name': 'Cash', 'account_type': 'asset',
                                  'normal_balance': 'debit'},
    'accounting.period.create': {'name': 'FY2026',
                                 'start_date': '2026-01-01',
                                 'end_date': '2026-12-31',
                                 'status': 'open'},
    'accounting.period.close': {'period_id': 1},
    'accounting.period.lock': {'period_id': 1},
    'accounting.currency.create': {'code': 'USD', 'name': 'US Dollar'},
    'accounting.exchange_rate.set': {'currency_code': 'EUR',
                                     'rate_date': '2026-01-01',
                                     'rate': 1.1},
    'accounting.tax_code.create': {'code': 'VAT15', 'name': 'VAT 15%',
                                   'rate_percent': 15, 'kind': 'exclusive',
                                   'rounding': 'half_up'},
    'accounting.tax_rule.create': {'name': 'Standard VAT',
                                   'tax_code_id': 1,
                                   'applies_to': 'sales'},
    'accounting.cost_centre.create': {'code': 'CC1', 'name': 'Main'},
    'accounting.dimension.create': {'key': 'branch', 'name': 'Branch'},
    'accounting.journal.create': {
        'entry_date': '2026-01-15',
        'lines': [{'account_id': 1, 'debit': 100, 'credit': 0},
                  {'account_id': 2, 'debit': 0, 'credit': 100}]},
    'accounting.journal.post': {'entry_id': 1},
    'accounting.journal.reverse': {'entry_id': 1},
    'accounting.journal.void': {'entry_id': 1},
    'accounting.ar.invoice.create': {'customer_name': 'Customer',
                                     'subtotal': 100, 'tax_amount': 15,
                                     'total_amount': 115},
    'accounting.ap.bill.create': {'supplier_name': 'Supplier',
                                  'subtotal': 100, 'tax_amount': 15,
                                  'total_amount': 115},
    'accounting.payment.create': {'amount': 50},
    'accounting.payment.allocate': {'payment_id': 1, 'invoice_id': 1,
                                    'amount': 50, 'outstanding': 100,
                                    'unallocated': 100},
    'accounting.seed_demo': {},
    'warehouse.accounting.seed_demo': {},
    'warehouse.accounting.post_sale': {'amount': 60},
    'warehouse.accounting.post_purchase': {'amount': 100},
}
for name in commands:
    payload = safe_payloads.get(name, {})
    result = qf_bend.validate_command(name, payload)
    assert result['ok'] is True and result['law'] == qf_bend.law_for(name), (
        name, result)
print(f'OK {len(commands)} commands pass their Bend validation path')

# ---------------------------------------------------------------------------
# 4. Unsafe payloads are refused in every domain.
# ---------------------------------------------------------------------------
unsafe = [
    ('appointment.create', {'doctor_id': 0, 'appointment_time': '09:00',
                            'duration_minutes': 30}),
    ('appointment.create', {'doctor_id': 1, 'appointment_time': '24:00',
                            'duration_minutes': 30}),
    ('bed.assign', {'status': 'blocked', 'patient_id': 1}),
    ('vitals.record', {'systolic': 80, 'diastolic': 120, 'pulse': 70}),
    ('patient.register', {'last_name': '', 'date_of_birth': '1990-01-01'}),
    ('patient.merge', {'target': 4, 'duplicate': 4}),
    ('blood.request', {'patient_id': 1, 'units': 0, 'blood_type': 'O+'}),
    ('chat.message.send', {'room_id': 1, 'body': ''}),
    ('queue.add', {'patient_id': 1, 'priority': 4}),
    ('nursing.order.create', {'patient_id': 1, 'priority': 0, 'status': 5}),
    ('radiology.order', {'patient_id': 1, 'exam_type': 'X-ray',
                         'urgency': 4}),
    ('billing.invoice.payment', {'payment_amount': 81, 'total_amount': 180,
                                 'paid_amount': 100}),
    ('billing.deposit.refund', {'patient_id': 1, 'amount': 101,
                                'balance': 100}),
    ('billing.invoice.create', {'service_name': ['A'],
                                'service_amount': [100],
                                'service_quantity': [2],
                                'service_total': [199]}),
    ('rcm.claim.create', {'patient_id': 1, 'total_amount': 100,
                          'approved_amount': 101}),
    ('rcm.claim.submit', {'claim_id': 1, 'from_status': 'paid',
                          'to_status': 'draft'}),
    ('rcm.auth.request', {'patient_id': 1, 'amount': 100, 'status': 5}),
    ('pharmacy.dispense', {'quantity': 9, 'remaining': 4, 'available': 10}),
    ('pharmacy.stock.receive', {'medication_id': 1, 'quantity': 10,
                                'expiry_date': '2020-01-01'}),
    ('pharmacy.stock.adjust', {'stock_id': 1, 'delta': 0,
                               'resulting_stock': 50}),
    ('forms.field.save', {'label': 'Name', 'field_type': 13}),
    ('forms.submit', {'form_id': 1, 'values': {'a': 'b'}, 'required': 5}),
    ('workflow.task.complete', {'task_id': 1, 'status': 5}),
    ('workflow.widget.save', {'name': 'Widget', 'kind': 6}),
    # Accounting invariants: unbalanced journals, invalid periods, bad tax,
    # non-positive rates/payments, over-allocation and unsafe transitions.
    ('accounting.journal.create', {
        'entry_date': '2026-01-15',
        'lines': [{'account_id': 1, 'debit': 100, 'credit': 0},
                  {'account_id': 2, 'debit': 0, 'credit': 90}]}),
    ('accounting.journal.create', {
        'entry_date': '2026-01-15',
        'lines': [{'account_id': 1, 'debit': 100, 'credit': 100},
                  {'account_id': 2, 'debit': 0, 'credit': 100}]}),
    ('accounting.account.create', {'code': '', 'name': 'Cash',
                                   'account_type': 'asset',
                                   'normal_balance': 'debit'}),
    ('accounting.account.create', {'code': '1000', 'name': 'Cash',
                                   'account_type': 'bogus',
                                   'normal_balance': 'debit'}),
    ('accounting.period.create', {'name': 'Bad',
                                  'start_date': '2026-12-31',
                                  'end_date': '2026-01-01',
                                  'status': 'open'}),
    ('accounting.period.create', {'name': 'Bad',
                                  'start_date': '2026-02-30',
                                  'end_date': '2026-03-01',
                                  'status': 'open'}),
    ('accounting.exchange_rate.set', {'currency_code': 'EUR', 'rate': 0}),
    ('accounting.tax_code.create', {'code': 'BAD', 'name': 'Bad',
                                    'rate_percent': 150,
                                    'kind': 'exclusive',
                                    'rounding': 'half_up'}),
    ('accounting.tax_code.create', {'code': 'BAD', 'name': 'Bad',
                                    'rate_percent': 10,
                                    'kind': 'invented',
                                    'rounding': 'half_up'}),
    ('accounting.payment.create', {'amount': 0}),
    ('accounting.payment.allocate', {'amount': 101, 'outstanding': 100,
                                     'unallocated': 100}),
    ('accounting.journal.reverse', {'from_status': 'draft',
                                    'to_status': 'reversed'}),
    ('accounting.journal.void', {'from_status': 'reversed',
                                 'to_status': 'voided'}),
]
for name, payload in unsafe:
    try:
        qf_bend.validate_command(name, payload)
    except qf_bend.BendError:
        continue
    raise AssertionError(f'Bend accepted unsafe payload for {name}: {payload}')
print(f'OK Bend refuses {len(unsafe)} unsafe payloads across every domain')

# ---------------------------------------------------------------------------
# 5. Direct law checks: one accepted and one refused case per family.
# ---------------------------------------------------------------------------
law_cases = [
    ('booking_valid', [('u32', 1), ('u32', 540), ('u32', 30)], True),
    ('booking_valid', [('u32', 1), ('u32', 540), ('u32', 0)], False),
    ('patient_ok', [('u32', 1), ('u32', 3), ('u32', 30), ('u32', 1),
                    ('u32', 5)], True),
    ('patient_ok', [('u32', 1), ('u32', 3), ('u32', 131), ('u32', 1),
                    ('u32', 5)], False),
    ('vitals_ok', [('u32', 120), ('u32', 80), ('u32', 76), ('u32', 372),
                   ('u32', 98)], True),
    ('vitals_ok', [('u32', 80), ('u32', 120), ('u32', 76), ('u32', 372),
                   ('u32', 98)], False),
    ('payment_ok', [('u32', 50), ('u32', 180), ('u32', 100)], True),
    ('payment_ok', [('u32', 81), ('u32', 180), ('u32', 100)], False),
    ('invoice_ok', [('u32', 300), ('u32', 100), ('u32', 3),
                    ('u32', 300)], True),
    ('invoice_ok', [('u32', 300), ('u32', 100), ('u32', 3),
                    ('u32', 299)], False),
    ('claim_transition_ok', [('u32', 2), ('u32', 4)], True),
    ('claim_transition_ok', [('u32', 4), ('u32', 0)], False),
    ('dispense_ok', [('u32', 2), ('u32', 5), ('u32', 10)], True),
    ('dispense_ok', [('u32', 6), ('u32', 5), ('u32', 10)], False),
    ('batch_ok', [('u32', 10), ('u32', 2027), ('u32', 2026),
                  ('u32', 5)], True),
    ('batch_ok', [('u32', 10), ('u32', 2025), ('u32', 2026),
                  ('u32', 5)], False),
    ('workflow_transition_ok', [('u32', 0), ('u32', 2)], True),
    ('workflow_transition_ok', [('u32', 2), ('u32', 0)], False),
    ('form_ok', [('u32', 3), ('u32', 2), ('u32', 2)], True),
    ('form_ok', [('u32', 3), ('u32', 3), ('u32', 2)], False),
    ('schema_name_ok', [('bool', True), ('u32', 5)], True),
    ('schema_name_ok', [('bool', False), ('u32', 5)], False),
    # Accounting kernel laws.
    ('account_ok', [('u32', 4), ('u32', 9), ('u32', 0), ('u32', 0)], True),
    ('account_ok', [('u32', 4), ('u32', 9), ('u32', 5), ('u32', 0)], False),
    ('period_ok', [('u32', 2026), ('u32', 1), ('u32', 1),
                   ('u32', 2026), ('u32', 12), ('u32', 31),
                   ('u32', 0)], True),
    ('period_ok', [('u32', 2026), ('u32', 12), ('u32', 31),
                   ('u32', 2026), ('u32', 1), ('u32', 1),
                   ('u32', 0)], False),
    ('period_transition_ok', [('u32', 0), ('u32', 1)], True),
    ('period_transition_ok', [('u32', 1), ('u32', 0)], False),
    ('journal_balanced', [('u32', 10000), ('u32', 10000), ('u32', 2)], True),
    ('journal_balanced', [('u32', 10000), ('u32', 9999), ('u32', 2)], False),
    ('journal_line_ok', [('u32', 100), ('u32', 0)], True),
    ('journal_line_ok', [('u32', 100), ('u32', 100)], False),
    ('journal_transition_ok', [('u32', 1), ('u32', 2)], True),
    ('journal_transition_ok', [('u32', 2), ('u32', 1)], False),
    ('invoice_amount_ok', [('u32', 10000), ('u32', 1500),
                           ('u32', 11500), ('u32', 0)], True),
    ('invoice_amount_ok', [('u32', 10000), ('u32', 1500),
                           ('u32', 11501), ('u32', 0)], False),
    ('tax_ok', [('u32', 1500), ('u32', 1), ('u32', 3)], True),
    ('tax_ok', [('u32', 10001), ('u32', 0), ('u32', 0)], False),
    ('tax_calc_ok', [('u32', 10000), ('u32', 1500), ('u32', 11500)], True),
    ('tax_calc_ok', [('u32', 10000), ('u32', 1500), ('u32', 11501)], False),
    ('currency_ok', [('u32', 10000)], True),
    ('currency_ok', [('u32', 0)], False),
    ('payment_alloc_ok', [('u32', 5000), ('u32', 10000),
                          ('u32', 10000)], True),
    ('payment_alloc_ok', [('u32', 10001), ('u32', 10000),
                          ('u32', 10000)], False),
]
for law, args, expected in law_cases:
    observed = qf_bend.check_law(law, args)
    assert observed is expected, (law, args, observed, expected)
print(f'OK {len(law_cases)} direct law checks match proof outcomes')

# ---------------------------------------------------------------------------
# 6. Concurrent double-bed allocation leaves one patient in the bed.
# ---------------------------------------------------------------------------
with app.app_context():
    admin = User.query.filter_by(username='admin').first()
    assert admin is not None, 'admin user is required'
    patients = []
    for index in range(3):
        number = f'PT-BEND-BED-{index}'
        patient = Patient.query.filter_by(patient_number=number).first()
        if patient is None:
            patient = Patient(patient_number=number, first_name='Bed',
                              last_name=f'Race{index}',
                              date_of_birth=date(1990, 1, 1),
                              gender='F', is_active=True)
            db.session.add(patient)
        patients.append(patient)
    db.session.commit()
    bed = Bed.query.filter_by(ward='Bend Ward', bed_number='B1').first()
    if bed is None:
        bed = Bed(ward='Bend Ward', bed_number='B1', bed_type='standard',
                  status='available', is_active=True)
        db.session.add(bed)
        db.session.commit()
    bed.status = 'available'
    bed.patient_id = None
    bed.encounter_id = None
    db.session.commit()
    bed_id = bed.id
    patient_ids = [patient.id for patient in patients]
    admin_id = admin.id

results = []
result_lock = threading.Lock()


def bed_worker(patient_id):
    with app.app_context():
        actor = db.session.get(User, admin_id)
        try:
            result = qf_services.run_command(
                'bed.assign', {'actor': actor, 'session': {}},
                {'bed_id': bed_id, 'patient_id': patient_id})
            with result_lock:
                results.append(('ok', patient_id, result.get('encounter_id')))
        except Exception as exc:
            with result_lock:
                results.append(('reject', patient_id, str(exc)))


threads = [threading.Thread(target=bed_worker,
                            args=(patient_ids[index % len(patient_ids)],))
           for index in range(9)]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join()
with app.app_context():
    bed = db.session.get(Bed, bed_id)
    winners = {item[1] for item in results if item[0] == 'ok'}
    assert len(winners) == 1, results
    assert bed.patient_id == next(iter(winners)), (bed.patient_id, results)
    assert any(item[0] == 'reject' for item in results), results
print('OK nine concurrent bed allocations leave exactly one patient in the bed')

# ---------------------------------------------------------------------------
# 7. Fail closed when Bend is missing.
# ---------------------------------------------------------------------------
old = {key: os.environ.get(key) for key in
       ('BEND_BIN', 'BEND_HOME', 'PATH', 'QF_BEND_REQUIRED')}
os.environ['BEND_BIN'] = '/nonexistent/bend'
os.environ['BEND_HOME'] = '/nonexistent'
os.environ['PATH'] = ''
os.environ['QF_BEND_REQUIRED'] = '1'
qf_bend._run_source.cache_clear()
try:
    assert qf_bend.available() is False, qf_bend.status()
    try:
        qf_bend.validate_command('billing.deposit.receive',
                                 {'patient_id': 1, 'amount': 7})
    except qf_bend.BendError as exc:
        assert 'Bend is not installed' in str(exc), str(exc)
    else:
        raise AssertionError('a command write must fail closed without Bend')
finally:
    for key, value in old.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    qf_bend._run_source.cache_clear()
print('OK command writes fail closed when Bend is missing')

print('BEND DOMAIN LAWS PASSED')
