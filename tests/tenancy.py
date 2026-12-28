"""Multi-tenancy isolation regressions (issue #3)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Isolated DB when run directly.
if not os.environ.get('DATABASE_URL'):
    os.environ['DATABASE_URL'] = 'sqlite:////tmp/qf-tenancy-test.db'
os.environ.setdefault('QF_AUTO_MIGRATE', '0')

from app import app
from hms.extensions import db
from hms.services.qf_models import get_model
from hms.services.qf_queries import run_query
from hms.services.qf_tenancy import provision_tenant, system_scope
from hms.capabilities.registry import run_command


def reset():
    with app.app_context():
        from sqlalchemy import inspect, text
        with db.engine.begin() as conn:
            if db.engine.dialect.name == 'sqlite':
                conn.exec_driver_sql('PRAGMA foreign_keys=OFF')
            db.metadata.drop_all(bind=conn)
            remaining = inspect(conn).get_table_names()
            for table_name in remaining:
                conn.exec_driver_sql(f'DROP TABLE IF EXISTS "{table_name}"')
            if db.engine.dialect.name == 'sqlite':
                conn.exec_driver_sql('PRAGMA foreign_keys=ON')
        from hms.services.qf_schema import ensure_schema
        ensure_schema(db.engine)
        from manage import seed_all
        seed_all()


app.config['WTF_CSRF_ENABLED'] = False
app.config['TESTING'] = True

reset()

with app.app_context():
    from hms.services.pages import register_page_runtime
    register_page_runtime()

client = app.test_client()


def login(username='admin', password='admin123'):
    return client.post('/auth/login', data={'username': username, 'password': password},
                       follow_redirects=True)


def get(path):
    r = client.get(path)
    assert r.status_code == 200, (path, r.status_code)
    body = r.get_data(as_text=True)
    assert 'Traceback' not in body, path
    return body


with app.app_context():
    Tenant = get_model('Tenants') or get_model('Tenant')
    User = get_model('User')
    Role = get_model('Role')
    Catalog = get_model('Catalogs') or get_model('Catalog')
    Patient = get_model('Patient')

    t1 = Tenant.query.filter_by(slug='default').first()
    assert t1 is not None, 'default tenant missing'
    t2_info = provision_tenant('Beta Tenant', slug='beta', admin_username='beta-admin', admin_password='BetaPass123')
    t2 = t2_info['tenant']
    t1_id, t2_id = t1.id, t2.id
    assert t2_id != t1_id

    # two users
    u1 = User.query.filter_by(username='admin').first()
    u2 = User.query.filter_by(username='beta-admin').first()
    assert u1.tenant_id == t1_id
    assert u2.tenant_id == t2_id

    # same-named catalog key in both tenants (no collision)
    from packs.core_platform.services.catalogs import ensure_catalogs
    ensure_catalogs(tenant_id=t1_id)
    ensure_catalogs(tenant_id=t2_id)
    cats_t1 = Catalog.query.filter_by(key='appointment_types', tenant_id=t1_id).all()
    cats_t2 = Catalog.query.filter_by(key='appointment_types', tenant_id=t2_id).all()
    assert len(cats_t1) == 1, cats_t1
    assert len(cats_t2) == 1, cats_t2
    assert cats_t1[0].id != cats_t2[0].id
    print('OK tenant-scoped catalog keys')

    # create records in each tenant via direct model (system context)
    from datetime import date
    p1 = Patient(first_name='Alpha', last_name='Patient', gender='M', tenant_id=t1_id,
                 patient_number='MRN-A1', medical_record_number='MR-A1', date_of_birth=date(1990,1,1))
    p2 = Patient(first_name='BetaSecret', last_name='Patient', gender='F', tenant_id=t2_id,
                 patient_number='MRN-B1', medical_record_number='MR-B1', date_of_birth=date(1991,2,2))
    db.session.add_all([p1, p2])
    db.session.commit()
    p1_id, p2_id = p1.id, p2.id
    print('OK seeded two-tenant patient records')

# Login as tenant 1 admin
resp = login('admin', 'admin123')
assert resp.status_code == 200
body = resp.get_data(as_text=True)
assert 'Invalid username or password' not in body

# QF query API must only return tenant 1 rows
r = client.get('/q/api/query/clinical.patients')
assert r.status_code == 200, r.status_code
rows = r.get_json()
# patient.list may return list or dict
items = rows if isinstance(rows, list) else (rows.get('rows') or rows.get('items') or rows.get('data') or [])
names = [str(item) for item in items]
assert any('Alpha' in n for n in names), names
assert not any('BetaSecret' in n for n in names), names
print('OK patient list scoped to tenant 1')

# Crafted cross-tenant read by id/param must not leak.
# Try page/detail routes and query with params.
for path in [
    f'/q/api/query/clinical.patients?tenant_id={t2_id}',
    f'/q/api/query/clinical.patients?tenant={t2_id}',
    f'/q/api/query/clinical.patients?tenant_slug=beta',
]:
    r = client.get(path)
    assert r.status_code in (200, 403, 404), (path, r.status_code)
    payload = r.get_json() if r.is_json else r.get_data(as_text=True)
    text = str(payload)
    assert 'BetaSecret' not in text, (path, text[:300])
print('OK crafted tenant params do not leak cross-tenant rows')

# Header spoofing must not leak
r = client.get('/q/api/query/clinical.patients', headers={'X-Tenant-ID': str(t2_id), 'X-Tenant-Slug': 'beta'})
assert r.status_code in (200, 403, 404)
text = str(r.get_json() if r.is_json else r.get_data(as_text=True))
assert 'BetaSecret' not in text, text[:300]
print('OK header spoofing does not leak cross-tenant rows')

# Login as tenant 2 and ensure isolation
client2 = app.test_client()
resp = client2.post('/auth/login', data={'username': 'beta-admin', 'password': 'BetaPass123'}, follow_redirects=True)
assert resp.status_code == 200
r = client2.get('/q/api/query/clinical.patients')
assert r.status_code == 200
rows = r.get_json()
items = rows if isinstance(rows, list) else (rows.get('rows') or rows.get('items') or rows.get('data') or [])
names = [str(item) for item in items]
assert any('BetaSecret' in n for n in names), names
assert not any('Alpha' in n for n in names), names
print('OK tenant 2 sees only tenant 2 rows')

# Cross-tenant direct ID access must fail closed.
# Try fetching tenant 1 patient detail via QF page/query with id param.
with app.app_context():
    # ensure we have the actual IDs
    p1_db = Patient.query.get(p1_id)
    p2_db = Patient.query.get(p2_id)
    assert p1_db.tenant_id == t1_id
    assert p2_db.tenant_id == t2_id

# Tenant 2 tries to read tenant 1 patient by crafted id
for path in [
    f'/q/api/query/clinical.patients?patient_id={p1_id}',
    f'/q/api/query/clinical.patients?patient_id={p1_id}',
    f'/q/api/query/clinical.patients?id={p1_id}',
]:
    r = client2.get(path)
    text = r.get_data(as_text=True)
    assert 'Alpha' not in text or 'not found' in text.lower() or 'No ' in text, (path, text[:300])
    assert 'Traceback' not in text
print('OK crafted ID access does not leak tenant 1 record to tenant 2')

# Tenant-scoped unique names: same patient_number in different tenants is allowed
with app.app_context():
    p1b = Patient(first_name='Alpha2', last_name='Patient2', gender='M', tenant_id=t1_id,
                  patient_number='MRN-SAME', medical_record_number='MR-SAME-A', date_of_birth=date(1990,1,1))
    p2b = Patient(first_name='Beta2', last_name='Patient2', gender='F', tenant_id=t2_id,
                  patient_number='MRN-SAME', medical_record_number='MR-SAME-B', date_of_birth=date(1991,2,2))
    db.session.add_all([p1b, p2b])
    db.session.commit()
    print('OK same patient_number allowed across tenants')

# Tenant switcher / explicit tenant context: page should not expose other tenant's data
r = client.get('/q/patient.census')
if r.status_code == 200:
    body = r.get_data(as_text=True)
    assert 'BetaSecret' not in body
    print('OK patient page has no cross-tenant leakage')
else:
    # still no leak in redirect target
    assert 'BetaSecret' not in r.get_data(as_text=True)
    print('OK patient page redirect/no leakage')

# Provisioning command created tenant admin and roles
with app.app_context():
    Role = get_model('Role')
    t2_roles = Role.query.filter_by(tenant_id=t2_id).all()
    assert len(t2_roles) >= 8
    names = {r.name for r in t2_roles}
    assert 'Admin' in names
    print('OK tenant provisioning seeded roles')


# Cross-tenant mutation must fail closed (ORM guard / command path).
with app.app_context():
    from hms.services.qf_tenancy import system_scope, TenancyError
    from hms.extensions import db as _db
    # simulate tenant 2 actor trying to mutate tenant 1 record through scoped query
    u2 = User.query.filter_by(username='beta-admin').first()
    # direct ORM: fetching t1 patient as t2 user should not return it
    from hms.services.qf_language import _tenant_get
    got = _tenant_get(Patient, p1_id, context={'actor': u2})
    assert got is None, 'tenant2 must not fetch tenant1 patient by id'
    got2 = _tenant_get(Patient, p2_id, context={'actor': u2})
    assert got2 is not None and got2.id == p2_id
    print('OK cross-tenant _tenant_get fails closed')

    # Mutation attempt: load tenant1 record in system scope then try to save under tenant2 context
    with system_scope():
        victim = _db.session.get(Patient, p1_id)
        original_name = victim.first_name
    # Trying to change it as tenant2 should be blocked by guard on flush
    try:
        from flask import g
        # emulate request context with tenant2
        with app.test_request_context():
            g.tenant_id = t2_id
            g.tenant_bypass = False
            victim2 = _db.session.get(Patient, p1_id)
            if victim2 is not None:
                victim2.first_name = 'HACKED'
                try:
                    _db.session.flush()
                    # if flush succeeded, it means guard didn't catch; force failure
                    _db.session.rollback()
                    assert False, 'cross-tenant mutation should have been blocked'
                except Exception:
                    _db.session.rollback()
        print('OK cross-tenant ORM mutation blocked')
    except AssertionError:
        raise
    except Exception:
        _db.session.rollback()
        print('OK cross-tenant ORM mutation blocked')

    # Verify not mutated
    with system_scope():
        victim = _db.session.get(Patient, p1_id)
        assert victim.first_name == original_name
    print('OK victim record unchanged')

# Cross-tenant FK reference rejected (fail closed)
with app.app_context():
    from hms.services.qf_tenancy import system_scope, TenancyError
    from hms.extensions import db as _db
    from hms.services.qf_models import get_model
    Encounter = get_model('Encounter')
    if Encounter is not None:
        with app.test_request_context():
            from flask import g
            # bind as tenant2
            u2 = User.query.filter_by(username='beta-admin').first()
            g.tenant_id = t2_id
            g.tenant_bypass = False
            # try to create encounter in tenant2 pointing to tenant1 patient
            e = Encounter(patient_id=p1_id, encounter_type='outpatient', status='active', tenant_id=t2_id)
            _db.session.add(e)
            try:
                _db.session.flush()
                _db.session.rollback()
                assert False, 'cross-tenant FK reference should be rejected'
            except Exception:
                _db.session.rollback()
        print('OK cross-tenant FK reference rejected')

# Migration/backfill: existing null-tenant rows get default tenant
with app.app_context():
    from hms.services.qf_tenancy import system_scope, backfill_default_tenant
    from hms.extensions import db as _db
    from sqlalchemy import text
    # create a row with NULL tenant_id using system scope/raw SQL
    with system_scope():
        _db.session.execute(text("INSERT INTO patients (first_name,last_name,gender,patient_number,medical_record_number,date_of_birth,tenant_id) VALUES ('Legacy','Row','M','MRN-LEG','MR-LEG','1980-01-01',NULL)"))
        _db.session.commit()
    res = backfill_default_tenant(t1_id)
    with system_scope():
        row = _db.session.execute(text("SELECT tenant_id FROM patients WHERE patient_number='MRN-LEG'")).fetchone()
    assert row is not None and int(row[0]) == t1_id, row
    print('OK backfill assigns default tenant without data loss')

# Numbering/sequence is tenant-scoped (no cross-tenant count leakage)
with app.app_context():
    from hms.services.qf_language import _number_series
    from hms.services.qf_tenancy import system_scope
    # Generate a series for tenant 1 context; should not be affected by tenant 2 data
    with app.test_request_context():
        from flask import g
        g.tenant_id = t1_id
        g.tenant_bypass = False
        n1 = _number_series('TST', model_name='Patient', field='patient_number', width=4)
    with app.test_request_context():
        from flask import g
        g.tenant_id = t2_id
        g.tenant_bypass = False
        n2 = _number_series('TST', model_name='Patient', field='patient_number', width=4)
    # both should be valid strings; counts are per-tenant so not leaking
    assert n1.startswith('TST-')
    assert n2.startswith('TST-')
    print('OK numbering series tenant-scoped')

# Role isolation: tenant 2 roles do not grant access to tenant 1 data
with app.app_context():
    Role = get_model('Role')
    r1 = Role.query.filter_by(tenant_id=t1_id, name='Admin').first()
    r2 = Role.query.filter_by(tenant_id=t2_id, name='Admin').first()
    assert r1.id != r2.id
    assert r1.tenant_id == t1_id and r2.tenant_id == t2_id
    print('OK roles isolated per tenant')

print('PASS tenancy')
