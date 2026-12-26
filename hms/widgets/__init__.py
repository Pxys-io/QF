"""Generic (pack-agnostic) custom widget preparation for QF page widgets.

The core page runtime must not import vertical connector packs.  Published
QrokflowWidget rows are resolved through the model registry and their
``html_template`` is rendered through a Jinja sandbox; the template layer then
places the prepared payload in a sandboxed iframe with a CSP.
"""
from __future__ import annotations

import html
import json

from jinja2.sandbox import SandboxedEnvironment

CUSTOM_ENV = SandboxedEnvironment(autoescape=True)

DEFAULT_CSP = (
    "default-src 'none'; img-src 'self' data: https:; media-src 'self' https:; "
    "script-src 'unsafe-inline' https: 'self'; style-src 'unsafe-inline' https: 'self'; "
    "connect-src 'self' https:; font-src 'self' data: https:;"
)


def _json_safe(value):
    try:
        return json.loads(json.dumps(value, default=str))
    except (TypeError, ValueError):
        return str(value)


def _safe_asset_url(url: str) -> bool:
    return isinstance(url, str) and (url.startswith('https://')
                                    or url.startswith('/static/'))


def _head_assets(assets) -> str:
    tags = []
    if not isinstance(assets, list):
        return ''
    for asset in assets:
        url = asset.get('url', '') if isinstance(asset, dict) else str(asset)
        if not _safe_asset_url(url):
            continue
        escaped = html.escape(url, quote=True)
        if url.endswith('.css'):
            tags.append(f'<link rel="stylesheet" href="{escaped}">')
        else:
            tags.append(f'<script src="{escaped}"></script>')
    return ''.join(tags)


def prepare_custom_widget(widget, data=None, params: dict | None = None) -> dict:
    """Render a QrokflowWidget HTML template in the sandbox and return payload.

    ``data`` (for example a widget query result) takes precedence over the
    widget's ``preview_data``.  Any exception from template rendering is left
    to the caller so the widget can degrade to an empty/error state.
    """
    payload = data if data is not None else (
        getattr(widget, 'preview_data', None) or {})
    payload = _json_safe(payload)
    context = {
        'data': payload,
        'value': payload,
        'widget': {
            'key': getattr(widget, 'key', ''),
            'name': getattr(widget, 'name', ''),
            'description': getattr(widget, 'description', ''),
        },
        'field': {},
        'params': params or {},
    }
    template = CUSTOM_ENV.from_string(getattr(widget, 'html_template', '') or '')
    body = template.render(**context)
    try:
        height = int(getattr(widget, 'height', None) or 320)
    except (TypeError, ValueError):
        height = 320
    if height <= 0:
        height = 320
    return {
        'key': getattr(widget, 'key', '') or '',
        'name': getattr(widget, 'name', '') or 'Widget',
        'html': body,
        'css': getattr(widget, 'css', '') or '',
        'js': getattr(widget, 'js', '') or '',
        'csp': getattr(widget, 'csp', None) or DEFAULT_CSP,
        'data': payload,
        'height': height,
        'head_assets': _head_assets(getattr(widget, 'assets', None) or []),
    }
