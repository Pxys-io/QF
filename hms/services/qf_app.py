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


def _configured_packs() -> list[str]:
    raw = os.environ.get('QF_PACKS')
    if raw is None:
        raw = 'core_platform,healthcare'
    return [name.strip() for name in raw.split(',') if name.strip()]


def _pack_navigation_files() -> list[Path]:
    files = []
    for name in _configured_packs():
        candidate = ROOT / 'packs' / name / 'navigation.yaml'
        if candidate.is_file():
            files.append(candidate)
    return files


def _merge_navigation(groups: list, extra: list) -> list:
    by_label = {}
    for group in groups:
        if not isinstance(group, dict):
            continue
        label = group.get('label', '')
        by_label.setdefault(label, {'label': label, 'icon': group.get('icon', ''), 'items': []})
        by_label[label]['icon'] = by_label[label]['icon'] or group.get('icon', '')
        by_label[label]['items'].extend(group.get('items') or [])
    for group in extra:
        if not isinstance(group, dict):
            continue
        label = group.get('label', '')
        if label not in by_label:
            by_label[label] = {'label': label, 'icon': group.get('icon', ''), 'items': []}
            groups.append(by_label[label])
        by_label[label]['icon'] = by_label[label]['icon'] or group.get('icon', '')
        existing = {((i or {}).get('page'), (i or {}).get('url'), (i or {}).get('label'))
                    for i in by_label[label]['items'] if isinstance(i, dict)}
        for item in group.get('items') or []:
            if not isinstance(item, dict):
                continue
            ident = (item.get('page'), item.get('url'), item.get('label'))
            if ident not in existing:
                by_label[label]['items'].append(item)
                existing.add(ident)
    return groups


def load_navigation() -> dict:
    explicit = os.environ.get('QF_NAVIGATION')
    if explicit:
        path = Path(explicit)
        data = _read(path)
        nav = data.get('navigation') or data
        groups = nav.get('groups') if isinstance(nav, dict) else []
        return {'groups': groups if isinstance(groups, list) else []}

    # Pack-owned fragments are the source of truth for the main HMS app.
    # Standalone projects (custom QF_APP_DIR/QF_PAGES_DIR) keep their own
    # navigation.yaml unless they opt in via QF_USE_PACK_NAV=1.
    standalone = bool(os.environ.get('QF_APP_DIR') or os.environ.get('QF_PAGES_DIR'))
    use_pack_nav = (os.environ.get('QF_USE_PACK_NAV') == '1') or not standalone
    if use_pack_nav:
        pack_files = _pack_navigation_files()
        if pack_files:
            merged = []
            for path in pack_files:
                data = _read(path)
                nav = data.get('navigation') or data
                groups = nav.get('groups') if isinstance(nav, dict) else []
                if isinstance(groups, list):
                    _merge_navigation(merged, groups)
            return {'groups': merged}
        # Explicit empty QF_PACKS means no pack nav; do not leak legacy full nav.
        if os.environ.get('QF_PACKS') is not None and not _configured_packs():
            return {'groups': []}
        # If packs were configured but none found on disk, fall through to legacy.

    # Legacy single-file fallback (project-local or main app).
    path = qf_dir() / 'navigation.yaml'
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
