"""Generic Qrokflow localization runtime (i18n + RTL).

Locale catalogs live in ``qf/locales/<locale>.yaml`` (or the active project's
``qf/locales`` directory).  A catalog is data::

    locale: ar
    name: Arabic
    native_name: العربية
    direction: rtl            # or rtl: true
    fallback: en
    currency_symbol: ر.س
    currency_position: after
    date_format: DD/MM/YYYY
    messages:
      "Dashboard": لوحة القيادة
      "item_count": {one: "عنصر واحد", other: "{count} عناصر"}
    emails:
      appointment_reminder:
        subject: "تذكير بموعد"
        body: "مرحباً {patient_name} ..."
    notifications:
      appointment_reminder:
        title: "تذكير بموعد"
        message: "..."

The runtime negotiates a locale from, in order: URL ``?lang=``, Flask
session, the authenticated user's ``locale`` preference, the
``Accept-Language`` header, the app default, and finally ``en``.  Missing
translations fall back along the declared ``fallback`` chain and then to the
source string, so the default English render stays byte-for-byte identical.

The module is generic engine code: no page, feature or vertical logic lives
here.  Every definition can use display strings directly (auto-extracted keys)
or explicit ``label_key`` / localized maps such as ``{en: ..., ar: ...}``.
"""
from __future__ import annotations

import calendar
import os
import re
from datetime import date, datetime
from pathlib import Path

import yaml

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)

LOCALE_CODE_RE = re.compile(r'^[a-z]{2,3}(?:-[a-z0-9]{2,8})*$')
_PLACEHOLDER_RE = re.compile(r'\{([A-Za-z_][A-Za-z0-9_]*)\}')
_TOKEN_RE = re.compile(r'YYYY|YY|MMMM|MMM|MM|M|DD|D|HH|H|mm|ss')

ARABIC_DIGITS = str.maketrans('0123456789', '٠١٢٣٤٥٦٧٨٩')
LTR = 'ltr'
RTL = 'rtl'
DEFAULT_LOCALE = 'en'
MAX_LOCALE_LENGTH = 32
_RTL_LANGUAGES = {'ar', 'he', 'fa', 'ur', 'ps', 'yi'}
_ARABIC_DIGIT_LANGUAGES = {'ar'}

# Display labels lifted from definitions and auto-translated at render time.
DISPLAY_FIELDS = frozenset({
    'label', 'title', 'subtitle', 'description', 'placeholder', 'help',
    'empty', 'submit', 'row_label', 'permission_message', 'all_label',
    'section', 'message', 'text', 'input_label',
})

_CATALOG_CACHE: dict[tuple, dict | None] = {}


class I18nError(ValueError):
    """Raised for an invalid locale code or catalog definition."""


# ---------------------------------------------------------------------------
# Locale codes and paths
# ---------------------------------------------------------------------------

def normalize_locale(locale) -> str | None:
    """Return a safe normalised locale code or ``None`` when invalid.

    Only language/region codes such as ``en``, ``ar`` or ``ar-sa`` are
    accepted.  Paths, empty values and arbitrary strings are rejected so a
    locale can never escape the catalog directory.
    """
    if not isinstance(locale, str):
        return None
    value = locale.strip().replace('_', '-').lower()
    if not value or len(value) > MAX_LOCALE_LENGTH:
        return None
    if not LOCALE_CODE_RE.fullmatch(value):
        return None
    return value


def validate_locale(locale) -> str:
    """Validate and normalise a locale code, raising :class:`I18nError`."""
    if locale is None or (isinstance(locale, str) and not locale.strip()):
        raise I18nError('Locale code is required.')
    value = normalize_locale(locale)
    if value is None:
        raise I18nError(
            f'Invalid locale code {locale!r}; expected a code like "en" or '
            f'"ar-sa".')
    return value


def locales_dir(directory=None) -> Path:
    """Return the catalog directory (explicit, env override or app default)."""
    if directory is not None:
        return Path(directory).resolve()
    override = os.environ.get('QF_LOCALES_DIR')
    if override:
        return Path(override).resolve()
    from hms.services.qf_app import qf_dir
    return (qf_dir() / 'locales').resolve()


def catalog_path(locale, directory=None) -> Path:
    """Resolve ``<locale>.yaml`` strictly inside the catalog directory."""
    code = validate_locale(locale)
    root = locales_dir(directory)
    path = (root / f'{code}.yaml').resolve()
    if path.parent != root:
        raise I18nError(f'Locale catalog escapes the locales directory: {code!r}')
    return path


def _yaml_load(text: str):
    try:
        return yaml.load(text, Loader=_YAML_LOADER)
    except yaml.YAMLError as exc:
        raise I18nError(f'Invalid locale catalog YAML: {exc}') from exc


def _read_catalog(locale, directory=None) -> dict | None:
    try:
        path = catalog_path(locale, directory)
    except I18nError:
        return None
    if not path.is_file():
        return None
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if key in _CATALOG_CACHE:
        return _CATALOG_CACHE[key]
    try:
        data = _yaml_load(path.read_text(encoding='utf-8'))
    except (I18nError, OSError):
        data = None
    if not isinstance(data, dict):
        data = None
    _CATALOG_CACHE[key] = data
    return data


def load_catalog_raw(locale, directory=None) -> dict | None:
    """Load one catalog exactly as stored (no fallback merging).

    Returns ``None`` when the code is invalid or the file is absent/invalid.
    Callers that need fallback behaviour use :func:`t`/:func:`locale_chain`.
    """
    code = normalize_locale(locale)
    if code is None:
        return None
    return _read_catalog(code, directory)


def list_catalog_locales(directory=None) -> list[str]:
    root = locales_dir(directory)
    if not root.is_dir():
        return []
    codes = []
    for path in sorted(root.glob('*.yaml')):
        code = normalize_locale(path.stem)
        if code and code == path.stem:
            codes.append(code)
    return codes


def clear_cache() -> None:
    """Clear the parsed-catalog cache (used by tests and the builder)."""
    _CATALOG_CACHE.clear()


# ---------------------------------------------------------------------------
# Catalog validation and metadata
# ---------------------------------------------------------------------------

def _validate_text_map(value, label: str, errors: list[str]) -> None:
    if not isinstance(value, dict):
        errors.append(f'{label} must be a mapping')
        return
    for key, message in value.items():
        if not isinstance(key, str) or not key.strip():
            errors.append(f'{label} keys must be non-empty strings')
            continue
        if isinstance(message, str):
            continue
        if isinstance(message, dict):
            form_keys = set(message)
            if not form_keys or not form_keys <= {
                    'zero', 'one', 'two', 'few', 'many', 'other'}:
                errors.append(
                    f'{label}[{key!r}] plural forms must use zero/one/two/few/'
                    'many/other')
                continue
            for form, text in message.items():
                if not isinstance(text, str):
                    errors.append(f'{label}[{key!r}].{form} must be a string')
            continue
        errors.append(f'{label}[{key!r}] must be a string or plural mapping')


def _validate_templates(value, label: str, errors: list[str]) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        errors.append(f'{label} must be a mapping')
        return
    allowed_fields = {
        'subject', 'body', 'title', 'message', 'text',
    }
    for key, template in value.items():
        if not isinstance(key, str) or not key.strip():
            errors.append(f'{label} keys must be non-empty strings')
            continue
        if isinstance(template, str):
            continue
        if not isinstance(template, dict):
            errors.append(f'{label}[{key!r}] must be a string or mapping')
            continue
        for field_name, text in template.items():
            if field_name not in allowed_fields:
                errors.append(
                    f'{label}[{key!r}] has unsupported field {field_name!r}')
            elif not isinstance(text, str):
                errors.append(f'{label}[{key!r}].{field_name} must be a string')


def validate_catalog_data(data, locale=None,
                          directory=None) -> list[str]:
    """Return a list of human-readable validation errors for a catalog.

    ``directory`` is used only to verify ``fallback`` references when given.
    """
    errors: list[str] = []
    if not isinstance(data, dict):
        return ['catalog must be a YAML mapping']
    declared = data.get('locale', locale)
    try:
        code = validate_locale(declared)
    except I18nError as exc:
        errors.append(str(exc))
        code = None
    if locale is not None:
        try:
            expected = validate_locale(locale)
        except I18nError as exc:
            errors.append(str(exc))
            expected = None
        if code and expected and code != expected:
            errors.append(
                f'catalog locale {code!r} does not match filename {expected!r}')
    for field in ('name', 'native_name', 'currency_symbol',
                  'currency_position', 'date_format', 'datetime_format',
                  'digits'):
        if field in data and data[field] is not None and not isinstance(
                data[field], str):
            errors.append(f'{field} must be a string')
    if data.get('direction') not in (None, LTR, RTL):
        errors.append('direction must be "ltr" or "rtl"')
    if 'rtl' in data and not isinstance(data['rtl'], bool):
        errors.append('rtl must be true or false')
    if data.get('currency_position') not in (None, 'before', 'after'):
        errors.append('currency_position must be "before" or "after"')
    if data.get('digits') not in (None, 'latin', 'arabic', 'arab'):
        errors.append('digits must be "latin" or "arabic"')
    fallback = data.get('fallback')
    if fallback not in (None, ''):
        fb = normalize_locale(fallback)
        if fb is None:
            errors.append(f'fallback {fallback!r} is not a valid locale code')
        elif code and fb == code:
            errors.append('fallback must not point to the same locale')
        elif directory is not None and not catalog_path(fb, directory).is_file():
            # A declared fallback may be the app default shipped elsewhere;
            # validation only warns at runtime, so keep it non-fatal here.
            pass
    if 'messages' in data:
        _validate_text_map(data.get('messages'), 'messages', errors)
    for section in ('emails', 'notifications'):
        _validate_templates(data.get(section), section, errors)
    return errors


def validate_catalog(data, locale=None, directory=None) -> dict:
    """Validate a catalog mapping and raise :class:`I18nError` on failure."""
    errors = validate_catalog_data(data, locale=locale, directory=directory)
    if errors:
        raise I18nError('; '.join(errors))
    return data


def catalog_metadata(locale=None, directory=None) -> dict:
    """Return resolved metadata (name, direction, rtl, fallback, counts)."""
    code = normalize_locale(locale) or app_default_locale()
    raw = _read_catalog(code, directory)
    exists = raw is not None
    raw = raw or {}
    language = code.split('-', 1)[0]
    declared_direction = raw.get('direction') or raw.get('dir')
    if 'rtl' in raw and isinstance(raw['rtl'], bool):
        rtl = raw['rtl']
    elif declared_direction in (LTR, RTL):
        rtl = declared_direction == RTL
    else:
        rtl = language in _RTL_LANGUAGES
    direction = RTL if rtl else LTR
    fallback = normalize_locale(raw.get('fallback'))
    messages = raw.get('messages') if isinstance(raw.get('messages'), dict) else {}
    return {
        'locale': code,
        'name': raw.get('name') or code.upper(),
        'native_name': raw.get('native_name') or raw.get('name') or code.upper(),
        'direction': direction,
        'dir': direction,
        'rtl': rtl,
        'fallback': fallback,
        'messages': messages,
        'emails': raw.get('emails') if isinstance(raw.get('emails'), dict) else {},
        'notifications': (raw.get('notifications')
                          if isinstance(raw.get('notifications'), dict) else {}),
        'currency_symbol': raw.get('currency_symbol'),
        'currency_position': raw.get('currency_position') or 'before',
        'date_format': raw.get('date_format'),
        'datetime_format': raw.get('datetime_format'),
        'digits': raw.get('digits') or (
            'arabic' if language in _ARABIC_DIGIT_LANGUAGES else 'latin'),
        'months': raw.get('months'),
        'exists': exists,
        'raw': raw,
    }


# ---------------------------------------------------------------------------
# App configuration and negotiation
# ---------------------------------------------------------------------------

def _app_config() -> dict:
    try:
        from hms.services.qf_app import load_app_config
        return load_app_config() or {}
    except Exception:
        return {}


def app_default_locale() -> str:
    config = _app_config()
    configured = normalize_locale(config.get('default_locale'))
    if configured:
        return configured
    locales = enabled_locales()
    return locales[0] if locales else DEFAULT_LOCALE


def _configured_locales() -> list[str]:
    config = _app_config()
    raw = config.get('locales')
    if raw is None:
        return list_catalog_locales()
    if isinstance(raw, str):
        raw = [part for part in raw.replace(' ', ',').split(',') if part]
    if not isinstance(raw, (list, tuple)):
        return []
    values = []
    for item in raw:
        code = normalize_locale(item)
        if code and code not in values:
            values.append(code)
    return values


def enabled_locales() -> list[str]:
    """Locales the application allows, default first."""
    default = normalize_locale(_app_config().get('default_locale')) or DEFAULT_LOCALE
    codes = _configured_locales()
    if not codes:
        codes = list_catalog_locales()
    if not codes:
        codes = [default]
    if default in codes:
        codes = [default] + [code for code in codes if code != default]
    else:
        codes = [default] + codes
    return codes


def available_locales() -> list[dict]:
    """Metadata for every enabled locale (for pickers and manifests)."""
    return [catalog_metadata(code) for code in enabled_locales()]


def locale_chain(locale=None, directory=None) -> list[str]:
    """Fallback chain: requested -> declared fallback -> app default -> en."""
    requested = normalize_locale(locale) or app_default_locale()
    chain: list[str] = []

    def push(code):
        code = normalize_locale(code)
        if code and code not in chain:
            chain.append(code)

    push(requested)
    current = requested
    for _ in range(8):
        raw = _read_catalog(current, directory) or {}
        fallback = normalize_locale(raw.get('fallback'))
        if not fallback or fallback in chain:
            break
        push(fallback)
        current = fallback
    push(app_default_locale())
    push(DEFAULT_LOCALE)
    return chain


def negotiate_locale(req=None, actor=None, available=None) -> str:
    """Pick the request locale using URL, session, user preference and headers."""
    from flask import has_request_context, request, session
    from flask_login import current_user

    if req is None and has_request_context():
        req = request
    if req is None:
        return app_default_locale()
    allowed = list(available) if available is not None else enabled_locales()
    if not allowed:
        allowed = [app_default_locale()]
    allowed_set = set(allowed)

    def accept(candidate) -> str | None:
        code = normalize_locale(candidate)
        if code and code in allowed_set:
            return code
        return None

    # 1. Explicit URL parameter.
    try:
        args = req.args
        chosen = accept(args.get('lang'))
        if chosen:
            return chosen
    except Exception:
        pass

    # 2. Flask session preference (never a placeholder cookie attribute).
    try:
        if has_request_context():
            chosen = accept(session.get('locale'))
            if chosen:
                return chosen
    except Exception:
        pass

    # 3. Authenticated user preference attribute.
    user = actor
    if user is None:
        try:
            if has_request_context() and getattr(current_user, 'is_authenticated', False):
                user = current_user
        except Exception:
            user = None
    if user is not None and getattr(user, 'is_authenticated', False):
        chosen = accept(getattr(user, 'locale', None))
        if chosen:
            return chosen

    # 4. Accept-Language header.
    header = ''
    try:
        header = req.headers.get('Accept-Language', '')
    except Exception:
        header = ''
    if header:
        candidates = []
        for part in header.split(','):
            token = part.split(';', 1)[0].strip()
            if token:
                candidates.append(token)
        for candidate in candidates:
            code = normalize_locale(candidate)
            if not code:
                continue
            if code in allowed_set:
                return code
            prefix = code.split('-', 1)[0]
            if prefix in allowed_set:
                return prefix

    # 5. App default, then first enabled, then English.
    default = normalize_locale(_app_config().get('default_locale'))
    if default and default in allowed_set:
        return default
    if allowed:
        return allowed[0]
    return DEFAULT_LOCALE


def current_locale() -> str:
    from flask import g, has_request_context
    if not has_request_context():
        return app_default_locale()
    cached = getattr(g, '_qf_locale', None)
    if cached:
        return cached
    try:
        locale = negotiate_locale()
    except Exception:
        locale = app_default_locale()
    g._qf_locale = locale
    return locale


def set_locale(locale, actor=None, persist_user=False) -> str:
    """Store a locale in the session and optionally on the user record."""
    from flask import has_request_context, session
    code = validate_locale(locale)
    if code not in enabled_locales():
        raise I18nError(f'Locale {code!r} is not enabled for this application.')
    if has_request_context():
        session['locale'] = code
    if persist_user and actor is not None and getattr(actor, 'is_authenticated', False):
        if hasattr(actor, 'locale'):
            actor.locale = code
    return code


def locale_url(locale) -> str:
    """Current URL with its ``lang`` query parameter switched to ``locale``."""
    from flask import has_request_context, request, url_for
    from urllib.parse import parse_qsl, urlencode, urlsplit
    code = normalize_locale(locale) or app_default_locale()
    if not has_request_context():
        return '/?lang=' + code
    # A POST error re-render must not point the language picker at a
    # POST-only action URL; return to the referring form page instead.
    if request.method != 'GET':
        referrer = request.referrer
        if referrer:
            parsed = urlsplit(referrer)
            if not parsed.netloc or parsed.netloc == request.host:
                args = dict(parse_qsl(parsed.query))
                args['lang'] = code
                return f'{parsed.path}?{urlencode(args)}'
        key = (request.view_args or {}).get('key')
        if key:
            try:
                return url_for('pages.page', key=key, lang=code)
            except Exception:
                pass
        return '/?lang=' + code
    args = request.args.to_dict(flat=True)
    args['lang'] = code
    endpoint = request.endpoint or 'pages.page'
    values = dict(request.view_args or {})
    try:
        return url_for(endpoint, **values, **args)
    except Exception:
        return f'{request.path}?{urlencode(args)}'


# ---------------------------------------------------------------------------
# Translation lookup
# ---------------------------------------------------------------------------

def _apply_params(text: str, params: dict) -> str:
    if not params:
        return text

    def replace(match):
        name = match.group(1)
        if name in params and params[name] is not None:
            return str(params[name])
        return match.group(0)

    return _PLACEHOLDER_RE.sub(replace, text)


def _lookup_in_catalog(code: str, key: str, directory=None) -> object:
    raw = _read_catalog(code, directory)
    if not raw:
        return None
    messages = raw.get('messages')
    if isinstance(messages, dict) and key in messages:
        return messages[key]
    # An explicit key can be dotted/nested inside messages for readability.
    if isinstance(messages, dict) and '.' in key:
        current = messages
        for part in key.split('.'):
            if not isinstance(current, dict) or part not in current:
                current = None
                break
            current = current[part]
        if isinstance(current, str) or (isinstance(current, dict)
                                        and set(current) <= {
                                            'zero', 'one', 'two', 'few',
                                            'many', 'other'}):
            return current
    return None


def _plural_form(message, count) -> str | None:
    if isinstance(message, str):
        return message
    if isinstance(message, dict):
        form = 'one' if count == 1 else 'other'
        if form in message and isinstance(message[form], str):
            return message[form]
        for fallback in ('other', 'one'):
            if isinstance(message.get(fallback), str):
                return message[fallback]
        for value in message.values():
            if isinstance(value, str):
                return value
    return None


def t(message, locale=None, **params):
    """Translate a source string or explicit key, falling back cleanly."""
    if message is None:
        return ''
    if isinstance(message, dict):
        return localize_value(message, locale)
    if not isinstance(message, str):
        return message
    if not message:
        return message
    loc = normalize_locale(locale) or current_locale()
    for code in locale_chain(loc):
        found = _lookup_in_catalog(code, message)
        if found is None:
            continue
        if isinstance(found, str):
            return _apply_params(found, params)
        if isinstance(found, dict):
            text = _plural_form(found, params.get('count', 1))
            if text is not None:
                return _apply_params(text, params)
    source = message
    return _apply_params(source, params)


translate = t


def ngettext(singular, plural, count, locale=None, **params):
    """Pluralization helper without duplicate-keyword bugs.

    Looks up the singular key for ``count == 1`` and the plural key otherwise.
    Catalog values may be plain strings or plural mappings
    (``{one: ..., other: ...}``).  A missing translation falls back to the
    appropriate source string.
    """
    try:
        number = int(count)
    except (TypeError, ValueError):
        number = count
    loc = normalize_locale(locale) or current_locale()
    call_params = dict(params)
    call_params.setdefault('count', number)
    keys = [singular] if number == 1 else [plural, singular]
    for code in locale_chain(loc):
        raw = _read_catalog(code)
        # Catalogue may be supplied for a non-default catalog directory via
        # callers that temporarily point QF_LOCALES_DIR; keep chain reads
        # consistent with ``t``.
        if not raw:
            continue
        messages = raw.get('messages')
        if not isinstance(messages, dict):
            continue
        for key in keys:
            if key not in messages:
                continue
            text = _plural_form(messages.get(key), number)
            if text is not None:
                return _apply_params(text, call_params)
    source = singular if number == 1 else plural
    return _apply_params(source, call_params)


pluralize = ngettext


# ---------------------------------------------------------------------------
# Definition localization
# ---------------------------------------------------------------------------

def _is_localized_map(value) -> bool:
    if not isinstance(value, dict) or not value:
        return False
    return all(isinstance(key, str) and normalize_locale(key)
               for key in value)


def localize_value(value, locale=None):
    """Resolve localized maps (``{en: ..., ar: ...}``) or a source string."""
    loc = normalize_locale(locale) or current_locale()
    if isinstance(value, dict) and _is_localized_map(value):
        normalized = {normalize_locale(key): item for key, item in value.items()}
        for code in locale_chain(loc):
            if code in normalized:
                return localize_value(normalized[code], loc)
        return localize_value(next(iter(normalized.values())), loc)
    if isinstance(value, str):
        return t(value, loc)
    return value


def _walk_definition(node, locale):
    if isinstance(node, list):
        return [_walk_definition(item, locale) for item in node]
    if not isinstance(node, dict):
        return node
    result = {}
    for key, value in node.items():
        result[key] = _walk_definition(value, locale)
    for field in DISPLAY_FIELDS:
        key_name = f'{field}_key'
        explicit_key = node.get(key_name)
        if isinstance(explicit_key, str) and explicit_key.strip():
            result[field] = t(explicit_key, locale)
        elif field in result:
            result[field] = localize_value(result[field], locale)
    return result


def localize_definition(definition, locale=None):
    """Return a render-time copy of a QF document with display labels localized.

    Non-display keys (query specs, expressions, permissions, identifiers) are
    preserved untouched.  ``label_key``/``title_key``/... take precedence over
    inline labels, and inline localized maps are resolved through the fallback
    chain.
    """
    if definition is None:
        return definition
    loc = normalize_locale(locale) or current_locale()
    return _walk_definition(definition, loc)


# ---------------------------------------------------------------------------
# Direction and formatting
# ---------------------------------------------------------------------------

def locale_direction(locale=None) -> str:
    return catalog_metadata(normalize_locale(locale) or current_locale())['direction']


def is_rtl(locale=None) -> bool:
    return locale_direction(locale) == RTL


def _digits_for(meta: dict) -> str:
    digits = meta.get('digits') or 'latin'
    return 'arabic' if digits in ('arabic', 'arab') else 'latin'


def _translate_digits(text: str, meta: dict) -> str:
    if _digits_for(meta) == 'arabic':
        return text.translate(ARABIC_DIGITS)
    return text


def format_number(value, locale=None, decimals=None) -> str:
    """Locale-aware number formatting (Arabic-Indic digits and separators)."""
    if value is None or value == '':
        return '' if value is None else str(value)
    loc = normalize_locale(locale) or current_locale()
    meta = catalog_metadata(loc)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    trim = decimals is None
    places = 2 if decimals is None else int(decimals)
    rendered = f'{number:,.{places}f}'
    if trim:
        rendered = rendered.rstrip('0').rstrip('.')
    if ',' in rendered or '.' in rendered:
        if _digits_for(meta) == 'arabic':
            rendered = rendered.replace(',', '٬').replace('.', '٫')
    return _translate_digits(rendered, meta)


def format_money(value, locale=None, symbol=None, decimals=2,
                 currency=None) -> str:
    """Locale-aware money formatting with optional currency symbol."""
    loc = normalize_locale(locale) or current_locale()
    meta = catalog_metadata(loc)
    try:
        number = float(value if value not in (None, '') else 0)
    except (TypeError, ValueError):
        return str(value)
    text = format_number(number, loc, decimals=decimals)
    if symbol is None:
        symbol = currency
    chosen_symbol = symbol if symbol is not None else meta.get('currency_symbol')
    if not chosen_symbol:
        return text
    if meta.get('currency_position') == 'after':
        return f'{text} {chosen_symbol}'
    return f'{chosen_symbol} {text}'


def _coerce_datetime(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return datetime.fromisoformat(text.replace('Z', '+00:00'))
        except ValueError:
            try:
                return datetime.strptime(text[:10], '%Y-%m-%d')
            except ValueError:
                return None
    return None


def _month_name(meta: dict, month: int, short: bool = False) -> str:
    months = meta.get('months')
    if isinstance(months, list) and len(months) >= 12:
        return str(months[month - 1])
    if isinstance(months, dict):
        value = months.get(str(month)) or months.get(month)
        if value:
            return str(value)
    return calendar.month_abbr[month] if short else calendar.month_name[month]


def _format_tokens(moment: datetime, template: str, meta: dict) -> str:
    def replace(match):
        token = match.group(0)
        if token == 'YYYY':
            return f'{moment.year:04d}'
        if token == 'YY':
            return f'{moment.year % 100:02d}'
        if token == 'MMMM':
            return _month_name(meta, moment.month)
        if token == 'MMM':
            return _month_name(meta, moment.month, short=True)
        if token == 'MM':
            return f'{moment.month:02d}'
        if token == 'M':
            return str(moment.month)
        if token == 'DD':
            return f'{moment.day:02d}'
        if token == 'D':
            return str(moment.day)
        if token == 'HH':
            return f'{moment.hour:02d}'
        if token == 'H':
            return str(moment.hour)
        if token == 'mm':
            return f'{moment.minute:02d}'
        if token == 'ss':
            return f'{moment.second:02d}'
        return token

    return _TOKEN_RE.sub(replace, template)


def format_date(value, locale=None, fmt=None) -> str:
    """Locale-aware date formatting (default ISO ``YYYY-MM-DD``)."""
    loc = normalize_locale(locale) or current_locale()
    meta = catalog_metadata(loc)
    if value in (None, ''):
        return '' if value is None else str(value)
    moment = _coerce_datetime(value)
    if moment is None:
        if isinstance(value, str):
            return _translate_digits(value[:10], meta)
        return str(value)
    template = fmt or meta.get('date_format') or 'YYYY-MM-DD'
    return _translate_digits(_format_tokens(moment, template, meta), meta)


def format_datetime(value, locale=None, fmt=None) -> str:
    """Locale-aware date+time formatting (default ``YYYY-MM-DD HH:mm``)."""
    loc = normalize_locale(locale) or current_locale()
    meta = catalog_metadata(loc)
    if value in (None, ''):
        return '' if value is None else str(value)
    moment = _coerce_datetime(value)
    if moment is None:
        if isinstance(value, str):
            return _translate_digits(value[:16].replace('T', ' '), meta)
        return str(value)
    template = fmt or meta.get('datetime_format') or 'YYYY-MM-DD HH:mm'
    return _translate_digits(_format_tokens(moment, template, meta), meta)


# ---------------------------------------------------------------------------
# Email and notification templates
# ---------------------------------------------------------------------------

def _render_template_section(section: str, key: str, locale=None) -> dict:
    loc = normalize_locale(locale) or current_locale()
    chain = locale_chain(loc)
    for code in chain:
        raw = _read_catalog(code) or {}
        entries = raw.get(section)
        if not isinstance(entries, dict) or key not in entries:
            continue
        entry = entries.get(key)
        if isinstance(entry, str):
            result = {'body': entry, 'text': entry, 'locale': loc,
                      'source_locale': code, 'missing': False}
        elif isinstance(entry, dict):
            result = {name: value for name, value in entry.items()
                      if isinstance(value, str)}
            result.update({'locale': loc, 'source_locale': code,
                           'missing': False})
        else:
            continue
        result['locale'] = loc
        result['direction'] = locale_direction(loc)
        return result
    return {'locale': loc, 'source_locale': None, 'missing': True,
            'direction': locale_direction(loc)}


def render_email(template_key: str, locale=None, context=None, **params) -> dict:
    """Render a localized email subject/body template with fallback."""
    values = dict(context or {})
    values.update(params)
    result = _render_template_section('emails', template_key, locale)
    subject = result.get('subject')
    body = result.get('body')
    if subject is None:
        subject = template_key
    if body is None:
        body = ''
    result.update({
        'template': template_key,
        'subject': _apply_params(str(subject), values),
        'body': _apply_params(str(body), values),
    })
    return result


def render_notification(template_key: str, locale=None, context=None,
                        **params) -> dict:
    """Render a localized notification title/message with fallback."""
    values = dict(context or {})
    values.update(params)
    result = _render_template_section('notifications', template_key, locale)
    title = result.get('title') or result.get('subject')
    message = result.get('message') or result.get('body') or result.get('text')
    if title is None:
        title = template_key
    if message is None:
        message = ''
    result.update({
        'template': template_key,
        'title': _apply_params(str(title), values),
        'message': _apply_params(str(message), values),
    })
    return result


def _default_transport(payload: dict, actor=None) -> str:
    """Deliver through SMTP when configured, else record in the audit outbox."""
    if payload.get('channel') == 'email' and payload.get('recipient'):
        try:
            from flask import current_app
            server = current_app.config.get('MAIL_SERVER')
        except Exception:
            server = None
        if server:
            import smtplib
            from email.message import EmailMessage
            from flask import current_app
            message = EmailMessage()
            message['Subject'] = payload.get('subject') or payload.get('title') or ''
            message['From'] = (current_app.config.get('MAIL_DEFAULT_SENDER')
                               or current_app.config.get('MAIL_USERNAME')
                               or 'no-reply@localhost')
            message['To'] = payload['recipient']
            message.set_content(payload.get('body') or payload.get('message') or '')
            port = int(current_app.config.get('MAIL_PORT') or 587)
            with smtplib.SMTP(server, port, timeout=10) as smtp:
                if current_app.config.get('MAIL_USE_TLS', True):
                    smtp.starttls()
                username = current_app.config.get('MAIL_USERNAME')
                password = current_app.config.get('MAIL_PASSWORD')
                if username and password:
                    smtp.login(username, password)
                smtp.send_message(message)
            return 'smtp'
    # Without an SMTP server the notification is still persisted through the
    # generic audit trail as a durable outbox record.
    from hms.utils import log_audit_event
    log_audit_event(
        'notifications', 0, 'SEND',
        new_values={
            'channel': payload.get('channel'),
            'template': payload.get('template'),
            'recipient': payload.get('recipient'),
            'locale': payload.get('locale'),
            'subject': payload.get('subject'),
            'title': payload.get('title'),
            'body': payload.get('body'),
            'message': payload.get('message'),
        },
        user_id=getattr(actor, 'id', None))
    return 'audit'


def send_notification(template_key: str, recipient=None, locale=None,
                      channel='email', context=None, actor=None,
                      transport=None, **params) -> dict:
    """Render and deliver a localized notification/email.

    ``transport`` may be a callable ``transport(payload) -> result`` for
    integrations and tests.  By default SMTP is used when ``MAIL_SERVER`` is
    configured, otherwise the payload is persisted to the generic audit
    outbox so delivery is never silently lost.
    """
    values = dict(context or {})
    values.update(params)
    payload: dict = {
        'template': template_key,
        'recipient': recipient,
        'channel': channel,
        'locale': normalize_locale(locale) or current_locale(),
        'direction': locale_direction(normalize_locale(locale) or current_locale()),
    }
    if channel in ('email', 'both'):
        payload.update(render_email(template_key, locale=locale,
                                    context=values))
        payload['channel'] = 'email'
    if channel in ('notification', 'in_app', 'both'):
        rendered = render_notification(template_key, locale=locale,
                                       context=values)
        if channel == 'both':
            payload.update({
                'title': rendered['title'],
                'message': rendered['message'],
                'notification_locale': rendered['locale'],
            })
        else:
            payload.update(rendered)
            payload['channel'] = 'notification' if channel == 'in_app' else channel
    if callable(transport):
        delivered = transport(payload)
        payload['delivered_via'] = 'transport'
        if delivered is not None:
            payload['transport_result'] = delivered
    else:
        payload['delivered_via'] = _default_transport(payload, actor=actor)
    payload['sent'] = True
    return payload


def load_catalog(locale, directory=None) -> dict | None:
    """Return the raw catalog mapping for ``locale`` (no fallback merge)."""
    return load_catalog_raw(locale, directory)


def export_catalog(locale, directory=None) -> str:
    """Return one validated catalog file as UTF-8 YAML text."""
    code = validate_locale(locale)
    path = catalog_path(code, directory)
    if not path.is_file():
        raise I18nError(f'Locale catalog {code!r} not found.')
    text = path.read_text(encoding='utf-8')
    data = _yaml_load(text)
    validate_catalog(data, locale=code, directory=directory)
    return text


def import_catalog(locale, payload, directory=None, overwrite=True) -> dict:
    """Validate and write ``qf/locales/<locale>.yaml`` safely.

    ``locale``, ``fallback`` and YAML structure are validated and the resolved
    path must stay inside the locales directory; path traversal or ``None``
    locale values are rejected with :class:`I18nError`.
    """
    code = validate_locale(locale)
    root = locales_dir(directory)
    path = catalog_path(code, root)
    if path.exists() and not overwrite:
        raise I18nError(f'Locale catalog {code!r} already exists.')
    if isinstance(payload, dict):
        data = dict(payload)
    else:
        if isinstance(payload, bytes):
            try:
                payload = payload.decode('utf-8')
            except UnicodeDecodeError as exc:
                raise I18nError('catalog file must be UTF-8 YAML') from exc
        data = _yaml_load(str(payload or ''))
    if not isinstance(data, dict):
        raise I18nError('catalog must be a YAML mapping')
    data.setdefault('locale', code)
    validate_catalog(data, locale=code, directory=root)
    root.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(
        data, sort_keys=False, allow_unicode=True,
        default_flow_style=False), encoding='utf-8')
    clear_cache()
    return data


def get_locale() -> str:
    """Compatibility alias for the active request/application locale."""
    return current_locale()


localize = localize_value


# ---------------------------------------------------------------------------
# Missing-key report
# ---------------------------------------------------------------------------

def missing_key_report(locale, source_locale=None,
                       directory=None, root=None) -> dict:
    """Report source keys/templates absent from one locale catalog.

    Uses the raw catalogs only; the target locale is never silently merged
    with the fallback catalog, so an unknown code reports every source key as
    missing instead of zero.
    """
    if directory is None and root is not None:
        directory = root
    try:
        target_code = validate_locale(locale)
        invalid = None
    except I18nError as exc:
        target_code = str(locale)
        invalid = str(exc)
    source_code = normalize_locale(source_locale) or app_default_locale()
    if source_code == target_code and source_locale is None:
        source_code = DEFAULT_LOCALE
    source_raw = _read_catalog(source_code, directory) or {}
    target_raw = _read_catalog(target_code, directory) if invalid is None else None
    source_messages = (source_raw.get('messages')
                       if isinstance(source_raw.get('messages'), dict) else {})
    target_messages = (target_raw.get('messages')
                       if isinstance(target_raw, dict)
                       and isinstance(target_raw.get('messages'), dict) else {})
    missing = sorted(key for key in source_messages if key not in target_messages)
    extra = sorted(key for key in target_messages if key not in source_messages)
    missing_emails: list[str] = []
    missing_notifications: list[str] = []
    for section, bucket in (('emails', missing_emails),
                            ('notifications', missing_notifications)):
        source_entries = (source_raw.get(section)
                          if isinstance(source_raw.get(section), dict) else {})
        target_entries = (target_raw.get(section)
                          if isinstance(target_raw, dict)
                          and isinstance(target_raw.get(section), dict) else {})
        for key, template in source_entries.items():
            current = target_entries.get(key)
            if current is None:
                bucket.append(key)
                continue
            if isinstance(template, dict):
                if not isinstance(current, dict):
                    bucket.append(key)
                    continue
                for field_name in template:
                    if field_name not in current:
                        bucket.append(f'{key}.{field_name}')
            elif not isinstance(current, (str, dict)):
                bucket.append(key)
    report = {
        'locale': target_code,
        'source_locale': source_code,
        'available': bool(target_raw),
        'valid': invalid is None,
        'error': invalid,
        'source_key_count': len(source_messages),
        'missing': missing,
        'missing_count': len(missing)
        + len(missing_emails) + len(missing_notifications),
        'missing_messages': missing,
        'missing_keys': missing,
        'extra': extra,
        'missing_emails': sorted(missing_emails),
        'missing_notifications': sorted(missing_notifications),
        'complete': not (missing or missing_emails or missing_notifications),
    }
    return report


# ---------------------------------------------------------------------------
# Request/application integration
# ---------------------------------------------------------------------------

def init_app(app) -> None:
    """Register locale negotiation hooks and Jinja globals/filters."""
    from flask import g, request, session

    @app.before_request
    def _qf_prepare_locale():
        g._qf_locale = None
        lang = request.args.get('lang')
        if lang:
            code = normalize_locale(lang)
            if code and code in enabled_locales():
                session['locale'] = code

    @app.context_processor
    def _qf_i18n_context():
        locale = current_locale()
        meta = catalog_metadata(locale)
        return {
            'locale': locale,
            'locale_meta': meta,
            'locale_dir': meta['direction'],
            'html_lang': locale,
            'html_dir': meta['direction'],
            'locales': available_locales(),
            't': t,
            'translate': t,
            'ngettext': ngettext,
            'pluralize': ngettext,
            'localize': localize_value,
            'locale_url': locale_url,
            'format_number': format_number,
            'format_money': format_money,
            'format_date': format_date,
            'format_datetime': format_datetime,
        }


def register_jinja(app) -> None:
    """Add standalone Jinja globals/filters (callable without init_app)."""

    @app.template_filter('money')
    def money_filter(value):
        return format_money(value)

    @app.template_filter('number')
    def number_filter(value, decimals=None):
        return format_number(value, decimals=decimals)

    @app.template_filter('local_date')
    def local_date_filter(value, fmt=None):
        return format_date(value, fmt=fmt)

    @app.template_filter('local_datetime')
    def local_datetime_filter(value, fmt=None):
        return format_datetime(value, fmt=fmt)
