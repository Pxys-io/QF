"""Radiology report signing and amendment versions."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.services import qf_bend
from hms.services.qf_models import get_model

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)

Patient = get_model('Patient')
RadiologyOrder = get_model('RadiologyOrder')
RadiologyReports = get_model('RadiologyReports')


def get(path):
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
    body = response.get_data(as_text=True)
    assert 'Traceback' not in body, path
    return body


def post(path, data):
    response = client.post(path, data=data, follow_redirects=True)
    assert response.status_code == 200, (path, response.status_code)
    assert 'Traceback' not in response.get_data(as_text=True), path
    return response


post('/q/patient.list/action/patient.create', {
    'first_name': 'Radiology', 'last_name': 'Zzrad',
    'date_of_birth': '1968-07-07', 'gender': 'M',
})
with app.app_context():
    patient = Patient.query.filter_by(last_name='Zzrad').one()
    order = RadiologyOrder(
        patient_id=patient.id, modality='CT', body_part='Chest',
        status='performed', urgency='routine')
    db.session.add(order)
    db.session.commit()
    order_id = order.id
print('OK radiology order prepared')

get('/q/clinical.radiology_reports')
get('/q/clinical.radiology_reports/signed')
print('OK report queue and signed list render')

post('/q/clinical.radiology_reports/action/radiology.report.sign', {
    'radiology_id': order_id,
    'report': 'No focal consolidation. Heart size normal.',
})
with app.app_context():
    reports = RadiologyReports.query.filter_by(radiology_order_id=order_id).all()
    assert len(reports) == 1, len(reports)
    assert reports[0].version == 1 and reports[0].status == 'signed'
    order = db.session.get(RadiologyOrder, order_id)
    assert order.status == 'reported'
    assert order.report.startswith('No focal')
    assert order.reported_at is not None
print('OK report signed as version 1 and order closed')

post('/q/clinical.radiology_reports/action/radiology.report.amend', {
    'radiology_id': order_id,
    'report': 'No focal consolidation. Mild cardiomegaly.',
    'amendment_reason': 'Consultant review',
})
with app.app_context():
    reports = RadiologyReports.query.filter_by(
        radiology_order_id=order_id).order_by(RadiologyReports.version).all()
    assert [r.version for r in reports] == [1, 2]
    assert reports[1].status == 'amended'
    assert reports[1].amendment_reason == 'Consultant review'
    order = db.session.get(RadiologyOrder, order_id)
    assert 'cardiomegaly' in order.report
print('OK amendment adds version 2 and updates the order report')

before = None
with app.app_context():
    before = RadiologyReports.query.count()
post('/q/clinical.radiology_reports/action/radiology.report.sign', {
    'radiology_id': order_id, 'report': '',
})
with app.app_context():
    assert RadiologyReports.query.count() == before
assert qf_bend.check_law('report_ok', [('u32', 10)])
assert not qf_bend.check_law('report_ok', [('u32', 0)])
assert not qf_bend.check_law('report_ok', [('u32', 20001)])
print('OK Bend report law refuses empty and oversized reports')

body = get('/q/clinical.radiology_reports/signed')
assert 'v2' in body and 'Consultant review' in body
print('RADIOLOGY REPORTS TEST PASSED')
