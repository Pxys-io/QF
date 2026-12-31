"""Full HMS representation test through the QF visual builder.

Imports the repository's real QF application (qf/ + pack-owned pages), validates it,
renders every Page Studio screen and every element editor, applies the full
88-table schema to the project database, and verifies the schema diff is clean.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = Path('/tmp/hms-builder-representation')
shutil.rmtree(PROJECTS, ignore_errors=True)
os.environ['QF_PROJECTS_DIR'] = str(PROJECTS)
os.environ.setdefault(
    'DATABASE_URL', f'sqlite:///{ROOT / "instance" / "test-suite.db"}')
os.environ['QF_AUTO_MIGRATE'] = '0'
sys.path.insert(0, str(ROOT))

from qf_builder_app import create_builder_app  # noqa: E402
from hms.services import qf_builder  # noqa: E402

result = qf_builder.import_qf_app(ROOT, name='HealthOS QF', slug='healthos',
                                  overwrite=True)
summary = result['summary']
validation = result['validation']
assert validation['ok'], validation
assert summary['tables'] == 88, summary
assert summary['relations'] == 234, summary
expected_pages = sum(
    1 for p in (ROOT / 'packs' / 'core_platform' / 'pages').glob('*.yaml')
    if not p.name.startswith('_')
) + sum(
    1 for p in (ROOT / 'packs' / 'healthcare' / 'pages').glob('*.yaml')
    if not p.name.startswith('_')
)
assert summary['pages'] == expected_pages, (summary['pages'], expected_pages)
assert summary['services'] == 114, summary
source_pages = set()
for _pack in ('core_platform', 'healthcare'):
    source_pages |= {p.name for p in (ROOT / 'packs' / _pack / 'pages').glob('*.yaml')}
# legacy fallback
legacy = ROOT / 'hms' / 'pages' / 'definitions'
if legacy.is_dir():
    source_pages |= {p.name for p in legacy.glob('*.yaml')}
project_pages = {p.name for p in (PROJECTS / 'healthos' / 'pages').glob('*.yaml')}
# filter to non-underscore for comparison parity with builder copy
source_pages = {n for n in source_pages if n}
project_pages = {n for n in project_pages if n}
assert source_pages == project_pages, (source_pages ^ project_pages)
print(f'OK imported {summary["pages"]} pages, {summary["tables"]} tables, '
      f'{summary["relations"]} relations, {summary["services"]} services')
assert qf_builder.load_service('healthos', 'financial.deposit_balance')[
    'provider'] == 'qf'
build = qf_builder.build_services('healthos')
assert not build['errors'], build['errors']
assert build['service_count'] == 114
assert build['declarative'] == 112 and build['connector'] == 2
assert build['internal_connectors'] == 0
print('OK built 114 services (112 declarative, 2 external connector)')

# Runtime-only connector capabilities are captured in qf/runtime.yaml.
runtime = qf_builder._read_yaml(PROJECTS / 'healthos' / 'qf' / 'runtime.yaml', {})
assert runtime.get('commands') and runtime.get('queries')
print(f'OK captured {len(runtime["queries"])} query and '
      f'{len(runtime["commands"])} command runtime capabilities')

app = create_builder_app()
app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
assert client.post('/builder/auth/login',
                   data={'username': 'admin', 'password': 'admin123'},
                   follow_redirects=False).status_code == 302

pages = qf_builder.list_pages('healthos')
assert len(pages) == expected_pages, (len(pages), expected_pages)
sections = ['overview', 'tabs', 'views', 'actions', 'queries', 'commands',
            'exports', 'field_sets']
start = time.perf_counter()
requests = 0
bad = []


def get(url):
    global requests
    requests += 1
    response = client.get(url)
    if response.status_code != 200:
        bad.append((url, response.status_code))
    return response


for page in pages:
    filename = page['filename']
    data = page['data']
    for section in sections:
        get(f'/builder/healthos/pages/{filename}/designer?section={section}')
    for key, view in (data.get('views') or {}).items():
        get(f'/builder/healthos/pages/{filename}/designer?section=views&edit={key}')
        for index in range(len(view.get('fields') or [])):
            get(f'/builder/healthos/pages/{filename}/designer'
                f'?section=views&view={key}&index={index}&list_key=fields')
        for index in range(len(view.get('columns') or [])):
            get(f'/builder/healthos/pages/{filename}/designer'
                f'?section=views&view={key}&index={index}&list_key=columns')
    for key in (data.get('queries') or {}):
        get(f'/builder/healthos/pages/{filename}/designer'
            f'?section=queries&edit={key}')
    for key in (data.get('commands') or {}):
        get(f'/builder/healthos/pages/{filename}/designer'
            f'?section=commands&edit={key}')
    for key in (data.get('actions') or {}):
        get(f'/builder/healthos/pages/{filename}/designer'
            f'?section=actions&edit={key}')
    for key in (data.get('exports') or {}):
        get(f'/builder/healthos/pages/{filename}/designer'
            f'?section=exports&edit={key}')

assert not bad, bad[:10]
assert requests > 1500, requests
print(f'OK rendered {requests} Page Studio screens/elements in '
      f'{time.perf_counter() - start:.1f}s')

assert client.get('/builder/healthos/services').status_code == 200
for service_name in qf_builder.list_services('healthos'):
    assert client.get(f'/builder/healthos/services/{service_name}').status_code == 200
print('OK rendered every service editor')

# The imported app can be materialised into its own database.
applied = qf_builder.apply_schema('healthos')
assert applied['ok'], applied
assert len(applied['schema']['tables_created']) == 88
rows = qf_builder.list_rows('healthos', 'users')
assert rows['columns'] and rows['total'] == 0
diff = qf_builder.schema_diff('healthos')
assert not diff['missing_tables'] and not diff['extra_tables'], diff
assert not diff['missing_columns'] and not diff['extra_columns'], diff
assert not diff['missing_indexes'] and not diff['missing_unique_constraints'], diff
print('OK applied 88 tables and schema diff is clean')

patient_id = qf_builder.insert_row('healthos', 'patients', {
    'first_name': 'Representation', 'last_name': 'Service',
    'patient_number': 'PT-REP-SVC', 'date_of_birth': date(1990, 1, 1),
    'gender': 'F', 'is_active': 1, 'registration_date': datetime.utcnow(),
})['inserted']
for index, (amount, direction, method) in enumerate(
        [(100, 'deposit', 'cash'), (30, 'payment', 'deposit'),
         (10, 'refund', 'cash')]):
    qf_builder.insert_row('healthos', 'payments', {
        'patient_id': patient_id, 'receipt_number': f'REP-{index}',
        'amount': amount, 'direction': direction, 'method': method,
        'created_at': datetime.utcnow()})
run = subprocess.run([
    sys.executable, str(ROOT / 'scripts' / 'run_qf_service.py'),
    '--project', str(PROJECTS / 'healthos'),
    '--name', 'financial.deposit_balance',
    '--params', json.dumps({'patient_id': patient_id}),
], capture_output=True, text=True, timeout=60)
payload = json.loads(run.stdout or '{}')
assert run.returncode == 0 and payload.get('ok'), (run.stdout, run.stderr)
assert payload['result']['balance'] == 60.0, payload
qf_run = subprocess.run([
    sys.executable, str(ROOT / 'scripts' / 'run_qf_service.py'),
    '--project', str(PROJECTS / 'healthos'),
    '--name', 'staff.search', '--params', json.dumps({'q': 'a'}),
], capture_output=True, text=True, timeout=60)
qf_payload = json.loads(qf_run.stdout or '{}')
assert qf_run.returncode == 0 and qf_payload.get('ok'), (
    qf_run.stdout, qf_run.stderr)
assert qf_payload['provider'] == 'qf'
external_run = subprocess.run([
    sys.executable, str(ROOT / 'scripts' / 'run_qf_service.py'),
    '--project', str(PROJECTS / 'healthos'),
    '--name', 'clinical.code_systems', '--params', '{}',
], capture_output=True, text=True, timeout=60)
external_payload = json.loads(external_run.stdout or '{}')
assert external_run.returncode == 0 and external_payload.get('ok'), (
    external_run.stdout, external_run.stderr)
assert external_payload['provider'] == 'connector'
print('OK project qf services execute and the external connector remains explicit')

manifest = qf_builder.language_manifest()
assert not manifest['parity_errors'], manifest['parity_errors']
assert qf_builder.validate_project('healthos')['ok']
print('OK language manifest in parity and project validation clean')
print('HMS BUILDER REPRESENTATION PASSED')
