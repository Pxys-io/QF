"""Connector-pack and pack-page boundary gate (Plan 23 / issue 5.1).

The QF core must boot without any vertical pack. This test runs isolated
subprocesses against fresh SQLite databases:

* ``QF_PACKS=``                     -> no packs; healthcare absent
* ``QF_PACKS=core_platform``        -> generic admin pages only, no healthcare
                                       pages/navigation/permissions/connectors
* ``QF_PACKS=core_platform,healthcare`` -> all 42 HMS pages + healthcare nav,
                                       permissions and connectors restored
* explicit ``QF_PAGES_DIR`` overrides pack discovery (standalone projects)
* duplicate page keys and filenames across active directories fail closed

Run with the project virtualenv::

    .venv/bin/python tests/qf_packs.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

CORE_KEYS = {
    'admin.qf_pages', 'core.data', 'core.tables', 'forms.builder',
    'settings.catalogs', 'settings.operations', 'settings.organisation',
    'staff.directory', 'system.admin',
}
HEALTH_KEYS = {
    'care.chat', 'care.worklists', 'clinical.appointments', 'clinical.beds',
    'clinical.bloodbank', 'clinical.bloodbank_inventory', 'clinical.clinics',
    'clinical.criticalcare', 'clinical.dialysis', 'clinical.lab_pipeline',
    'clinical.labs', 'clinical.leave', 'clinical.medications',
    'clinical.pharmacy', 'clinical.queue', 'clinical.radiology',
    'clinical.radiology_reports', 'clinical.records', 'clinical.referrals',
    'clinical.results', 'clinical.surgery', 'clinical.vitals',
    'emergency.admissions', 'emergency.board', 'emergency.encounters',
    'financial.billing', 'home.dashboard', 'operations.equipment',
    'operations.housekeeping', 'patient.list', 'patient.workspace',
    'rcm.overview', 'reports.overview',
}
ALL_KEYS = CORE_KEYS | HEALTH_KEYS

PROBE = (
    "import json\n"
    "from app import app\n"
    "from hms.services.pages import (global_runtime_files, page_dirs, page_files, register_page_runtime)\n"
    "from hms.services.qf_app import load_navigation\n"
    "from hms.services.qf_queries import QUERIES\n"
    "from hms.services.qf_permission_catalog import DEFAULT_ROLE_PERMISSIONS, PERMISSION_GROUPS\n"
    "from hms.services.qf_domain import resolve\n"
    "docs = register_page_runtime()\n"
    "keys = sorted(d['key'] for d in docs)\n"
    "nav_keys = sorted({item.get('page') for group in load_navigation()['groups']\n"
    "                  for item in (group.get('items') or []) if item.get('page')})\n"
    "payload = {\n"
    "    'keys': keys,\n"
    "    'page_count': len(page_files()),\n"
    "    'global_count': len(global_runtime_files()),\n"
    "    'nav_keys': nav_keys,\n"
    "    'nav_labels': [group.get('label') for group in load_navigation()['groups']],\n"
    "    'page_dirs': [str(path) for path in page_dirs()],\n"
    "    'groups': sorted(PERMISSION_GROUPS),\n"
    "    'roles': sorted(DEFAULT_ROLE_PERMISSIONS),\n"
    "    'queries': sorted(QUERIES),\n"
    "    'chat': resolve('domain.clinical', 'command', 'chat.message.send') is not None,\n"
    "    'profile': resolve('domain.clinical', 'command', 'patient.profile.save') is not None,\n"
    "    'core_table': resolve('domain.system', 'command', 'core.table.save') is not None,\n"
    "    'staff_user': resolve('domain.system', 'command', 'staff.user.create') is not None,\n"
    "}\n"
    "print('QF_PROBE_JSON=' + json.dumps(payload))\n"
)


def run(packs: str) -> dict:
    db = Path(tempfile.gettempdir()) / f'qf-pack-{packs or "core"}.db'
    for suffix in ('', '-wal', '-shm'):
        Path(str(db) + suffix).unlink(missing_ok=True)
    env = os.environ.copy()
    env['DATABASE_URL'] = f'sqlite:///{db}'
    env['QF_PACKS'] = packs
    env['QF_AUTO_MIGRATE'] = '1'
    env.pop('QF_PAGES_DIR', None)
    env.pop('QF_DB_DIR', None)
    env.pop('QF_DB_MANIFEST', None)
    env.pop('QF_APP_DIR', None)
    result = subprocess.run(
        [sys.executable, '-c', PROBE], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=180,
    )
    if result.returncode != 0:
        print(result.stdout)
        print(result.stderr)
        raise SystemExit(f'pack probe failed for QF_PACKS={packs!r}')
    payload = None
    for line in result.stdout.splitlines():
        if line.startswith('QF_PROBE_JSON='):
            payload = json.loads(line.split('=', 1)[1])
    if payload is None:
        raise SystemExit(f'pack probe produced no payload for QF_PACKS={packs!r}')
    return payload


core = run('')
assert core['keys'] == [], core['keys']
assert core['chat'] is False and core['profile'] is False
assert core['nav_labels'] == []
print('OK core boots without any pack or vertical pages')

core_platform = run('core_platform')
assert set(core_platform['keys']) == CORE_KEYS, core_platform['keys']
assert core_platform['page_count'] == len(CORE_KEYS)
assert core_platform['global_count'] == 2, core_platform['global_count']
assert all('/packs/core_platform/pages' in path
           for path in core_platform['page_dirs']), core_platform['page_dirs']
assert not (set(core_platform['keys']) & HEALTH_KEYS)
assert 'chat.thread' not in core_platform['queries']
assert 'clinical.lab_types' not in core_platform['queries']
assert 'core.field_form' in core_platform['queries']
assert core_platform['chat'] is False and core_platform['profile'] is False
assert core_platform['core_table'] is True and core_platform['staff_user'] is True
assert core_platform['nav_labels'] == ['Administration', 'Settings'], core_platform['nav_labels']
assert not (set(core_platform['nav_keys']) & HEALTH_KEYS), core_platform['nav_keys']
assert 'Patients' not in core_platform['groups']
assert 'Clinical' not in core_platform['groups']
assert 'Financial' not in core_platform['groups']
assert 'Doctor' not in core_platform['roles']
assert 'User' in core_platform['roles']
print('OK core_platform boots generic admin pages only (no healthcare pages/nav)')

health = run('healthcare')
assert set(health['keys']) == ALL_KEYS, sorted(set(health['keys']) ^ ALL_KEYS)
assert health['chat'] is True and health['profile'] is True
print('OK QF_PACKS=healthcare normalises to core_platform,healthcare')

health = run('core_platform,healthcare')
assert set(health['keys']) == ALL_KEYS, sorted(set(health['keys']) ^ ALL_KEYS)
assert health['page_count'] == 42, health['page_count']
assert health['global_count'] == 4, health['global_count']
assert len(health['page_dirs']) == 2, health['page_dirs']
assert 'chat.thread' in health['queries']
assert 'clinical.lab_types' in health['queries']
assert health['chat'] is True and health['profile'] is True
assert health['core_table'] is True and health['staff_user'] is True
assert {'Patients', 'Clinical', 'Financial'} <= set(health['groups'])
assert {'Doctor', 'Nurse', 'Receptionist'} <= set(health['roles'])
assert {'Workspace', 'Clinical', 'Revenue', 'Emergency',
        'Operations', 'Administration', 'Settings'} <= set(health['nav_labels'])
assert {'patient.list', 'clinical.records', 'financial.billing'} <= set(health['nav_keys'])
print('OK core_platform+healthcare restores all 42 HMS pages, nav and connectors')

# Explicit QF_PAGES_DIR overrides manifest pack discovery (standalone projects).
def probe_pages(pages_dirs: list[Path], extra_env: dict | None = None,
                expect_error: str | None = None) -> subprocess.CompletedProcess:
    db = Path(tempfile.gettempdir()) / 'qf-pack-override.db'
    for suffix in ('', '-wal', '-shm'):
        Path(str(db) + suffix).unlink(missing_ok=True)
    env = os.environ.copy()
    env['DATABASE_URL'] = f'sqlite:///{db}'
    env['QF_PACKS'] = 'core_platform,healthcare'
    env['QF_AUTO_MIGRATE'] = '0'
    env['QF_PAGES_DIR'] = os.pathsep.join(str(path) for path in pages_dirs)
    for key in ('QF_DB_DIR', 'QF_DB_MANIFEST', 'QF_APP_DIR'):
        env.pop(key, None)
    if extra_env:
        env.update(extra_env)
    result = subprocess.run(
        [sys.executable, '-c',
         "from app import app\n"
         "from hms.services.pages import page_files, register_page_runtime\n"
         "docs = register_page_runtime()\n"
         "print('PAGES=' + ','.join(sorted(d['key'] for d in docs)))\n"
         "print('FILES=' + str(len(page_files())))\n"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120,
    )
    if expect_error:
        assert result.returncode != 0, result.stdout
        assert expect_error in (result.stderr + result.stdout), (
            result.stdout, result.stderr)
    else:
        assert result.returncode == 0, (result.stdout, result.stderr)
    return result


def minimal_page(key: str) -> dict:
    return {
        'key': key,
        'version': 1,
        'status': 'published',
        'name': 'Probe ' + key,
        'page': {
            'title': 'Probe',
            'tabs': [{'key': 'main', 'label': 'Main', 'view': 'probe.main',
                      'default': True}],
        },
        'views': {'probe.main': {'type': 'list'}},
    }


with tempfile.TemporaryDirectory(dir='/tmp/opencode') as tmp:
    base = Path(tmp)
    first = base / 'first'
    second = base / 'second'
    first.mkdir()
    second.mkdir()
    (first / 'probe.yaml').write_text(
        yaml.safe_dump(minimal_page('probe.one'), sort_keys=False),
        encoding='utf-8')
    override = probe_pages([first])
    assert 'PAGES=probe.one' in override.stdout, override.stdout
    assert 'FILES=1' in override.stdout, override.stdout
    print('OK explicit QF_PAGES_DIR overrides pack manifest pages')

    (second / 'probe_duplicate.yaml').write_text(
        yaml.safe_dump(minimal_page('probe.one'), sort_keys=False),
        encoding='utf-8')
    probe_pages([first, second], expect_error='Duplicate page key')
    print('OK duplicate page keys across active directories fail closed')

    third = base / 'third'
    third.mkdir()
    (third / 'probe.yaml').write_text(
        yaml.safe_dump(minimal_page('probe.two'), sort_keys=False),
        encoding='utf-8')
    probe_pages([first, third], expect_error='Duplicate page filename')
    print('OK duplicate page filenames across active directories fail closed')


# Core-only seeded HTTP smoke: generic pages work, no healthcare seed data,
# and a non-admin role lands on an accessible generic page without a loop.
def probe_seeded_http(packs: str) -> dict:
    db = Path(tempfile.gettempdir()) / f'qf-pack-seeded-{packs.replace(",", "-")}.db'
    for suffix in ('', '-wal', '-shm'):
        Path(str(db) + suffix).unlink(missing_ok=True)
    env = os.environ.copy()
    env['DATABASE_URL'] = f'sqlite:///{db}'
    env['QF_PACKS'] = packs
    env['QF_AUTO_MIGRATE'] = '0'
    for key in ('QF_PAGES_DIR', 'QF_DB_DIR', 'QF_DB_MANIFEST', 'QF_APP_DIR',
                'QF_SEED_PROFILE'):
        env.pop(key, None)
    reset = subprocess.run(
        [sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=180,
    )
    if reset.returncode != 0:
        print(reset.stdout)
        print(reset.stderr)
        raise SystemExit(f'reset-db failed for QF_PACKS={packs!r}')
    script = (
        "import json\n"
        "from app import app\n"
        "from hms.extensions import db\n"
        "from hms.models import (MenuItem, MetaTable, Module, QrokflowPage,\n"
        "                        QuickAction, Role, User)\n"
        "from werkzeug.security import generate_password_hash\n"
        "app.config['WTF_CSRF_ENABLED'] = False\n"
        "with app.app_context():\n"
        "    role = Role.query.filter_by(name='User').one()\n"
        "    if not User.query.filter_by(username='plain').first():\n"
        "        db.session.add(User(username='plain', email='plain@x.local',\n"
        "            password_hash=generate_password_hash('plain123'),\n"
        "            first_name='Plain', last_name='User', role_id=role.id,\n"
        "            active=True))\n"
        "        db.session.commit()\n"
        "    payload = {\n"
        "        'pages': sorted(p.key for p in QrokflowPage.query.all()),\n"
        "        'roles': sorted(r.name for r in Role.query.all()),\n"
        "        'users': sorted(u.username for u in User.query.all()),\n"
        "        'modules': sorted(m.name for m in Module.query.all()),\n"
        "        'menu': sorted(m.name for m in MenuItem.query.all()),\n"
        "        'quick': sorted(q.name for q in QuickAction.query.all()),\n"
        "        'meta_tables': MetaTable.query.count(),\n"
        "    }\n"
        "client = app.test_client()\n"
        "admin = client.post('/auth/login', data={'username': 'admin',\n"
        "    'password': 'admin123'}, follow_redirects=False)\n"
        "payload['admin_landing'] = admin.headers.get('Location')\n"
        "payload['root_status'] = client.get('/').status_code\n"
        "payload['admin_page'] = client.get('/q/admin.qf_pages').status_code\n"
        "plain = app.test_client()\n"
        "login = plain.post('/auth/login', data={'username': 'plain',\n"
        "    'password': 'plain123'}, follow_redirects=False)\n"
        "landing = login.headers.get('Location')\n"
        "seen = []\n"
        "status = login.status_code\n"
        "while landing and status in (301, 302, 303, 307, 308) and len(seen) < 5:\n"
        "    seen.append(landing)\n"
        "    response = plain.get(landing, follow_redirects=False)\n"
        "    status = response.status_code\n"
        "    landing = response.headers.get('Location')\n"
        "payload['plain_chain'] = seen\n"
        "payload['plain_status'] = status\n"
        "print('QF_SEED_HTTP=' + json.dumps(payload))\n"
    )
    probe = subprocess.run(
        [sys.executable, '-c', script], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=180,
    )
    if probe.returncode != 0:
        print(probe.stdout)
        print(probe.stderr)
        raise SystemExit(f'seeded HTTP probe failed for QF_PACKS={packs!r}')
    for line in probe.stdout.splitlines():
        if line.startswith('QF_SEED_HTTP='):
            return json.loads(line.split('=', 1)[1])
    raise SystemExit(f'seeded HTTP probe produced no payload for {packs!r}')


seeded = probe_seeded_http('core_platform')
assert set(seeded['pages']) == CORE_KEYS, seeded['pages']
assert 'Doctor' not in seeded['roles'] and 'User' in seeded['roles'], seeded['roles']
assert seeded['users'] == ['admin', 'plain'], seeded['users']
assert 'patient_management' not in seeded['modules'], seeded['modules']
assert not ({'patients', 'clinical', 'financial', 'reports'} & set(seeded['menu']))
assert 'new_patient' not in seeded['quick'], seeded['quick']
assert seeded['meta_tables'] == 0, seeded['meta_tables']
assert seeded['admin_landing'] == '/q/admin.qf_pages', seeded['admin_landing']
assert seeded['root_status'] == 200 and seeded['admin_page'] == 200, seeded
assert seeded['plain_status'] == 200, seeded
print('OK core_platform seeds and serves generic pages only (no redirect loop)')

print('QF PACK BOUNDARY PASSED')
