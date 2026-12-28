"""QF application identity and navigation.

The project supplies ``qf/app.yaml`` and ``qf/navigation.yaml``. The main app
uses ``qf/``; an isolated project uses ``<project>/qf`` via ``QF_APP_DIR`` or
the parent of ``QF_DB_DIR``. Login branding, the top bar and the sidebar are
rendered from this data, never from hardcoded hospital links.
"""
from __future__ import annotations

import os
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


def _read(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def load_app_config() -> dict:
    path = Path(os.environ.get('QF_APP_CONFIG') or qf_dir() / 'app.yaml')
    data = _read(path)
    app = data.get('app') or data
    config = dict(DEFAULT_APP)
    if isinstance(app, dict):
        config.update({key: value for key, value in app.items()
                       if value is not None})
    # Per-tenant override (safe fallback to base config).
    try:
        from hms.services.qf_tenancy import current_tenant
        tenant = current_tenant()
        if tenant is not None:
            tcfg = getattr(tenant, 'config', None) or {}
            app_overrides = (tcfg.get('app') if isinstance(tcfg, dict) else None) or {}
            if isinstance(app_overrides, dict):
                for key in ('name', 'short_name', 'tagline', 'icon', 'login_title',
                            'login_subtitle', 'show_patient_context', 'show_default_credentials',
                            'theme', 'theme_css', 'skin', 'sidebar_patient_context'):
                    if key in app_overrides and app_overrides[key] is not None:
                        config[key] = app_overrides[key]
    except Exception:
        pass
    return config


def load_navigation() -> dict:
    path = Path(os.environ.get('QF_NAVIGATION') or qf_dir() / 'navigation.yaml')
    data = _read(path)
    nav = data.get('navigation') or data
    if not isinstance(nav, dict):
        nav = {'groups': []}
    groups = nav.get('groups') or []
    result = {'groups': groups if isinstance(groups, list) else []}
    # Per-tenant navigation override (safe fallback to base config).
    try:
        from hms.services.qf_tenancy import current_tenant
        tenant = current_tenant()
        if tenant is not None:
            tcfg = getattr(tenant, 'config', None) or {}
            tnav = tcfg.get('navigation') if isinstance(tcfg, dict) else None
            if isinstance(tnav, dict) and isinstance(tnav.get('groups'), list):
                result = {'groups': tnav['groups']}
            elif isinstance(tnav, list):
                result = {'groups': tnav}
    except Exception:
        pass
    return result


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
            items.append(resolved)
        if items:
            groups.append({'label': group.get('label', ''),
                           'icon': group.get('icon', ''),
                           'items': items})
    return {'groups': groups}
