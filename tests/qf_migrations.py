"""Declarative migration registry proof on an isolated database (Plan 21 §6).

Run with the project virtualenv::

    .venv/bin/python tests/qf_migrations.py

Proves, on ``/tmp/qf-migrations.db`` only:
* the 0001 baseline creates the 67-table schema, is recorded once and a second
  apply is a no-op;
* a simulated add-column migration is detected, applied once and recorded;
* a destructive type change is skipped without ``allow_destructive`` and
  applied with it;
* duplicate/gapped/invalid migration ids and malformed operations raise a
  readable ``QFMigrationError``;
* ``manage.py schema-migration-status`` / ``schema-migrate`` work.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path('/tmp/qf-migrations.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB_PATH) + suffix).unlink(missing_ok=True)

os.environ['DATABASE_URL'] = f'sqlite:///{DB_PATH}'
os.environ['QF_AUTO_MIGRATE'] = '0'

sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, inspect  # noqa: E402

from hms.services.qf_migrations import (  # noqa: E402
    QFMigrationError, apply, load_migrations, pending, status,
)
from hms.services.qf_schema import diff_schema, load_schema  # noqa: E402


def expect_error(function, needle: str) -> str:
    try:
        function()
    except QFMigrationError as exc:
        message = str(exc)
        assert needle in message, f'expected {needle!r} in: {message}'
        return message
    raise AssertionError(f'expected QFMigrationError containing {needle!r}')


engine = create_engine(f'sqlite:///{DB_PATH}')

# --- the canonical registry is valid and ordered ----------------------------
migrations = load_migrations()
assert [migration.id for migration in migrations] == [
    '0001-baseline', '0002-wave1-modules', '0003-critical-care', '0004-lab-pipeline', '0005-radiology-reports', '0006-blood-bank', '0007-reporting-platform', '0008-platform-jobs-notifications'], migrations
baseline = migrations[0]
assert len(baseline.operations) == 67, len(baseline.operations)
assert all(op['type'] == 'create_table' for op in baseline.operations)
assert not baseline.destructive
print('OK registry loads one ordered migration with 67 create_table operations')

# --- baseline is pending on an empty database -------------------------------
assert [migration.id for migration in pending(engine)] == [
    '0001-baseline', '0002-wave1-modules', '0003-critical-care', '0004-lab-pipeline', '0005-radiology-reports', '0006-blood-bank', '0007-reporting-platform', '0008-platform-jobs-notifications']
fresh_status = status(engine)
assert fresh_status['pending'] == ['0001-baseline', '0002-wave1-modules', '0003-critical-care', '0004-lab-pipeline', '0005-radiology-reports', '0006-blood-bank', '0007-reporting-platform', '0008-platform-jobs-notifications'], fresh_status
assert not fresh_status['in_sync']

# --- baseline applies once --------------------------------------------------
first = apply(engine)
assert first['applied'] == ['0001-baseline', '0002-wave1-modules', '0003-critical-care', '0004-lab-pipeline', '0005-radiology-reports', '0006-blood-bank', '0007-reporting-platform', '0008-platform-jobs-notifications'], first
assert first['failed'] == [] and first['skipped'] == [], first
assert len(first['tables_created']) == 89, first['tables_created']
live = set(inspect(engine).get_table_names())
assert set(load_schema()) <= live, sorted(set(load_schema()) - live)
print('OK baseline applied once: 89 tables created from table specs')

applied_status = status(engine)
assert applied_status['in_sync'], applied_status
assert applied_status['applied'] == ['0001-baseline', '0002-wave1-modules', '0003-critical-care', '0004-lab-pipeline', '0005-radiology-reports', '0006-blood-bank', '0007-reporting-platform', '0008-platform-jobs-notifications'], applied_status
assert applied_status['pending'] == [] and applied_status['failed'] == []
baseline_changes = applied_status['migrations'][0]['changes']
assert baseline_changes[0]['type'] == 'migration'
assert baseline_changes[0]['id'] == '0001-baseline'
assert sum(1 for change in baseline_changes
           if change['type'] == 'create_table') == 67
print('OK baseline recorded with its 67-operation change set')

# --- a second apply is a no-op ---------------------------------------------
second = apply(engine)
assert second['applied'] == [], second
assert pending(engine) == []
assert status(engine)['in_sync']
print('OK second apply is a no-op')

# --- the CLI sees the same applied history ----------------------------------
env = {**os.environ, 'DATABASE_URL': f'sqlite:///{DB_PATH}',
       'QF_AUTO_MIGRATE': '0'}
status_run = subprocess.run(
    [sys.executable, str(ROOT / 'manage.py'), 'schema-migration-status'],
    cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=120)
assert status_run.returncode == 0, status_run.stderr
assert '0001-baseline' in status_run.stdout, status_run.stdout
assert 'in sync' in status_run.stdout, status_run.stdout
migrate_run = subprocess.run(
    [sys.executable, str(ROOT / 'manage.py'), 'schema-migrate'],
    cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=120)
assert migrate_run.returncode == 0, migrate_run.stderr
assert 'already applied' in migrate_run.stdout, migrate_run.stdout
print('OK manage.py schema-migration-status / schema-migrate work')

# --- a simulated add-column migration --------------------------------------
with tempfile.TemporaryDirectory(dir='/tmp/opencode') as directory:
    directory = Path(directory)
    # 0001 is already applied, so only 0002 is pending; keep ids contiguous.
    (directory / '0001-baseline.yaml').write_text(
        'id: 0001-baseline\ndescription: Initial 67-table schema\n'
        'operations:\n  - {type: create_table, table: patients}\n',
        encoding='utf-8')
    (directory / '0002-add-qf-probe.yaml').write_text(
        'id: 0002-add-qf-probe\n'
        'description: Add a probe column to patients\n'
        'operations:\n'
        '  - {type: add_column, table: patients,\n'
        '     column: {name: qf_probe_column, type: string(40)}}\n',
        encoding='utf-8')

    probe_pending = pending(engine, directory)
    assert [migration.id for migration in probe_pending] == ['0002-add-qf-probe'], \
        probe_pending
    probe = apply(engine, directory=directory)
    assert probe['applied'] == ['0002-add-qf-probe'], probe
    assert probe['columns_added'] == {'patients': ['qf_probe_column']}, probe
    live_columns = {column['name']
                    for column in inspect(engine).get_columns('patients')}
    assert 'qf_probe_column' in live_columns

    probe_status = status(engine, directory)
    assert probe_status['applied'] == ['0001-baseline', '0002-add-qf-probe']
    assert probe_status['in_sync'], probe_status
    probe_changes = probe_status['migrations'][1]['changes']
    assert any(change['type'] == 'add_column'
               and change.get('column', {}).get('name') == 'qf_probe_column'
               for change in probe_changes), probe_changes

    repeat = apply(engine, directory=directory)
    assert repeat['applied'] == [], repeat
    assert pending(engine, directory=directory) == []
    print('OK add-column migration detected, applied once, recorded and idempotent')

# --- a destructive type change is gated ------------------------------------
drifted = load_schema()
drifted['patients'].columns['phone'].type = 'text'
assert 'patients' in diff_schema(engine, drifted)['type_mismatches']

with tempfile.TemporaryDirectory(dir='/tmp/opencode') as directory:
    directory = Path(directory)
    (directory / '0001-baseline.yaml').write_text(
        'id: 0001-baseline\ndescription: Initial 67-table schema\n'
        'operations:\n  - {type: create_table, table: patients}\n',
        encoding='utf-8')
    (directory / '0002-rebuild-phone.yaml').write_text(
        'id: 0002-rebuild-phone\n'
        'description: Change patients.phone to text\n'
        'operations:\n'
        '  - {type: rebuild_table, table: patients, reason: type-change}\n',
        encoding='utf-8')

    gated = apply(engine, schema=drifted, directory=directory)
    assert gated['applied'] == [], gated
    assert [entry['id'] for entry in gated['skipped']] == ['0002-rebuild-phone'], gated
    assert 'allow_destructive' in gated['skipped'][0]['reason']
    assert [migration.id for migration in pending(engine, directory)] == [
        '0002-rebuild-phone']
    assert 'patients' in diff_schema(engine, drifted)['type_mismatches']
    print('OK destructive rebuild skipped without allow_destructive')

    allowed = apply(engine, allow_destructive=True, schema=drifted,
                    directory=directory)
    assert allowed['applied'] == ['0002-rebuild-phone'], allowed
    assert allowed['tables_rebuilt'] == ['patients'], allowed
    assert 'patients' not in diff_schema(engine, drifted)['type_mismatches']
    phone_type = next(column['type'] for column in inspect(engine).get_columns(
        'patients') if column['name'] == 'phone')
    assert 'char' not in str(phone_type).lower(), phone_type
    assert status(engine, directory)['in_sync']
    print('OK destructive rebuild applied with allow_destructive and recorded')

# --- loader validation ------------------------------------------------------
with tempfile.TemporaryDirectory(dir='/tmp/opencode') as directory:
    directory = Path(directory)

    (directory / '0001-alpha.yaml').write_text(
        'id: 0001-alpha\ndescription: a\noperations:\n'
        '  - {type: create_table, table: patients}\n', encoding='utf-8')
    (directory / '0001-beta.yaml').write_text(
        'id: 0001-beta\ndescription: b\noperations:\n'
        '  - {type: create_table, table: patients}\n', encoding='utf-8')
    message = expect_error(lambda: load_migrations(directory),
                           'duplicate migration number')
    print(f'OK duplicate id rejected: {message}')

    (directory / '0001-beta.yaml').unlink()
    (directory / '0003-gap.yaml').write_text(
        'id: 0003-gap\ndescription: c\noperations:\n'
        '  - {type: create_table, table: patients}\n', encoding='utf-8')
    message = expect_error(lambda: load_migrations(directory), 'contiguous')
    print(f'OK id gap rejected: {message}')

    (directory / '0003-gap.yaml').write_text(
        'id: 0002-gap\ndescription: c\noperations:\n'
        '  - {type: create_table, table: patients}\n', encoding='utf-8')
    message = expect_error(lambda: load_migrations(directory), 'must match the id')
    print(f'OK file/id mismatch rejected: {message}')

    (directory / '0002-gap.yaml').write_text(
        'id: 0002-gap\ndescription: c\noperations:\n'
        '  - {type: drop_everything, table: patients}\n', encoding='utf-8')
    message = expect_error(lambda: load_migrations(directory),
                           'unknown operation type')
    print(f'OK unknown operation rejected: {message}')

    (directory / '0002-gap.yaml').write_text(
        'id: 0002-gap\ndescription: c\noperations:\n'
        '  - {type: add_column, table: patients, column: {name: broken}}\n',
        encoding='utf-8')
    message = expect_error(lambda: load_migrations(directory), 'missing type')
    print(f'OK malformed add_column rejected: {message}')

    (directory / '0002-gap.yaml').write_text(
        'id: 0002-gap\ndescription: c\noperations: []\n', encoding='utf-8')
    message = expect_error(lambda: load_migrations(directory),
                           'non-empty list')
    print(f'OK empty operations rejected: {message}')

print('\nQF MIGRATION TESTS PASSED')
