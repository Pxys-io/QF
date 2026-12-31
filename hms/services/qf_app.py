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
    try:
        from hms.services.qf_connectors import configured_packs
        return configured_packs()
    except Exception:
        raw = os.environ.get('QF_PACKS', 'core_platform,healthcare')
        return [name.strip() for name in raw.split(',') if name.strip()]


def _pack_navigation_fragments() -> list[dict]:
    """Navigation fragments from enabled packs (packs/<name>/qf/navigation.yaml)."""
    fragments = []
    packs_root = ROOT / 'packs'
    for name in _configured_packs():
        path = packs_root / name / 'qf' / 'navigation.yaml'
        data = _read(path)
        nav = data.get('navigation') or data
        if isinstance(nav, dict) and isinstance(nav.get('groups'), list):
            fragments.append(nav)
    return fragments


def _merge_navigation(*navs: dict) -> dict:
    """Merge navigation groups by label; dedupe items by (page,url,label)."""
    merged = []
    index = {}
    for nav in navs:
        if not isinstance(nav, dict):
            continue
        for group in nav.get('groups') or []:
            if not isinstance(group, dict):
                continue
            label = str(group.get('label') or '')
            if label not in index:
                entry = {'label': label, 'icon': group.get('icon', ''), 'items': []}
                index[label] = entry
                merged.append(entry)
            target = index[label]
            if group.get('icon') and not target.get('icon'):
                target['icon'] = group['icon']
            seen = {
                (str(i.get('page') or ''), str(i.get('url') or ''), str(i.get('label') or ''))
                for i in target.get('items', []) if isinstance(i, dict)
            }
            for item in group.get('items') or []:
                if not isinstance(item, dict):
                    continue
                ident = (str(item.get('page') or ''), str(item.get('url') or ''), str(item.get('label') or ''))
                if ident in seen:
                    continue
                seen.add(ident)
                target['items'].append(item)
    return {'groups': merged}


def load_navigation() -> dict:
    # Explicit override wins.
    explicit = os.environ.get('QF_NAVIGATION')
    if explicit:
        data = _read(Path(explicit))
        nav = data.get('navigation') or data
        if not isinstance(nav, dict):
            return {'groups': []}
        groups = nav.get('groups') or []
        return {'groups': groups if isinstance(groups, list) else []}

    app_nav_path = qf_dir() / 'navigation.yaml'
    app_data = _read(app_nav_path)
    app_nav = app_data.get('navigation') or app_data
    app_nav = app_nav if isinstance(app_nav, dict) else {'groups': []}
    app_groups = app_nav.get('groups') or []
    app_groups = app_groups if isinstance(app_groups, list) else []

    # Isolated/project mode (QF_APP_DIR/QF_DB_DIR set): the project owns its
    # navigation file. Do not merge HMS pack fragments into external projects.
    isolated = bool(os.environ.get('QF_APP_DIR') or os.environ.get('QF_DB_DIR'))
    if isolated:
        return {'groups': app_groups}

    # Default HMS mode: merge enabled pack fragments. App-level nav may add
    # extra groups/items (legacy override) but pack fragments are the source
    # of truth for pack-owned pages.
    pack_navs = _pack_navigation_fragments()
    if pack_navs:
        # If app nav has groups, treat them as a legacy monolith only when no
        # fragment covers the same ground? Simpler: merge fragments first, then
        # app-level groups as an override/extension (deduped).
        # To avoid duplicating the old monolith, ignore app-level groups when
        # they look like the legacy full HMS nav and fragments exist.
        merged = _merge_navigation(*pack_navs)
        if merged.get('groups'):
            # Append any app-only groups/items not already present.
            merged = _merge_navigation(merged, {'groups': app_groups})
            return merged

    return {'groups': app_groups}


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
