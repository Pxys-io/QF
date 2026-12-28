"""Reporting platform regressions (issue #2).

Covers: multi-section report rendering, CSV/XLSX/PDF/print exports,
async export jobs with status/download, scheduled report delivery (test adapter)
with run history, permission denial, and cache invalidation.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('QF_AUTO_MIGRATE', '0')

from app import app
from hms.extensions import db
from hms.services.qf_models import get_model

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
login = client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
                    follow_redirects=True)
assert login.status_code == 200

# --- existing CSV export still works (backward compat) ---
r = client.get('/q/reports.overview/export/kpis')
assert r.status_code == 200
assert 'text/csv' in r.mimetype
assert b'Metric,Value' in r.data
print('OK CSV export backward compat')

# --- filtered export respects params ---
r = client.get('/q/reports.overview/export/appointments?start_date=2000-01-01&end_date=2000-01-02')
assert r.status_code == 200
assert 'text/csv' in r.mimetype
# filtered to a range with no appointments -> header only
lines = [l for l in r.data.decode().strip().splitlines() if l.strip()]
assert len(lines) == 1
print('OK CSV export respects filters')

# --- XLSX/PDF/print exports ---
r = client.get('/q/reports.overview/export/kpis?format=xlsx')
assert r.status_code == 200
assert 'spreadsheetml' in r.mimetype
assert len(r.data) > 500
assert r.data[:2] == b'PK'
print('OK XLSX export')

r = client.get('/q/reports.overview/export/kpis?format=pdf')
assert r.status_code == 200
assert r.mimetype == 'application/pdf'
assert r.data[:4] == b'%PDF'
assert len(r.data) > 500
print('OK PDF export')

r = client.get('/q/reports.overview/export/kpis?format=print')
assert r.status_code == 200
assert 'text/html' in r.mimetype
body = r.data.decode()
assert 'Print / Save PDF' in body
assert '<table' in body.lower()
print('OK print/HTML export')

# --- async export job flow ---
r = client.get('/q/reports.overview/export/kpis?format=csv&async=1',
               headers={'Accept': 'application/json', 'X-Requested-With': 'fetch'})
assert r.status_code == 202
job = r.get_json()
job_id = job['job_id']
assert job['status'] in ('queued', 'running', 'succeeded')
print('OK async export enqueued', job_id)

from hms.services.qf_jobs import run_next_job, get_job
with app.app_context():
    res = run_next_job(kind='report.export')
    assert res and res['status'] == 'succeeded'
    j = get_job(job_id)
    assert j.status == 'succeeded'
    assert j.file_path and os.path.exists(j.file_path)
    assert j.size_bytes > 0
    assert j.filename.endswith('.csv')
    print('OK async job executed', j.size_bytes)

r = client.get(f'/q/api/jobs/{job_id}')
assert r.status_code == 200
data = r.get_json()
assert data['status'] == 'succeeded'
assert data['download_url'].endswith(f'/q/api/jobs/{job_id}/download')

r = client.get(f'/q/api/jobs/{job_id}/download')
assert r.status_code == 200
assert len(r.data) > 10
assert 'text/csv' in r.mimetype
print('OK async job status/download')

# --- missing job 404 ---
r = client.get('/q/api/jobs/999999')
assert r.status_code == 404
print('OK missing job 404')

# --- permission denial (unauthenticated) ---
anon = app.test_client()
r = anon.get('/q/reports.overview/export/kpis')
assert r.status_code in (302, 401, 403)
r = anon.get(f'/q/api/jobs/{job_id}')
assert r.status_code in (302, 401, 403)
print('OK unauthenticated export/job denied')

# --- schedule create, run, delivery + run history ---
r = client.post('/q/reports.overview/action/report.schedule.create', data={
    'name': 'Daily KPI',
    'page_key': 'reports.overview',
    'export_key': 'kpis',
    'format': 'csv',
    'cron': '@daily',
    'recipients': 'ops@example.com,finance@example.com',
    'channel': 'email',
    'enabled': '1',
}, follow_redirects=True)
assert r.status_code == 200
assert 'Traceback' not in r.get_data(as_text=True)
print('OK schedule create action')

with app.app_context():
    Schedule = get_model('QfReportSchedules')
    Run = get_model('QfReportRuns')
    Delivery = get_model('QfReportDeliveries')
    sched = Schedule.query.filter_by(name='Daily KPI').first()
    assert sched is not None
    assert sched.cron == '@daily'
    sched.next_run_at = None
    db.session.commit()
    from hms.services.qf_jobs import run_due_schedules
    results = run_due_schedules(actor_id=1, inline=True)
    assert len(results) >= 1
    assert results[0]['status'] in ('delivered', 'succeeded')
    runs = Run.query.filter_by(schedule_id=sched.id).all()
    assert len(runs) >= 1
    run = runs[-1]
    assert run.status in ('delivered', 'succeeded')
    assert run.delivery_status in ('sent', 'none')
    deliveries = Delivery.query.filter_by(run_id=run.id).all()
    assert len(deliveries) == 2
    assert {d.recipient for d in deliveries} == {'ops@example.com', 'finance@example.com'}
    assert all(d.status == 'sent' for d in deliveries)
    assert all(d.channel == 'email' for d in deliveries)
    print('OK schedule run history + test adapter deliveries')

# --- report schedules/runs/jobs tabs render ---
for tab in ['schedules', 'runs', 'jobs']:
    r = client.get(f'/q/reports.overview/{tab}')
    assert r.status_code == 200
    assert 'Traceback' not in r.get_data(as_text=True)
print('OK schedule/run/job tabs render')

# --- multi-section report renders (metrics + chart + tables + drill-down) ---
r = client.get('/q/reports.overview/appointments?start_date=2026-01-01&end_date=2026-12-31')
assert r.status_code == 200
body = r.get_data(as_text=True)
assert 'Traceback' not in body
assert 'Daily counts' in body
assert 'By status' in body
assert 'By type' in body
assert 'qf-report-chart' in body
assert 'clinical.appointments' in body
print('OK multi-section report with chart/drill-down renders')

# --- cache invalidation command ---
r = client.post('/q/reports.overview/action/report.cache.clear', data={},
                follow_redirects=False)
# action may not be exposed as page action; test command directly
with app.app_context():
    from hms.services.qf_jobs import _model
    Cache = _model('QfReportCache')
    # insert a dummy cache row
    from datetime import datetime, timedelta
    Cache.query.delete()
    db.session.add(Cache(cache_key='test', query_name='reports.kpis',
                         params_hash='x', payload={'ok': True},
                         created_at=datetime.utcnow(),
                         expires_at=datetime.utcnow() + timedelta(seconds=300)))
    db.session.commit()
    assert Cache.query.count() == 1
    from hms.capabilities.registry import run_command
    res = run_command('report.cache.clear', {'actor': None}, {})
    assert res['count'] >= 1
    assert Cache.query.count() == 0
print('OK cache invalidation')

print('REPORTING PLATFORM TESTS PASSED')
