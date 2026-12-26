"""Equipment register and maintenance logging."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.services import qf_bend
from hms.services.qf_models import get_model

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)

Asset = get_model('EquipmentAssets')
Maintenance = get_model('EquipmentMaintenance')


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


get('/q/operations.equipment')
get('/q/operations.equipment/due')
print('OK equipment register and service-due board render')

post('/q/operations.equipment/action/equipment.asset.save', {
    'asset_tag': 'EQ-1001', 'name': 'Patient monitor',
    'category': 'monitor', 'manufacturer': 'Mindray', 'model': 'uMEC12',
    'serial_number': 'SN-77881', 'location': 'ICU bay 2',
    'status': 'in_service', 'next_maintenance_date': '2026-12-20',
})
post('/q/operations.equipment/action/equipment.asset.save', {
    'asset_tag': 'EQ-1001', 'name': 'Patient monitor',
    'category': 'monitor', 'manufacturer': 'Mindray', 'model': 'uMEC12',
    'serial_number': 'SN-77881', 'location': 'ICU bay 3',
    'status': 'in_service', 'next_maintenance_date': '2026-12-20',
})
with app.app_context():
    assets = Asset.query.filter_by(asset_tag='EQ-1001').all()
    assert len(assets) == 1, len(assets)
    asset_id = assets[0].id
    assert assets[0].location == 'ICU bay 3'
print('OK asset upserts by tag and keeps one row')

post('/q/operations.equipment/action/equipment.maintenance.log', {
    'asset_id': asset_id, 'maintenance_type': 'preventive',
    'cost': '150', 'next_due_date': '2027-06-20',
    'findings': 'Battery replaced, calibration passed.',
})
with app.app_context():
    entries = Maintenance.query.filter_by(asset_id=asset_id).all()
    assert len(entries) == 1, len(entries)
    assert entries[0].findings.startswith('Battery')
    asset = Asset.query.get(asset_id)
    assert asset.next_maintenance_date.isoformat() == '2027-06-20'
print('OK maintenance log schedules the next service in one submit')

before = None
with app.app_context():
    before = Maintenance.query.count()
post('/q/operations.equipment/action/equipment.maintenance.log', {
    'asset_id': asset_id, 'maintenance_type': 'corrective',
    'cost': '2000000', 'findings': 'Impossible cost',
})
with app.app_context():
    assert Maintenance.query.count() == before
assert qf_bend.check_law('equipment_ok', [('u32', 150)])
assert not qf_bend.check_law('equipment_ok', [('u32', 1000001)])
print('OK Bend equipment law refuses an impossible cost')

body = get(f'/q/operations.equipment/asset?asset_id={asset_id}')
assert 'EQ-1001' in body and 'Battery replaced' in body
print('EQUIPMENT TEST PASSED')
