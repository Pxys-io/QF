"""Reporting platform primitives: exports, async jobs, schedules, cache."""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import ReportJob, ScheduledReport, ReportRun, ReportDelivery, ReportCache
app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=True)

# export formats
for fmt in ('csv', 'xlsx', 'json', 'pdf', 'print'):
    r = client.get(f'/q/reports.overview/export/patients?format={fmt}')
    assert r.status_code == 200, (fmt, r.status_code)
    assert len(r.data) > 0
print('OK export formats')

# async job
r = client.get('/q/reports.overview/export/patients?async=1&format=csv')
assert r.status_code == 200
job_id = r.get_json()['job_id']
for _ in range(50):
    time.sleep(0.1)
    r = client.get(f'/q/jobs/{job_id}')
    d = r.get_json()
    if d['status'] in ('completed', 'failed'):
        break
assert d['status'] == 'completed', d
r = client.get(f'/q/jobs/{job_id}/download')
assert r.status_code == 200
print('OK async job flow')

# scheduled report
r = client.post('/q/schedules', data={'name': 't', 'page_key': 'reports.overview',
               'export_key': 'patients', 'cron': '* * * * *', 'format': 'csv',
               'recipients': 'a@b.com', 'run_now': '1'})
assert r.status_code == 200
sid = r.get_json()['id']
r = client.get('/q/report-runs')
assert r.status_code == 200
assert len(r.get_json()) >= 1
with app.app_context():
    assert ReportDelivery.query.count() >= 1
print('OK scheduled report')

# cache
with app.app_context():
    from hms.services.reporting import cache_result, get_cached, invalidate_cache
    cache_result('p', 'q', {'x': 1}, {'ok': True})
    assert get_cached('p', 'q', {'x': 1}) == {'ok': True}
    assert invalidate_cache(page_key='p') >= 1
    assert get_cached('p', 'q', {'x': 1}) is None
print('OK cache invalidation')

# permission denial: anonymous
anon = app.test_client()
r = anon.get('/q/reports.overview/export/patients')
assert r.status_code in (302, 401, 403)
print('OK permission denial')

print('REPORTING PLATFORM TESTS PASSED')
