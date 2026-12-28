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
    "from pathlib import Path\n"
    "from app import app\n"
    "from hms.services.qf_domain import resolve\n"
    "from hms.services.pages import page_files, resolve_page_dirs\n"
    "from hms.services.qf_app import load_navigation\n"
    "names = sorted(Path(p).name for p in page_files())\n"
    "nav = [g.get('label') for g in (load_navigation().get('groups') or [])]\n"
    "print('chat', resolve('domain.clinical', 'command', 'chat.message.send') is not None)\n"
    "print('profile', resolve('domain.clinical', 'command', 'patient.profile.save') is not None)\n"
    "print('page_count', len(names))\n"
    "print('has_patient_page', 'patient_list.yaml' in names)\n"
    "print('has_core_tables', 'core_tables.yaml' in names)\n"
    "print('has_billing', 'financial_billing.yaml' in names)\n"
    "print('nav', '|'.join(nav))\n"
    "print('dirs', '|'.join(resolve_page_dirs()))\n"
)


def run(packs: str) -> dict[str, object]:
    db = Path(tempfile.gettempdir()) / f'qf-pack-{packs or "core"}.db'
    if db.exists():
        db.unlink()
    env = os.environ.copy()
    env['DATABASE_URL'] = f'sqlite:///{db}'
    env['QF_PACKS'] = packs
    env['QF_AUTO_MIGRATE'] = '1'
    env.pop('QF_PAGES_DIR', None)
    env.pop('QF_NAVIGATION', None)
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
        if line.startswith('nav '):
            values['nav'] = line.split(' ', 1)[1].split('|') if line.split(' ', 1)[1] else []
        elif line.startswith('dirs '):
            values['dirs'] = line.split(' ', 1)[1]
        else:
            parts = line.split()
            if len(parts) == 2 and parts[1] in ('True', 'False'):
                values[parts[0]] = parts[1] == 'True'
            elif len(parts) == 2 and parts[1].isdigit():
                values[parts[0]] = int(parts[1])
    return values


core = run('core_platform')
health = run('core_platform,healthcare')
assert core.get('chat') is False, 'core must not register healthcare chat'
assert core.get('profile') is False, 'core must not register healthcare profile'
assert core.get('has_patient_page') is False, 'core-only must not load patient pages'
assert core.get('has_billing') is False, 'core-only must not load billing pages'
assert core.get('has_core_tables') is True, 'core_platform must load generic admin pages'
assert 'Workspace' not in (core.get('nav') or []), f"core-only nav leaked healthcare: {core.get('nav')}"
assert 'Clinical' not in (core.get('nav') or []), f"core-only nav leaked healthcare: {core.get('nav')}"
assert 'Settings' in (core.get('nav') or []), f"core-only nav missing settings: {core.get('nav')}"
assert int(core.get('page_count') or 0) < 20, f"core-only loaded too many pages: {core.get('page_count')}"
print('OK core_platform boots without healthcare pages/navigation')

assert health.get('chat') is True, 'healthcare pack must register chat'
assert health.get('profile') is True, 'healthcare pack must register profile'
assert health.get('has_patient_page') is True, 'healthcare pack must load patient pages'
assert health.get('has_billing') is True, 'healthcare pack must load billing pages'
assert health.get('has_core_tables') is True, 'healthcare mode must keep core_platform pages'
assert 'Workspace' in (health.get('nav') or []), f"healthcare nav missing workspace: {health.get('nav')}"
assert 'Clinical' in (health.get('nav') or []), f"healthcare nav missing clinical: {health.get('nav')}"
assert int(health.get('page_count') or 0) >= 42, f"expected all HMS pages, got {health.get('page_count')}"
print('OK core_platform+healthcare restores HMS pages and navigation')

# Duplicate/ambiguous definitions are rejected.
dup = Path(tempfile.gettempdir()) / 'qf-dup-pages'
(dup / 'a').mkdir(parents=True, exist_ok=True)
(dup / 'b').mkdir(parents=True, exist_ok=True)
(dup / 'a' / 'x.yaml').write_text('key: x\npage: {title: X}\nviews: {}\n', encoding='utf-8')
(dup / 'b' / 'x.yaml').write_text('key: x\npage: {title: X}\nviews: {}\n', encoding='utf-8')
probe = (
    "import os,sys\n"
    f"os.environ['QF_PAGES_DIR']={str(dup/'a') + os.pathsep + str(dup/'b')!r}\n"
    "from hms.services.pages import page_files\n"
    "try:\n"
    "    page_files(); print('NOERROR')\n"
    "except Exception as e:\n"
    "    print(type(e).__name__, e)\n"
)
res = subprocess.run([sys.executable, '-c', probe], cwd=ROOT, capture_output=True, text=True, timeout=60)
assert 'PageError' in res.stdout and 'Duplicate page definition' in res.stdout, res.stdout + res.stderr
print('OK duplicate page definitions are rejected')

# Explicit QF_PAGES_DIR precedence.
custom = Path(tempfile.gettempdir()) / 'qf-custom-pages'
custom.mkdir(parents=True, exist_ok=True)
(custom / 'only.yaml').write_text('key: only.page\nname: Only\npage: {title: Only, tabs: []}\nviews: {}\n', encoding='utf-8')
probe2 = (
    "import os\n"
    f"os.environ['QF_PAGES_DIR']={str(custom)!r}\n"
    "from hms.services.pages import resolve_page_dirs, page_files\n"
    "dirs = resolve_page_dirs()\n"
    "names = [__import__('pathlib').Path(p).name for p in page_files()]\n"
    "print('dirs', len(dirs)); print('names', ','.join(names))\n"
)
res2 = subprocess.run([sys.executable, '-c', probe2], cwd=ROOT, capture_output=True, text=True, timeout=60)
assert res2.returncode == 0, res2.stdout + res2.stderr
assert 'dirs 1' in res2.stdout and 'names only.yaml' in res2.stdout, res2.stdout
print('OK explicit QF_PAGES_DIR takes precedence')

print('QF PACK BOUNDARY PASSED')
