"""QF localization, i18n and RTL regressions on an isolated SQLite DB."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = Path(f'/tmp/qf-i18n-test-{os.getpid()}.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB) + suffix).unlink(missing_ok=True)

ENV = {
    **os.environ,
    'DATABASE_URL': f'sqlite:///{DB}',
    'QF_AUTO_MIGRATE': '0',
    'TZ': 'UTC',
}
for stray in ('QF_PAGES_DIR', 'QF_APP_DIR', 'QF_DB_DIR', 'QF_DB_MANIFEST',
              'QF_SEED_PROFILE', 'QF_PACKS', 'QF_LOCALES_DIR',
              'QF_ENABLED_LOCALES', 'QF_DEFAULT_LOCALE'):
    ENV.pop(stray, None)
os.environ.update(ENV)

subprocess.run(
    [sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
    cwd=ROOT, env=ENV, check=True, capture_output=True, text=True,
)

sys.path.insert(0, str(ROOT))
from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.models import User  # noqa: E402
from hms.services.qf_locale import (  # noqa: E402
    available_locales, catalog_report, clear_catalog_cache, clear_missing_keys,
    default_locale, delete_locale, direction, enabled_locales, export_catalog,
    fallback_chain, format_currency, format_date, format_number, import_catalog,
    is_rtl, load_catalog, localize, localize_definition, locale_label,
    missing_keys, negotiate_locale, ngettext, pluralize, render_email,
    render_notification, set_locale, supported_locale, t,
)

app.config['WTF_CSRF_ENABLED'] = False


class FakeRequest:
    def __init__(self, args=None, headers=None):
        self.args = args or {}
        self.headers = headers or {}


class FakeUser:
    is_authenticated = True

    def __init__(self, preferred_locale):
        self.preferred_locale = preferred_locale


# --- Catalog loading, fallback and missing keys -----------------------------
clear_catalog_cache()
clear_missing_keys()
en = load_catalog('en')
ar = load_catalog('ar')
assert len(en) == len(ar) and len(en) > 150, (len(en), len(ar))
report = catalog_report('ar', base='en')
assert not report['missing'] and not report['extra'], report
assert t('auth.invalid_credentials', locale='ar') == 'اسم المستخدم أو كلمة المرور غير صحيحة'
assert t('Recent patients', locale='ar') == 'أحدث المرضى'
assert t('does.not.exist', locale='ar') == 'does.not.exist'
assert 'does.not.exist' in missing_keys()
assert t('does.not.exist', locale='ar', default='Fallback') == 'Fallback'
assert t('does.not.exist', locale='ar', default='Fallback') == 'Fallback'
assert missing_keys()

# localized maps and label_key/title_key fallback
assert t({'en': 'Hello', 'ar': 'مرحبا'}, locale='ar') == 'مرحبا'
assert t({'en': 'Hello {name}', 'ar': 'مرحبا {name}'}, locale='ar',
         name='سارة') == 'مرحبا سارة'
assert t({'en': 'Hello'}, locale='ar') == 'Hello'
assert localize({'en': 'Patients', 'ar': 'المرضى'}, locale='ar') == 'المرضى'
definition = localize_definition({
    'page': {
        'title': {'en': 'Patients', 'ar': 'المرضى'},
        'description_key': 'nav.Patients',
        'tabs': [{'label_key': 'nav.Patients'},
                 {'label': 'Missing', 'label_key': 'missing.tab.key'}],
    },
    'views': {'form': {'fields': [{
        'label': 'First name',
        'help': 'Ask for this word before discussing details by telephone.',
        'options': [{'value': '1', 'label': 'All patients'}],
    }]}},
}, locale='ar')
assert definition['page']['title'] == 'المرضى'
assert definition['page']['description'] == 'المرضى'
assert definition['page']['description_key'] == 'nav.Patients'
assert definition['page']['tabs'][0]['label'] == 'المرضى'
assert definition['page']['tabs'][1]['label'] == 'Missing'
field = definition['views']['form']['fields'][0]
assert field['label'] == 'الاسم الأول', field
assert field['help'].startswith('اطلب هذه الكلمة'), field
assert field['options'][0]['label'] == 'جميع المرضى', field['options']
print('OK catalogs, fallback chain and localized definitions')

# --- Pluralization ----------------------------------------------------------
assert t('items.count', locale='en', count=1) == '1 item'
assert t('items.count', locale='en', count=5) == '5 items'
assert t('items.count', locale='ar', count=0) == 'لا عناصر'
assert t('items.count', locale='ar', count=1) == 'عنصر واحد'
assert t('items.count', locale='ar', count=2) == 'عنصران'
assert t('items.count', locale='ar', count=3) == '3 عناصر'
assert t('items.count', locale='ar', count=11) == '11 عنصراً'
assert t('items.count', locale='ar', count=100) == '100 عنصر'
assert t('items.count', locale='ar', count=103) == '103 عناصر'
assert t('items.count', locale='ar', count=111) == '111 عنصراً'
assert pluralize('items.count', locale='ar', count=2) == 'عنصران'
assert t({'one': '{count} line', 'other': '{count} lines'}, locale='en', count=4) == '4 lines'
assert pluralize({'one': '{count} line', 'other': '{count} lines'},
                 locale='en', count=4) == '4 lines'
assert ngettext('{count} line', '{count} lines', 1, locale='en') == '1 line'
assert ngettext('{count} line', '{count} lines', 4, locale='en') == '4 lines'
assert pluralize(2, 'line', 'lines', locale='ar') == 'lines'
assert pluralize(1, 'line', 'lines', locale='ar') == 'line'
assert pluralize(1.5, 'line', 'lines', locale='en') == 'lines'
print('OK pluralization covers Arabic and English forms')

# --- Locale negotiation and fallback ----------------------------------------
assert supported_locale('ar-EG') == 'ar'
assert supported_locale('en-US') == 'en'
assert supported_locale('zz') is None
assert fallback_chain('ar-EG')[:3] == ['ar-EG', 'ar', 'en']
assert negotiate_locale(FakeRequest(args={'lang': 'ar'})) == 'ar'
assert negotiate_locale(FakeRequest(args={'lang': 'zz'})) == 'en'
assert negotiate_locale(FakeRequest(args={'locale': 'ar-SA'})) == 'ar'
assert negotiate_locale(FakeRequest(headers={
    'Accept-Language': 'fr-FR,fr;q=0.9,ar;q=0.8,en;q=0.2'})) == 'ar'
assert negotiate_locale(FakeRequest(headers={
    'Accept-Language': 'de-DE,fr;q=0.5'})) == 'en'
assert negotiate_locale(FakeRequest(headers={
    'Accept-Language': 'ar;q=0,en;q=0.5'})) == 'en'
assert negotiate_locale(FakeRequest(headers={
    'Accept-Language': 'ar;q=0'})) == 'en'
assert negotiate_locale(FakeRequest(headers={'Accept-Language': 'en,ar;q=0.9'}),
                        user=FakeUser('ar')) == 'ar'
assert negotiate_locale(FakeRequest(headers={'Accept-Language': 'ar'}),
                        user=FakeUser('en')) == 'en'
os.environ['QF_DEFAULT_LOCALE'] = 'ar'
os.environ['QF_ENABLED_LOCALES'] = 'en, ar'
assert default_locale() == 'ar' and enabled_locales() == ['en', 'ar']
os.environ.pop('QF_DEFAULT_LOCALE')
os.environ.pop('QF_ENABLED_LOCALES')
assert default_locale() == 'en'
set_locale('en', persist_session=False)
print('OK locale negotiation, user preference and fallback')

# --- Locale-aware formatting and RTL helpers --------------------------------
assert format_date(date(2026, 1, 2), 'en') == '2026-01-02'
assert format_date(date(2026, 1, 2), 'ar') == '2026/01/02'
assert format_number(1234.5, 'en') == '1,234.50'
ar_num = format_number(1234.5, 'ar')
assert ar_num == '١٬٢٣٤٫٥٠', ar_num
assert format_currency(1234.5, 'en', 'USD') == '$1,234.50'
assert format_currency(1234.5, 'ar', 'USD') == '١٬٢٣٤٫٥٠ $'
assert format_currency(None, 'en') == '' and format_currency('abc', 'en') == 'abc'
assert is_rtl('ar') and is_rtl('ar-EG') and not is_rtl('en')
assert direction('ar') == 'rtl' and direction('en') == 'ltr'
assert locale_label('ar') == 'العربية'
print('OK locale-aware dates, numbers, currency and RTL flags')

# --- Email and notification template localization ---------------------------
mail_ar = render_email('welcome', locale='ar', app='HealthOS', name='أحمد')
assert mail_ar['subject'] == 'مرحباً بك في HealthOS', mail_ar
assert mail_ar['body'] == 'مرحباً أحمد، تم إنشاء حسابك.', mail_ar
assert mail_ar['locale'] == 'ar' and mail_ar['dir'] == 'rtl'
mail_en = render_email('welcome', locale='en', app='HealthOS', name='Ahmed')
assert mail_en['subject'] == 'Welcome to HealthOS', mail_en
assert mail_en['body'] == 'Hello Ahmed, your account has been created.', mail_en
assert mail_en['dir'] == 'ltr'
reminder = render_email('appointment_reminder', locale='ar', name='سارة',
                        date='2026-01-05')
assert 'تذكير بالموعد' == reminder['subject'] and 'سارة' in reminder['body']
note_ar = render_notification('record_saved', locale='ar', name='المريض')
assert note_ar['title'] == 'تم حفظ السجل' and 'المريض' in note_ar['body']
assert note_ar['dir'] == 'rtl'
missing_mail = render_email('not_defined', locale='ar')
assert missing_mail['subject'] == 'email.not_defined.subject'
print('OK localized email and notification templates')

# --- Export/import catalogs and locale builder editor -----------------------
tmp_locales = Path(tempfile.mkdtemp(prefix='qf-i18n-locales-'))
try:
    for source in (ROOT / 'qf' / 'locales').glob('*.yaml'):
        shutil.copy2(source, tmp_locales / source.name)
    os.environ['QF_LOCALES_DIR'] = str(tmp_locales)
    clear_catalog_cache()
    clear_missing_keys()

    assert load_catalog('../app') == {}
    assert 'app.name' not in export_catalog('../app')
    try:
        import_catalog('../escape', 'greeting: bad\n')
    except ValueError:
        pass
    else:
        raise AssertionError('path traversal locale code must be rejected')
    assert not (tmp_locales.parent / 'escape.yaml').exists()
    wrapped = import_catalog('it', {'it': {'greeting': 'Ciao'}}, merge=False)
    assert wrapped['locale'] == 'it' and t('greeting', locale='it') == 'Ciao'
    assert delete_locale('it') is True

    saved = import_catalog('fr', 'greeting: Bonjour\nitems.count:\n  one: "{count} article"\n  other: "{count} articles"\n', merge=False)
    assert saved['locale'] == 'fr' and saved['keys'] >= 2
    assert supported_locale('fr') is None
    assert supported_locale('fr', include_catalogs=True) == 'fr'
    assert t('greeting', locale='fr') == 'Bonjour'
    assert t('items.count', locale='fr', count=3) == '3 articles'
    exported = export_catalog('fr')
    assert 'greeting: Bonjour' in exported
    fr_report = catalog_report('fr', base='en')
    assert 'Dashboard' in fr_report['missing']
    assert t('validation.number', locale='fr', label='Age') == 'Age must be a number.'
    assert delete_locale('fr') is True
    assert delete_locale('ar-EG') is False
    assert (tmp_locales / 'ar.yaml').is_file()

    from qf_builder_app import create_builder_app
    builder = create_builder_app()
    builder.config['WTF_CSRF_ENABLED'] = False
    client = builder.test_client()
    login = client.post('/builder/auth/login', data={
        'username': 'admin', 'password': 'admin123'}, follow_redirects=True)
    assert login.status_code == 200
    page = client.get('/builder/language?locale=ar')
    assert page.status_code == 200, page.status_code
    body = page.get_data(as_text=True)
    assert 'Translation catalogs' in body and 'Save catalog' in body
    assert 'لوحة التحكم' in body
    export = client.get('/builder/locales/ar/export')
    assert export.status_code == 200, export.status_code
    assert 'attachment' in export.headers.get('Content-Disposition', '')
    assert 'ar.yaml' in export.headers.get('Content-Disposition', '')
    assert 'لوحة التحكم' in export.get_data(as_text=True)

    save = client.post('/builder/locales/save', data={
        'locale': 'fr',
        'catalog': 'greeting: Bonjour\nDashboard: Tableau de bord\n',
    }, follow_redirects=True)
    assert save.status_code == 200, save.status_code
    assert (tmp_locales / 'fr.yaml').is_file()
    assert 'Catalog fr saved' in save.get_data(as_text=True)
    assert t('greeting', locale='fr') == 'Bonjour'

    imp = client.post('/builder/locales/import', data={
        'locale': 'de', 'catalog': 'greeting: Hallo\n', 'merge': '1',
    }, follow_redirects=True)
    assert imp.status_code == 200, imp.status_code
    assert (tmp_locales / 'de.yaml').is_file()
    assert t('greeting', locale='de') == 'Hallo'
    replace = client.post('/builder/locales/import', data={
        'locale': 'de', 'catalog': 'greeting: Servus\n',
    }, follow_redirects=True)
    assert replace.status_code == 200, replace.status_code
    assert t('greeting', locale='de') == 'Servus'
    assert 'Dashboard' not in load_catalog('de')

    bad = client.post('/builder/locales/save', data={
        'locale': 'es', 'catalog': 'bad: [unterminated\n',
    }, follow_redirects=True)
    assert bad.status_code == 200
    assert not (tmp_locales / 'es.yaml').exists()
    print('OK builder catalog edit, export, import and validation')
finally:
    os.environ.pop('QF_LOCALES_DIR', None)
    clear_catalog_cache()
    clear_missing_keys()
    shutil.rmtree(tmp_locales, ignore_errors=True)

# --- HTTP locale switching, RTL markup, validation and notifications --------
client = app.test_client()
login_ar = client.get('/auth/login?lang=ar')
assert login_ar.status_code == 200
body = login_ar.get_data(as_text=True)
assert '<html lang="ar" dir="rtl"' in body
assert 'bootstrap.rtl.min.css' in body
assert 'اسم المستخدم' in body and 'كلمة المرور' in body, body[:2000]
assert 'تسجيل الدخول' in body
assert 'lang=en' in body
bad_login = client.post('/auth/login', data={
    'username': 'admin', 'password': 'wrong'}, follow_redirects=True)
body = bad_login.get_data(as_text=True)
assert 'اسم المستخدم أو كلمة المرور غير صحيحة' in body
assert 'Invalid username or password' not in body
missing_fields = client.post('/auth/login', data={
    'username': '', 'password': ''}, follow_redirects=True)
body = missing_fields.get_data(as_text=True)
assert 'هذا الحقل مطلوب' in body, body[:3000]
assert '<html lang="ar" dir="rtl"' in body
print('OK Arabic login page, RTL CSS, flash and validation messages')

# Accept-Language negotiation is not locked by an implicit session locale.
header_client = app.test_client()
first = header_client.get('/auth/login')
assert 'dir="ltr"' in first.get_data(as_text=True)
second = header_client.get('/auth/login', headers={'Accept-Language': 'ar'})
body = second.get_data(as_text=True)
assert '<html lang="ar" dir="rtl"' in body
assert 'bootstrap.rtl.min.css' in body
invalid_client = app.test_client()
invalid = invalid_client.get('/auth/login?lang=zz')
assert '<html lang="en" dir="ltr"' in invalid.get_data(as_text=True)
with invalid_client.session_transaction() as sess:
    assert 'locale' not in sess and 'lang' not in sess
after_invalid = invalid_client.get('/auth/login', headers={'Accept-Language': 'ar'})
assert '<html lang="ar" dir="rtl"' in after_invalid.get_data(as_text=True)
print('OK Accept-Language negotiation is not locked by default session')

# Authenticated era: Arabic nav/page/tabs/fields/help and locale switcher.
client = app.test_client()
client.post('/auth/login?lang=ar', data={
    'username': 'admin', 'password': 'admin123'}, follow_redirects=True)
dash = client.get('/q/home.dashboard')
assert dash.status_code == 200
body = dash.get_data(as_text=True)
assert '<html lang="ar" dir="rtl"' in body
assert 'bootstrap.rtl.min.css' in body
assert 'لوحة التحكم' in body and 'المرضى' in body
assert 'نظرة عامة' in body
assert 'لوحة الصفحة الرئيسية لـ Qrokflow' in body
assert 'lang=en' in body
register = client.get('/q/patient.list/register')
assert register.status_code == 200
body = register.get_data(as_text=True)
for expected in ('المرضى', 'الدليل', 'تسجيل مريض', 'المعلومات الأساسية',
                 'الاسم الأول', 'تاريخ الميلاد',
                 'اطلب هذه الكلمة قبل مناقشة التفاصيل عبر الهاتف.',
                 'تسجيل وفتح زيارة'):
    assert expected in body, (expected, body[:3000])
missing_patient = client.post('/q/patient.list/action/patient.create', data={
    'first_name': '', 'last_name': '', 'date_of_birth': '',
}, follow_redirects=True)
body = missing_patient.get_data(as_text=True)
assert 'حقل الاسم الأول مطلوب.' in body, body[:3000]
english = client.get('/q/home.dashboard?lang=en')
body = english.get_data(as_text=True)
assert '<html lang="en" dir="ltr"' in body
assert 'bootstrap.rtl.min.css' not in body
assert 'Dashboard' in body and 'Patients' in body
assert 'lang=ar' in body
print('OK Arabic ERP page, navigation, tabs, field labels/help and locale switch')

# User preference is stored and overrides the header on a fresh session.
pref = client.post('/auth/preferences', data={'locale': 'en'},
                   follow_redirects=True)
assert pref.status_code == 200
with app.app_context():
    admin = User.query.filter_by(username='admin').first()
    assert admin.preferred_locale == 'en', admin.preferred_locale
fresh = app.test_client()
fresh.post('/auth/login', data={
    'username': 'admin', 'password': 'admin123'}, follow_redirects=True)
preferred = fresh.get('/q/home.dashboard',
                      headers={'Accept-Language': 'ar,ar;q=0.9'})
body = preferred.get_data(as_text=True)
assert '<html lang="en" dir="ltr"' in body
assert 'Dashboard' in body
assert 'لوحة التحكم' not in body
fresh.get('/auth/logout')
with fresh.session_transaction() as sess:
    assert 'locale' not in sess and 'lang' not in sess and 'language' not in sess
print('OK user locale preference stored and honored before Accept-Language')

print('QF I18N LOCALIZATION TESTS PASSED')
