"""Bend booking proof + runtime guard regression.

Run the executable proof and then race six booking attempts for one slot. The
Bend guard and the per-clinician/day lock must leave exactly one row.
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
from hms.models import Appointment, Patient, User  # noqa: E402
from hms.services import qf_bend, qf_services  # noqa: E402

BEND_DIR = ROOT / 'qf' / 'bend'
binary = qf_bend.bend_bin()
assert binary, 'Bend is required: install it with the bend-lang.com installer'
assert qf_bend.available(), qf_bend.status()

proof = subprocess.run([binary, 'PROOF.bend'], cwd=BEND_DIR,
                       capture_output=True, text=True, timeout=60,
                       env={**os.environ, 'BEND_NO_TELEMETRY': '1'})
assert proof.returncode == 0, (proof.stdout, proof.stderr)
assert 'PROOF OK' in proof.stdout, proof.stdout
print('OK Bend proof: PROOF.bend')

candidate = {'doctor': 7, 'start': 540, 'duration': 30}
assert qf_bend.check_booking(candidate, [])
assert qf_bend.check_booking(candidate, [{'doctor': 7, 'start': 570, 'duration': 30}])
assert not qf_bend.check_booking(candidate, [{'doctor': 7, 'start': 555, 'duration': 30}])
assert qf_bend.check_booking(candidate, [{'doctor': 8, 'start': 540, 'duration': 30}])
print('OK Bend free/conflict/adjacent/doctor-isolation checks')

# Every command service resolves to a strict law, and the generic payload
# validator refuses obviously unsafe values before any SQL runs.
commands = {name for name, entry in qf_services.load_services().items()
            if entry.get('provider', 'qf') == 'qf'
            and entry.get('kind') in ('command', 'both')}
assert commands
laws = {qf_bend.law_for(name) for name in commands}
assert laws <= set(qf_bend.COMMAND_LAWS.values()), laws
assert 'generic' not in laws, laws
assert len(qf_bend.COMMAND_LAWS) == len(commands), (
    len(qf_bend.COMMAND_LAWS), len(commands))
for name in commands:
    assert qf_bend.law_for(name), name
print(f'OK all {len(commands)} command services resolve an explicit Bend law')

bad_payloads = [
    ('appointment.create', {'doctor_id': 0, 'appointment_time': '09:00',
                            'duration_minutes': 30}),
    ('appointment.create', {'doctor_id': 1, 'appointment_time': '09:00',
                            'duration_minutes': 0}),
    ('billing.invoice.payment', {'payment_amount': 100, 'total_amount': 180,
                                 'paid_amount': 120}),
    ('bed.assign', {'status': 'blocked', 'patient_id': 1}),
    ('vitals.record', {'systolic': 80, 'diastolic': 120, 'pulse': 70}),
    ('pharmacy.dispense', {'quantity': 9, 'remaining': 4, 'available': 10}),
]
for name, payload in bad_payloads:
    try:
        qf_bend.validate_command(name, payload)
    except qf_bend.BendError:
        continue
    raise AssertionError(f'Bend accepted unsafe payload for {name}: {payload}')
print('OK Bend rejects unsafe booking, money, bed, vitals and dispense payloads')

assert qf_bend.check_law('refund_ok', [('u32', 20), ('u32', 100)])
assert not qf_bend.check_law('refund_ok', [('u32', 101), ('u32', 100)])
print('OK strict refund law')

with app.app_context():
    admin = User.query.filter_by(username='admin').first()
    patient = Patient.query.filter_by(patient_number='PT-BEND-RACE').first()
    if patient is None:
        patient = Patient(patient_number='PT-BEND-RACE', first_name='Bend',
                          last_name='Race', date_of_birth=date(1990, 1, 1),
                          gender='F', is_active=True)
        db.session.add(patient)
        db.session.commit()
    Appointment.query.filter_by(patient_id=patient.id).delete()
    db.session.commit()
    patient_id = patient.id
    doctor_id = admin.id

results = []
lock = threading.Lock()


def worker():
    with app.app_context():
        try:
            result = qf_services.run_command(
                'appointment.create', {'actor': admin, 'session': {}},
                {'patient_id': patient_id, 'doctor_id': doctor_id,
                 'appointment_date': '2031-01-15',
                 'appointment_time': '09:00', 'duration_minutes': '30'})
            with lock:
                results.append(('ok', result.get('appointment_id')))
        except Exception as exc:
            with lock:
                results.append(('reject', str(exc)))


threads = [threading.Thread(target=worker) for _ in range(6)]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join()
with app.app_context():
    rows = Appointment.query.filter_by(patient_id=patient_id).count()
assert rows == 1, (results, rows)
assert sum(1 for item in results if item[0] == 'ok') == 1, results
print('OK six concurrent bookings leave exactly one appointment')

old_bin = os.environ.get('BEND_BIN')
old_required = os.environ.get('QF_BEND_REQUIRED')
old_path = os.environ.get('PATH')
old_home = os.environ.get('BEND_HOME')
os.environ['BEND_BIN'] = '/nonexistent/bend'
os.environ['BEND_HOME'] = '/nonexistent'
os.environ['PATH'] = ''
os.environ['QF_BEND_REQUIRED'] = '1'
try:
    with app.app_context():
        try:
            qf_services.run_command(
                'appointment.create', {'actor': admin, 'session': {}},
                {'patient_id': patient_id, 'doctor_id': doctor_id,
                 'appointment_date': '2031-01-16',
                 'appointment_time': '09:00', 'duration_minutes': '30'})
        except Exception as exc:
            assert 'Bend is not installed' in str(exc), str(exc)
        else:
            raise AssertionError('booking must fail closed without Bend')
finally:
    if old_bin is None:
        os.environ.pop('BEND_BIN', None)
    else:
        os.environ['BEND_BIN'] = old_bin
    if old_required is None:
        os.environ.pop('QF_BEND_REQUIRED', None)
    else:
        os.environ['QF_BEND_REQUIRED'] = old_required
    os.environ['PATH'] = old_path or ''
    if old_home is None:
        os.environ.pop('BEND_HOME', None)
    else:
        os.environ['BEND_HOME'] = old_home
print('OK booking fails closed when Bend is missing')

print('BEND BOOKING PROOF PASSED')
