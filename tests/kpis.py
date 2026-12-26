"""KPI reporting and DHIS2-ready export regressions (WF-20)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import Billing, Patient, User
from datetime import date

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)


def post(path, data):
    response = client.post(path, data=data, follow_redirects=True)
    assert response.status_code == 200, (path, response.status_code)
    assert 'Traceback' not in response.get_data(as_text=True), path
    return response


def get(path):
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
    assert 'Traceback' not in response.get_data(as_text=True), path
    return response.get_data(as_text=True)


with app.app_context():
    patient = Patient.query.filter_by(last_name='KpCase').first()
    if patient:
        patient.is_active = False
        db.session.commit()
post('/q/patient.list/action/patient.create', {
    'first_name': 'Kpi', 'last_name': 'KpCase',
    'date_of_birth': '1989-05-06', 'gender': 'F',
})
with app.app_context():
    patient_id = Patient.query.filter_by(last_name='KpCase').one().id
    doctor_id = User.query.first().id

post('/q/clinical.appointments/action/appointment.create', {
    'patient_id': patient_id, 'doctor_id': doctor_id,
    'appointment_date': date.today().isoformat(), 'appointment_time': '10:30',
    'duration_minutes': '30', 'appointment_type': 'consultation',
})
post('/q/clinical.records/action/medical_record.create', {
    'patient_id': patient_id, 'chief_complaint': 'KPI encounter',
    'medication_name[]': ['Paracetamol'], 'medication_quantity[]': ['5'],
})
post('/q/clinical.labs/action/lab.create', {
    'patient_id': patient_id, 'test_type': 'CBC',
})
post('/q/financial.billing/action/billing.invoice.create', {
    'patient_id': patient_id, 'invoice_date': date.today().isoformat(),
    'service_name[]': ['Consultation'], 'service_amount[]': ['120'],
    'service_quantity[]': ['1'],
})
with app.app_context():
    bill_id = (Billing.query.filter_by(patient_id=patient_id)
               .order_by(Billing.id.desc()).first().id)
post('/q/financial.billing/action/billing.invoice.payment', {
    'bill_id': bill_id, 'payment_amount': '120', 'payment_method': 'cash',
})

for period in ('month', 'quarter', 'year', 'custom'):
    url = f'/q/api/query/reports.kpis?period={period}'
    if period == 'custom':
        today = date.today().isoformat()
        url += f'&start={today}&end={today}'
    data = client.get(url).get_json()
    assert data['new_patients'] >= 1, period
    assert data['outpatient_visits'] >= 1, period
    assert data['laboratory_orders'] >= 1, period
    assert data['revenue_billed'] >= 120, period
    assert data['revenue_collected'] >= 120, period
    assert 'bed_occupancy' in data
    assert data['period_start'] and data['period_end']
print('OK KPI metrics compute for month, quarter, year and custom periods')

body = get('/q/reports.overview/kpis')
assert 'new patients' in body.lower()
assert 'revenue collected' in body.lower()
assert 'collections by method' in body.lower()
print('OK KPI report page renders metric cards and service tables')

response = client.get('/q/reports.overview/export/kpis')
assert response.status_code == 200
assert response.mimetype == 'text/csv'
assert b'Metric,Value' in response.data
assert b'New Patients' in response.data
print('OK DHIS2-ready KPI CSV export')

print('KPI TESTS PASSED')
