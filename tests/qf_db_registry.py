"""Consolidated DB registry proof (Plan 21 / Plan 23).

Run with the project virtualenv::

    .venv/bin/python tests/qf_db_registry.py

Proves:
* ``qf/db/manifest.yaml`` loads 104 tables as 31 core / 57 healthcare / 16 accounting.
* Every relation resolves and every relation FK column exists.
* No duplicate tables or relations are reported as valid input.
* ``hms.services.qf_schema`` reads its tables from ``qf/db``.
* A deliberately broken registry raises a readable ``QFDBError``.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hms.services import qf_db  # noqa: E402
from hms.services.qf_schema import load_schema  # noqa: E402

RELATION_TYPES = {'belongs_to', 'has_many', 'many_to_many'}

# --- the registry loads and validates ---------------------------------------
manifest = qf_db.load_manifest()
assert manifest['name'] == 'hms-db', manifest

tables, table_sources = qf_db.load_tables(include_sources=True)
relations, relation_sources = qf_db.load_relations(include_sources=True)

assert len(tables) == 104, len(tables)
assert len(relations) > 100, len(relations)
assert all(str(source).startswith('tables/') for source in table_sources.values()), (
    set(table_sources.values()))
assert all(str(source).startswith('relations/')
           for source in relation_sources.values()), set(relation_sources.values())

summary = qf_db.validate()
assert summary['tables'] == 104, summary['tables']
assert summary['relations'] == len(relations), summary['relations']
assert summary['packs'] == {'core': 31, 'healthcare': 57, 'accounting': 16}, summary['packs']
print(f'OK registry: {summary["tables"]} tables '
      f'({summary["packs"]["core"]} core / '
      f'{summary["packs"]["healthcare"]} healthcare / '
      f'{summary["packs"]["accounting"]} accounting), '
      f'{summary["relations"]} relations')

assert qf_db.pack_for_table('users') == 'core'
assert qf_db.pack_for_table('patients') == 'healthcare'
assert qf_db.pack_for_table('workflow_instances') == 'core'
print('OK pack_for_table assigns core and healthcare tables consistently')

# --- every relation resolves ------------------------------------------------
column_sets = {name: set(spec['columns']) for name, spec in tables.items()}
type_counts: dict[str, int] = {}
for name, relation in relations.items():
    where = f'{relation_sources[name]}:{name}'
    relation_type = relation.get('type')
    assert relation_type in RELATION_TYPES, (where, relation_type)
    type_counts[relation_type] = type_counts.get(relation_type, 0) + 1
    source = relation.get('from')
    target = relation.get('to')
    assert source in tables, (where, 'from', source)
    assert target in tables, (where, 'to', target)

    if relation_type == 'many_to_many':
        assert relation.get('secondary') in tables, (where, 'secondary')
        continue
    foreign_key = relation.get('foreign_key')
    columns = ([foreign_key] if isinstance(foreign_key, str)
               else list(foreign_key))
    assert columns, (where, 'foreign_key')
    holder = source if relation_type == 'belongs_to' else target
    for column in columns:
        assert column in column_sets[holder], (
            where, 'foreign key column', column, 'not on', holder)
print(f'OK all {len(relations)} relations resolve '
      f'({", ".join(f"{key}={value}" for key, value in sorted(type_counts.items()))})')

# --- qf_schema reads the same source of truth -------------------------------
schema = load_schema()
assert len(schema) == 104, len(schema)
assert set(schema) == set(tables), (set(schema) ^ set(tables))
assert all(spec.source.startswith('tables/') for spec in schema.values()), {
    spec.source for spec in schema.values()}
print('OK qf_schema.load_schema reads all 104 tables from qf/db/tables')

# --- a broken registry fails loudly ----------------------------------------
with tempfile.TemporaryDirectory(dir='/tmp/opencode') as directory:
    base = Path(directory)
    (base / 'manifest.yaml').write_text(
        'version: 1\n'
        'paths:\n'
        '  tables: .\n'
        '  relations: .\n'
        'packs:\n'
        '  core:\n'
        '    tables: [broken.yaml]\n'
        '    relations: [broken_relations.yaml]\n',
        encoding='utf-8')
    (base / 'broken.yaml').write_text(
        'version: 1\n'
        'tables:\n'
        '  orphan:\n'
        '    columns:\n'
        '      id: {type: integer, primary_key: true}\n'
        '      ghost_id: {type: integer}\n'
        '    foreign_keys:\n'
        '      - {columns: [ghost_id], target: nowhere.id}\n',
        encoding='utf-8')
    (base / 'broken_relations.yaml').write_text(
        'version: 1\n'
        'relations:\n'
        '  orphan_ghost:\n'
        '    type: belongs_to\n'
        '    from: orphan\n'
        '    to: nowhere\n'
        '    foreign_key: ghost_id\n',
        encoding='utf-8')

    try:
        qf_db.validate(base / 'manifest.yaml')
    except qf_db.QFDBError as exc:
        message = str(exc)
        assert 'foreign key target table' in message, message
        assert 'nowhere' in message, message
        assert 'broken.yaml:orphan' in message, message
        assert 'broken_relations.yaml:orphan_ghost' in message, message
        print('OK broken registry raises QFDBError with file/table context')
    else:
        raise AssertionError('a broken registry must raise QFDBError')

# --- duplicates are rejected, not silently merged --------------------------
with tempfile.TemporaryDirectory(dir='/tmp/opencode') as directory:
    base = Path(directory)
    (base / 'manifest.yaml').write_text(
        'version: 1\n'
        'paths:\n'
        '  tables: .\n'
        '  relations: .\n'
        'packs:\n'
        '  core:\n'
        '    tables: [a.yaml, b.yaml]\n'
        '    relations: [r.yaml]\n',
        encoding='utf-8')
    table_yaml = (
        'version: 1\n'
        'tables:\n'
        '  duplicate:\n'
        '    columns:\n'
        '      id: {type: integer, primary_key: true}\n')
    (base / 'a.yaml').write_text(table_yaml, encoding='utf-8')
    (base / 'b.yaml').write_text(table_yaml, encoding='utf-8')
    (base / 'r.yaml').write_text('version: 1\nrelations: {}\n', encoding='utf-8')
    try:
        qf_db.load_tables(base / 'manifest.yaml')
    except qf_db.QFDBError as exc:
        assert 'duplicate table' in str(exc), str(exc)
        assert 'b.yaml:duplicate' in str(exc), str(exc)
        print('OK duplicate table raises QFDBError with both file names')
    else:
        raise AssertionError('duplicate tables must raise QFDBError')

# --- duplicate relations are rejected too ----------------------------------
with tempfile.TemporaryDirectory(dir='/tmp/opencode') as directory:
    base = Path(directory)
    (base / 'manifest.yaml').write_text(
        'version: 1\n'
        'paths:\n'
        '  tables: .\n'
        '  relations: .\n'
        'packs:\n'
        '  core:\n'
        '    tables: [t.yaml]\n'
        '    relations: [r1.yaml, r2.yaml]\n',
        encoding='utf-8')
    (base / 't.yaml').write_text(
        'version: 1\n'
        'tables:\n'
        '  parent:\n'
        '    columns:\n'
        '      id: {type: integer, primary_key: true}\n'
        '  child:\n'
        '    columns:\n'
        '      id: {type: integer, primary_key: true}\n'
        '      parent_id: {type: integer}\n', encoding='utf-8')
    relation_yaml = (
        'version: 1\n'
        'relations:\n'
        '  child_parent:\n'
        '    type: belongs_to\n'
        '    from: child\n'
        '    to: parent\n'
        '    foreign_key: parent_id\n')
    (base / 'r1.yaml').write_text(relation_yaml, encoding='utf-8')
    (base / 'r2.yaml').write_text(relation_yaml, encoding='utf-8')
    try:
        qf_db.load_relations(base / 'manifest.yaml')
    except qf_db.QFDBError as exc:
        assert 'duplicate relation' in str(exc), str(exc)
        assert 'r2.yaml:child_parent' in str(exc), str(exc)
        print('OK duplicate relation raises QFDBError with both file names')
    else:
        raise AssertionError('duplicate relations must raise QFDBError')

print('\nQF DB REGISTRY TESTS PASSED')
