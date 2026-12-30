"""Declarative QF services test.

Proves a service definition stored in project files executes through the QF
engine, takes precedence over the Python connector, and is editable/buildable
through the builder.
"""
from __future__ import annotations

import os
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault(
    'DATABASE_URL', f'sqlite:///{ROOT / "instance" / "test-suite.db"}')
os.environ['QF_AUTO_MIGRATE'] = '0'
sys.path.insert(0, str(ROOT))

from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.models import Patient, Payment  # noqa: E402
from hms.services import qf_domain, qf_services  # noqa: E402
from hms.services.qf_queries import run_query  # noqa: E402

errors = qf_services.validate(ROOT / 'qf' / 'services')
assert not errors, errors
entry = qf_services.resolve('financial.deposit_balance', 'query')
assert entry and entry['provider'] == 'qf', entry
print('OK declarative service definition loads')

with app.app_context():
    patient = Patient.query.filter_by(last_name='ServiceCase').first()
    if patient is None:
        patient = Patient(first_name='Service', last_name='ServiceCase',
                          patient_number='PT-SVC-1',
                          date_of_birth=date(1990, 1, 1), gender='F',
                          is_active=True, registration_date=datetime.utcnow())
        db.session.add(patient)
        db.session.flush()
    Payment.query.filter_by(patient_id=patient.id).delete()
    for index, (amount, direction, method) in enumerate(
            [(100, 'deposit', 'cash'), (30, 'payment', 'deposit'),
             (10, 'refund', 'cash')]):
        db.session.add(Payment(patient_id=patient.id,
                               receipt_number=f'SVC-{index}',
                               amount=amount, direction=direction,
                               method=method, created_at=datetime.utcnow()))
    db.session.commit()
    patient_id = patient.id

    original = qf_domain.resolve

    def blocked(domain, kind, name):
        if (domain, kind, name) == ('domain.finance', 'query',
                                    'financial.deposit_balance'):
            raise AssertionError('Python connector was called')
        return original(domain, kind, name)

    qf_domain.resolve = blocked
    try:
        result = run_query('financial.deposit_balance',
                           {'actor': None, 'session': {}},
                           {'patient_id': patient_id})
    finally:
        qf_domain.resolve = original
    assert result == {'patient_id': patient_id, 'balance': 60.0}, result

    # A declarative command can set the Flask patient context without Python.
    from flask import session
    from hms.services import qf_services as services
    with app.test_request_context('/'):
        session.clear()
        command = services.run_command('patient.set_context',
                                       {'actor': None},
                                       {'patient_id': patient_id})
        assert session.get('patient_context_id') == patient_id
        assert command['patient_id'] == patient_id
        services.run_command('patient.view', {'actor': None},
                             {'patient_id': patient_id})
        services.run_command('patient.clear_context', {'actor': None}, {})
        assert 'patient_context_id' not in session
print('OK page query and command execute declarative services, not Python')

# The builder exposes every service and can build the registry.
os.environ['QF_PROJECTS_DIR'] = '/tmp/qf-services-builder'
from hms.services import qf_builder  # noqa: E402
import shutil  # noqa: E402
shutil.rmtree(os.environ['QF_PROJECTS_DIR'], ignore_errors=True)
imported = qf_builder.import_qf_app(ROOT, name='HealthOS QF', slug='healthos',
                                   overwrite=True)
assert imported['validation']['ok'], imported['validation']
assert imported['summary']['services'] == 149, imported['summary']
lock = qf_builder.build_services('healthos')
assert not lock['errors'], lock['errors']
assert lock['declarative'] == 147 and lock['connector'] == 2, lock
assert lock['internal_connectors'] == 0, lock
assert lock.get('bend_validated_commands', 0) >= 80, lock
assert lock.get('bend_laws'), lock

from qf_builder_app import create_builder_app  # noqa: E402
builder = create_builder_app()
builder.config['WTF_CSRF_ENABLED'] = False
client = builder.test_client()
client.post('/builder/auth/login',
            data={'username': 'admin', 'password': 'admin123'})
services_html = client.get('/builder/healthos/services').get_data(as_text=True)
assert 'financial.deposit_balance' in services_html
assert '149 services' in services_html
assert client.get('/builder/healthos/services/financial.deposit_balance'
                  ).status_code == 200
print('OK builder lists, edits and builds 149 project services')
print('QF SERVICES TEST PASSED')
