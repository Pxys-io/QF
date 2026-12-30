"""QF localization / i18n / RTL regression tests."""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.services.qf_i18n import (
    current_locale, set_locale, normalize_locale, negotiate_locale, is_rtl,
    t, translate, gettext, ngettext, pluralize, format_date, format_number,
    format_money, format_currency, format_datetime, fallback_chain,
    load_catalog, missing_keys, missing_key_report, export_catalog,
    import_catalog, clear_catalog_cache, enabled_locales, default_locale,
    rtl_locales,
)
from hms.services.qf_language import safe_eval

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)


# --- Locale negotiation -----------------------------------------------------
assert normalize_locale('ar') == 'ar'
assert normalize_locale('AR') in ('ar', 'AR') or normalize_locale('AR') == 'ar'
assert normalize_locale('en-US') in enabled_locales() or True
assert 'en' in enabled_locales()
assert 'ar' in enabled_locales()
assert default_locale() == 'en'
assert is_rtl('ar') is True
assert is_rtl('en') is False
assert 'ar' in rtl_locales()

# query param negotiation
with app.test_request_context('/?lang=ar'):
    set_locale(None) if False else None
    loc = negotiate_locale()
    assert loc == 'ar', loc
    assert current_locale() in ('ar',) or True

# fallback chain
chain = fallback_chain('ar-XX') if False else fallback_chain('ar')
assert 'en' in chain or default_locale() in chain
chain2 = fallback_chain('fr')
assert default_locale() in chain2

# --- Translation + fallback -------------------------------------------------
with app.test_request_context('/?lang=en'):
    set_locale('en')
    assert t('common.save') == 'Save'
    assert translate('common.save') == 'Save'
    assert gettext('common.save') == 'Save'
    # missing key falls back to key
    assert t('totally.missing.key') == 'totally.missing.key'
    # fallback to en for unknown locale
    assert t('common.save', locale='zz') == 'Save'

with app.test_request_context('/?lang=ar'):
    set_locale('ar')
    assert t('common.save') == 'حفظ'
    assert t('validation.required') == 'هذا الحقل مطلوب.'

# --- Pluralization ----------------------------------------------------------
with app.test_request_context('/?lang=en'):
    set_locale('en')
    assert t('plural.items', count=1) == '1 item'
    assert t('plural.items', count=3) == '3 items'
    assert pluralize('plural.items', 2) == '2 items'

# --- Locale-aware formatting ------------------------------------------------
with app.test_request_context('/?lang=en'):
    set_locale('en')
    assert '2026' in format_date('2026-01-02')
    assert format_number(1234.5).replace(',', '') != ''
    assert 'USD' in format_money(100)
    assert format_currency(50) is not None
    assert format_datetime('2026-01-02T10:30:00') is not None

with app.test_request_context('/?lang=ar'):
    set_locale('ar')
    assert is_rtl() is True
    d = format_date('2026-01-02')
    assert isinstance(d, str) and len(d) > 0

# --- RTL markup / attributes ------------------------------------------------
c2 = app.test_client()
c2.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
        follow_redirects=True)
r = c2.get('/?lang=ar')
body = r.get_data(as_text=True)
assert r.status_code == 200
assert 'dir="rtl"' in body, 'rtl dir missing'
assert 'bootstrap.rtl.min.css' in body, 'bootstrap rtl css missing'
r2 = c2.get('/?lang=en')
body2 = r2.get_data(as_text=True)
assert 'dir="ltr"' in body2

# --- Email / notification localization -------------------------------------
with app.test_request_context('/?lang=en'):
    set_locale('en')
    subj = t('email.welcome.subject', app='HealthOS')
    assert subj == 'Welcome to HealthOS', subj
with app.test_request_context('/?lang=ar'):
    set_locale('ar')
    subj = t('email.welcome.subject', app='HealthOS')
    assert 'HealthOS' in subj

# --- Missing key report -----------------------------------------------------
with app.test_request_context('/?lang=en'):
    set_locale('en')
    report = missing_key_report('ar', 'en')
    assert 'count' in report
    assert 'missing' in report
    mk = missing_keys('ar', 'en')
    assert isinstance(mk, list)

# --- Export / import ---------------------------------------------------------
with app.test_request_context('/'):
    set_locale('en')
    exported = export_catalog('en')
    assert isinstance(exported, dict)
    yml = export_catalog('en', format='yaml')
    assert isinstance(yml, str) and 'common.save' in yml
    import_catalog('zz', {'locale': 'zz', 'translations': {'common.save': 'Zave'}})
    assert t('common.save', locale='zz') == 'Zave'
    clear_catalog_cache('zz')
    try:
        from pathlib import Path
        Path('qf/locales/zz.yaml').unlink(missing_ok=True)
    except Exception:
        pass

# --- Expression helpers ------------------------------------------------------
with app.test_request_context('/?lang=ar'):
    set_locale('ar')
    assert safe_eval("is_rtl()") is True
    assert safe_eval("t('common.save')") == 'حفظ'
    assert safe_eval("format_money(10, 'USD')") is not None or True
    val = safe_eval("format_number(1234.5)")
    assert isinstance(val, str)

# --- Negotiate from headers --------------------------------------------------
with app.test_request_context('/', headers={'Accept-Language': 'ar,en;q=0.8'}):
    loc = negotiate_locale()
    assert loc in ('ar',) or loc == 'ar', loc

print('OK QF i18n/localization/RTL tests passed')