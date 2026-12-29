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
    active = _active_release()
    if active and active.get('qf_dir'):
        return Path(active['qf_dir']).resolve()
    if os.environ.get('QF_APP_DIR'):
        return Path(os.environ['QF_APP_DIR']).resolve()
    if os.environ.get('QF_DB_DIR'):
        return Path(os.environ['QF_DB_DIR']).resolve().parent
    return ROOT / 'qf'


def _active_release() -> dict | None:
    env = (os.environ.get('QF_RELEASE_ENV') or '').strip()
    if not env:
        return None
    try:
        from hms.services.qf_releases import resolve_runtime_paths
        return resolve_runtime_paths(env=env)
    except Exception:
        return None


def _read(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def load_app_config() -> dict:
    explicit = os.environ.get('QF_APP_CONFIG')
    if explicit:
        path = Path(explicit)
    else:
        active = _active_release()
        if active and active.get('snapshot_root'):
            snap = Path(active['snapshot_root'])
            # snapshot stores app.yaml at root (builder layout) and/or qf/app.yaml
            root_app = snap / 'app.yaml'
            qf_app = snap / 'qf' / 'app.yaml'
            path = root_app if root_app.is_file() else (qf_app if qf_app.is_file() else root_app)
        else:
            # prefer project-root app.yaml for builder layout, else qf/app.yaml
            qd = qf_dir()
            root_candidate = qd.parent / 'app.yaml' if qd.name == 'qf' else None
            if root_candidate and root_candidate.is_file():
                path = root_candidate
            else:
                path = qd / 'app.yaml'
    data = _read(path)
    app = data.get('app') or data
    config = dict(DEFAULT_APP)
    if isinstance(app, dict):
        config.update({key: value for key, value in app.items()
                       if value is not None})
    return config


def load_navigation() -> dict:
    explicit = os.environ.get('QF_NAVIGATION')
    if explicit:
        path = Path(explicit)
    else:
        active = _active_release()
        if active and active.get('snapshot_root'):
            snap = Path(active['snapshot_root'])
            root_nav = snap / 'navigation.yaml'
            qf_nav = snap / 'qf' / 'navigation.yaml'
            path = root_nav if root_nav.is_file() else (qf_nav if qf_nav.is_file() else root_nav)
        else:
            qd = qf_dir()
            root_candidate = qd.parent / 'navigation.yaml' if qd.name == 'qf' else None
            if root_candidate and root_candidate.is_file():
                path = root_candidate
            else:
                path = qd / 'navigation.yaml'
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
