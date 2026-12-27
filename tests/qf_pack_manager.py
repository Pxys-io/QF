"""Installable pack manager acceptance tests (issue #4 / 5.2).

Covers:
* multi-pack discovery and manifest validation
* transitive dependency resolution, deterministic lockfile, conflict/no-mutation
* install from local path, archive, file:// and HTTP URLs
* migrations, seeds and page serving from a freshly installed pack
* export/import round-trip, signed checksum, tamper and archive traversal safety
* atomic upgrade rollback, in-place source upgrade, downgrade refusal
* safe uninstall/disable (dependents, page refs, data/keep_data, runtime effect)
* CLI commands and the standalone builder pack UI

Run from the repository root:
    .venv/bin/python tests/qf_pack_manager.py
"""
from __future__ import annotations

import http.server
import os
import re
import shutil
import socketserver
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import zipfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hms.services import qf_packs  # noqa: E402
from hms.services.qf_packs import (  # noqa: E402
    PackArchiveError, PackConflictError, PackDependencyError,
    PackError, PackInUseError, PackIntegrityError, PackManifestError,
    PackNotFoundError,
)

Path('/tmp/opencode').mkdir(parents=True, exist_ok=True)
TEMP = Path(tempfile.mkdtemp(prefix='qf-pack-manager-', dir='/tmp/opencode'))
PY = sys.executable


def expect(exc_type, fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except exc_type as exc:
        return exc
    except Exception as exc:  # pragma: no cover - diagnostic
        raise AssertionError(
            f'expected {exc_type.__name__}, got {type(exc).__name__}: {exc}') from exc
    raise AssertionError(f'expected {exc_type.__name__} to be raised')


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------

def write_pack(parent: Path, name: str, version: str = '1.0.0', *,
               deps: dict | None = None, compat: str = '>=1.1.0 <2.0.0',
               tables: bool = True, table_name: str = 'widgets',
               migration: str | None = None, seed: str | None = None,
               page_key: str | None = None, query_name: str | None = None,
               extra_files: dict | None = None, direct: bool = False) -> Path:
    pack = parent if direct else parent / name
    (pack / 'qf').mkdir(parents=True, exist_ok=True)
    manifest = {
        'name': name,
        'version': version,
        'description': f'{name} fixture pack',
        'compat': {'qf': compat},
        'dependencies': deps or {},
    }
    if tables:
        (pack / 'db' / 'tables').mkdir(parents=True, exist_ok=True)
        (pack / 'db' / 'tables' / f'{table_name}.yaml').write_text(
            yaml.safe_dump({
                'version': 1,
                'tables': {
                    table_name: {
                        'columns': {
                            'id': {'type': 'integer', 'primary_key': True,
                                   'autoincrement': True},
                            'name': {'type': 'string(80)', 'nullable': False},
                        },
                    },
                },
            }), encoding='utf-8')
        manifest['tables'] = [f'db/tables/{table_name}.yaml']
    if page_key:
        (pack / 'pages').mkdir(parents=True, exist_ok=True)
        page = {
            'key': page_key, 'version': 1, 'status': 'published',
            'name': f'{name} page',
            'page': {'title': name, 'tabs': []},
            'views': {}, 'queries': {},
        }
        if query_name:
            page['queries'][query_name] = {
                'permission': 'view_dashboard',
                'model': 'User',
                'rows': {'id': 'id', 'username': 'username'},
            }
            manifest['queries'] = [query_name]
        (pack / 'pages' / f'{name}.yaml').write_text(
            yaml.safe_dump(page), encoding='utf-8')
        manifest['pages'] = [f'pages/{name}.yaml']
    if migration:
        (pack / 'db' / 'migrations').mkdir(parents=True, exist_ok=True)
        (pack / 'db' / 'migrations' / '0001-init.yaml').write_text(
            migration, encoding='utf-8')
        manifest['migrations'] = ['db/migrations/0001-init.yaml']
    if seed:
        (pack / 'db' / 'seeds').mkdir(parents=True, exist_ok=True)
        (pack / 'db' / 'seeds' / '0001-seed.yaml').write_text(
            seed, encoding='utf-8')
        manifest['seeds'] = ['db/seeds/0001-seed.yaml']
    for rel, content in (extra_files or {}).items():
        path = pack / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
    (pack / 'qf' / 'pack.yaml').write_text(
        yaml.safe_dump(manifest, sort_keys=False), encoding='utf-8')
    return pack


def run_cli(*args, env=None, check=False):
    full_env = {**os.environ, 'QF_AUTO_MIGRATE': '0', **(env or {})}
    return subprocess.run(
        [PY, str(ROOT / 'manage.py'), *args], cwd=ROOT, env=full_env,
        capture_output=True, text=True, timeout=180, check=check)


# ---------------------------------------------------------------------------
# 1. Discovery, manifests, semver, checksums
# ---------------------------------------------------------------------------
assert qf_packs.discover_packs(ROOT / 'packs') == [
    'core_platform', 'healthcare', 'warehouse_erp']
expect(PackNotFoundError, qf_packs.load_manifest_file, ROOT / 'packs')
assert qf_packs.load_manifest_file(ROOT / 'packs' / 'healthcare')['name'] == 'healthcare'
assert qf_packs.load_manifest_file(
    ROOT / 'packs' / 'healthcare' / 'qf' / 'pack.yaml')['version'] == '1.0.0'
for pack in ('core_platform', 'healthcare', 'warehouse_erp'):
    info = qf_packs.load_pack_info(ROOT / 'packs' / pack)
    assert info.tables and info.pages, (pack, info.tables, info.pages)
    errors = qf_packs.validate_manifest(info)
    assert not errors, (pack, errors)
assert not qf_packs.validate_manifest(
    qf_packs.load_pack_info(ROOT / 'examples' / 'warehouse_erp'))
# Shipped packs now bundle their declared tables/pages/migrations/seeds.
shipped_root = TEMP / 'shipped-root'
shipped_root.mkdir()
shipped_result = qf_packs.install_pack(
    ROOT / 'packs' / 'healthcare', root=shipped_root,
    database_url=f'sqlite:///{shipped_root}/app.db')
assert shipped_result['installed'] == ['core_platform', 'healthcare']
for pack_name in ('core_platform', 'healthcare'):
    installed_pack = shipped_root / 'packs' / pack_name
    assert (installed_pack / 'pages').is_dir() and any((installed_pack / 'pages').glob('*.yaml'))
    assert (installed_pack / 'db' / 'tables').is_dir()
    assert shipped_result['migrations'].get(pack_name), shipped_result
    assert shipped_result['seeds'].get(pack_name), shipped_result
assert qf_packs.enabled_pack_page_dirs(shipped_root)
shipped_zip = qf_packs.export_pack(ROOT / 'packs' / 'healthcare',
                                   TEMP / 'healthcare-export.zip')
with zipfile.ZipFile(shipped_zip) as zf:
    names = zf.namelist()
assert any('/pages/' in name for name in names), names[:10]
assert any('/db/tables/' in name for name in names), names[:10]
conn = sqlite3.connect(shipped_root / 'app.db')
assert conn.execute(
    "SELECT value FROM system_settings WHERE key='qf_pack_healthcare_version'"
).fetchone() == ('1.0.0',)
assert conn.execute(
    "SELECT name FROM sqlite_master WHERE name='patients'").fetchone()
conn.close()
print('OK multi-pack discovery, shipped manifests and self-contained assets')

assert qf_packs.satisfies('1.5.0', '>=1.4.0 <2.0.0')
assert not qf_packs.satisfies('2.0.0', '^1.2.0')
assert qf_packs.satisfies('1.2.9', '~1.2.3')
assert not qf_packs.satisfies('1.3.0', '~1.2.3')
assert qf_packs.satisfies('1.9.0', '1.x')
assert not qf_packs.satisfies('2.0.0', '1.x')
assert qf_packs.satisfies('0.2.9', '^0.2.3')
assert not qf_packs.satisfies('0.3.0', '^0.2.3')
assert qf_packs.satisfies('1.0.0', '>=1.0.0 <2.0.0 || >=3.0.0')
with tempfile.TemporaryDirectory(dir=TEMP) as tmp:
    bad = Path(tmp) / 'bad'
    (bad / 'qf').mkdir(parents=True)
    (bad / 'qf' / 'pack.yaml').write_text(
        'name: ".."\nversion: 1.0.0\n', encoding='utf-8')
    expect(PackManifestError, qf_packs.load_pack_info, bad)
    (bad / 'qf' / 'pack.yaml').write_text(
        'name: bad\nversion: 1.0.0\ncompat: ">=9.0.0"\n', encoding='utf-8')
    assert qf_packs.validate_manifest(qf_packs.load_pack_info(bad))
print('OK semver constraints and manifest rejection')

checksum_pack = TEMP / 'checksum_pack'
shutil.copytree(ROOT / 'packs' / 'warehouse_erp', checksum_pack)
before = qf_packs.checksum_dir(checksum_pack)
(checksum_pack / '__pycache__').mkdir()
(checksum_pack / '__pycache__' / 'x.pyc').write_bytes(b'cache')
(checksum_pack / 'junk.pyo').write_bytes(b'cache')
assert qf_packs.checksum_dir(checksum_pack) == before
assert '__pycache__' not in qf_packs.checksum_dir(checksum_pack)
print('OK checksum ignores bytecode caches')

# ---------------------------------------------------------------------------
# 2. Transitive dependency install, deterministic lock, conflicts
# ---------------------------------------------------------------------------
src = TEMP / 'src'
src.mkdir()
write_pack(src, 'core_platform', '1.0.0', tables=False)
write_pack(src, 'lib', '1.2.0', deps={'core_platform': '>=1.0.0 <2.0.0'})
write_pack(src, 'app', '2.0.0', deps={'lib': '^1.2.0'})
write_pack(src, 'future', '1.0.0', deps={'lib': '>=2.0.0'})
write_pack(src, 'orphan', '1.0.0', deps={'not_a_real_pack': '>=1.0.0'})

target = TEMP / 'target-deps'
target.mkdir()
result = qf_packs.install_pack(
    src / 'app', root=target,
    database_url=f'sqlite:///{target}/app.db')
assert result['installed'] == ['app', 'core_platform', 'lib'], result
lock = qf_packs.read_lockfile(target)
assert list(lock['packs']) == ['app', 'core_platform', 'lib']
assert all(entry['checksum'].startswith('sha256:') for entry in lock['packs'].values())
lock_bytes = (target / 'qf' / 'packs.lock.yaml').read_bytes()
qf_packs.lock_packs(target)
assert (target / 'qf' / 'packs.lock.yaml').read_bytes() == lock_bytes
# Partial scans and lock-only entries must never be dropped by pack-lock.
qf_packs.lock_packs(target, pack_dirs=[target / 'packs' / 'app'])
assert (target / 'qf' / 'packs.lock.yaml').read_bytes() == lock_bytes
ghost_lock = qf_packs.read_lockfile(target)
ghost_lock['packs']['ghost'] = dict(ghost_lock['packs']['lib'], name='ghost')
qf_packs.write_lockfile(target, ghost_lock)
qf_packs.lock_packs(target)
after_ghost = qf_packs.read_lockfile(target)['packs']
assert 'ghost' in after_ghost
for name_ in ('app', 'core_platform', 'lib'):
    assert after_ghost[name_]['checksum'] == lock['packs'][name_]['checksum']
qf_packs.write_lockfile(target, lock)
assert (target / 'qf' / 'packs.lock.yaml').read_bytes() == lock_bytes
rerun = qf_packs.install_pack(src / 'app', root=target,
                              database_url=f'sqlite:///{target}/app.db')
assert sorted(rerun.get('unchanged', [])) == ['app', 'core_platform', 'lib'], rerun
assert (target / 'qf' / 'packs.lock.yaml').read_bytes() == lock_bytes
print('OK transitive install and deterministic lockfile')

before_names = sorted(p.name for p in (target / 'packs').iterdir())
before_lock = (target / 'qf' / 'packs.lock.yaml').read_bytes()
expect(PackConflictError, qf_packs.install_pack, src / 'future',
       root=target, database_url=f'sqlite:///{target}/app.db')
expect(PackDependencyError, qf_packs.install_pack, src / 'orphan',
       root=target, database_url=f'sqlite:///{target}/app.db')
assert sorted(p.name for p in (target / 'packs').iterdir()) == before_names
assert (target / 'qf' / 'packs.lock.yaml').read_bytes() == before_lock
assert not [p for p in (target / 'packs').iterdir() if p.name.startswith('.')]
print('OK dependency conflicts fail clearly with no mutation')

# target=None resolves against cwd and still detects installed conflicts.
cwd_target = TEMP / 'cwd-target'
cwd_target.mkdir()
qf_packs.install_pack(src / 'lib', root=cwd_target,
                      database_url=f'sqlite:///{cwd_target}/app.db')
old_cwd = os.getcwd()
try:
    os.chdir(cwd_target)
    expect(PackConflictError, qf_packs.install_pack, src / 'future')
finally:
    os.chdir(old_cwd)
assert sorted(p.name for p in (cwd_target / 'packs').iterdir()) == [
    'core_platform', 'lib']
print('OK target=None honours cwd conflict checks')

# Fresh isolated missing dependency leaves no directory/lock behind.
fresh_fail = TEMP / 'fresh-fail'
fresh_fail.mkdir()
isolated = TEMP / 'isolated-source'
isolated.mkdir()
bad_dep = write_pack(isolated, 'needs_missing', '1.0.0',
                     deps={'definitely_missing': '>=1.0.0'})
expect(PackDependencyError, qf_packs.install_pack, bad_dep, root=fresh_fail,
       database_url=f'sqlite:///{fresh_fail}/app.db')
assert not (fresh_fail / 'packs').exists()
assert not (fresh_fail / 'qf' / 'packs.lock.yaml').exists()
print('OK missing dependency leaves no partial mutation')

# ---------------------------------------------------------------------------
# 3. Registry + lockfile reproduction
# ---------------------------------------------------------------------------
reg_dir = TEMP / 'registry'
for version in ('1.0.0', '1.3.0'):
    write_pack(reg_dir / 'solo' / version, 'solo', version, tables=False,
               direct=True)
registry = qf_packs.LocalRegistry(reg_dir)
assert registry.list_packs() == ['solo']
assert registry.versions('solo') == ['1.3.0', '1.0.0']
sync_root = TEMP / 'sync-root'
sync_root.mkdir()
res = qf_packs.install_pack('solo', root=sync_root, version='1.0.0',
                            registry=reg_dir,
                            database_url=f'sqlite:///{sync_root}/app.db')
assert qf_packs.read_lockfile(sync_root)['packs']['solo']['version'] == '1.0.0'
lock1 = (sync_root / 'qf' / 'packs.lock.yaml').read_bytes()
shutil.rmtree(sync_root / 'packs')
res = qf_packs.sync_from_lock(sync_root, registry=reg_dir)
assert res['installed'] == ['solo']
assert qf_packs.read_lockfile(sync_root)['packs']['solo']['version'] == '1.0.0'
assert (sync_root / 'packs' / 'solo' / 'qf' / 'pack.yaml').is_file()
assert (sync_root / 'qf' / 'packs.lock.yaml').read_bytes() == lock1
# Extra installed pack is removed by exact reproduction.
extra = write_pack(sync_root / 'packs', 'extra', '1.0.0', tables=False)
res = qf_packs.sync_from_lock(sync_root, registry=reg_dir)
assert res['removed'] == ['extra'] and res['installed'] == ['solo']
assert sorted(p.name for p in (sync_root / 'packs').iterdir()) == ['solo']
# Tampering is caught by validate and repaired by sync.
(sync_root / 'packs' / 'solo' / 'qf' / 'pack.yaml').write_text(
    (sync_root / 'packs' / 'solo' / 'qf' / 'pack.yaml').read_text()
    + '\n# tampered\n', encoding='utf-8')
validation = qf_packs.validate_pack('solo', root=sync_root)
assert not validation['ok'], validation
assert any('checksum' in error for error in validation['errors']), validation
qf_packs.sync_from_lock(sync_root, registry=reg_dir)
assert qf_packs.validate_pack('solo', root=sync_root)['ok']
print('OK registry resolution and lockfile exact reproduction')

# Bad locked checksum fails without overwriting installed contents.
lock = qf_packs.read_lockfile(sync_root)
lock['packs']['solo']['checksum'] = 'sha256:' + '0' * 64
qf_packs.write_lockfile(sync_root, lock)
(sync_root / 'packs' / 'solo' / 'marker.txt').write_text('keep-me')
expect(PackIntegrityError, qf_packs.sync_from_lock, sync_root, registry=reg_dir)
assert (sync_root / 'packs' / 'solo' / 'marker.txt').read_text() == 'keep-me'
print('OK lockfile checksum mismatch rejected atomically')
# Missing checksum in a lock entry is rejected (never silently repaired).
sync_lock_path = sync_root / 'qf' / 'packs.lock.yaml'
valid_lock_bytes = sync_lock_path.read_bytes()
sync_lock_data = yaml.safe_load(sync_lock_path.read_text())
sync_lock_data['packs']['solo'].pop('checksum', None)
sync_lock_path.write_text(yaml.safe_dump(sync_lock_data), encoding='utf-8')
expect(PackIntegrityError, qf_packs.read_lockfile, sync_root)
expect(PackIntegrityError, qf_packs.sync_from_lock, sync_root, registry=reg_dir)
sync_lock_path.write_bytes(valid_lock_bytes)
# A dependent pack requiring a newer registry version upgrades the old dep.
dep_app_source = TEMP / 'dep-app-source'
dep_app = write_pack(dep_app_source, 'solo_client', '1.0.0',
                     deps={'solo': '>=1.3.0'}, tables=False)
qf_packs.install_pack(dep_app, root=sync_root, registry=reg_dir,
                      database_url=f'sqlite:///{sync_root}/app.db')
assert qf_packs.read_lockfile(sync_root)['packs']['solo']['version'] == '1.3.0'
# CLI --version selects the requested exact version.
version_root = TEMP / 'version-root'
version_root.mkdir()
version_cli = run_cli('pack-install', 'solo', '--registry', str(reg_dir),
                      '--version', '1.0.0', '--root', str(version_root),
                      '--database-url', f'sqlite:///{version_root}/app.db')
assert version_cli.returncode == 0, version_cli.stderr
assert qf_packs.read_lockfile(version_root)['packs']['solo']['version'] == '1.0.0'
print('OK lock metadata validation, registry dependency upgrade and --version')

# ---------------------------------------------------------------------------
# 4. Export/import round-trip, signatures and archive safety
# ---------------------------------------------------------------------------
archive_root = TEMP / 'archives'
archive_root.mkdir()
zip_path = qf_packs.export_pack(ROOT / 'packs' / 'warehouse_erp',
                                archive_root / 'warehouse.zip')
with zipfile.ZipFile(zip_path) as zf:
    names = zf.namelist()
    assert '.qf-pack/pack-metadata.json' in names
    assert not any('__pycache__' in name or name.endswith('.pyc') for name in names)
zip_before = zip_path.read_bytes()
zip_again = qf_packs.export_pack(ROOT / 'packs' / 'warehouse_erp',
                                 archive_root / 'warehouse2.zip')
assert zip_again.read_bytes() == zip_before
tar_path = qf_packs.export_pack(ROOT / 'packs' / 'warehouse_erp',
                                archive_root / 'warehouse.tar.gz',
                                signing_key='test-key')
import_root = TEMP / 'import-root'
import_root.mkdir()
result = qf_packs.install_pack(
    zip_path, root=import_root,
    database_url=f'sqlite:///{import_root}/app.db')
assert result['installed'] == ['core_platform', 'warehouse_erp'], result
assert qf_packs.read_lockfile(import_root)['packs']['warehouse_erp']['checksum'] == \
    qf_packs.checksum_dir(ROOT / 'packs' / 'warehouse_erp')
conn = sqlite3.connect(import_root / 'app.db')
columns = [row[1] for row in conn.execute('PRAGMA table_info(items)')]
assert 'reorder_note' in columns, columns
assert conn.execute('SELECT COUNT(*) FROM item_categories').fetchone()[0] == 3
conn.close()
# Reinstall is idempotent (seed rows are not duplicated).
again = qf_packs.install_pack(
    zip_path, root=import_root,
    database_url=f'sqlite:///{import_root}/app.db')
assert 'warehouse_erp' in again.get('unchanged', []), again
conn = sqlite3.connect(import_root / 'app.db')
assert conn.execute('SELECT COUNT(*) FROM item_categories').fetchone()[0] == 3
conn.close()
# file:// URL install.
file_root = TEMP / 'file-url-root'
file_root.mkdir()
qf_packs.install_pack(f'file://{zip_path}', root=file_root,
                      database_url=f'sqlite:///{file_root}/app.db')
assert (file_root / 'packs' / 'warehouse_erp').is_dir()
# HTTP URL install with a local server.
http_root = TEMP / 'http-root'
http_root.mkdir()


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


handler = lambda *a, **kw: QuietHandler(*a, directory=str(archive_root), **kw)
with socketserver.TCPServer(('127.0.0.1', 0), handler) as server:
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        qf_packs.install_pack(
            f'http://127.0.0.1:{port}/warehouse.zip', root=http_root,
            database_url=f'sqlite:///{http_root}/app.db')
    finally:
        server.shutdown()
assert (http_root / 'packs' / 'warehouse_erp').is_dir()
print('OK export/import round-trip (zip/tar, file://, http://)')

# Signed archive verification.
signed_root = TEMP / 'signed-root'
signed_root.mkdir()
expect(PackIntegrityError, qf_packs.install_pack, tar_path,
       root=signed_root, database_url=f'sqlite:///{signed_root}/app.db')
expect(PackIntegrityError, qf_packs.install_pack, tar_path,
       root=signed_root, signing_key='wrong',
       database_url=f'sqlite:///{signed_root}/app.db')
expect(PackIntegrityError, qf_packs.unpack_pack, zip_path,
       TEMP / 'unsigned-key', signing_key='test-key')
# An unsigned archive supplied with a signing key is rejected.
unsigned_zip = qf_packs.export_pack(ROOT / 'packs' / 'warehouse_erp',
                                    TEMP / 'unsigned.zip')
expect(PackIntegrityError, qf_packs.unpack_pack, unsigned_zip,
       TEMP / 'unsigned-key2', signing_key='test-key')
# Metadata-stripped archive requires an explicit checksum.
stripped_zip = TEMP / 'stripped.zip'
with zipfile.ZipFile(zip_path) as zin, zipfile.ZipFile(stripped_zip, 'w') as zout:
    for item in zin.infolist():
        if item.filename == '.qf-pack/pack-metadata.json':
            continue
        zout.writestr(item, zin.read(item.filename))
expect(PackArchiveError, qf_packs.unpack_pack, stripped_zip, TEMP / 'no-meta')
qf_packs.install_pack(tar_path, root=signed_root, signing_key='test-key',
                      database_url=f'sqlite:///{signed_root}/app.db')
assert (signed_root / 'packs' / 'warehouse_erp').is_dir()
print('OK signed checksum and metadata requirement')

# Tampered archive and extra file rejected.
tampered = archive_root / 'tampered.zip'
with zipfile.ZipFile(zip_path) as zin, zipfile.ZipFile(tampered, 'w') as zout:
    for item in zin.infolist():
        data = zin.read(item.filename)
        if item.filename == 'warehouse_erp/qf/pack.yaml':
            data = data.replace(b'Warehouse ERP starter pack', b'Tampered pack')
        zout.writestr(item, data)
tamper_root = TEMP / 'tamper-root'
tamper_root.mkdir()
expect(PackIntegrityError, qf_packs.install_pack, tampered, root=tamper_root)
assert not (tamper_root / 'packs' / 'warehouse_erp').exists()
with zipfile.ZipFile(zip_path) as zin, \
        zipfile.ZipFile(archive_root / 'extra.zip', 'w') as zout:
    for item in zin.infolist():
        zout.writestr(item, zin.read(item.filename))
    zout.writestr('warehouse_erp/extra.txt', 'unexpected')
expect(PackIntegrityError, qf_packs.install_pack,
       archive_root / 'extra.zip', root=tamper_root)
assert not (tamper_root / 'packs').exists()
with zipfile.ZipFile(zip_path) as zin, \
        zipfile.ZipFile(archive_root / 'extra-root.zip', 'w') as zout:
    for item in zin.infolist():
        zout.writestr(item, zin.read(item.filename))
    zout.writestr('outside.txt', 'unexpected')
expect(PackArchiveError, qf_packs.install_pack,
       archive_root / 'extra-root.zip', root=tamper_root)
assert not (tamper_root / 'packs').exists()
# Path traversal zip/tar and tar symlink rejected without writing.
evil_zip = archive_root / 'evil.zip'
with zipfile.ZipFile(evil_zip, 'w') as zf:
    zf.writestr('../escape.txt', 'nope')
    zf.writestr('warehouse_erp/qf/pack.yaml', 'name: evil\nversion: 1.0.0\n')
evil_root = TEMP / 'evil-root'
evil_root.mkdir()
expect(PackArchiveError, qf_packs.install_pack, evil_zip, root=evil_root)
assert not (TEMP / 'escape.txt').exists()
assert not list(evil_root.iterdir())
evil_tar = archive_root / 'evil.tar.gz'
with tarfile.open(evil_tar, 'w:gz') as tf:
    info = tarfile.TarInfo('../../escape.txt')
    payload = b'nope'
    info.size = len(payload)
    import io
    tf.addfile(info, io.BytesIO(payload))
expect(PackArchiveError, qf_packs.unpack_pack, evil_tar, archive_root / 'unpack1')
symlink_tar = archive_root / 'symlink.tar.gz'
with tarfile.open(symlink_tar, 'w:gz') as tf:
    info = tarfile.TarInfo('link')
    info.type = tarfile.SYMTYPE
    info.linkname = '/etc/passwd'
    tf.addfile(info)
expect(PackArchiveError, qf_packs.unpack_pack, symlink_tar,
       archive_root / 'unpack2')
missing_root = TEMP / 'never-created'
expect(PackArchiveError, qf_packs.install_pack, evil_zip, root=missing_root)
assert not missing_root.exists()
missing_dest = TEMP / 'never-unpacked'
expect(PackArchiveError, qf_packs.unpack_pack, evil_tar, missing_dest)
assert not missing_dest.exists()
print('OK archive tamper, traversal, symlink and clean failure rejection')

# ---------------------------------------------------------------------------
# 5. Upgrade atomic rollback + in-place source upgrade + downgrade refusal
# ---------------------------------------------------------------------------
upsrc = TEMP / 'upsrc'
upsrc.mkdir()
write_pack(upsrc, 'core_platform', '1.0.0', tables=False)
v1 = write_pack(
    upsrc, 'component', '1.0.0', deps={'core_platform': '>=1.0.0 <2.0.0'},
    migration='''id: 0001-init
description: add note column
operations:
  - type: add_column
    table: widgets
    column: {name: note, type: "string(40)"}
''')
up_root = TEMP / 'upgrade-root'
up_root.mkdir()
qf_packs.install_pack(v1, root=up_root,
                      database_url=f'sqlite:///{up_root}/app.db')
old_manifest = (up_root / 'packs' / 'component' / 'qf' / 'pack.yaml').read_text()
old_lock = (up_root / 'qf' / 'packs.lock.yaml').read_bytes()
# Downgrade is refused without mutation.
downgrade = write_pack(upsrc, 'component_downgrade', '0.9.0', tables=False,
                       deps={'core_platform': '>=1.0.0 <2.0.0'})
downgrade_manifest = downgrade / 'qf' / 'pack.yaml'
downgrade_data = yaml.safe_load(downgrade_manifest.read_text())
downgrade_data['name'] = 'component'
downgrade_manifest.write_text(yaml.safe_dump(downgrade_data))
expect(PackError, qf_packs.upgrade_pack, 'component', downgrade,
       root=up_root)
# Bad v1.1 migration referencing an unknown table rolls back completely.
v_bad = write_pack(
    upsrc, 'component_bad', '1.0.0', tables=False)
# Build a copy named component with a broken 0002 migration.
bad_upgrade = TEMP / 'bad-upgrade-src' / 'component'
shutil.copytree(v1, bad_upgrade)
manifest_data = yaml.safe_load((bad_upgrade / 'qf' / 'pack.yaml').read_text())
manifest_data['version'] = '1.1.0'
(bad_upgrade / 'db' / 'migrations' / '0002-broken.yaml').write_text(
    '''id: 0002-broken
description: broken column target
operations:
  - type: add_column
    table: does_not_exist
    column: {name: x, type: "string(10)"}
''', encoding='utf-8')
manifest_data['migrations'] = [
    'db/migrations/0001-init.yaml', 'db/migrations/0002-broken.yaml']
(bad_upgrade / 'qf' / 'pack.yaml').write_text(
    yaml.safe_dump(manifest_data), encoding='utf-8')
snapshot_db = (up_root / 'app.db').read_bytes()
expect(PackError, qf_packs.upgrade_pack, 'component', bad_upgrade,
       root=up_root, database_url=f'sqlite:///{up_root}/app.db')
assert (up_root / 'packs' / 'component' / 'qf' / 'pack.yaml').read_text() == old_manifest
assert (up_root / 'qf' / 'packs.lock.yaml').read_bytes() == old_lock
assert (up_root / 'app.db').read_bytes() == snapshot_db
assert not [p for p in (up_root / 'packs').iterdir() if p.name.startswith('.')]
print('OK failed upgrade rolls back files, lockfile and database')

# Successful upgrade adds 0002 migration and can upgrade from installed dir.
good_upgrade = TEMP / 'good-upgrade-src' / 'component'
shutil.copytree(v1, good_upgrade)
manifest_data = yaml.safe_load((good_upgrade / 'qf' / 'pack.yaml').read_text())
manifest_data['version'] = '1.1.0'
(good_upgrade / 'db' / 'migrations' / '0002-extra.yaml').write_text(
    '''id: 0002-extra
description: add extra column
operations:
  - type: add_column
    table: widgets
    column: {name: extra, type: "string(20)"}
''', encoding='utf-8')
manifest_data['migrations'] = [
    'db/migrations/0001-init.yaml', 'db/migrations/0002-extra.yaml']
(good_upgrade / 'qf' / 'pack.yaml').write_text(
    yaml.safe_dump(manifest_data), encoding='utf-8')
res = qf_packs.upgrade_pack('component', good_upgrade, root=up_root,
                            database_url=f'sqlite:///{up_root}/app.db')
assert res['previous_version'] == '1.0.0' and res['version'] == '1.1.0', res
conn = sqlite3.connect(up_root / 'app.db')
assert 'extra' in [row[1] for row in conn.execute('PRAGMA table_info(widgets)')]
conn.close()
# In-place upgrade from the installed directory itself.
self_source = up_root / 'packs' / 'component'
manifest_data = yaml.safe_load((self_source / 'qf' / 'pack.yaml').read_text())
manifest_data['version'] = '1.2.0'
(self_source / 'qf' / 'pack.yaml').write_text(
    yaml.safe_dump(manifest_data), encoding='utf-8')
res = qf_packs.upgrade_pack('component', self_source, root=up_root,
                            database_url=f'sqlite:///{up_root}/app.db')
assert res['version'] == '1.2.0'
report = qf_packs.validate_pack('component', root=up_root)
assert report['ok'], report
print('OK successful upgrade, migrations and in-place source upgrade')

# drop_data must clear the migration ledger so reinstall re-applies migrations.
drop_root = TEMP / 'drop-migration-root'
drop_root.mkdir()
drop_src = write_pack(
    TEMP / 'drop-migration-src', 'drop_mig', '1.0.0', tables=False,
    migration='''id: 0001-init
description: add note column
operations:
  - type: add_column
    table: widgets
    column: {name: note, type: "string(40)"}
''')
# Ensure the pack owns a widgets table for the migration target.
# Rebuild the fixture with tables enabled.
shutil.rmtree(drop_src)
drop_src = write_pack(
    TEMP / 'drop-migration-src', 'drop_mig', '1.0.0',
    migration='''id: 0001-init
description: add note column
operations:
  - type: add_column
    table: widgets
    column: {name: note, type: "string(40)"}
''')
qf_packs.install_pack(drop_src, root=drop_root,
                      database_url=f'sqlite:///{drop_root}/app.db')
conn = sqlite3.connect(drop_root / 'app.db')
assert 'note' in [r[1] for r in conn.execute('PRAGMA table_info(widgets)')]
conn.close()
qf_packs.uninstall_pack('drop_mig', root=drop_root, drop_data=True,
                        database_url=f'sqlite:///{drop_root}/app.db')
qf_packs.install_pack(drop_src, root=drop_root,
                      database_url=f'sqlite:///{drop_root}/app.db')
conn = sqlite3.connect(drop_root / 'app.db')
assert 'note' in [r[1] for r in conn.execute('PRAGMA table_info(widgets)')]
assert conn.execute(
    "SELECT COUNT(*) FROM qf_pack_migrations WHERE pack='drop_mig'"
).fetchone()[0] == 1
conn.close()
print('OK drop_data clears migration ledger and reinstall re-applies migrations')

# ---------------------------------------------------------------------------
# 6. Safe uninstall/disable, keep_data, runtime effect
# ---------------------------------------------------------------------------
safe_src = TEMP / 'safe-src'
safe_src.mkdir()
write_pack(safe_src, 'base_pack', '1.0.0', table_name='things',
           query_name='base_pack.list', page_key='base_pack.page')
write_pack(safe_src, 'dep_pack', '1.0.0',
           deps={'base_pack': '>=1.0.0'}, table_name='dep_things',
           query_name='dep_pack.list', page_key='dep_pack.page')
safe_root = TEMP / 'safe-root'
safe_root.mkdir()
qf_packs.install_pack(safe_src / 'dep_pack', root=safe_root,
                      database_url=f'sqlite:///{safe_root}/app.db')
expect(PackInUseError, qf_packs.uninstall_pack, 'base_pack', root=safe_root,
       database_url=f'sqlite:///{safe_root}/app.db')
assert (safe_root / 'packs' / 'base_pack').is_dir()
(safe_root / 'pages').mkdir()
(safe_root / 'pages' / 'patients.yaml').write_text(
    yaml.safe_dump({'key': 'patients', 'queries': {'x': 'dep_pack.list'}}),
    encoding='utf-8')
expect(PackInUseError, qf_packs.uninstall_pack, 'dep_pack', root=safe_root,
       database_url=f'sqlite:///{safe_root}/app.db')
expect(PackInUseError, qf_packs.disable_pack, 'dep_pack', root=safe_root)
# navigation references are also scanned.
(safe_root / 'navigation.yaml').write_text(
    yaml.safe_dump({'navigation': {'groups': [{'label': 'Main', 'items': [
        {'label': 'Base', 'page': 'base_pack.page'}]}]}}),
    encoding='utf-8')
expect(PackInUseError, qf_packs.uninstall_pack, 'base_pack', root=safe_root,
       database_url=f'sqlite:///{safe_root}/app.db')
(safe_root / 'navigation.yaml').unlink()
(safe_root / 'pages' / 'patients.yaml').unlink()
conn = sqlite3.connect(safe_root / 'app.db')
conn.execute("INSERT INTO dep_things(name) VALUES ('one')")
conn.execute("INSERT INTO things(name) VALUES ('one')")
conn.commit()
conn.close()
expect(PackInUseError, qf_packs.uninstall_pack, 'dep_pack', root=safe_root,
       database_url=f'sqlite:///{safe_root}/app.db')
res = qf_packs.uninstall_pack('dep_pack', root=safe_root, keep_data=True,
                              database_url=f'sqlite:///{safe_root}/app.db')
assert res['kept_data'] and not (safe_root / 'packs' / 'dep_pack').exists()
assert 'dep_pack' not in qf_packs.read_lockfile(safe_root)['packs']
assert qf_packs.read_lockfile(safe_root)['retired']['dep_pack']['keep_data']
conn = sqlite3.connect(safe_root / 'app.db')
assert conn.execute('SELECT COUNT(*) FROM dep_things').fetchone()[0] == 1
conn.close()
# Reinstalling a retired pack clears its retired entry.
qf_packs.install_pack(safe_src / 'dep_pack', root=safe_root,
                      database_url=f'sqlite:///{safe_root}/app.db')
assert 'dep_pack' not in qf_packs.read_lockfile(safe_root)['retired']
assert 'dep_pack' in qf_packs.read_lockfile(safe_root)['packs']
qf_packs.uninstall_pack('dep_pack', root=safe_root, keep_data=True,
                        database_url=f'sqlite:///{safe_root}/app.db')
res = qf_packs.uninstall_pack('base_pack', root=safe_root, drop_data=True,
                              database_url=f'sqlite:///{safe_root}/app.db')
assert 'things' in res['dropped_tables']
conn = sqlite3.connect(safe_root / 'app.db')
assert conn.execute(
    "SELECT name FROM sqlite_master WHERE name='things'").fetchone() is None
conn.close()
print('OK safe uninstall/disable, page/data refusal and keep_data')

# Disable has a real runtime effect for connectors and pack pages.
runtime_root = TEMP / 'runtime-root'
runtime_root.mkdir()
res = qf_packs.install_pack(safe_src / 'base_pack', root=runtime_root)
assert qf_packs.enabled_pack_page_dirs(runtime_root)
qf_packs.disable_pack('base_pack', root=runtime_root)
assert not qf_packs.is_pack_enabled('base_pack', runtime_root)
assert not qf_packs.enabled_pack_page_dirs(runtime_root)
assert 'base_pack.page' in qf_packs.disabled_pack_page_keys(runtime_root)
qf_packs.enable_pack('base_pack', root=runtime_root)
assert qf_packs.enabled_pack_page_dirs(runtime_root)
assert not qf_packs.disabled_pack_page_keys(runtime_root)
# Installing a dependent over a disabled dependency enables the dependency.
qf_packs.disable_pack('base_pack', root=runtime_root)
child_source = TEMP / 'child-source'
write_pack(child_source, 'child_pack', '1.0.0',
           deps={'base_pack': '>=1.0.0'}, tables=False)
qf_packs.install_pack(child_source / 'child_pack', root=runtime_root)
assert qf_packs.is_pack_enabled('base_pack', runtime_root)
assert qf_packs.validate_installation(runtime_root)['ok']
# Simulate disabling the bundled healthcare connector at runtime.
(runtime_root / 'qf' / 'packs.lock.yaml').write_text(
    yaml.safe_dump({
        'lockfile_version': 1, 'qf_version': qf_packs.QF_VERSION,
        'packs': {
            'core_platform': {'name': 'core_platform', 'version': '1.0.0',
                              'checksum': 'sha256:' + '1' * 64,
                              'enabled': True, 'dependencies': {}},
            'healthcare': {'name': 'healthcare', 'version': '1.0.0',
                           'checksum': 'sha256:' + '2' * 64,
                           'enabled': False, 'dependencies': {}},
        }, 'retired': {},
    }, sort_keys=True), encoding='utf-8')
probe_db = runtime_root / 'probe.db'
probe_env = {**os.environ, 'QF_ROOT': str(runtime_root),
             'QF_PACKS': 'core_platform,healthcare',
             'DATABASE_URL': f'sqlite:///{probe_db}',
             'QF_AUTO_MIGRATE': '0'}
probe = subprocess.run(
    [PY, '-c',
     'from app import app\n'
     'from hms.services.qf_connectors import configured_packs\n'
     'from hms.services.qf_domain import resolve\n'
     'print("configured", configured_packs())\n'
     'print("chat", resolve("domain.clinical", "command", "chat.message.send") is not None)\n'],
    cwd=ROOT, env=probe_env, capture_output=True, text=True, timeout=180)
assert probe.returncode == 0, (probe.stdout, probe.stderr)
assert 'configured [\'core_platform\']' in probe.stdout, probe.stdout
assert 'chat False' in probe.stdout, probe.stdout
print('OK disable/enable runtime effect on connectors and pages')

# ---------------------------------------------------------------------------
# 7. CLI commands
# ---------------------------------------------------------------------------
cli_root = TEMP / 'cli-root'
cli_root.mkdir()
result = run_cli('pack-install', str(ROOT / 'packs' / 'warehouse_erp'),
                 '--root', str(cli_root),
                 '--database-url', f'sqlite:///{cli_root}/app.db')
assert result.returncode == 0, result.stderr
assert 'core_platform' in result.stdout and 'warehouse_erp' in result.stdout
result = run_cli('pack-list', '--root', str(cli_root))
assert result.returncode == 0 and 'warehouse_erp' in result.stdout
result = run_cli('pack-validate', '--root', str(cli_root))
assert result.returncode == 0 and 'OK 2 installed pack' in result.stdout
result = run_cli('pack-lock', '--root', str(cli_root))
assert result.returncode == 0 and 'Locked 2 pack' in result.stdout
result = run_cli('pack-disable', 'core_platform', '--root', str(cli_root))
assert result.returncode != 0 and 'required by' in result.stderr
assert qf_packs.is_pack_enabled('core_platform', cli_root)
exported = cli_root / 'export.zip'
result = run_cli('pack-export', 'warehouse_erp', '--root', str(cli_root),
                 '--output', str(exported))
assert result.returncode == 0 and exported.is_file()
cli_import = TEMP / 'cli-import'
cli_import.mkdir()
result = run_cli('pack-import', str(exported), '--root', str(cli_import),
                 '--database-url', f'sqlite:///{cli_import}/app.db')
assert result.returncode == 0, result.stderr
assert (cli_import / 'packs' / 'warehouse_erp').is_dir()
# Force is wired: changed same-version source fails without --force,
# succeeds with --force and updates the lock checksum.
force_pack = write_pack(TEMP / 'force-src', 'force_pack', '1.0.0', tables=False)
force_root = TEMP / 'force-root'
force_root.mkdir()
assert run_cli('pack-install', str(force_pack), '--root', str(force_root)).returncode == 0
(force_pack / 'changed.txt').write_text('v2')
assert run_cli('pack-install', str(force_pack), '--root', str(force_root)).returncode != 0
forced = run_cli('pack-install', str(force_pack), '--root', str(force_root),
                 '--force')
assert forced.returncode == 0, forced.stderr
# Malformed names never reach delete logic.
victim = TEMP / 'victim'
victim.mkdir()
(victim / 'keep.txt').write_text('alive')
bad = run_cli('pack-uninstall', '..', '--root', str(victim))
assert bad.returncode != 0
(victim / 'keep.txt').exists()
# Disable/enable and uninstall flags.
result = run_cli('pack-disable', 'warehouse_erp', '--root', str(cli_root))
assert result.returncode == 0
result = run_cli('pack-enable', 'warehouse_erp', '--root', str(cli_root))
assert result.returncode == 0
result = run_cli('pack-uninstall', 'warehouse_erp', '--root', str(cli_root),
                 '--database-url', f'sqlite:///{cli_root}/app.db')
assert result.returncode != 0 and 'owns data' in result.stderr
result = run_cli('pack-uninstall', 'warehouse_erp', '--root', str(cli_root),
                 '--keep-data', '--database-url', f'sqlite:///{cli_root}/app.db')
assert result.returncode == 0, result.stderr
assert not (cli_root / 'packs' / 'warehouse_erp').exists()
print('OK pack CLI commands, --force, safety failures and exit codes')

# ---------------------------------------------------------------------------
# 8. Builder pack UI + fresh project serving installed pages
# ---------------------------------------------------------------------------
builder_db = TEMP / 'builder.db'
reset = run_cli('reset-db', env={'DATABASE_URL': f'sqlite:///{builder_db}'})
assert reset.returncode == 0, reset.stderr
projects = TEMP / 'builder-projects'
builder_script = r'''
import os, re, sys, sqlite3, shutil, yaml
from pathlib import Path
sys.path.insert(0, os.getcwd())
from qf_builder_app import create_builder_app
from hms.services import qf_packs, qf_builder
app = create_builder_app()
app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
assert client.post('/builder/auth/login',
                   data={'username': 'admin', 'password': 'admin123'},
                   follow_redirects=False).status_code == 302
assert client.post('/builder/projects',
                   data={'name': 'Pack UI', 'slug': 'packui'},
                   follow_redirects=False).status_code == 302
page = client.get('/builder/packui/packs')
assert page.status_code == 200, page.status_code
html = page.get_data(as_text=True)
assert 'Install pack' in html and 'No packs installed' in html
source = os.environ['PACK_SOURCE']
def post(path, data=None):
    response = client.post(path, data=data or {}, follow_redirects=True)
    body = response.get_data(as_text=True)
    messages = re.findall(r'alert-[a-z]+[^>]*>(.*?)</div>', body, re.S)
    return response.status_code, messages, body
code, messages, body = post('/builder/packui/packs/install',
                            {'source': source})
assert code == 200 and any('Pack installed' in m for m in messages), messages
root = Path(os.environ['QF_PROJECTS_DIR']) / 'packui'
assert (root / 'packs' / 'warehouse_erp').is_dir()
assert qf_packs.read_lockfile(root)['packs']['warehouse_erp']['version'] == '1.0.0'
conn = sqlite3.connect(root / 'app.db')
assert conn.execute('SELECT COUNT(*) FROM item_categories').fetchone()[0] == 3
conn.close()
code, messages, _ = post('/builder/packui/packs/warehouse_erp/validate')
assert any('is valid' in m for m in messages), messages
code, messages, _ = post('/builder/packui/packs/warehouse_erp/disable')
assert any('disabled' in m for m in messages), messages
code, messages, _ = post('/builder/packui/packs/warehouse_erp/enable')
assert any('enabled' in m for m in messages), messages
code, messages, _ = post('/builder/packui/packs/warehouse_erp/uninstall', {})
assert any('owns data' in m for m in messages), messages
code, messages, _ = post('/builder/packui/packs/warehouse_erp/uninstall',
                         {'keep_data': '1'})
assert any('Removed pack' in m for m in messages), messages
assert not (root / 'packs' / 'warehouse_erp').exists()
# Reinstall and upgrade from uploaded archive.
code, messages, _ = post('/builder/packui/packs/install',
                         {'source': source})
assert any('Pack installed' in m for m in messages), messages
upd = Path(os.environ['UPGRADE_SOURCE'])
code, messages, _ = post('/builder/packui/packs/warehouse_erp/upgrade',
                         {'source': str(upd)})
assert any('Upgraded warehouse_erp' in m for m in messages), messages
assert qf_packs.read_lockfile(root)['packs']['warehouse_erp']['version'] == '1.1.0'
print('BUILDER PACK UI OK')
'''
upgrade_source = TEMP / 'warehouse-upgrade'
shutil.copytree(ROOT / 'packs' / 'warehouse_erp', upgrade_source)
manifest_path = upgrade_source / 'qf' / 'pack.yaml'
manifest_data = yaml.safe_load(manifest_path.read_text(encoding='utf-8'))
manifest_data['version'] = '1.1.0'
manifest_path.write_text(yaml.safe_dump(manifest_data), encoding='utf-8')
builder_env = {**os.environ, 'QF_PROJECTS_DIR': str(projects),
               'DATABASE_URL': f'sqlite:///{builder_db}',
               'QF_AUTO_MIGRATE': '0',
               'PACK_SOURCE': str(ROOT / 'packs' / 'warehouse_erp'),
               'UPGRADE_SOURCE': str(upgrade_source)}
builder_run = subprocess.run(
    [PY, '-c', builder_script], cwd=ROOT, env=builder_env,
    capture_output=True, text=True, timeout=240)
assert builder_run.returncode == 0, (builder_run.stdout, builder_run.stderr)
assert 'BUILDER PACK UI OK' in builder_run.stdout
print('OK builder pack install/validate/disable/enable/uninstall/upgrade')

# Fresh project: install pack, apply migrations/seeds, serve pack pages.
fresh_projects = TEMP / 'fresh-projects'
fresh_script = r'''
import os, shutil, subprocess, sys
from pathlib import Path
sys.path.insert(0, os.getcwd())
from hms.services import qf_builder, qf_packs
root = Path(os.environ['QF_PROJECTS_DIR']) / 'fresh'
qf_builder.create_project('Fresh Pack Project', 'fresh')
res = qf_packs.install_pack('packs/warehouse_erp', root=root,
                            database_url=f'sqlite:///{root}/app.db')
assert 'warehouse_erp' in res['installed']
env = {
    **os.environ,
    'QF_ROOT': str(root), 'QF_APP_DIR': str(root),
    'QF_DB_DIR': str(root / 'qf' / 'db'),
    'QF_DB_MANIFEST': str(root / 'qf' / 'db' / 'manifest.yaml'),
    'QF_PAGES_DIR': str(root / 'pages'), 'QF_PACKS': 'core_platform',
    'QF_SEED_PROFILE': 'warehouse', 'DATABASE_URL': f'sqlite:///{root}/app.db',
    'QF_AUTO_MIGRATE': '0',
}
reset = subprocess.run([sys.executable, 'manage.py', 'reset-db'], env=env,
                       capture_output=True, text=True, timeout=180)
assert reset.returncode == 0, reset.stderr
assert 'pack warehouse_erp: applied migrations' in reset.stdout, reset.stdout
assert 'pack warehouse_erp: seeded 3 row(s)' in reset.stdout, reset.stdout
probe = r"""
import os, sys
sys.path.insert(0, os.getcwd())
from app import app
app.config["WTF_CSRF_ENABLED"] = False
c = app.test_client()
assert c.post("/auth/login",
              data={"username": "admin", "password": "admin123"},
              follow_redirects=False).status_code == 302
for path in ("/q/warehouse.items", "/q/warehouse.warehouses",
             "/q/warehouse.home"):
    r = c.get(path)
    assert r.status_code == 200, (path, r.status_code)
print("FRESH SERVE OK")
"""
probe_run = subprocess.run([sys.executable, '-c', probe], env=env,
                           capture_output=True, text=True, timeout=180)
assert probe_run.returncode == 0, (probe_run.stdout, probe_run.stderr)
assert 'FRESH SERVE OK' in probe_run.stdout
print('FRESH PACK PROJECT OK')
'''
fresh_env = {**os.environ, 'QF_PROJECTS_DIR': str(fresh_projects),
             'DATABASE_URL': f'sqlite:///{TEMP / "unused.db"}',
             'QF_AUTO_MIGRATE': '0'}
fresh_run = subprocess.run(
    [PY, '-c', fresh_script], cwd=ROOT, env=fresh_env,
    capture_output=True, text=True, timeout=300)
assert fresh_run.returncode == 0, (fresh_run.stdout, fresh_run.stderr)
assert 'FRESH PACK PROJECT OK' in fresh_run.stdout
print('OK fresh project install applies migrations/seeds and serves pages')

shutil.rmtree(TEMP, ignore_errors=True)
print('QF PACK MANAGER TESTS PASSED')
