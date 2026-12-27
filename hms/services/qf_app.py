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
from flask import g, has_request_context, url_for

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


def _tenant_override() -> dict:
    """Return the active tenant's config overrides (safe empty fallback)."""
    tenant = None
    if has_request_context():
        tenant = getattr(g, 'tenant', None)
    if tenant is None:
        try:
            from hms.services.qf_tenancy import active_tenant_id
            tid = active_tenant_id()
            if tid is not None:
                from hms.extensions import db
                from hms.models import Tenant
                from hms.services.qf_tenancy import without_tenant_scope
                with without_tenant_scope():
                    tenant = db.session.get(Tenant, int(tid))
        except Exception:
            tenant = None
    config = getattr(tenant, 'config', None)
    if isinstance(tenant, dict):
        config = tenant.get('config')
    return config if isinstance(config, dict) else {}


def load_app_config() -> dict:
    path = Path(os.environ.get('QF_APP_CONFIG') or qf_dir() / 'app.yaml')
    data = _read(path)
    app = data.get('app') or data
    config = dict(DEFAULT_APP)
    if isinstance(app, dict):
        config.update({key: value for key, value in app.items()
                       if value is not None})
    override = _tenant_override().get('app')
    if isinstance(override, dict):
        config.update({key: value for key, value in override.items()
                       if value is not None})
    return config


def load_navigation() -> dict:
    path = Path(os.environ.get('QF_NAVIGATION') or qf_dir() / 'navigation.yaml')
    data = _read(path)
    nav = data.get('navigation') or data
    if not isinstance(nav, dict):
        return {'groups': []}
    groups = nav.get('groups') or []
    groups = groups if isinstance(groups, list) else []
    override = _tenant_override().get('navigation')
    if isinstance(override, dict):
        override_groups = override.get('groups')
        if isinstance(override_groups, list) and override_groups:
            groups = override_groups
        hidden = {str(item) for item in (override.get('hidden_items') or [])}
        if hidden:
            filtered = []
            for group in groups:
                if not isinstance(group, dict):
                    continue
                items = [item for item in (group.get('items') or [])
                         if not (isinstance(item, dict)
                                 and str(item.get('page') or item.get('url') or '')
                                 in hidden)]
                filtered.append({**group, 'items': items})
            groups = filtered
    return {'groups': groups}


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
