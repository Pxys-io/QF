"""QF Builder Pack Manager test (issue #4).

Drives the builder UI end to end: registry listing, install from local path and
archive, validate, deterministic lockfile, disable/enable, upgrade and safe
uninstall with keep-data.

Run from the repo root::

    .venv/bin/python tests/qf_builder_packs.py
"""
from __future__ import annotations

import io
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix='qf-builder-packs-', dir='/tmp/opencode'))
PROJECTS = TMP / 'projects'
DB = TMP / 'builder.sqlite'
for suffix in ('', '-wal', '-shm'):
    Path(str(DB) + suffix).unlink(missing_ok=True)
os.environ['QF_PROJECTS_DIR'] = str(PROJECTS)
os.environ['DATABASE_URL'] = f'sqlite:///{DB}'
os.environ['QF_AUTO_MIGRATE'] = '0'
for key in ('QF_APP_DIR', 'QF_DB_DIR', 'QF_DB_MANIFEST', 'QF_PAGES_DIR',
            'QF_SERVICES_DIR', 'QF_SEED_PROFILE', 'QF_PACKS'):
    os.environ.pop(key, None)
subprocess.run([sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
               cwd=ROOT, env=os.environ, check=True, capture_output=True)
sys.path.insert(0, str(ROOT))

from qf_builder_app import create_builder_app  # noqa: E402
from hms.services import qf_builder, qf_packs  # noqa: E402
from hms.services.qf_packs import PackError  # noqa: E402


def write_yaml(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding='utf-8')


def make_upgrade_pack(registry: Path, name: str, version: str, *,
                      broken: bool = False) -> Path:
    root = registry / name / version
    migrations = ['qf/db/migrations/0001-init.yaml']
    table = f'{name}_items'
    manifest = {
        'name': name, 'version': version, 'qf': '>=1.0.0 <2.0.0',
        'dependencies': {}, 'tables': ['qf/db/tables/items.yaml'],
        'relations': [], 'migrations': list(migrations),
        'permissions': ['qf/db/permissions/crud.yaml',
                        'qf/db/permissions/rules.yaml'],
        'pages': [], 'queries': [], 'commands': [], 'services': [],
        'seeds': [], 'connectors': [], 'assets': [],
        'uninstall': {'data': 'refuse'},
    }
    if version != '1.0.0':
        manifest['migrations'].append('qf/db/migrations/0002-note.yaml')
    write_yaml(root / 'pack.yaml', manifest)
    write_yaml(root / 'qf/db/tables/items.yaml', {
        'version': 1,
        'tables': {table: {'columns': {
            'id': {'type': 'integer', 'primary_key': True,
                   'autoincrement': True},
            'code': {'type': 'string(40)', 'nullable': False},
        }}},
    })
    write_yaml(root / 'qf/db/permissions/crud.yaml', {
        'version': 1, 'tables': {table: {
            'read': ['Admin'], 'create': ['Admin'],
            'update': ['Admin'], 'delete': ['Admin']}}})
    write_yaml(root / 'qf/db/permissions/rules.yaml', {
        'version': 1, 'rules': {table: "actor.has('manage_system')"},
        'fields': {}})
    write_yaml(root / 'qf/db/migrations/0001-init.yaml', {
        'id': '0001-init', 'description': 'init',
        'operations': [{'type': 'create_table', 'table': table}]})
    if version != '1.0.0':
        target_table = 'missing_table' if broken else table
        write_yaml(root / 'qf/db/migrations/0002-note.yaml', {
            'id': '0002-note', 'description': 'add note',
            'operations': [{
                'type': 'add_column', 'table': target_table,
                'column': {'name': 'note', 'type': 'string(60)'}}]})
    qf_packs.load_manifest_file(root)
    return root


try:
    app = create_builder_app()
    app.config['WTF_CSRF_ENABLED'] = False
    client = app.test_client()
    login = client.post('/builder/auth/login',
                        data={'username': 'admin', 'password': 'admin123'},
                        follow_redirects=False)
    assert login.status_code == 302, login.status_code

    response = client.post('/builder/projects',
                           data={'name': 'Pack UI', 'slug': 'pack-ui'},
                           follow_redirects=False)
    assert response.status_code == 302
    project_root = PROJECTS / 'pack-ui'

    # --- pack manager renders registry + CSRF-protected forms --------------
    page = client.get('/builder/pack-ui/packs')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    for marker in ('Installed packs', 'core_platform', 'healthcare',
                   'warehouse_erp', 'qf/packs.lock.yaml', 'csrf_token'):
        assert marker in html, f'missing {marker!r} in Pack Manager page'
    assert client.get('/builder/pack-ui').status_code == 200
    print('OK Pack Manager panel lists installed and registry packs')

    # --- install local path via UI -----------------------------------------
    response = client.post('/builder/pack-ui/packs/install', data={
        'source': str(ROOT / 'examples/warehouse_erp'), 'apply': '1',
    }, follow_redirects=True)
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'Installed pack(s)' in html and 'warehouse_erp' in html, html[:500]
    lock = qf_packs.read_lockfile(project_root)
    assert sorted(lock['packs']) == ['core_platform', 'warehouse_erp'], lock
    assert all(entry.get('checksum') for entry in lock['packs'].values())
    assert (project_root / 'pages/items.yaml').is_file()
    validation = qf_builder.validate_project('pack-ui')
    assert validation['ok'], validation
    connection = sqlite3.connect(project_root / 'app.db')
    try:
        count = connection.execute(
            'select count(*) from item_categories').fetchone()[0]
    finally:
        connection.close()
    assert count == 3, count
    print('OK builder installs a local pack, applies migrations/seeds and locks')

    # --- validate + deterministic lockfile controls ------------------------
    response = client.post('/builder/pack-ui/packs/validate', data={},
                           follow_redirects=True)
    assert response.status_code == 200
    assert 'valid' in response.get_data(as_text=True).lower()
    before = (project_root / 'qf/packs.lock.yaml').read_bytes()
    response = client.post('/builder/pack-ui/packs/lock', data={},
                           follow_redirects=True)
    assert response.status_code == 200
    assert 'Lockfile updated' in response.get_data(as_text=True)
    assert (project_root / 'qf/packs.lock.yaml').read_bytes() == before
    print('OK builder validate and lockfile controls work')

    # --- disable / enable via UI (pages removed/restored, data kept) -------
    response = client.post('/builder/pack-ui/packs/warehouse_erp/disable',
                           follow_redirects=True)
    assert response.status_code == 200
    assert 'Disabled pack warehouse_erp' in response.get_data(as_text=True)
    assert not (project_root / 'pages/items.yaml').exists()
    assert {item['name']: item['enabled']
            for item in qf_packs.list_installed_packs(project_root)}[
                'warehouse_erp'] is False
    connection = sqlite3.connect(project_root / 'app.db')
    try:
        assert connection.execute(
            'select count(*) from item_categories').fetchone()[0] == 3
    finally:
        connection.close()
    response = client.post('/builder/pack-ui/packs/warehouse_erp/enable',
                           follow_redirects=True)
    assert response.status_code == 200
    assert 'Enabled pack warehouse_erp' in response.get_data(as_text=True)
    assert (project_root / 'pages/items.yaml').is_file()
    assert {item['name']: item['enabled']
            for item in qf_packs.list_installed_packs(project_root)}[
                'warehouse_erp'] is True
    print('OK builder disable/enable removes pages, keeps data and restores')

    # --- export + archive import into another project ----------------------
    response = client.get('/builder/pack-ui/packs/warehouse_erp/export')
    assert response.status_code == 200
    assert response.data[:2] == b'PK'
    archive = response.data
    response = client.post('/builder/projects',
                           data={'name': 'Imported UI', 'slug': 'imported-ui'},
                           follow_redirects=False)
    assert response.status_code == 302
    response = client.post(
        '/builder/imported-ui/packs/import',
        data={'archive': (io.BytesIO(archive), 'warehouse_erp.zip')},
        content_type='multipart/form-data', follow_redirects=True)
    assert response.status_code == 200
    assert 'Imported pack(s)' in response.get_data(as_text=True)
    imported_lock = qf_packs.read_lockfile(PROJECTS / 'imported-ui')
    assert sorted(imported_lock['packs']) == ['core_platform', 'warehouse_erp']
    assert imported_lock['packs']['warehouse_erp']['checksum'] == \
        lock['packs']['warehouse_erp']['checksum']
    assert qf_builder.validate_project('imported-ui')['ok']
    print('OK builder export/import round-trips a pack archive')

    # --- upgrade + failed upgrade rollback via UI --------------------------
    registry = TMP / 'registry'
    make_upgrade_pack(registry, 'starter', '1.0.0')
    make_upgrade_pack(registry, 'starter', '2.0.0')
    make_upgrade_pack(registry, 'starter', '3.0.0', broken=True)
    starter_pack = registry / 'starter' / '1.0.0'
    response = client.post('/builder/imported-ui/packs/install', data={
        'source': str(starter_pack), 'apply': '1',
    }, follow_redirects=True)
    assert 'Installed pack(s)' in response.get_data(as_text=True)
    response = client.post('/builder/imported-ui/packs/upgrade', data={
        'name': 'starter', 'version': '2.0.0',
        'registry': str(registry),
    }, follow_redirects=True)
    assert response.status_code == 200
    assert 'Upgraded starter' in response.get_data(as_text=True)
    imported_root = PROJECTS / 'imported-ui'
    assert qf_packs.read_lockfile(imported_root)['packs']['starter'][
        'version'] == '2.0.0'
    connection = sqlite3.connect(imported_root / 'app.db')
    try:
        columns = [row[1] for row in connection.execute(
            'pragma table_info(starter_items)').fetchall()]
    finally:
        connection.close()
    assert 'note' in columns, columns
    before = sorted(
        (p.relative_to(imported_root).as_posix(), p.read_bytes())
        for p in imported_root.rglob('*') if p.is_file())
    response = client.post('/builder/imported-ui/packs/upgrade', data={
        'name': 'starter', 'version': '>=3.0.0',
        'registry': str(registry),
    }, follow_redirects=True)
    assert response.status_code == 200
    assert 'Pack upgrade failed' in response.get_data(as_text=True)
    after = sorted(
        (p.relative_to(imported_root).as_posix(), p.read_bytes())
        for p in imported_root.rglob('*') if p.is_file())
    assert before == after, 'failed builder upgrade mutated the project'
    assert qf_packs.read_lockfile(imported_root)['packs']['starter'][
        'version'] == '2.0.0'
    print('OK builder upgrade applies migrations and rolls back failures')

    # --- safe uninstall via UI: data refusal, keep-data, dependent refusal --
    response = client.post('/builder/pack-ui/packs/uninstall', data={
        'name': 'warehouse_erp',
    }, follow_redirects=True)
    assert response.status_code == 200
    assert 'contain data' in response.get_data(as_text=True)
    response = client.post('/builder/pack-ui/packs/uninstall', data={
        'name': 'core_platform',
    }, follow_redirects=True)
    assert 'required by' in response.get_data(as_text=True)
    response = client.post('/builder/pack-ui/packs/uninstall', data={
        'name': 'warehouse_erp', 'keep_data': '1',
    }, follow_redirects=True)
    assert 'Uninstalled pack warehouse_erp (data kept)' in \
        response.get_data(as_text=True)
    assert sorted(qf_packs.read_lockfile(project_root)['packs']) == [
        'core_platform']
    connection = sqlite3.connect(project_root / 'app.db')
    try:
        assert connection.execute(
            'select count(*) from item_categories').fetchone()[0] == 3
    finally:
        connection.close()
    print('OK builder uninstall enforces references and keep-data policy')
    print('QF BUILDER PACK MANAGER TESTS PASSED')
finally:
    shutil.rmtree(TMP, ignore_errors=True)
