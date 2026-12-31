"""QF migration and database versioning proof on an isolated database.

Run with the project virtualenv::

    .venv/bin/python tests/qf_db_versioning.py
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, inspect, text

from hms.services.qf_migrations import (
    QFMigrationError, apply, create_migration, db_version, load_migrations,
    pending, status,
)

DB_PATH = Path('/tmp/qf-db-versioning.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB_PATH) + suffix).unlink(missing_ok=True)
engine = create_engine(f'sqlite:///{DB_PATH}')

MIGRATIONS = Path('/tmp/opencode/qf-versioning-migrations')
shutil.rmtree(MIGRATIONS, ignore_errors=True)
MIGRATIONS.mkdir(parents=True, exist_ok=True)

(MIGRATIONS / '0001-baseline.yaml').write_text(
    'id: 0001-baseline\n'
    'description: Versioning proof baseline\n'
    'operations:\n'
    '  - type: create_table\n'
    '    table: qfv_items\n'
    '    columns:\n'
    '      id: {type: integer, primary_key: true, autoincrement: true}\n'
    '      name: {type: string(80), nullable: false}\n'
    '      status: {type: string(20)}\n',
    encoding='utf-8')

created = create_migration('add-status-index', description='Add status index',
                           directory=MIGRATIONS)
assert created.name == '0002-add-status-index.yaml', created
created.write_text(
    'id: 0002-add-status-index\n'
    'description: Add status index\n'
    'operations:\n'
    '  - type: create_index\n'
    '    table: qfv_items\n'
    '    index: {name: ix_qfv_items_status, columns: [status]}\n',
    encoding='utf-8')

migrations = load_migrations(MIGRATIONS)
assert [m.id for m in migrations] == ['0001-baseline', '0002-add-status-index']
assert all(len(m.checksum) == 64 for m in migrations)

# Plan-only dry run does not mutate the database or ledger.
plan = apply(engine, schema={}, directory=MIGRATIONS, dry_run=True)
assert plan['dry_run'] is True
assert plan['applied'] == ['0001-baseline', '0002-add-status-index'], plan
assert not inspect(engine).has_table('qfv_items')
assert pending(engine, MIGRATIONS) and len(pending(engine, MIGRATIONS)) == 2
print('OK migration dry-run plans without mutating schema or ledger')

# Real apply creates schema, index and records checksummed ledger entries.
applied = apply(engine, schema={}, directory=MIGRATIONS)
assert applied['applied'] == ['0001-baseline', '0002-add-status-index']
assert inspect(engine).has_table('qfv_items')
assert any(index['name'] == 'ix_qfv_items_status'
           for index in inspect(engine).get_indexes('qfv_items'))
version = db_version(engine, MIGRATIONS)
assert version['current'] == '0002-add-status-index', version
assert version['head'] == '0002-add-status-index', version
assert version['in_sync'] is True and version['outdated'] is False, version
print('OK apply creates schema and db_version reports current=head in sync')

# Declarative data backfill: dry-run first, then apply.
created3 = create_migration('backfill-status', directory=MIGRATIONS)
assert created3.name == '0003-backfill-status.yaml', created3
created3.write_text(
    'id: 0003-backfill-status\n'
    'description: Backfill missing statuses\n'
    'operations:\n'
    '  - type: backfill\n'
    '    table: qfv_items\n'
    '    where:\n'
    '      - {field: status, op: eq, value: null}\n'
    '    set:\n'
    '      status: {expr: "\'active\'"}\n',
    encoding='utf-8')
with engine.begin() as connection:
    connection.execute(text(
        "INSERT INTO qfv_items (name, status) VALUES ('alpha', NULL), ('beta', NULL)"))
plan = apply(engine, schema={}, directory=MIGRATIONS, dry_run=True)
assert plan['applied'] == ['0003-backfill-status'], plan
assert plan['data_changes'][0]['matched'] == 2, plan['data_changes']
assert plan['data_changes'][0]['would_update'] == 2
with engine.connect() as connection:
    assert connection.execute(text(
        "SELECT count(*) FROM qfv_items WHERE status IS NULL")).scalar() == 2
real = apply(engine, schema={}, directory=MIGRATIONS)
assert real['applied'] == ['0003-backfill-status'], real
assert real['data_changes'][0]['updated'] == 2, real['data_changes']
with engine.connect() as connection:
    assert connection.execute(text(
        "SELECT count(*) FROM qfv_items WHERE status = 'active'")).scalar() == 2
assert db_version(engine, MIGRATIONS)['current'] == '0003-backfill-status'
print('OK backfill dry-run and apply update matching rows deterministically')

# Editing an applied migration file is detected as checksum drift.
(MIGRATIONS / '0001-baseline.yaml').write_text(
    (MIGRATIONS / '0001-baseline.yaml').read_text(encoding='utf-8')
    + '# edited after apply\n', encoding='utf-8')
drift = status(engine, MIGRATIONS)
assert drift['checksum_mismatches'] == ['0001-baseline'], drift['checksum_mismatches']
assert drift['in_sync'] is False
assert db_version(engine, MIGRATIONS)['in_sync'] is False
print('OK checksum drift on an applied migration is detected')

# Invalid data-migration specs fail validation with readable errors.
bad_dir = Path(tempfile.mkdtemp(dir='/tmp/opencode'))
try:
    (bad_dir / '0001-bad.yaml').write_text(
        'id: 0001-bad\ndescription: bad\noperations:\n'
        '  - {type: backfill, table: qfv_items, set: {}}\n', encoding='utf-8')
    try:
        load_migrations(bad_dir)
    except QFMigrationError as exc:
        assert 'non-empty set' in str(exc), exc
    else:
        raise AssertionError('empty backfill set must be rejected')
finally:
    shutil.rmtree(bad_dir, ignore_errors=True)
print('OK malformed backfill specs are rejected')

print('QF DB VERSIONING TESTS PASSED')
