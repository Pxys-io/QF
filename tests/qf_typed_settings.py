"""Plan/P1.29 typed settings and feature flags proof.

Run:
    DATABASE_URL=sqlite:////tmp/qf-typed-settings.db .venv/bin/python tests/qf_typed_settings.py
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

DB_PATH = Path('/tmp/qf-typed-settings.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB_PATH) + suffix).unlink(missing_ok=True)

os.environ['DATABASE_URL'] = f'sqlite:///{DB_PATH}'
os.environ.pop('QF_SETTING__WAITING_ALARM_MINUTES', None)
os.environ.pop('QF_SETTING__SMTP_PASSWORD', None)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import hms.models  # noqa: E402,F401
from hms import create_app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.services.qf_models import get_model  # noqa: E402
from hms.services.qf_typed_settings import (  # noqa: E402
    SettingError,
    clear_flag_override,
    get_setting,
    list_flags,
    list_settings,
    qf_flag_clear,
    qf_flag_set,
    qf_flags_list,
    qf_setting_set,
    qf_settings_detail,
    qf_settings_registry,
    resolve_flag,
    resolve_setting,
    set_flag_override,
    set_setting,
    setting_compat,
    validate_registry,
)

import manage  # noqa: E402

manage.init_db(reset=True)
app = create_app()

with app.app_context():
    SystemSetting = get_model('SystemSetting')
    SettingOverrides = get_model('SettingOverrides')
    FeatureFlagOverrides = get_model('FeatureFlagOverrides')
    AuditLog = get_model('AuditLog')
    assert SystemSetting is not None
    assert SettingOverrides is not None, 'SettingOverrides model missing'
    assert FeatureFlagOverrides is not None, 'FeatureFlagOverrides model missing'

    # Registry validates.
    errs = validate_registry()
    assert errs == [], errs
    print('OK registry validates')

    # --- setting precedence (system < tenant < user < page) ---------------
    User = get_model('User')
    admin = User.query.filter_by(username='admin').first()
    doctor = User.query.filter_by(username='doctor').first()
    user_a = admin.id
    user_b = doctor.id if doctor else admin.id + 999
    # ensure a second distinct user exists
    if user_b == user_a:
        extra = User(username='doctor2', email='doctor2@example.com', password_hash='x',
                     first_name='Doc', last_name='Two', role_id=admin.role_id, active=True)
        db.session.add(extra); db.session.flush(); user_b = extra.id

    # system default from registry
    r = resolve_setting('ui_theme')
    assert r['raw_value'] == 'light' and r['source'] in ('registry_default', 'default', 'legacy')
    # set system
    set_setting('ui_theme', 'light', scope='system')
    r = resolve_setting('ui_theme', tenant_id=1, user_id=user_a)
    assert r['raw_value'] == 'light'
    assert r['source'] in ('legacy', 'system')
    # tenant override
    set_setting('ui_theme', 'dark', scope='tenant', tenant_id=1)
    r = resolve_setting('ui_theme', tenant_id=1, user_id=user_a)
    assert r['raw_value'] == 'dark' and r['source'] == 'tenant'
    # user override
    set_setting('ui_theme', 'system', scope='user', tenant_id=1, user_id=user_a)
    r = resolve_setting('ui_theme', tenant_id=1, user_id=user_a)
    assert r['raw_value'] == 'system' and r['source'] == 'user'
    # other user falls back to tenant
    r = resolve_setting('ui_theme', tenant_id=1, user_id=user_b)
    assert r['raw_value'] == 'dark' and r['source'] == 'tenant'
    # page override resolves
    set_setting('ui_theme', 'dark', scope='page', tenant_id=1, user_id=user_a, page_key='home.dashboard')
    r = resolve_setting('ui_theme', tenant_id=1, user_id=user_a, page_key='home.dashboard')
    assert r['raw_value'] == 'dark' and r['source'] == 'page'
    # non-matching page falls back to user
    r = resolve_setting('ui_theme', tenant_id=1, user_id=user_a, page_key='other.page')
    assert r['raw_value'] == 'system' and r['source'] == 'user'
    print('OK precedence system<tenant<user<page')

    # --- scope enforcement -------------------------------------------------
    try:
        set_setting('waiting_alarm_minutes', 15, scope='tenant', tenant_id=1)
        raise AssertionError('system-scoped setting accepted tenant override')
    except SettingError as exc:
        assert 'system-scoped' in str(exc)
    print('OK system-scoped rejects tenant override')

    # --- type validation ---------------------------------------------------
    try:
        set_setting('waiting_alarm_minutes', 'not-a-number', scope='system')
        raise AssertionError('invalid int accepted')
    except SettingError as exc:
        assert 'integer' in str(exc).lower()
    print('OK invalid int rejected')

    # --- env override ------------------------------------------------------
    os.environ['QF_SETTING__WAITING_ALARM_MINUTES'] = '77'
    # clear app registry cache if any
    app.extensions.pop('qf_typed_settings', None)
    r = resolve_setting('waiting_alarm_minutes')
    assert str(r['raw_value']) == '77' or r['raw_value'] == 77
    assert r['source'] == 'env'
    os.environ.pop('QF_SETTING__WAITING_ALARM_MINUTES', None)
    app.extensions.pop('qf_typed_settings', None)
    print('OK env override')

    # --- secrets encrypted/masked -----------------------------------------
    set_setting('smtp_password', 's3cret!', scope='system')
    # DB should not contain plaintext
    row = SystemSetting.query.filter_by(key='smtp_password').first()
    assert row is not None
    assert row.value != 's3cret!'
    assert 's3cret' not in (row.value or '')
    assert row.value.startswith('enc:')
    # resolve masks when requested
    r = resolve_setting('smtp_password', mask_secrets=True)
    assert r['value'] == '********'
    assert r['raw_value'] == 's3cret!'
    assert r['secret'] is True
    # list masks
    items = list_settings()
    smtp = [i for i in items if i['key'] == 'smtp_password'][0]
    assert smtp['value'] == '********'
    # command returns masked
    cmd = qf_setting_set({}, {'key': 'smtp_password', 'value': 's3cret2!', 'scope': 'system'})
    assert cmd['value'] == '********'
    assert cmd['masked'] is True
    # detail/query returns masked
    detail = qf_settings_detail({}, {'key': 'smtp_password'})
    assert detail['value'] == '********'
    reg = qf_settings_registry({}, {})
    smtp2 = [i for i in reg['items'] if i['key'] == 'smtp_password'][0]
    assert smtp2['value'] == '********'
    # legacy plaintext secret accepted (from system override row)
    ovr = SettingOverrides.query.filter_by(key='smtp_password', scope='system').first()
    assert ovr is not None
    ovr.value = 'legacy-plain'
    ovr.is_encrypted = False
    db.session.add(ovr)
    # also set legacy row to plaintext
    row.value = 'legacy-plain'
    db.session.commit()
    app.extensions.pop('qf_typed_settings', None)
    r = resolve_setting('smtp_password', mask_secrets=True)
    assert r['raw_value'] == 'legacy-plain'
    assert r['value'] == '********'
    # and accepted from pure legacy SystemSetting when no override row exists
    SettingOverrides.query.filter_by(key='smtp_password').delete()
    db.session.commit()
    r = resolve_setting('smtp_password', mask_secrets=True)
    assert r['raw_value'] == 'legacy-plain'
    assert r['source'] == 'legacy'
    print('OK secret encrypted/masked and legacy plaintext accepted')

    # --- unknown legacy key compat ----------------------------------------
    # unknown key not in registry should still be readable/writable via legacy path
    row = SystemSetting(key='legacy_custom', value='hello')
    db.session.add(row)
    db.session.commit()
    assert setting_compat('legacy_custom') == 'hello'
    assert setting_compat('missing_key', 'fallback') == 'fallback'
    # typed get for unknown key returns default/fallback
    assert get_setting('totally_unknown', 'x') == 'x'
    print('OK unknown legacy key compat')

    # --- feature flags -----------------------------------------------------
    # default not suppressed
    r = resolve_flag('strict_waiting_alarm')
    assert r['enabled'] is True
    assert r['source'] == 'registry'
    assert r['default'] is True

    # default false, tenant override true
    r = resolve_flag('new_reports_ui', tenant_id=1)
    assert r['enabled'] is False
    assert r['source'] == 'registry'
    set_flag_override('new_reports_ui', scope='tenant', tenant_id=1,
                      enabled=True, rollout_percentage=100)
    r = resolve_flag('new_reports_ui', tenant_id=1)
    assert r['enabled'] is True
    assert r['source'] == 'tenant'
    # other tenant unaffected
    r = resolve_flag('new_reports_ui', tenant_id=2)
    assert r['enabled'] is False
    assert r['source'] == 'registry'
    print('OK flag default/source/tenant override')

    # deterministic rollout stable for same subject
    set_flag_override('new_reports_ui', scope='tenant', tenant_id=3,
                      enabled=True, rollout_percentage=37)
    results = [resolve_flag('new_reports_ui', tenant_id=3)['enabled'] for _ in range(10)]
    assert len(set(results)) == 1, results
    # different subjects can differ (statistically) - just ensure determinism
    r1 = resolve_flag('new_reports_ui', tenant_id=3)['enabled']
    r2 = resolve_flag('new_reports_ui', tenant_id=3)['enabled']
    assert r1 == r2
    print('OK deterministic rollout stable')

    # schedule evaluated before rollout
    now = datetime.now(timezone.utc)
    set_flag_override('new_reports_ui', scope='tenant', tenant_id=4,
                      enabled=True, rollout_percentage=100,
                      start_at=now + timedelta(hours=1),
                      end_at=now + timedelta(hours=2))
    r = resolve_flag('new_reports_ui', tenant_id=4, now=now)
    assert r['enabled'] is False and r['reason'] == 'schedule_inactive'
    r = resolve_flag('new_reports_ui', tenant_id=4, now=now + timedelta(hours=1, minutes=30))
    assert r['enabled'] is True
    # kill switch wins
    set_flag_override('new_reports_ui', scope='tenant', tenant_id=5,
                      enabled=True, rollout_percentage=100, kill_switch=True)
    r = resolve_flag('new_reports_ui', tenant_id=5)
    assert r['enabled'] is False and r['reason'] == 'kill_switch'
    print('OK schedule before rollout and kill switch')

    # flags query via service
    out = qf_flags_list({}, {'tenant_id': 1})
    assert any(i['key'] == 'new_reports_ui' and i['enabled'] is True and i['source'] == 'tenant'
               for i in out['items'])
    # command adapters
    res = qf_flag_set({}, {'key': 'new_reports_ui', 'scope': 'tenant', 'tenant_id': 6,
                           'enabled': 'true', 'rollout_percentage': 100})
    assert res['enabled'] is True
    res = qf_flag_clear({}, {'key': 'new_reports_ui', 'scope': 'tenant', 'tenant_id': 6})
    assert res['source'] in ('registry', 'system')
    print('OK flags query/commands')

    # --- audit rows recorded ----------------------------------------------
    audits = AuditLog.query.filter(AuditLog.table_name.in_(['system_settings', 'feature_flag_overrides'])).all()
    assert len(audits) >= 1
    # should have setting and flag audit entries
    tables = {a.table_name for a in audits}
    assert 'system_settings' in tables
    assert 'feature_flag_overrides' in tables
    # secret value not leaked in audit
    for a in audits:
        nv = a.new_values or ''
        assert 's3cret!' not in nv
        assert 's3cret2!' not in nv
    print(f'OK audit rows recorded ({len(audits)} rows)')

    print('OK qf typed settings/flags')
