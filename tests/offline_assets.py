"""Offline frontend asset guard.

Ensures no template/static source references a runtime CDN and that every
vendored asset required by the app is present and non-empty.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FAILURES = []


def fail(message):
    FAILURES.append(message)


# 1. No runtime CDN references in templates/ or static/ (excluding vendored
#    third-party comments is not necessary: the guard scans raw text).
cdn_pattern = re.compile(r'https?://cdn\.', re.IGNORECASE)
for base in ('templates', 'static'):
    for path in (ROOT / base).rglob('*'):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding='utf-8', errors='ignore')
        except Exception:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if cdn_pattern.search(line):
                fail(f'{path.relative_to(ROOT)}:{lineno}: CDN reference: {line.strip()[:120]}')

# Also catch other common CDN hosts.
other_hosts = re.compile(r'https?://(cdnjs\.cloudflare\.com|code\.jquery\.com|unpkg\.com|jsdelivr\.net|cdn\.replit\.com|fonts\.googleapis\.com|fonts\.gstatic\.com)', re.IGNORECASE)
for base in ('templates', 'static'):
    for path in (ROOT / base).rglob('*'):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding='utf-8', errors='ignore')
        except Exception:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if other_hosts.search(line):
                fail(f'{path.relative_to(ROOT)}:{lineno}: external asset host: {line.strip()[:120]}')

# 2. Required vendored assets must exist and be non-empty.
required_manifest = ROOT / 'vendor/manifest.json'
if not required_manifest.is_file():
    fail('missing vendored asset manifest: vendor/manifest.json')

required = [
    'static/vendor/bootstrap/5.3.0/css/bootstrap.min.css',
    'static/vendor/bootstrap/5.3.0/css/bootstrap.rtl.min.css',
    'static/vendor/bootstrap/5.3.0/js/bootstrap.bundle.min.js',
    'static/vendor/fontawesome/6.4.0/css/all.min.css',
    'static/vendor/fontawesome/6.4.0/webfonts/fa-solid-900.woff2',
    'static/vendor/datatables/1.13.6/css/dataTables.bootstrap5.min.css',
    'static/vendor/datatables/1.13.6/js/jquery.dataTables.min.js',
    'static/vendor/datatables/1.13.6/js/dataTables.bootstrap5.min.js',
    'static/vendor/select2/4.1.0-rc.0/css/select2.min.css',
    'static/vendor/select2/4.1.0-rc.0/js/select2.min.js',
    'static/vendor/select2-bootstrap-5-theme/1.3.0/css/select2-bootstrap-5-theme.min.css',
    'static/vendor/chart.js/4.4.1/js/chart.umd.min.js',
    'static/vendor/htmx/1.9.12/js/htmx.min.js',
    'static/vendor/jquery/3.7.1/js/jquery.min.js',
    'static/vendor/alpinejs/3.14.1/js/cdn.min.js',
    'static/vendor/sortablejs/1.15.2/js/Sortable.min.js',
    'static/vendor/swagger-ui/5.x/css/swagger-ui.css',
    'static/vendor/swagger-ui/5.x/js/swagger-ui-bundle.js',
    'static/vendor/fontawesome/6.4.0/css/all.min.css',
    'static/vendor/fontawesome/6.4.0/webfonts/fa-brands-400.woff2',
    'static/vendor/fontawesome/6.4.0/webfonts/fa-regular-400.woff2',
    'static/vendor/fontawesome/6.4.0/webfonts/fa-solid-900.woff2',
]
for rel in required:
    path = ROOT / rel
    if not path.is_file():
        fail(f'missing vendored asset: {rel}')
    elif path.stat().st_size == 0:
        fail(f'empty vendored asset: {rel}')

if FAILURES:
    print('OFFLINE ASSET FAILURES:')
    for item in FAILURES:
        print('  - ' + item)
    sys.exit(1)
print('OFFLINE ASSETS OK')
