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
    return config


def _merge_nav_groups(groups: list[dict], fragment: dict) -> None:
    for group in (fragment.get('groups') or []):
        if not isinstance(group, dict):
            continue
        label = group.get('label', '')
        existing = next((g for g in groups if g.get('label') == label), None)
        items = [item for item in (group.get('items') or [])
                 if isinstance(item, dict)]
        if existing is None:
            merged = dict(group)
            merged['items'] = list(items)
            groups.append(merged)
        else:
            existing.setdefault('items', [])
            existing['items'].extend(items)


def _pack_navigation_dirs() -> list[Path]:
    packs_root = ROOT / 'packs'
    if not packs_root.is_dir():
        return []
    try:
        from hms.services.qf_connectors import configured_packs
        names = configured_packs()
    except Exception:
        names = ['core_platform', 'healthcare']
    dirs = []
    for name in names:
        for candidate in (packs_root / name / 'navigation.yaml',
                          packs_root / name / 'qf' / 'navigation.yaml'):
            if candidate.is_file():
                dirs.append(candidate)
                break
    return dirs


def load_navigation() -> dict:
    """Load navigation.

    Precedence:
    1. Explicit ``QF_NAVIGATION`` file.
    2. Project-local ``qf/navigation.yaml`` (standalone/imported projects).
    3. Pack-owned navigation fragments (``packs/<name>/navigation.yaml``) for
       enabled packs, merged in pack order. Groups with the same label are
       merged by appending items.
    """
    explicit = os.environ.get('QF_NAVIGATION')
    if explicit:
        path = Path(explicit)
        data = _read(path)
        nav = data.get('navigation') or data
        if not isinstance(nav, dict):
            return {'groups': []}
        groups = nav.get('groups') or []
        return {'groups': groups if isinstance(groups, list) else []}

    local = qf_dir() / 'navigation.yaml'
    if local.is_file():
        data = _read(local)
        nav = data.get('navigation') or data
        if isinstance(nav, dict):
            groups = nav.get('groups') or []
            if isinstance(groups, list) and groups:
                return {'groups': groups}

    fragments = _pack_navigation_dirs()
    if fragments:
        groups: list[dict] = []
        for fragment_path in fragments:
            data = _read(fragment_path)
            nav = data.get('navigation') or data
            if isinstance(nav, dict):
                _merge_nav_groups(groups, nav)
        if groups:
            return {'groups': groups}

    return {'groups': []}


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
