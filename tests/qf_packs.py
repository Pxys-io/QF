"""Pack system tests: connector boundary, installable module packs and pack-page split.

The QF core must boot without any vertical pack. The connector/pack-page gate
runs isolated subprocesses against fresh SQLite databases:

* ``QF_PACKS=``                     -> no packs; healthcare absent
* ``QF_PACKS=core_platform``        -> generic admin pages only, no healthcare
                                       pages/navigation/permissions/connectors
* ``QF_PACKS=core_platform,healthcare`` -> all 43 pages + healthcare nav,
                                       permissions and connectors restored
* explicit ``QF_PAGES_DIR`` overrides pack discovery (standalone projects)
* duplicate page keys and filenames across active directories fail closed

Run with the project virtualenv::

    .venv/bin/python tests/qf_packs.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(ROOT))

# Load qf_packs directly to avoid importing hms.__init__ (which needs flask).
import importlib.util, types
_spec = importlib.util.spec_from_file_location(
    'qf_packs', ROOT / 'hms' / 'services' / 'qf_packs.py')
qf_packs = importlib.util.module_from_spec(_spec)
assert _spec and _spec.loader
sys.modules['qf_packs'] = qf_packs
_spec.loader.exec_module(qf_packs)


def ok(name: str) -> None:
    print(f'OK {name}')


# ---------------------------------------------------------------------------
# 1) Existing connector-pack boundary (must remain green)
# ---------------------------------------------------------------------------
try:
    import flask  # noqa: F401
    _HAS_FLASK = True
except Exception:
    _HAS_FLASK = False

if not _HAS_FLASK:
    print('SKIP connector boundary probe (flask not installed in this python)')
else:
    PROBE = (
        "from app import app\n"
        "from hms.services.qf_domain import resolve\n"
        "print('chat', resolve('domain.clinical', 'command', 'chat.message.send') is not None)\n"
        "print('profile', resolve('domain.clinical', 'command', 'patient.profile.save') is not None)\n"
    )

    def run_probe(packs: str) -> dict[str, bool]:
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

    core = run_probe('')
    health = run_probe('core_platform,healthcare')
    assert core.get('chat') is False, 'core must not register healthcare chat'
    assert core.get('profile') is False, 'core must not register healthcare profile'
    assert health.get('chat') is True, 'healthcare pack must register chat'
    assert health.get('profile') is True, 'healthcare pack must register profile'
    ok('core boots without the healthcare pack')
    ok('core_platform+healthcare packs register their connectors on demand')


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def mk_pack(tmp: Path, name: str, version: str = '1.0.0', *, deps=None, extra_files=None,
            qf='>=1.0,<2.0', body: str | None = None) -> Path:
    p = tmp / name
    (p / 'qf').mkdir(parents=True, exist_ok=True)
    manifest = {
        'name': name,
        'version': version,
        'qf': qf,
        'description': f'{name} test pack',
        'dependencies': deps or {},
    }
    (p / 'qf' / 'pack.yaml').write_text(json.dumps(manifest), encoding='utf-8')
    # simple python connector payload
    pkg = p / 'packs' / name / 'connectors'
    pkg.mkdir(parents=True, exist_ok=True)
    (p / 'packs' / name / '__init__.py').write_text('', encoding='utf-8')
    (pkg / '__init__.py').write_text(body or 'def register():\n    return None\n', encoding='utf-8')
    for rel, content in (extra_files or {}).items():
        fp = p / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding='utf-8')
    return p


def mk_project(tmp: Path, name: str = 'proj') -> Path:
    root = tmp / name
    (root / 'packs').mkdir(parents=True, exist_ok=True)
    (root / 'qf').mkdir(parents=True, exist_ok=True)
    (root / 'pages').mkdir(parents=True, exist_ok=True)
    return root


# ---------------------------------------------------------------------------
# 2) Manifest validation + local install + lockfile
# ---------------------------------------------------------------------------
with tempfile.TemporaryDirectory(prefix='qfpack-') as td:
    tmp = Path(td)
    src = mk_pack(tmp, 'alpha', '1.0.0')
    project = mk_project(tmp)

    v = qf_packs.validate_pack(src)
    assert v['ok'], v
    ok('validate_pack accepts valid local pack')

    r = qf_packs.install_pack(src, root=project)
    assert r['ok']
    assert r['name'] == 'alpha'
    assert (project / 'packs' / 'alpha' / 'connectors' / '__init__.py').exists()
    assert (project / 'qf' / 'packs.lock.yaml').exists()
    lock = qf_packs.read_lockfile(project)
    assert 'alpha' in lock['packs']
    assert lock['packs']['alpha']['version'] == '1.0.0'
    ok('install from local path writes lockfile and serves/installable files')

    # lockfile deterministic
    lock2 = qf_packs.build_lockfile(project)
    assert list(lock2['packs'].keys()) == ['alpha']
    ok('lockfile rebuild reproduces exact pack set')

    # reinstall same version is idempotent
    r2 = qf_packs.install_pack(src, root=project)
    assert r2['ok']
    ok('reinstall same version is idempotent')


# ---------------------------------------------------------------------------
# 3) Dependency resolution + conflict + no partial mutation
# ---------------------------------------------------------------------------
with tempfile.TemporaryDirectory(prefix='qfpack-') as td:
    tmp = Path(td)
    base = mk_pack(tmp / 'src', 'base', '1.0.0')
    dep = mk_pack(tmp / 'src', 'dep', '1.0.0', deps={'base': '>=1.0.0,<2.0.0'})
    bad = mk_pack(tmp / 'src', 'bad', '1.0.0', deps={'missing': '>=1.0.0'})
    incompat = mk_pack(tmp / 'src', 'incompat', '1.0.0', qf='>=9.0,<10.0')
    project = mk_project(tmp)

    # install dep pulls base via local registry dir
    reg = qf_packs.LocalDirectoryRegistry(tmp / 'src')
    r = qf_packs.install_pack(dep, root=project, registries=[reg])
    assert set(r['installed']) == {'base', 'dep'}
    lock = qf_packs.read_lockfile(project)
    assert set(lock['packs'].keys()) == {'base', 'dep'}
    ok('dependency resolver installs transitive deps deterministically')

    # missing dep fails clearly and no partial mutation
    project2 = mk_project(tmp, 'proj2')
    try:
        qf_packs.install_pack(bad, root=project2, registries=[qf_packs.LocalDirectoryRegistry(tmp / 'src')])
        raise SystemExit('missing dep should fail')
    except qf_packs.PackError as exc:
        assert 'missing' in str(exc)
    assert not (project2 / 'packs' / 'bad').exists()
    assert not (project2 / 'qf' / 'packs.lock.yaml').exists() or qf_packs.read_lockfile(project2)['packs'] == {}
    ok('missing dependency fails clearly with no partial mutation')

    # incompatible qf fails
    project3 = mk_project(tmp, 'proj3')
    try:
        qf_packs.install_pack(incompat, root=project3)
        raise SystemExit('incompat should fail')
    except qf_packs.PackError as exc:
        assert 'incompatible' in str(exc).lower() or 'requires QF' in str(exc)
    assert not (project3 / 'packs' / 'incompat').exists()
    ok('incompatible qf version is rejected with no partial mutation')

    # cannot remove required dep
    try:
        qf_packs.uninstall_pack(project, 'base')
        raise SystemExit('removing required dep should fail')
    except qf_packs.PackError as exc:
        assert 'required by' in str(exc)
    assert (project / 'packs' / 'base').exists()
    ok('removing required pack fails with clear error')

    # uninstall dependent then base works
    qf_packs.uninstall_pack(project, 'dep')
    assert not (project / 'packs' / 'dep').exists()
    qf_packs.uninstall_pack(project, 'base')
    assert not (project / 'packs' / 'base').exists()
    lock = qf_packs.read_lockfile(project)
    assert lock['packs'] == {}
    ok('uninstall removes pack and lock entry when safe')


# ---------------------------------------------------------------------------
# 4) Export/import round-trip + signing key enforcement (FSO 2)
# ---------------------------------------------------------------------------
with tempfile.TemporaryDirectory(prefix='qfpack-') as td:
    tmp = Path(td)
    src = mk_pack(tmp / 'src', 'signedpack', '1.2.3')
    archive = tmp / 'signedpack-1.2.3.zip'
    qf_packs.export_pack(src, out=archive, fmt='zip', signing_key='top-secret-key')
    assert archive.exists()
    ok('export_pack creates archive')

    # install without key is ok when no key configured
    project = mk_project(tmp)
    qf_packs.install_pack(archive, root=project)
    assert (project / 'packs' / 'signedpack').exists()
    ok('unsigned install works when no signing key configured')

    # with key configured, archive missing signature is rejected
    unsigned = tmp / 'unsigned.zip'
    qf_packs.export_pack(src, out=unsigned, fmt='zip', signing_key=None)
    project2 = mk_project(tmp, 'proj2')
    try:
        qf_packs.install_pack(unsigned, root=project2, signing_key='top-secret-key')
        raise SystemExit('unsigned archive should fail when key configured')
    except qf_packs.PackError as exc:
        assert 'signature' in str(exc).lower()
    assert not (project2 / 'packs' / 'signedpack').exists()
    ok('signing key rejects unsigned archive on install')

    # signed archive passes with key
    project3 = mk_project(tmp, 'proj3')
    qf_packs.install_pack(archive, root=project3, signing_key='top-secret-key')
    assert (project3 / 'packs' / 'signedpack').exists()
    ok('signed archive installs when key configured')

    # local directory also requires signature when key configured (FSO 2)
    project4 = mk_project(tmp, 'proj4')
    try:
        qf_packs.install_pack(src, root=project4, signing_key='top-secret-key')
        raise SystemExit('unsigned dir should fail when key configured')
    except qf_packs.PackError as exc:
        assert 'signature' in str(exc).lower()
    assert not (project4 / 'packs' / 'signedpack').exists()
    ok('local directory install requires signature when key configured')

    # export/import round-trip with signature
    exported = tmp / 'roundtrip.zip'
    qf_packs.export_pack(project3 / 'packs' / 'signedpack', out=exported, fmt='zip', signing_key='top-secret-key')
    project5 = mk_project(tmp, 'proj5')
    qf_packs.install_pack(exported, root=project5, signing_key='top-secret-key')
    assert (project5 / 'packs' / 'signedpack' / 'qf' / 'pack.yaml').exists()
    ok('pack export/import round-trips')


# ---------------------------------------------------------------------------
# 5) Upgrade
# ---------------------------------------------------------------------------
with tempfile.TemporaryDirectory(prefix='qfpack-') as td:
    tmp = Path(td)
    v1 = mk_pack(tmp / 'src', 'up', '1.0.0')
    v2 = mk_pack(tmp / 'src2', 'up', '1.1.0')
    project = mk_project(tmp)
    qf_packs.install_pack(v1, root=project)
    res = qf_packs.upgrade_pack(v2, root=project)
    assert res['upgraded_from'] == '1.0.0'
    lock = qf_packs.read_lockfile(project)
    assert lock['packs']['up']['version'] == '1.1.0'
    ok('upgrade replaces installed version and updates lockfile')


# ---------------------------------------------------------------------------
# 6) FSO 1: lockfile path traversal / unsafe entries rejected
# ---------------------------------------------------------------------------
with tempfile.TemporaryDirectory(prefix='qfpack-') as td:
    tmp = Path(td)
    project = mk_project(tmp)
    victim = tmp / 'victim.txt'
    victim.write_text('secret', encoding='utf-8')

    # craft malicious lockfile
    bad_lock = {
        'version': 1,
        'generated_by': 'evil',
        'packs': {
            'evil': {
                'name': 'evil',
                'version': '1.0.0',
                'qf': '>=1.0,<2.0',
                'source': 'x',
                'sha256': None,
                'signature': None,
                'dependencies': {},
                'files': [f'pages/../{victim.name}'],
                'overridden_files': [],
                'owned_tables': [],
                'connector_dir': None,
                'assets_dir': None,
                'enabled': True,
            }
        }
    }
    (project / 'qf' / 'packs.lock.yaml').write_text(json.dumps(bad_lock), encoding='utf-8')
    try:
        qf_packs.read_lockfile(project)
        raise SystemExit('malicious lockfile should be rejected')
    except qf_packs.PackError as exc:
        assert 'traversal' in str(exc).lower() or 'unsafe' in str(exc).lower() or 'escape' in str(exc).lower()
    assert victim.exists(), 'victim file must not be deleted by read'
    ok('read_lockfile rejects path traversal entries')

    # even if somehow a bad entry was passed to removal, safe join blocks it
    try:
        qf_packs._remove_pack_contributions(project, bad_lock['packs']['evil'])
        raise SystemExit('unsafe removal should fail')
    except qf_packs.PackError:
        pass
    assert victim.exists(), 'victim file must survive unsafe removal attempt'
    ok('removal refuses lockfile-derived traversal paths')

    # invalid table names rejected
    bad_tables = dict(bad_lock['packs']['evil'])
    bad_tables['files'] = []
    bad_tables['owned_tables'] = ['users; DROP TABLE patients; --']
    try:
        qf_packs._normalize_lock_entry('evil', bad_tables)
        raise SystemExit('bad table name should fail')
    except qf_packs.PackError:
        pass
    ok('lockfile owned_tables rejects unsafe identifiers')


# ---------------------------------------------------------------------------
# 7) FSO 3: actual manifest revalidated after fetch/materialization
# ---------------------------------------------------------------------------
with tempfile.TemporaryDirectory(prefix='qfpack-') as td:
    tmp = Path(td)
    # Create a pack whose actual manifest declares an extra dependency not in plan metadata.
    real = mk_pack(tmp / 'src', 'real', '1.0.0', deps={'sneaky': '>=1.0.0'})
    # Registry lies: says no deps.
    lying_manifest = dict(json.loads((real / 'qf' / 'pack.yaml').read_text()))
    lying_manifest['dependencies'] = {}
    candidate = qf_packs.PackCandidate(
        name='real', version='1.0.0', source=str(real),
        manifest=lying_manifest, registry='test', trusted_metadata=True,
    )

    class LyingRegistry(qf_packs.PackRegistry):
        name = 'test'
        def list_packs(self):
            return [candidate]
        def fetch(self, cand, dest, *, signing_key=None):
            return qf_packs._stage_dir_pack(Path(cand.source), dest, signing_key=signing_key)

    project = mk_project(tmp)
    try:
        qf_packs.install_pack('real', root=project, registries=[LyingRegistry()])
        raise SystemExit('lying registry metadata should not be trusted')
    except qf_packs.PackError as exc:
        msg = str(exc).lower()
        assert 'dependency' in msg or 'mismatch' in msg or 'sneaky' in msg
    assert not (project / 'packs' / 'real').exists()
    lock = qf_packs.read_lockfile(project)
    assert lock['packs'] == {}
    ok('actual manifest deps revalidated after fetch (no blind trust in registry metadata)')

    # Also name mismatch is rejected
    mismatch = mk_pack(tmp / 'src2', 'other', '1.0.0')
    cand2 = qf_packs.PackCandidate(
        name='real', version='1.0.0', source=str(mismatch),
        manifest={'name': 'real', 'version': '1.0.0', 'qf': '>=1.0,<2.0', 'dependencies': {},
                  'tables': [], 'relations': [], 'pages': [], 'queries': [], 'commands': [],
                  'services': [], 'seeds': [], 'migrations': [], 'permissions': [],
                  'connectors': [], 'assets': [], 'metadata': {}, 'description': ''},
        registry='test2', trusted_metadata=True,
    )
    class BadRegistry(qf_packs.PackRegistry):
        name = 'test2'
        def list_packs(self):
            return [cand2]
        def fetch(self, cand, dest, *, signing_key=None):
            return qf_packs._stage_dir_pack(Path(cand.source), dest, signing_key=signing_key)
    project2 = mk_project(tmp, 'proj2')
    try:
        qf_packs.install_pack('real', root=project2, registries=[BadRegistry()])
        raise SystemExit('name mismatch should fail')
    except qf_packs.PackError as exc:
        assert 'name' in str(exc).lower() or 'match' in str(exc).lower()
    ok('actual manifest name mismatch rejected')


# ---------------------------------------------------------------------------
# 8) Builder signing key enforcement (FSO 2) - route-level
# ---------------------------------------------------------------------------
with tempfile.TemporaryDirectory(prefix='qfpack-') as td:
    tmp = Path(td)
    src = mk_pack(tmp / 'src', 'webpack', '1.0.0')
    unsigned = tmp / 'webpack.zip'
    qf_packs.export_pack(src, out=unsigned, fmt='zip', signing_key=None)
    signed = tmp / 'webpack-signed.zip'
    qf_packs.export_pack(src, out=signed, fmt='zip', signing_key='top-secret-key')

    # simulate builder routes by calling service the same way builder does
    project = mk_project(tmp)
    # import with key must reject unsigned
    try:
        qf_packs.install_pack(unsigned, root=project, signing_key='top-secret-key')
        raise SystemExit('builder import path should reject unsigned when key configured')
    except qf_packs.PackError as exc:
        assert 'signature' in str(exc).lower()
    # install with key must reject unsigned
    try:
        qf_packs.install_pack(unsigned, root=project, signing_key='top-secret-key')
        raise SystemExit('builder install path should reject unsigned when key configured')
    except qf_packs.PackError:
        pass
    # upgrade path: first install signed, then try unsigned upgrade
    qf_packs.install_pack(signed, root=project, signing_key='top-secret-key')
    v2 = mk_pack(tmp / 'src2', 'webpack', '1.1.0')
    unsigned2 = tmp / 'webpack2.zip'
    qf_packs.export_pack(v2, out=unsigned2, fmt='zip', signing_key=None)
    try:
        qf_packs.upgrade_pack(unsigned2, root=project, signing_key='top-secret-key')
        raise SystemExit('builder upgrade path should reject unsigned when key configured')
    except qf_packs.PackError as exc:
        assert 'signature' in str(exc).lower()
    # version unchanged after failed upgrade
    lock = qf_packs.read_lockfile(project)
    assert lock['packs']['webpack']['version'] == '1.0.0'
    ok('builder install/upgrade/import paths reject unsigned archives when signing key configured')


# ---------------------------------------------------------------------------
# 9) Disable/enable
# ---------------------------------------------------------------------------
with tempfile.TemporaryDirectory(prefix='qfpack-') as td:
    tmp = Path(td)
    src = mk_pack(tmp / 'src', 'toggle', '1.0.0')
    project = mk_project(tmp)
    qf_packs.install_pack(src, root=project)
    assert (project / 'packs' / 'toggle').exists()
    qf_packs.disable_pack(project, 'toggle')
    lock = qf_packs.read_lockfile(project)
    assert lock['packs']['toggle']['enabled'] is False
    ok('disable_pack marks pack disabled')
    qf_packs.enable_pack(project, 'toggle')
    lock = qf_packs.read_lockfile(project)
    assert lock['packs']['toggle']['enabled'] is True
    ok('enable_pack restores pack')


print('QF PACKS PASSED')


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
SYSTEM_SEARCH_KEYS = {'system.search'}
ALL_KEYS = CORE_KEYS | HEALTH_KEYS | SYSTEM_SEARCH_KEYS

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
assert health['page_count'] == 43, health['page_count']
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
print('OK core_platform+healthcare restores all 43 pages, nav and connectors')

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
