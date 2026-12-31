"""Static guard: no runtime CDN/external frontend assets, vendored manifest is valid.

This test is intentionally stdlib-only so it can run without the app venv.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / 'static' / 'vendor'
MANIFEST = VENDOR / 'manifest.json'

# Runtime-loaded external asset patterns (not provenance metadata).
CDN_PATTERNS = [
    re.compile(r'https://cdn\.jsdelivr\.net', re.I),
    re.compile(r'https://cdnjs\.cloudflare\.com', re.I),
    re.compile(r'https://code\.jquery\.com', re.I),
    re.compile(r'https://cdn\.replit\.com', re.I),
    re.compile(r'https://unpkg\.com', re.I),
    re.compile(r'https://fonts\.googleapis\.com', re.I),
    re.compile(r'https://fonts\.gstatic\.com', re.I),
    re.compile(r'https://cdn\.datatables\.net', re.I),
]
# Any https://cdn.* is also suspicious in runtime surfaces.
GENERIC_CDN = re.compile(r'''(?:src|href)\s*=\s*["']https://cdn\.[^"']+''', re.I)
CSS_IMPORT_EXTERNAL = re.compile(r'''@import\s+["']https://|url\(\s*["']?https://(?:fonts\.googleapis|fonts\.gstatic|cdn\.|cdnjs|unpkg)''', re.I)

TEXT_EXTS = {'.html', '.js', '.css', '.py', '.jinja', '.j2', '.md', '.txt', '.yaml', '.yml'}


def iter_files(*roots: Path):
    for root in roots:
        if root.is_file():
            yield root
            continue
        for p in sorted(root.rglob('*')):
            if p.is_file():
                yield p


def rel(p: Path) -> str:
    return p.relative_to(ROOT).as_posix()


def assert_no_runtime_cdn():
    """Templates/static source must not reference external CDNs at runtime."""
    failures = []
    scan_roots = [ROOT / 'templates', ROOT / 'static']
    for p in iter_files(*scan_roots):
        # Manifest is provenance metadata; source URLs are expected there.
        if p == MANIFEST:
            continue
        if p.suffix.lower() not in TEXT_EXTS:
            continue
        text = p.read_text(encoding='utf-8', errors='ignore')
        for i, line in enumerate(text.splitlines(), 1):
            if GENERIC_CDN.search(line):
                failures.append(f'{rel(p)}:{i}: runtime CDN reference: {line.strip()[:200]}')
                continue
            if p.suffix.lower() == '.css' and CSS_IMPORT_EXTERNAL.search(line):
                failures.append(f'{rel(p)}:{i}: external CSS import/url: {line.strip()[:200]}')
                continue
            # For templates and static JS/CSS (non-vendor manifest), forbid CDN hostnames.
            if p.suffix.lower() in {'.html', '.js', '.css'} or p.parts[:2] == (ROOT.name, 'templates'):
                for pat in CDN_PATTERNS:
                    if pat.search(line):
                        failures.append(f'{rel(p)}:{i}: external asset host: {line.strip()[:200]}')
                        break
    # Also scan runtime Python surfaces that render frontend assets.
    for p in iter_files(ROOT / 'hms' / 'views', ROOT / 'hms' / 'widgets', ROOT / 'hms' / 'services'):
        if p.suffix.lower() != '.py':
            continue
        text = p.read_text(encoding='utf-8', errors='ignore')
        for i, line in enumerate(text.splitlines(), 1):
            if GENERIC_CDN.search(line) or any(pat.search(line) for pat in CDN_PATTERNS):
                failures.append(f'{rel(p)}:{i}: external asset host: {line.strip()[:200]}')
    assert not failures, 'Runtime CDN/external asset references found:\n' + '\n'.join(failures)


def assert_manifest_valid():
    assert MANIFEST.exists(), f'missing {MANIFEST}'
    manifest = json.loads(MANIFEST.read_text())
    assert manifest.get('schema') == 1
    assert manifest.get('assets'), 'manifest has no assets'
    seen = set()
    for item in manifest['assets']:
        for key in ('name', 'version', 'license', 'source', 'path', 'sha256', 'bytes'):
            assert item.get(key), f'manifest item missing {key}: {item}'
        path = item['path']
        assert path not in seen, f'duplicate manifest path: {path}'
        seen.add(path)
        disk = ROOT / 'static' / path
        assert disk.exists(), f'manifest path missing on disk: {path}'
        data = disk.read_bytes()
        assert len(data) == item['bytes'], f'size mismatch for {path}: {len(data)} != {item["bytes"]}'
        digest = hashlib.sha256(data).hexdigest()
        assert digest == item['sha256'], f'sha256 mismatch for {path}'
        # No vendored file should be empty/trivially broken.
        assert len(data) > 100, f'vendored file suspiciously small: {path} ({len(data)} bytes)'
    # Every vendored file must be in manifest (except manifest itself).
    vendored = {rel(p) for p in iter_files(VENDOR) if p.is_file() and p.name != 'manifest.json'}
    manifest_paths = {'static/' + i['path'] for i in manifest['assets']}
    assert vendored == manifest_paths, (
        'manifest/files mismatch:\n'
        f'  unmanifested={sorted(vendored - manifest_paths)[:10]}\n'
        f'  missing={sorted(manifest_paths - vendored)[:10]}')
    # Exact-version pin guard: no "latest"/floating source URLs.
    for item in manifest['assets']:
        source = item['source']
        assert not re.search(r'@latest\b|/npm/[^@/]+(?:/|$)', source), (
            f'source not exact-pinned: {source}')
        # version field must be explicit (no x ranges)
        assert item['version'] and 'x' not in item['version'].lower().split('.')[-1]
    # Swagger must be exact-pinned (FSO regression guard).
    swagger = [i for i in manifest['assets'] if i['name'].startswith('swagger-ui')]
    assert swagger, 'swagger-ui assets missing from manifest'
    for item in swagger:
        assert re.fullmatch(r'\d+\.\d+\.\d+', item['version']), (
            f'swagger-ui version must be exact semver: {item["version"]}')


def main():
    assert_no_runtime_cdn()
    assert_manifest_valid()
    print(f'OFFLINE ASSETS OK ({len(json.loads(MANIFEST.read_text())["assets"])} vendored assets)')


if __name__ == '__main__':
    main()
