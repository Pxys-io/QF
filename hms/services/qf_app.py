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


def _read_nav_file(path: Path) -> list[dict]:
    data = _read(path)
    nav = data.get('navigation') or data
    if not isinstance(nav, dict):
        return []
    groups = nav.get('groups') or []
    return groups if isinstance(groups, list) else []


def _merge_nav_groups(base: list[dict], extra: list[dict]) -> list[dict]:
    by_label: dict[str, dict] = {}
    order: list[str] = []
    for group in list(base) + list(extra):
        if not isinstance(group, dict):
            continue
        label = str(group.get('label') or '')
        if label in by_label:
            existing = by_label[label]
            existing.setdefault('items', [])
            for item in group.get('items') or []:
                if isinstance(item, dict):
                    existing['items'].append(item)
            for k, v in group.items():
                if k != 'items' and v:
                    existing.setdefault(k, v)
        else:
            merged = dict(group)
            merged['items'] = [i for i in (group.get('items') or [])
                               if isinstance(i, dict)]
            by_label[label] = merged
            order.append(label)
    # Keep System/Settings at the end for a stable UX across pack combinations.
    tail = {'System', 'Settings'}
    head = [by_label[l] for l in order if l not in tail]
    tail_groups = [by_label[l] for l in order if l in tail]
    return head + tail_groups


def _pack_navigation_files() -> list[Path]:
    # Explicit project navigation wins as a full override.
    explicit = os.environ.get('QF_NAVIGATION')
    if explicit:
        p = Path(explicit)
        return [p] if p.is_file() else []
    # Standalone project mode (QF_APP_DIR/QF_DB_DIR set): use the project's
    # own navigation.yaml, not the source repo's pack fragments.
    if os.environ.get('QF_APP_DIR') or os.environ.get('QF_DB_DIR'):
        project_nav = qf_dir() / 'navigation.yaml'
        if project_nav.is_file():
            return [project_nav]
        return []
    # Pack-owned navigation fragments (pack order).
    try:
        from hms.services.qf_connectors import configured_packs
        packs = configured_packs()
    except Exception:
        packs = []
    root = ROOT
    files = []
    for name in packs:
        p = root / 'packs' / name / 'navigation.yaml'
        if p.is_file():
            files.append(p)
    # Legacy fallback when no pack fragments exist.
    if not files:
        fallback = qf_dir() / 'navigation.yaml'
        if fallback.is_file():
            files.append(fallback)
    return files


def load_navigation() -> dict:
    groups: list[dict] = []
    for path in _pack_navigation_files():
        groups = _merge_nav_groups(groups, _read_nav_file(path))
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
