"""Tenant usage metering, quotas and billing hooks (P1.26, issue #62).

Self-contained: resets its own isolated DB, then exercises the metering
service and the HTTP paths it is wired into (page render, query API, page
actions, uploads, exports, admin metering page).

Run: .venv/bin/python tests/metering.py
"""
import io
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = Path('/tmp/qf-metering.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB) + suffix).unlink(missing_ok=True)

ENV = {**os.environ,
       'DATABASE_URL': f'sqlite:///{DB}',
       'QF_AUTO_MIGRATE': '0'}
os.environ.update(ENV)
subprocess.run([sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
               cwd=ROOT, env=ENV, check=True, capture_output=True)

sys.path.insert(0, str(ROOT))
from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.services import qf_metering as metering  # noqa: E402
from hms.services.qf_models import get_model  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
resp = client.post('/auth/login', data={'username': 'admin',
                                        'password': 'admin123'},
                   follow_redirects=False)
assert resp.status_code == 302, resp.status_code

UsageEvent = get_model('UsageEvents')
UsageCounter = get_model('UsageCounters')
Assignment = get_model('UsagePlanAssignments')
BillingRecord = get_model('BillingRecords')
assert all([UsageEvent, UsageCounter, Assignment, BillingRecord]), \
    'metering tables must be generated from qf/db/tables/platform.yaml'


def get(path):
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
    body = response.get_data(as_text=True)
    assert 'Traceback' not in body, path
    return body


def set_counter(tenant, metric, period, quantity):
    bucket = metering._bucket_start(period, metering._now())
    row = (UsageCounter.query
           .filter_by(tenant_key=tenant, metric=metric, period=period,
                      bucket_start=bucket).first())
    if row is None:
        row = UsageCounter(tenant_key=tenant, metric=metric, period=period,
                           bucket_start=bucket, quantity=Decimal(str(quantity)))
        db.session.add(row)
    else:
        row.quantity = Decimal(str(quantity))
    db.session.commit()


def set_session_tenant(tenant):
    with client.session_transaction() as sess:
        if tenant is None:
            sess.pop('tenant_key', None)
        else:
            sess['tenant_key'] = tenant


# --- Recording, counters, tenant isolation ---------------------------------
with app.app_context():
    assert metering.metering_enabled() is True  # shipped qf/plans.yaml
    metering.record_event(tenant_key='acme', metric='api_requests', quantity=3)
    metering.record_event(tenant_key='acme', metric='api_requests', quantity=2)
    metering.record_event(tenant_key='globex', metric='api_requests', quantity=7)
    db.session.commit()
    assert metering.counter_value('acme', 'api_requests', 'month') == 5
    assert metering.counter_value('acme', 'api_requests', 'day') == 5
    assert metering.counter_value('globex', 'api_requests', 'month') == 7
    assert metering.counter_value('default', 'api_requests', 'month') == 0
    print('OK events accumulate per-tenant day/month counters, isolated')

    # Reconciliation recomputes a tampered counter from counted events.
    set_counter('acme', 'api_requests', 'month', 999)
    result = metering.reconcile_counter('acme', 'api_requests', 'month')
    assert result['ok'] and result['quantity'] == 5.0, result
    assert metering.counter_value('acme', 'api_requests', 'month') == 5
    print('OK counter reconciliation restores the event total')

    # Rollover: last month's usage lands in last month's bucket only.
    last_month = metering._now() - timedelta(days=40)
    metering.record_event(tenant_key='acme', metric='reports', quantity=4,
                          occurred_at=last_month)
    db.session.commit()
    assert metering.counter_value('acme', 'reports', 'month',
                                  last_month) == 4
    assert metering.counter_value('acme', 'reports', 'month',
                                  metering._now()) == 0
    print('OK monthly rollover buckets by occurred_at')

    # Active users are derived as distinct actors, not incremented directly.
    # Actor ids must be real users (usage_events.actor_user_id FKs users.id).
    from hms.models import User
    from werkzeug.security import generate_password_hash
    actor_one = User.query.filter_by(username='admin').one().id
    actor_two = User(username='meter-second', email='meter-second@example.test',
                     first_name='Meter', last_name='Second',
                     password_hash=generate_password_hash('x'))
    db.session.add(actor_two)
    db.session.flush()
    actor_two = actor_two.id
    db.session.commit()
    for actor_id in (actor_one, actor_one, actor_two):
        metering.record_event(tenant_key='acme', metric='jobs', quantity=1,
                              actor_user_id=actor_id)
    db.session.commit()
    assert metering.distinct_actors('acme', 'month') == 2
    summary = metering.usage_summary('acme')
    active = [r for r in summary['metrics'] if r['metric'] == 'active_users'][0]
    assert active['month'] == 2.0, active
    print('OK active_users derives distinct actors per bucket')


# --- Plans, soft/hard enforcement, audit envelope ---------------------------
with app.app_context():
    # globex: no assignment yet -> default plan (soft warn only, never denies).
    plan = metering.resolve_plan('globex')
    assert plan['key'] == 'default', plan
    decision = metering.check_quota('action_calls', 10 ** 9,
                                    context={'tenant_key': 'globex'})
    assert decision['allowed'] is True, decision  # warn overage only

    # acme gets the free plan (hard deny at 2000 action_calls/month).
    db.session.add(Assignment(tenant_key='acme', plan_key='free',
                              status='active'))
    db.session.commit()
    assert metering.resolve_plan('acme')['key'] == 'free'
    set_counter('acme', 'api_requests', 'month', 1000)
    decision = metering.check_quota('action_calls', 1,
                                    context={'tenant_key': 'acme'})
    assert decision['allowed'] is True and decision['state'] == 'ok', decision
    set_counter('acme', 'action_calls', 'month', 2000)
    decision = metering.check_quota('action_calls', 1,
                                    context={'tenant_key': 'acme'})
    assert decision['allowed'] is False, decision
    assert decision['status_code'] == 429 and decision['projected'] == 2001.0
    try:
        metering.enforce_quota('action_calls', 1,
                               context={'tenant_key': 'acme'})
        raise AssertionError('enforce_quota must deny at the hard limit')
    except metering.QuotaExceededError as exc:
        assert exc.status_code == 429
        assert exc.envelope['error']['code'] == 'QUOTA_EXCEEDED'
        assert exc.envelope['error']['tenant_key'] == 'acme'
    db.session.commit()
    denied = (UsageEvent.query
              .filter_by(tenant_key='acme', metric='action_calls',
                         status='denied').count())
    assert denied >= 1, 'denial must be audited as a denied event'
    print('OK hard quota denies with 402/429 envelope and audits the denial')

    # Soft limit warns but allows (free api soft 8000, hard 10000): raise via
    # a dedicated metric check at 9000 projected.
    set_counter('acme', 'api_requests', 'month', 8999)
    decision = metering.check_quota('api_requests', 1,
                                    context={'tenant_key': 'acme'})
    assert decision['allowed'] is True and decision['warnings'], decision
    print('OK soft limit warns without denying')


# --- HTTP: page render metering + admin page --------------------------------
with app.app_context():
    before = metering.counter_value('default', 'api_requests', 'month')
body = get('/q/admin.metering')
assert 'Tenant metering' in body and 'API requests' in body
assert 'Within limits' in body or 'Near limit' in body
with app.app_context():
    after = metering.counter_value('default', 'api_requests', 'month')
    assert after == before + 1, (before, after)
print('OK admin metering page renders and page views meter api_requests')

for tab in ('counters', 'events', 'plans', 'plan-form', 'billing',
            'billing-form'):
    get(f'/q/admin.metering/{tab}')
print('OK all metering tabs render')

# Plan assignment through the QF page action (declarative command + audit).
resp = client.post('/q/admin.metering/action/metering.plan.save',
                   data={'tenant_key': 'globex', 'plan_key': 'pro',
                         'status': 'active', 'notes': 'pilot'},
                   follow_redirects=False)
assert resp.status_code == 302, resp.status_code
with app.app_context():
    assert metering.resolve_plan('globex')['key'] == 'pro'
    assert Assignment.query.filter_by(tenant_key='globex').count() == 1
print('OK plan assignment saves through the generic page action')

# --- HTTP: action quota denial (acme at hard limit) --------------------------
with app.app_context():
    from hms.models import Catalog
    assert Catalog.query.filter_by(key='metering_denied').first() is None
set_session_tenant('acme')
resp = client.post('/q/settings.catalogs/action/settings.catalog.save',
                   data={'name': 'Metering Denied', 'key': 'metering-denied',
                         'scope': 'administrative'},
                   follow_redirects=True)
assert resp.status_code == 200
assert 'Quota exceeded' in resp.get_data(as_text=True), resp.get_data(as_text=True)[:500]
with app.app_context():
    from hms.models import Catalog
    assert Catalog.query.filter_by(key='metering_denied').first() is None, \
        'quota-denied action must not persist its record'
    denied = (UsageEvent.query
              .filter_by(tenant_key='acme', metric='action_calls',
                         status='denied').count())
    assert denied >= 2, denied  # service-level + persisted HTTP denial
print('OK HTTP action at hard quota is denied, audited, and rolls back')

# Same action succeeds for the default tenant (limits unset for it beyond soft).
set_session_tenant(None)
with app.app_context():
    rows_before = metering.counter_value('default', 'rows_created', 'month')
    actions_before = metering.counter_value('default', 'action_calls', 'month')
resp = client.post('/q/settings.catalogs/action/settings.catalog.save',
                   data={'name': 'Metering Allowed', 'key': 'metering-allowed',
                         'scope': 'administrative'},
                   follow_redirects=False)
assert resp.status_code == 302, resp.status_code
with app.app_context():
    from hms.models import Catalog
    assert Catalog.query.filter_by(key='metering_allowed').first() is not None
    assert metering.counter_value('default', 'action_calls', 'month') \
        == actions_before + 1
    assert metering.counter_value('default', 'rows_created', 'month') \
        == rows_before + 1
print('OK allowed action persists and meters action_calls + rows_created')


# --- HTTP: query API and upload quotas ---------------------------------------
with app.app_context():
    set_counter('acme', 'query_calls', 'month', 10 ** 9)  # no hard: free plan
    # free plan has no query_calls hard limit, so give acme a hard one via a
    # counter at the action hard limit instead: reuse api via query_api path
    # by setting query_calls above any configured soft (warn-only). Denial is
    # therefore tested on upload below; here assert reads still succeed.
set_session_tenant('acme')
resp = client.get('/q/api/query/settings.catalogs')
assert resp.status_code == 200, resp.status_code
with app.app_context():
    assert metering.counter_value('acme', 'query_calls', 'month') >= 10 ** 9 + 1
print('OK query API records query_calls and reads are not blocked by soft limits')

with app.app_context():
    set_counter('acme', 'upload_bytes', 'month', 104857600)  # free plan hard
resp = client.post('/q/api/upload', data={
    'file': (io.BytesIO(b'hello metering'), 'note.txt')},
    content_type='multipart/form-data')
assert resp.status_code == 402, (resp.status_code, resp.get_data(as_text=True))
payload = resp.get_json()
assert payload['error']['code'] == 'QUOTA_EXCEEDED', payload
assert payload['error']['metric'] == 'upload_bytes'
print('OK upload at hard quota returns the 402 envelope')

set_session_tenant(None)
resp = client.post('/q/api/upload', data={
    'file': (io.BytesIO(b'hello metering'), 'note.txt')},
    content_type='multipart/form-data')
assert resp.status_code == 200, (resp.status_code, resp.get_data(as_text=True))
with app.app_context():
    assert metering.counter_value('default', 'upload_bytes', 'month') == 14
print('OK allowed upload persists and meters upload_bytes')


# --- Exports ------------------------------------------------------------------
resp = client.get('/q/admin.metering/export/usage')
assert resp.status_code == 200 and resp.mimetype == 'text/csv'
csv_text = resp.get_data(as_text=True)
assert 'Metric,Today,This month' in csv_text, csv_text[:200]
assert 'API requests' in csv_text
with app.app_context():
    assert metering.counter_value('default', 'reports', 'month') >= 1
print('OK generic CSV export works and meters reports')

with app.app_context():
    data = json.loads(metering.export_usage('acme', fmt='json'))
    assert data['tenant_key'] == 'acme' and data['plan']['key'] == 'free'
    lines = metering.export_usage('acme', fmt='csv').strip().splitlines()
    assert lines[0].startswith('tenant_key,plan,bucket_day')
    events_csv = metering.export_events('acme', fmt='csv')
    assert 'api_requests' in events_csv and 'globex' not in events_csv
    print('OK service CSV/JSON exports are tenant-scoped')


# --- Billing: manual adapter, webhook adapter, HTTP generation ---------------
with app.app_context():
    # Isolate priced usage: only api_requests at the free rate (0.001).
    set_counter('acme', 'api_requests', 'month', 1000)
    set_counter('acme', 'action_calls', 'month', 0)
    set_counter('acme', 'upload_bytes', 'month', 0)
    result = metering.generate_billing_record('acme')
    assert result['ok'] and result['status'] == 'pending', result
    assert result['amount'] == 1.0, result
    assert result['external_ref'] == \
        f"manual-acme-{result['period_month']}"
    row = db.session.get(BillingRecord, result['id'])
    assert row.adapter == 'manual' and row.usage_snapshot['plan']['key'] == 'free'
    db.session.commit()
    print('OK manual adapter bills offline from plan rates')

    class FakeResponse:
        def read(self):
            return b'accepted-123'

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    captured = {}
    original = metering.urlrequest.urlopen
    metering.urlrequest.urlopen = lambda req, timeout=None: \
        captured.update(url=req.full_url, timeout=timeout) or FakeResponse()
    try:
        adapter = metering.WebhookBillingAdapter('http://billing.invalid/hook')
        outcome = adapter.submit({'tenant_key': 'acme', 'amount': 1.0})
        assert outcome['status'] == 'submitted', outcome
        assert captured['url'] == 'http://billing.invalid/hook'
    finally:
        metering.urlrequest.urlopen = original

    def boom(req, timeout=None):
        raise OSError('network down')

    metering.urlrequest.urlopen = boom
    try:
        outcome = adapter.submit({'tenant_key': 'acme'})
        assert outcome['status'] == 'failed' and 'network down' in outcome['error']
    finally:
        metering.urlrequest.urlopen = original
    print('OK webhook adapter posts best-effort and failures never raise')

resp = client.post('/q/admin.metering/action/metering.billing.generate',
                   data={'tenant_key': 'globex', 'adapter': 'manual',
                         'period_month': ''},
                   follow_redirects=False)
assert resp.status_code == 302, resp.status_code
with app.app_context():
    row = (BillingRecord.query.filter_by(tenant_key='globex')
           .order_by(BillingRecord.id.desc()).first())
    assert row is not None and row.plan_key == 'pro' and row.adapter == 'manual'
print('OK billing record generates through the admin page action')


# --- Opt-out and missing-table degradation ------------------------------------
with app.app_context():
    os.environ['QF_METERING'] = '0'
    try:
        assert metering.metering_enabled() is False
        assert metering.record_event(tenant_key='acme', metric='jobs',
                                     quantity=5) is None
    finally:
        os.environ.pop('QF_METERING', None)
    assert metering.counter_value('acme', 'jobs', 'month') == 3
    print('OK QF_METERING=0 disables recording (single-tenant opt-out)')

with app.app_context():
    db.session.execute(db.text('DROP TABLE usage_counters'))
    db.session.commit()
body = get('/q/home.dashboard')
assert 'Traceback' not in body
body = get('/q/admin.metering')  # summary degrades to zeroes, still renders
assert 'Tenant metering' in body
print('OK missing metering tables degrade to no-op; reads keep serving')

print('METERING TESTS PASSED')
