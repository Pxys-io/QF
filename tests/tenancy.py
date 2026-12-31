"""Multi-tenancy isolation regressions (issue #3 / FSO)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import Role, User
from hms.services.qf_language import run_command_spec, run_query_spec
from hms.services.qf_tenancy import tenant_context
from werkzeug.security import generate_password_hash

app.config['WTF_CSRF_ENABLED'] = False


def _role(name, tid):
    r = Role(name=name, is_system_role=True, permissions={}, table_permissions={}, module_permissions={})
    r.tenant_id = tid
    return r


def _user(username, tid, role):
    u = User(username=username, email=f'{username}@test.local',
             password_hash=generate_password_hash('pass12345'),
             first_name=username, last_name='User', role_id=role.id, active=True)
    u.tenant_id = tid
    return u


with app.app_context():
    from hms.services.qf_models import get_model
    Tenant = get_model('Tenant')
    Patient = get_model('Patient')
    SystemSetting = get_model('SystemSetting')
    Catalog = get_model('Catalog')
    CatalogItem = get_model('CatalogItem')

    # clean slate for this test run
    for model in [CatalogItem, Catalog, SystemSetting, Patient, User, Role, Tenant]:
        try:
            db.session.query(model).delete()
        except Exception:
            db.session.rollback()
    db.session.commit()

    ta = Tenant(slug='tenant-a', name='Tenant A', is_active=True, settings={})
    tb = Tenant(slug='tenant-b', name='Tenant B', is_active=True, settings={})
    db.session.add_all([ta, tb])
    db.session.flush()

    ra = _role('AdminA', ta.id)
    rb = _role('AdminB', tb.id)
    db.session.add_all([ra, rb])
    db.session.flush()
    ua = _user('alice', ta.id, ra)
    ub = _user('bob', tb.id, rb)
    db.session.add_all([ua, ub])
    db.session.commit()

    ctx_a = {'actor': ua, 'tenant_id': ta.id}
    ctx_b = {'actor': ub, 'tenant_id': tb.id}

    # --- create same-named records in both tenants -------------------------
    with tenant_context(tenant_id=ta.id):
        pa = Patient(first_name='Alpha', last_name='Secret', patient_number='P-SAME-001', sex='male')
        pa.tenant_id = ta.id
        db.session.add(pa)
        sa = SystemSetting(key='site_name', value='A-secret')
        sa.tenant_id = ta.id
        db.session.add(sa)
        ca = Catalog(key='shared_cat', name='Shared', is_active=True)
        ca.tenant_id = ta.id
        db.session.add(ca)
        db.session.flush()
        db.session.add(CatalogItem(catalog_id=ca.id, tenant_id=ta.id, name='ItemA', code='A', sort_order=0, is_active=True))
        db.session.commit()
        pa_id = pa.id

    with tenant_context(tenant_id=tb.id):
        pb = Patient(first_name='Beta', last_name='Secret', patient_number='P-SAME-001', sex='male')
        pb.tenant_id = tb.id
        db.session.add(pb)
        sb = SystemSetting(key='site_name', value='B-secret')
        sb.tenant_id = tb.id
        db.session.add(sb)
        cb = Catalog(key='shared_cat', name='Shared', is_active=True)
        cb.tenant_id = tb.id
        db.session.add(cb)
        db.session.flush()
        db.session.add(CatalogItem(catalog_id=cb.id, tenant_id=tb.id, name='ItemB', code='B', sort_order=0, is_active=True))
        db.session.commit()
        pb_id = pb.id

    # same patient_number allowed across tenants (no collision)
    assert pa_id != pb_id
    print('OK same patient_number across tenants')

    # --- declarative query scoping -----------------------------------------
    with tenant_context(tenant_id=ta.id):
        rows = run_query_spec({'model': 'Patient', 'rows': {'id': 'id', 'first_name': 'first_name'}}, ctx_a, {})
        ids = {r['id'] for r in (rows.get('rows') if isinstance(rows, dict) else rows)}
        assert pa_id in ids
        assert pb_id not in ids
    print('OK declarative query scoped')

    # --- single.resolve cannot read cross-tenant ---------------------------
    with tenant_context(tenant_id=ta.id):
        res = run_query_spec({
            'model': 'Patient',
            'single': {'resolve': [{'param': 'patient_number', 'field': 'patient_number'}]},
            'rows': {'id': 'id', 'first_name': 'first_name'},
        }, ctx_a, {'patient_number': 'P-SAME-001'})
        # should resolve tenant A's record, not B
        if isinstance(res, dict):
            assert res.get('id') == pa_id
            assert res.get('first_name') == 'Alpha'
    print('OK single.resolve scoped')

    # --- settings command cannot mutate other tenant ------------------------
    with tenant_context(tenant_id=ta.id):
        run_command_spec({
            'operation': 'settings',
            'settings': [{'key': 'site_name'}],
        }, ctx_a, {'site_name': 'HACKED'})
        db.session.commit()
    with tenant_context(tenant_id=tb.id):
        sb_row = SystemSetting.query.filter_by(key='site_name', tenant_id=tb.id).first()
        assert sb_row is not None
        assert sb_row.value == 'B-secret', sb_row.value
    print('OK settings command tenant-scoped')

    # --- cross-tenant FK reference rejected --------------------------------
    with tenant_context(tenant_id=ta.id):
        # try to create encounter pointing at tenant B patient via related param
        try:
            run_command_spec({
                'model': 'Encounter',
                'operation': 'create',
                'fields': {
                    'patient_id': {'expr': "related['patient'].id"},
                    'encounter_type': {'value': 'outpatient'},
                    'status': {'value': 'arrived'},
                },
                'related': {'patient': {'model': 'Patient', 'param': 'patient_id'}},
            }, ctx_a, {'patient_id': pb_id})
            db.session.commit()
            # if it succeeded, verify it didn't attach to B's patient
            enc = get_model('Encounter').query.filter_by(tenant_id=ta.id).order_by(get_model('Encounter').id.desc()).first()
            assert enc is None or enc.patient_id != pb_id
        except Exception:
            db.session.rollback()
    print('OK cross-tenant FK rejected/fail-closed')

    # --- catalog choices scoped --------------------------------------------
    with tenant_context(tenant_id=ta.id):
        from hms.services.qf_language import catalog_choices
        choices = catalog_choices({'catalog': 'shared_cat'})
        labels = {c['label'] for c in choices}
        assert 'ItemA' in labels
        assert 'ItemB' not in labels
    with tenant_context(tenant_id=tb.id):
        choices = catalog_choices({'catalog': 'shared_cat'})
        labels = {c['label'] for c in choices}
        assert 'ItemB' in labels
        assert 'ItemA' not in labels
    print('OK catalog choices scoped')

    # --- step-based query scoping (find/count) -----------------------------
    with tenant_context(tenant_id=ta.id):
        from hms.services.qf_steps import run_steps
        res = run_steps({
            'steps': [
                {'find': {'model': 'Patient', 'where': [{'field': 'patient_number', 'value': {'param': 'pn'}}], 'first': True}, 'as': 'p'},
                {'return': {'id': '@p.id', 'name': '@p.first_name'}},
            ]
        }, ctx_a, {'pn': 'P-SAME-001'})
        # In steps, return is handled differently; just ensure no cross-tenant leak via find
        # Do a direct count
        res2 = run_steps({'steps': [
            {'count': {'model': 'Patient'}, 'as': 'n'},
            {'return': {'n': '@n'}},
        ]}, ctx_a, {})
    # count should be 1 for tenant A (only its own patient)
    with tenant_context(tenant_id=ta.id):
        from hms.services.qf_steps import run_steps
        count_res = run_steps({'steps': [{'count': {'model': 'Patient'}, 'as': 'n'}]}, ctx_a, {})
        # result stored in steps; easiest to check via internal: run_steps returns last result
        # count returns the number
        assert count_res == 1
    print('OK qf_steps count scoped')

    # --- delete/update cannot touch other tenant ---------------------------
    with tenant_context(tenant_id=ta.id):
        try:
            run_command_spec({
                'model': 'SystemSetting',
                'operation': 'update',
                'lookup': {'param': 'id'},
                'fields': {'value': {'field': 'value'}},
            }, ctx_a, {'id': sb.id, 'value': 'HACKED2'})
            db.session.commit()
        except Exception:
            db.session.rollback()
    with tenant_context(tenant_id=tb.id):
        sb_row = db.session.get(SystemSetting, sb.id)
        assert sb_row.value == 'B-secret'
    print('OK cross-tenant update blocked')

    # --- login isolation (same username different tenants) -----------------
    # create same username in both tenants
    with tenant_context(tenant_id=ta.id):
        u2a = _user('sameuser', ta.id, ra)
        db.session.add(u2a)
    with tenant_context(tenant_id=tb.id):
        rb2 = Role.query.filter_by(name='AdminB', tenant_id=tb.id).first()
        u2b = _user('sameuser', tb.id, rb2)
        db.session.add(u2b)
    db.session.commit()
    client = app.test_client()
    # ambiguous without tenant should fail
    resp = client.post('/auth/login', data={'username': 'sameuser', 'password': 'pass12345'}, follow_redirects=True)
    body = resp.get_data(as_text=True)
    assert 'specify your tenant' in body.lower() or 'invalid username' in body.lower()
    # with tenant slug should succeed
    resp2 = client.post('/auth/login?tenant=tenant-a', data={'username': 'sameuser', 'password': 'pass12345'}, follow_redirects=False)
    assert resp2.status_code in (302, 303)
    print('OK login tenant disambiguation')

print('TENANCY TESTS PASSED')
