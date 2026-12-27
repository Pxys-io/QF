"""Connector-pack boundary gate.

The QF core must boot without any vertical connector pack. This test runs the
app in two subprocesses:

* ``QF_PACKS=core_platform`` -> core only; healthcare connectors absent,
  no healthcare pages/nav, generic pages render.
* ``QF_PACKS=core_platform,healthcare`` -> healthcare pack registers and all
  HMS pages are present.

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


def run_probe(code: str, packs: str, label: str, *, reset: bool = False) -> str:
    db = Path(tempfile.gettempdir()) / f'qf-pack-{label}.db'
    if db.exists():
        db.unlink()
    env = os.environ.copy()
    env['DATABASE_URL'] = f'sqlite:///{db}'
    env['QF_PACKS'] = packs
    env['QF_AUTO_MIGRATE'] = '1'
    env.pop('QF_PAGES_DIR', None)
    env.pop('QF_NAVIGATION', None)
    env.pop('QF_APP_DIR', None)
    env.pop('QF_DB_DIR', None)
    if reset:
        r = subprocess.run([sys.executable, 'manage.py', 'reset-db'],
                           cwd=ROOT, env=env, capture_output=True, text=True, timeout=240)
        if r.returncode != 0:
            print(r.stdout); print(r.stderr)
            raise SystemExit(f'reset-db failed for QF_PACKS={packs!r} ({label})')
    result = subprocess.run(
        [sys.executable, '-c', code], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=240,
    )
    if result.returncode != 0:
        print(result.stdout)
        print(result.stderr)
        raise SystemExit(f'probe failed for QF_PACKS={packs!r} ({label})')
    return result.stdout


def parse_bool_lines(stdout: str) -> dict[str, bool]:
    values = {}
    for line in stdout.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] in ('True', 'False'):
            values[parts[0]] = parts[1] == 'True'
    return values


# --- connector boundary (original gate) ---
CONNECTOR_PROBE = (
    "from app import app\n"
    "from hms.services.qf_domain import resolve\n"
    "print('chat', resolve('domain.clinical', 'command', 'chat.message.send') is not None)\n"
    "print('profile', resolve('domain.clinical', 'command', 'patient.profile.save') is not None)\n"
)

core_conn = parse_bool_lines(run_probe(CONNECTOR_PROBE, 'core_platform', 'core'))
health_conn = parse_bool_lines(run_probe(CONNECTOR_PROBE, 'core_platform,healthcare', 'health'))
assert core_conn.get('chat') is False, 'core must not register healthcare chat'
assert core_conn.get('profile') is False, 'core must not register healthcare profile'
assert health_conn.get('chat') is True, 'healthcare pack must register chat'
assert health_conn.get('profile') is True, 'healthcare pack must register profile'
print('OK core_platform boots without healthcare connectors')
print('OK core_platform,healthcare registers healthcare connectors')


# --- page/navigation loader boundary + HTTP boot ---
PAGE_PROBE = r"""
import os, json
from app import create_app
from hms.services.pages import page_files, default_page_key, PAGE_DIRS
from hms.services.qf_app import load_navigation

packs = os.environ.get('QF_PACKS', '')
app = create_app()
app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()

# Login
resp = client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False)
login_status = resp.status_code
login_loc = resp.headers.get('Location', '')

# Root
root = client.get('/', follow_redirects=False)
root_status = root.status_code
root_loc = root.headers.get('Location', '')

# Follow landing
landing = client.get('/', follow_redirects=True)
landing_status = landing.status_code
landing_body = landing.get_data(as_text=True)

# Generic page
ct = client.get('/q/core.tables', follow_redirects=True)
ct_status = ct.status_code
ct_body = ct.get_data(as_text=True)

# Healthcare page probe
hd = client.get('/q/home.dashboard', follow_redirects=False)
hd_status = hd.status_code
hd_loc = hd.headers.get('Location', '')

nav = load_navigation()
nav_pages = []
for g in nav.get('groups') or []:
    for item in g.get('items') or []:
        nav_pages.append(item.get('page'))

files = [os.path.basename(p) for p in page_files()]
print(json.dumps({
    'packs': packs,
    'page_count': len(files),
    'files': sorted(files),
    'default_page': default_page_key(),
    'login_status': login_status,
    'login_loc': login_loc,
    'root_status': root_status,
    'root_loc': root_loc,
    'landing_status': landing_status,
    'landing_has_healthcare_name': ('Patients' in landing_body or 'Appointments' in landing_body),
    'core_tables_status': ct_status,
    'core_tables_ok': ct_status == 200,
    'home_dashboard_status': hd_status,
    'home_dashboard_loc': hd_loc,
    'nav_pages': nav_pages,
    'has_healthcare_nav': any(p and (p.startswith('clinical.') or p.startswith('patient.') or p.startswith('emergency.') or p.startswith('financial.') or p.startswith('rcm.') or p == 'home.dashboard') for p in nav_pages),
    'page_dirs': PAGE_DIRS,
}))
"""

core_out = run_probe(PAGE_PROBE, 'core_platform', 'core-http', reset=True)
health_out = run_probe(PAGE_PROBE, 'core_platform,healthcare', 'health-http', reset=True)
import json
core = json.loads([l for l in core_out.splitlines() if l.startswith('{')][-1])
health = json.loads([l for l in health_out.splitlines() if l.startswith('{')][-1])

# Core-only assertions
assert core['page_count'] == 8, core['page_count']
assert 'home_dashboard.yaml' not in core['files'], core['files']
assert 'patient_list.yaml' not in core['files'], core['files']
assert 'financial_billing.yaml' not in core['files'], core['files']
assert core['default_page'] != 'home.dashboard', core['default_page']
assert core['login_status'] == 302, core
assert '/q/home.dashboard' not in core['login_loc'], core['login_loc']
assert core['landing_status'] == 200, core
assert core['core_tables_status'] == 200, core
assert core['has_healthcare_nav'] is False, core['nav_pages']
assert 'home.dashboard' not in core['nav_pages'], core['nav_pages']
# No healthcare page should be served as a real page.
assert core['home_dashboard_status'] in (302, 404), core
print('OK QF_PACKS=core_platform boots with only generic pages and no healthcare nav')

# Combined assertions
assert health['page_count'] == 42, health['page_count']
assert len(health['files']) == 42
assert 'home_dashboard.yaml' in health['files']
assert 'financial_billing.yaml' in health['files']
assert 'patient_list.yaml' in health['files']
assert '_global.yaml' not in health['files']  # globals are not page files
assert health['default_page'] == 'home.dashboard', health['default_page']
assert health['login_status'] == 302, health
assert health['core_tables_status'] == 200, health
assert health['landing_status'] == 200, health
assert health['has_healthcare_nav'] is True, health['nav_pages']
# 42 page YAMLs + 2 shared _*.yaml globals = 44 total pack YAML files.
print('OK QF_PACKS=core_platform,healthcare restores all 42 HMS page definitions (44 YAML files incl. globals)')


# --- loader precedence / duplicate detection ---
PREC_PROBE = r"""
import os, json, tempfile, shutil
from pathlib import Path
# create two dirs with duplicate
base = Path(tempfile.mkdtemp())
d1 = base / 'p1'; d2 = base / 'p2'
d1.mkdir(); d2.mkdir()
(d1 / 'a.yaml').write_text('key: a\nversion: 1\nstatus: published\nname: A\npage:\n  title: A\nviews: {}\n')
(d2 / 'a.yaml').write_text('key: a\nversion: 1\nstatus: published\nname: A2\npage:\n  title: A2\nviews: {}\n')
os.environ['QF_PAGES_DIR'] = str(d1) + os.pathsep + str(d2)
# reload pages module
import importlib, hms.services.pages as pages
importlib.reload(pages)
try:
    pages.page_files()
    print(json.dumps({'duplicate_error': False}))
except Exception as e:
    print(json.dumps({'duplicate_error': True, 'message': str(e)}))
finally:
    os.environ.pop('QF_PAGES_DIR', None)
    importlib.reload(pages)
    shutil.rmtree(base, ignore_errors=True)
"""
prec_out = run_probe(PREC_PROBE, 'core_platform,healthcare', 'prec')
prec = json.loads([l for l in prec_out.splitlines() if l.startswith('{')][-1])
assert prec['duplicate_error'] is True, prec
assert 'duplicate page definition' in prec['message'], prec
print('OK duplicate page definitions are rejected (loader precedence documented)')

# explicit QF_PAGES_DIR override precedence
OVERRIDE_PROBE = r"""
import os, json, tempfile, shutil
from pathlib import Path
base = Path(tempfile.mkdtemp())
d = base / 'pages'; d.mkdir()
(d / 'only.yaml').write_text('key: only.page\nversion: 1\nstatus: published\nname: Only\npage:\n  title: Only\n  tabs: []\nviews: {}\n')
os.environ['QF_PAGES_DIR'] = str(d)
import importlib, hms.services.pages as pages
importlib.reload(pages)
files = [os.path.basename(p) for p in pages.page_files()]
os.environ.pop('QF_PAGES_DIR', None)
importlib.reload(pages)
shutil.rmtree(base, ignore_errors=True)
print(json.dumps({'files': files}))
"""
ov_out = run_probe(OVERRIDE_PROBE, 'core_platform,healthcare', 'override')
ov = json.loads([l for l in ov_out.splitlines() if l.startswith('{')][-1])
assert ov['files'] == ['only.yaml'], ov
print('OK QF_PAGES_DIR override takes precedence over pack dirs')

print('QF PACK BOUNDARY PASSED')
