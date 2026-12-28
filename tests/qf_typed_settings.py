"""Typed settings and feature-flag regressions (P1.29)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import AuditLog, SystemSetting, User
from hms.services.qf_language import WorkflowError, run_command_spec, run_query_spec, safe_eval
from hms.services.qf_typed_settings import (
    clear_registry_cache,
    describe_setting,
    evaluate_flag,
    get_int,
    get_setting,
    list_flags_for_admin,
    list_settings_for_admin,
    resolve_setting,
    set_flag_override,
    set_setting,
    validate_setting,
)

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)


def get(path):
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
    body = response.get_data(as_text=True)
    assert 'Traceback' not in body, path
    return body


with app.app_context():
    clear_registry_cache()
    admin = User.query.filter_by(username='admin').first()
    actor_id = admin.id if admin else None

    # --- type validation / defaults / precedence / env override ----------------
    spec_wait = describe_setting('waiting_alarm_minutes')
    assert spec_wait['type'] == 'int'
    assert spec_wait['default'] == 30
    assert spec_wait['known'] is True

    # default resolves when no row
    row = SystemSetting.query.filter_by(key='waiting_alarm_minutes').first()
    if row:
        db.session.delete(row)
        db.session.commit()
    assert get_int('waiting_alarm_minutes', 30) == 30
    assert resolve_setting('waiting_alarm_minutes', default=30) == 30

    # invalid value rejected
    bad = validate_setting('waiting_alarm_minutes', 'nope')
    assert bad['valid'] is False
    assert 'whole number' in bad['error']

    # set + read typed value
    set_setting('waiting_alarm_minutes', 45, actor_id=actor_id)
    db.session.commit()
    assert get_int('waiting_alarm_minutes', 30) == 45
    assert get_setting('waiting_alarm_minutes', '30') == '45'

    # env override wins over system
    os.environ['QF_SETTING_WAITING_ALARM_MINUTES'] = '12'
    clear_registry_cache()
    assert get_int('waiting_alarm_minutes', 30) == 12
    resolved = resolve_setting('waiting_alarm_minutes', include_source=True)
    assert resolved['source'] == 'env'
    assert resolved['value'] == 12
    del os.environ['QF_SETTING_WAITING_ALARM_MINUTES']
    clear_registry_cache()
    assert get_int('waiting_alarm_minutes', 30) == 45

    # precedence: system < tenant < user
    from hms.services.qf_typed_settings import _override_model
    SettingOverride = _override_model()
    if SettingOverride is not None:
        set_setting('waiting_alarm_minutes', 20, actor_id=actor_id, scope='tenant', tenant_id='t1')
        set_setting('waiting_alarm_minutes', 10, actor_id=actor_id, scope='user', user_id='u1')
        db.session.commit()
        assert resolve_setting('waiting_alarm_minutes', tenant_id='t1', user_id='u2') == 20
        assert resolve_setting('waiting_alarm_minutes', tenant_id='t1', user_id='u1') == 10
        # env still wins
        os.environ['QF_SETTING_WAITING_ALARM_MINUTES'] = '5'
        clear_registry_cache()
        assert resolve_setting('waiting_alarm_minutes', tenant_id='t1', user_id='u1') == 5
        del os.environ['QF_SETTING_WAITING_ALARM_MINUTES']
        clear_registry_cache()

    # unknown keys keep legacy behavior
    SystemSetting.query.filter_by(key='legacy_custom').delete()
    db.session.commit()
    assert get_setting('legacy_custom', 'fallback') == 'fallback'
    db.session.add(SystemSetting(key='legacy_custom', value='hello'))
    db.session.commit()
    assert get_setting('legacy_custom', 'fallback') == 'hello'
    print('OK typed settings defaults/validation/precedence/env')

    # --- secret encryption + masking -------------------------------------------
    secret = set_setting('integrations.sms_api_key', 'super-secret-token', actor_id=actor_id)
    db.session.commit()
    stored = SystemSetting.query.filter_by(key='integrations.sms_api_key').first()
    assert stored is not None
    assert stored.value.startswith('enc:v1:')
    assert 'super-secret-token' not in (stored.value or '')
    # resolver returns plaintext for service use
    assert resolve_setting('integrations.sms_api_key') == 'super-secret-token'
    # admin/description masks
    desc = describe_setting('integrations.sms_api_key')
    assert desc['value'] != 'super-secret-token'
    assert 'token' in desc['value'] or '•' in desc['value']
    # expression masks
    masked = safe_eval("setting('integrations.sms_api_key')", {})
    assert masked != 'super-secret-token'
    assert '•' in str(masked)
    print('OK secret settings encrypted and masked')

    # --- feature flags determinism / percentage --------------------------------
    # default false
    assert evaluate_flag('new_patient_workspace', tenant_id='tenant-a') is False
    # percentage rollout deterministic
    # Create a synthetic spec via registry override by monkeypatching cache? Easier: use a flag from registry
    # ai_triage_assist has percentage 0, allow_roles [Admin,Doctor,Nurse]
    assert evaluate_flag('ai_triage_assist', role='Receptionist') is False
    assert evaluate_flag('ai_triage_assist', role='Doctor') is True
    # kill switch false + percentage 0 => default false for new_patient_workspace
    # Deterministic hash: same subject gives same answer
    r1 = evaluate_flag('new_patient_workspace', tenant_id='same-tenant')
    r2 = evaluate_flag('new_patient_workspace', tenant_id='same-tenant')
    assert r1 == r2

    # percentage rollout using a temp override in registry cache
    reg = clear_registry_cache() or None
    from hms.services.qf_typed_settings import load_registry
    registry = load_registry()
    registry['feature_flags']['test_rollout'] = {
        'key': 'test_rollout', 'default': False, 'percentage': 50,
        'rollout_subject': 'tenant',
    }
    # deterministic across calls
    results = [evaluate_flag('test_rollout', tenant_id=f'tenant-{i}') for i in range(20)]
    results2 = [evaluate_flag('test_rollout', tenant_id=f'tenant-{i}') for i in range(20)]
    assert results == results2
    # with 50% we should see both True and False over 20 tenants
    assert any(results) and not all(results)
    # kill switch wins
    registry['feature_flags']['test_rollout']['kill_switch'] = True
    assert evaluate_flag('test_rollout', tenant_id='tenant-1') is False
    # cleanup temp flag
    del registry['feature_flags']['test_rollout']
    clear_registry_cache()
    print('OK feature flag determinism/percentage/kill switch')

    # --- flag override + audit -------------------------------------------------
    before = AuditLog.query.count()
    set_flag_override('new_patient_workspace', True, actor_id=actor_id)
    db.session.commit()
    assert evaluate_flag('new_patient_workspace', tenant_id='any') is True
    after = AuditLog.query.count()
    assert after > before
    print('OK flag overrides audited')

    # --- declarative command/query specs --------------------------------------
    result = run_command_spec({
        'operation': 'setting_set', 'key': 'waiting_alarm_minutes',
        'permission': 'manage_system',
    }, {'actor': admin}, {'key': 'waiting_alarm_minutes', 'value': '33'})
    db.session.commit()
    assert get_int('waiting_alarm_minutes', 0) == 33
    rows = run_query_spec({'source': 'settings_registry', 'permission': 'manage_system'},
                          {'actor': admin}, {})
    assert any(r['key'] == 'waiting_alarm_minutes' for r in rows['rows'])
    flags = run_query_spec({'source': 'feature_flags', 'permission': 'manage_system'},
                           {'actor': admin}, {})
    assert any(r['key'] == 'new_patient_workspace' for r in flags['rows'])
    # flag_set command
    run_command_spec({'operation': 'flag_set', 'permission': 'manage_system'},
                     {'actor': admin}, {'key': 'new_patient_workspace', 'enabled': 'false'})
    db.session.commit()
    assert evaluate_flag('new_patient_workspace') is False
    # invalid typed value via command rejected
    try:
        run_command_spec({
            'operation': 'settings',
            'permission': 'manage_system',
            'settings': [{'key': 'waiting_alarm_minutes', 'integer': True}],
        }, {'actor': admin}, {'waiting_alarm_minutes': 'nope'})
        raise AssertionError('invalid int should fail')
    except WorkflowError:
        pass
    print('OK declarative settings/flag commands and queries')

    # --- expression helpers ----------------------------------------------------
    assert safe_eval("setting_int('waiting_alarm_minutes', 0)") == 33
    assert safe_eval("flag('new_patient_workspace')") is False
    print('OK setting/flag expression helpers')

# --- pages (admin UI) -------------------------------------------------------
body = get('/q/settings.flags')
assert 'Feature flags' in body
assert 'new_patient_workspace' in body
body = get('/q/settings.flags/registry')
assert 'waiting_alarm_minutes' in body
# secret masked in registry listing
assert 'super-secret-token' not in body
# page action write
resp = client.post('/q/settings.flags/action/settings.flag.set', data={
    'key': 'new_patient_workspace', 'enabled': 'true',
}, follow_redirects=True)
assert resp.status_code == 200
with app.app_context():
    assert evaluate_flag('new_patient_workspace') is True
resp = client.post('/q/settings.flags/action/settings.registry.set', data={
    'key': 'waiting_alarm_minutes', 'value': '55',
}, follow_redirects=True)
assert resp.status_code == 200
with app.app_context():
    assert get_int('waiting_alarm_minutes', 0) == 55
print('OK settings/flags admin pages read/write')

# existing settings pages still work
body = get('/q/settings.operations')
assert 'Waiting-room alarm' in body
body = get('/q/settings.organisation')
assert 'Hospital name' in body
# save still works
resp = client.post('/q/settings.operations/action/settings.operations.save', data={
    'waiting_alarm_minutes': '44',
    'task_before_minutes': '15',
    'task_after_minutes': '15',
    'procedure_warning_minutes': '20',
    'timezone': 'UTC',
    'hospital_name': 'HealthOS Hospital',
    'country': 'Ethiopia',
    'phone': '',
    'address': '',
    'bed_count': '0',
    'mrn_first_number': '80000000',
    'mrn_digits': '8',
}, follow_redirects=True)
assert resp.status_code == 200
with app.app_context():
    assert get_int('waiting_alarm_minutes', 0) == 44
print('OK existing settings pages compatible')

print('TYPED SETTINGS TEST PASSED')
