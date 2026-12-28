"""QF localization, i18n and RTL support.

This module provides locale negotiation, translation catalogs, pluralization,
locale-aware formatting and RTL helpers. It is generic and metadata-driven:
page/view/field/action labels can be translated via catalogs or localized maps
without page-specific Python.
"""
from __future__ import annotations

import os
import re
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Iterable

import yaml

ROOT = Path(__file__).resolve().parents[2]

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)

# In-memory catalog cache.
_catalog_cache: dict[str, dict] = {}
_missing_keys: set[str] = set()
_locale_var: ContextVar[str | None] = ContextVar('qf_locale', default=None)
_LOCALE_RE = re.compile(r'^[A-Za-z]{2,8}(?:[-_][A-Za-z0-9]{1,8})*$')
_PLURAL_KEYS = frozenset({'zero', 'one', 'two', 'few', 'many', 'other'})
_UI_TEXT_KEYS = frozenset({
    'title', 'label', 'description', 'help', 'placeholder', 'submit',
    'empty', 'section', 'message', 'all_label', 'search_placeholder',
    'label_column', 'subtitle', 'tooltip', 'prompt', 'ok_label',
    'cancel_label', 'empty_label', 'placeholder_text',
})


def _app_config() -> dict:
    try:
        from hms.services.qf_app import load_app_config
        data = load_app_config()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def locales_dir() -> Path:
    env = os.environ.get('QF_LOCALES_DIR')
    if env:
        return Path(env).resolve()
    try:
        from hms.services.qf_app import qf_dir
        return qf_dir() / 'locales'
    except Exception:
        return ROOT / 'qf' / 'locales'


def default_locale() -> str:
    for env_key in ('QF_DEFAULT_LOCALE', 'DEFAULT_LOCALE'):
        value = os.environ.get(env_key)
        if value:
            return str(value).split('.')[0].replace('_', '-')
    cfg = _app_config()
    for key in ('default_locale', 'locale', 'default_language', 'language'):
        value = cfg.get(key)
        if value:
            return str(value)
    value = os.environ.get('LANG')
    if value:
        return str(value).split('.')[0].replace('_', '-')
    return 'en'


def enabled_locales() -> list[str]:
    env = os.environ.get('QF_ENABLED_LOCALES') or os.environ.get('QF_LOCALES')
    if env:
        return [part.strip() for part in env.split(',') if part.strip()]
    cfg = _app_config()
    for key in ('enabled_locales', 'locales', 'supported_locales', 'languages'):
        value = cfg.get(key)
        if isinstance(value, (list, tuple)):
            return [str(item) for item in value if item]
        if isinstance(value, str):
            return [part.strip() for part in value.split(',') if part.strip()]
    directory = locales_dir()
    try:
        found = sorted(p.stem for p in directory.glob('*.yaml'))
        if found:
            return found
    except Exception:
        pass
    try:
        found = sorted(p.stem for p in directory.glob('*.yml'))
        if found:
            return found
    except Exception:
        pass
    return [default_locale()]


def rtl_locales() -> set[str]:
    cfg = _app_config()
    value = cfg.get('rtl') or cfg.get('rtl_locales') or cfg.get('rtl_languages')
    configured = 'rtl' in cfg or 'rtl_locales' in cfg or 'rtl_languages' in cfg
    result: set[str] = set()
    if isinstance(value, (list, tuple)):
        result.update(str(item).lower() for item in value)
        configured = True
    elif isinstance(value, str):
        result.update(part.strip().lower() for part in value.split(',') if part.strip())
        configured = True
    env = os.environ.get('QF_RTL_LOCALES')
    if env:
        result.update(part.strip().lower() for part in env.split(',') if part.strip())
        configured = True
    if not configured:
        result.update({'ar', 'he', 'fa', 'ur'})
    return result


def _normalize_locale(locale: Any) -> str:
    if locale is None:
        return default_locale()
    text = str(locale).strip()
    if not text:
        return default_locale()
    text = text.replace('_', '-')
    parts = [part for part in text.split('-') if part]
    if not parts:
        return default_locale()
    normal = [parts[0].lower()]
    normal.extend(part.upper() if len(part) == 2 else part for part in parts[1:])
    return '-'.join(normal)


def _validate_locale_code(locale: Any) -> str:
    text = str(locale).strip().replace('_', '-')
    if not text or not _LOCALE_RE.match(text):
        raise ValueError(f'Invalid locale code: {locale!r}')
    return _normalize_locale(text)


def supported_locale(candidate: Any, include_catalogs: bool = False) -> str | None:
    """Resolve a requested locale against enabled locales and catalogs.

    Runtime negotiation only selects enabled locales. Builder catalog tools
    pass ``include_catalogs=True`` so imported-but-not-yet-enabled files remain
    editable/previewable.
    """
    if candidate in (None, ''):
        return None
    loc = _normalize_locale(candidate)
    enabled = [_normalize_locale(item) for item in enabled_locales()]
    for item in enabled:
        if item.lower() == loc.lower():
            return item
    base = _base_language(loc)
    for item in enabled:
        if _base_language(item) == base:
            return item
    if include_catalogs:
        path = _catalog_path(loc)
        if path is not None:
            stem = _normalize_locale(path.stem)
            for item in enabled:
                if item.lower() == stem.lower():
                    return item
            return stem
    default = _normalize_locale(default_locale())
    if loc.lower() == default.lower() or _base_language(loc) == _base_language(default):
        return default
    return None


def _base_language(locale: str) -> str:
    return locale.split('-')[0].split('_')[0].lower()


def fallback_chain(locale: Any = None) -> list[str]:
    locale = _normalize_locale(locale if locale is not None else get_locale())
    chain: list[str] = []
    if locale not in chain:
        chain.append(locale)
    base = _base_language(locale)
    if base and base not in chain:
        chain.append(base)
    default = _normalize_locale(default_locale())
    if default not in chain:
        chain.append(default)
    if 'en' not in chain:
        chain.append('en')
    # de-duplicate while preserving order
    seen: set[str] = set()
    result: list[str] = []
    for item in chain:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _catalog_path(locale: str) -> Path | None:
    directory = locales_dir()
    try:
        locale = _validate_locale_code(locale)
    except (TypeError, ValueError):
        return None
    candidates = [
        locale,
        locale.lower(),
        locale.replace('-', '_'),
        locale.replace('_', '-'),
        _base_language(locale),
    ]
    seen: set[str] = set()
    for candidate in candidates:
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        for suffix in ('.yaml', '.yml', '.json'):
            path = directory / f'{candidate}{suffix}'
            if path.is_file():
                return path
    return None


def _flatten(prefix: str, value: Any, out: dict) -> None:
    if isinstance(value, dict):
        if prefix and value and all(isinstance(v, str) for v in value.values()):
            keys = {str(k).lower() for k in value.keys()}
            # Plural forms stay grouped so t(key, count=...) can resolve them.
            if keys and keys <= _PLURAL_KEYS:
                out[prefix] = value
                return
            # Detect localized map: all values are strings and keys look like locales.
            enabled = set(x.lower() for x in enabled_locales())
            if len(value) <= 8 and keys & (enabled | {'en', 'ar', 'fr', 'es', 'am', 'he', 'fa', 'ur'}):
                out[prefix] = value
                return
        for key, item in value.items():
            new_prefix = f'{prefix}.{key}' if prefix else str(key)
            _flatten(new_prefix, item, out)
    elif isinstance(value, list):
        out[prefix] = value
    else:
        if prefix:
            out[prefix] = value


def _unwrap_locale_root(data: Any, locale: str) -> Any:
    if isinstance(data, dict) and len(data) == 1 and locale in data and isinstance(data[locale], dict):
        return data[locale]
    if isinstance(data, dict) and locale.lower() in {str(k).lower() for k in data.keys()}:
        for key, value in data.items():
            if str(key).lower() == locale.lower() and isinstance(value, dict):
                # only unwrap if other top-level keys absent
                if len(data) == 1:
                    return value
    return data


def load_catalog(locale: Any = None) -> dict:
    try:
        locale = _validate_locale_code(
            locale if locale is not None else default_locale())
    except (TypeError, ValueError):
        return {}
    cache_key = locale
    if cache_key in _catalog_cache:
        return _catalog_cache[cache_key]
    path = _catalog_path(locale)
    data: dict = {}
    if path is not None:
        try:
            raw = yaml.load(path.read_text(encoding='utf-8'), Loader=_YAML_LOADER)
        except Exception:
            raw = None
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        raw = _unwrap_locale_root(raw, locale)
        if isinstance(raw, dict):
            _flatten('', raw, data)
    _catalog_cache[cache_key] = data
    return data


def clear_catalog_cache() -> None:
    _catalog_cache.clear()


def _is_localized_map(value: Any) -> bool:
    return (isinstance(value, dict) and bool(value)
            and all(isinstance(v, str) for v in value.values())
            and any(str(k).lower() in {x.lower() for x in enabled_locales()} | {'en', 'ar', 'he', 'fa', 'ur', 'fr', 'es', 'am'}
                    for k in value.keys()))


def _choose_localized(value: dict, locale: str) -> str:
    chain = fallback_chain(locale)
    for loc in chain:
        for key, val in value.items():
            if str(key).lower() == str(loc).lower():
                return val
    # base language
    for loc in chain:
        base = _base_language(loc)
        for key, val in value.items():
            if str(key).lower() == base:
                return val
    return list(value.values())[0]


def is_rtl(locale: Any = None) -> bool:
    locale = _normalize_locale(locale if locale is not None else get_locale())
    base = _base_language(locale)
    return base in rtl_locales() or locale.lower() in rtl_locales()


def direction(locale: Any = None) -> str:
    return 'rtl' if is_rtl(locale) else 'ltr'


def _plural_form(locale: str, count: Any) -> str:
    if count is None:
        return 'other'
    try:
        number = float(count)
        if not number.is_integer():
            return 'other'
        n = int(number)
    except (TypeError, ValueError):
        return 'other'
    base = _base_language(locale)
    if base == 'ar':
        if n == 0:
            return 'zero'
        if n == 1:
            return 'one'
        if n == 2:
            return 'two'
        mod = abs(n) % 100
        if 3 <= mod <= 10:
            return 'few'
        if 11 <= mod <= 99:
            return 'many'
        return 'other'
    # English-like default
    if n == 1:
        return 'one'
    if n == 0:
        return 'zero'
    return 'other'


def _resolve_plural(value: dict, locale: str, kwargs: dict) -> Any:
    count = kwargs.get('count', kwargs.get('n'))
    form = _plural_form(locale, count)
    for key in (form, 'other', 'many', 'few', 'one', 'zero'):
        if key in value:
            return value[key]
    return list(value.values())[0] if value else ''


def _record_missing(key: str) -> None:
    try:
        if not key or any(ord(char) > 127 for char in key):
            return
        _missing_keys.add(key)
    except Exception:
        pass


def missing_keys() -> list[str]:
    return sorted(_missing_keys)


def clear_missing_keys() -> None:
    _missing_keys.clear()


def get_locale() -> str:
    # Cached per request if possible.
    try:
        from flask import g, has_request_context
        if has_request_context():
            cached = getattr(g, '_qf_locale', None)
            if cached:
                return cached
    except Exception:
        pass
    # explicit override
    try:
        from flask import has_request_context
        if has_request_context():
            from flask import request
            # allow manual override via g set by set_locale
            pass
    except Exception:
        pass
    locale = _locale_var.get()
    if not locale:
        locale = negotiate_locale()
    try:
        from flask import g, has_request_context
        if has_request_context():
            g._qf_locale = locale
    except Exception:
        pass
    return locale


def set_locale(locale: Any, persist_session: bool = True) -> str:
    locale = supported_locale(locale) or _normalize_locale(locale)
    _locale_var.set(locale)
    try:
        from flask import g, has_request_context, session
        if has_request_context():
            g._qf_locale = locale
            if persist_session:
                try:
                    session['locale'] = locale
                    session['lang'] = locale
                    session['language'] = locale
                except Exception:
                    pass
    except Exception:
        pass
    return locale


def _parse_accept_language(header: str | None) -> list[str]:
    if not header:
        return []
    items: list[tuple[str, float]] = []
    for part in header.split(','):
        part = part.strip()
        if not part:
            continue
        if ';' in part:
            lang, qpart = part.split(';', 1)
            lang = lang.strip()
            q = 1.0
            m = re.search(r'q=([0-9.]+)', qpart)
            if m:
                try:
                    q = float(m.group(1))
                except ValueError:
                    q = 1.0
        else:
            lang = part
            q = 1.0
        if lang and lang != '*' and q > 0:
            items.append((lang.strip(), q))
    items.sort(key=lambda x: x[1], reverse=True)
    return [lang for lang, _ in items]


def negotiate_locale(request=None, user=None) -> str:
    req = request
    if req is None:
        try:
            from flask import has_request_context, request as flask_request
            if has_request_context():
                req = flask_request
        except Exception:
            req = None

    default = _normalize_locale(default_locale())

    # 1. URL parameters (explicit choice, persisted to session)
    if req is not None:
        args = getattr(req, 'args', None)
        if args is not None:
            for param in ('lang', 'locale', 'language', 'l', 'loc'):
                try:
                    value = args.get(param)
                except Exception:
                    value = None
                if value:
                    resolved = supported_locale(value)
                    if resolved:
                        set_locale(resolved, persist_session=True)
                        return resolved

    # 2. Session
    if req is not None:
        sess = None
        try:
            from flask import session as flask_session
            sess = flask_session
        except Exception:
            sess = getattr(req, 'session', None)
        if sess is not None:
            for key in ('locale', 'lang', 'language', 'preferred_locale'):
                try:
                    value = sess.get(key) if hasattr(sess, 'get') else sess[key]
                except Exception:
                    value = None
                if value:
                    resolved = supported_locale(value)
                    if resolved:
                        return resolved

    # 3. User preference
    if user is None:
        try:
            from flask_login import current_user
            user = current_user
        except Exception:
            user = None
    if user is not None and getattr(user, 'is_authenticated', True):
        for attr in ('preferred_locale', 'preferred_language', 'locale', 'language', 'ui_locale'):
            value = getattr(user, attr, None)
            if value:
                resolved = supported_locale(value)
                if resolved:
                    return resolved

    # 4. Accept-Language header
    if req is not None:
        header = None
        try:
            header = req.headers.get('Accept-Language')
        except Exception:
            header = None
        for candidate in _parse_accept_language(header):
            resolved = supported_locale(candidate)
            if resolved:
                return resolved

    # 5. Default
    return default


def localize(value: Any, locale: Any = None) -> Any:
    """Resolve localized maps and translate strings."""
    if isinstance(value, dict) and _is_localized_map(value):
        locale = locale or get_locale()
        return _choose_localized(value, locale)
    if isinstance(value, dict):
        return {k: localize(v, locale) for k, v in value.items()}
    if isinstance(value, list):
        return [localize(item, locale) for item in value]
    if isinstance(value, str):
        # auto-translate if key exists? Keep as-is; callers use t()
        return value
    return value


def _format_translation(value: str, kwargs: dict) -> str:
    if not kwargs:
        return value
    try:
        return value.format(**kwargs)
    except Exception:
        try:
            return value.format_map(_SafeFormat(kwargs))
        except Exception:
            return value


def t(key: Any, locale: Any = None, default: Any = None, count: Any = None, **kwargs) -> Any:
    """Translate a key (or localized map) with fallback and formatting."""
    if key is None:
        return ''
    if isinstance(key, dict):
        if _is_localized_map(key):
            loc = locale or get_locale()
            return _format_translation(_choose_localized(key, loc), kwargs)
        # plural forms
        if any(k in key for k in ('one', 'other', 'few', 'many', 'zero', 'two')):
            loc = _normalize_locale(locale if locale is not None else get_locale())
            if count is not None and 'count' not in kwargs:
                kwargs['count'] = count
            result = _resolve_plural(key, loc, kwargs)
            if isinstance(result, str) and kwargs:
                try:
                    return result.format(**kwargs)
                except Exception:
                    return result
            return result
        return key
    if not isinstance(key, str):
        return key

    loc = _normalize_locale(locale if locale is not None else get_locale())
    if count is not None and 'count' not in kwargs:
        kwargs['count'] = count

    # If key itself is a localized-ish dotted path, try catalogs.
    value = None
    for locc in fallback_chain(loc):
        catalog = load_catalog(locc)
        if key in catalog:
            value = catalog[key]
            break

    if value is None:
        # Try nested traversal? catalog already flattened.
        _record_missing(key)
        value = default if default is not None else key

    if isinstance(value, dict):
        if _is_localized_map(value):
            value = _choose_localized(value, loc)
        else:
            value = _resolve_plural(value, loc, kwargs)

    if isinstance(value, str):
        return _format_translation(value, kwargs)
    return value


class _SafeFormat(dict):
    def __missing__(self, key):
        return '{' + key + '}'


# Aliases
translate = t
_ = t
gettext = t


def _translate_ui_leaf(value: Any, locale: str) -> Any:
    if isinstance(value, dict):
        if _is_localized_map(value):
            return _choose_localized(value, locale)
        if value and {str(k).lower() for k in value} <= _PLURAL_KEYS:
            return value
        return value
    if isinstance(value, list):
        return [_translate_ui_leaf(item, locale) for item in value]
    if isinstance(value, str):
        return t(value, locale=locale)
    return value


def localize_definition(value: Any, locale: Any = None) -> Any:
    """Return a copy of a QF definition with UI labels localized.

    Supports ``label``/``title``/``help``/``placeholder``/``empty``/``submit``
    and the rest of the UI-text keys, localized maps, and explicit
    ``label_key``/``title_key``/``help_key`` indirection.
    """
    loc = _normalize_locale(locale if locale is not None else get_locale())
    if isinstance(value, dict):
        if _is_localized_map(value):
            return _choose_localized(value, loc)
        if value and {str(k).lower() for k in value} <= _PLURAL_KEYS:
            return {key: _translate_ui_leaf(item, loc) for key, item in value.items()}
        out = {}
        for key, item in value.items():
            if key in _UI_TEXT_KEYS:
                source_key = value.get(f'{key}_key')
                if isinstance(source_key, str):
                    translated = t(source_key, locale=loc)
                    if translated == source_key:
                        translated = _translate_ui_leaf(item, loc)
                    out[key] = translated
                else:
                    out[key] = _translate_ui_leaf(item, loc)
            elif (key.endswith('_key') and isinstance(item, str)
                  and key[:-4] in _UI_TEXT_KEYS):
                out[key] = item
                base = key[:-4]
                if base not in value:
                    out[base] = t(item, locale=loc)
            else:
                out[key] = localize_definition(item, loc)
        return out
    if isinstance(value, list):
        return [localize_definition(item, loc) for item in value]
    if isinstance(value, str):
        return value
    return value


def locale_label(locale: Any) -> str:
    loc = _normalize_locale(locale)
    label = t(f'locale.{loc}', locale=loc, default='')
    if label and label != f'locale.{loc}':
        return label
    names = {'en': 'English', 'ar': 'العربية', 'fr': 'Français', 'es': 'Español'}
    return names.get(_base_language(loc), loc)


def available_locales() -> list[dict]:
    current = _normalize_locale(_locale_var.get() or default_locale())
    try:
        from flask import has_request_context, g
        if has_request_context() and getattr(g, '_qf_locale', None):
            current = _normalize_locale(g._qf_locale)
    except Exception:
        pass
    result = []
    seen = set()
    for code in enabled_locales():
        norm = _normalize_locale(code)
        if norm.lower() in seen:
            continue
        seen.add(norm.lower())
        result.append({'code': norm, 'label': locale_label(norm),
                       'active': norm.lower() == current.lower()})
    return result


def locale_url(locale: Any) -> str:
    loc = _normalize_locale(locale)
    try:
        from flask import has_request_context, request
        if not has_request_context():
            return f'?lang={loc}'
        from urllib.parse import urlencode
        args = request.args.to_dict(flat=False)
        args['lang'] = [loc]
        query = urlencode(args, doseq=True)
        return request.path + (f'?{query}' if query else '')
    except Exception:
        return f'?lang={loc}'


def render_email(template: str, locale: Any = None, **context) -> dict:
    """Render a catalog-backed email template (subject + body) for a locale."""
    loc = _normalize_locale(locale if locale is not None else get_locale())
    prefix = f'email.{template}'
    return {
        'subject': t(f'{prefix}.subject', locale=loc, **context),
        'body': t(f'{prefix}.body', locale=loc, **context),
        'locale': loc,
        'dir': direction(loc),
    }


def render_notification(template: str, locale: Any = None, **context) -> dict:
    """Render a catalog-backed in-app/notification template for a locale."""
    loc = _normalize_locale(locale if locale is not None else get_locale())
    prefix = f'notification.{template}'
    return {
        'title': t(f'{prefix}.title', locale=loc, **context),
        'body': t(f'{prefix}.body', locale=loc, **context),
        'locale': loc,
        'dir': direction(loc),
    }


def format_date(value: Any, locale: Any = None, format: str | None = None) -> str:
    if value is None:
        return ''
    from datetime import datetime, date
    dt = value
    if isinstance(value, str):
        text = value.strip()
        for fmt in ('%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d', '%d/%m/%Y'):
            try:
                dt = datetime.strptime(text[:19], fmt)
                break
            except ValueError:
                dt = None
        if dt is None:
            return value
    if isinstance(dt, datetime):
        d = dt.date()
    elif isinstance(dt, date):
        d = dt
    else:
        return str(value)
    loc = _normalize_locale(locale if locale is not None else get_locale())
    if format:
        try:
            return dt.strftime(format) if isinstance(dt, datetime) else d.strftime(format)
        except Exception:
            pass
    # locale-aware default
    if _base_language(loc) == 'ar':
        return d.strftime('%Y/%m/%d')
    return d.strftime('%Y-%m-%d')


def format_number(value: Any, locale: Any = None, decimals: int | None = None) -> str:
    if value is None:
        return ''
    try:
        num = float(value)
    except (TypeError, ValueError):
        return str(value)
    loc = _normalize_locale(locale if locale is not None else get_locale())
    if decimals is None:
        # preserve integer look
        if float(num).is_integer():
            decimals = 0
        else:
            decimals = 2
    formatted = f'{num:,.{decimals}f}'
    if _base_language(loc) == 'ar':
        # Arabic-Indic digits
        trans = str.maketrans('0123456789', '٠١٢٣٤٥٦٧٨٩')
        formatted = formatted.translate(trans)
        formatted = formatted.replace(',', '٬').replace('.', '٫')
    return formatted


def format_currency(value: Any, locale: Any = None, currency: str | None = None) -> str:
    if value in (None, ''):
        return ''
    try:
        float(value)
    except (TypeError, ValueError):
        return str(value)
    loc = _normalize_locale(locale if locale is not None else get_locale())
    if currency is None:
        currency = 'ETB' if _base_language(loc) == 'ar' else 'USD'
    amount = format_number(value, loc)
    symbols = {'USD': '$', 'ETB': 'Br', 'EUR': '€', 'GBP': '£', 'SAR': '﷼'}
    code = str(currency).upper()
    symbol = symbols.get(code, code)
    if _base_language(loc) == 'ar':
        return f'{amount} {symbol}'
    return f'{symbol}{amount}'


def export_catalog(locale: Any = None) -> str:
    import yaml as _yaml
    loc = _normalize_locale(locale if locale is not None else get_locale())
    catalog = load_catalog(loc)
    # unflatten? return flat yaml
    return _yaml.safe_dump(catalog, allow_unicode=True, sort_keys=False, default_flow_style=False)


def import_catalog(locale: Any, data: Any, merge: bool = True) -> dict:
    loc = _validate_locale_code(locale)
    if isinstance(data, str):
        try:
            parsed = yaml.load(data, Loader=_YAML_LOADER)
        except Exception:
            parsed = None
        if not isinstance(parsed, dict):
            raise ValueError('Catalog data must be a mapping')
        data = parsed
    if not isinstance(data, dict):
        raise ValueError('Catalog data must be a mapping')
    data = _unwrap_locale_root(data, loc)
    # flatten
    flat: dict = {}
    _flatten('', data, flat)
    path = locales_dir() / f'{loc}.yaml'
    locales_dir().mkdir(parents=True, exist_ok=True)
    existing = {}
    if merge and path.is_file():
        try:
            existing = load_catalog(loc)
        except Exception:
            existing = {}
    if merge:
        existing = dict(existing)
        existing.update(flat)
        flat = existing
    path.write_text(
        yaml.safe_dump(flat, allow_unicode=True, sort_keys=False, default_flow_style=False),
        encoding='utf-8')
    clear_catalog_cache()
    return {'locale': loc, 'keys': len(flat), 'path': str(path)}


def catalog_report(locale: Any, base: Any = None) -> dict:
    """Compare a locale catalog against the default/base catalog."""
    loc = _normalize_locale(locale)
    base_loc = _normalize_locale(base if base is not None else default_locale())
    base_keys = set(load_catalog(base_loc))
    locale_keys = set(load_catalog(loc))
    return {
        'locale': loc,
        'base': base_loc,
        'keys': len(locale_keys),
        'missing': sorted(base_keys - locale_keys),
        'extra': sorted(locale_keys - base_keys),
        'runtime_missing': missing_keys(),
    }


def list_catalog_locales() -> list[str]:
    codes = [_normalize_locale(item) for item in enabled_locales()]
    directory = locales_dir()
    try:
        for path in sorted(list(directory.glob('*.yaml')) + list(directory.glob('*.yml'))):
            code = _normalize_locale(path.stem)
            if code not in codes:
                codes.append(code)
    except Exception:
        pass
    return codes


def list_locales() -> list[str]:
    return enabled_locales()


def read_locale(locale: Any) -> dict:
    return load_catalog(locale)


def write_locale(locale: Any, data: Any) -> dict:
    return import_catalog(locale, data, merge=False)


def delete_locale(locale: Any) -> bool:
    loc = _validate_locale_code(locale)
    directory = locales_dir()
    removed = False
    if directory.is_dir():
        for path in sorted(directory.iterdir()):
            if (path.is_file() and path.suffix in ('.yaml', '.yml', '.json')
                    and _normalize_locale(path.stem).lower() == loc.lower()):
                path.unlink()
                removed = True
    if removed:
        clear_catalog_cache()
    return removed


def validate_locale(locale: Any) -> bool:
    loc = _normalize_locale(locale)
    return loc in enabled_locales() or _catalog_path(loc) is not None or loc == default_locale()


# Context helpers
def current_locale() -> str:
    return get_locale()


def locale_context() -> dict:
    loc = get_locale()
    return {
        'locale': loc,
        'dir': direction(loc),
        'direction': direction(loc),
        'is_rtl': is_rtl(loc),
        't': t,
        'translate': translate,
        '_': _,
        'format_date': format_date,
        'format_number': format_number,
        'format_currency': format_currency,
        'localize': localize,
        'pluralize': pluralize,
        'locales': available_locales(),
        'locale_url': locale_url,
        'locale_label': locale_label,
        'render_email': render_email,
        'render_notification': render_notification,
    }


# Flask integration helpers
def init_app(app) -> None:
    try:
        @app.context_processor
        def _inject_locale():
            return locale_context()

        @app.before_request
        def _negotiate():
            try:
                # Explicit ?lang=... persists to session inside negotiate_locale;
                # a negotiated default/header choice must not lock the session.
                set_locale(negotiate_locale(), persist_session=False)
                try:
                    app.login_manager.login_message = t('auth.login_required')
                except Exception:
                    pass
            except Exception:
                pass

        # template filters
        app.add_template_filter(t, 't')
        app.add_template_filter(translate, 'translate')
        app.add_template_filter(format_date, 'format_date')
        app.add_template_filter(format_number, 'format_number')
        app.add_template_filter(format_currency, 'format_currency')
        app.add_template_filter(pluralize, 'pluralize')
        try:
            app.jinja_env.globals['t'] = t
            app.jinja_env.globals['translate'] = translate
            app.jinja_env.globals['_'] = _
            app.jinja_env.globals['locale'] = get_locale
            app.jinja_env.globals['dir'] = lambda: direction()
            app.jinja_env.globals['is_rtl'] = is_rtl
            app.jinja_env.globals['locale_url'] = locale_url
            app.jinja_env.globals['locale_label'] = locale_label
            app.jinja_env.globals['available_locales'] = available_locales
            app.jinja_env.globals['pluralize'] = pluralize
            app.jinja_env.globals['render_email'] = render_email
            app.jinja_env.globals['render_notification'] = render_notification
        except Exception:
            pass
    except Exception:
        pass



def pluralize(*args, **kwargs):
    """Flexible pluralization helper.

    Supports:
      pluralize(count, singular, plural=None)
      pluralize(key, count=..., locale=...)
      pluralize(mapping, count=...)
    """
    locale = kwargs.get('locale')
    loc = _normalize_locale(locale if locale is not None else get_locale())
    # mapping form
    if args and isinstance(args[0], dict):
        mapping = args[0]
        count = kwargs.get('count', kwargs.get('n', 1))
        result = _resolve_plural(mapping, loc, {'count': count})
        if isinstance(result, str):
            values = {k: v for k, v in kwargs.items() if k != 'locale'}
            values.setdefault('count', count)
            values.setdefault('n', count)
            return _format_translation(result, values)
        return result
    # key form
    if args and isinstance(args[0], str) and len(args) == 1:
        key = args[0]
        count = kwargs.get('count', kwargs.get('n', 1))
        return t(key, locale=locale, count=count, **{k: v for k, v in kwargs.items() if k not in ('locale', 'count', 'n')})
    # count, singular, plural form
    if len(args) >= 2:
        count = args[0]
        singular = args[1]
        plural = args[2] if len(args) > 2 else None
        if plural is None:
            plural = singular + ('s' if not singular.endswith('s') else '')
        return singular if _plural_form(loc, count) == 'one' else plural
    return ''


def ngettext(singular, plural, count, locale=None, **kwargs):
    """Standard gettext-style plural selection: ngettext(singular, plural, n)."""
    loc = _normalize_locale(locale if locale is not None else get_locale())
    text = singular if _plural_form(loc, count) == 'one' else plural
    values = dict(kwargs)
    values.setdefault('count', count)
    values.setdefault('n', count)
    return _format_translation(text, values)

__all__ = [
    'default_locale', 'enabled_locales', 'rtl_locales', 'fallback_chain',
    'load_catalog', 'clear_catalog_cache', 'is_rtl', 'direction', 't',
    'translate', '_', 'localize', 'get_locale', 'set_locale', 'negotiate_locale',
    'format_date', 'format_number', 'format_currency', 'export_catalog',
    'import_catalog', 'list_locales', 'read_locale', 'write_locale',
    'delete_locale', 'validate_locale', 'missing_keys', 'clear_missing_keys',
    'locale_context', 'current_locale', 'init_app', 'locales_dir', 'pluralize',
    'ngettext', 'supported_locale', 'catalog_report', 'list_catalog_locales',
    'localize_definition', 'locale_label', 'available_locales', 'locale_url',
    'render_email', 'render_notification',
]
