"""Reporting platform regressions for issue #2.

Covers multi-format export, async jobs, scheduled digests, permission denial
and cache invalidation through the generic Qrokflow export routes.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault('DATABASE_URL', f'sqlite:///{ROOT / "instance" / "test-suite.db"}')
os.environ.setdefault('TZ', 'UTC')

from app import create_app  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

app = create_app()
app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()


def login(username, password):
    return client.post('/auth/login', data={'username': username,
                                           'password': password})


assert login('admin', 'admin123').status_code == 302

# 1. Multi-format exports produce valid, non-empty files.
for fmt, mime_fragment in (('csv', 'text/csv'),
                           ('xlsx', 'spreadsheetml'),
                           ('json', 'application/json'),
                           ('pdf', 'application/pdf'),
                           ('print', 'text/html')):
    response = client.get(f'/q/reports.overview/export/patients?format={fmt}')
    assert response.status_code == 200, (fmt, response.status_code)
    assert mime_fragment in response.mimetype, (fmt, response.mimetype)
    assert len(response.data) > 0, fmt
print('OK multi-format exports (CSV/XLSX/JSON/PDF/print)')

# 2. Async export job flow.
response = client.get('/q/reports.overview/export/patients?async=1&format=xlsx')
assert response.status_code == 200
payload = response.get_json()
assert payload['job_id'] and payload['status'] in ('queued', 'running', 'completed')
job_id = payload['job_id']
for _ in range(50):
    status = client.get(f'/q/jobs/{job_id}').get_json()
    if status['status'] in ('completed', 'failed'):
        break
    time.sleep(0.1)
assert status['status'] == 'completed', status
assert status['size_bytes'] and status['size_bytes'] > 0
download = client.get(f'/q/jobs/{job_id}/download')
assert download.status_code == 200
assert 'spreadsheetml' in download.mimetype
print('OK async export job flow + download')

# 3. Scheduled report creates delivery entries.
response = client.post('/q/schedules', data={
    'page_key': 'reports.overview', 'export_key': 'patients',
    'recipients': 'a@example.com,b@example.com', 'format': 'csv',
})
assert response.status_code == 200
schedule_id = response.get_json()['schedule_id']
response = client.get(f'/q/schedules/{schedule_id}/run')
assert response.status_code == 200
run_job_id = response.get_json()['job_id']
for _ in range(50):
    status = client.get(f'/q/jobs/{run_job_id}').get_json()
    if status['status'] in ('completed', 'failed'):
        break
    time.sleep(0.1)
assert status['status'] == 'completed', status
with app.app_context():
    from hms.services.qf_models import get_model
    Delivery = get_model('ReportDelivery')
    assert Delivery.query.filter_by(schedule_id=schedule_id).count() == 2
print('OK scheduled report run + delivery entries')

# 4. Permission denial.
with app.app_context():
    from hms.extensions import db
    from hms.models import User, Role
    role = Role.query.filter_by(name='NoExportRole').first()
    if role is None:
        role = Role(name='NoExportRole', permissions={})
        db.session.add(role)
        db.session.commit()
    user = User.query.filter_by(username='noexport').first()
    if user is None:
        user = User(username='noexport', email='noexport@example.com',
                    password_hash=generate_password_hash('secret'),
                    first_name='No', last_name='Export', role_id=role.id, active=True)
        db.session.add(user)
        db.session.commit()

client.get('/auth/logout')
assert login('noexport', 'secret').status_code == 302
denied = client.get('/q/reports.overview/export/billing')
assert denied.status_code in (302, 403), denied.status_code
denied_async = client.get('/q/reports.overview/export/billing?async=1')
assert denied_async.status_code in (403, 302), denied_async.status_code
client.get('/auth/logout')
login('admin', 'admin123')
print('OK permission denial')

# 5. Cache invalidation.
with app.app_context():
    from hms.services import reporting as report_service
    report_service.cache_set('qf-report-test-cache', {'x': 1}, ttl_seconds=60,
                            page_key='reports.overview', export_key='patients')
    assert report_service.cache_get('qf-report-test-cache') == {'x': 1}
    invalidated = report_service.invalidate_report_cache(page_key='reports.overview')
    assert invalidated >= 1
    assert report_service.cache_get('qf-report-test-cache') is None
print('OK cache invalidation')

print('ALL REPORTING CHECKS PASSED')