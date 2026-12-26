"""Pack boundary and pack-aware page-loader gate.

Covers issue #1 / Plan 23:
- core boots with QF_PACKS=core_platform and serves only generic pages
- QF_PACKS=core_platform,healthcare restores all HMS pages
- explicit QF_PAGES_DIR wins over pack discovery (standalone projects)
- duplicate page definitions are rejected
- navigation fragments are merged from enabled packs in order
- healthcare connector pack boundary remains intact

Run with the project virtualenv::

    .venv/bin/python tests/qf_packs.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_probe(code: str, packs: str = '', pages_dir: str | None = None,
              navigation: str | None = None) -> str:
    db = Path(tempfile.gettempdir()) / f'qf-pack-{abs(hash((packs, pages_dir, navigation, code))) % 10**8}.db'
    for suffix in ('', '-wal', '-shm'):
        Path(str(db) + suffix).unlink(missing_ok=True)
    env = os.environ.copy()
    env['DATABASE_URL'] = f'sqlite:///{db}'
    env['QF_PACKS'] = packs
    env['QF_AUTO_MIGRATE'] = '1'
    env.pop('QF_PAGES_DIR', None)
    env.pop('QF_NAVIGATION', None)
    if pages_dir is not None:
        env['QF_PAGES_DIR'] = pages_dir
    if navigation is not None:
        env['QF_NAVIGATION'] = navigation
    result = subprocess.run(
        [sys.executable, '-c', code], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=180,
    )
    if result.returncode != 0:
        print(result.stdout)
        print(result.stderr)
        raise SystemExit(
            f'probe failed for QF_PACKS={packs!r} QF_PAGES_DIR={pages_dir!r}')
    return result.stdout


# ---------------------------------------------------------------------------
# Connector boundary (existing contract)
# ---------------------------------------------------------------------------
CONNECTOR_PROBE = (
    "from app import app\n"
    "from hms.services.qf_domain import resolve\n"
    "print('chat', resolve('domain.clinical', 'command', 'chat.message.send') is not None)\n"
    "print('profile', resolve('domain.clinical', 'command', 'patient.profile.save') is not None)\n"
)

core = {}
for line in run_probe(CONNECTOR_PROBE, packs='core_platform').splitlines():
    parts = line.split()
    if len(parts) == 2 and parts[1] in ('True', 'False'):
        core[parts[0]] = parts[1] == 'True'
health = {}
for line in run_probe(CONNECTOR_PROBE, packs='core_platform,healthcare').splitlines():
    parts = line.split()
    if len(parts) == 2 and parts[1] in ('True', 'False'):
        health[parts[0]] = parts[1] == 'True'
assert core.get('chat') is False, 'core must not register healthcare chat'
assert core.get('profile') is False, 'core must not register healthcare profile'
assert health.get('chat') is True, 'healthcare pack must register chat'
assert health.get('profile') is True, 'healthcare pack must register profile'
print('OK core/healthcare connector boundary')

# ---------------------------------------------------------------------------
# Pack-aware page loading
# ---------------------------------------------------------------------------
PAGE_PROBE = r"""
from hms.services.pages import page_files, page_dirs, register_page_runtime
from hms.services.qf_app import load_navigation
files = [__import__('os').path.basename(p) for p in page_files()]
keys = sorted(d['key'] for d in register_page_runtime() if isinstance(d, dict) and d.get('key'))
nav = load_navigation()
labels = []
for g in nav.get('groups') or []:
    for item in g.get('items') or []:
        labels.append(item.get('label'))
print('FILES', len(files))
print('KEYS', len(keys))
print('HAS_HOME', 'home.dashboard' in keys)
print('HAS_PATIENT', 'patient.list' in keys)
print('HAS_CORE_TABLES', 'core.tables' in keys)
print('HAS_FORMS', 'forms.builder' in keys)
print('HAS_SYSTEM', 'system.admin' in keys)
print('HAS_EMERGENCY', 'emergency.board' in keys)
print('NAV_PATIENTS', 'Patients' in labels)
print('NAV_BILLING', 'Billing' in labels)
print('NAV_TABLE_BUILDER', 'Table builder' in labels)
print('NAV_QF_BUILDER', 'QF Builder' in labels)
print('DIRS', '::'.join(page_dirs()))
"""

core_pages = run_probe(PAGE_PROBE, packs='core_platform')
assert 'HAS_HOME False' in core_pages, core_pages
assert 'HAS_PATIENT False' in core_pages, core_pages
assert 'HAS_EMERGENCY False' in core_pages, core_pages
assert 'HAS_CORE_TABLES True' in core_pages, core_pages
assert 'HAS_FORMS True' in core_pages, core_pages
assert 'HAS_SYSTEM True' in core_pages, core_pages
assert 'NAV_PATIENTS False' in core_pages, core_pages
assert 'NAV_BILLING False' in core_pages, core_pages
assert 'NAV_TABLE_BUILDER True' in core_pages, core_pages
# core-only must not load any healthcare page dirs
for line in core_pages.splitlines():
    if line.startswith('DIRS '):
        assert 'packs/healthcare/pages' not in line, line
        assert 'packs/core_platform/pages' in line, line
print('OK core_platform boot loads only generic pages/navigation')

full = run_probe(PAGE_PROBE, packs='core_platform,healthcare')
assert 'HAS_HOME True' in full, full
assert 'HAS_PATIENT True' in full, full
assert 'HAS_EMERGENCY True' in full, full
assert 'HAS_CORE_TABLES True' in full, full
assert 'HAS_FORMS True' in full, full
assert 'HAS_SYSTEM True' in full, full
assert 'NAV_PATIENTS True' in full, full
assert 'NAV_BILLING True' in full, full
assert 'NAV_TABLE_BUILDER True' in full, full
# All 42 HMS page definitions (44 original files minus 2 shared fragments,
# plus the global was split into pack-owned fragments) must be present.
files_count = None
keys_count = None
for line in full.splitlines():
    if line.startswith('FILES '):
        files_count = int(line.split()[1])
    if line.startswith('KEYS '):
        keys_count = int(line.split()[1])
assert files_count == 42, files_count
assert keys_count == 42, keys_count
print('OK core_platform+healthcare restores all HMS pages')

# ---------------------------------------------------------------------------
# Explicit QF_PAGES_DIR precedence (standalone projects)
# ---------------------------------------------------------------------------
standalone = run_probe(PAGE_PROBE, packs='core_platform,healthcare',
                       pages_dir=str(ROOT / 'examples' / 'warehouse_erp' / 'pages'))
assert 'HAS_HOME True' in standalone, standalone
assert 'HAS_PATIENT False' in standalone, standalone
assert 'HAS_CORE_TABLES False' in standalone, standalone
for line in standalone.splitlines():
    if line.startswith('DIRS '):
        assert line.strip() == f'DIRS {ROOT / "examples" / "warehouse_erp" / "pages"}', line
print('OK explicit QF_PAGES_DIR overrides pack page discovery')

# ---------------------------------------------------------------------------
# Duplicate page definitions are rejected
# ---------------------------------------------------------------------------
import shutil
import yaml

tmp = Path(tempfile.mkdtemp(prefix='qf-pages-dup-'))
try:
    (tmp / 'a').mkdir()
    (tmp / 'b').mkdir()
    page = {'key': 'x.y', 'version': 1, 'name': 'X', 'status': 'published',
            'page': {'title': 'X', 'tabs': []}, 'views': {}, 'queries': {}, 'commands': {}}
    (tmp / 'a' / 'dup.yaml').write_text(yaml.safe_dump(page))
    (tmp / 'b' / 'dup.yaml').write_text(yaml.safe_dump(page))
    code = (
        "import os,sys\n"
        f"os.environ['QF_PAGES_DIR']={str(tmp/'a') + os.pathsep + str(tmp/'b')!r}\n"
        "from hms.services.pages import page_files\n"
        "try:\n"
        "    page_files()\n"
        "except Exception as e:\n"
        "    print(type(e).__name__, e)\n"
        "    sys.exit(3)\n"
        "print('NO_ERROR')\n"
    )
    env = os.environ.copy()
    env.pop('QF_PAGES_DIR', None)
    result = subprocess.run([sys.executable, '-c', code], cwd=ROOT, env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 3, result.stdout + result.stderr
    assert 'Duplicate page definition' in result.stdout, result.stdout
    print('OK duplicate page definitions are rejected')
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ---------------------------------------------------------------------------
# Navigation merge (same-label groups append items in pack order)
# ---------------------------------------------------------------------------
nav_probe = r"""
from hms.services.qf_app import load_navigation
nav = load_navigation()
pairs = []
for g in nav.get('groups') or []:
    for item in g.get('items') or []:
        pairs.append((g.get('label'), item.get('label')))
print('PAIRS', pairs)
"""
full_nav = run_probe(nav_probe, packs='core_platform,healthcare')
# Staff (core) comes before Clinics (healthcare) in merged Administration group
assert full_nav.index("'Staff'") < full_nav.index("'Clinics'"), full_nav
# Clinical catalogs stays in Settings and is present
assert "'Clinical catalogs'" in full_nav, full_nav
print('OK pack navigation fragments merge in pack order')

print('QF PACK BOUNDARY + PAGE LOADER PASSED')
