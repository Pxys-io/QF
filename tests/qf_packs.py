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


core = run('')
health = run('core_platform,healthcare')
assert core.get('chat') is False, 'core must not register healthcare chat'
assert core.get('profile') is False, 'core must not register healthcare profile'
assert health.get('chat') is True, 'healthcare pack must register chat'
assert health.get('profile') is True, 'healthcare pack must register profile'
print('OK core boots without the healthcare pack')
print('OK core_platform+healthcare packs register their connectors on demand')
print('QF PACK BOUNDARY PASSED')
