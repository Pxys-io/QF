"""QF application identity and navigation.

The project supplies ``qf/app.yaml``. Navigation comes from an explicit
project ``navigation.yaml`` / ``qf/navigation.yaml`` (or ``QF_NAVIGATION``)
when present, otherwise from pack-owned ``navigation.yaml`` fragments mapped
in the project manifest ``pages.packs`` and merged in ``QF_PACKS`` order. The
main app uses ``qf/``; an isolated project uses ``<project>/qf`` via
``QF_APP_DIR`` or the parent of ``QF_DB_DIR``. Login branding, the top bar and
the sidebar are rendered from this data, never from hardcoded hospital links.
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


def _read_navigation_file(path: Path) -> list:
    data = _read(path)
    nav = data.get('navigation') or data
    if not isinstance(nav, dict):
        return []
    groups = nav.get('groups') or []
    return [group for group in groups if isinstance(group, dict)] if isinstance(groups, list) else []


def _merge_navigation_groups(paths: list[Path]) -> list:
    """Merge pack navigation fragments in pack order.

    Groups with the same label are combined (first pack contributes the leading
    items), then sorted by the optional numeric ``order`` key so the combined
    sidebar keeps its intended vertical-neutral ordering.
    """
    merged: dict[str, dict] = {}
    groups: list[dict] = []
    for path in paths:
        for raw_group in _read_navigation_file(path):
            label = raw_group.get('label', '')
            order = raw_group.get('order')
            items = [dict(item) for item in (raw_group.get('items') or [])
                     if isinstance(item, dict)]
            if label in merged:
                target = merged[label]
                seen = {(item.get('page'), item.get('tab'), item.get('url'))
                        for item in target['items']}
                for item in items:
                    key = (item.get('page'), item.get('tab'), item.get('url'))
                    if key not in seen:
                        target['items'].append(item)
                        seen.add(key)
                if isinstance(order, (int, float)):
                    target['_order'] = min(target.get('_order', order), order)
                continue
            group = {key: value for key, value in raw_group.items()
                     if key not in ('order', 'items')}
            group['_order'] = order if isinstance(order, (int, float)) else 1000
            group['items'] = items
            merged[label] = group
            groups.append(group)
    groups.sort(key=lambda group: group.get('_order', 1000))
    for group in groups:
        group.pop('_order', None)
    return groups


def _project_navigation_path() -> Path | None:
    candidates = [qf_dir() / 'navigation.yaml']
    try:
        from hms.services.qf_connectors import project_root
        root = project_root()
        candidates.extend((root / 'navigation.yaml', root / 'qf' / 'navigation.yaml'))
    except Exception:
        pass
    seen = set()
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        if candidate.is_file():
            return candidate
    return None


def load_navigation() -> dict:
    explicit = os.environ.get('QF_NAVIGATION')
    if explicit:
        return {'groups': _read_navigation_file(Path(explicit))}
    candidate = _project_navigation_path()
    if candidate is not None:
        return {'groups': _read_navigation_file(candidate)}
    pack_paths = _pack_navigation_paths()
    if pack_paths:
        return {'groups': _merge_navigation_groups(pack_paths)}
    return {'groups': []}


def _pack_navigation_paths() -> list[Path]:
    from hms.services.qf_connectors import pack_asset_paths
    return pack_asset_paths('navigation')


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
