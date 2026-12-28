"""Installable pack system test.

Covers the issue #4 contract:
* manifest validation and multi-pack discovery (no recursive container bug)
* path traversal / archive safety
* fresh project install from local path and URL, lock, migrations, seeds and
  serving pages
* dependency conflicts and no partial mutation, upgrade + rollback
* deterministic lockfile and export/import round-trips (zip/tar + signing)
* safe disable/enable/uninstall with references, data policy and keep-data

Run from the repo root::

    .venv/bin/python tests/qf_pack_system.py
"""
from __future__ import annotations

import functools
import http.server
import io
import json
import os
import shutil
import socketserver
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

from hms.services import qf_packs as packs  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix='qf-pack-system-', dir='/tmp/opencode'))


def write_yaml(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        path.write_text(data, encoding='utf-8')
    else:
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding='utf-8')


def snapshot(root: Path) -> dict[str, bytes]:
    root = Path(root)
    if not root.exists():
        return {}
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob('*'))
        if path.is_file()
    }


def make_pack(base: Path, name: str, version: str = '1.0.0', *,
              folder: Path | None = None, dependencies: dict | None = None,
              table: str | None = None, migrations: dict | None = None,
              seed_rows: list | None = None, qf: str = '>=1.0.0 <2.0.0',
              uninstall_data: str = 'refuse', page_key: str | None = None) -> Path:
    root = folder or (base / name / version)
    root.mkdir(parents=True, exist_ok=True)
    table = table or f'{name}_items'
    manifest = {
        'name': name,
        'version': version,
        'description': f'{name} test pack',
        'qf': qf,
        'dependencies': dependencies or {},
        'tables': ['qf/db/tables/items.yaml'],
        'relations': [],
        'migrations': [],
        'permissions': [
            'qf/db/permissions/crud.yaml',
            'qf/db/permissions/rules.yaml',
        ],
        'pages': [],
        'queries': [],
        'commands': [],
        'services': [],
        'seeds': [],
        'connectors': [],
        'assets': [],
        'uninstall': {'data': uninstall_data},
    }
    write_yaml(root / 'qf/db/tables/items.yaml', {
        'version': 1,
        'tables': {
            table: {
                'columns': {
                    'id': {'type': 'integer', 'primary_key': True,
                           'autoincrement': True},
                    'code': {'type': 'string(40)', 'nullable': False},
                    'name': {'type': 'string(120)'},
                },
            },
        },
    })
    write_yaml(root / 'qf/db/permissions/crud.yaml', {
        'version': 1,
        'tables': {table: {
            'read': ['Admin'], 'create': ['Admin'],
            'update': ['Admin'], 'delete': ['Admin'],
        }},
    })
    write_yaml(root / 'qf/db/permissions/rules.yaml', {
        'version': 1,
        'rules': {table: "actor.has('manage_system')"},
        'fields': {},
    })
    if migrations:
        for filename, data in migrations.items():
            write_yaml(root / 'qf/db/migrations' / filename, data)
            manifest['migrations'].append(f'qf/db/migrations/{filename}')
    if seed_rows is not None:
        write_yaml(root / 'qf/seeds/seed.yaml', {
            'version': 1,
            'seeds': [{
                'table': table, 'key': ['code'], 'rows': seed_rows,
            }],
        })
        manifest['seeds'] = ['qf/seeds/seed.yaml']
    if page_key:
        write_yaml(root / 'pages/page.yaml', {
            'key': page_key,
            'version': 1,
            'status': 'published',
            'name': f'{name} page',
            'page': {'title': name, 'tabs': [{
                'key': 'list', 'label': 'List', 'view': 'list',
                'default': True,
            }]},
            'views': {'list': {'type': 'list', 'query': 'q'}},
            'queries': {'q': {'summary': {
                'count': {'model': 'User'}}}},
        })
        manifest['pages'] = ['pages/page.yaml']
    write_yaml(root / 'pack.yaml', manifest)
    packs.load_manifest_file(root)
    return root


try:
    # --- manifests for the three real packs --------------------------------
    for path, name in (
            ('packs/core_platform', 'core_platform'),
            ('packs/healthcare', 'healthcare'),
            ('examples/warehouse_erp', 'warehouse_erp')):
        manifest = packs.load_manifest_file(ROOT / path)
        assert manifest['name'] == name, manifest
        assert manifest['version'] == '1.0.0'
        assert packs.qf_compatible(manifest)
    healthcare = packs.load_manifest_file(ROOT / 'packs/healthcare')
    assert 'core_platform' in healthcare['dependencies']
    warehouse_manifest = packs.load_manifest_file(ROOT / 'examples/warehouse_erp')
    assert 'core_platform' in warehouse_manifest['dependencies']
    assert any('warehouse' in item for item in warehouse_manifest['pages'])
    print('OK core_platform, healthcare and warehouse_erp manifests validate')

    # --- discovery: container directory returns every pack ------------------
    assert packs.discover_packs(ROOT / 'packs') == [
        'core_platform', 'healthcare'], packs.discover_packs(ROOT / 'packs')
    assert packs.discover_packs(ROOT / 'examples') == ['warehouse_erp']
    try:
        packs.load_manifest_file(ROOT / 'packs')
        raise AssertionError('container directory must not load as one pack')
    except packs.PackValidationError:
        pass
    # versioned registry layout
    versioned = TMP / 'versioned'
    make_pack(versioned, 'core_platform', '1.1.0')
    make_pack(versioned, 'healthcare', '2.0.0',
              dependencies={'core_platform': '>=1.0.0 <2.0.0'})
    assert packs.discover_packs(versioned) == ['core_platform', 'healthcare']
    print('OK multi-pack discovery finds every pack (container and versioned)')

    # --- lockfile on a container preserves every entry and checksum ---------
    container = TMP / 'container'
    shutil.copytree(ROOT / 'packs/core_platform', container / 'core_platform')
    shutil.copytree(ROOT / 'packs/healthcare', container / 'healthcare')
    locked = packs.lock_project(container)
    assert sorted(locked['packs']) == ['core_platform', 'healthcare'], locked
    assert all(entry.get('checksum', '').startswith('sha256:')
               for entry in locked['packs'].values())
    before_lock = (container / 'packs.lock.yaml').read_bytes()
    packs.lock_project(container)
    assert (container / 'packs.lock.yaml').read_bytes() == before_lock, \
        'lockfile must be deterministic'
    listed = packs.list_installed_packs(container)
    assert [item['name'] for item in listed] == ['core_platform', 'healthcare']
    cli_list = subprocess.run(
        [sys.executable, str(ROOT / 'manage.py'), 'pack-list',
         '--root', str(container)],
        cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert cli_list.returncode == 0, cli_list.stderr
    assert 'core_platform' in cli_list.stdout and 'healthcare' in cli_list.stdout
    cli_lock = subprocess.run(
        [sys.executable, str(ROOT / 'manage.py'), 'pack-lock',
         '--root', str(container)],
        cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert cli_lock.returncode == 0, cli_lock.stderr
    relocked = packs.read_lockfile(container)
    assert sorted(relocked['packs']) == ['core_platform', 'healthcare']
    assert all(entry.get('checksum') for entry in relocked['packs'].values())
    print('OK pack-list / pack-lock keep every pack and checksum deterministically')

    # --- path traversal and unsafe archive handling -------------------------
    for bad_name in ('..', '.', '../parent', 'a/b', '/abs', 'UPPER', 'a b', ''):
        try:
            packs.validate({'name': bad_name, 'version': '1.0.0'}, base=TMP)
            raise AssertionError(f'invalid name accepted: {bad_name!r}')
        except packs.PackValidationError:
            pass
    guard = TMP / 'guard' / 'qf' / 'packs'
    guard.mkdir(parents=True)
    marker = guard.parent / 'marker.txt'
    marker.write_text('keep')
    try:
        packs.uninstall_pack(TMP / 'guard', '..')
        raise AssertionError('uninstall with .. name accepted')
    except packs.PackValidationError:
        pass
    assert marker.is_file(), 'path traversal deleted the parent directory'

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, 'w') as archive:
        archive.writestr('pack.yaml', 'name: evil\nversion: 1.0.0\n')
        archive.writestr('../escape.txt', 'bad')
    zip_target = TMP / 'zip-traversal'
    zip_target.mkdir()
    try:
        packs.unpack_pack(zip_buf.getvalue(), zip_target)
        raise AssertionError('zip traversal accepted')
    except packs.PackValidationError:
        pass
    assert not (TMP / 'escape.txt').exists()
    assert list(zip_target.iterdir()) == [], 'failed extraction left partial files'

    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode='w') as archive:
        data = b'name: evil\nversion: 1.0.0\n'
        info = tarfile.TarInfo('pack.yaml')
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
        data = b'bad'
        info = tarfile.TarInfo('../escape2.txt')
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    tar_target = TMP / 'tar-traversal'
    tar_target.mkdir()
    try:
        packs.unpack_pack(tar_buf.getvalue(), tar_target)
        raise AssertionError('tar traversal accepted')
    except packs.PackValidationError:
        pass
    assert not (TMP / 'escape2.txt').exists()
    sym_buf = io.BytesIO()
    with tarfile.open(fileobj=sym_buf, mode='w') as archive:
        data = b'name: evil\nversion: 1.0.0\n'
        info = tarfile.TarInfo('pack.yaml')
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
        info = tarfile.TarInfo('escape-link')
        info.type = tarfile.SYMTYPE
        info.linkname = '../escape3.txt'
        archive.addfile(info)
    try:
        packs.unpack_pack(sym_buf.getvalue(), TMP / 'tar-symlink')
        raise AssertionError('tar symlink accepted')
    except packs.PackValidationError:
        pass
    print('OK traversal names, zip/tar traversal and symlink members are rejected')

    # --- fresh project install from local path + serve pages ----------------
    local_project = TMP / 'local-project'
    cli_install = subprocess.run(
        [sys.executable, str(ROOT / 'manage.py'), 'pack-install',
         str(ROOT / 'examples/warehouse_erp'), '--root', str(local_project)],
        cwd=ROOT, capture_output=True, text=True, timeout=180)
    assert cli_install.returncode == 0, cli_install.stdout + cli_install.stderr
    assert 'core_platform' in cli_install.stdout
    assert 'warehouse_erp' in cli_install.stdout
    lock = packs.read_lockfile(local_project)
    assert sorted(lock['packs']) == ['core_platform', 'warehouse_erp']
    assert lock['packs']['warehouse_erp']['checksum'].startswith('sha256:')
    warehouse_entry = lock['packs']['warehouse_erp']
    assert warehouse_entry['migrations'][0]['id'].endswith('warehouse-pack-init')
    assert (local_project / 'pages/items.yaml').is_file()
    assert (local_project / 'qf/db/migrations/0001-baseline.yaml').is_file()
    validation = packs.validate_installed_project(local_project)
    assert validation['ok'], validation

    # seed + migration applied in the project DB
    from sqlalchemy import create_engine, inspect, text
    engine = create_engine(f'sqlite:///{local_project / "app.db"}')
    try:
        tables = set(inspect(engine).get_table_names())
        assert {'warehouses', 'items', 'item_categories', 'users'} <= tables
        with engine.connect() as connection:
            rows = connection.execute(
                text('select code from item_categories order by code')).fetchall()
        assert [row[0] for row in rows] == ['FIN', 'MRO', 'RAW'], rows
    finally:
        engine.dispose()

    # serve pages from the fresh project through the QF page runtime
    env = {
        **os.environ,
        'QF_APP_DIR': str(local_project / 'qf'),
        'QF_DB_DIR': str(local_project / 'qf/db'),
        'QF_DB_MANIFEST': str(local_project / 'qf/db/manifest.yaml'),
        'QF_PAGES_DIR': str(local_project / 'pages'),
        'QF_SERVICES_DIR': str(local_project / 'qf/services'),
        'QF_PACKS': 'core_platform',
        'QF_SEED_PROFILE': 'warehouse',
        'QF_AUTO_MIGRATE': '0',
        'DATABASE_URL': f'sqlite:///{local_project / "app.db"}',
    }
    reset = subprocess.run(
        [sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=180)
    assert reset.returncode == 0, reset.stdout + reset.stderr
    probe = (
        'from app import app\n'
        "from hms.services.qf_models import get_model\n"
        "app.config['WTF_CSRF_ENABLED']=False\n"
        "c=app.test_client()\n"
        "c.post('/auth/login', data={'username':'admin','password':'admin123'})\n"
        "paths=['/','/q/warehouse.items','/q/warehouse.warehouses',"
        "'/q/warehouse.stock','/q/warehouse.partners',"
        "'/q/warehouse.purchase_orders','/q/warehouse.sales_orders',"
        "'/q/warehouse.shipments']\n"
        "assert get_model('Items') is not None\n"
        "for p in paths:\n"
        "    r=c.get(p); assert r.status_code==200, (p,r.status_code)\n"
        "print('SERVED')\n"
    )
    served = subprocess.run(
        [sys.executable, '-c', probe], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=180)
    assert served.returncode == 0, served.stdout + served.stderr
    assert 'SERVED' in served.stdout
    print('OK fresh project install locks, migrates, seeds and serves pack pages')

    # --- install from URL (local HTTP server serving an exported zip) -------
    export_dir = TMP / 'http-root'
    export_dir.mkdir()
    archive_bytes = packs.export_pack(ROOT / 'examples/warehouse_erp',
                                      output=export_dir / 'warehouse_erp.zip')
    assert archive_bytes[:2] == b'PK'

    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    handler = functools.partial(QuietHandler, directory=str(export_dir))
    httpd = socketserver.TCPServer(('127.0.0.1', 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        url = f'http://127.0.0.1:{httpd.server_address[1]}/warehouse_erp.zip'
        url_project = TMP / 'url-project'
        url_result = packs.install_pack(
            url_project, url, database=url_project / 'app.db')
        assert sorted(url_result['packs']) == ['core_platform', 'warehouse_erp']
        assert sorted(packs.read_lockfile(url_project)['packs']) == [
            'core_platform', 'warehouse_erp']
        file_url = (export_dir / 'warehouse_erp.zip').as_uri()
        file_project = TMP / 'file-url-project'
        packs.install_pack(file_project, file_url,
                           database=file_project / 'app.db')
        assert sorted(packs.read_lockfile(file_project)['packs']) == [
            'core_platform', 'warehouse_erp']
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
    print('OK CLI/local path and HTTP/file URL installs work')

    # --- export/import round trips (zip, tar, tar.gz), checksum + signature --
    source_pack = ROOT / 'examples/warehouse_erp'
    source_checksum = packs.pack_checksum(source_pack)
    for fmt in ('zip', 'tar', 'tar.gz'):
        first = packs.export_pack(source_pack, fmt=fmt)
        second = packs.export_pack(source_pack, fmt=fmt)
        assert first == second, f'{fmt} export is not deterministic'
        imported = packs.install_pack(TMP / f'import-{fmt}', first,
                                      database=TMP / f'import-{fmt}' / 'app.db')
        entry = packs.read_lockfile(TMP / f'import-{fmt}')['packs']['warehouse_erp']
        assert entry['checksum'] == source_checksum, (fmt, entry['checksum'])
        assert imported['ok']
    signed = packs.export_pack(source_pack, signing_key='test-secret')
    packs.unpack_pack(signed, TMP / 'signed-ok', signing_key='test-secret')
    try:
        packs.unpack_pack(signed, TMP / 'signed-bad', signing_key='wrong-key')
        raise AssertionError('bad signature accepted')
    except packs.PackValidationError:
        pass
    cli_export = subprocess.run(
        [sys.executable, str(ROOT / 'manage.py'), 'pack-export',
         'warehouse_erp', '--root', str(local_project),
         '--output', str(TMP / 'exported-cli.tar.gz'), '--format', 'tar.gz'],
        cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert cli_export.returncode == 0, cli_export.stdout + cli_export.stderr
    cli_import_project = TMP / 'cli-imported'
    cli_import = subprocess.run(
        [sys.executable, str(ROOT / 'manage.py'), 'pack-import',
         str(TMP / 'exported-cli.tar.gz'), '--root', str(cli_import_project)],
        cwd=ROOT, capture_output=True, text=True, timeout=180)
    assert cli_import.returncode == 0, cli_import.stdout + cli_import.stderr
    assert packs.read_lockfile(cli_import_project)['packs']['warehouse_erp'][
        'checksum'] == source_checksum
    print('OK deterministic export and zip/tar/tar.gz import round-trips')

    # --- dependency conflicts, upgrades and rollback ------------------------
    registry = TMP / 'custom-registry'
    make_pack(registry, 'alpha', '1.0.0', migrations={
        '0001-init.yaml': {
            'id': '0001-init', 'description': 'init',
            'operations': [{'type': 'create_table', 'table': 'alpha_items'}],
        },
    })
    make_pack(registry, 'alpha', '2.0.0', migrations={
        '0001-init.yaml': {
            'id': '0001-init', 'description': 'init',
            'operations': [{'type': 'create_table', 'table': 'alpha_items'}],
        },
        '0002-extra.yaml': {
            'id': '0002-extra', 'description': 'add extra',
            'operations': [{
                'type': 'add_column', 'table': 'alpha_items',
                'column': {'name': 'extra', 'type': 'string(40)'},
            }],
        },
    })
    make_pack(registry, 'alpha', '3.0.0', migrations={
        '0001-init.yaml': {
            'id': '0001-init', 'description': 'init',
            'operations': [{'type': 'create_table', 'table': 'alpha_items'}],
        },
        '0002-extra.yaml': {
            'id': '0002-extra', 'description': 'add extra',
            'operations': [{
                'type': 'add_column', 'table': 'alpha_items',
                'column': {'name': 'extra', 'type': 'string(40)'},
            }],
        },
        '0003-broken.yaml': {
            'id': '0003-broken', 'description': 'broken',
            'operations': [{
                'type': 'add_column', 'table': 'missing_table',
                'column': {'name': 'x', 'type': 'string(10)'},
            }],
        },
    })
    make_pack(registry, 'beta', '1.0.0',
              dependencies={'alpha': '>=1.0.0 <2.0.0'})
    make_pack(registry, 'gamma', '1.0.0',
              dependencies={'alpha': '>=2.0.0'})
    make_pack(registry, 'incompatible_qf', '1.0.0', qf='>=9.0.0')
    proj = TMP / 'dep-project'
    packs.install_pack(proj, 'alpha', version='1.0.0',
                       registry=registry, database=proj / 'app.db')
    packs.install_pack(proj, 'beta', version='1.0.0',
                       registry=registry, database=proj / 'app.db')
    before = snapshot(proj)
    try:
        packs.install_pack(proj, 'gamma', version='1.0.0',
                           registry=registry, database=proj / 'app.db')
        raise AssertionError('incompatible dependency accepted')
    except packs.PackDependencyError as exc:
        message = str(exc)
        assert 'alpha' in message and 'gamma' in message, message
        assert '>=2.0.0' in message or '2.0.0' in message, message
    after = snapshot(proj)
    assert before == after, 'conflict mutated the project'
    try:
        packs.install_pack(proj, 'incompatible_qf', version='1.0.0',
                           registry=registry, database=proj / 'app.db')
        raise AssertionError('incompatible QF version accepted')
    except packs.PackDependencyError as exc:
        assert 'QF' in str(exc)
    assert snapshot(proj) == before
    # dependent blocks upgrade and uninstall without mutation
    try:
        packs.upgrade_pack(proj, 'alpha', version='>=2.0.0',
                           registry=registry, database=proj / 'app.db')
        raise AssertionError('upgrade violating dependent constraint accepted')
    except packs.PackDependencyError:
        pass
    assert snapshot(proj) == before
    try:
        packs.uninstall_pack(proj, 'alpha', database=proj / 'app.db')
        raise AssertionError('uninstall of required pack accepted')
    except packs.PackDependencyError as exc:
        assert 'beta' in str(exc)
    assert snapshot(proj) == before
    # uninstall beta, upgrade alpha to v2 (new migration applies)
    packs.uninstall_pack(proj, 'beta', database=proj / 'app.db')
    upgraded = packs.upgrade_pack(proj, 'alpha', version='2.0.0',
                                  registry=registry, database=proj / 'app.db')
    assert upgraded['to_version'] == '2.0.0', upgraded
    assert '0002-alpha-extra' in upgraded['packs'][0]['migrations']['applied']
    assert packs.read_lockfile(proj)['packs']['alpha']['version'] == '2.0.0'
    # broken v3 fails and rolls back files + database
    before = snapshot(proj)
    try:
        packs.upgrade_pack(proj, 'alpha', version='>=3.0.0',
                           registry=registry, database=proj / 'app.db')
        raise AssertionError('broken upgrade accepted')
    except packs.PackInstallError:
        pass
    assert snapshot(proj) == before, 'failed upgrade left partial state'
    assert packs.read_lockfile(proj)['packs']['alpha']['version'] == '2.0.0'
    print('OK dependency conflicts, upgrade, migration and rollback are atomic')

    # --- disable/enable and safe uninstall policies -------------------------
    data_project = TMP / 'data-project'
    packs.install_pack(data_project, ROOT / 'examples/warehouse_erp',
                       database=data_project / 'app.db')
    disabled = packs.disable_pack(data_project, 'warehouse_erp')
    assert disabled['enabled'] is False
    assert not (data_project / 'pages/items.yaml').exists()
    state = {item['name']: item
             for item in packs.list_installed_packs(data_project)}
    assert state['warehouse_erp']['enabled'] is False
    engine = create_engine(f'sqlite:///{data_project / "app.db"}')
    try:
        with engine.connect() as connection:
            assert connection.execute(
                text('select count(*) from item_categories')).scalar() == 3
    finally:
        engine.dispose()
    # disabling core_platform is blocked while a dependent pack is enabled
    packs.enable_pack(data_project, 'warehouse_erp',
                      database=data_project / 'app.db')
    assert {item['name']: item['enabled']
            for item in packs.list_installed_packs(data_project)}[
                'warehouse_erp'] is True
    assert (data_project / 'pages/items.yaml').is_file()
    try:
        packs.disable_pack(data_project, 'core_platform')
        raise AssertionError('disable of required pack accepted')
    except packs.PackDependencyError:
        pass
    # a project page referencing the pack blocks uninstall
    write_yaml(data_project / 'pages/custom.yaml', {
        'key': 'custom.page',
        'version': 1,
        'status': 'published',
        'name': 'Custom',
        'page': {'title': 'Custom', 'tabs': [{
            'key': 'list', 'label': 'List', 'view': 'list', 'default': True}]},
        'views': {'list': {'type': 'list', 'query': 'q'}},
        'queries': {'q': {'summary': {
            'items': {'model': 'Items'}}}},
    })
    before = snapshot(data_project)
    try:
        packs.uninstall_pack(data_project, 'warehouse_erp',
                             keep_data=True, database=data_project / 'app.db')
        raise AssertionError('referenced pack uninstall accepted')
    except packs.PackReferenceError as exc:
        assert 'custom.yaml' in str(exc), str(exc)
    assert snapshot(data_project) == before
    (data_project / 'pages/custom.yaml').unlink()
    # data policy default refuses; keep_data removes specs but retains rows
    try:
        packs.uninstall_pack(data_project, 'warehouse_erp',
                             database=data_project / 'app.db')
        raise AssertionError('uninstall with data accepted by default')
    except packs.PackInstallError as exc:
        assert 'keep_data' in str(exc) or 'keep-data' in str(exc)
    kept = packs.uninstall_pack(data_project, 'warehouse_erp',
                                keep_data=True,
                                database=data_project / 'app.db')
    assert kept['kept_data'] is True and kept['dropped_tables'] == []
    assert 'warehouse_erp' not in packs.read_lockfile(data_project)['packs']
    engine = create_engine(f'sqlite:///{data_project / "app.db"}')
    try:
        with engine.connect() as connection:
            assert connection.execute(
                text('select count(*) from item_categories')).scalar() == 3
    finally:
        engine.dispose()
    # drop_data removes tables and data
    drop_project = TMP / 'drop-project'
    packs.install_pack(drop_project, ROOT / 'examples/warehouse_erp',
                       database=drop_project / 'app.db')
    dropped = packs.uninstall_pack(drop_project, 'warehouse_erp',
                                   drop_data=True,
                                   database=drop_project / 'app.db')
    assert 'items' in dropped['dropped_tables']
    engine = create_engine(f'sqlite:///{drop_project / "app.db"}')
    try:
        with engine.connect() as connection:
            exists = connection.execute(text(
                "select count(*) from sqlite_master where type='table' "
                "and name='items'")).scalar()
        assert exists == 0
    finally:
        engine.dispose()
    # manifest uninstall.data: keep automatically preserves table rows
    keep_pack = make_pack(registry, 'keeper', '1.0.0',
                          seed_rows=[{'code': 'K1', 'name': 'Keep me'}],
                          uninstall_data='keep')
    keep_project = TMP / 'keep-project'
    packs.install_pack(keep_project, keep_pack, database=keep_project / 'app.db')
    result = packs.uninstall_pack(keep_project, 'keeper',
                                  database=keep_project / 'app.db')
    assert result['kept_data'] is True
    print('OK disable/enable, references and keep/drop data policies are safe')

    # --- CLI uninstall/enable/disable smoke ---------------------------------
    cli_uninstall = subprocess.run(
        [sys.executable, str(ROOT / 'manage.py'), 'pack-uninstall',
         'warehouse_erp', '--root', str(local_project), '--keep-data'],
        cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert cli_uninstall.returncode == 0, cli_uninstall.stdout + cli_uninstall.stderr
    assert 'warehouse_erp' not in packs.read_lockfile(local_project)['packs']
    print('QF PACK SYSTEM TESTS PASSED')
finally:
    shutil.rmtree(TMP, ignore_errors=True)
