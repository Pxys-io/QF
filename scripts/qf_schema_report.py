#!/usr/bin/env python3
"""Report QF schema coverage: YAML definitions versus SQLAlchemy models.

This is the human-readable companion to ``tests/qf_schema.py``. It is
read-only and does not touch the database.

    .venv/bin/python scripts/qf_schema_report.py
    .venv/bin/python scripts/qf_schema_report.py --database sqlite:////tmp/x.db
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import hms.models  # noqa: E402,F401  (register metadata)
from hms.extensions import db  # noqa: E402
from hms.services.qf_schema import (  # noqa: E402
    _expected_indexes, _normalise_type, diff_schema, load_schema, parse_type,
)


def model_schema() -> dict[str, dict]:
    tables = {}
    for name, table in db.metadata.tables.items():
        unique = set()
        for constraint in table.constraints:
            if constraint.__class__.__name__ == 'UniqueConstraint':
                unique.add(tuple(sorted(column.name
                                        for column in constraint.columns)))
        tables[name] = {
            'columns': {column.name: column.type for column in table.columns},
            'indexes': {index.name for index in table.indexes},
            'unique': unique,
        }
    return tables


def compare() -> dict:
    schema = load_schema()
    models = model_schema()
    qf_tables = set(schema)
    model_tables = set(models)
    missing_tables = sorted(model_tables - qf_tables)
    extra_tables = sorted(qf_tables - model_tables)
    missing_columns: dict[str, list[str]] = {}
    extra_columns: dict[str, list[str]] = {}
    type_mismatches: dict[str, dict[str, dict]] = {}
    missing_indexes: list[dict] = []
    missing_unique: list[dict] = []
    for name in sorted(qf_tables & model_tables):
        spec = schema[name]
        model = models[name]
        absent = [column for column in spec.columns
                  if column not in model['columns']]
        if absent:
            missing_columns[name] = absent
        extra = sorted(set(model['columns']) - set(spec.columns))
        if extra:
            extra_columns[name] = extra
        for column_name, column_spec in spec.columns.items():
            model_type = model['columns'].get(column_name)
            if model_type is None:
                continue
            expected = _normalise_type(parse_type(column_spec.type))
            actual = _normalise_type(model_type)
            if expected != actual:
                type_mismatches.setdefault(name, {})[column_name] = {
                    'yaml': column_spec.type,
                    'model': str(model_type),
                }
        expected_indexes = {index.name for index in _expected_indexes(spec)}
        for index_name in sorted(expected_indexes - model['indexes']):
            missing_indexes.append({'table': name, 'name': index_name})
        expected_unique = {
            tuple(sorted(unique.columns)) for unique in spec.unique_constraints
        }
        expected_unique.update((column.name,) for column in spec.columns.values()
                               if column.unique)
        for columns in sorted(expected_unique - model['unique']):
            missing_unique.append({'table': name, 'columns': list(columns)})
    return {
        'schema': schema,
        'qf_tables': qf_tables,
        'model_tables': model_tables,
        'missing_tables': missing_tables,
        'extra_tables': extra_tables,
        'missing_columns': missing_columns,
        'extra_columns': extra_columns,
        'type_mismatches': type_mismatches,
        'missing_indexes': missing_indexes,
        'missing_unique': missing_unique,
    }


def pct(part: int, total: int) -> float:
    return (part / total * 100.0) if total else 100.0


def main() -> int:
    parser = argparse.ArgumentParser(description='QF schema coverage report')
    parser.add_argument('--database', help='also diff this SQLAlchemy URL')
    args = parser.parse_args()

    report = compare()
    print('QF SCHEMA REPORT')
    print('=' * 72)
    print(f'  SQLAlchemy model tables:      {len(report["model_tables"])}')
    print(f'  QF YAML tables:               {len(report["qf_tables"])}')
    print(f'  schema purity:                '
          f'{pct(len(report["qf_tables"]), len(report["model_tables"])):.1f}%')
    print('\nFILES')
    by_file: dict[str, int] = {}
    for spec in report['schema'].values():
        by_file[spec.source or '?'] = by_file.get(spec.source or '?', 0) + 1
    for filename in sorted(by_file):
        print(f'  {filename:32s} {by_file[filename]:3d} tables')

    print('\nDRIFT (YAML source of truth vs models)')
    print(f'  tables only in models:        {len(report["missing_tables"])}')
    print(f'  tables only in YAML:          {len(report["extra_tables"])}')
    print(f'  tables missing columns:       {len(report["missing_columns"])}')
    print(f'  tables with extra columns:    {len(report["extra_columns"])}')
    print(f'  type mismatches:              {len(report["type_mismatches"])}')
    print(f'  missing indexes:              {len(report["missing_indexes"])}')
    print(f'  missing unique constraints:   {len(report["missing_unique"])}')
    for name in report['missing_tables']:
        print(f'    model-only table: {name}')
    for name in report['extra_tables']:
        print(f'    yaml-only table:  {name}')
    for name, columns in sorted(report['missing_columns'].items()):
        print(f'    {name}: missing columns {columns}')
    for name, columns in sorted(report['extra_columns'].items()):
        print(f'    {name}: extra columns {columns}')
    for name, columns in sorted(report['type_mismatches'].items()):
        for column, values in sorted(columns.items()):
            print(f'    {name}.{column}: yaml {values["yaml"]} '
                  f'vs model {values["model"]}')
    for index in report['missing_indexes']:
        print(f'    {index["table"]}: missing index {index["name"]}')
    for unique in report['missing_unique']:
        print(f'    {unique["table"]}: missing unique {unique["columns"]}')

    if args.database:
        from sqlalchemy import create_engine
        engine = create_engine(args.database)
        diff = diff_schema(engine, report['schema'])
        print('\nDATABASE DIFF')
        for key in ('missing_tables', 'extra_tables', 'missing_columns',
                    'extra_columns', 'missing_indexes',
                    'missing_unique_constraints', 'type_mismatches',
                    'nullability_mismatches'):
            value = diff[key]
            count = len(value)
            print(f'  {key:28s} {count}')
            if count:
                print(f'    {value}')

    drift = any((report['missing_tables'], report['extra_tables'],
                 report['missing_columns'], report['extra_columns'],
                 report['type_mismatches'], report['missing_indexes'],
                 report['missing_unique']))
    print('\nOK 100% modelling parity' if not drift
          else '\nDRIFT DETECTED')
    return 1 if drift else 0


if __name__ == '__main__':
    raise SystemExit(main())
