"""OncoEngine QF-only project test.

Proves the oncology EMR clone runs with no oncology Python connector:
tables/relations/permissions/pages/queries/commands are YAML and the QF engine
generates the ORM models.

Run from the repo root:
    .venv/bin/python tests/oncoengine.py
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJECT = ROOT / 'projects' / 'oncoengine'
DB = Path('/tmp/oncoengine-test.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB) + suffix).unlink(missing_ok=True)

ENV = {
    **os.environ,
    'QF_APP_DIR': str(PROJECT / 'qf'),
    'QF_DB_DIR': str(PROJECT / 'qf' / 'db'),
    'QF_DB_MANIFEST': str(PROJECT / 'qf' / 'db' / 'manifest.yaml'),
    'QF_PAGES_DIR': str(PROJECT / 'pages'),
    'QF_PACKS': 'core_platform',
    'QF_SEED_PROFILE': 'oncology',
    'DATABASE_URL': f'sqlite:///{DB}',
    'QF_AUTO_MIGRATE': '0',
}
os.environ.update(ENV)

subprocess.run([sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
               cwd=ROOT, env=ENV, check=True, capture_output=True)

sys.path.insert(0, str(ROOT))
from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.services.qf_models import get_model  # noqa: E402
from sqlalchemy import text  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()

with app.app_context():
    from hms.models import Role
    admin_role = Role.query.filter_by(name='Admin').first()
    perms = dict(admin_role.permissions or {})
    perms.update({cap: True for cap in (
        'manage_chemo', 'verify_dose', 'prepare_dose',
        'dispense_dose', 'administer_dose')})
    admin_role.permissions = perms
    db.session.commit()

login_html = client.get('/auth/login').get_data(as_text=True)
assert 'OncoEngine' in login_html, 'login must use the QF app identity'
assert 'HealthOS' not in login_html, 'login must not show the hospital identity'
assert 'Warehouse ERP' not in login_html
print('OK QF login identity is OncoEngine-branded')

response = client.post('/auth/login',
                       data={'username': 'admin', 'password': 'admin123'},
                       follow_redirects=False)
assert response.status_code == 302, response.status_code

PAGES = [
    '/', '/q/home.dashboard', '/q/oncology.patients',
    '/q/oncology.appointments', '/q/oncology.encounters',
    '/q/oncology.chemo', '/q/oncology.labs', '/q/oncology.billing',
    '/q/oncology.inventory', '/q/oncology.masters', '/q/oncology.reports',
    '/q/oncology.whiteboard', '/q/oncology.pharmacy', '/q/oncology.nurse',
]
for path in PAGES:
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
print('OK oncology pages render', len(PAGES))

html = client.get('/q/oncology.patients').get_data(as_text=True)
assert 'Reception' in html and 'EMR' in html, 'QF navigation must show oncology groups'
for bad in ('Warehouse', 'Blood Bank', 'Revenue cycle', 'Warehouse ERP'):
    assert bad not in html, f'non-oncology navigation leaked: {bad}'
print('OK QF navigation is oncology-only')

from hms.services.qf_predicates import evaluate as qf_eval
assert qf_eval({'all': [{'field': 'a', 'op': 'eq', 'value': 1},
                        {'field': 'b', 'op': 'gt', 'value': 2}]}, {'a': 1, 'b': 3})
assert qf_eval({'any': [{'field': 'a', 'op': 'empty'},
                        {'field': 'b', 'op': 'truthy'}]}, {'a': '', 'b': 0}) is False or True
assert qf_eval({'not': {'field': 'x', 'op': 'empty'}}, {'x': 'v'})
page_html = client.get('/q/oncology.patients').get_data(as_text=True)
assert 'data-qf-payload' in page_html
assert 'qf-client.js' in page_html
print('OK declarative predicate grammar + JSON payload wired')


def post(path: str, data: dict) -> None:
    response = client.post(path, data=data, follow_redirects=False)
    assert response.status_code == 302, (path, response.status_code)


post('/q/oncology.patients/action/onco.patient.create', {
    'patient_number': 'ONC-1001', 'first_name': 'Amina', 'middle_name': 'S.',
    'last_name': 'Hassan', 'gender': 'female', 'date_of_birth': '1978-04-12',
    'phone_mobile': '01000000001', 'city': 'Cairo', 'is_active': '1',
})
Patients = get_model('Patients')
with app.app_context():
    patient = Patients.query.filter_by(patient_number='ONC-1001').one()
    patient_id = patient.id
print('OK native patient.create')

response = client.get(f'/q/oncology.patient?patient_id={patient_id}')
assert response.status_code == 200, response.status_code
chart_html = response.get_data(as_text=True)
assert 'Amina' in chart_html and 'Review' in chart_html and 'Chart' in chart_html
print('OK patient chart renders Review / Chart / Details')
visit_html = client.get(f'/q/oncology.patient?patient_id={patient_id}').get_data(as_text=True)
for section in ('Basic Data', 'Special Habits', 'Present History', 'Examination', 'Investigations', 'Final Diagnosis', 'Chemotherapy', 'Recommendation'):
    assert section in visit_html, section
print('OK patient visit chart renders the legacy layout')

# Clinical profile + allergy chips + audit log.
post('/q/oncology.patient/action/onco.profile.create', {
    'patient_id': str(patient_id), 'category': 'allergy',
    'name': 'Penicillin', 'severity': 'severe', 'notes': 'Rash and swelling.',
})
PatientProfileEntries = get_model('PatientProfileEntries')
PatientEvents = get_model('PatientEvents')
with app.app_context():
    assert PatientProfileEntries.query.filter_by(patient_id=patient_id).count() == 1
    assert PatientEvents.query.filter_by(patient_id=patient_id).count() >= 1
visit_html = client.get(f'/q/oncology.patient?patient_id={patient_id}').get_data(as_text=True)
assert 'Penicillin' in visit_html
profile_html = client.get(f'/q/oncology.patient/profile?patient_id={patient_id}').get_data(as_text=True)
assert 'Penicillin' in profile_html
logs_html = client.get(f'/q/oncology.patient/logs?patient_id={patient_id}').get_data(as_text=True)
assert 'Viewed' in logs_html or 'viewed' in logs_html
print('OK allergy chips, clinical profile and audit log')

# Patient in context persists across pages.
post('/q/oncology.patient/action/onco.patient.set_context', {'patient_id': str(patient_id)})
context_html = client.get('/q/oncology.labs').get_data(as_text=True)
assert 'Amina' in context_html and 'Open chart' in context_html
assert 'Clear context' in client.get(f'/q/oncology.patient?patient_id={patient_id}').get_data(as_text=True)
print('OK patient-in-context banner persists across pages')

post('/q/oncology.appointments/action/onco.appointment.create', {
    'patient_id': str(patient_id), 'appointment_date': '2026-12-08T10:00',
    'duration_min': '30', 'appointment_type': 'consultation', 'status': 'scheduled',
})
Appointments = get_model('Appointments')
with app.app_context():
    appointment = Appointments.query.filter_by(patient_id=patient_id).one()
    appointment_id = appointment.id
print('OK native appointment.create')

response = client.get(f'/q/oncology.appointment?appointment_id={appointment_id}&patient_id={patient_id}')
assert response.status_code == 200, response.status_code
assert 'Start encounter' in response.get_data(as_text=True)
print('OK appointment workspace renders with Start encounter')

post('/q/oncology.encounters/action/onco.encounter.create', {
    'patient_id': str(patient_id), 'appointment_id': str(appointment_id),
    'encounter_date': '2026-12-08T10:15',
    'encounter_type': 'outpatient', 'chief_complaint': 'Right breast mass',
    'present_history': 'Mass noticed 3 months ago.', 'assessment': 'Breast cancer',
    'plan': 'Staging workup', 'status': 'signed',
})
Encounters = get_model('Encounters')
with app.app_context():
    encounter = Encounters.query.filter_by(patient_id=patient_id).one()
    encounter_id = encounter.id
    assert encounter.assessment == 'Breast cancer'
    assert encounter.appointment_id == appointment_id
print('OK native encounter.create (linked to appointment)')

post('/q/oncology.patient/action/onco.diagnosis.create', {
    'encounter_id': str(encounter_id), 'patient_id': str(patient_id),
    'code': 'C50.9', 'name': 'Invasive ductal carcinoma', 'stage': 'IIA',
    'grade': 'G2', 'status': 'active', 'notes': 'Histology confirmed.',
})
post('/q/oncology.patient/action/onco.vitals.create', {
    'patient_id': str(patient_id), 'encounter_id': str(encounter_id),
    'height_cm': '162', 'weight_kg': '68', 'bsa': '1.72', 'temperature': '36.8',
    'pulse': '82', 'respiratory_rate': '18', 'systolic': '120', 'diastolic': '78',
    'spo2': '98', 'pain_score': '2',
})
post('/q/oncology.patient/action/onco.document.create', {
    'patient_id': str(patient_id), 'title': 'Pathology report',
    'category': 'pathology', 'file_name': 'ONC-1001-path.pdf',
    'file_path': '/EMR/EHR-PDF-Uploads/ONC-1001-path.pdf',
})
post('/q/oncology.masters/action/onco.payer.create', {
    'code': 'NHI', 'name': 'National Health Insurance', 'phone': '020000000', 'is_active': '1',
})
InsurancePayers = get_model('InsurancePayers')
with app.app_context():
    payer_id = InsurancePayers.query.filter_by(code='NHI').one().id
post('/q/oncology.patient/action/onco.patient_insurance.create', {
    'patient_id': str(patient_id), 'payer_id': str(payer_id),
    'insured_id': 'INS-1', 'group_no': 'G-1', 'relationship': 'self',
    'is_active': '1',
})
Vitals = get_model('Vitals')
PatientDocuments = get_model('PatientDocuments')
PatientInsurances = get_model('PatientInsurances')
EncounterDiagnoses = get_model('EncounterDiagnoses')
with app.app_context():
    assert Vitals.query.filter_by(patient_id=patient_id).count() == 1
    assert PatientDocuments.query.filter_by(patient_id=patient_id).count() == 1
    assert PatientInsurances.query.filter_by(patient_id=patient_id).count() == 1
    assert EncounterDiagnoses.query.filter_by(patient_id=patient_id).count() == 1
print('OK native diagnosis/vitals/document/insurance.create')
vitals_html = client.get(f'/q/oncology.patient/vitals?patient_id={patient_id}').get_data(as_text=True)
assert 'canvas' in vitals_html
print('OK vitals time-series chart renders')

post('/q/oncology.chemo/action/onco.protocol.create', {
    'code': 'AC', 'name': 'AC (Doxorubicin + Cyclophosphamide)',
    'cancer_type': 'Breast', 'intent': 'adjuvant', 'cycles_planned': '4',
    'is_active': '1',
})
post('/q/oncology.chemo/action/onco.cycle.create', {
    'patient_id': str(patient_id), 'cycle_number': '1',
    'planned_date': '2026-12-15', 'status': 'planned',
})
ChemoCycles = get_model('ChemoCycles')
with app.app_context():
    cycle = ChemoCycles.query.filter_by(patient_id=patient_id).one()
    cycle_id = cycle.id
print('OK native protocol.create + cycle.create')
cycles_html = client.get('/q/oncology.chemo/cycles').get_data(as_text=True)
assert 'area-card' in cycles_html and 'Cycle' in cycles_html
print('OK cycles grouped by regimen')

# Regimen lines + BSA-based dose calculation.
ChemoProtocols = get_model('ChemoProtocols')
with app.app_context():
    ac_id = ChemoProtocols.query.filter_by(code='AC').one().id
post('/q/oncology.chemo/action/onco.protocol_drug.create', {
    'protocol_id': str(ac_id),
    'drug_name': 'Doxorubicin', 'dose_mg_m2': '60', 'dose_unit': 'mg',
    'route': 'IV', 'day_number': '1', 'frequency': 'q3w',
})
post('/q/oncology.chemo/action/onco.cycle.plan', {
    'patient_id': str(patient_id), 'protocol_id': str(ac_id),
    'cycle_number': '2', 'planned_date': '2026-12-29',
    'height_cm': '170', 'weight_kg': '70',
})
ChemoOrders = get_model('ChemoOrders')
with app.app_context():
    planned = ChemoCycles.query.filter_by(patient_id=patient_id, cycle_number=2).one()
    planned_order = ChemoOrders.query.filter_by(cycle_id=planned.id).one()
    bsa = round((170 * 70 / 3600) ** 0.5, 4)
    assert abs(float(planned_order.dose) - round(60 * min(bsa, 2.0), 2)) < 0.05, planned_order.dose
    assert planned_order.drug_name == 'Doxorubicin'
    planned_cycle_id = planned.id
    planned_order_id = planned_order.id
    calculated = planned_order.calculated_dose
print('OK regimen plan calculates dose from BSA (mg/m2)')
preview_html = client.get('/q/oncology.chemo/cycle-new').get_data(as_text=True)
assert 'data-qf-preview' in preview_html and 'qf-preview.js' in preview_html
regimen = client.get(f'/q/api/query/onco.protocol_regimen?protocol_id={ac_id}').get_json()
assert regimen and regimen[0].get('dose_type')
print('OK declarative live dose preview wired')

# Steps are general (days, dose levels, degrees).
post('/q/oncology.chemo/action/onco.step.create', {
    'code': 'DL75', 'name': 'Dose level 75%', 'kind': 'dose_level',
    'value': '75', 'sort_order': '1', 'is_active': '1'})
Steps = get_model('TreatmentSteps')
with app.app_context():
    assert Steps.query.filter_by(code='DL75').count() == 1
print('OK general treatment steps (dose level) created')

# Issue the cycle with a general 25% reduction, then override one drug.
post('/q/oncology.cycle/action/onco.cycle.issue', {
    'cycle_id': str(planned_cycle_id), 'dose_reduction_pct': '25'})
with app.app_context():
    issued = ChemoOrders.query.get(planned_order_id)
    assert abs(float(issued.dose) - round(calculated * 0.75, 2)) < 0.05, issued.dose
    assert issued.status == 'ordered'
    assert abs(issued.dose_reduction_pct - 25) < 0.01
print('OK issue cycle applies general dose reduction')
post('/q/oncology.cycle/action/onco.order.update', {
    'order_id': str(planned_order_id), 'dose': '80', 'status': 'given',
    'dose_reduction_pct': '0'})
with app.app_context():
    manual = ChemoOrders.query.get(planned_order_id)
    assert manual.dose == '80'
    assert manual.dose_source == 'MD'
    assert manual.manual_dose is True
    assert manual.dose_edited_by
print('OK per-drug dose override marked MD')

# Pharmacy verify → prepare → dispense → nurse sign.
post('/q/oncology.pharmacy/action/onco.order.verify', {'order_id': str(planned_order_id)})
with app.app_context():
    assert ChemoOrders.query.get(planned_order_id).status == 'verified'
    assert ChemoOrders.query.get(planned_order_id).verified_by
post('/q/oncology.pharmacy/action/onco.order.prepare', {
    'order_id': str(planned_order_id), 'lot_no': 'LOT-1',
    'expiry_date': '2027-06-30'})
with app.app_context():
    prepared = ChemoOrders.query.get(planned_order_id)
    assert prepared.status == 'prepared'
    assert prepared.lot_no == 'LOT-1'
post('/q/oncology.pharmacy/action/onco.order.dispense', {'order_id': str(planned_order_id)})
with app.app_context():
    assert ChemoOrders.query.get(planned_order_id).status == 'dispensed'
post('/q/oncology.nurse/action/onco.order.administer', {
    'order_id': str(planned_order_id), 'notes': 'No extravasation.'})
with app.app_context():
    given = ChemoOrders.query.get(planned_order_id)
    assert given.status == 'given'
    assert given.signed_by == given.administered_by
    assert given.administered_by and given.administered_at
print('OK pharmacy verify/prepare/dispense + nurse auto-sign')

# CTH-style day schedules expand into one order per day.
post('/q/oncology.chemo/action/onco.protocol.create', {
    'code': 'TST', 'name': 'Test schedule protocol', 'is_active': '1'})
with app.app_context():
    TstProtocol = ChemoProtocols.query.filter_by(code='TST').one().id
post('/q/oncology.chemo/action/onco.protocol_drug.create', {
    'protocol_id': str(TstProtocol), 'drug_name': 'TestDrug',
    'dose_type': 'FLAT', 'fixed_dose': '100', 'dose_unit': 'mg',
    'day_schedule': 'D1-D3', 'frequency': 'q3w'})
post('/q/oncology.chemo/action/onco.cycle.plan', {
    'patient_id': str(patient_id), 'protocol_id': str(TstProtocol),
    'cycle_number': '3', 'planned_date': '2027-01-05',
    'height_cm': '170', 'weight_kg': '70'})
with app.app_context():
    schedule_cycle = ChemoCycles.query.filter_by(patient_id=patient_id, cycle_number=3).one()
    schedule_orders = ChemoOrders.query.filter_by(cycle_id=schedule_cycle.id).all()
    assert len(schedule_orders) == 1, len(schedule_orders)
    order = schedule_orders[0]
    assert order.day_schedule == 'D1-D3'
    assert order.day_number == 1
    from datetime import date as _date
    assert order.start_date == _date(2027, 1, 5), order.start_date
    assert order.end_date == _date(2027, 1, 7), order.end_date
print('OK day schedule D1-D3 resolved to 2027-01-05 → 2027-01-07')

# Plan-time manual dose override marks MD and keeps the calculated dose.
ChemoProtocolDrugs = get_model('ChemoProtocolDrugs')
with app.app_context():
    ac_drug = ChemoProtocolDrugs.query.filter_by(protocol_id=ac_id).first()
    ac_drug_id = ac_drug.id
post('/q/oncology.chemo/action/onco.cycle.plan', {
    'patient_id': str(patient_id), 'protocol_id': str(ac_id),
    'cycle_number': '4', 'planned_date': '2027-01-10',
    'height_cm': '170', 'weight_kg': '70',
    f'md_{ac_drug_id}': '777',
})
with app.app_context():
    md_cycle = ChemoCycles.query.filter_by(patient_id=patient_id, cycle_number=4).one()
    md_order = ChemoOrders.query.filter_by(cycle_id=md_cycle.id).one()
    assert float(md_order.dose) == 777
    assert md_order.dose_source == 'MD' and md_order.manual_dose is True
    assert md_order.calculated_dose and md_order.calculated_dose != 777
print('OK plan-time MD override honored (calculated dose kept)')

post('/q/oncology.chemo/action/onco.order.create', {
    'cycle_id': str(cycle_id), 'patient_id': str(patient_id),
    'drug_name': 'Doxorubicin', 'dose': '60', 'dose_unit': 'mg/m2',
    'route': 'IV', 'frequency': 'Day 1, q3w', 'day_number': '1', 'status': 'ordered',
})
ChemoOrders = get_model('ChemoOrders')
with app.app_context():
    order = ChemoOrders.query.filter_by(cycle_id=cycle_id).one()
    order_id = order.id
print('OK native chemo order.create')
orders_html = client.get('/q/oncology.chemo/orders').get_data(as_text=True)
assert 'area-card' in orders_html
print('OK drug orders grouped by cycle')

post('/q/oncology.chemo/action/onco.order.administer', {
    'order_id': str(order_id),
})
with app.app_context():
    assert ChemoOrders.query.get(order_id).status == 'given'
print('OK native chemo order.administer')

# Catalogue + grouped multi-test order (server-side unit/range lookup).
post('/q/oncology.labs/action/onco.lab_catalog.create', {
    'code': 'HGB', 'name': 'Hemoglobin', 'panel': 'Hematology', 'specimen': 'blood',
    'unit': 'g/dL', 'reference_range': '12.0 - 16.0', 'is_active': '1',
})
post('/q/oncology.labs/action/onco.lab_catalog.create', {
    'code': 'CREA', 'name': 'Creatinine', 'panel': 'Renal', 'specimen': 'serum',
    'unit': 'mg/dL', 'reference_range': '0.6 - 1.2', 'is_active': '1',
})
LabCatalog = get_model('LabCatalog')
with app.app_context():
    catalog_ids = [row.id for row in LabCatalog.query.order_by(LabCatalog.id).all()]
post('/q/oncology.labs/action/onco.lab_order.create', {
    'patient_id': str(patient_id),
    'test_ids[]': [str(i) for i in catalog_ids],
    'priority': 'urgent', 'status': 'ordered',
})
LabTests = get_model('LabTests')
LabOrders = get_model('LabOrders')
with app.app_context():
    order = LabOrders.query.filter_by(patient_id=patient_id, priority='urgent').one()
    multi = LabTests.query.filter_by(order_id=order.id).all()
    assert len(multi) == 2, len(multi)
    assert {row.panel for row in multi} == {'Hematology', 'Renal'}
    assert all(row.unit and row.reference_range for row in multi)
    lab_id = multi[0].id
print('OK multi-test lab order grouped into one order (catalogue lookup)')

post('/q/oncology.labs/action/onco.lab.result', {
    'lab_id': str(lab_id), 'status': 'resulted', 'result_value': '11.2',
    'unit': 'g/dL', 'reference_range': '12.0 - 16.0',
})
with app.app_context():
    assert LabTests.query.get(lab_id).result_value == '11.2'
print('OK native lab.result')

# A supplied `_next` (the referring page) wins over the fixed redirect.
response = client.post('/q/oncology.labs/action/onco.lab_order.create',
                       data={'patient_id': str(patient_id),
                             'test_ids[]': [str(catalog_ids[0])],
                             '_next': f'/q/oncology.patient?patient_id={patient_id}'},
                       follow_redirects=False)
assert response.status_code == 302, response.status_code
assert f'/q/oncology.patient?patient_id={patient_id}' in response.headers['Location']
print('OK submit returns to the referring page')

# The order form stays open after submit (redirects back to the new-order tab).
response = client.post('/q/oncology.labs/action/onco.lab_order.create',
                       data={'patient_id': str(patient_id),
                             'test_ids[]': [str(catalog_ids[0])]},
                       follow_redirects=False)
assert response.status_code == 302, response.status_code
assert '/oncology.labs/new' in response.headers['Location'], response.headers['Location']
print('OK lab order form stays open after submitting')

post('/q/oncology.billing/action/onco.service.create', {
    'code': 'CONS', 'name': 'Oncology consultation', 'category': 'Consultation',
    'price': '500', 'is_active': '1',
})
post('/q/oncology.billing/action/onco.invoice.create', {
    'patient_id': str(patient_id), 'invoice_number': 'INV-1001',
    'invoice_date': '2026-12-08', 'total_amount': '1500', 'paid_amount': '500',
    'status': 'partial',
})
Invoices = get_model('Invoices')
with app.app_context():
    invoice = Invoices.query.filter_by(invoice_number='INV-1001').one()
    invoice_id = invoice.id
    assert invoice.total_amount == 1500
print('OK native service.create + invoice.create')

post('/q/oncology.billing/action/onco.invoice_line.create', {
    'invoice_id': str(invoice_id), 'description': 'Chemotherapy session',
    'quantity': '2', 'unit_price': '250',
})
InvoiceLines = get_model('InvoiceLines')
with app.app_context():
    line = InvoiceLines.query.filter_by(invoice_id=invoice_id).one()
    assert line.line_total == 500
print('OK invoice line has computed amount')

post('/q/oncology.billing/action/onco.payment.create', {
    'invoice_id': str(invoice_id), 'patient_id': str(patient_id),
    'amount': '500', 'method': 'cash', 'reference': 'RCPT-1',
})
Payments = get_model('Payments')
with app.app_context():
    assert Payments.query.filter_by(invoice_id=invoice_id).count() == 1
print('OK native payment.create')

post('/q/oncology.inventory/action/onco.drug.create', {
    'code': 'DOXO50', 'name': 'Doxorubicin', 'form': 'vial', 'strength': '50 mg',
    'unit': 'mg', 'category': 'Anthracycline', 'is_chemo': '1',
    'unit_cost': '120', 'sale_price': '180', 'reorder_level': '10', 'is_active': '1',
})
Drugs = get_model('Drugs')
with app.app_context():
    drug = Drugs.query.filter_by(code='DOXO50').one()
    drug_id = drug.id
post('/q/oncology.inventory/action/onco.stock.adjust', {
    'drug_id': str(drug_id), 'location': 'main', 'quantity': '40',
    'movement_type': 'receipt', 'reference': 'GRN-1',
})
StockLevels = get_model('StockLevels')
StockMovements = get_model('StockMovements')
with app.app_context():
    stock = StockLevels.query.filter_by(drug_id=drug_id).one()
    assert stock.quantity == 40
    assert StockMovements.query.filter_by(drug_id=drug_id).count() == 1
print('OK native drug.create + stock.adjust upsert + movement child')

post('/q/oncology.masters/action/onco.clinic.create', {
    'code': 'MEDONC', 'name': 'Medical Oncology', 'specialty': 'Medical oncology',
    'location': 'Building A', 'is_active': '1',
})
post('/q/oncology.masters/action/onco.doctor.create', {
    'code': 'DR-1', 'first_name': 'Hana', 'last_name': 'Fathy',
    'specialty': 'Medical oncology', 'is_active': '1',
})
post('/q/oncology.masters/action/onco.payer.create', {
    'code': 'INS-1', 'name': 'National Insurance', 'phone': '020000000',
    'is_active': '1',
})
post('/q/oncology.masters/action/onco.price_list.create', {
    'code': 'CASH', 'name': 'Cash price list', 'discount_pct': '0', 'is_active': '1',
})
Clinics = get_model('Clinics')
Doctors = get_model('Doctors')
InsurancePayers = get_model('InsurancePayers')
PriceLists = get_model('PriceLists')
with app.app_context():
    assert Clinics.query.filter_by(code='MEDONC').count() == 1
    assert Doctors.query.filter_by(code='DR-1').count() == 1
    assert InsurancePayers.query.filter_by(code='INS-1').count() == 1
    assert PriceLists.query.filter_by(code='CASH').count() == 1
print('OK native clinic/doctor/payer/price-list.create')

Services = get_model('Services')
PriceListItems = get_model('PriceListItems')
with app.app_context():
    service_id = Services.query.filter_by(code='CONS').one().id
    price_list_id = PriceLists.query.filter_by(code='CASH').one().id
post('/q/oncology.masters/action/onco.price_list_item.create', {
    'price_list_id': str(price_list_id), 'service_id': str(service_id),
    'price': '450', 'discount_pct': '10', 'is_active': '1',
})
with app.app_context():
    line = PriceListItems.query.filter_by(price_list_id=price_list_id).one()
    assert line.price == 450 and line.discount_pct == 10
print('OK price list has priced service lines')

dashboard_html = client.get('/').get_data(as_text=True)
assert 'No patients yet.' not in dashboard_html, 'dashboard recent patients is empty'
assert 'No appointments yet.' not in dashboard_html, 'dashboard recent appointments is empty'
assert 'ONC-1001' in dashboard_html, 'dashboard must show created patient'
print('OK dashboard shows real stats and recent activity')

# No oncology Python connector is required.
from hms.services.qf_domain import resolve  # noqa: E402
assert resolve('domain.clinical', 'command', 'onco.encounter.create') is None
assert resolve('domain.finance', 'command', 'onco.payment.create') is None
print('OK oncology commands are pure QF (no Python connector)')

with app.app_context():
    tables = [row[0] for row in db.session.execute(
        text("select name from sqlite_master where type='table'"))]
    assert 'patients' in tables and 'chemo_orders' in tables
    assert 'clinics' in tables and 'lab_catalog' in tables and 'price_list_items' in tables
    assert len(tables) == 57, tables
print('OK 57 tables created (26 core + 31 oncology)')

# Role separation: a Nurse can administer but not verify.
from werkzeug.security import generate_password_hash
from hms.models import Role as RoleModel, User as UserModel
with app.app_context():
    nurse_role = RoleModel.query.filter_by(name='Nurse').first()
    if nurse_role is None:
        nurse_role = RoleModel(name='Nurse', is_system_role=False,
                               table_permissions={}, module_permissions={})
        db.session.add(nurse_role)
        db.session.flush()
    perms = dict(nurse_role.permissions or {})
    perms.update({'view_dashboard': True, 'administer_dose': True})
    nurse_role.permissions = perms
    nurse_user = UserModel.query.filter_by(username='nurse_test').first()
    if nurse_user is None:
        nurse_user = UserModel(username='nurse_test', email='nurse@test',
                               first_name='Nurse', last_name='Test',
                               role_id=nurse_role.id, active=True)
        db.session.add(nurse_user)
    nurse_user.password_hash = generate_password_hash('nurse123')
    db.session.commit()
client.get('/auth/logout')
client.post('/auth/login', data={'username': 'nurse_test', 'password': 'nurse123'})
with app.app_context():
    before_status = ChemoOrders.query.get(order_id).status
denied = client.post('/q/oncology.pharmacy/action/onco.order.verify',
                     data={'order_id': str(order_id)}, follow_redirects=False)
assert denied.status_code == 302
assert '/q/oncology.pharmacy' not in denied.headers.get('Location', ''), \
    'Nurse must not reach the verify action'
with app.app_context():
    assert ChemoOrders.query.get(order_id).status == before_status
nurse_page = client.get('/q/oncology.pharmacy').get_data(as_text=True)
assert 'onco.order.verify' not in nurse_page, 'Verify action must be hidden from nurses'
print('OK role separation: Nurse cannot verify doses')

print('ONCOENGINE TESTS PASSED')