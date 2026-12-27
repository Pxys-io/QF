"""Qrokflow localization, i18n and RTL acceptance tests.

Covers the #8 acceptance criteria end to end:

* locale negotiation (URL, session, user preference, Accept-Language, fallback)
* runtime translation of navigation, ERP pages, form labels/help, validation
  messages and localized email/notification templates wired to a QF command
* catalog metadata (fallback, RTL, plural forms, missing-key report)
* locale-aware number/money/date/datetime formatting and expression helpers
* RTL markup + stylesheet switching in the HMS, auth and standalone builder
  shells
* builder translation-catalog create/edit/export/import, project ZIP round-trip
  and the language manifest/docs surface

Runs against an isolated SQLite database and isolated builder projects dir.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import date, datetime
from io import BytesIO
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DB = Path('/tmp/qf-i18n.db')
PROJECTS = Path('/tmp/qf-i18n-builder-projects')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB) + suffix).unlink(missing_ok=True)
shutil.rmtree(PROJECTS, ignore_errors=True)

ENV = {
    **os.environ,
    'DATABASE_URL': f'sqlite:///{DB}',
    'QF_AUTO_MIGRATE': '0',
    'QF_PROJECTS_DIR': str(PROJECTS),
    'TZ': 'UTC',
}
for stray in ('QF_LOCALES_DIR', 'QF_PAGES_DIR', 'QF_APP_DIR', 'QF_DB_DIR',
              'QF_DB_MANIFEST', 'QF_SEED_PROFILE', 'QF_PACKS',
              'QF_APP_CONFIG', 'QF_NAVIGATION'):
    ENV.pop(stray, None)
os.environ.update(ENV)
subprocess.run([sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
               cwd=ROOT, env=ENV, check=True, capture_output=True, text=True)

sys.path.insert(0, str(ROOT))

from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.services.qf_i18n import (  # noqa: E402
    I18nError, catalog_metadata, catalog_path, clear_cache, current_locale,
    enabled_locales, format_date, format_datetime, format_money,
    format_number, is_rtl, load_catalog_raw, locale_chain, localize_definition,
    missing_key_report, negotiate_locale, ngettext, normalize_locale,
    render_email, render_notification, send_notification, t, validate_locale,
)
from hms.services.qf_models import get_model  # noqa: E402
from hms.services.qf_language import run_command_spec  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False

# ===========================================================================
# 1. Locale codes, catalog metadata, validation, path safety
# ===========================================================================
assert normalize_locale('EN') == 'en'
assert normalize_locale('ar_sa') == 'ar-sa'
assert normalize_locale('ar-EG') == 'ar-eg'
assert normalize_locale('../../tmp/evil') is None
assert normalize_locale('en/us') is None
assert normalize_locale('') is None
assert normalize_locale(None) is None
for bad in (None, '', '../evil', 'ar/../../x', 'en us'):
    try:
        validate_locale(bad)
    except I18nError:
        pass
    else:
        raise AssertionError(f'locale {bad!r} must be rejected')

try:
    catalog_path('../../tmp/evil')
except I18nError:
    pass
else:
    raise AssertionError('catalog_path must reject path traversal')
assert load_catalog_raw('../../tmp/evil') is None
assert enabled_locales()[0] == 'en' and 'ar' in enabled_locales()
assert is_rtl('ar') is True and is_rtl('en') is False
meta_ar = catalog_metadata('ar')
assert meta_ar['direction'] == 'rtl' and meta_ar['rtl'] is True
assert meta_ar['fallback'] == 'en'
assert catalog_metadata('en')['direction'] == 'ltr'
assert locale_chain('ar')[:2] == ['ar', 'en']
assert locale_chain('en') == ['en']
assert len(meta_ar['messages']) > 100
print('OK locale codes, metadata fallback/RTL and path-traversal guards')

# ===========================================================================
# 2. Temporary catalogs: pluralization, fallback, missing-key report
# ===========================================================================
previous_locales_dir = os.environ.get('QF_LOCALES_DIR')
with tempfile.TemporaryDirectory(dir='/tmp/opencode') as tmp:
    tmp = Path(tmp)
    (tmp / 'en.yaml').write_text(yaml.safe_dump({
        'locale': 'en', 'name': 'English', 'native_name': 'English',
        'direction': 'ltr',
        'messages': {
            'Hello': 'Hello',
            'only_en': 'Only English',
            'apple': 'apple',
            'apples': 'apples',
            'fruit': {'one': 'one fruit', 'other': '{count} fruits'},
        },
        'emails': {'welcome': {'subject': 'Welcome', 'body': 'Hi {name}'}},
        'notifications': {
            'welcome': {'title': 'Welcome', 'message': 'Hello {name}'},
        },
    }, sort_keys=False, allow_unicode=True), encoding='utf-8')
    (tmp / 'ar.yaml').write_text(yaml.safe_dump({
        'locale': 'ar', 'name': 'Arabic', 'native_name': 'العربية',
        'direction': 'rtl', 'fallback': 'en',
        'messages': {
            'Hello': 'مرحبا',
            'apple': 'تفاحة',
            'apples': '{count} تفاحات',
            'fruit': {'one': 'فاكهة', 'other': '{count} فواكه'},
        },
        'notifications': {
            'welcome': {'title': 'ترحيب', 'message': 'مرحبا {name}'},
        },
    }, sort_keys=False, allow_unicode=True), encoding='utf-8')
    os.environ['QF_LOCALES_DIR'] = str(tmp)
    clear_cache()
    try:
        assert t('Hello', 'ar') == 'مرحبا'
        # Missing in ar falls back to the declared en fallback catalog.
        assert t('only_en', 'ar') == 'Only English'
        # Missing everywhere falls back to the source string.
        assert t('Not in any catalog', 'ar') == 'Not in any catalog'
        assert t('Hello {name}', 'ar', name='Sara') == 'Hello Sara'
        # ngettext must not raise duplicate-keyword TypeError.
        assert ngettext('apple', 'apples', 1, 'ar') == 'تفاحة'
        assert ngettext('apple', 'apples', 3, 'ar') == '3 تفاحات'
        assert ngettext('fruit', 'fruit', 2, 'ar') == '2 فواكه'
        assert ngettext('apple', 'apples', 2, 'en') == 'apples'
        # Plural mapping with one/other and explicit form.
        assert localize_definition({
            'page': {'title': {'en': 'Patients', 'ar': 'المرضى'}},
            'views': {'v': {'fields': [
                {'key': 'name', 'label': 'Hello', 'label_key': 'Hello',
                 'help': {'en': 'Help', 'ar': 'مساعدة'}}]}},
        }, 'ar')['page']['title'] == 'المرضى'
        localized = localize_definition({
            'views': {'v': {'fields': [
                {'key': 'name', 'label': 'ignored', 'label_key': 'Hello',
                 'help': {'en': 'Help', 'ar': 'مساعدة'}}]}},
        }, 'ar')
        field = localized['views']['v']['fields'][0]
        assert field['label'] == 'مرحبا' and field['help'] == 'مساعدة'

        report_ar = missing_key_report('ar', source_locale='en', directory=tmp)
        assert report_ar['available'] is True and report_ar['valid'] is True
        assert 'only_en' in report_ar['missing']
        assert 'welcome' in report_ar['missing_emails']
        assert report_ar['missing_count'] >= 2
        report_zz = missing_key_report('zz', source_locale='en', directory=tmp)
        assert report_zz['available'] is False
        assert report_zz['missing_count'] >= 5
        assert 'Hello' in report_zz['missing']
        invalid_report = missing_key_report('../evil', source_locale='en',
                                             directory=tmp)
        assert invalid_report['valid'] is False

        email_ar = render_email('welcome', 'ar', name='Sara')
        # Missing ar email template falls back to the en catalog template.
        assert email_ar['missing'] is False
        assert email_ar['source_locale'] == 'en'
        assert email_ar['subject'] == 'Welcome' and email_ar['body'] == 'Hi Sara'
        missing_email = render_email('not_defined', 'ar')
        assert missing_email['missing'] is True and missing_email['body'] == ''
        notif_ar = render_notification('welcome', 'ar', name='Sara')
        assert notif_ar['title'] == 'ترحيب' and notif_ar['message'] == 'مرحبا Sara'

        # Catalog validation rejects malformed metadata/messages/templates.
        from hms.services.qf_i18n import validate_catalog_data
        bad_errors = validate_catalog_data({
            'locale': 'ar', 'direction': 'sideways', 'rtl': 'yes',
            'fallback': 'ar',
            'messages': {'k': 12},
            'emails': {'e': {'subject': 'Hi', 'bad_field': 'x'}},
        }, locale='fr')
        joined = ' '.join(bad_errors)
        assert 'direction' in joined and 'rtl' in joined
        assert 'does not match filename' in joined
        assert 'fallback' in joined and 'messages' in joined
        assert 'emails' in joined and 'unsupported field' in joined
    finally:
        clear_cache()
        if previous_locales_dir is None:
            os.environ.pop('QF_LOCALES_DIR', None)
        else:
            os.environ['QF_LOCALES_DIR'] = previous_locales_dir
        clear_cache()
print('OK pluralization, fallback chain, missing-key report and catalog validation')

# ===========================================================================
# 3. Formatting (numbers, money, dates) in en and ar with implicit locale
# ===========================================================================
assert format_number(1234.5, 'en') == '1,234.5'
assert format_number(1234.5, 'ar') == '١٬٢٣٤٫٥'
assert format_money(1234.5, 'en') == '1,234.50'
assert format_money(1234.5, 'ar') == '١٬٢٣٤٫٥٠ ر.س'
assert format_money(1234.5, 'ar', symbol='$') == '١٬٢٣٤٫٥٠ $'  # catalog position applies
assert format_date('2026-01-02', 'en') == '2026-01-02'
assert format_date('2026-01-02', 'ar') == '٠٢/٠١/٢٠٢٦'
assert format_date('2026-01-02', 'ar', fmt='DD MMMM YYYY') == '٠٢ يناير ٢٠٢٦'
assert format_datetime('2026-01-02T09:30:00', 'en') == '2026-01-02 09:30'
assert format_datetime('2026-01-02T09:30:00', 'ar') == '٠٢/٠١/٢٠٢٦ ٠٩:٣٠'
with app.test_request_context('/?lang=ar'):
    assert current_locale() == 'ar'
    assert format_number(1234.5) == '١٬٢٣٤٫٥'
with app.test_request_context('/?lang=en'):
    assert format_money(1234.5) == '1,234.50'
print('OK locale-aware number, money, date and datetime formatting')

# ===========================================================================
# 4. Locale negotiation: URL, session, user preference, Accept-Language
# ===========================================================================
client = app.test_client()

# URL param beats defaults and is remembered in the session.
response = client.get('/auth/login?lang=ar')
body = response.get_data(as_text=True)
assert response.status_code == 200
assert '<html lang="ar" dir="rtl"' in body
assert 'bootstrap.rtl.min.css' in body
assert 'تسجيل الدخول' in body and 'العربية' in body
assert 'dist/css/bootstrap.min.css' not in body
# Session remembers the language on the next request.
body = client.get('/auth/login').get_data(as_text=True)
assert '<html lang="ar" dir="rtl"' in body
# Explicit URL switches back to English.
body = client.get('/auth/login?lang=en').get_data(as_text=True)
assert '<html lang="en" dir="ltr"' in body
assert 'bootstrap-agent-dark-theme.min.css' in body
assert 'dist/css/bootstrap.rtl.min.css' not in body
# Invalid / unsupported / traversal locale params are ignored safely.
for bad in ('zz', '../../etc/passwd', 'en/us', ''):
    response = client.get(f'/auth/login?lang={bad}')
    assert response.status_code == 200
    assert 'Traceback' not in response.get_data(as_text=True)

# Accept-Language header negotiation on a fresh client.
header_client = app.test_client()
body = header_client.get(
    '/auth/login',
    headers={'Accept-Language': 'ar-EG,ar;q=0.9,en;q=0.8'}).get_data(as_text=True)
assert '<html lang="ar" dir="rtl"' in body

# Flask session negotiation on a fresh client.
session_client = app.test_client()
with session_client.session_transaction() as sess:
    sess['locale'] = 'ar'
assert '<html lang="ar" dir="rtl"' in session_client.get(
    '/auth/login').get_data(as_text=True)

# Unit check: authenticated user preference attribute (not a cookie placeholder).
with app.test_request_context('/auth/login'):
    class PrefActor:
        is_authenticated = True
        locale = 'ar'
    assert negotiate_locale(actor=PrefActor()) == 'ar'
    class NoActor:
        is_authenticated = False
        locale = 'ar'
    assert negotiate_locale(actor=NoActor()) == 'en'

# Unsupported Accept-Language falls back to default.
fallback_client = app.test_client()
assert negotiate_locale(
    req=app.test_request_context('/auth/login',
                                headers={'Accept-Language': 'de-DE'}).request
) == 'en'

# User preference persisted on the User model and used on a fresh login.
with app.app_context():
    User = get_model('User')
    admin = User.query.filter_by(username='admin').one()
    assert hasattr(admin, 'locale')
    admin.locale = None
    db.session.commit()
    admin_id = admin.id

pref_client = app.test_client()
pref_client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'})
response = pref_client.post('/q/api/locale', data={
    'locale': 'ar', 'next': '/auth/profile'}, follow_redirects=False)
assert response.status_code == 302 and response.headers['Location'].endswith('/auth/profile')
with app.app_context():
    admin = db.session.get(get_model('User'), admin_id)
    assert admin.locale == 'ar'

new_client = app.test_client()
new_client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'})
body = new_client.get('/q/patient.list').get_data(as_text=True)
assert '<html lang="ar" dir="rtl"' in body and 'الدليل' in body
assert new_client.get('/q/api/locale').get_json()['locale'] == 'ar'
# Session preference overrides saved user preference; URL overrides both.
with new_client.session_transaction() as sess:
    sess['locale'] = 'en'
body = new_client.get('/q/patient.list').get_data(as_text=True)
assert '<html lang="en" dir="ltr"' in body and 'Directory' in body
body = new_client.get('/q/patient.list?lang=ar').get_data(as_text=True)
assert '<html lang="ar" dir="rtl"' in body and 'الدليل' in body

# Invalid locale to the preference endpoint is a clean 400, never a 500.
response = new_client.post('/q/api/locale', json={'locale': '../../tmp/evil'})
assert response.status_code == 400 and 'error' in response.get_json()
with app.app_context():
    admin = db.session.get(get_model('User'), admin_id)
    admin.locale = None
    db.session.commit()
print('OK locale negotiation: URL, session, user preference and headers')

# ===========================================================================
# 5. Runtime translation: nav, ERP page, form labels/help, validation
# ===========================================================================
client = app.test_client()
response = client.post('/auth/login?lang=ar',
                       data={'username': 'admin', 'password': 'wrong'},
                       follow_redirects=True)
body = response.get_data(as_text=True)
assert 'اسم المستخدم أو كلمة المرور غير صحيحة' in body
assert 'Invalid username or password' not in body

client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'})
body = client.get('/?lang=ar').get_data(as_text=True)
assert '<html lang="ar" dir="rtl"' in body
assert 'bootstrap.rtl.min.css' in body
assert 'لوحة القيادة' in body and 'المرضى' in body
assert 'التحاليل المخبرية' in body
assert '>Dashboard<' not in body and '>Patients<' not in body

# English default is unchanged byte-for-byte for existing tests.
body = client.get('/?lang=en').get_data(as_text=True)
assert '<html lang="en" dir="ltr"' in body
assert 'dist/css/bootstrap.min.css' in body and 'dist/css/bootstrap.rtl.min.css' not in body
assert 'Dashboard' in body and 'Patients' in body

body = client.get('/q/patient.list?lang=ar').get_data(as_text=True)
assert 'المرضى' in body                # localized-map page title
assert 'الدليل' in body                # tab label auto-extracted
assert 'تسجيل مريض' in body            # label_key tab label
assert 'قبول مريض' in body
assert 'label_key' not in body

body = client.get('/q/patient.list/register?lang=ar').get_data(as_text=True)
assert 'الاسم الأول' in body
assert 'تاريخ الميلاد' in body
assert 'المعلومات الأساسية' in body
assert 'اطلب هذه الكلمة قبل مناقشة التفاصيل عبر الهاتف.' in body
assert 'تسجيل وفتح زيارة' in body
assert 'dir="rtl"' in body

# Validation message translation via the QF action contract.
response = client.post('/q/patient.list/action/patient.create?lang=ar',
                       data={'first_name': '', 'last_name': '',
                             'date_of_birth': ''},
                       follow_redirects=True)
body = response.get_data(as_text=True)
assert response.status_code == 200
assert 'الاسم الأول مطلوب.' in body
assert 'تاريخ الميلاد مطلوب.' in body
# Action-level required-field error is translated too.
response = client.post('/q/clinical.appointments/action/appointment.create?lang=ar',
                       data={}, follow_redirects=True)
body = response.get_data(as_text=True)
assert 'مطلوب' in body
# Command validation rule message through the QF language runtime.
with app.test_request_context('/?lang=ar'):
    spec = {
        'operation': 'notify', 'permission': None,
        'template': 'appointment_reminder', 'channel': 'email',
        'validate': [],
    }
    # run_command_spec permission requires an actor; exercise rule validation
    # directly through a page-local command equivalent.
    from hms.services.qf_language import run_command_spec
    err = None
    try:
        run_command_spec({
            'operation': 'create', 'model': 'Patient',
            'permission': None,
            'validate': [{'expr': 'False', 'message': 'Validation failed.'}],
        }, {'actor': None}, {})
    except Exception as exc:
        err = str(exc)
    assert err == 'فشل التحقق.', err
print('OK page/nav/form/validation runtime translation')

# ===========================================================================
# 6. Localized email/notification rendered and delivered by QF command
# ===========================================================================
with app.app_context():
    Patient = get_model('Patient')
    Appointment = get_model('Appointment')
    AuditLog = get_model('AuditLog')
    User = get_model('User')
    admin = User.query.filter_by(username='admin').one()
    patient = Patient.query.filter_by(patient_number='I18N-1').first()
    if patient is None:
        patient = Patient(patient_number='I18N-1', first_name='Ahmed',
                          last_name='Ali', date_of_birth=date(1990, 1, 1),
                          gender='M', email='ahmed@example.com')
        db.session.add(patient)
        db.session.commit()
    appointment = Appointment.query.filter_by(patient_id=patient.id).first()
    if appointment is None:
        appointment = Appointment(
            patient_id=patient.id, doctor_id=admin.id,
            appointment_date=datetime(2026, 2, 3, 9, 30),
            appointment_type='consultation', status='scheduled')
        db.session.add(appointment)
        db.session.commit()
    appointment_id = appointment.id
    before_count = AuditLog.query.filter_by(
        table_name='notifications', action='SEND').count()

response = client.post('/q/clinical.appointments/action/appointment.remind?lang=ar',
                       data={'appointment_id': appointment_id},
                       follow_redirects=True)
body = response.get_data(as_text=True)
assert response.status_code == 200
assert 'تم إرسال تذكير الموعد.' in body
with app.app_context():
    AuditLog = get_model('AuditLog')
    rows = (AuditLog.query.filter_by(table_name='notifications', action='SEND')
            .order_by(AuditLog.id.desc()).all())
    assert len(rows) == before_count + 1
    payload = rows[0].new_values
    assert payload['channel'] == 'email'
    assert payload['recipient'] == 'ahmed@example.com'
    assert payload['locale'] == 'ar'
    assert payload['subject'] == 'تذكير بموعد'
    assert 'أحمد' in payload['body'] or 'Ahmed Ali' in payload['body']
    assert 'Ahmed Ali' in payload['body']

# English locale sends the English template through the same QF command.
client.post('/q/clinical.appointments/action/appointment.remind?lang=en',
            data={'appointment_id': appointment_id}, follow_redirects=True)
with app.app_context():
    AuditLog = get_model('AuditLog')
    payload_en = (AuditLog.query.filter_by(table_name='notifications', action='SEND')
                  .order_by(AuditLog.id.desc()).first().new_values)
    assert payload_en['locale'] == 'en'
    assert payload_en['subject'] == 'Appointment reminder'
    assert 'Ahmed Ali' in payload_en['body']

email_ar = render_email('appointment_reminder', 'ar', patient_name='Ahmed Ali',
                        date='2026-02-03 09:30')
assert email_ar['subject'] == 'تذكير بموعد'
assert 'Ahmed Ali' in email_ar['body'] and '2026-02-03 09:30' in email_ar['body']
email_missing = render_email('missing_template', 'ar')
assert email_missing['missing'] is True and email_missing['body'] == ''
captured = {}
sent = send_notification(
    'appointment_reminder', recipient='a@example.com', locale='ar',
    channel='notification',
    context={'patient_name': 'Ahmed Ali', 'date': '2026-02-03 09:30'},
    transport=lambda payload: captured.setdefault('payload', payload) and 'ok')
assert captured['payload']['title'] == 'تذكير بموعد'
assert 'أحمد' in captured['payload']['message'] or 'Ahmed Ali' in captured['payload']['message']
assert sent['delivered_via'] == 'transport'

# QF command primitive: operation notify with entity lookup + guard metadata.
from hms.services.pages import published_page  # noqa: E402
with app.app_context():
    definition = published_page('clinical.appointments').definition
    assert definition['commands']['appointment.remind']['operation'] == 'notify'
    assert definition['commands']['appointment.remind']['permission'] == 'view_appointments'
    assert definition['actions']['appointment.remind']['permission'] == 'view_appointments'
print('OK localized email/notification delivery through QF notify command')

# ===========================================================================
# 7. RTL structural assertions (markup, RTL stylesheet, logical CSS)
# ===========================================================================
css = (ROOT / 'static' / 'css' / 'custom.css').read_text(encoding='utf-8')
assert '[dir="rtl"]' in css
assert 'inset-inline-end' in css and 'border-start-start-radius' in css
assert 'margin-inline-start' in css and 'border-inline-start' in css
assert 'margin-left: 0.25rem' not in css
assert 'border-bottom-left-radius' not in css
assert 'html_dir|default(\'ltr\') == \'rtl\'' in (
    ROOT / 'templates' / 'base.html').read_text(encoding='utf-8')
assert 'bootstrap.rtl.min.css' in (
    ROOT / 'templates' / 'auth' / 'login.html').read_text(encoding='utf-8')
assert 'bootstrap.rtl.min.css' in (
    ROOT / 'templates' / 'builder' / 'standalone_base.html').read_text(encoding='utf-8')
assert 'bootstrap.rtl.min.css' in (
    ROOT / 'templates' / 'builder' / 'standalone_login.html').read_text(encoding='utf-8')
print('OK RTL markup, RTL Bootstrap switch and logical CSS fixes')

# ===========================================================================
# 8. Builder catalogs: edit, export, import, validation, manifest, ZIP
# ===========================================================================
from qf_builder_app import create_builder_app  # noqa: E402
from hms.services import qf_builder  # noqa: E402

builder = create_builder_app()
builder.config['WTF_CSRF_ENABLED'] = False
bclient = builder.test_client()

# Builder RTL shell check before login.
body = bclient.get('/builder/auth/login?lang=ar').get_data(as_text=True)
assert '<html lang="ar" dir="rtl"' in body
assert 'bootstrap.rtl.min.css' in body and 'تسجيل الدخول' in body

assert bclient.post('/builder/auth/login',
                    data={'username': 'admin', 'password': 'admin123'},
                    follow_redirects=False).status_code == 302
assert bclient.post('/builder/projects',
                    data={'name': 'I18n Studio', 'slug': 'i18n-studio'},
                    follow_redirects=False).status_code == 302
slug = 'i18n-studio'
assert (PROJECTS / slug / 'qf' / 'locales' / 'en.yaml').is_file()
assert qf_builder.project_summary(slug)['locales'] == 1
body = bclient.get(f'/builder/{slug}/languages').get_data(as_text=True)
assert 'Languages' in body and 'New locale' in body and 'Import catalog YAML' in body
# Create a new locale through the builder UI.
response = bclient.post(f'/builder/{slug}/languages/new', data={
    'locale': 'ar', 'name': 'Arabic', 'native_name': 'العربية',
    'direction': 'rtl', 'fallback': 'en'}, follow_redirects=False)
assert response.status_code == 302
assert response.headers['Location'].endswith(f'/builder/{slug}/languages/ar')
catalog = qf_builder.load_translation_catalog(slug, 'ar')
assert catalog['locale'] == 'ar' and catalog['direction'] == 'rtl'
assert catalog['rtl'] is True

# Side-by-side editor renders source and translation columns.
body = bclient.get(f'/builder/{slug}/languages/ar').get_data(as_text=True)
assert 'Side-by-side strings' in body and 'Full catalog YAML' in body
assert 'source (en)' in body

# Structured save writes messages and metadata.
response = bclient.post(f'/builder/{slug}/languages/ar/save', data={
    'name': 'Arabic', 'native_name': 'العربية', 'direction': 'rtl',
    'fallback': 'en',
    'message_key[]': ['Dashboard', 'Patients', 'items'],
    'message_value[]': ['لوحة القيادة', 'المرضى', 'عناصر']},
    follow_redirects=False)
assert response.status_code == 302
catalog = qf_builder.load_translation_catalog(slug, 'ar')
assert catalog['messages']['Dashboard'] == 'لوحة القيادة'
assert catalog['messages']['Patients'] == 'المرضى'
assert catalog['rtl'] is True

# Full YAML save supports emails/notifications and plural mappings.
yaml_text = """locale: ar
name: Arabic
native_name: العربية
direction: rtl
rtl: true
fallback: en
messages:
  Dashboard: لوحة القيادة
  fruit: {one: فاكهة, other: "{count} فواكه"}
emails:
  appointment_reminder:
    subject: تذكير بموعد
    body: "مرحباً {patient_name}"
notifications:
  appointment_reminder:
    title: تذكير بموعد
    message: "مرحباً {patient_name}"
"""
response = bclient.post(f'/builder/{slug}/languages/ar/yaml',
                        data={'catalog_yaml': yaml_text},
                        follow_redirects=False)
assert response.status_code == 302
catalog = qf_builder.load_translation_catalog(slug, 'ar')
assert catalog['emails']['appointment_reminder']['subject'] == 'تذكير بموعد'
assert catalog['messages']['fruit']['one'] == 'فاكهة'
# Structured save preserves plural mappings that are read-only in the table.
response = bclient.post(f'/builder/{slug}/languages/ar/save', data={
    'name': 'Arabic', 'native_name': 'العربية', 'direction': 'rtl',
    'fallback': 'en',
    'message_key[]': ['Dashboard', 'fruit'],
    'message_value[]': ['لوحة القيادة', '']},
    follow_redirects=False)
assert response.status_code == 302
catalog = qf_builder.load_translation_catalog(slug, 'ar')
assert catalog['messages']['fruit'] == {'one': 'فاكهة', 'other': '{count} فواكه'}
assert catalog['emails']['appointment_reminder']['subject'] == 'تذكير بموعد'

# Invalid catalog is rejected without touching the stored file.
before = (PROJECTS / slug / 'qf' / 'locales' / 'ar.yaml').read_text(encoding='utf-8')
response = bclient.post(f'/builder/{slug}/languages/ar/yaml', data={
    'catalog_yaml': 'locale: ar\ndirection: sideways\nmessages: {x: 1}\n'})
assert response.status_code == 200
assert 'direction' in response.get_data(as_text=True)
assert (PROJECTS / slug / 'qf' / 'locales' / 'ar.yaml').read_text(encoding='utf-8') == before

# Export returns the catalog YAML; import creates a new locale catalog.
response = bclient.get(f'/builder/{slug}/languages/ar/export')
assert response.status_code == 200
exported_catalog = yaml.safe_load(response.data)
assert exported_catalog['locale'] == 'ar'
fr_yaml = ('locale: fr\nname: French\nnative_name: Français\n'
           'direction: ltr\nfallback: en\nmessages:\n  Dashboard: Tableau\n')
response = bclient.post(f'/builder/{slug}/languages/import', data={
    'locale': 'fr',
    'file': (BytesIO(fr_yaml.encode('utf-8')), 'fr.yaml'),
}, content_type='multipart/form-data', follow_redirects=False)
assert response.status_code == 302
assert qf_builder.load_translation_catalog(slug, 'fr')['messages'] == {
    'Dashboard': 'Tableau'}

# Path traversal and deleting the default locale are refused.
response = bclient.post(f'/builder/{slug}/languages/new', data={
    'locale': '../../tmp/qf-evil', 'name': 'Evil'})
assert response.status_code == 302
assert not Path('/tmp/qf-evil.yaml').exists()
assert all(row['locale'] not in ('../../tmp/qf-evil', 'tmp')
           for row in qf_builder.list_translation_catalogs(slug))
response = bclient.post(f'/builder/{slug}/languages/en/delete')
assert response.status_code == 302
assert (PROJECTS / slug / 'qf' / 'locales' / 'en.yaml').is_file()
body = bclient.get(f'/builder/{slug}/languages').get_data(as_text=True)
assert 'cannot delete the default project locale' in body

# Delete a non-default catalog.
response = bclient.post(f'/builder/{slug}/languages/fr/delete')
assert response.status_code == 302
assert not (PROJECTS / slug / 'qf' / 'locales' / 'fr.yaml').exists()

# Project validation stays clean with catalogs; manifest exposes localization.
validation = qf_builder.validate_project(slug)
assert validation['ok'], validation
manifest = qf_builder.language_manifest()
assert not manifest['parity_errors'], manifest['parity_errors']
loc = manifest['localization']
assert loc['directory'] == 'qf/locales'
assert 'messages' in loc['catalog_keys'] and 'emails' in loc['catalog_keys']
assert 'notifications' in loc['catalog_keys']
assert 't' in loc['expression_helpers'] and 'format_money' in loc['expression_helpers']
assert any('Translation catalogs' in row['language'] for row in manifest['coverage'])
assert any('Email and notification' in row['language'] for row in manifest['coverage'])
assert 'notify' in manifest['command_operations']
lang_page = bclient.get('/builder/language').get_data(as_text=True)
assert 'Translation catalogs (qf/locales)' in lang_page
assert 'Email and notification templates' in lang_page

# Project export/import round-trips qf/locales.
archive = qf_builder.export_project(slug)
assert archive[:2] == b'PK'
import io
import zipfile
with zipfile.ZipFile(io.BytesIO(archive)) as zf:
    names = set(zf.namelist())
    assert 'qf/locales/en.yaml' in names and 'qf/locales/ar.yaml' in names
response = bclient.post('/builder/import', data={
    'archive': (BytesIO(archive), 'i18n-studio.zip'),
    'name': 'Imported I18n Studio',
}, content_type='multipart/form-data', follow_redirects=False)
assert response.status_code == 302
imported_slug = 'imported-i18n-studio'
assert qf_builder.load_translation_catalog(imported_slug, 'ar')['messages'][
    'Dashboard'] == 'لوحة القيادة'
assert qf_builder.validate_project(imported_slug)['ok']
bclient.post(f'/builder/{imported_slug}/delete', follow_redirects=False)
assert not (PROJECTS / imported_slug).exists()

# Importing the current HMS app copies qf/locales too.
result = qf_builder.import_qf_app(ROOT, name='I18n HMS', slug='i18n-hms',
                                  overwrite=True)
assert result['validation']['ok'], result['validation']
assert result['summary']['pages'] == 42
assert qf_builder.project_summary('i18n-hms')['locales'] >= 2
assert (PROJECTS / 'i18n-hms' / 'qf' / 'locales' / 'ar.yaml').is_file()
print('OK builder catalog edit/export/import, RTL shell, manifest and ZIP round-trip')

# ===========================================================================
# 9. QF runtime notify primitive direct assertion (transport-free path)
# ===========================================================================
with app.test_request_context('/?lang=ar'):
    result = run_command_spec({
        'operation': 'notify', 'permission': None, 'template': 'appointment_reminder',
        'channel': 'notification', 'recipient': 'x@example.com',
        'context': {'patient_name': 'Ahmed Ali', 'date': '2026-02-03'},
    }, {'actor': None}, {})
    assert result['sent'] is True and result['locale'] == 'ar'
    assert result['title'] == 'تذكير بموعد'
print('OK direct QF notify command primitive consumes request locale')

print('QF I18N TESTS PASSED')
