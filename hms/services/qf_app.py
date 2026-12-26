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


def _merge_navigation(groups: list, extra: list) -> None:
    by_label: dict[str, dict] = {g.get('label'): g for g in groups
                                 if isinstance(g, dict)}
    for group in extra or []:
        if not isinstance(group, dict):
            continue
        label = group.get('label')
        existing = by_label.get(label)
        if existing is None:
            merged = {'label': label, 'icon': group.get('icon', ''),
                      'items': list(group.get('items') or [])}
            groups.append(merged)
            by_label[label] = merged
            continue
        existing_items = existing.setdefault('items', [])
        for item in group.get('items') or []:
            if isinstance(item, dict):
                existing_items.append(item)


def load_navigation() -> dict:
    """Load navigation.

    Precedence:
    1. Explicit ``QF_NAVIGATION`` file.
    2. Standalone project app dir (``QF_APP_DIR`` / ``QF_DB_DIR`` set): use the
       project's own ``qf/navigation.yaml`` when present.
    3. Pack-owned navigation fragments (``packs/<name>/navigation.yaml`` or
       the pack manifest ``navigation`` key) merged in ``QF_PACKS`` order.
       Groups with the same label are merged by appending items.
    4. Legacy ``qf/navigation.yaml`` fallback.
    """
    explicit = os.environ.get('QF_NAVIGATION')
    if explicit:
        data = _read(Path(explicit))
        nav = data.get('navigation') or data
        groups = nav.get('groups') if isinstance(nav, dict) else []
        return {'groups': groups if isinstance(groups, list) else []}

    # Standalone projects own their navigation alongside their app config.
    if (os.environ.get('QF_APP_DIR') or os.environ.get('QF_DB_DIR')
            or os.environ.get('QF_PAGES_DIR')):
        project_nav = qf_dir() / 'navigation.yaml'
        if project_nav.is_file():
            data = _read(project_nav)
            nav = data.get('navigation') or data
            groups = nav.get('groups') if isinstance(nav, dict) else []
            return {'groups': groups if isinstance(groups, list) else []}

    try:
        from hms.services.qf_connectors import pack_navigation_files
        files = pack_navigation_files()
    except Exception:
        files = []
    if files:
        groups: list[dict] = []
        for path in files:
            data = _read(path)
            nav = data.get('navigation') or data
            extra = nav.get('groups') if isinstance(nav, dict) else []
            if isinstance(extra, list):
                _merge_navigation(groups, extra)
        return {'groups': groups}

    data = _read(qf_dir() / 'navigation.yaml')
    nav = data.get('navigation') or data
    groups = nav.get('groups') if isinstance(nav, dict) else []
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
