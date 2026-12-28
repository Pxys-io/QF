"""QF application identity and navigation.

The project supplies ``qf/app.yaml`` and ``qf/navigation.yaml``. The main app
uses ``qf/``; an isolated project uses ``<project>/qf`` via ``QF_APP_DIR`` or
the parent of ``QF_DB_DIR``. Login branding, the top bar and the sidebar are
rendered from this data, never from hardcoded hospital links.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml
from flask import url_for

ROOT = Path(__file__).resolve().parents[2]

DEFAULT_APP = {
    'name': 'HealthOS',
    'short_name': 'HealthOS',
    'tagline': 'Hospital information system',
    'icon': 'fas fa-heartbeat',
    'login_title': 'HealthOS',
    'login_subtitle': 'Please sign in to your account',
    'show_patient_context': True,
    'show_default_credentials': True,
    'theme': 'dark',
    'theme_css': '',
    'skin': '',
    'sidebar_patient_context': True,
}


def qf_dir() -> Path:
    if os.environ.get('QF_APP_DIR'):
        return Path(os.environ['QF_APP_DIR']).resolve()
    if os.environ.get('QF_DB_DIR'):
        return Path(os.environ['QF_DB_DIR']).resolve().parent
    return ROOT / 'qf'


@lru_cache(maxsize=32)
def _read_cached(path_str: str, mtime_ns: int, size: int) -> dict:
    try:
        data = yaml.safe_load(Path(path_str).read_text(encoding='utf-8')) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def _read(path: Path) -> dict:
    try:
        if not path.is_file():
            return {}
        info = path.stat()
    except OSError:
        return {}
    return _read_cached(str(path), info.st_mtime_ns, info.st_size)


def load_app_config() -> dict:
    path = Path(os.environ.get('QF_APP_CONFIG') or qf_dir() / 'app.yaml')
    data = _read(path)
    app = data.get('app') or data
    config = dict(DEFAULT_APP)
    if isinstance(app, dict):
        config.update({key: value for key, value in app.items()
                       if value is not None})
    return config


def load_navigation() -> dict:
    path = Path(os.environ.get('QF_NAVIGATION') or qf_dir() / 'navigation.yaml')
    data = _read(path)
    nav = data.get('navigation') or data
    if not isinstance(nav, dict):
        return {'groups': []}
    groups = nav.get('groups') or []
    return {'groups': groups if isinstance(groups, list) else []}


def _item_href(item: dict) -> str:
    if item.get('url'):
        return str(item['url'])
    page = item.get('page')
    if not page:
        return '#'
    params = item.get('params') or {}
    if item.get('tab'):
        return url_for('pages.tab', key=page, tab_key=item['tab'], **params)
    return url_for('pages.page', key=page, **params)


def _allowed(item: dict, actor) -> bool:
    from hms.utils import has_permission
    if actor is None or not getattr(actor, 'is_authenticated', False):
        return False
    if not getattr(actor, 'role', None):
        return False
    if item.get('all_permissions'):
        return all(has_permission(actor, name)
                   for name in item['all_permissions'])
    permission = item.get('permission')
    return has_permission(actor, permission) if permission else True


def navigation_for(actor) -> dict:
    from hms.services.qf_locale import t as _t
    groups = []
    for group in load_navigation().get('groups') or []:
        if not isinstance(group, dict):
            continue
        items = []
        for item in group.get('items') or []:
            if not isinstance(item, dict) or not _allowed(item, actor):
                continue
            resolved = dict(item)
            resolved['href'] = _item_href(item)
            resolved['label'] = _t(item.get('label', ''))
            items.append(resolved)
        if items:
            groups.append({'label': _t(group.get('label', '')),
                           'icon': group.get('icon', ''),
                           'items': items})
    return {'groups': groups}


def default_locale() -> str:
    from hms.services.qf_locale import default_locale as _fn
    return _fn()


def enabled_locales() -> list[str]:
    from hms.services.qf_locale import enabled_locales as _fn
    return _fn()


def supported_locales() -> list[str]:
    return enabled_locales()


def rtl_locales() -> set[str]:
    from hms.services.qf_locale import rtl_locales as _fn
    return _fn()


def is_rtl_locale(locale=None) -> bool:
    from hms.services.qf_locale import is_rtl
    return is_rtl(locale)


def locale_fallback_chain(locale=None):
    from hms.services.qf_locale import fallback_chain
    return fallback_chain(locale)


def t(*args, **kwargs):
    from hms.services.qf_locale import t as _t
    return _t(*args, **kwargs)


translate = t


def render_email(template, locale=None, **context):
    from hms.services.qf_locale import render_email as _fn
    return _fn(template, locale=locale, **context)


def render_notification(template, locale=None, **context):
    from hms.services.qf_locale import render_notification as _fn
    return _fn(template, locale=locale, **context)


def localize_definition(value, locale=None):
    from hms.services.qf_locale import localize_definition as _fn
    return _fn(value, locale=locale)


def supported_locale(locale):
    from hms.services.qf_locale import supported_locale as _fn
    return _fn(locale)
