"""Multi-tenancy isolation, provisioning, context and migration regressions.

Runs on its own isolated SQLite database under /tmp so existing single-tenant
tests are untouched. Proves the issue #3 acceptance criteria end to end:

* reset-db + tenant-create provisions two tenants with independently named
  users, roles, catalogs, patient/encounter number sequences and metadata;
* ORM/HTTP/query/command/service/step/connector paths never read or mutate
  another tenant's rows even with crafted tenant params/headers/IDs;
* login resolves the tenant from an explicit hint and the authenticated user's
  tenant is the only scope source afterwards;
* tenant context exposes tenant/org/facility and per-tenant app/navigation
  overrides with safe base YAML fallback;
* existing single-tenant data is migrated/backfilled to the default tenant
  without loss.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = Path('/tmp/tenancy-test.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB) + suffix).unlink(missing_ok=True)

ENV = {
    **os.environ,
    'DATABASE_URL': f'sqlite:///{DB}',
    'QF_AUTO_MIGRATE': '0',
    'TZ': 'UTC',
}
os.environ.update(ENV)
sys.path.insert(0, str(ROOT))

PASSWORD = 'TenantPass1!'

reset = subprocess.run(
    [sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
    cwd=ROOT, env=ENV, capture_output=True, text=True, timeout=180)
assert reset.returncode == 0, reset.stdout + reset.stderr

for _name, slug, config in (
        ('Tenant A', 'ta', {'app': {'name': 'Alpha Health'},
                            'navigation': {'hidden_items': ['care.chat']}}),
        ('Tenant B', 'tb', {'app': {'name': 'Beta Clinic'}})):
    provision = subprocess.run(
        [sys.executable, str(ROOT / 'manage.py'), 'tenant-create',
         '--name', _name, '--slug', slug,
         '--admin-username', 'admin', '--admin-password', PASSWORD,
         '--config', json.dumps(config)],
        cwd=ROOT, env=ENV, capture_output=True, text=True, timeout=180)
    assert provision.returncode == 0, provision.stdout + provision.stderr
print('OK reset-db + tenant-create provisions duplicate admin usernames')

from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.models import (Appointment, AuditLog, Billing, Catalog, CatalogItem,  # noqa: E402
                        Encounter, Facility, Organisation, Patient, Role,
                        SystemSetting, Tenant, User)
from hms.services.qf_language import run_command_spec, run_query_spec  # noqa: E402
from hms.services.qf_queries import run_query  # noqa: E402
from hms.services.qf_services import (run_command, run_query as service_query)  # noqa: E402
from hms.services.qf_steps import run_steps  # noqa: E402
from hms.services.qf_tenancy import (TenantError, active_tenant_id,  # noqa: E402
                                     backfill_tenant_id, tenant_get,
                                     tenant_scope, without_tenant_scope)
from hms.services.qf_settings import setting as get_setting  # noqa: E402
from hms.services.pages import published_page  # noqa: E402
from sqlalchemy import func, inspect, text  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False
app.config['TESTING'] = True

with app.app_context():
    with without_tenant_scope():
        ta = Tenant.query.filter_by(slug='ta').one()
        tb = Tenant.query.filter_by(slug='tb').one()
        default = Tenant.query.filter_by(slug='default').one()
        ta_id, tb_id, default_id = ta.id, tb.id, default.id
        ta_admin_id = User.query.filter_by(tenant_id=ta_id,
                                           username='admin').one().id
        tb_admin_id = User.query.filter_by(tenant_id=tb_id,
                                           username='admin').one().id
        default_admin_id = User.query.filter_by(
            tenant_id=default_id, username='admin').one().id
    assert ta_id != tb_id and default_id not in (ta_id, tb_id)


def actor_for(tenant_id=None, user_id=None):
    """Load a fresh actor under the correct tenant scope."""
    with tenant_scope(tenant_id):
        if user_id is not None:
            return db.session.get(User, user_id)
        return User.query.filter_by(username='admin').one()


# --- Schema, tenant ownership and unique constraints ------------------------
with app.app_context():
    from hms.services.qf_schema import load_schema
    schema = load_schema()
    assert 'tenant_id' in schema['patients'].columns
    for table_name, spec in schema.items():
        if table_name == 'tenants':
            assert 'tenant_id' not in spec.columns
        else:
            assert 'tenant_id' in spec.columns, table_name
    inspector = inspect(db.engine)
    for table_name in ('users', 'roles', 'catalogs', 'system_settings',
                       'patients', 'encounters', 'billing', 'claims',
                       'qrokflow_pages', 'qrokflow_widgets'):
        unique_sets = [tuple(sorted(c.get('column_names') or ()))
                       for c in inspector.get_unique_constraints(table_name)]
        unique_sets += [tuple(sorted(i.get('column_names') or ()))
                        for i in inspector.get_indexes(table_name)
                        if i.get('unique')]
        for columns in unique_sets:
            assert 'tenant_id' in columns, (table_name, columns)
        assert any('tenant_id' in columns for columns in unique_sets), table_name
    print('OK every tenant-owned table has tenant_id and composite unique keys')

# --- Provisioning hierarchy, roles, catalogs and metadata -------------------
with app.app_context():
    for tid in (ta_id, tb_id):
        with tenant_scope(tid):
            assert Organisation.query.filter_by(tenant_id=tid).count() == 1
            assert Facility.query.filter_by(tenant_id=tid).count() == 1
            assert Role.query.filter_by(name='Admin').one().tenant_id == tid
            assert Role.query.count() == 8
            catalog = Catalog.query.filter_by(key='allergies').first()
            assert catalog is not None and catalog.tenant_id == tid
            assert CatalogItem.query.filter_by(
                catalog_id=catalog.id).count() > 0
    # The same catalog key, role name and username exist in three tenants.
    with without_tenant_scope():
        assert Catalog.query.filter_by(key='allergies').count() == 3
        assert Role.query.filter_by(name='Admin').count() == 3
        assert User.query.filter_by(username='admin').count() == 3
    print('OK tenant provisioning seeds isolated hierarchy/roles/catalogs')

# --- Authenticated context, login resolution and HTTP isolation -------------
base_client = app.test_client()
login_page = base_client.get('/auth/login?tenant=ta').get_data(as_text=True)
assert 'Alpha Health' in login_page and 'Tenant A' in login_page, login_page[:500]
login_page = base_client.get('/auth/login?tenant=tb').get_data(as_text=True)
assert 'Beta Clinic' in login_page and 'Tenant B' in login_page
assert 'Alpha Health' not in login_page
login_page = base_client.get('/auth/login').get_data(as_text=True)
assert 'HealthOS' in login_page
print('OK per-tenant app identity overrides login branding with base fallback')

ambiguous = app.test_client().post(
    '/auth/login', data={'username': 'admin', 'password': PASSWORD},
    follow_redirects=False)
assert ambiguous.status_code == 200, ambiguous.status_code
assert 'Invalid username or password' in ambiguous.get_data(as_text=True)
print('OK ambiguous duplicate credentials require a tenant hint')

wrong = app.test_client().post(
    '/auth/login', data={'username': 'admin', 'password': PASSWORD,
                         'tenant': 'missing'},
    follow_redirects=False)
assert wrong.status_code == 200
assert 'Invalid username or password' in wrong.get_data(as_text=True)

ta_client = app.test_client()
r = ta_client.post('/auth/login', data={
    'username': 'admin', 'password': PASSWORD, 'tenant': 'ta'},
    follow_redirects=False)
assert r.status_code == 302, (r.status_code, r.data[:500])

tb_client = app.test_client()
r = tb_client.post('/auth/login', data={
    'username': 'admin', 'password': PASSWORD, 'tenant': 'tb'},
    follow_redirects=False)
assert r.status_code == 302, (r.status_code, r.data[:500])

default_client = app.test_client()
r = default_client.post('/auth/login', data={
    'username': 'admin', 'password': 'admin123'},
    follow_redirects=False)
assert r.status_code == 302
print('OK tenant-scoped login: ta, tb and default resolve to their own tenant')

# A unique username resolves its own tenant without a hint, and the
# authenticated user's tenant still overrides any crafted request params.
from werkzeug.security import generate_password_hash  # noqa: E402
with app.app_context():
    with tenant_scope(ta_id):
        role = Role.query.filter_by(name='Admin').one()
        if not User.query.filter_by(username='ta_unique').first():
            db.session.add(User(
                tenant_id=ta_id, username='ta_unique',
                email='ta_unique@example.local',
                password_hash=generate_password_hash('UniquePass1!'),
                first_name='Ta', last_name='Unique',
                role_id=role.id, active=True))
            db.session.commit()
unique_client = app.test_client()
r = unique_client.post('/auth/login', data={
    'username': 'ta_unique', 'password': 'UniquePass1!'},
    follow_redirects=False)
assert r.status_code == 302
body = unique_client.get(f'/q/patient.list?tenant_id={tb_id}').get_data(
    as_text=True)
assert 'Tenant A' in body and 'Tenant B' not in body
print('OK unique login resolves the user tenant without a hint')

# Register one patient per tenant through the service-backed connector path.
with app.app_context():
    ta_patient = run_command('patient.register', {'actor': actor_for(ta_id)}, {
        'first_name': 'Alpha', 'last_name': 'AlphaSecret',
        'date_of_birth': '1990-01-01', 'gender': 'F'})
    db.session.commit()
    tb_patient = run_command('patient.register', {'actor': actor_for(tb_id)}, {
        'first_name': 'Beta', 'last_name': 'BetaSecret',
        'date_of_birth': '1992-02-02', 'gender': 'M'})
    db.session.commit()
with app.app_context():
    with tenant_scope(ta_id):
        alpha = Patient.query.filter_by(last_name='AlphaSecret').one()
        assert alpha.tenant_id == ta_id
        assert Encounter.query.filter_by(
            patient_id=alpha.id).one().tenant_id == ta_id
    with tenant_scope(tb_id):
        beta = Patient.query.filter_by(last_name='BetaSecret').one()
        assert beta.tenant_id == tb_id
        assert Encounter.query.filter_by(
            patient_id=beta.id).one().tenant_id == tb_id
    # Per-tenant numbering starts independently in each tenant.
    assert alpha.patient_number == beta.patient_number, (
        alpha.patient_number, beta.patient_number)
    assert alpha.id != beta.id
    ta_pid, tb_pid = alpha.id, beta.id
    ta_patient_number = alpha.patient_number
    print('OK service-backed patient.register stamps tenant_id on all rows')

    # Two tenants can use the same invoice number and aggregate paths must sum
    # only their own rows.
    for tid, pid, invoice, total, paid in (
            (ta_id, ta_pid, 'INV-SAME', 100, 40),
            (tb_id, tb_pid, 'INV-SAME', 999, 900)):
        with tenant_scope(tid):
            row = Billing.query.filter_by(invoice_number=invoice).first()
            if row is None:
                row = Billing(tenant_id=tid, patient_id=pid,
                              invoice_number=invoice, total_amount=total,
                              paid_amount=paid, payment_status='pending')
                db.session.add(row)
                db.session.commit()
    with tenant_scope(ta_id):
        assert Billing.query.filter_by(invoice_number='INV-SAME').one().tenant_id == ta_id
    with tenant_scope(tb_id):
        assert Billing.query.filter_by(invoice_number='INV-SAME').one().tenant_id == tb_id
    print('OK same invoice number may exist once per tenant')

# HTTP list + crafted tenant params/headers cannot cross the tenant boundary.
for path, headers in (
        ('/q/patient.list', {}),
        (f'/q/patient.list?tenant_id={tb_id}', {}),
        ('/q/patient.list?tenant_slug=tb', {}),
        ('/q/patient.list?tenant=tb', {}),
        (f'/q/patient.list?tenant_id={tb_id}',
         {'X-Tenant-ID': str(tb_id)}),
        (f'/q/patient.list?tenant_id={tb_id}',
         {'X-Tenant-Slug': 'tb'})):
    response = ta_client.get(path, headers=headers)
    body = response.get_data(as_text=True)
    assert response.status_code == 200, (path, response.status_code)
    assert 'AlphaSecret' in body, (path, 'own tenant row missing')
    assert 'BetaSecret' not in body, (path, 'cross-tenant patient leaked')
response = tb_client.get('/q/patient.list')
body = response.get_data(as_text=True)
assert response.status_code == 200 and 'BetaSecret' in body
assert 'AlphaSecret' not in body
print('OK HTTP list ignores crafted tenant params/headers (no cross-tenant read)')

# The rendered navigation/config are tenant-specific with safe base fallback.
body = ta_client.get('/q/patient.list').get_data(as_text=True)
assert 'Alpha Health' in body and 'Tenant A' in body
assert 'href="/q/care.chat"' not in body
body = tb_client.get('/q/patient.list').get_data(as_text=True)
assert 'Beta Clinic' in body and 'Tenant B' in body
assert 'href="/q/care.chat"' in body
# Remove tenant B's stored page rows: base YAML fallback must still render.
with app.app_context():
    from hms.services.qf_models import get_model
    QrokflowPage = get_model('QrokflowPage')
    with tenant_scope(tb_id):
        QrokflowPage.query.delete()
        db.session.commit()
assert tb_client.get('/q/patient.list').status_code == 200
with app.app_context():
    tid_before = active_tenant_id()
    assert tid_before is None
    with tenant_scope(tb_id):
        page = published_page('patient.list')
        assert page is not None and page.key == 'patient.list'
print('OK per-tenant app/navigation overrides and base page definition fallback')

# Query API and service/report paths are tenant-scoped.
api = ta_client.get('/q/api/query/dashboard.summary')
assert api.status_code == 200, api.status_code
payload = api.get_json()
assert payload['stats']['total_patients'] == 1, payload['stats']
assert payload['stats']['revenue_this_month'] == 40.0, payload['stats']
assert payload['stats']['outstanding_amount'] == 60.0, payload['stats']
names = {row['last_name'] for row in payload['recent_patients']}
assert 'AlphaSecret' in names and 'BetaSecret' not in names, names

with app.app_context():
    ctx = {'actor': actor_for(ta_id)}
    summary = service_query('dashboard.summary', ctx, {})
    assert summary['stats']['total_patients'] == 1
    assert summary['stats']['revenue_this_month'] == 40.0
    assert summary['stats']['outstanding_amount'] == 60.0
    assert {row['last_name'] for row in summary['recent_patients']} == {
        'AlphaSecret'}
    assert ctx['tenant'].id == ta_id
    assert ctx['org'] is not None and ctx['org'].tenant_id == ta_id
    assert ctx['facility'] is not None and ctx['facility'].tenant_id == ta_id
    # Query spec aggregate + report path respects the active tenant.
    spec = {'model': 'Patient', 'rows': {'id': 'id',
                                         'last_name': 'last_name'}}
    rows = run_query_spec(spec, {'actor': actor_for(ta_id)}, {})
    assert {row['last_name'] for row in rows['rows']} == {'AlphaSecret'}
print('OK QF context exposes tenant/org/facility and scoped query/report paths')

# --- Cross-tenant service/command/step/capability mutation attempts ---------
with app.app_context():
    from hms.capabilities.registry import run_command as run_capability
    ta_context = {'actor': actor_for(ta_id)}
    # Poison the identity map with tenant B's admin before scoping tenant A.
    with without_tenant_scope():
        db.session.get(User, tb_admin_id)
    try:
        run_command('staff.user.toggle_status', ta_context,
                    {'user_id': tb_admin_id})
        raise AssertionError('cross-tenant toggle must fail')
    except Exception as exc:
        assert 'not found' in str(exc).lower() or 'cross-tenant' in str(exc).lower(), exc
    db.session.rollback()
    try:
        run_capability('staff.user.toggle_status', {'actor': actor_for(ta_id)},
                       {'user_id': tb_admin_id})
        raise AssertionError('capability cross-tenant toggle must fail')
    except Exception:
        db.session.rollback()
    with tenant_scope(tb_id):
        assert db.session.get(User, tb_admin_id).active is True

    try:
        run_command('patient.update', {'actor': actor_for(ta_id)}, {
            'patient_id': tb_pid, 'first_name': 'Hacked',
            'last_name': 'BetaSecret', 'date_of_birth': '1992-02-02'})
        raise AssertionError('cross-tenant patient update must fail')
    except Exception as exc:
        assert 'not found' in str(exc).lower() or 'permission' in str(exc).lower(), exc
    db.session.rollback()
    # Even a direct Python connector call is tenant-scoped by its decorator.
    from packs.healthcare.connectors.patient import update as connector_update
    try:
        connector_update({'actor': actor_for(ta_id)}, {
            'patient_id': tb_pid, 'first_name': 'Hacked',
            'last_name': 'BetaSecret', 'date_of_birth': '1992-02-02'})
        raise AssertionError('direct connector cross-tenant update must fail')
    except Exception:
        db.session.rollback()
    with tenant_scope(tb_id):
        assert Patient.query.filter_by(id=tb_pid).one().first_name == 'Beta'

    # Crafted payload tenant_id and cross-tenant foreign keys are rejected.
    bad_spec = {'model': 'Catalog', 'operation': 'create',
                'fields': {'key': 'crafted', 'name': 'Crafted'},
                'required': ['key', 'name']}
    try:
        run_command_spec(bad_spec, {'actor': actor_for(ta_id)},
                         {'key': 'crafted', 'name': 'Crafted',
                          'tenant_id': tb_id})
        raise AssertionError('crafted tenant_id write must fail')
    except TenantError:
        db.session.rollback()
    with tenant_scope(ta_id):
        patient = Patient.query.filter_by(id=ta_pid).one()
        bad_bill = Billing(tenant_id=ta_id, patient_id=tb_pid,
                           invoice_number='INV-XREF', total_amount=1,
                           paid_amount=0, payment_status='pending')
        db.session.add(bad_bill)
        try:
            db.session.commit()
            raise AssertionError('cross-tenant FK reference must fail')
        except TenantError:
            db.session.rollback()

    # qf_steps create/update are scoped and stamp tenant_id.
    run_steps({'steps': [{
        'type': 'create', 'model': 'SystemSetting',
        'fields': {'key': {'value': 'step_key'},
                   'value': {'value': 'ta-step'}},
        'select': 'id'}]}, {'actor': actor_for(ta_id)}, {})
    db.session.commit()
    run_steps({'steps': [{
        'type': 'create', 'model': 'SystemSetting',
        'fields': {'key': {'value': 'step_key'},
                   'value': {'value': 'tb-step'}},
        'select': 'id'}]}, {'actor': actor_for(tb_id)}, {})
    db.session.commit()
    with tenant_scope(ta_id):
        row = SystemSetting.query.filter_by(key='step_key').one()
        assert row.tenant_id == ta_id and row.value == 'ta-step'
    with tenant_scope(tb_id):
        row = SystemSetting.query.filter_by(key='step_key').one()
        assert row.tenant_id == tb_id and row.value == 'tb-step'
    try:
        run_steps({'steps': [{
            'type': 'update', 'model': 'Patient',
            'lookup': {'id': tb_pid},
            'fields': {'first_name': {'value': 'Hacked'}}}]},
            {'actor': actor_for(ta_id)}, {})
        raise AssertionError('cross-tenant step update must fail')
    except Exception:
        db.session.rollback()
    with tenant_scope(tb_id):
        assert Patient.query.filter_by(id=tb_pid).one().first_name == 'Beta'

    # Bulk ORM update/delete statements are tenant-filtered by the scope event.
    with tenant_scope(ta_id):
        changed = (db.session.query(Billing)
                   .filter(Billing.patient_id == tb_pid)
                   .update({'payment_status': 'hacked'},
                           synchronize_session=False))
        assert changed == 0, changed
        deleted = (Billing.query
                   .filter(Billing.patient_id == tb_pid)
                   .delete(synchronize_session=False))
        assert deleted == 0, deleted
        db.session.commit()
    with tenant_scope(tb_id):
        tb_bill = Billing.query.filter_by(
            invoice_number='INV-SAME').one()
        assert tb_bill.payment_status == 'pending'
    # A service-backed command with a crafted tenant_id payload fails closed.
    try:
        run_command_spec({'service': 'domain.clinical',
                          'service_name': 'patient.register',
                          'required': []},
                         {'actor': actor_for(ta_id)},
                         {'first_name': 'Crafted', 'last_name': 'Tenant',
                          'date_of_birth': '1990-01-01',
                          'tenant_id': tb_id}, _skip_service=True)
        raise AssertionError('crafted tenant_id service payload must fail')
    except TenantError:
        db.session.rollback()
    try:
        run_command_spec({'service': 'domain.clinical',
                          'service_name': 'patient.register',
                          'required': []},
                         {'actor': actor_for(ta_id)},
                         {'first_name': 'Crafted', 'last_name': 'Tenant',
                          'date_of_birth': '1990-01-01',
                          'tenant_id': tb_id})
        db.session.rollback()
    except TenantError:
        db.session.rollback()
    with tenant_scope(tb_id):
        assert Patient.query.filter_by(last_name='Tenant').count() == 0
print('OK services/steps/capabilities/queries fail closed across tenants')

# --- Tenant-scoped settings, catalogs, roles, audit metadata ----------------
with app.app_context():
    settings_spec = {'operation': 'settings',
                     'settings': [{'key': 'tenant_label'}]}
    run_command_spec(settings_spec, {'actor': actor_for(ta_id)},
                     {'tenant_label': 'Alpha Label'})
    db.session.commit()
    run_command_spec(settings_spec, {'actor': actor_for(tb_id)},
                     {'tenant_label': 'Beta Label'})
    db.session.commit()
    with tenant_scope(ta_id):
        rows = SystemSetting.query.filter_by(key='tenant_label').all()
        assert len(rows) == 1 and rows[0].value == 'Alpha Label'
        assert rows[0].tenant_id == ta_id
        assert get_setting('tenant_label') == 'Alpha Label'
    with tenant_scope(tb_id):
        rows = SystemSetting.query.filter_by(key='tenant_label').all()
        assert len(rows) == 1 and rows[0].value == 'Beta Label'
        assert get_setting('tenant_label') == 'Beta Label'
    # Reading another tenant's row by raw id through tenant_get fails closed.
    with tenant_scope(ta_id):
        tb_setting_id = None
        with without_tenant_scope():
            tb_setting_id = SystemSetting.query.filter_by(
                tenant_id=tb_id, key='tenant_label').one().id
        assert tenant_get(SystemSetting, tb_setting_id) is None

    # Audit events are stamped and visible only inside their tenant.
    from hms.utils import log_audit_event
    with tenant_scope(ta_id):
        log_audit_event('system_settings', 0, 'UPDATE',
                        new_values={'tenant': 'ta'}, user_id=ta_admin_id)
    with tenant_scope(ta_id):
        logs = AuditLog.query.filter_by(table_name='system_settings').all()
        assert logs and all(row.tenant_id == ta_id for row in logs)
    with tenant_scope(tb_id):
        assert AuditLog.query.filter_by(table_name='system_settings').count() == 0

    # Catalog key/value collisions are independent per tenant via QF commands.
    catalog_spec = {
        'model': 'Catalog', 'operation': 'create',
        'fields': {'key': 'key', 'name': 'name', 'scope': 'scope'},
        'required': ['key', 'name']}
    run_command_spec(catalog_spec, {'actor': actor_for(ta_id)},
                     {'key': 'custom_key', 'name': 'Alpha Catalog',
                      'scope': 'tenant'})
    db.session.commit()
    run_command_spec(catalog_spec, {'actor': actor_for(tb_id)},
                     {'key': 'custom_key', 'name': 'Beta Catalog',
                      'scope': 'tenant'})
    db.session.commit()
    with tenant_scope(ta_id):
        cat = Catalog.query.filter_by(key='custom_key').one()
        assert cat.tenant_id == ta_id and cat.name == 'Alpha Catalog'
    with tenant_scope(tb_id):
        cat = Catalog.query.filter_by(key='custom_key').one()
        assert cat.tenant_id == tb_id and cat.name == 'Beta Catalog'
print('OK settings/catalogs/roles/audit metadata are tenant-scoped')

# --- Cross-tenant HTTP action produces a friendly error, not a mutation -----
response = ta_client.post('/q/patient.list/action/patient.update', data={
    'patient_id': str(tb_pid), 'first_name': 'Hacked',
    'last_name': 'BetaSecret', 'date_of_birth': '1992-02-02',
    'gender': 'M'}, follow_redirects=True)
assert response.status_code < 500
with app.app_context():
    with tenant_scope(tb_id):
        assert Patient.query.filter_by(id=tb_pid).one().first_name == 'Beta'
print('OK crafted cross-tenant page action fails with a friendly error')

# --- Backfill/migration of existing single-tenant rows ----------------------
with app.app_context():
    with db.engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO system_settings (tenant_id, \"key\", value) "
            "VALUES (0, 'legacy_setting', 'keep-me')"))
    result = backfill_tenant_id(db.engine)
    assert result['failed'] == [], result['failed']
    assert result['default_tenant_id'] == default_id
    assert result['updated'].get('system_settings', 0) >= 1
    db.session.expire_all()
    with tenant_scope(default_id):
        legacy = SystemSetting.query.filter_by(key='legacy_setting').one()
        assert legacy.tenant_id == default_id and legacy.value == 'keep-me'
    # Other tenant rows were not moved by the backfill.
    with tenant_scope(ta_id):
        assert SystemSetting.query.filter_by(
            key='legacy_setting').count() == 0
    again = backfill_tenant_id(db.engine)
    assert again['failed'] == []
    assert again['updated'].get('system_settings', 0) == 0
    print('OK tenant-backfill assigns legacy rows to default tenant without loss')

# A legacy table without tenant_id gains the column via auto_migrate with data
# preserved and assigned to the default tenant.
from sqlalchemy import create_engine  # noqa: E402
from hms.services.qf_schema import auto_migrate, load_schema  # noqa: E402
legacy_db = Path('/tmp/tenancy-legacy-schema.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(legacy_db) + suffix).unlink(missing_ok=True)
legacy_engine = create_engine(f'sqlite:///{legacy_db}')
with legacy_engine.begin() as conn:
    conn.execute(text(
        'CREATE TABLE system_settings (id INTEGER PRIMARY KEY, '
        '"key" VARCHAR(80) NOT NULL UNIQUE, value TEXT, updated_by INTEGER, '
        'updated_at TIMESTAMP)'))
    conn.execute(text(
        "INSERT INTO system_settings (\"key\", value) "
        "VALUES ('old_key', 'old_value')"))
auto_migrate(legacy_engine, load_schema())
backfilled = backfill_tenant_id(legacy_engine)
assert backfilled['failed'] == [], backfilled
with legacy_engine.connect() as conn:
    row = conn.execute(text(
        "SELECT tenant_id, value FROM system_settings WHERE \"key\"='old_key'")
    ).one()
    assert row[0] == 1 and row[1] == 'old_value', tuple(row)
print('OK legacy single-tenant table migration preserves data in default tenant')

print('\nMULTI-TENANCY TESTS PASSED')
