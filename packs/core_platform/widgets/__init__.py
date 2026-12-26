"""Reusable Qrokflow UI widgets.

Built-in widgets are code-side renderers. Custom widgets are authored in the
Qrokflow builder and rendered inside a sandboxed iframe.
"""
from __future__ import annotations

import html
import json

from flask import render_template
from jinja2.sandbox import SandboxedEnvironment
from markupsafe import Markup, escape

from hms.models import QrokflowWidget

BUILTIN_WIDGETS = [
    {
        'key': 'text', 'name': 'Text', 'category': 'input',
        'description': 'Single-line text input.',
    },
    {
        'key': 'textarea', 'name': 'Text area', 'category': 'input',
        'description': 'Multi-line text input.',
    },
    {
        'key': 'select', 'name': 'Select', 'category': 'input',
        'description': 'Drop-down with static or query options.',
    },
    {
        'key': 'date', 'name': 'Date', 'category': 'input',
        'description': 'Date picker.',
    },
    {
        'key': 'number', 'name': 'Number', 'category': 'input',
        'description': 'Integer or decimal number.',
    },
    {
        'key': 'checkbox', 'name': 'Checkbox', 'category': 'input',
        'description': 'Boolean input.',
    },
    {
        'key': 'file_upload', 'name': 'File upload', 'category': 'files',
        'description': 'Upload one or more files and download them later.',
    },
    {
        'key': 'image_upload', 'name': 'Image upload', 'category': 'files',
        'description': 'Upload an image with inline preview.',
    },
    {
        'key': 'image_gallery', 'name': 'Image gallery', 'category': 'files',
        'description': 'Display uploaded images and download links.',
    },
    {
        'key': 'annotation', 'name': 'Image annotation', 'category': 'imaging',
        'description': 'Draw annotations over a base image and store JSON paths.',
    },
    {
        'key': 'external_viewer', 'name': 'External viewer', 'category': 'imaging',
        'description': 'Embed an allow-listed DICOM/PACS or external viewer URL.',
    },
    {
        'key': 'custom', 'name': 'Custom widget', 'category': 'custom',
        'description': 'Render a custom HTML/CSS/JS widget from the builder.',
    },
]

# Display-page widgets authored in QF page YAML (``widgets:`` map) and rendered
# by the page engine. Kept separate from ``BUILTIN_WIDGETS`` because those are
# workflow form-field widgets saved through ``workflow.widget.save``.
PAGE_WIDGETS = [
    {
        'key': 'metric', 'name': 'Metric KPI', 'category': 'display',
        'type': 'metric',
        'description': 'Single headline figure from a summary query or expression.',
    },
    {
        'key': 'list', 'name': 'List', 'category': 'display',
        'type': 'list',
        'description': 'Compact table of rows with columns, limit and row links.',
    },
    {
        'key': 'chart', 'name': 'Chart', 'category': 'display',
        'type': 'chart',
        'description': 'Series or row chart using x and y keys.',
    },
    {
        'key': 'detail', 'name': 'Detail', 'category': 'display',
        'type': 'detail',
        'description': 'Label/value summary from a single-record query.',
    },
    {
        'key': 'quick_actions', 'name': 'Quick actions', 'category': 'display',
        'type': 'quick_actions',
        'description': 'Buttons linking to pages, tabs or URLs.',
    },
    {
        'key': 'custom_display', 'name': 'Custom display widget',
        'category': 'display', 'type': 'custom',
        'description': 'Published Qrokflow custom widget embedded in a page.',
    },
]

CUSTOM_ENV = SandboxedEnvironment(autoescape=True)


def page_widget_catalogue() -> list[dict]:
    """Metadata for display-page widgets (not workflow form widgets)."""
    return [dict(item) for item in PAGE_WIDGETS]


def widget_catalogue() -> list[dict]:
    custom = (QrokflowWidget.query
              .filter_by(status='published')
              .order_by(QrokflowWidget.name)
              .all())
    items = list(BUILTIN_WIDGETS)
    items.extend({
        'key': item.key,
        'name': item.name,
        'category': item.category or 'custom',
        'description': item.description,
        'custom': True,
    } for item in custom)
    return items


def get_widget(key: str):
    for item in BUILTIN_WIDGETS:
        if item['key'] == key:
            return item
    return QrokflowWidget.query.filter_by(key=key, status='published').first()


def render_field_widget(field: dict, value, context: dict | None = None) -> Markup:
    context = context or {}
    widget_key = field.get('widget') or field.get('type') or 'text'
    if widget_key in {'file_upload', 'image_upload', 'image_gallery'}:
        return render_template(
            f'workflows/widgets/{widget_key}.html',
            field=field, value=value or [], **context)
    if widget_key == 'annotation':
        return render_template('workflows/widgets/annotation.html',
                               field=field, value=value, **context)
    if widget_key == 'external_viewer':
        return render_template('workflows/widgets/external_viewer.html',
                               field=field, value=value, **context)
    if widget_key == 'custom' or QrokflowWidget.query.filter_by(
            key=widget_key, status='published').first():
        widget = get_widget(widget_key)
        if widget is None:
            return Markup('<div class="alert alert-warning">Widget not found.</div>')
        return render_custom_widget(widget, value, context)
    return render_template('workflows/widgets/basic_field.html',
                           field=field, value=value, **context)


def render_custom_widget(widget, value, context: dict) -> Markup:
    """Render a custom widget inside a sandboxed iframe."""
    data = {
        'value': value,
        'field': {k: v for k, v in (context.get('field') or {}).items()
                  if isinstance(v, (str, int, float, bool, list, dict, type(None)))},
        'patient': context.get('patient_data') or {},
        'encounter': context.get('encounter_data') or {},
        'instance': context.get('instance_data') or {},
        'assets': widget.assets or [],
    }
    render_context = {
        'data': data,
        'value': value,
        'widget': {
            'key': widget.key,
            'name': widget.name,
            'description': widget.description,
        },
        'field': data['field'],
    }
    template = CUSTOM_ENV.from_string(widget.html_template or '')
    body = template.render(**render_context)
    css = widget.css or ''
    js = widget.js or ''
    data_json = json.dumps(data, default=str).replace('</', '<\\/')
    assets = widget.assets or []
    head_assets = []
    for asset in assets:
        url = asset.get('url', '') if isinstance(asset, dict) else str(asset)
        if not _safe_asset_url(url):
            continue
        if url.endswith('.css'):
            head_assets.append(f'<link rel="stylesheet" href="{html.escape(url, quote=True)}">')
        else:
            head_assets.append(f'<script src="{html.escape(url, quote=True)}"></script>')
    csp = widget.csp or (
        "default-src 'none'; img-src 'self' data: https:; media-src 'self' https:; "
        "script-src 'unsafe-inline' https: 'self'; style-src 'unsafe-inline' https: 'self'; "
        "connect-src 'self' https:; font-src 'self' data: https:;"
    )
    srcdoc = f'''<!doctype html>
<html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{escape(csp)}">
<style>{css}</style>{''.join(head_assets)}
</head><body>
{body}
<script id="qrokflow-data" type="application/json">{data_json}</script>
<script>
window.QROKFLOW_DATA = JSON.parse(document.getElementById('qrokflow-data').textContent);
{js}
function notifyHeight() {{ parent.postMessage({{type: 'qrokflow:resize', height: document.documentElement.scrollHeight}}, '*'); }}
window.addEventListener('load', notifyHeight);
new ResizeObserver(notifyHeight).observe(document.body);
</script>
</body></html>'''
    height = widget.height or 320
    return Markup(
        f'<iframe class="qrokflow-custom-widget" sandbox="allow-scripts" '
        f'referrerpolicy="no-referrer" style="width:100%;height:{height}px;border:1px solid #dee2e6;border-radius:.5rem" '
        f'srcdoc="{html.escape(srcdoc, quote=True)}"></iframe>')


def _safe_asset_url(url: str) -> bool:
    return url.startswith('https://') or url.startswith('/static/')


def validate_custom_widget(widget: QrokflowWidget) -> list[str]:
    errors = []
    if not widget.key or not widget.key.replace('-', '').replace('_', '').replace('.', '').isalnum():
        errors.append('Widget key may contain letters, numbers, dots, underscores and hyphens.')
    if not widget.name:
        errors.append('Widget name is required.')
    try:
        CUSTOM_ENV.from_string(widget.html_template or '')
    except Exception as exc:
        errors.append(f'HTML/Jinja error: {exc}')
    if len(widget.html_template or '') > 200_000:
        errors.append('HTML template is too large (max 200 KB).')
    if len(widget.js or '') > 200_000:
        errors.append('JavaScript is too large (max 200 KB).')
    if len(widget.css or '') > 100_000:
        errors.append('CSS is too large (max 100 KB).')
    return errors
