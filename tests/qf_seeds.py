"""Declarative seed profiles, fixtures, reset and builder/CLI integration."""
from __future__ import annotations

import csv
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml
from sqlalchemy import create_engine, text
from werkzeug.security import check_password_hash

ROOT = Path(__file__).resolve().parent.parent
TMP = Path('/tmp/qf-seed-tests')
shutil.rmtree(TMP, ignore_errors=True)
TMP.mkdir(parents=True)
os.environ.setdefault('TZ', 'UTC')
time.tzset()
os.environ.setdefault('TZ', 'UTC')
sys.path.insert(0, str(ROOT))

from hms.services import qf_schema, qf_seeds  # noqa: E402

PY_BIN = sys.executable
TODAY = date(2026, 12, 31)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def write_yaml(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding='utf-8')


def mini_project(name: str, extra_seeds: dict | None = None) -> tuple[Path, Path, dict]:
    """Create a tiny isolated QF project (schema + manifest inline seeds)."""
    root = TMP / name / 'qf'
    seeds_dir = root / 'seeds'
    seeds_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = root / 'db' / 'manifest.yaml'
    tables = {
        'tables': {
            'parents': {
                'columns': {
                    'id': {'type': 'integer', 'primary_key': True,
                           'autoincrement': True},
                    'code': {'type': 'string(40)', 'nullable': False,
                             'unique': True},
                    'name': {'type': 'string(120)', 'nullable': False},
                    'created_at': {'type': 'timestamp',
                                   'default': 'current_timestamp'},
                },
            },
            'children': {
                'columns': {
                    'id': {'type': 'integer', 'primary_key': True,
                           'autoincrement': True},
                    'parent_id': {'type': 'integer'},
                    'tenant_key': {'type': 'string(120)', 'nullable': False,
                                   'default': 'default'},
                    'label': {'type': 'string(120)', 'nullable': False},
                    'note': {'type': 'text'},
                    'due_date': {'type': 'date'},
                    'happened_at': {'type': 'timestamp'},
                    'payload': {'type': 'json'},
                    'created_at': {'type': 'timestamp',
                                   'default': 'current_timestamp'},
                },
                'foreign_keys': [
                    {'columns': ['parent_id'], 'target': 'parents.id'},
                ],
            },
            'accounts': {
                'columns': {
                    'id': {'type': 'integer', 'primary_key': True,
                           'autoincrement': True},
                    'username': {'type': 'string(60)', 'nullable': False,
                                 'unique': True},
                    'password_hash': {'type': 'string(256)'},
                    'display_name': {'type': 'string(120)'},
                    'created_at': {'type': 'timestamp',
                                   'default': 'current_timestamp'},
                },
            },
            'roles': {
                'columns': {
                    'id': {'type': 'integer', 'primary_key': True,
                           'autoincrement': True},
                    'name': {'type': 'string(80)', 'nullable': False,
                             'unique': True},
                    'permissions': {'type': 'json'},
                },
            },
            'logs': {
                'columns': {
                    'id': {'type': 'integer', 'primary_key': True,
                           'autoincrement': True},
                    'message': {'type': 'string(200)', 'nullable': False},
                    'user_id': {'type': 'integer'},
                },
                'foreign_keys': [
                    {'columns': ['user_id'], 'target': 'accounts.id'},
                ],
            },
        }
    }
    write_yaml(root / 'db' / 'tables' / 'core.yaml', tables)
    write_yaml(root / 'db' / 'relations' / 'core.yaml', {'relations': {}})
    manifest = {
        'version': 1,
        'name': f'seed-mini-{name}',
        'paths': {'tables': 'tables', 'relations': 'relations'},
        'packs': {'core': {'tables': ['core.yaml'], 'relations': ['core.yaml']}},
        'seeds': {
            'inline_demo': {
                'version': 1,
                'profile': 'inline_demo',
                'description': 'Inline manifest seed profile',
                'seed': 11,
                'params': {'label': 'inline'},
                'records': [{
                    'model': 'parents',
                    'alias': 'inline_parent',
                    'key': {'code': 'P-INLINE'},
                    'fields': {
                        'code': 'P-INLINE',
                        'name': {'template': 'Inline {params.label}'},
                    },
                }],
            },
        },
    }
    if extra_seeds:
        manifest['seeds'].update(extra_seeds)
    write_yaml(manifest_path, manifest)
    return manifest_path, seeds_dir, qf_schema.load_schema(manifest_path)


def mini_engine(name: str, schema: dict):
    db_path = TMP / f'{name}.db'
    if db_path.exists():
        db_path.unlink()
    engine = create_engine(f'sqlite:///{db_path}', future=True)
    qf_schema.ensure_schema(engine, schema)
    return engine, db_path


def count_rows(engine, table: str, where: str = '', params: dict | None = None) -> int:
    sql = f'SELECT COUNT(*) FROM {table}'
    if where:
        sql += f' WHERE {where}'
    with engine.connect() as conn:
        return conn.execute(text(sql), params or {}).scalar() or 0


def rows(engine, table: str, order: str = 'id') -> list[dict]:
    with engine.connect() as conn:
        result = conn.execute(text(f'SELECT * FROM {table} ORDER BY {order}'))
        return [dict(row._mapping) for row in result]



# ---------------------------------------------------------------------------
# 1. Built-in profiles are real, ordered and deterministic
# ---------------------------------------------------------------------------

profiles = qf_seeds.list_profiles()
profile_names = {row['name'] for row in profiles}
assert {'base', 'minimal', 'demo', 'test'} <= profile_names, profile_names
for name in ('minimal', 'base', 'demo', 'test'):
    validation = qf_seeds.validate_profile(name)
    assert validation['ok'], (name, validation['errors'])
    assert validation['records'] > 0, name
minimal_info = qf_seeds.build_plan('minimal')
base_info = qf_seeds.build_plan('base')
demo_info = qf_seeds.build_plan('demo')
test_info = qf_seeds.build_plan('test')
assert minimal_info['chain'] == ['minimal']
assert base_info['chain'] == ['base']
assert demo_info['chain'] == ['base', 'demo']
assert test_info['chain'] == ['base', 'test']
base_tables = {rec['table'] for rec in base_info['records']}
assert {'roles', 'users', 'modules', 'menu_items', 'quick_actions',
        'system_settings'} <= base_tables, base_tables
demo_tables = {rec['table'] for rec in demo_info['records']}
assert {'patients', 'appointments', 'clinics', 'catalogs'} <= demo_tables
test_tables = {rec['table'] for rec in test_info['records']}
assert {'patients', 'appointments', 'clinics'} <= test_tables
assert len(demo_info['records']) > len(base_info['records'])
print('OK built-in profiles validate and are meaningful')

# Preview runs against an in-memory copy of the main schema and never touches
# the caller's database.
preview_a = qf_seeds.preview_profile('demo', today=TODAY, seed=42)
preview_b = qf_seeds.preview_profile('demo', today=TODAY, seed=42)
assert preview_a['report']['ok'] and preview_a['report']['created'] == len(demo_info['records'])
assert preview_a['tables'] == preview_b['tables'], 'demo preview must be deterministic'
tables = preview_a['tables']
assert len(tables['users']) == 3
assert len(tables['patients']) == 3
assert len(tables['appointments']) == 2
admin = next(u for u in tables['users'] if u['username'] == 'admin')
assert check_password_hash(admin['password_hash'], 'admin123')
doctor = next(u for u in tables['users'] if u['username'] == 'doctor')
reception = next(u for u in tables['users'] if u['username'] == 'reception')
roles_by_id = {r['id']: r for r in tables['roles']}
clinics_by_id = {c['id']: c for c in tables['clinics']}
assert roles_by_id[doctor['role_id']]['name'] == 'Doctor'
assert roles_by_id[reception['role_id']]['name'] == 'Receptionist'
assert roles_by_id[admin['role_id']]['name'] == 'Admin'
assert clinics_by_id[doctor['department_id']]['name'] == 'general_medicine'
patients_by_number = {p['patient_number']: p for p in tables['patients']}
assert patients_by_number['DEMO-0001']['date_of_birth'] == date(1994, 12, 31)
assert str(patients_by_number['DEMO-0001']['registration_date']).startswith('2026-12-26')
assert str(patients_by_number['DEMO-0002']['registration_date']).startswith('2026-12-29')
assert str(patients_by_number['DEMO-0003']['registration_date']).startswith('2026-12-30')
appt_dates = sorted(str(a['appointment_date'])[:10] for a in tables['appointments'])
assert appt_dates == ['2027-01-01', '2027-01-03'], appt_dates
print('OK demo/test preview deterministic, auth hash, refs and relative dates')

test_preview = qf_seeds.preview_profile('test', today=TODAY, seed=7)
assert test_preview['report']['created'] == len(test_info['records'])
test_patients = {p['patient_number']: p for p in test_preview['tables']['patients']}
assert set(test_patients) == {'TEST-0001', 'TEST-0002'}
assert test_patients['TEST-0001']['date_of_birth'] == date(1990, 1, 15)
test_admin = next(u for u in test_preview['tables']['users'] if u['username'] == 'admin')
assert check_password_hash(test_admin['password_hash'], 'admin123')
test_doctor = next(u for u in test_preview['tables']['users'] if u['username'] == 'test_doctor')
assert check_password_hash(test_doctor['password_hash'], 'testdoctor123')
print('OK test profile deterministic fixtures')



# ---------------------------------------------------------------------------
# 2. Relative dates, refs in every documented form, expressions and templates
# ---------------------------------------------------------------------------

manifest, seeds_dir, mini_schema = mini_project('forms')
mini_engine_obj, mini_db = mini_engine('forms', mini_schema)
forms_profile = {
    'version': 1,
    'profile': 'forms',
    'description': 'Exercises documented value directives and alias ordering',
    'seed': 7,
    'params': {'tag': 'acme'},
    'records': [
        # Deliberately placed before the parent record it references to prove
        # alias dependency ordering.
        {
            'model': 'children', 'alias': 'child_one', 'key': {'label': 'c1'},
            'fields': {
                'label': 'c1',
                'parent_id': {'ref': 'parent_main'},
                'due_date': {'today': 3},
                'happened_at': {'today': '+3d'},
                'note': {'template': 'child-{parent_main.code}-{params.tag}'},
                'payload': {'expr': "parent_main['code'] + ':' + str(seed)"},
            },
        },
        {
            'model': 'children', 'alias': 'child_two', 'key': {'label': 'c2'},
            'fields': {
                'label': 'c2',
                'parent_id': '$ref.parent_main.id',
                'due_date': {'today': '-2d'},
                'happened_at': {'today': '-2d'},
            },
        },
        {
            'model': 'children', 'alias': 'child_three', 'key': {'label': 'c3'},
            'fields': {
                'label': 'c3',
                'parent_id': '@parent_main.id',
                'due_date': {'date': '+2d'},
                'happened_at': {'timestamp': '+2d'},
            },
        },
        {
            'model': 'children', 'alias': 'child_four', 'key': {'label': 'c4'},
            'fields': {
                'label': 'c4',
                'parent_id': {'ref': {'alias': 'parent_main', 'field': 'id'}},
                'due_date': {'days': 3},
                'happened_at': {'days_ago': 2},
            },
        },
        {
            'model': 'children', 'alias': 'child_five', 'key': {'label': 'c5'},
            'fields': {
                'label': 'c5',
                'parent_id': '$ref.parent_main.id',
                'due_date': 'today+3d',
                'happened_at': 'today-2d',
            },
        },
        {
            'model': 'children', 'alias': 'child_six', 'key': {'label': 'c6'},
            'fields': {
                'label': 'c6',
                'parent_id': '@parent_main.id',
                'due_date': {'date': '2026-01-01'},
                'happened_at': {'now': '+2h'},
            },
        },
        {
            'model': 'parents', 'alias': 'parent_main', 'key': {'code': 'P-1'},
            'fields': {'code': 'P-1', 'name': 'Parent One'},
        },
    ],
}
write_yaml(seeds_dir / 'forms.yaml', forms_profile)
forms_validation = qf_seeds.validate_profile(
    'forms', directory=seeds_dir, manifest=manifest, today=TODAY)
assert forms_validation['ok'], forms_validation['errors']
assert forms_validation['chain'] == ['forms']
forms_report = qf_seeds.run_profile(
    'forms', engine=mini_engine_obj, directory=seeds_dir, manifest=manifest,
    today=TODAY)
assert forms_report['created'] == 7, forms_report
assert forms_report['updated'] == 0 and forms_report['skipped'] == 0
parent = rows(mini_engine_obj, 'parents')[0]
by_label = {r['label']: r for r in rows(mini_engine_obj, 'children')}
assert len(by_label) == 6
for label in ('c1', 'c2', 'c3', 'c4', 'c5', 'c6'):
    assert by_label[label]['parent_id'] == parent['id'], label
assert by_label['c1']['due_date'] == '2027-01-03'
assert str(by_label['c1']['happened_at']).startswith('2027-01-03')
assert by_label['c1']['note'] == 'child-P-1-acme'
assert json.loads(by_label['c1']['payload']) == 'P-1:7'
assert by_label['c2']['due_date'] == '2026-12-29'
assert str(by_label['c2']['happened_at']).startswith('2026-12-29')
assert by_label['c3']['due_date'] == '2027-01-02'
assert str(by_label['c3']['happened_at']).startswith('2027-01-02')
assert by_label['c4']['due_date'] == '2027-01-03'
assert str(by_label['c4']['happened_at']).startswith('2026-12-29')
assert by_label['c5']['due_date'] == '2027-01-03'
assert str(by_label['c5']['happened_at']).startswith('2026-12-29')
assert by_label['c6']['due_date'] == '2026-01-01'
assert str(by_label['c6']['happened_at']).startswith('2026-12-31')
print('OK relative date forms, alias ordering, refs, templates and expressions')

# Manifest inline seeds profile + conflict/error handling.
inline_validation = qf_seeds.validate_profile(
    'inline_demo', directory=seeds_dir, manifest=manifest)
assert inline_validation['ok'], inline_validation['errors']
inline_report = qf_seeds.run_profile(
    'inline_demo', engine=mini_engine_obj, directory=seeds_dir,
    manifest=manifest)
assert inline_report['created'] == 1
inline_parent = rows(mini_engine_obj, 'parents', 'id')[-1]
assert inline_parent['code'] == 'P-INLINE' and inline_parent['name'] == 'Inline inline'
assert 'inline_demo' in {row['name'] for row in qf_seeds.list_profiles(seeds_dir)}
write_yaml(seeds_dir / 'inline_demo.yaml', {'version': 1, 'records': []})
try:
    qf_seeds.list_profiles(seeds_dir)
    raise AssertionError('duplicate file + manifest profile should fail')
except qf_seeds.QFSeedError as exc:
    assert 'also exists as a file' in str(exc), exc
(seeds_dir / 'inline_demo.yaml').unlink()
bad_manifest_dir = TMP / 'bad-manifest' / 'qf'
write_yaml(bad_manifest_dir / 'db' / 'manifest.yaml',
           {'version': 1, 'paths': {'tables': 'tables', 'relations': 'relations'},
            'packs': {'core': {'tables': ['x.yaml'], 'relations': []}},
            'seeds': ['not', 'a', 'mapping']})
try:
    qf_seeds.list_profiles(bad_manifest_dir / 'seeds')
    raise AssertionError('malformed manifest seeds must fail')
except qf_seeds.QFSeedError as exc:
    assert 'seeds must be a mapping' in str(exc), exc
print('OK manifest inline seed profiles and malformed manifest failure')


# ---------------------------------------------------------------------------
# 3. Idempotent upsert, create_only, when conditions and failed when errors
# ---------------------------------------------------------------------------

manifest, seeds_dir, mini_schema = mini_project('upsert')
engine, _ = mini_engine('upsert', mini_schema)
upsert_profile = {
    'version': 1,
    'profile': 'upsert',
    'seed': 3,
    'params': {'include_optional': True},
    'records': [
        {
            'model': 'parents', 'alias': 'p', 'key': {'code': 'U-1'},
            'fields': {'code': 'U-1', 'name': 'Original Parent'},
        },
        {
            'model': 'children', 'alias': 'c', 'key': {'label': 'U-CHILD'},
            'create_only': ['note'],
            'fields': {
                'label': 'U-CHILD',
                'parent_id': {'ref': 'p'},
                'note': 'immutable note',
                'due_date': {'date': '2026-05-01'},
            },
        },
        {
            'model': 'children', 'alias': 'skipped', 'key': {'label': 'SKIP'},
            'when': 'params.include_optional == False',
            'fields': {'label': 'SKIP', 'note': 'never inserted'},
        },
        {
            'model': 'parents', 'alias': 'frozen', 'key': {'code': 'U-2'},
            'update': False,
            'fields': {'code': 'U-2', 'name': 'Frozen Parent'},
        },
    ],
}
write_yaml(seeds_dir / 'upsert.yaml', upsert_profile)
first = qf_seeds.run_profile('upsert', engine=engine, directory=seeds_dir,
                             manifest=manifest)
assert (first['created'], first['updated'], first['skipped']) == (3, 0, 1), first
assert count_rows(engine, 'parents') == 2
assert count_rows(engine, 'children') == 1
child_before = rows(engine, 'children')[0]
parent_before = rows(engine, 'parents', 'id')[0]

# Mutate fields that are updatable vs create_only / update:false.
upsert_profile['records'][0]['fields']['name'] = 'Updated Parent'
upsert_profile['records'][1]['fields']['note'] = 'changed note'
upsert_profile['records'][1]['fields']['due_date'] = {'date': '2026-06-15'}
upsert_profile['records'][2]['when'] = 'params.include_optional == False'
upsert_profile['records'][3]['fields']['name'] = 'Frozen Changed'
write_yaml(seeds_dir / 'upsert.yaml', upsert_profile)
second = qf_seeds.run_profile('upsert', engine=engine, directory=seeds_dir,
                              manifest=manifest)
assert (second['created'], second['updated'], second['skipped']) == (0, 2, 2), second
parents = rows(engine, 'parents', 'id')
assert parents[0]['name'] == 'Updated Parent'
assert parents[0]['id'] == parent_before['id']
assert parents[1]['name'] == 'Frozen Parent'
child_after = rows(engine, 'children')[0]
assert child_after['id'] == child_before['id']
assert child_after['note'] == 'immutable note'
assert child_after['due_date'] == '2026-06-15'
assert child_after['parent_id'] == parents[0]['id']
assert count_rows(engine, 'children') == 1
assert count_rows(engine, 'children', 'label = :l', {'l': 'SKIP'}) == 0
print('OK idempotent upsert, create_only, update:false and when skip')

# A failing `when` expression must raise, never silently skip.
when_profile = {
    'version': 1,
    'profile': 'when_error',
    'records': [{
        'model': 'parents', 'alias': 'boom', 'key': {'code': 'W-1'},
        'when': 'seed / 0',
        'fields': {'code': 'W-1', 'name': 'Boom'},
    }],
}
write_yaml(seeds_dir / 'when_error.yaml', when_profile)
assert qf_seeds.validate_profile('when_error', directory=seeds_dir,
                                 manifest=manifest)['ok']
try:
    qf_seeds.run_profile('when_error', engine=engine, directory=seeds_dir,
                         manifest=manifest)
    raise AssertionError('failing when expression should raise')
except qf_seeds.QFSeedError as exc:
    assert 'when failed' in str(exc), exc
assert count_rows(engine, 'parents', 'code = :c', {'c': 'W-1'}) == 0
print('OK failing when expression is reported, not skipped')


# ---------------------------------------------------------------------------
# 4. Validation rejects bad fields, refs, dates, expressions and permissions
# ---------------------------------------------------------------------------

manifest, seeds_dir, mini_schema = mini_project('invalid')


def assert_invalid(name: str, doc: dict, needle: str) -> None:
    write_yaml(seeds_dir / f'{name}.yaml', doc)
    result = qf_seeds.validate_profile(
        name, directory=seeds_dir, manifest=manifest, today=TODAY)
    assert not result['ok'], (name, result)
    assert any(needle in error for error in result['errors']), (name, result['errors'])
    (seeds_dir / f'{name}.yaml').unlink()


def valid_profile(records: list[dict], **extra) -> dict:
    doc = {'version': 1, 'records': records}
    doc.update(extra)
    return doc


assert_invalid('bad_field', valid_profile([
    {'model': 'parents', 'key': {'code': 'X'}, 'fields': {'code': 'X', 'nope': 1}},
]), "has no column 'nope'"
)
assert_invalid('bad_model', valid_profile([
    {'model': 'unicorns', 'key': {'code': 'X'}, 'fields': {'code': 'X'}},
]), 'unknown model/table')
assert_invalid('bad_ref', valid_profile([
    {'model': 'parents', 'key': {'code': 'X'},
     'fields': {'code': 'X', 'name': {'ref': 'missing_parent'}}},
]), 'unknown alias')
assert_invalid('bad_ref_table', valid_profile([
    {'model': 'accounts', 'alias': 'acct', 'key': {'username': 'a'},
     'fields': {'username': 'a'}},
    {'model': 'children', 'key': {'label': 'c'},
     'fields': {'label': 'c', 'parent_id': {'ref': 'acct'}}},
]), 'FK expects parents')
assert_invalid('bad_dupe_alias', valid_profile([
    {'model': 'parents', 'alias': 'same', 'key': {'code': 'A'},
     'fields': {'code': 'A', 'name': 'A'}},
    {'model': 'parents', 'alias': 'same', 'key': {'code': 'B'},
     'fields': {'code': 'B', 'name': 'B'}},
]), 'duplicate alias')
assert_invalid('bad_key', valid_profile([
    {'model': 'parents', 'fields': {'code': 'X', 'name': 'X'}},
]), 'key/where is required')
assert_invalid('bad_date', valid_profile([
    {'model': 'children', 'key': {'label': 'c'},
     'fields': {'label': 'c', 'due_date': {'today': 'soon'}}},
]), 'invalid relative duration')
assert_invalid('bad_shorthand', valid_profile([
    {'model': 'children', 'key': {'label': 'c'},
     'fields': {'label': 'c', 'due_date': 'today+3x'}},
]), 'invalid relative date shorthand')
assert_invalid('bad_template', valid_profile([
    {'model': 'children', 'key': {'label': 'c'},
     'fields': {'label': 'c', 'note': {'template': 'Hello {nope.value}'}}},
]), 'unknown prefix')
assert_invalid('bad_expr', valid_profile([
    {'model': 'children', 'key': {'label': 'c'},
     'fields': {'label': 'c', 'note': {'expr': "__import__('os').system('true')"}}},
]), 'expression')
assert_invalid('bad_role_perm', valid_profile([
    {'model': 'roles', 'key': {'name': 'Bad'},
     'fields': {'name': 'Bad', 'permissions': {'not_a_real_permission': True}}},
]), 'unknown role permission')
assert_invalid('bad_record_perm', valid_profile([
    {'model': 'parents', 'key': {'code': 'P'}, 'permission': 'not_a_real_permission',
     'fields': {'code': 'P', 'name': 'P'}},
]), 'unknown permission')
assert_invalid('bad_password_field', valid_profile([
    {'model': 'parents', 'key': {'code': 'P'},
     'fields': {'code': 'P', 'name': {'password': 'secret'}}},
]), 'password directive requires')

# Extends cycle and missing profile are rejected.
write_yaml(seeds_dir / 'cycle_a.yaml', {'version': 1, 'extends': 'cycle_b',
                                        'records': []})
write_yaml(seeds_dir / 'cycle_b.yaml', {'version': 1, 'extends': 'cycle_a',
                                        'records': []})
cycle = qf_seeds.validate_profile('cycle_a', directory=seeds_dir, manifest=manifest)
assert not cycle['ok'] and 'cycle' in cycle['errors'][0], cycle
assert 'not found' in qf_seeds.validate_profile(
    'does_not_exist', directory=seeds_dir, manifest=manifest)['errors'][0]
print('OK validation rejects fields, refs, dates, expressions and permissions')


# ---------------------------------------------------------------------------
# 5. Permissions, dev-only policy, tenant injection, ledger-scoped reset
# ---------------------------------------------------------------------------

from types import SimpleNamespace  # noqa: E402

manifest, seeds_dir, mini_schema = mini_project('reset')
engine, _ = mini_engine('reset', mini_schema)
auth_profile = {
    'version': 1,
    'profile': 'auth_demo',
    'permission': 'manage_data',
    'records': [
        {
            'model': 'accounts', 'alias': 'admin_acct', 'key': {'username': 'seed_admin'},
            'fields': {
                'username': 'seed_admin',
                'password': {'password': 'secret123'},
                'display_name': {'template': 'Seeded {params.tag}'},
            },
        },
        {
            'model': 'roles', 'alias': 'role_admin', 'key': {'name': 'Admin'},
            'fields': {'name': 'Admin', 'permissions': {'manage_data': True}},
        },
    ],
}
write_yaml(seeds_dir / 'auth_demo.yaml', auth_profile)
auth_validation = qf_seeds.validate_profile(
    'auth_demo', directory=seeds_dir, manifest=manifest)
assert auth_validation['ok'] and auth_validation['dev_only'], auth_validation
low_actor = SimpleNamespace(role=SimpleNamespace(
    is_db_admin=False, permissions={}, table_permissions={}, module_permissions={}))
try:
    qf_seeds.run_profile('auth_demo', engine=engine, directory=seeds_dir,
                         manifest=manifest, actor=low_actor)
    raise AssertionError('actor without permission must be refused')
except qf_seeds.QFSeedError as exc:
    assert 'lacks permission' in str(exc), exc
admin_actor = SimpleNamespace(role=SimpleNamespace(
    is_db_admin=True, permissions={}, table_permissions={}, module_permissions={}))
# Dev-only refusal in production unless explicitly allowed.
saved_env = {key: os.environ.get(key) for key in ('QF_ENV', 'FLASK_ENV',
                                                 'QF_ALLOW_DEV_USERS')}
os.environ['QF_ENV'] = 'production'
os.environ.pop('FLASK_ENV', None)
os.environ.pop('QF_ALLOW_DEV_USERS', None)
try:
    qf_seeds.run_profile('auth_demo', engine=engine, directory=seeds_dir,
                         manifest=manifest, actor=admin_actor, dry_run=True)
    raise AssertionError('dev-only profile must be refused in production')
except qf_seeds.QFSeedError as exc:
    assert 'dev-only' in str(exc), exc
os.environ['QF_ALLOW_DEV_USERS'] = '1'
report = qf_seeds.run_profile(
    'auth_demo', engine=engine, directory=seeds_dir, manifest=manifest,
    actor=admin_actor, params={'tag': 'acme'})
assert report['created'] == 2 and report['dev_users_seeded'] == 1, report
for key, value in saved_env.items():
    if value is None:
        os.environ.pop(key, None)
    else:
        os.environ[key] = value
acct = rows(engine, 'accounts')[0]
assert acct['username'] == 'seed_admin'
assert acct['display_name'] == 'Seeded acme'
assert check_password_hash(acct['password_hash'], 'secret123')
print('OK permission gate, dev-only production refusal and password hashing')

# Tenant-aware upsert/reset and project/profile isolation.
tenant_profile = {
    'version': 1,
    'profile': 'tenant_children',
    'records': [{
        'model': 'children', 'alias': 'tenant_child',
        'key': {'label': {'expr': "'tenant-' + params.label"}},
        'fields': {
            'label': {'expr': "'tenant-' + params.label"},
            'note': {'template': 'tenant {tenant_key}'},
            'due_date': {'today': 1},
        },
    }],
}
write_yaml(seeds_dir / 'tenant_children.yaml', tenant_profile)
acme_first = qf_seeds.run_profile(
    'tenant_children', engine=engine, directory=seeds_dir, manifest=manifest,
    tenant_key='acme', params={'label': 'one'}, project_key='proj-a')
acme_repeat = qf_seeds.run_profile(
    'tenant_children', engine=engine, directory=seeds_dir, manifest=manifest,
    tenant_key='acme', params={'label': 'one'}, project_key='proj-a')
globex = qf_seeds.run_profile(
    'tenant_children', engine=engine, directory=seeds_dir, manifest=manifest,
    tenant_key='globex', params={'label': 'one'}, project_key='proj-a')
assert (acme_first['created'], acme_repeat['updated'], globex['created']) == (1, 1, 1)
tenant_rows = rows(engine, 'children', 'id')
acme_row = next(r for r in tenant_rows if r['tenant_key'] == 'acme' and r['label'] == 'tenant-one')
globex_row = next(r for r in tenant_rows if r['tenant_key'] == 'globex' and r['label'] == 'tenant-one')
assert acme_row['note'] == 'tenant acme'
assert globex_row['note'] == 'tenant globex'
assert count_rows(engine, 'children', 'label = :l', {'l': 'tenant-one'}) == 2

# Manual rows outside the ledger (including ones referencing seeded rows) are
# preserved by reset.
with engine.begin() as conn:
    conn.execute(text(
        "INSERT INTO children (tenant_key, label, note) VALUES ('acme', 'manual-child', 'keep me')"))
    conn.execute(text(
        "INSERT INTO logs (message, user_id) VALUES ('history row', :uid)"),
        {'uid': acct['id']})

dry_reset = qf_seeds.reset_project(
    engine=engine, schema=mini_schema, manifest=manifest, directory=seeds_dir,
    profile='tenant_children', tenant_key='acme', project_key='proj-a',
    dry_run=True)
assert dry_reset['deleted'] == 1, dry_reset
assert count_rows(engine, 'children', 'tenant_key = :t', {'t': 'acme'}) >= 2
acme_reset = qf_seeds.reset_project(
    engine=engine, schema=mini_schema, manifest=manifest, directory=seeds_dir,
    profile='tenant_children', tenant_key='acme', project_key='proj-a')
assert acme_reset['deleted'] == 1, acme_reset
assert count_rows(engine, 'children', "tenant_key = 'acme' AND label = 'tenant-one'") == 0
assert count_rows(engine, 'children', "tenant_key = 'globex' AND label = 'tenant-one'") == 1
assert count_rows(engine, 'children', "label = 'manual-child'") == 1
assert count_rows(engine, 'logs', "message = 'history row'") == 1
with engine.connect() as conn:
    log_user = conn.execute(text(
        "SELECT user_id FROM logs WHERE message = 'history row'")).scalar()
# Reset auth_demo (all its ledger rows for project default/tenant default).
before_tables = set()
with engine.connect() as conn:
    before_tables = {r[0] for r in conn.execute(text(
        "SELECT name FROM sqlite_master WHERE type='table'"))}
reset_auth = qf_seeds.reset_project(
    engine=engine, schema=mini_schema, manifest=manifest, directory=seeds_dir,
    profile='auth_demo', project_key=qf_seeds.default_project_key())
assert reset_auth['deleted'] == 2, reset_auth
assert count_rows(engine, 'accounts') == 0
assert count_rows(engine, 'roles') == 0
with engine.connect() as conn:
    log_row = conn.execute(text(
        "SELECT message, user_id FROM logs WHERE message = 'history row'")).fetchone()
    after_tables = {r[0] for r in conn.execute(text(
        "SELECT name FROM sqlite_master WHERE type='table'"))}
assert log_row is not None and log_row[1] is None
assert before_tables <= after_tables, 'reset must never drop tables'
assert count_rows(engine, 'children', "label = 'manual-child'") == 1
assert count_rows(engine, 'children', "tenant_key = 'globex'") >= 1
assert qf_seeds.reset_project(
    engine=engine, schema=mini_schema, manifest=manifest, directory=seeds_dir,
    profile='auth_demo', project_key='proj-a')['deleted'] == 0
print('OK tenant-aware upsert, profile/project/tenant reset isolation and FK history')

# Profile-scoped reset leaves sibling profile rows intact.
write_yaml(seeds_dir / 'part_a.yaml', {
    'version': 1, 'profile': 'part_a', 'records': [
        {'model': 'parents', 'alias': 'pa', 'key': {'code': 'PA'},
         'fields': {'code': 'PA', 'name': 'Part A'}},
        {'model': 'children', 'key': {'label': 'CA'},
         'fields': {'label': 'CA', 'parent_id': {'ref': 'pa'}}},
    ]})
write_yaml(seeds_dir / 'part_b.yaml', {
    'version': 1, 'profile': 'part_b', 'records': [
        {'model': 'parents', 'alias': 'pb', 'key': {'code': 'PB'},
         'fields': {'code': 'PB', 'name': 'Part B'}},
        {'model': 'children', 'key': {'label': 'CB'},
         'fields': {'label': 'CB', 'parent_id': {'ref': 'pb'}}},
    ]})
for name in ('part_a', 'part_b'):
    qf_seeds.run_profile(name, engine=engine, directory=seeds_dir,
                         manifest=manifest, project_key='parts')
assert count_rows(engine, 'parents') == 2 and count_rows(engine, 'children', "label IN ('CA','CB')") == 2
part_reset = qf_seeds.reset_project(
    engine=engine, schema=mini_schema, manifest=manifest, directory=seeds_dir,
    profile='part_a', project_key='parts')
assert part_reset['deleted'] == 2, part_reset
assert count_rows(engine, 'parents', "code = 'PB'") == 1
assert count_rows(engine, 'parents', "code = 'PA'") == 0
assert count_rows(engine, 'children', "label = 'CB'") == 1
assert count_rows(engine, 'children', "label = 'CA'") == 0
assert qf_seeds.reset_project(
    engine=engine, schema=mini_schema, manifest=manifest, directory=seeds_dir,
    profile='part_a', project_key='parts')['deleted'] == 0
print('OK profile-scoped reset preserves sibling profile rows')


# ---------------------------------------------------------------------------
# 6. Dry run never writes/creates files; deterministic random and fixtures
# ---------------------------------------------------------------------------

manifest, seeds_dir, mini_schema = mini_project('dryrun')
simple_profile = {
    'version': 1,
    'profile': 'simple',
    'seed': 5,
    'records': [
        {'model': 'parents', 'alias': 'p', 'key': {'code': 'DRY-1'},
         'fields': {'code': 'DRY-1', 'name': 'Dry Parent'}},
        {'model': 'children', 'alias': 'c', 'key': {'label': 'DRY-C'},
         'fields': {'label': 'DRY-C', 'parent_id': {'ref': 'p'},
                    'note': {'rand': {'int': [1, 999999999]}}}},
    ],
}
write_yaml(seeds_dir / 'simple.yaml', simple_profile)
engine, dry_db = mini_engine('dryrun', mini_schema)
assert count_rows(engine, 'parents') == 0
dry_report = qf_seeds.run_profile(
    'simple', engine=engine, directory=seeds_dir, manifest=manifest,
    dry_run=True, project_key='dry-proj')
assert (dry_report['created'], dry_report['updated'], dry_report['skipped']) == (2, 0, 0)
assert count_rows(engine, 'parents') == 0
assert count_rows(engine, 'children') == 0
with engine.connect() as conn:
    ledger_exists = conn.execute(text(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='qf_seed_ledger'"
    )).first()
assert ledger_exists is None, 'dry run must not create the ledger table'

# Direct API planning without an engine: read-only dry run works, a real run
# is refused instead of silently pretending to write.
offline = qf_seeds.run_profile(
    'simple', directory=seeds_dir, manifest=manifest, dry_run=True)
assert offline['created'] == 2 and offline['dry_run'] is True
try:
    qf_seeds.run_profile('simple', directory=seeds_dir, manifest=manifest)
    raise AssertionError('non-dry run without engine must fail')
except qf_seeds.QFSeedError as exc:
    assert 'engine is required' in str(exc), exc
try:
    qf_seeds.reset_project(engine=None, directory=seeds_dir, manifest=manifest)
    raise AssertionError('non-dry reset without engine must fail')
except qf_seeds.QFSeedError as exc:
    assert 'engine is required' in str(exc), exc
assert qf_seeds.reset_project(engine=None, dry_run=True)['deleted'] == 0

# Dry run against a not-yet-created SQLite path must not create the file.
fresh_path = TMP / 'never-created.db'
fresh_engine = create_engine(f'sqlite:///{fresh_path}', future=True)
fresh_dry = qf_seeds.run_profile(
    'simple', engine=fresh_engine, directory=seeds_dir, manifest=manifest,
    dry_run=True)
assert fresh_dry['created'] == 2
assert not fresh_path.exists(), 'dry run created a SQLite database file'
print('OK dry run performs no writes, DDL or file creation')

# Deterministic random values honor the seed override.
rand_a = qf_seeds.preview_profile(
    'simple', directory=seeds_dir, manifest=manifest, seed=123,
    today=TODAY)
rand_b = qf_seeds.preview_profile(
    'simple', directory=seeds_dir, manifest=manifest, seed=123,
    today=TODAY)
rand_c = qf_seeds.preview_profile(
    'simple', directory=seeds_dir, manifest=manifest, seed=124,
    today=TODAY)
assert rand_a['tables']['children'][0]['note'] == rand_b['tables']['children'][0]['note']
assert rand_a['tables']['children'][0]['note'] != rand_c['tables']['children'][0]['note']
print('OK deterministic random values respond to seed override')

# Fixture rows / CSV generation never opens the caller's database.
fixture = qf_seeds.fixture_rows(
    'inline_demo', 'parents', directory=seeds_dir, manifest=manifest,
    today=TODAY)
assert len(fixture) == 1 and fixture[0]['code'] == 'P-INLINE'
fixture_all = qf_seeds.fixture_rows(
    'inline_demo', directory=seeds_dir, manifest=manifest, today=TODAY)
assert 'tables' in fixture_all and 'parents' in fixture_all['tables']
csv_text = qf_seeds.fixture_csv(
    'inline_demo', 'parents', directory=seeds_dir, manifest=manifest,
    today=TODAY)
csv_rows = list(csv.DictReader(io.StringIO(csv_text)))
assert csv_text.splitlines()[0].startswith('id,code,name,created_at')
assert len(csv_rows) == 1 and csv_rows[0]['code'] == 'P-INLINE'
assert csv_rows[0]['name'] == 'Inline inline'
csv_path = qf_seeds.write_fixture_csv(
    'inline_demo', 'parents', TMP / 'fixtures' / 'inline-parents.csv',
    directory=seeds_dir, manifest=manifest, today=TODAY)
assert Path(csv_path).read_text(encoding='utf-8') == csv_text
try:
    qf_seeds.fixture_rows(
        'inline_demo', 'missing_table', directory=seeds_dir, manifest=manifest)
    raise AssertionError('unknown fixture table must fail')
except qf_seeds.QFSeedError as exc:
    assert 'unknown table' in str(exc), exc
print('OK preview/fixture rows, CSV generation and file writing')


# ---------------------------------------------------------------------------
# 7. CLI: seed --list/--profile/--dry-run/--seed/--reset-project/--var
# ---------------------------------------------------------------------------

cli_db = TMP / 'cli.db'


def cli_env(db_path: Path, extra: dict | None = None) -> dict:
    env = dict(os.environ)
    for key in ('QF_APP_DIR', 'QF_DB_DIR', 'QF_DB_MANIFEST', 'QF_SEED_DIR',
                'QF_SEED_PROFILE', 'QF_PACKS', 'QF_ENV', 'FLASK_ENV',
                'QF_ALLOW_DEV_USERS', 'QF_PROJECT_KEY'):
        env.pop(key, None)
    env.update({
        'DATABASE_URL': f'sqlite:///{db_path}',
        'TZ': 'UTC',
        'FLASK_ENV': 'development',
        'QF_AUTO_MIGRATE': '0',
    })
    if extra:
        env.update(extra)
    return env


def run_cli(*args: str, db_path: Path = cli_db, extra: dict | None = None,
            expect: int = 0) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        [PY_BIN, str(ROOT / 'manage.py'), *args],
        cwd=str(ROOT), env=cli_env(db_path, extra),
        capture_output=True, text=True, timeout=180)
    assert proc.returncode == expect, (args, proc.returncode, proc.stdout[-2000:],
                                       proc.stderr[-2000:])
    return proc


listed = run_cli('seed', '--list', '--json')
listed_names = {row['name'] for row in json.loads(listed.stdout)['profiles']}
assert {'base', 'demo', 'minimal', 'test'} <= listed_names, listed_names
human_list = run_cli('seed', '--list')
assert 'minimal' in human_list.stdout and 'dev-only' not in human_list.stdout
print('OK CLI seed --list human and JSON output')

assert not cli_db.exists()
missing_reset_dry = run_cli('seed', '--reset-project', '--dry-run', '--json')
assert json.loads(missing_reset_dry.stdout)['deleted'] == 0
assert not cli_db.exists(), 'CLI reset dry-run created the SQLite database file'
dry_cli = run_cli('seed', '--profile', 'minimal', '--dry-run', '--json')
dry_json = json.loads(dry_cli.stdout)
assert dry_json['dry_run'] is True and dry_json['created'] == 3, dry_json
assert not cli_db.exists(), 'CLI dry-run created the SQLite database file'
missing = run_cli('seed', '--profile', 'does_not_exist', '--dry-run',
                  expect=1)
assert 'not found' in missing.stderr
print('OK CLI dry-run is write-free and invalid profile exits non-zero')

seeded = run_cli('seed', '--profile', 'minimal', '--json')
seeded_json = json.loads(seeded.stdout)
assert seeded_json['created'] == 3 and seeded_json['profile'] == 'minimal'
assert cli_db.exists()
conn = sqlite3.connect(cli_db)
admin_row = conn.execute(
    "SELECT username, password_hash FROM users WHERE username='admin'").fetchone()
assert admin_row and check_password_hash(admin_row[1], 'admin123')
role_names = {r[0] for r in conn.execute('SELECT name FROM roles')}
assert role_names == {'Admin', 'User'}, role_names
conn.close()
login_probe = subprocess.run(
    [PY_BIN, '-c', (
        "import sys; sys.path.insert(0, '.'); "
        "from app import app; app.config['WTF_CSRF_ENABLED']=False; "
        "c=app.test_client(); "
        "r=c.post('/auth/login', data={'username':'admin','password':'admin123'}); "
        "home=c.get('/'); "
        "print(r.status_code, home.status_code, len(home.data))")],
    cwd=str(ROOT), env=cli_env(cli_db), capture_output=True, text=True,
    timeout=120)
assert login_probe.returncode == 0, login_probe.stderr[-2000:]
login_status, home_status, home_size = login_probe.stdout.strip().split()[:3]
assert login_status == '302' and home_status == '200' and int(home_size) > 1000
print('OK CLI seed --profile minimal leaves admin login usable')

repeat_cli = run_cli('seed', '--profile', 'minimal', '--json')
repeat_json = json.loads(repeat_cli.stdout)
assert (repeat_json['created'], repeat_json['updated'], repeat_json['skipped']) == (0, 3, 0)

cli_seed_dir = TMP / 'cli-seeds'
write_yaml(cli_seed_dir / 'param_demo.yaml', {
    'version': 1,
    'profile': 'param_demo',
    'records': [{
        'model': 'system_settings',
        'key': {'key': 'cli_param'},
        'fields': {'key': 'cli_param', 'value': {'expr': 'params.tag'}},
    }],
})
param_cli = run_cli(
    'seed', '--profile', 'param_demo', '--seed-dir', str(cli_seed_dir),
    '--var', 'tag=hello', '--seed', '77', '--json')
param_json = json.loads(param_cli.stdout)
assert param_json['created'] == 1 and param_json['seed'] == 77, param_json
conn = sqlite3.connect(cli_db)
assert conn.execute(
    "SELECT value FROM system_settings WHERE key='cli_param'").fetchone()[0] == 'hello'
conn.close()

reset_dry = run_cli('seed', '--reset-project', '--dry-run', '--json')
reset_dry_json = json.loads(reset_dry.stdout)
assert reset_dry_json['dry_run'] is True and reset_dry_json['deleted'] == 4, reset_dry_json
conn = sqlite3.connect(cli_db)
assert conn.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 1
conn.close()
reset_minimal = run_cli(
    'seed', '--profile', 'minimal', '--reset-project', '--json')
reset_minimal_json = json.loads(reset_minimal.stdout)
assert reset_minimal_json['deleted'] == 3, reset_minimal_json
conn = sqlite3.connect(cli_db)
assert conn.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 0
assert conn.execute('SELECT COUNT(*) FROM roles').fetchone()[0] == 0
assert conn.execute(
    "SELECT COUNT(*) FROM system_settings WHERE key='cli_param'").fetchone()[0] == 1
tables_before = {r[0] for r in conn.execute(
    "SELECT name FROM sqlite_master WHERE type='table'")}
assert 'users' in tables_before and 'patients' in tables_before
conn.close()
reset_all = run_cli('seed', '--reset-project', '--json')
assert json.loads(reset_all.stdout)['deleted'] == 1
assert json.loads(run_cli('seed', '--reset-project', '--json').stdout)['deleted'] == 0
conn = sqlite3.connect(cli_db)
assert conn.execute('SELECT COUNT(*) FROM qf_seed_ledger').fetchone()[0] == 0
assert conn.execute('SELECT COUNT(*) FROM system_settings').fetchone()[0] == 0
assert {r[0] for r in conn.execute(
    "SELECT name FROM sqlite_master WHERE type='table'")} >= tables_before
conn.close()
print('OK CLI --seed/--var, scoped reset dry-run and real reset keep schema')

# Test profile CLI seeding keeps deterministic repeat semantics.
test_db = TMP / 'cli-test-profile.db'
first_test = json.loads(run_cli(
    'seed', '--profile', 'test', '--json', db_path=test_db).stdout)
assert first_test['created'] > 0
second_test = json.loads(run_cli(
    'seed', '--profile', 'test', '--json', db_path=test_db).stdout)
assert (second_test['created'], second_test['updated'], second_test['skipped']) == (
    0, first_test['created'], 0), second_test
print('OK CLI test profile deterministic idempotent repeat')


# ---------------------------------------------------------------------------
# 8. Builder project integration + Seeds tab UI + isolated preview/CSV
# ---------------------------------------------------------------------------

builder_projects = TMP / 'builder-projects'
builder_main_db = TMP / 'builder-main.db'
run_cli('seed', '--profile', 'minimal', '--json', db_path=builder_main_db)
os.environ['DATABASE_URL'] = f'sqlite:///{builder_main_db}'
os.environ['QF_PROJECTS_DIR'] = str(builder_projects)
os.environ['QF_AUTO_MIGRATE'] = '0'
os.environ['FLASK_ENV'] = 'development'
os.environ['QF_SEED_DIR'] = str(ROOT / 'qf' / 'seeds')
os.environ.pop('QF_PROJECT_KEY', None)

from qf_builder_app import create_builder_app  # noqa: E402
from hms.services import qf_builder  # noqa: E402

builder_app = create_builder_app()
builder_app.config['WTF_CSRF_ENABLED'] = False
client = builder_app.test_client()
login = client.post('/builder/auth/login',
                    data={'username': 'admin', 'password': 'admin123'},
                    follow_redirects=False)
assert login.status_code == 302, login.status_code
assert client.get('/builder').status_code == 200
created = client.post('/builder/projects',
                      data={'name': 'Seed Project', 'slug': 'seed-project'},
                      follow_redirects=False)
assert created.status_code == 302
slug = 'seed-project'
project_dir = builder_projects / slug
project_db = project_dir / 'app.db'
profile_path = project_dir / 'qf' / 'seeds' / 'core_demo.yaml'
write_yaml(profile_path, {
    'version': 1,
    'profile': 'core_demo',
    'description': 'Builder seed demo',
    'seed': 9,
    'records': [
        {'model': 'roles', 'alias': 'role_admin', 'key': {'name': 'Admin'},
         'fields': {'name': 'Admin', 'is_db_admin': True,
                    'permissions': {'manage_data': True}}},
        {'model': 'roles', 'alias': 'role_user', 'key': {'name': 'User'},
         'fields': {'name': 'User', 'permissions': {'view_dashboard': True}}},
        {'model': 'users', 'alias': 'admin_user', 'key': {'username': 'admin'},
         'fields': {'username': 'admin', 'email': 'admin@example.test',
                    'password': {'password': 'admin123'},
                    'first_name': 'Seed', 'last_name': 'Admin',
                    'role_id': {'ref': 'role_admin'}}},
        {'model': 'system_settings', 'key': {'key': 'seed_batch'},
         'fields': {'key': 'seed_batch',
                    'value': {'template': '{params.batch}-{seed}'}}},
    ],
    'params': {'batch': 'builder'},
})
profiles_listed = qf_builder.list_seed_profiles(slug)
assert any(p['name'] == 'core_demo' for p in profiles_listed), profiles_listed
seed_validation = qf_builder.validate_project_seeds(slug)
assert seed_validation['ok'], seed_validation
project_validation = qf_builder.validate_project(slug)
assert not [e for e in project_validation['errors'] if e.startswith('seed:')]
assert not project_db.exists()
dry_seed = qf_builder.seed_project(slug, 'core_demo', dry_run=True)
assert dry_seed['ok'] and dry_seed['created'] == 4, dry_seed
assert not project_db.exists(), 'builder dry-run created app.db'
preview = qf_builder.preview_project_seed(slug, 'core_demo', today=TODAY)
assert len(preview['tables']['users']) == 1
assert check_password_hash(preview['tables']['users'][0]['password_hash'], 'admin123')
assert preview['tables']['system_settings'][0]['value'] == 'builder-9'
fixture_csv = qf_builder.project_fixture_csv(slug, 'core_demo', 'users', today=TODAY)
assert fixture_csv.splitlines()[0].startswith('id,username,email,password_hash')
assert 'admin@example.test' in fixture_csv
assert not project_db.exists(), 'builder preview/CSV created app.db'

seed_report = qf_builder.seed_project(slug, 'core_demo')
assert seed_report['ok'] and seed_report['created'] == 4, seed_report
assert project_db.exists()
conn = sqlite3.connect(project_db)
admin_hash = conn.execute(
    "SELECT password_hash FROM users WHERE username='admin'").fetchone()[0]
assert check_password_hash(admin_hash, 'admin123')
assert conn.execute("SELECT value FROM system_settings WHERE key='seed_batch'").fetchone()[0] == 'builder-9'
conn.close()
repeat_seed = qf_builder.seed_project(slug, 'core_demo')
assert (repeat_seed['created'], repeat_seed['updated'], repeat_seed['skipped']) == (0, 4, 0)
conn = sqlite3.connect(project_db)
conn.execute("INSERT INTO roles (name, description, is_system_role, is_db_admin) VALUES ('ManualRole', 'keep me', 0, 0)")
conn.commit()
conn.close()

reset_dry = qf_builder.seed_project(slug, reset=True, dry_run=True)
assert reset_dry['ok'] and reset_dry['dry_run'] is True and reset_dry['deleted'] == 4, reset_dry
conn = sqlite3.connect(project_db)
assert conn.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 1
assert conn.execute("SELECT COUNT(*) FROM roles WHERE name='ManualRole'").fetchone()[0] == 1
conn.close()
reset_real = qf_builder.seed_project(slug, 'core_demo', reset=True)
assert reset_real['ok'] and reset_real['deleted'] == 4, reset_real
conn = sqlite3.connect(project_db)
assert conn.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 0
assert conn.execute('SELECT COUNT(*) FROM roles').fetchone()[0] == 1
assert conn.execute("SELECT COUNT(*) FROM roles WHERE name='ManualRole'").fetchone()[0] == 1
assert conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='users'").fetchone()
conn.close()
print('OK builder seed_project dry-run/upsert/reset isolate project ledger')

# Builder Seeds UI handlers: list, dry run, run, reset confirm form and CSV.
page = client.get(f'/builder/{slug}/seeds')
assert page.status_code == 200
page_text = page.get_data(as_text=True)
assert 'Declarative seed profiles' in page_text and 'core_demo' in page_text
ui_dry = client.post(f'/builder/{slug}/seeds/run',
                     data={'profile': 'core_demo', 'dry_run': '1'},
                     follow_redirects=True)
assert ui_dry.status_code == 200
assert 'Dry run' in ui_dry.get_data(as_text=True)
conn = sqlite3.connect(project_db)
assert conn.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 0
conn.close()
ui_run = client.post(f'/builder/{slug}/seeds/run',
                     data={'profile': 'core_demo', 'seed': '12'},
                     follow_redirects=True)
assert ui_run.status_code == 200
ui_run_text = ui_run.get_data(as_text=True)
assert 'Seeded' in ui_run_text and 'created 4' in ui_run_text
conn = sqlite3.connect(project_db)
assert conn.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 1
assert conn.execute("SELECT value FROM system_settings WHERE key='seed_batch'").fetchone()[0] == 'builder-12'
conn.close()
ui_reset_dry = client.post(f'/builder/{slug}/seeds/reset',
                           data={'profile': 'core_demo', 'dry_run': '1'},
                           follow_redirects=True)
assert ui_reset_dry.status_code == 200
assert 'Would remove' in ui_reset_dry.get_data(as_text=True)
conn = sqlite3.connect(project_db)
assert conn.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 1
conn.close()
ui_reset = client.post(f'/builder/{slug}/seeds/reset',
                       data={'profile': 'core_demo'},
                       follow_redirects=True)
assert ui_reset.status_code == 200
assert 'Removed' in ui_reset.get_data(as_text=True)
conn = sqlite3.connect(project_db)
assert conn.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 0
assert conn.execute("SELECT COUNT(*) FROM roles WHERE name='ManualRole'").fetchone()[0] == 1
conn.close()
csv_response = client.get(
    f'/builder/{slug}/seeds/fixture.csv?profile=core_demo&table=users')
assert csv_response.status_code == 200
assert csv_response.mimetype == 'text/csv'
csv_body = csv_response.get_data(as_text=True)
assert csv_body.splitlines()[0].startswith('id,username,email,password_hash')
assert 'admin@example.test' in csv_body
bad_csv = client.get(
    f'/builder/{slug}/seeds/fixture.csv?profile=core_demo&table=missing',
    follow_redirects=True)
assert bad_csv.status_code == 200
assert 'unknown table' in bad_csv.get_data(as_text=True)
print('OK builder Seeds tab wired handlers: run, dry-run, reset, CSV')

# Invalid seeds surface through project validation and block runs.
write_yaml(project_dir / 'qf' / 'seeds' / 'bad.yaml', {
    'version': 1, 'profile': 'bad', 'records': [
        {'model': 'users', 'key': {'username': 'x'},
         'fields': {'username': 'x', 'no_such_column': 1}},
    ],
})
bad_validation = qf_builder.validate_project_seeds(slug)
assert not bad_validation['ok']
assert any('no_such_column' in error for error in bad_validation['errors'])
project_validation = qf_builder.validate_project(slug)
assert any(e.startswith('seed: ') for e in project_validation['errors'])
bad_run = qf_builder.seed_project(slug, 'bad')
assert bad_run['ok'] is False and bad_run['errors']
(project_dir / 'qf' / 'seeds' / 'bad.yaml').unlink()
print('OK invalid builder seed profile fails project validation and run')


# ---------------------------------------------------------------------------
# 9. Warehouse ERP example profiles and CLI
# ---------------------------------------------------------------------------

warehouse_manifest = ROOT / 'examples' / 'warehouse_erp' / 'qf' / 'db' / 'manifest.yaml'
warehouse_seed_dir = ROOT / 'examples' / 'warehouse_erp' / 'qf' / 'seeds'
for name in ('base', 'warehouse'):
    result = qf_seeds.validate_profile(
        name, directory=warehouse_seed_dir, manifest=warehouse_manifest)
    assert result['ok'], (name, result['errors'])
warehouse_plan = qf_seeds.build_plan(
    'warehouse', directory=warehouse_seed_dir, manifest=warehouse_manifest)
assert warehouse_plan['chain'] == ['base', 'warehouse']
assert len(warehouse_plan['records']) == 19
wh_preview_a = qf_seeds.preview_profile(
    'warehouse', directory=warehouse_seed_dir, manifest=warehouse_manifest,
    seed=120, today=TODAY)
wh_preview_b = qf_seeds.preview_profile(
    'warehouse', directory=warehouse_seed_dir, manifest=warehouse_manifest,
    seed=120, today=TODAY)
assert wh_preview_a['tables'] == wh_preview_b['tables']
assert len(wh_preview_a['tables']['warehouses']) == 2
assert len(wh_preview_a['tables']['items']) == 2
assert len(wh_preview_a['tables']['purchase_orders']) == 1
assert wh_preview_a['tables']['purchase_orders'][0]['order_date'] == TODAY - timedelta(days=3)
assert wh_preview_a['tables']['purchase_orders'][0]['expected_date'] == TODAY + timedelta(days=7)
assert wh_preview_a['tables']['purchase_orders'][0]['notes'] == 'Seeded purchase order DEMO'
wh_admin = next(u for u in wh_preview_a['tables']['users'] if u['username'] == 'admin')
assert check_password_hash(wh_admin['password_hash'], 'admin123')
warehouse_item_seed = {
    row['sku']: (row['lead_time_days'], row['reorder_level'])
    for row in wh_preview_a['tables']['items']
}

wh_db = TMP / 'warehouse-cli.db'
wh_extra = {
    'QF_APP_DIR': str(ROOT / 'examples' / 'warehouse_erp' / 'qf'),
    'QF_DB_DIR': str(ROOT / 'examples' / 'warehouse_erp' / 'qf' / 'db'),
    'QF_DB_MANIFEST': str(warehouse_manifest),
    'QF_PAGES_DIR': str(ROOT / 'examples' / 'warehouse_erp' / 'pages'),
    'QF_PACKS': 'core_platform',
}
wh_list = json.loads(run_cli(
    'seed', '--list', '--json', db_path=wh_db, extra=wh_extra).stdout)
assert {'base', 'warehouse'} <= {p['name'] for p in wh_list['profiles']}
assert not wh_db.exists()
wh_dry = json.loads(run_cli(
    'seed', '--profile', 'warehouse', '--dry-run', '--json',
    db_path=wh_db, extra=wh_extra).stdout)
assert wh_dry['dry_run'] is True and wh_dry['created'] == 19
assert not wh_db.exists()
wh_run = json.loads(run_cli(
    'seed', '--profile', 'warehouse', '--seed', '120', '--json',
    db_path=wh_db, extra=wh_extra).stdout)
assert wh_run['created'] == 19, wh_run
conn = sqlite3.connect(wh_db)
for table, expected in [('warehouses', 2), ('locations', 2), ('items', 2),
                        ('suppliers', 1), ('customers', 1),
                        ('purchase_orders', 1), ('sales_orders', 1),
                        ('shipments', 1), ('stock_levels', 1),
                        ('stock_movements', 1), ('users', 1)]:
    actual = conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
    assert actual == expected, (table, actual, expected)
assert conn.execute(
    "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='clinics'"
).fetchone()[0] == 0
item_rows = conn.execute(
    'SELECT sku, lead_time_days, reorder_level FROM items ORDER BY sku').fetchall()
assert {row[0]: (row[1], row[2]) for row in item_rows} == warehouse_item_seed
hash_row = conn.execute(
    "SELECT password_hash FROM users WHERE username='admin'").fetchone()
assert check_password_hash(hash_row[0], 'admin123')
conn.close()
wh_repeat = json.loads(run_cli(
    'seed', '--profile', 'warehouse', '--seed', '120', '--json',
    db_path=wh_db, extra=wh_extra).stdout)
assert (wh_repeat['created'], wh_repeat['updated'], wh_repeat['skipped']) == (0, 19, 0)
wh_reset = json.loads(run_cli(
    'seed', '--reset-project', '--dry-run', '--json',
    db_path=wh_db, extra=wh_extra).stdout)
assert wh_reset['deleted'] == 19
conn = sqlite3.connect(wh_db)
assert conn.execute('SELECT COUNT(*) FROM warehouses').fetchone()[0] == 2
conn.close()
wh_reset_real = json.loads(run_cli(
    'seed', '--reset-project', '--json', db_path=wh_db, extra=wh_extra).stdout)
assert wh_reset_real['deleted'] == 19, wh_reset_real
conn = sqlite3.connect(wh_db)
for table in ('warehouses', 'items', 'purchase_orders', 'users', 'roles'):
    assert conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0, table
assert conn.execute(
    "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='warehouses'"
).fetchone()[0] == 1
conn.close()
wh_reseed = json.loads(run_cli(
    'seed', '--profile', 'warehouse', '--seed', '120', '--json',
    db_path=wh_db, extra=wh_extra).stdout)
assert wh_reseed['created'] == 19
conn = sqlite3.connect(wh_db)
item_rows_after = conn.execute(
    'SELECT sku, lead_time_days, reorder_level FROM items ORDER BY sku').fetchall()
assert {row[0]: (row[1], row[2]) for row in item_rows_after} == warehouse_item_seed
conn.close()
print('OK warehouse example profiles, deterministic CLI seed and scoped reset')
print('QF SEEDS TESTS PASSED')
