"""Typed settings and feature flags regressions (issue #65)."""
import os
import sys
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import AuditLog, SystemSetting, User
from hms.services.qf_models import get_model
from hms.services.qf_settings import (
    SettingError, FlagError,
    clear_registry_cache, load_settings_registry,
    resolve_setting, setting, get_int, set_setting, clear_setting_override,
    setting_json, all_settings, mask_value,
    is_flag_enabled, evaluate_flag, set_flag_override, clear_flag_override,
    list_settings, list_flags,
)
from hms.services.qf_language import run_command_spec, run_query_spec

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
    # Ensure tables exist for isolated runs.
    SettingOverrides = get_model('SettingOverrides') or get_model('SettingOverride')
    FeatureFlagOverrides = get_model('FeatureFlagOverrides') or get_model('FeatureFlagOverride')
    assert SettingOverrides is not None, 'SettingOverrides model must exist (table setting_overrides)'
    assert FeatureFlagOverrides is not None, 'FeatureFlagOverrides model must exist (table feature_flag_overrides)'
    db.create_all()

    admin = User.query.filter_by(username='admin').first()
    context = {'actor': admin}

    # --- Registry / defaults ------------------------------------------------
    clear_registry_cache()
    reg = load_settings_registry(force=True)
    assert 'waiting_alarm_minutes' in reg['settings']
    assert reg['settings']['waiting_alarm_minutes']['default'] == 30
    assert 'strict_waiting_alarm' in reg['flags']

    # Schema default returned when no DB row exists (FSO regression).
    row = SystemSetting.query.filter_by(key='waiting_alarm_minutes').first()
    if row:
        db.session.delete(row)
        db.session.commit()
    assert setting('waiting_alarm_minutes') == 30
    assert get_int('waiting_alarm_minutes', 0) == 30
    # explicit caller default is fallback only when schema has no default
    assert setting('no_such_key_with_default', 'fallback') == 'fallback'
    assert setting('waiting_alarm_minutes', 999) == 30

    # --- Type validation ----------------------------------------------------
    try:
        set_setting('waiting_alarm_minutes', 'not-a-number', actor=admin)
    except SettingError as exc:
        assert 'integer' in str(exc).lower()
    else:
        raise AssertionError('invalid int must be rejected')

    try:
        set_setting('ui_theme', 'neon', actor=admin)
    except SettingError as exc:
        assert 'one of' in str(exc).lower()
    else:
        raise AssertionError('invalid enum must be rejected')

    # --- Secret encryption + masking ----------------------------------------
    secret_value = 'super-secret-token-123'
    set_setting('example_secret_api_key', secret_value, actor=admin)
    db.session.commit()
    stored = SystemSetting.query.filter_by(key='example_secret_api_key').first()
    assert stored is not None
    assert stored.value != secret_value
    assert stored.value.startswith('enc:v1:')
    # service returns decrypted value for authorized runtime use
    assert resolve_setting('example_secret_api_key') == secret_value
    # JSON/UI view is masked
    assert setting_json('example_secret_api_key') == '********'
    masked_rows = {r['key']: r for r in list_settings()}
    assert masked_rows['example_secret_api_key']['value'] == '********'
    # legacy plaintext secret is accepted (migration path)
    legacy = SystemSetting.query.filter_by(key='example_secret_api_key').first()
    legacy.value = 'plain-legacy-secret'
    db.session.commit()
    assert resolve_setting('example_secret_api_key') == 'plain-legacy-secret'
    assert setting_json('example_secret_api_key') == '********'
    # set again to re-encrypt
    set_setting('example_secret_api_key', secret_value, actor=admin)
    db.session.commit()
    assert SystemSetting.query.filter_by(key='example_secret_api_key').first().value.startswith('enc:v1:')

    # --- Precedence system < tenant < user ---------------------------------
    set_setting('ui_theme', 'light', scope='system', actor=admin)
    set_setting('ui_theme', 'dark', scope='tenant', tenant_id='tenant-a', actor=admin)
    set_setting('ui_theme', 'system', scope='user', user_id=admin.id, actor=admin)
    db.session.commit()
    assert resolve_setting('ui_theme') == 'light'
    assert resolve_setting('ui_theme', tenant_id='tenant-a') == 'dark'
    assert resolve_setting('ui_theme', tenant_id='tenant-a', user_id=admin.id) == 'system'
    # user override for another user falls back to tenant
    assert resolve_setting('ui_theme', tenant_id='tenant-a', user_id=999999) == 'dark'

    # page scope is accepted and addressable
    set_setting('ui_theme', 'dark', scope='page', scope_id='home.dashboard', actor=admin)
    db.session.commit()
    assert resolve_setting('ui_theme', page='home.dashboard') == 'dark'

    # clear override
    assert clear_setting_override('ui_theme', scope='user', user_id=admin.id, actor=admin) is True
    db.session.commit()
    assert resolve_setting('ui_theme', tenant_id='tenant-a', user_id=admin.id) == 'dark'

    # scope metadata enforcement
    try:
        set_setting('ui_theme', 'dark', scope='tenant', actor=admin)
    except SettingError:
        pass
    else:
        raise AssertionError('tenant scope without scope_id must fail')

    # system-scoped setting cannot be overridden by tenant/user unless allowed
    try:
        set_setting('waiting_alarm_minutes', 15, scope='tenant', tenant_id='tenant-a', actor=admin)
    except SettingError:
        pass
    else:
        raise AssertionError('system-only setting must reject tenant override')

    # --- Env override (documented) -----------------------------------------
    os.environ['QF_SETTING__WAITING_ALARM_MINUTES'] = '45'
    clear_registry_cache()
    assert resolve_setting('waiting_alarm_minutes') == 45 or resolve_setting('waiting_alarm_minutes') == '45'
    os.environ.pop('QF_SETTING__WAITING_ALARM_MINUTES', None)
    clear_registry_cache()

    # --- Flag rollout determinism ------------------------------------------
    # deterministic for same subject
    set_flag_override('new_reports_ui', scope='tenant', tenant_id='tenant-x', percentage=50, enabled=True, actor=admin)
    db.session.commit()
    v1 = is_flag_enabled('new_reports_ui', tenant_id='tenant-x')
    v2 = is_flag_enabled('new_reports_ui', tenant_id='tenant-x')
    assert v1 == v2
    # percentage 100/0 boundaries
    set_flag_override('new_reports_ui', scope='tenant', tenant_id='tenant-all', percentage=100, enabled=True, actor=admin)
    set_flag_override('new_reports_ui', scope='tenant', tenant_id='tenant-none', percentage=0, enabled=True, actor=admin)
    db.session.commit()
    assert is_flag_enabled('new_reports_ui', tenant_id='tenant-all') is True
    assert is_flag_enabled('new_reports_ui', tenant_id='tenant-none') is False

    # --- Schedule before percentage (FSO regression) ------------------------
    now = datetime(2026, 6, 1, tzinfo=timezone.utc)
    # end_at in past must disable even with 100%
    set_flag_override('new_reports_ui', scope='tenant', tenant_id='tenant-old', percentage=100, enabled=True,
                      end_at='2000-01-01T00:00:00Z', actor=admin)
    # start_at in future must disable even with 100%
    set_flag_override('new_reports_ui', scope='tenant', tenant_id='tenant-future', percentage=100, enabled=True,
                      start_at='2999-01-01T00:00:00Z', actor=admin)
    db.session.commit()
    assert is_flag_enabled('new_reports_ui', tenant_id='tenant-old', now=now) is False
    assert is_flag_enabled('new_reports_ui', tenant_id='tenant-future', now=now) is False
    # active window allows
    set_flag_override('new_reports_ui', scope='tenant', tenant_id='tenant-active', percentage=100, enabled=True,
                      start_at='2026-01-01T00:00:00Z', end_at='2026-12-31T23:59:59Z', actor=admin)
    db.session.commit()
    assert is_flag_enabled('new_reports_ui', tenant_id='tenant-active', now=now) is True
    # timezone-aware timestamps accepted
    aware_now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone(timedelta(hours=3)))
    assert is_flag_enabled('new_reports_ui', tenant_id='tenant-active', now=aware_now) is True

    # --- Kill switch --------------------------------------------------------
    set_flag_override('new_reports_ui', scope='tenant', tenant_id='tenant-kill', enabled=True,
                      percentage=100, kill_switch=True, actor=admin)
    db.session.commit()
    assert is_flag_enabled('new_reports_ui', tenant_id='tenant-kill') is False

    # --- Default not suppressed (FSO regression) ----------------------------
    # strict_waiting_alarm default is true in registry
    assert is_flag_enabled('strict_waiting_alarm') is True
    assert is_flag_enabled('unknown_flag_no_registry', default=None) is False
    assert is_flag_enabled('unknown_flag_no_registry', default=True) is True

    # --- Audit --------------------------------------------------------------
    before = AuditLog.query.count()
    set_setting('timezone', 'Africa/Addis_Ababa', actor=admin)
    db.session.commit()
    after = AuditLog.query.count()
    assert after >= before + 1
    last = AuditLog.query.order_by(AuditLog.id.desc()).first()
    assert last.table_name in ('system_settings', 'setting_overrides')
    assert (last.new_values or {}).get('key') == 'timezone'

    # --- Declarative command path (admin/page write) ------------------------
    result = run_command_spec({
        'operation': 'setting_set',
        'permission': 'manage_system',
    }, context, {'key': 'waiting_alarm_minutes', 'value': '35', 'scope': 'system'})
    db.session.commit()
    assert result['key'] == 'waiting_alarm_minutes'
    assert int(resolve_setting('waiting_alarm_minutes')) == 35

    # flag_set command
    result = run_command_spec({
        'operation': 'flag_set',
        'permission': 'manage_system',
    }, context, {'key': 'new_reports_ui', 'scope': 'tenant', 'tenant_id': 'tenant-cmd',
                'enabled': 'true', 'percentage': '100'})
    db.session.commit()
    assert result['enabled'] is True
    assert is_flag_enabled('new_reports_ui', tenant_id='tenant-cmd') is True

    # clear via command
    result = run_command_spec({
        'operation': 'flag_set',
        'permission': 'manage_system',
    }, context, {'key': 'new_reports_ui', 'scope': 'tenant', 'tenant_id': 'tenant-cmd',
                'clear_override': 'true'})
    db.session.commit()
    assert result['cleared'] is True

    # --- Existing settings operation compat ---------------------------------
    result = run_command_spec({
        'operation': 'settings',
        'permission': 'manage_system',
        'settings': [
            {'key': 'waiting_alarm_minutes', 'integer': True},
            {'key': 'timezone'},
        ],
    }, context, {'waiting_alarm_minutes': '30', 'timezone': 'UTC'})
    db.session.commit()
    assert result['saved'] == 2
    assert int(resolve_setting('waiting_alarm_minutes')) == 30
    assert resolve_setting('timezone') == 'UTC'

    # invalid integer rejected by typed/legacy path
    try:
        run_command_spec({
            'operation': 'settings',
            'permission': 'manage_system',
            'settings': [{'key': 'waiting_alarm_minutes', 'integer': True}],
        }, context, {'waiting_alarm_minutes': 'abc'})
    except Exception as exc:
        assert 'whole number' in str(exc).lower() or 'integer' in str(exc).lower()
    else:
        raise AssertionError('invalid integer must fail')

print('OK qf typed settings/flags')
