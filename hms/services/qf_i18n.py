"""QF localization / i18n / RTL support.

Provides locale negotiation, translation catalogs, pluralization, fallback and
locale-aware formatting for QF apps. Catalogs live under ``qf/locales/<locale>.yaml``.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

try:
    import yaml
except Exception:  # pragma: no cover
    yaml = None

# ---------------------------------------------------------------------------
# Paths / app config
# ---------------------------------------------------------------------------

def _root() -> Path:
    return Path(__file__).resolve().parents[2]


def qf_dir() -> Path:
    try:
        from hms.services.qf_app import qf_dir as _qf_dir
        return _qf_dir()
    except Exception:
        if os.environ.get('QF_APP_DIR'):
            return Path(os.environ['QF_APP_DIR']).resolve()
        if os.environ.get('QF_DB_DIR'):
            return Path(os.environ['QF_DB_DIR']).resolve().parent
        return _root() / 'qf'


def locales_dir() -> Path:
    return qf_dir() / 'locales'


def app_config() -> dict:
    try:
        from hms.services.qf_app import load_app_config
        return load_app_config() or {}
    except Exception:
        return {}


def default_locale() -> str:
    cfg = app_config()
    for key in ('default_locale', 'locale', 'default_language', 'language'):
        value = cfg.get(key)
        if value:
            return str(value)
    return 'en'


def enabled_locales() -> list[str]:
    cfg = app_config()
    value = None
    for key in ('enabled_locales', 'locales', 'languages', 'supported_locales',
                'supported_languages', 'available_locales'):
        if cfg.get(key) is not None:
            value = cfg.get(key)
            break
    if value is None:
        value = [default_locale(), 'ar', 'en']
    if isinstance(value, str):
        value = [part.strip() for part in re.split(r'[,\s]+', value) if part.strip()]
    if not isinstance(value, (list, tuple)):
        value = [value]
    result = []
    for item in value:
        if item is None:
            continue
        text = str(item).strip()
        if text and text not in result:
            result.append(text)
    if not result:
        result = [default_locale()]
    if default_locale() not in result:
        result.insert(0, default_locale())
    return result


def rtl_locales() -> list[str]:
    cfg = app_config()
    value = None
    for key in ('rtl_locales', 'rtl_languages', 'rtl', 'right_to_left_locales'):
        if cfg.get(key) is not None:
            value = cfg.get(key)
            break
    if value is None:
        value = ['ar', 'he', 'fa', 'ur', 'dv', 'ps']
    if isinstance(value, str):
        value = [part.strip() for part in re.split(r'[,\s]+', value) if part.strip()]
    if not isinstance(value, (list, tuple)):
        value = [value]
    return [str(x).strip() for x in value if str(x).strip()]


DEFAULT_LOCALE = default_locale()
ENABLED_LOCALES = enabled_locales()
RTL_LOCALES = rtl_locales()
LOCALES_DIR = locales_dir()


# ---------------------------------------------------------------------------
# Normalisation / negotiation
# ---------------------------------------------------------------------------

def normalize_locale(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    text = text.replace('_', '-')
    enabled = enabled_locales()
    lowered = {str(loc).lower(): loc for loc in enabled}
    if text.lower() in lowered:
        return lowered[text.lower()]
    base = text.split('-')[0].lower()
    for loc in enabled:
        if str(loc).lower().split('-')[0] == base:
            return loc
    # accept even if not enabled (normalised as given)
    return text


def is_rtl(locale: Any = None) -> bool:
    loc = normalize_locale(locale) if locale is not None else None
    if loc is None:
        try:
            loc = current_locale()
        except Exception:
            loc = default_locale()
    base = str(loc).split('-')[0].lower()
    rtl = {str(x).split('-')[0].lower() for x in rtl_locales()}
    return base in rtl or str(loc).lower() in {str(x).lower() for x in rtl_locales()}


def fallback_chain(locale: Any = None) -> list[str]:
    loc = normalize_locale(locale)
    if loc is None:
        try:
            loc = current_locale()
        except Exception:
            loc = default_locale()
    chain: list[str] = []
    if loc not in chain:
        chain.append(loc)
    base = str(loc).split('-')[0]
    if base and base != loc and base not in chain:
        chain.append(base)
    for candidate in (default_locale(), 'en', 'en-US', 'en-GB'):
        if candidate and candidate not in chain:
            # only add if enabled or candidate is default/en
            chain.append(candidate)
    # de-duplicate case-insensitively
    result: list[str] = []
    seen = set()
    for item in chain:
        key = str(item).lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


# ---------------------------------------------------------------------------
# Catalog loading
# ---------------------------------------------------------------------------

_CATALOG_CACHE: dict = {}
_RAW_CATALOG_CACHE: dict = {}


def _read_yaml_file(path: Path) -> dict:
    if yaml is None or not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8'))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _meta_keys() -> set[str]:
    return {'locale', 'language', 'lang', 'name', 'native_name', 'dir',
            'direction', 'rtl', 'right_to_left', 'fallback', 'fallbacks',
            'fallback_chain', 'enabled', 'version'}


def _flatten_translations(data: Any, prefix: str = '') -> dict:
    result: dict = {}
    if isinstance(data, dict):
        for key, value in data.items():
            new_key = f'{prefix}.{key}' if prefix else str(key)
            if isinstance(value, dict):
                # treat plural maps as leaf values
                if set(value.keys()) <= {'zero', 'one', 'two', 'few', 'many', 'other'} and any(
                        k in value for k in ('one', 'other')):
                    result[new_key] = value
                else:
                    result.update(_flatten_translations(value, new_key))
            else:
                result[new_key] = value
    elif isinstance(data, list):
        for index, value in enumerate(data):
            result.update(_flatten_translations(value, f'{prefix}[{index}]'))
    else:
        if prefix:
            result[prefix] = data
    return result


def _extract_translations(data: dict) -> tuple[dict, dict]:
    """Return (translations, raw_meta)."""
    if not isinstance(data, dict):
        return {}, {}
    meta = {key: data[key] for key in data if key in _meta_keys()}
    source = None
    for key in ('translations', 'strings', 'messages', 'labels', 'catalog',
                'entries', 'values'):
        if isinstance(data.get(key), dict):
            source = data.get(key)
            meta['source_key'] = key
            break
    if source is None:
        source = {k: v for k, v in data.items() if k not in _meta_keys()}
    return _flatten_translations(source), meta


def load_catalog_raw(locale: Any = None) -> dict:
    loc = normalize_locale(locale)
    if loc is None:
        try:
            loc = current_locale()
        except Exception:
            loc = default_locale()
    if loc in _RAW_CATALOG_CACHE:
        return _RAW_CATALOG_CACHE[loc]
    # try locale and base
    data = {}
    for candidate in (loc, str(loc).split('-')[0], default_locale(), 'en'):
        path = locales_dir() / f'{candidate}.yaml'
        if path.is_file():
            data = _read_yaml_file(path)
            if data:
                break
        # also yml
        path = locales_dir() / f'{candidate}.yml'
        if path.is_file():
            data = _read_yaml_file(path)
            if data:
                break
    _RAW_CATALOG_CACHE[loc] = data or {}
    return _RAW_CATALOG_CACHE[loc]


def load_catalog(locale: Any = None) -> dict:
    loc = normalize_locale(locale)
    if loc is None:
        try:
            loc = current_locale()
        except Exception:
            loc = default_locale()
    if loc in _CATALOG_CACHE:
        return _CATALOG_CACHE[loc]
    raw = load_catalog_raw(loc)
    translations, _meta = _extract_translations(raw)
    _CATALOG_CACHE[loc] = translations
    return translations


def get_catalog(locale: Any = None) -> dict:
    return load_catalog(locale)


def catalog(locale: Any = None) -> dict:
    return load_catalog(locale)


def clear_catalog_cache(locale: Any = None) -> None:
    if locale is None:
        _CATALOG_CACHE.clear()
        _RAW_CATALOG_CACHE.clear()
    else:
        loc = normalize_locale(locale)
        _CATALOG_CACHE.pop(loc, None)
        _RAW_CATALOG_CACHE.pop(loc, None)


# ---------------------------------------------------------------------------
# Translation lookup
# ---------------------------------------------------------------------------

def _lookup(catalog: dict, key: str) -> Any:
    if not isinstance(catalog, dict):
        return None
    if key in catalog:
        return catalog[key]
    # dotted traversal of nested (already flattened, but support nested too)
    current: Any = catalog
    for part in str(key).split('.'):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None
    return current


_PLURAL_SUFFIXES = {
    0: ['zero', 'other'],
    1: ['one', 'other'],
}


def _plural_key_candidates(key: str, count: Any) -> list[str]:
    candidates = [key]
    dotted = '.' in key
    sep = '.' if dotted else '_'
    if count is None:
        return candidates
    try:
        n = int(count)
    except (TypeError, ValueError):
        return candidates
    if n == 0:
        suffixes = ['zero', 'other', 'many']
    elif n == 1:
        suffixes = ['one']
    else:
        suffixes = ['other', 'many', 'two', 'few']
    out = []
    for suf in suffixes:
        out.append(f'{key}{sep}{suf}')
    out.append(key)
    # also try alternate separator
    for suf in suffixes:
        alt_sep = '_' if dotted else '.'
        out.append(f'{key}{alt_sep}{suf}')
    return out + candidates


def translate(key: Any, locale: Any = None, count: Any = None, default: Any = None,
              **kwargs) -> Any:
    """Translate ``key`` for ``locale`` with fallback and pluralization."""
    if key is None:
        return default
    # Non-string keys (numbers etc.) just returned
    if not isinstance(key, str):
        return key
    text_key = key
    # locale resolution
    if locale is None:
        try:
            locale = current_locale()
        except Exception:
            locale = default_locale()
    locales_to_try = fallback_chain(locale)
    # Build candidate keys including plural suffixes
    candidate_keys = _plural_key_candidates(text_key, count)
    value = None
    for loc in locales_to_try:
        cat = load_catalog(loc)
        for ck in candidate_keys:
            value = _lookup(cat, ck)
            if value is not None:
                break
        if value is not None:
            break
    if value is None:
        # try plural dict form on base key
        for loc in locales_to_try:
            cat = load_catalog(loc)
            base_val = _lookup(cat, text_key)
            if isinstance(base_val, dict):
                value = base_val
                break
    if isinstance(value, dict):
        # plural map
        if count is not None:
            try:
                n = int(count)
            except (TypeError, ValueError):
                n = None
            if n == 0 and 'zero' in value:
                value = value['zero']
            elif n == 1 and 'one' in value:
                value = value['one']
            elif n == 2 and 'two' in value:
                value = value['two']
            elif 'other' in value:
                value = value['other']
            else:
                value = next(iter(value.values()))
        else:
            value = value.get('other', next(iter(value.values()))) if value else text_key
    if value is None:
        value = default if default is not None else text_key
    # string formatting
    if isinstance(value, str):
        # inject count if provided
        format_kwargs = dict(kwargs)
        if count is not None and 'count' not in format_kwargs:
            format_kwargs['count'] = count
        if format_kwargs:
            try:
                return value.format(**format_kwargs)
            except (KeyError, IndexError, ValueError):
                # try percent-style? keep original
                try:
                    return value % format_kwargs
                except Exception:
                    return value
        return value
    return value


t = translate


def _(key: Any, *args, **kwargs) -> Any:
    return translate(key, *args, **kwargs)


def gettext(key: Any, *args, **kwargs) -> Any:
    return translate(key, *args, **kwargs)


def ngettext(singular: str, plural: str, n: int, **kwargs) -> Any:
    kwargs.setdefault('count', n)
    key = singular if n == 1 else plural
    # try singular/plural as keys first
    val = translate(singular if n == 1 else plural, count=n, **kwargs)
    if val in (singular, plural):
        # fallback to english pluralization
        val = singular if n == 1 else plural
    return val


def pluralize(key: str, count: Any, locale: Any = None, **kwargs) -> Any:
    return translate(key, locale=locale, count=count, **kwargs)


# ---------------------------------------------------------------------------
# Locale accessors
# ---------------------------------------------------------------------------

def _flask_session():
    try:
        from flask import session
        return session
    except Exception:
        return None


def current_locale() -> str:
    # Flask g
    try:
        from flask import g, has_request_context
        if has_request_context() and getattr(g, 'locale', None):
            loc = normalize_locale(g.locale)
            if loc:
                return loc
    except Exception:
        pass
    if has_request_context_safe():
        pass
    try:
        from flask import has_request_context, request, session
        if has_request_context():
            # query params
            for param in ('lang', 'locale', 'language', 'l'):
                try:
                    val = request.args.get(param) or request.form.get(param)
                except Exception:
                    val = None
                if val:
                    loc = normalize_locale(val)
                    if loc:
                        try:
                            session['locale'] = loc
                        except Exception:
                            pass
                        return loc
            # session
            try:
                for skey in ('locale', 'language', 'lang', 'preferred_locale'):
                    val = session.get(skey)
                    if val:
                        loc = normalize_locale(val)
                        if loc:
                            return loc
            except Exception:
                pass
            # user preference
            try:
                from flask_login import current_user
                if getattr(current_user, 'is_authenticated', False):
                    for attr in ('locale', 'language', 'preferred_language',
                                 'preferred_locale', 'lang'):
                        val = getattr(current_user, attr, None)
                        if val:
                            loc = normalize_locale(val)
                            if loc:
                                return loc
            except Exception:
                pass
            # Accept-Language header
            try:
                accept = request.headers.get('Accept-Language', '')
            except Exception:
                accept = ''
            for part in (accept or '').split(','):
                code = part.split(';')[0].strip()
                if not code:
                    continue
                loc = normalize_locale(code)
                if loc and loc in enabled_locales():
                    return loc
    except Exception:
        pass
    return default_locale()


def has_request_context_safe() -> bool:
    try:
        from flask import has_request_context
        return bool(has_request_context())
    except Exception:
        return False


def set_locale(locale: Any, session_store: bool = True) -> str:
    loc = normalize_locale(locale)
    if loc is None:
        loc = default_locale()
    try:
        from flask import g, has_request_context
        if has_request_context():
            g.locale = loc
    except Exception:
        pass
    if session_store:
        try:
            from flask import session, has_request_context
            if has_request_context():
                session['locale'] = loc
        except Exception:
            pass
    return loc


def get_locale(value: Any = None) -> str:
    if value is None:
        return current_locale()
    loc = normalize_locale(value)
    return loc if loc is not None else str(value)


# ---------------------------------------------------------------------------
# Negotiation
# ---------------------------------------------------------------------------

def negotiate_locale(*args, **kwargs) -> str:
    """Negotiate a locale from request/user/session/header/query."""
    request_obj = kwargs.get('request')
    if request_obj is None and args:
        request_obj = args[0]
    if request_obj is None:
        try:
            from flask import has_request_context, request as _req
            if has_request_context():
                request_obj = _req
        except Exception:
            request_obj = None
    user = kwargs.get('user', kwargs.get('current_user'))
    session_obj = kwargs.get('session', kwargs.get('session_obj'))
    accept_language = kwargs.get('accept_language', kwargs.get('accept'))
    query = (kwargs.get('query') or kwargs.get('lang') or kwargs.get('locale')
             or kwargs.get('language'))
    # unwrap request
    req = request_obj
    if req is not None:
        try:
            if query is None:
                for param in ('lang', 'locale', 'language', 'l'):
                    try:
                        query = req.args.get(param) or req.form.get(param)
                    except Exception:
                        query = None
                    if query:
                        break
        except Exception:
            pass
        if accept_language is None:
            try:
                accept_language = req.headers.get('Accept-Language', '')
            except Exception:
                accept_language = ''
        if session_obj is None:
            try:
                session_obj = req.cookies  # placeholder
            except Exception:
                session_obj = None
    # user preference
    if user is None:
        try:
            from flask_login import current_user
            if getattr(current_user, 'is_authenticated', False):
                user = current_user
        except Exception:
            user = None
    if query:
        loc = normalize_locale(query)
        if loc:
            return loc
    # user preference
    if user is not None:
        for attr in ('locale', 'language', 'preferred_language',
                     'preferred_locale', 'lang'):
            val = getattr(user, attr, None) if not isinstance(user, dict) else user.get(attr)
            if val:
                loc = normalize_locale(val)
                if loc:
                    return loc
    if isinstance(user, dict):
        for attr in ('locale', 'language', 'preferred_language'):
            val = user.get(attr)
            if val:
                loc = normalize_locale(val)
                if loc:
                    return loc
    # session
    sess = session_obj
    if sess is None:
        try:
            from flask import session as _s
            sess = _s
        except Exception:
            sess = None
    if sess is not None:
        try:
            for skey in ('locale', 'language', 'lang', 'preferred_locale'):
                val = sess.get(skey) if hasattr(sess, 'get') else None
                if val:
                    loc = normalize_locale(val)
                    if loc:
                        return loc
        except Exception:
            pass
    # header
    if accept_language:
        for part in str(accept_language).split(','):
            code = part.split(';')[0].strip()
            if not code:
                continue
            loc = normalize_locale(code)
            if loc and loc in enabled_locales():
                return loc
    return default_locale()


detect_locale = negotiate_locale
resolve_locale = negotiate_locale


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------

_ARABIC_DIGITS = str.maketrans('0123456789', '٠١٢٣٤٥٦٧٨٩')


def format_date(value: Any, locale: Any = None, fmt: str | None = None) -> str:
    if value is None or value == '':
        return ''
    dt = value
    if isinstance(value, str):
        text = value.strip()
        for parser in (_parse_iso_datetime, _parse_iso_date):
            try:
                dt = parser(text)
                break
            except Exception:
                dt = None
        if dt is None:
            return text
    if fmt is None:
        if is_rtl(locale):
            fmt = '%d/%m/%Y'
        else:
            fmt = '%Y-%m-%d'
    try:
        return dt.strftime(fmt)
    except Exception:
        return str(value)


def _parse_iso_datetime(text: str):
    from datetime import datetime
    return datetime.fromisoformat(text.replace('Z', '+00:00'))


def _parse_iso_date(text: str):
    from datetime import datetime
    return datetime.strptime(text, '%Y-%m-%d').date()


def format_datetime(value: Any, locale: Any = None, fmt: str | None = None) -> str:
    if value is None or value == '':
        return ''
    if fmt is None:
        fmt = '%Y-%m-%d %H:%M'
    return format_date(value, locale=locale, fmt=fmt)


def format_number(value: Any, locale: Any = None) -> str:
    if value is None or value == '':
        return ''
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    formatted = f'{number:,.2f}'.rstrip('0').rstrip('.') if isinstance(value, float) else f'{number:,.0f}'
    # Heuristic: keep 2 decimals if input had decimals
    try:
        if isinstance(value, str) and '.' in value:
            formatted = f'{number:,.2f}'
        elif isinstance(value, float):
            formatted = f'{number:,.2f}'
    except Exception:
        pass
    if is_rtl(locale) and str(locale).split('-')[0].lower() == 'ar':
        formatted = formatted.translate(_ARABIC_DIGITS)
    return formatted


def format_money(value: Any, locale: Any = None, currency: Any = None) -> str:
    if currency is None:
        cfg = app_config()
        currency = cfg.get('currency') or cfg.get('currency_code') or 'USD'
    try:
        number = float(value)
        formatted = f'{number:,.2f}'
    except (TypeError, ValueError):
        formatted = str(value)
    if is_rtl(locale) and str(locale).split('-')[0].lower() == 'ar':
        formatted = formatted.translate(_ARABIC_DIGITS)
    return f'{currency} {formatted}'


def format_currency(value: Any, locale: Any = None, currency: Any = None) -> str:
    return format_money(value, locale=locale, currency=currency)


# ---------------------------------------------------------------------------
# Missing keys / reports
# ---------------------------------------------------------------------------

def missing_keys(locale: Any = None, reference: Any = None) -> list[str]:
    loc = normalize_locale(locale) if locale is not None else current_locale()
    ref = normalize_locale(reference) if reference is not None else default_locale()
    ref_catalog = load_catalog(ref)
    target = load_catalog(loc)
    return [key for key in ref_catalog.keys() if key not in target]


def missing_key_report(locale: Any = None, reference: Any = None) -> dict:
    loc = normalize_locale(locale) if locale is not None else current_locale()
    ref = normalize_locale(reference) if reference is not None else default_locale()
    missing = missing_keys(loc, ref)
    return {
        'locale': loc,
        'reference': ref,
        'missing': missing,
        'count': len(missing),
        'total': len(load_catalog(ref)),
    }


# ---------------------------------------------------------------------------
# Export / import
# ---------------------------------------------------------------------------

def export_catalog(locale: Any = None, format: str = 'dict') -> Any:
    loc = normalize_locale(locale) if locale is not None else current_locale()
    raw = load_catalog_raw(loc)
    if format in ('yaml', 'yml', 'text', 'str'):
        if yaml is None:
            return raw
        return yaml.dump(raw, allow_unicode=True, sort_keys=False)
    return raw


def export_translations(locale: Any = None, format: str = 'dict') -> Any:
    return export_catalog(locale, format=format)


def import_catalog(locale: Any, data: Any) -> str:
    loc = normalize_locale(locale)
    if loc is None:
        loc = str(locale)
    if isinstance(data, (bytes, bytearray)):
        data = data.decode('utf-8')
    if isinstance(data, str):
        if yaml is None:
            raise RuntimeError('PyYAML is required to import catalogs')
        data = yaml.safe_load(data)
    if not isinstance(data, dict):
        raise ValueError('Catalog data must be a mapping')
    path = locales_dir() / f'{loc}.yaml'
    path.parent.mkdir(parents=True, exist_ok=True)
    if yaml is not None:
        path.write_text(yaml.dump(data, allow_unicode=True, sort_keys=False),
                        encoding='utf-8')
    else:
        import json
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                        encoding='utf-8')
    clear_catalog_cache(loc)
    return loc


import_translations = import_catalog


# ---------------------------------------------------------------------------
# Jinja / template helpers
# ---------------------------------------------------------------------------

def locale_dir(locale: Any = None) -> str:
    return 'rtl' if is_rtl(locale) else 'ltr'


dir_for = locale_dir


# ---------------------------------------------------------------------------
# Compatibility aliases
# ---------------------------------------------------------------------------

def available_locales() -> list[str]:
    return enabled_locales()


def init_i18n(app=None) -> bool:
    """Compatibility shim for Flask-Babel style initialization."""
    if app is not None:
        try:
            app.config.setdefault('BABEL_DEFAULT_LOCALE', default_locale())
            app.config.setdefault('BABEL_TRANSLATION_DIRECTORIES', str(locales_dir()))
        except Exception:
            pass
    return True


def setup_i18n(app=None) -> bool:
    return init_i18n(app)


tr = t


def supported_locales() -> list[str]:
    return enabled_locales()


def locales() -> list[str]:
    return enabled_locales()


# module-level mutable-ish constants refreshed lazily via functions; keep static too
try:
    LOCALES = enabled_locales()
except Exception:
    LOCALES = ['en', 'ar']


__all__ = [
    'qf_dir', 'locales_dir', 'app_config', 'default_locale', 'enabled_locales',
    'rtl_locales', 'normalize_locale', 'is_rtl', 'fallback_chain',
    'load_catalog_raw', 'load_catalog', 'get_catalog', 'catalog', 'clear_catalog_cache',
    'translate', 't', '_', 'gettext', 'ngettext', 'pluralize',
    'current_locale', 'set_locale', 'get_locale', 'negotiate_locale',
    'detect_locale', 'resolve_locale', 'format_date', 'format_datetime',
    'format_number', 'format_money', 'format_currency', 'missing_keys',
    'missing_key_report', 'export_catalog', 'export_translations', 'import_catalog',
    'import_translations', 'locale_dir', 'dir_for', 'available_locales',
    'supported_locales', 'locales', 'DEFAULT_LOCALE', 'ENABLED_LOCALES',
    'RTL_LOCALES', 'LOCALES_DIR', 'LOCALES', 'init_i18n', 'setup_i18n', 'tr',
]
