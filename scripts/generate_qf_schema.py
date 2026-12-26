#!/usr/bin/env python3
"""Generate Plan 21 QF schema definitions from SQLAlchemy metadata.

The generated YAML in ``hms/schema/definitions/`` becomes the source of truth
for table creation, diffing and auto-migration.  Review the diff before
committing; re-run after any model change::

    .venv/bin/python scripts/generate_qf_schema.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import (  # noqa: E402
    JSON, BigInteger, Boolean, Date, DateTime, Float, Integer, LargeBinary,
    Numeric, String, Text, Time, TIMESTAMP,
)
from sqlalchemy.sql.elements import ClauseElement  # noqa: E402

OUTPUT_DIR = ROOT / 'hms' / 'schema' / 'definitions'

GROUPS = {
    'core.yaml': {
        'description': 'Core identity, dictionaries and administration',
        'tables': {
            'clinics', 'clinic_holidays', 'clinical_codes', 'catalogs',
            'catalog_items', 'users', 'roles', 'modules', 'menu_items',
            'quick_actions', 'system_settings', 'audit_logs', 'meta_tables',
            'meta_fields', 'meta_relationships',
        },
    },
    'clinical.yaml': {
        'description': 'Patients, encounters and clinical records',
        'tables': {
            'patients', 'patient_profile_entries', 'encounters',
            'encounter_events', 'vital_observations', 'nursing_orders',
            'nursing_order_logs', 'medical_records', 'laboratory_tests',
            'lab_test_types', 'appointments', 'referrals', 'service_queues',
            'radiology_exams', 'radiology_orders', 'blood_requests',
            'result_views', 'wards', 'rooms', 'beds', 'clinical_certificates',
        },
    },
    'pharmacy.yaml': {
        'description': 'Medication catalogue, stock and dispensing',
        'tables': {
            'medications', 'pharmacy_stock', 'pharmacy_stock_movements',
            'pharmacy_dispenses', 'medication_administrations',
        },
    },
    'finance.yaml': {
        'description': 'Billing, payments, claims and receivables',
        'tables': {
            'service_catalog', 'payers', 'prior_authorizations', 'claims',
            'claim_lines', 'claim_events', 'charge_rules', 'billing',
            'payments',
        },
    },
    'forms.yaml': {
        'description': 'Dynamic forms, submissions and uploads',
        'tables': {
            'form_templates', 'form_sections', 'form_fields',
            'form_submissions', 'form_field_values', 'file_uploads',
            'drawing_annotations',
        },
    },
    'workflow.yaml': {
        'description': 'Qrokflow workflow and page definitions',
        'tables': {
            'workflow_definitions', 'workflow_instances', 'workflow_tasks',
            'workflow_events', 'workflow_attachments', 'qrokflow_widgets',
            'qrokflow_pages',
        },
    },
    'chat.yaml': {
        'description': 'Encounter-centric chat',
        'tables': {'chat_rooms', 'chat_messages', 'chat_participants'},
    },
}


def type_spec(column_type) -> str:
    if isinstance(column_type, Boolean):
        return 'boolean'
    if isinstance(column_type, BigInteger):
        return 'bigint'
    if isinstance(column_type, Integer):
        return 'integer'
    if isinstance(column_type, Text):
        return 'text'
    if isinstance(column_type, String):
        length = getattr(column_type, 'length', None)
        return f'string({length})' if length else 'string'
    if isinstance(column_type, (TIMESTAMP, DateTime)):
        return 'timestamp'
    if isinstance(column_type, Date):
        return 'date'
    if isinstance(column_type, Time):
        return 'time'
    if isinstance(column_type, Float):
        return 'float'
    if isinstance(column_type, Numeric):
        precision = getattr(column_type, 'precision', None)
        scale = getattr(column_type, 'scale', None)
        if precision and scale is not None:
            return f'numeric({precision},{scale})'
        if precision:
            return f'numeric({precision})'
        return 'numeric'
    if isinstance(column_type, JSON):
        return 'json'
    if isinstance(column_type, LargeBinary):
        return 'blob'
    raise SystemExit(f'cannot express SQLAlchemy type {column_type!r}')


def default_spec(column_default):
    """Return a Plan 21 default token or ``None`` when there is no default."""
    if column_default is None:
        return None
    value = getattr(column_default, 'arg', None)
    if isinstance(value, ClauseElement):
        rendered = str(value).strip().lower()
        if rendered in ('current_timestamp', 'current_timestamp()', 'now()'):
            return 'current_timestamp'
        if rendered in ('current_date', 'current_date()'):
            return 'current_date'
        raise SystemExit(f'cannot express SQL default {rendered!r}')
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    raise SystemExit(f'cannot express SQLAlchemy default {value!r}')


def server_default_spec(column):
    if column.server_default is None:
        return None
    value = getattr(column.server_default, 'arg', column.server_default)
    if isinstance(value, ClauseElement):
        rendered = str(value).strip()
        lowered = rendered.lower()
        if lowered in ('current_timestamp', 'current_timestamp()', 'now()'):
            return 'current_timestamp'
        if lowered in ('current_date', 'current_date()'):
            return 'current_date'
        return rendered
    return value


def _flow(value) -> str:
    if value is True:
        return 'true'
    if value is False:
        return 'false'
    if value is None:
        return 'null'
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)


def _flow_list(values) -> str:
    return '[' + ', '.join(_flow(value) for value in values) + ']'


def _column_line(name: str, column) -> str:
    parts = [f'type: {_flow(type_spec(column.type))}']
    if column.primary_key:
        parts.append('primary_key: true')
        if isinstance(column.type, (Integer, BigInteger)):
            parts.append('autoincrement: true')
    if not column.nullable and not column.primary_key:
        parts.append('nullable: false')
    unique_constraints = {
        tuple(constraint.columns.keys()): constraint
        for constraint in column.table.constraints
        if constraint.__class__.__name__ == 'UniqueConstraint'
    }
    single_unique = unique_constraints.get((name,))
    if (single_unique is not None and single_unique.name is None
            and not column.primary_key):
        parts.append('unique: true')
    default = default_spec(column.default)
    if default is not None:
        parts.append(f'default: {_flow(default)}')
    elif column.default is not None and getattr(column.default, 'arg', None) is None:
        parts.append('default: null')
    server_default = server_default_spec(column)
    if server_default is not None:
        parts.append(f'server_default: {_flow(server_default)}')
    return f'      {name}: {{{", ".join(parts)}}}'


def _index_lines(table) -> list[str]:
    lines = []
    for index in sorted(table.indexes, key=lambda item: item.name or ''):
        parts = [f'name: {_flow(index.name)}',
                 f'columns: {_flow_list(column.name for column in index.columns)}']
        if index.unique:
            parts.append('unique: true')
        lines.append('      - {' + ', '.join(parts) + '}')
    return lines


def _unique_lines(table) -> list[str]:
    lines = []
    constraints = [
        constraint for constraint in table.constraints
        if constraint.__class__.__name__ == 'UniqueConstraint'
    ]
    for constraint in sorted(
            constraints,
            key=lambda item: (tuple(column.name for column in item.columns),
                              item.name or '')):
        columns = [column.name for column in constraint.columns]
        if len(columns) == 1 and constraint.name is None:
            # Single-column unnamed unique constraints are expressed on the
            # column as ``unique: true``.
            continue
        parts = []
        if constraint.name:
            parts.append(f'name: {_flow(constraint.name)}')
        parts.append(f'columns: {_flow_list(columns)}')
        lines.append('      - {' + ', '.join(parts) + '}')
    return lines


def _foreign_key_lines(table) -> list[str]:
    lines = []
    grouped: dict[int, dict] = {}
    for foreign_key in table.foreign_keys:
        constraint = foreign_key.constraint
        key = id(constraint) if constraint is not None else id(foreign_key)
        entry = grouped.setdefault(key, {
            'columns': [],
            'target': foreign_key.target_fullname,
            'ondelete': foreign_key.ondelete,
            'onupdate': foreign_key.onupdate,
            'name': getattr(constraint, 'name', None),
        })
        entry['columns'].append(foreign_key.parent.name)
    for entry in grouped.values():
        parts = [f'columns: {_flow_list(entry["columns"])}',
                 f'target: {_flow(entry["target"])}']
        if entry['ondelete']:
            parts.append(f'ondelete: {_flow(entry["ondelete"])}')
        if entry['onupdate']:
            parts.append(f'onupdate: {_flow(entry["onupdate"])}')
        if entry['name']:
            parts.append(f'name: {_flow(entry["name"])}')
        lines.append('      - {' + ', '.join(parts) + '}')
    lines.sort()
    return lines


def render_table(table) -> str:
    lines = [f'  {table.name}:', '    columns:']
    for column in table.columns:
        lines.append(_column_line(column.name, column))
    indexes = _index_lines(table)
    if indexes:
        lines.append('    indexes:')
        lines.extend(indexes)
    unique = _unique_lines(table)
    if unique:
        lines.append('    unique_constraints:')
        lines.extend(unique)
    foreign_keys = _foreign_key_lines(table)
    if foreign_keys:
        lines.append('    foreign_keys:')
        lines.extend(foreign_keys)
    return '\n'.join(lines)


def main() -> int:
    from hms.extensions import db
    import hms.models  # noqa: F401  (register metadata)

    model_tables = set(db.metadata.tables)
    assigned: dict[str, set[str]] = {}
    for filename, group in GROUPS.items():
        assigned[filename] = set(group['tables'])
    covered = set().union(*assigned.values())
    duplicates = {
        table for table in covered
        if sum(table in tables for tables in assigned.values()) > 1
    }
    if duplicates:
        raise SystemExit(f'tables assigned to several files: {sorted(duplicates)}')
    missing = model_tables - covered
    unknown = covered - model_tables
    if missing:
        raise SystemExit(f'model tables missing from GROUPS: {sorted(missing)}')
    if unknown:
        raise SystemExit(f'GROUPS names unknown model tables: {sorted(unknown)}')

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for filename, group in GROUPS.items():
        tables = [db.metadata.tables[name] for name in sorted(group['tables'])]
        body = [
            '# Generated by scripts/generate_qf_schema.py. Review before committing.',
            'version: 1',
            f'description: {json.dumps(group["description"])}',
            'tables:',
        ]
        body.extend(render_table(table) for table in tables)
        (OUTPUT_DIR / filename).write_text('\n\n'.join(body) + '\n',
                                           encoding='utf-8')
        print(f'{filename}: {len(tables)} tables')

    print(f'\n{len(model_tables)} model tables written across {len(GROUPS)} files')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
