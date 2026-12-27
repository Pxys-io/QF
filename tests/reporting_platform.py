"""Reporting platform acceptance tests (issue #2 / P1.5).

Runs on an isolated SQLite database under /tmp and proves:
* multi-section report definition rendering (KPI/chart/table/note, filters,
  totals, grouping, permissions, drill-down preserving filters);
* CSV/XLSX/PDF/print exports with filtered data only, XSS/formula safety and
  permission denial;
* durable async export jobs through the background job platform (status,
  progress, ownership, download, expiry/cleanup, audit);
* scheduled reports evaluated from cron, delivered through the notification
  framework test adapter with digest rendering and run history;
* scoped materialised caching with query hints, actor/role/tenant isolation,
  atomic upsert and invalidation on writes;
* malformed inputs never 500.
"""
from __future__ import annotations

import io
import os
import sys
import time
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
DB = Path('/tmp/qf-reporting-platform.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB) + suffix).unlink(missing_ok=True)
os.environ['DATABASE_URL'] = f'sqlite:///{DB}'
os.environ['QF_AUTO_MIGRATE'] = '0'
os.environ.setdefault('FLASK_ENV', 'testing')
sys.path.insert(0, str(ROOT))

from hms import create_app
from hms.extensions import db
from hms.models import Patient, Role, User
from werkzeug.security import generate_password_hash

app = create_app('testing')
app.config['WTF_CSRF_ENABLED'] = False
app.config['TESTING'] = True

with app.app_context():
    db.create_all()
    from hms.services.pages import sync_pages
    from hms.services.qf_models import get_model
    BackgroundJobs = get_model('BackgroundJobs')
    ExportJobs = get_model('ExportJobs')
    NotificationDeliveries = get_model('NotificationDeliveries')
    ReportCache = get_model('ReportCache')
    ReportRuns = get_model('ReportRuns')
    ReportSchedules = get_model('ReportSchedules')
    from hms.services.qf_permission_catalog import ALL_PERMISSIONS
    admin_role = Role.query.filter_by(name='Admin').first() or Role(name='Admin', is_system_role=True)
    admin_role.permissions = {name: True for name in ALL_PERMISSIONS}
    admin_role.is_db_admin = True
    db.session.add(admin_role)
    db.session.flush()
    admin = User.query.filter_by(username='admin').first()
    if not admin:
        admin = User(username='admin', email='admin@test.local', active=True,
                     first_name='Admin', last_name='User',
                     password_hash=generate_password_hash('admin123'),
                     role=admin_role)
        db.session.add(admin)
        db.session.flush()
    user_role = Role.query.filter_by(name='User').first() or Role(name='User', is_system_role=True)
    user_role.permissions = {'view_dashboard': True}
    db.session.add(user_role)
    db.session.flush()
    basic = User.query.filter_by(username='basic').first()
    if not basic:
        basic = User(username='basic', email='basic@test.local', active=True,
                     first_name='Basic', last_name='User',
                     password_hash=generate_password_hash('basic123'),
                     role=user_role)
        db.session.add(basic)
    analyst_role = Role.query.filter_by(name='Analyst').first()
    if not analyst_role:
        analyst_role = Role(name='Analyst', is_system_role=True,
                            permissions={'view_dashboard': True,
                                         'view_reports': True,
                                         'export_data': True})
        db.session.add(analyst_role)
        db.session.flush()
    analyst = User.query.filter_by(username='analyst').first()
    if not analyst:
        analyst = User(username='analyst', email='analyst@test.local',
                       active=True, first_name='Report', last_name='Analyst',
                       password_hash=generate_password_hash('analyst123'),
                       role=analyst_role)
        db.session.add(analyst)
    p1 = Patient(patient_number='RP-001', first_name='Alpha', last_name='Patient',
                 date_of_birth=date(1990, 1, 1), gender='F',
                 registration_date=datetime(2026, 1, 5, 10, 0), is_active=True)
    p2 = Patient(patient_number='RP-002', first_name='Beta', last_name='Patient',
                 date_of_birth=date(1991, 2, 2), gender='M',
                 registration_date=datetime(2026, 2, 10, 10, 0), is_active=True)
    p3 = Patient(patient_number='RP-003', first_name='<script>alert(1)</script>',
                 last_name='=1+1', date_of_birth=date(1992, 3, 3), gender='F',
                 registration_date=datetime(2026, 3, 15, 10, 0), is_active=True)
    db.session.add_all([p1, p2, p3])
    db.session.commit()
    patient_alpha_id = p1.id
    patient_beta_id = p2.id
    admin_id = admin.id
    basic_id = basic.id
    analyst_id = analyst.id
    sync_pages()
    db.session.commit()

client = app.test_client()
basic_client = app.test_client()
analyst_client = app.test_client()
assert client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'}).status_code in (200, 302)
assert basic_client.post('/auth/login', data={'username': 'basic', 'password': 'basic123'}).status_code in (200, 302)
assert analyst_client.post('/auth/login', data={'username': 'analyst', 'password': 'analyst123'}).status_code in (200, 302)


def no_trace(response):
    assert b'Traceback' not in response.data[:200000], response.data[:500]
    return response


# ---------------------------------------------------------------------------
# 1. Multi-section report definition, params, drill-down, permissions
# ---------------------------------------------------------------------------
response = no_trace(client.get(
    '/q/reports.overview/analytics?start_date=2026-01-01&end_date=2026-01-31&q=Alpha'))
assert response.status_code == 200
body = response.get_data(as_text=True)
for marker in ('Patient analytics', 'Summary', 'Patients', 'Gender breakdown',
               'Patients by gender', 'Alpha', 'Drill down'):
    assert marker in body, marker
assert 'Beta' not in body
assert 'alert(1)' not in body  # March patient filtered out
assert 'patient.workspace?' in body
assert f'patient_id={patient_alpha_id}' in body
assert 'start_date=2026-01-01' in body
assert 'end_date=2026-01-31' in body
assert 'q=Alpha' in body
assert 'gender_breakdown' not in body  # internal keys never shown
print('OK multi-section report renders KPIs/chart/table/grouping/totals and drill-down preserves filters')

# Section-level permission filtering
from hms.services.pages import resolve_report_sections
with app.test_request_context('/q/reports.overview/analytics'):
    with app.app_context():
        basic_actor = db.session.get(User, basic_id)
        view_spec = {'sections': [
            {'key': 'secret', 'type': 'note', 'text': 'SECRET',
             'permission': 'create_reports'},
            {'key': 'open', 'type': 'note', 'text': 'OPEN'},
        ]}
        data, sections = resolve_report_sections(
            view_spec, {}, {'actor': basic_actor, 'session': {}}, {}, basic_actor)
        assert [section['key'] for section in sections] == ['open']
        assert 'secret' not in data
print('OK report section permissions filter unauthorized sections')

# ---------------------------------------------------------------------------
# 2. CSV/XLSX/PDF/print exports with filters, escaping and permission denial
# ---------------------------------------------------------------------------
r = no_trace(client.get('/q/reports.overview/export/patients?format=csv&start_date=2026-01-01&end_date=2026-01-31'))
assert r.status_code == 200, r.status_code
assert 'text/csv' in r.content_type
csv_body = r.data.decode('utf-8')
assert 'Alpha' in csv_body and 'Beta' not in csv_body and 'Patient Number' in csv_body
assert 'attachment' in r.headers.get('Content-Disposition', '')

r = no_trace(client.get('/q/reports.overview/export/patients?format=xlsx&start_date=2026-01-01&end_date=2026-01-31'))
assert r.status_code == 200, r.status_code
assert 'spreadsheet' in r.content_type
assert r.data[:2] == b'PK' and len(r.data) > 1000
from openpyxl import load_workbook
wb = load_workbook(io.BytesIO(r.data))
rows = list(wb.active.iter_rows(values_only=True))
assert rows[1][0] == 'RP-001' and rows[1][1] == 'Alpha'
assert all(row[0] != 'RP-002' for row in rows[1:])

r = no_trace(client.get('/q/reports.overview/export/patients?format=pdf&start_date=2026-01-01&end_date=2026-01-31'))
assert r.status_code == 200, r.status_code
assert r.content_type == 'application/pdf'
assert r.data.startswith(b'%PDF-') and len(r.data) > 1000

r = no_trace(client.get('/q/reports.overview/export/patients?format=print&start_date=2026-03-01&end_date=2026-03-31'))
assert r.status_code == 200
assert 'text/html' in r.content_type
html_body = r.data.decode('utf-8')
assert '&lt;script&gt;' in html_body and '<script>alert(1)' not in html_body
assert '@page' in html_body and 'Patient register' in html_body

r = no_trace(client.get('/q/reports.overview/export/patients?format=csv&start_date=2026-03-01&end_date=2026-03-31'))
assert r.status_code == 200
assert "'=1+1" in r.data.decode('utf-8')
r = no_trace(client.get('/q/reports.overview/export/patients?format=xlsx&start_date=2026-03-01&end_date=2026-03-31'))
assert r.status_code == 200
wb = load_workbook(io.BytesIO(r.data))
assert list(wb.active.iter_rows(values_only=True))[1][2] == "'=1+1"

# permission denial (non-export role) and malformed input
r = no_trace(basic_client.get('/q/reports.overview/export/patients?format=csv'))
assert r.status_code in (302, 400, 403), r.status_code
r = no_trace(basic_client.get('/q/reports.overview/export/patients?format=csv',
                              headers={'Accept': 'application/json'}))
assert r.status_code == 403, r.status_code
for path in ('/q/reports.overview/export/patients?format=bogus',
             '/q/reports.overview/export/nope?format=csv',
             '/q/no.such.page/export/patients?format=csv'):
    r = no_trace(client.get(path))
    assert r.status_code in (302, 400, 404), (path, r.status_code)
r = no_trace(client.get('/q/export-jobs/999999/download'))
assert r.status_code == 404
print('OK CSV/XLSX/PDF/print exports are valid, filtered, escaped and permission-gated')

# ---------------------------------------------------------------------------
# 3. Async export jobs through the job platform: status/download/expiry/audit
# ---------------------------------------------------------------------------
r = no_trace(client.get('/q/reports.overview/export/patients?format=csv&async=1&start_date=2026-01-01&end_date=2026-01-31'))
assert r.status_code == 200
payload = r.get_json()
assert payload['ok'] is True
job_id = payload['job']['id']
body = None
for _ in range(80):
    r = no_trace(client.get(f'/q/api/query/reports.export_job?job_id={job_id}'))
    assert r.status_code == 200, (r.status_code, r.data[:300])
    body = r.get_json()
    if body['status'] in ('completed', 'failed', 'dead_letter'):
        break
    time.sleep(0.1)
assert body and body['status'] == 'completed', body
assert body['progress'] == 100 and body['row_count'] == 1 and body['download_url']
for status_url in (f'/q/export-jobs/{job_id}', f'/q/jobs/{job_id}'):
    r = no_trace(client.get(status_url))
    assert r.status_code == 200 and r.get_json()['job']['status'] == 'completed', status_url
with app.app_context():
    export_row = db.session.get(ExportJobs, job_id)
    assert export_row.status == 'completed' and export_row.background_job_id
    bg = db.session.get(BackgroundJobs, export_row.background_job_id)
    assert bg.kind == 'report.export' and bg.status == 'completed'
    from hms.services.qf_models import get_model
    AuditLog = get_model('AuditLog')
    actions = [(row.table_name, row.record_id, row.action)
               for row in AuditLog.query.filter_by(table_name='export_jobs').all()]
    assert ('export_jobs', job_id, 'CREATE') in actions
    assert ('export_jobs', job_id, 'UPDATE') in actions
r = no_trace(client.get(f'/q/export-jobs/{job_id}/download'))
assert r.status_code == 200
assert 'Alpha' in r.data.decode('utf-8') and 'Beta' not in r.data.decode('utf-8')
assert 'attachment' in r.headers.get('Content-Disposition', '')
with app.app_context():
    from hms.services.qf_models import get_model
    AuditLog = get_model('AuditLog')
    assert AuditLog.query.filter_by(table_name='export_jobs', record_id=job_id,
                                    action='DOWNLOAD').count() >= 1

# IDOR: basic user and non-owner analyst cannot poll/download admin job
for denied in (basic_client, analyst_client):
    r = no_trace(denied.get(f'/q/api/query/reports.export_job?job_id={job_id}'))
    assert r.status_code in (403, 404), r.status_code
    for status_url in (f'/q/export-jobs/{job_id}', f'/q/jobs/{job_id}'):
        r = no_trace(denied.get(status_url))
        assert r.status_code in (403, 404), (status_url, r.status_code)
    for download_url in (f'/q/export-jobs/{job_id}/download',
                         f'/q/jobs/{job_id}/download'):
        r = no_trace(denied.get(download_url))
        assert r.status_code in (403, 404), (download_url, r.status_code)
        assert b'Alpha' not in r.data

# missing file and expiry + cleanup
with app.app_context():
    row = db.session.get(ExportJobs, job_id)
    row.file_path = str(DB) + '.missing'
    db.session.commit()
r = no_trace(client.get(f'/q/export-jobs/{job_id}/download'))
assert r.status_code == 404
with app.app_context():
    from hms.services.reporting import cleanup_expired_jobs
    row = db.session.get(ExportJobs, job_id)
    # restore a real artifact to prove cleanup removes it
    import pathlib
    artifact = pathlib.Path(row.file_path)
    artifact.with_name(artifact.name + '.tmp').write_text('x')
    # create a fresh completed job file via the API would be slower; use current row path
    row.file_path = str(artifact.with_name(artifact.name + '.tmp'))
    row.expires_at = datetime.utcnow() - timedelta(hours=1)
    db.session.commit()
    stale_path = pathlib.Path(row.file_path)
    assert stale_path.exists()
    cleaned = cleanup_expired_jobs()
    assert cleaned >= 1
    assert not stale_path.exists()
    assert db.session.get(ExportJobs, job_id).status == 'expired'
r = no_trace(client.get(f'/q/export-jobs/{job_id}/download'))
assert r.status_code == 404

# malformed iterations
for path in ('/q/api/query/reports.export_job?job_id=abc',
             '/q/api/query/reports.export_job?job_id=999999',
             '/q/api/query/reports.export_job',
             '/q/export-jobs/abc/download',
             '/q/reporting/run-due'):
    r = no_trace(client.get(path) if not path.endswith('run-due') else client.post(path, json=['bad']))
    assert r.status_code != 500, (path, r.status_code)
print('OK async export job lifecycle, ownership, expiry/cleanup and audit')

# ---------------------------------------------------------------------------
# 4. Scheduled reports: cron, digest via notification test adapter, history
# ---------------------------------------------------------------------------
r = no_trace(client.post('/q/reports.exports/action/schedule.create', data={
    'name': 'Daily patients', 'page_key': 'reports.overview',
    'export_key': 'patients', 'format': 'csv', 'cron': '0 6 * * *',
    'recipients': 'ops@test.local, admin@test.local', 'enabled': 'y',
    'params': '{"start_date": "2026-01-01", "end_date": "2026-01-31"}',
}, follow_redirects=False))
assert r.status_code == 302, r.status_code
with app.app_context():
    schedule = ReportSchedules.query.filter_by(name='Daily patients').one()
    schedule_id = schedule.id
    assert schedule.recipients == ['ops@test.local', 'admin@test.local']
    assert schedule.enabled is True and schedule.next_run_at

# invalid schedule/cron -> friendly error, no row, no 500
for bad in (
    {'name': 'Bad cron', 'page_key': 'reports.overview', 'export_key': 'patients',
     'format': 'csv', 'cron': 'not a cron', 'recipients': 'x@test.local'},
    {'name': 'Bad export', 'page_key': 'reports.overview', 'export_key': 'nope',
     'format': 'csv', 'cron': '* * * * *', 'recipients': 'x@test.local'},
    {'name': 'No recipients', 'page_key': 'reports.overview', 'export_key': 'patients',
     'format': 'csv', 'cron': '* * * * *', 'recipients': ''},
):
    r = no_trace(client.post('/q/reports.exports/action/schedule.create', data=bad,
                             follow_redirects=True))
    assert r.status_code in (200, 302), (bad['name'], r.status_code)
with app.app_context():
    assert ReportSchedules.query.filter_by(name='Bad cron').count() == 0
    assert ReportSchedules.query.filter_by(name='Bad export').count() == 0
    assert ReportSchedules.query.filter_by(name='No recipients').count() == 0

r = no_trace(client.post('/q/reports.exports/action/report.run_due', data={
    'adapter': 'test', 'now': '2026-06-01T06:00:00',
}, follow_redirects=False))
assert r.status_code == 302, r.status_code
with app.app_context():
    runs = ReportRuns.query.filter_by(schedule_id=schedule_id).order_by(ReportRuns.id).all()
    assert len(runs) == 3, [(x.id, x.status, x.recipient) for x in runs]
    parent, *deliveries = runs
    assert parent.status == 'completed' and parent.job_id
    assert len(deliveries) == 2
    assert {row.recipient for row in deliveries} == {'ops@test.local', 'admin@test.local'}
    assert all(row.delivery_status == 'sent' and row.adapter == 'test' for row in deliveries)
    assert all(row.notification_id and row.sent_at is not None for row in deliveries)
    notifications = NotificationDeliveries.query.filter_by(related_table='report_schedules',
                                                           related_id=schedule_id).all()
    assert len(notifications) == 2
    for note in notifications:
        assert note.status == 'sent' and note.sent_at is not None
        assert note.subject == 'Report: Daily patients'
        assert 'Alpha' in note.body and 'Beta' not in note.body
        assert note.attachment_filename and note.attachment_path
        assert 'Patient' in note.body
    schedule = db.session.get(ReportSchedules, schedule_id)
    assert schedule.last_run_at is not None
    assert schedule.next_run_at > schedule.last_run_at
    # duplicate same-minute invocation does not duplicate runs
    from hms.services.reporting import run_due_schedules
    assert run_due_schedules(now=datetime(2026, 6, 1, 6, 0), adapter='test') == []
    # disable so later failure test controls the due set
    schedule.enabled = False
    db.session.commit()
    schedule_count_before = len(NotificationDeliveries.query.all())

# failed scheduled export creates failed run history but NO delivery entries
with app.app_context():
    bad_schedule = ReportSchedules(
        name='Permission lost', page_key='reports.overview', export_key='patients',
        format='csv', params={}, cron='* * * * *',
        recipients=['ops@test.local'], enabled=True, created_by=basic_id,
        created_at=datetime.utcnow(), next_run_at=datetime(2026, 6, 1, 6, 1))
    disabled_schedule = ReportSchedules(
        name='Disabled', page_key='reports.overview', export_key='patients',
        format='csv', params={}, cron='* * * * *',
        recipients=['ops@test.local'], enabled=False, created_by=admin_id,
        created_at=datetime.utcnow())
    db.session.add_all([bad_schedule, disabled_schedule])
    db.session.commit()
    bad_schedule_id = bad_schedule.id
    disabled_schedule_id = disabled_schedule.id
from hms.services.reporting import run_due_schedules
with app.app_context():
    results = run_due_schedules(now=datetime(2026, 6, 1, 6, 1), adapter='test')
assert len(results) == 1 and results[0]['schedule_id'] == bad_schedule_id, results
assert results[0]['status'] == 'failed', results
with app.app_context():
    bad_runs = ReportRuns.query.filter_by(schedule_id=bad_schedule_id).all()
    assert len(bad_runs) == 1
    assert bad_runs[0].status == 'failed' and bad_runs[0].delivery_status is None
    assert bad_runs[0].recipient is None
    assert len(NotificationDeliveries.query.all()) == schedule_count_before
    assert ReportRuns.query.filter_by(schedule_id=disabled_schedule_id).count() == 0
    bad_job = db.session.get(ExportJobs, bad_runs[0].job_id)
    assert bad_job.status == 'failed'

# malformed run_due input and non-admin denial
r = no_trace(client.post('/q/reports.exports/action/report.run_due', data={
    'now': 'not-a-date', 'adapter': 'test'}, follow_redirects=True))
assert r.status_code in (200, 302)
r = no_trace(client.post('/q/reports.exports/action/report.run_due', data={
    'adapter': 'bogus'}, follow_redirects=True))
assert r.status_code in (200, 302)
with app.app_context():
    schedules_before = ReportSchedules.query.count()
    runs_before = ReportRuns.query.count()
r = no_trace(basic_client.post('/q/reports.exports/action/schedule.create', data={
    'name': 'Hacked', 'page_key': 'reports.overview', 'export_key': 'patients',
    'format': 'csv', 'cron': '* * * * *', 'recipients': 'x@test.local'}))
assert r.status_code in (200, 302, 403)
for path in ('/q/api/query/reports.schedules', '/q/api/query/reports.runs',
             '/q/api/query/reports.export_jobs'):
    r = no_trace(basic_client.get(path))
    assert r.status_code in (403, 404), (path, r.status_code)
with app.app_context():
    assert ReportSchedules.query.count() == schedules_before
    assert ReportRuns.query.count() == runs_before
print('OK scheduled reports evaluate cron, deliver digests via test adapter and record history')

# ---------------------------------------------------------------------------
# 5. Cache: query hints, scope, upsert, invalidation on writes and command
# ---------------------------------------------------------------------------
from hms.services.reporting import cache_get, cache_set, invalidate_cache, cached_query_rows
r1 = no_trace(client.get('/q/api/query/reports.analytics.patients?start_date=2000-01-01&end_date=2099-12-31'))
assert r1.status_code == 200
rows1 = r1.get_json()
assert isinstance(rows1, list) and len(rows1) == 3
with app.app_context():
    cached = ReportCache.query.filter_by(cache_name='reports.analytics.patients').all()
    assert len(cached) >= 1
    assert 'roles:Admin' in cached[0].scope and 'user:' in cached[0].scope
# qf write invalidates materialised cache
r = no_trace(client.post('/q/patient.list/action/patient.create', data={
    'first_name': 'Cache', 'last_name': 'Invalidated',
    'date_of_birth': '1995-05-05', 'gender': 'F'}, follow_redirects=True))
assert r.status_code == 200
r2 = no_trace(client.get('/q/api/query/reports.analytics.patients?start_date=2000-01-01&end_date=2099-12-31'))
assert r2.status_code == 200
assert len(r2.get_json()) == len(rows1) + 1
# invalidation endpoint/action via QF command + audit
with app.app_context():
    admin_actor = db.session.get(User, admin_id)
    basic_actor = db.session.get(User, basic_id)
    cache_set('probe-cache', {'rows': [{'x': 1}]}, {'a': 1}, actor=admin_actor, ttl_seconds=300)
    assert cache_get('probe-cache', {'a': 1}, actor=admin_actor)['rows'][0]['x'] == 1
    assert cache_get('probe-cache', {'a': 1}, actor=basic_actor) is None
    other_tenant = SimpleNamespace(id=admin_id, role=admin_actor.role, tenant_id=77)
    assert cache_get('probe-cache', {'a': 1}, actor=other_tenant) is None
    cache_set('probe-cache', {'rows': [{'x': 2}]}, {'a': 1}, actor=admin_actor, ttl_seconds=300)
    assert cache_get('probe-cache', {'a': 1}, actor=admin_actor)['rows'][0]['x'] == 2
    assert ReportCache.query.filter_by(cache_name='probe-cache').count() == 1
    # expiry
    row = ReportCache.query.filter_by(cache_name='probe-cache').one()
    row.expires_at = datetime.utcnow() - timedelta(seconds=1)
    db.session.commit()
    assert cache_get('probe-cache', {'a': 1}, actor=admin_actor) is None
    cache_set('probe-cache', {'rows': [{'x': 3}]}, {'a': 1}, actor=admin_actor, ttl_seconds=300)
r = no_trace(client.post('/q/reports.exports/action/report.cache.invalidate',
                         data={}, follow_redirects=False))
assert r.status_code == 302
with app.app_context():
    admin_actor = db.session.get(User, admin_id)
    assert cache_get('probe-cache', {'a': 1}, actor=admin_actor) is None
    from hms.services.qf_models import get_model
    AuditLog = get_model('AuditLog')
    assert AuditLog.query.filter_by(action='INVALIDATE').count() >= 1
# basic user cannot invalidate cache
with app.app_context():
    admin_actor = db.session.get(User, admin_id)
    cache_set('probe-cache-2', {'x': 1}, {}, actor=admin_actor, ttl_seconds=300)
r = no_trace(basic_client.post('/q/reports.exports/action/report.cache.invalidate', data={}))
assert r.status_code in (200, 302, 403)
with app.app_context():
    admin_actor = db.session.get(User, admin_id)
    assert cache_get('probe-cache-2', {}, actor=admin_actor) is not None
# export cache_ttl uses cache path and respects invalidation
r = no_trace(client.get('/q/reports.overview/export/patients?format=csv&start_date=2026-01-01&end_date=2026-01-31'))
assert r.status_code == 200
with app.app_context():
    assert ReportCache.query.filter_by(cache_name='export:reports.overview:patients').count() >= 1
print('OK scoped caching, query hints, upsert, expiry and invalidation on writes')

# ---------------------------------------------------------------------------
# 6. Malformed inputs never 500
# ---------------------------------------------------------------------------
for path in ('/q/reports.exports', '/q/reports.exports/schedules',
             '/q/reports.exports/runs', '/q/reports.exports/deliveries',
             '/q/reports.overview/analytics?start_date=not-a-date',
             '/q/reports.overview/analytics?end_date=not-a-date'):
    r = no_trace(client.get(path))
    assert r.status_code in (200, 302, 400), (path, r.status_code)
r = no_trace(client.post('/q/reports.exports/action/schedule.create', data={
    'name': '', 'page_key': '', 'export_key': '', 'cron': '',
    'recipients': ''}))
assert r.status_code in (200, 302, 400)
print('OK malformed reporting inputs resolve without 500s')

print('ALL REPORTING PLATFORM TESTS OK')
