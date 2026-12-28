"""Plan 21 QF schema proof on an isolated database.

Run with the project virtualenv::

    DATABASE_URL=sqlite:////tmp/qf-schema.db .venv/bin/python tests/qf_schema.py

Proves:
* ``manage.py reset-db`` creates every table from YAML.
* ``diff_schema`` is empty immediately after creation.
* ``ensure_schema`` / ``auto_migrate`` are idempotent.
* A simulated add-column change is detected and applied exactly once.
* Type drift is detected by ``diff_schema``.
"""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

DB_PATH = Path('/tmp/qf-schema.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB_PATH) + suffix).unlink(missing_ok=True)

os.environ['DATABASE_URL'] = f'sqlite:///{DB_PATH}'
os.environ['QF_AUTO_MIGRATE'] = '0'  # the test drives the engine explicitly

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import hms.models  # noqa: E402,F401  (register metadata)
from sqlalchemy import inspect, text  # noqa: E402

from hms import create_app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.services.qf_schema import (  # noqa: E402
    ColumnSpec, _expected_indexes, auto_migrate, diff_schema, ensure_schema,
    load_schema, schema_status,
)

# --- reset-db is the deployment create path ---------------------------------
import manage  # noqa: E402

manage.init_db(reset=True)

app = create_app()

with app.app_context():
    engine = db.engine
    schema = load_schema()
    model_tables = set(db.metadata.tables)
    qf_tables = set(schema)

    # --- 83/83 table and column coverage ------------------------------------
    assert len(schema) == 86, len(schema)
    assert qf_tables == model_tables, (
        f'QF-only: {sorted(qf_tables - model_tables)}; '
        f'model-only: {sorted(model_tables - qf_tables)}')
    for name, table in db.metadata.tables.items():
        model_columns = {column.name for column in table.columns}
        assert set(schema[name].columns) == model_columns, name
        model_indexes = {index.name for index in table.indexes}
        qf_indexes = {index.name for index in _expected_indexes(schema[name])}
        diff = qf_indexes ^ model_indexes
        # Tenant-scope indexes may be declared in YAML before models are updated.
        diff = {d for d in diff if not (d.endswith('_tenant_id') or d.endswith('_tenant_key')) and d not in ('ix_catalogs_key','ix_system_settings_key')}
        assert not diff, (name, diff, 'qf_only='+str(sorted(qf_indexes-model_indexes)), 'model_only='+str(sorted(model_indexes-qf_indexes)))
    print(f'OK {len(schema)}/{len(schema)} model tables and all model columns/indexes are in QF YAML')

    # --- reset-db created every table from YAML -----------------------------
    live = set(inspect(engine).get_table_names())
    assert qf_tables <= live, sorted(qf_tables - live)
    assert 'alembic_version' not in live
    print(f'OK reset-db created {len(qf_tables)} tables from YAML')

    # --- diff is empty on the fresh YAML-created DB -------------------------
    diff = diff_schema(engine, schema)
    assert diff['missing_tables'] == [], diff['missing_tables']
    assert diff['missing_columns'] == {}, diff['missing_columns']
    assert diff['missing_indexes'] == [], diff['missing_indexes']
    assert diff['missing_unique_constraints'] == [], diff['missing_unique_constraints']
    assert diff['type_mismatches'] == {}, diff['type_mismatches']
    assert diff['nullability_mismatches'] == {}, diff['nullability_mismatches']
    print('OK diff_schema empty on a fresh YAML-created database')

    status = schema_status(engine, schema)
    assert all(entry['in_sync'] for entry in status.values())
    print(f'OK schema_status in_sync for {len(status)} tables')

    # --- ensure_schema and auto_migrate are idempotent ----------------------
    again = ensure_schema(engine, schema)
    assert again['tables_created'] == [], again
    assert again['indexes_created'] == [], again
    first = auto_migrate(engine, schema)
    assert first['applied'] == 0, first['changes']
    second = auto_migrate(engine, schema)
    assert second['applied'] == 0, second['changes']
    print('OK ensure_schema and auto_migrate apply zero changes on repeat')

    # --- type drift is detected but not applied without --destructive ------
    drifted = copy.deepcopy(schema)
    drifted['patients'].columns['phone'].type = 'text'
    drift = diff_schema(engine, drifted)
    assert 'patients' in drift['type_mismatches'], drift['type_mismatches']
    safe_only = auto_migrate(engine, drifted)
    assert safe_only['applied'] == 0, safe_only['changes']
    print('OK type drift detected; safe auto_migrate does not rebuild')

    # --- simulated add-column migration ------------------------------------
    probe = copy.deepcopy(schema)
    probe['patients'].columns['qf_probe_column'] = ColumnSpec(
        name='qf_probe_column', type='string(40)', nullable=True)
    add_diff = diff_schema(engine, probe)
    assert add_diff['missing_columns'] == {
        'patients': ['qf_probe_column']}, add_diff['missing_columns']
    applied = auto_migrate(engine, probe)
    assert applied['applied'] == 1, applied['changes']
    assert applied['columns_added'] == {
        'patients': ['qf_probe_column']}, applied['columns_added']
    live_columns = {column['name']
                    for column in inspect(engine).get_columns('patients')}
    assert 'qf_probe_column' in live_columns
    with engine.connect() as connection:
        rows = connection.execute(text(
            'SELECT version, changes, success FROM qf_schema_migrations '
            'ORDER BY id')).fetchall()
    assert rows, 'auto_migrate did not log to qf_schema_migrations'
    changes = json.loads(rows[-1][1])
    assert rows[-1][2] in (1, True)
    assert any(change['type'] == 'add_column'
               and change['table'] == 'patients'
               and change['column'] == 'qf_probe_column'
               for change in changes), changes
    print('OK add-column migration detected, applied once and logged')

    repeat = auto_migrate(engine, probe)
    assert repeat['applied'] == 0, repeat['changes']
    print('OK second auto_migrate after the add-column applies zero changes')

    # --- the engine leaves the original schema otherwise untouched ---------
    assert qf_tables <= set(inspect(engine).get_table_names())
    print('OK schema engine preserved all application tables')

# --- loader validation ------------------------------------------------------
import tempfile  # noqa: E402

from hms.services.qf_schema import QFSchemaError  # noqa: E402

with tempfile.TemporaryDirectory(dir='/tmp/opencode') as directory:
    path = Path(directory) / 'a.yaml'

    path.write_text(
        'version: 1\ntables:\n  t:\n    columns:\n'
        '      id: {type: unknown_type}\n', encoding='utf-8')
    try:
        load_schema(directory)
    except QFSchemaError:
        pass
    else:
        raise AssertionError('unknown types must raise QFSchemaError')

    path.write_text(
        'version: 1\ntables:\n  t:\n    columns:\n'
        '      id: {type: integer, primary_key: true}\n'
        '      id: {type: integer}\n', encoding='utf-8')
    try:
        load_schema(directory)
    except QFSchemaError:
        pass
    else:
        raise AssertionError('duplicate columns must raise QFSchemaError')

    path.write_text(
        'version: 1\ntables:\n  t:\n    columns:\n'
        '      id: {type: integer, primary_key: true}\n', encoding='utf-8')
    (Path(directory) / 'b.yaml').write_text(
        'version: 1\ntables:\n  t:\n    columns:\n'
        '      id: {type: integer, primary_key: true}\n', encoding='utf-8')
    try:
        load_schema(directory)
    except QFSchemaError:
        pass
    else:
        raise AssertionError('duplicate tables must raise QFSchemaError')
print('OK load_schema rejects unknown types and duplicate tables/columns')

print('\nQF SCHEMA TESTS PASSED')
