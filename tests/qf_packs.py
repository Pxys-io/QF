"""Connector-pack boundary gate.

The QF core must boot without any vertical connector pack. This test runs the
app in two subprocesses:

* ``QF_PACKS=``            -> core only; healthcare commands are absent
* ``QF_PACKS=healthcare``  -> the healthcare pack registers its connectors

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
PROBE = (
    "from app import app\n"
    "from hms.services.qf_domain import resolve\n"
    "print('chat', resolve('domain.clinical', 'command', 'chat.message.send') is not None)\n"
    "print('profile', resolve('domain.clinical', 'command', 'patient.profile.save') is not None)\n"
)

PAGE_PROBE = r"""
from hms.services.pages import page_files, PAGE_DIRS
import yaml
keys = []
for p in page_files():
    with open(p, encoding='utf-8') as f:
        d = yaml.safe_load(f) or {}
    k = d.get('key') or (d.get('page') or {}).get('key')
    if k:
        keys.append(k)
print('COUNT=' + str(len(keys)))
print('HAS_PATIENT=' + str(any(k.startswith('patient.') for k in keys)))
print('HAS_HOME=' + str('home.dashboard' in keys))
print('HAS_BILLING=' + str('financial.billing' in keys))
print('HAS_EMERGENCY=' + str(any(k.startswith('emergency.') for k in keys)))
print('DIRS=' + '|'.join(PAGE_DIRS))
"""


def run(packs: str) -> dict[str, bool]:
    db = Path(tempfile.gettempdir()) / f'qf-pack-{packs or "core"}.db'
    if db.exists():
        db.unlink()
    env = os.environ.copy()
    env['DATABASE_URL'] = f'sqlite:///{db}'
    env['QF_PACKS'] = packs
    env['QF_AUTO_MIGRATE'] = '1'
    result = subprocess.run(
        [sys.executable, '-c', PROBE], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=180,
    )
    if result.returncode != 0:
        print(result.stdout)
        print(result.stderr)
        raise SystemExit(f'pack probe failed for QF_PACKS={packs!r}')
    values = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] in ('True', 'False'):
            values[parts[0]] = parts[1] == 'True'
    return values


def run_pages(packs: str) -> dict[str, str]:
    env = os.environ.copy()
    env['QF_PACKS'] = packs
    # Page loader is pure-Python/yaml; no DB bootstrap needed.
    result = subprocess.run(
        [sys.executable, '-c', PAGE_PROBE], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=60,
    )
    if result.returncode != 0:
        print(result.stdout)
        print(result.stderr)
        raise SystemExit(f'page probe failed for QF_PACKS={packs!r}')
    values = {}
    for line in result.stdout.splitlines():
        if '=' in line:
            key, value = line.split('=', 1)
            values[key.strip()] = value.strip()
    return values


core = run('')
health = run('core_platform,healthcare')
assert core.get('chat') is False, 'core must not register healthcare chat'
assert core.get('profile') is False, 'core must not register healthcare profile'
assert health.get('chat') is True, 'healthcare pack must register chat'
assert health.get('profile') is True, 'healthcare pack must register profile'
print('OK core boots without the healthcare pack')
print('OK core_platform+healthcare packs register their connectors on demand')

# Page-pack boundary: core_platform only serves generic pages.
core_pages = run_pages('core_platform')
all_pages = run_pages('core_platform,healthcare')
assert core_pages.get('HAS_HOME') == 'True', core_pages
assert core_pages.get('HAS_PATIENT') == 'False', core_pages
assert core_pages.get('HAS_BILLING') == 'False', core_pages
assert core_pages.get('HAS_EMERGENCY') == 'False', core_pages
assert int(core_pages.get('COUNT', '0')) >= 1, core_pages
assert all_pages.get('HAS_HOME') == 'True', all_pages
assert all_pages.get('HAS_PATIENT') == 'True', all_pages
assert all_pages.get('HAS_BILLING') == 'True', all_pages
assert all_pages.get('HAS_EMERGENCY') == 'True', all_pages
assert int(all_pages.get('COUNT', '0')) > int(core_pages.get('COUNT', '0')), (core_pages, all_pages)
# No duplicate page keys across pack dirs.
dupe_probe = r'''
from hms.services.pages import page_files
from collections import Counter
import yaml
keys = []
for p in page_files():
    d = yaml.safe_load(open(p, encoding='utf-8')) or {}
    k = d.get('key') or (d.get('page') or {}).get('key')
    if k:
        keys.append(k)
dupes = [k for k, n in Counter(keys).items() if n > 1]
print('DUPES=' + (','.join(dupes) if dupes else ''))
print('TOTAL=' + str(len(keys)))
'''
env = os.environ.copy()
env['QF_PACKS'] = 'core_platform,healthcare'
res = subprocess.run([sys.executable, '-c', dupe_probe], cwd=ROOT, env=env,
                     capture_output=True, text=True, timeout=60)
if res.returncode != 0:
    print(res.stdout); print(res.stderr)
    raise SystemExit('duplicate-key probe failed')
for line in res.stdout.splitlines():
    if line.startswith('DUPES='):
        dupes = line.split('=', 1)[1].strip()
        assert not dupes, f'duplicate page keys: {dupes}'
    if line.startswith('TOTAL='):
        print(f'OK no duplicate page keys (total={line.split("=",1)[1].strip()})')

print(f'OK core_platform pages={core_pages.get("COUNT")} (no healthcare pages)')
print(f'OK core_platform+healthcare pages={all_pages.get("COUNT")} (healthcare restored)')
print('QF PACK BOUNDARY PASSED')
