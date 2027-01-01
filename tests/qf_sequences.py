"""Offline idempotent configurable sequence/ID generator tests.

Run with the project virtualenv::

    .venv/bin/python tests/qf_sequences.py

Proves:
* format grammar: random digits, date tokens, sequential counters, UUID/ULID,
  device tokens, escaped braces and validation failures;
* daily reset and scoped counters;
* idempotent replay (same key + payload) and conflict on different payload,
  including persistence across registry reloads;
* command field source, step primitive, expression helper and API endpoint;
* concurrent allocations do not duplicate values;
* Page Studio sequence editor saves/deletes definitions.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path('/tmp/qf-sequences.db')
PROJECTS = Path('/tmp/qf-sequences-builder')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB_PATH) + suffix).unlink(missing_ok=True)
shutil.rmtree(PROJECTS, ignore_errors=True)

os.environ['DATABASE_URL'] = f'sqlite:///{DB_PATH}'
os.environ['QF_AUTO_MIGRATE'] = '0'
os.environ['QF_PROJECTS_DIR'] = str(PROJECTS)
os.environ.pop('QF_APP_DIR', None)
os.environ.pop('QF_DB_DIR', None)
os.environ.pop('QF_DB_MANIFEST', None)
os.environ.pop('QF_PAGES_DIR', None)
sys.path.insert(0, str(ROOT))

from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.services import qf_sequences as qs  # noqa: E402
from hms.services.qf_language import _command_value, safe_eval  # noqa: E402
from hms.services.qf_steps import run_steps  # noqa: E402

with app.app_context():
    import manage  # noqa: E402
    manage.init_db(reset=True)

# The shared HMS page fragment declares real rules and they are registered at
# application startup (page fragment declarations are global like queries).
assert 'lab_accession' in qs.SEQUENCES, qs.SEQUENCES
assert 'food_order' in qs.SEQUENCES, qs.SEQUENCES

NOW = datetime(2027, 1, 2, 10, 30, 0)


def seq(definition: dict, name: str = 'test_seq'):
    try:
        qs.register_sequence(name, definition)
    except Exception:
        qs.clear_sequences()
        raise


def alloc(name='test_seq', **kwargs):
    with app.app_context():
        result = qs.allocate_sequence(name, **kwargs)
        db.session.commit()
        return result


# --- project-level declaration files ---------------------------------------
with app.app_context():
    qs.clear_sequences()
    tmp_qf = Path('/tmp/opencode/qf-sequences-project/qf')
    shutil.rmtree(tmp_qf.parent, ignore_errors=True)
    (tmp_qf / 'sequences').mkdir(parents=True)
    (tmp_qf / 'sequences' / 'ids.yaml').write_text(
        'sequences:\n'
        '  file_rule:\n'
        '    format: "FILE-{seq:03}"\n',
        encoding='utf-8')
    old_app_dir = os.environ.get('QF_APP_DIR')
    os.environ['QF_APP_DIR'] = str(tmp_qf)
    try:
        assert qs.load_project_sequences(force=True) == ['file_rule']
        assert qs.get_sequence('file_rule')['format'] == 'FILE-{seq:03}'
    finally:
        if old_app_dir is None:
            os.environ.pop('QF_APP_DIR', None)
        else:
            os.environ['QF_APP_DIR'] = old_app_dir
        qs.clear_sequences()
print('OK project qf/sequences files load through QF_APP_DIR')

# Use our own registry for the rest of the test, but register in the app
# context so allocation can use the local SQLite tables.
qs.register_sequences({'sequences': {
    'lab_accession': {'format': 'LAB-####-####-####'},
    'food_order': {'format': 'ORD-YYYY-MM-DD-{seq:04}', 'reset': 'daily'},
    'food_rand': {'format': 'ORD-YYYY-MM-DD-####'},
    'us_order': {'format': 'US-YYYY-{MM}-{DD}-{seq:6}'},
    'device_id': {'format': 'RCP-{device}-{ulid}'},
    'uuid_id': {'format': 'U-{uuid}'},
    'hex_id': {'format': 'H-{hex:6}'},
    'escaped': {'format': '{{LIT}}-{YYYY}-{seq:02}'},
    'scoped': {
        'format': 'BR-{seq:04}',
        'scope': {'param': 'branch_id', 'default': 'global'},
    },
    'monthly': {'format': 'MO-{YYYY}{MM}-{seq:03}', 'reset': 'monthly'},
    'api_rule': {'format': 'API-{seq:04}'},
    'conc_seq': {'format': 'C-{seq:04}'},
}})

# --- format grammar ---------------------------------------------------------
lab = alloc('lab_accession', now=NOW)
assert re.fullmatch(r'LAB-\d{4}-\d{4}-\d{4}', lab['value']), lab
assert lab['scope'] == 'global' and lab['replayed'] is False
print('OK LAB-####-####-#### random-digit format')

rand_order = alloc('food_rand', now=NOW)
assert re.fullmatch(r'ORD-2027-01-02-\d{4}', rand_order['value']), rand_order

first = alloc('food_order', now=NOW)
second = alloc('food_order', now=NOW)
next_day = alloc('food_order', now=NOW + timedelta(days=1))
assert first['value'] == 'ORD-2027-01-02-0001', first
assert second['value'] == 'ORD-2027-01-02-0002', second
assert next_day['value'] == 'ORD-2027-01-03-0001', next_day
print('OK braceless date tokens + daily sequential reset')

us = alloc('us_order', now=NOW)
assert us['value'] == 'US-2027-01-02-000001', us
mo1 = alloc('monthly', now=NOW)
mo2 = alloc('monthly', now=NOW + timedelta(days=40))
assert mo1['value'] == 'MO-202701-001', mo1
assert mo2['value'] == 'MO-202702-001', mo2
print('OK braced date tokens, widths and monthly reset')

hex_id = alloc('hex_id', now=NOW)
assert re.fullmatch(r'H-[0-9a-f]{6}', hex_id['value']), hex_id
uuid_id = alloc('uuid_id', now=NOW)
assert re.fullmatch(r'U-[0-9a-f-]{36}', uuid_id['value']), uuid_id
escaped = alloc('escaped', now=NOW)
assert re.fullmatch(r'\{LIT\}-2027-\d{2}', escaped['value']), escaped
with app.app_context():
    device = alloc('device_id', now=NOW, device='pharmacy-1')
    assert device['value'].startswith('RCP-pharmacy-1-'), device
    assert len(device['value'].split('-')[-1]) == 26, device
print('OK hex/uuid/ULID/device/escaped-brace tokens')

# Counter scope isolation.
a1 = alloc('scoped', data={'branch_id': 'A'}, params={'branch_id': 'A'}, now=NOW)
a2 = alloc('scoped', data={'branch_id': 'A'}, params={'branch_id': 'A'}, now=NOW)
b1 = alloc('scoped', data={'branch_id': 'B'}, params={'branch_id': 'B'}, now=NOW)
assert a1['value'] == 'BR-0001' and a2['value'] == 'BR-0002' and b1['value'] == 'BR-0001', (
    a1, a2, b1)

# --- idempotency / offline replay / conflict -------------------------------
keyed = alloc('food_order', now=NOW, idempotency_key='offline-retry-1')
after = alloc('food_order', now=NOW)
replay = alloc('food_order', now=NOW, idempotency_key='offline-retry-1')
assert keyed['value'] == 'ORD-2027-01-02-0003', keyed
assert after['value'] == 'ORD-2027-01-02-0004', after
assert replay['value'] == keyed['value'] and replay['replayed'] is True, (keyed, replay)

# A different payload / sequence / definition with the same key conflicts.
for bad_name, bad_kwargs in (
    ('food_order', {'now': NOW, 'params': {'x': 1}, 'data': {'x': 1}}),
    ('us_order', {'now': NOW}),
):
    try:
        alloc(bad_name, idempotency_key='offline-retry-1', **bad_kwargs)
    except qs.QFSequenceConflictError:
        pass
    else:
        raise AssertionError(f'expected idempotency conflict for {bad_name}')

# Registry reload simulates a process restart; the committed row still wins.
with app.app_context():
    qs.clear_sequences()
    qs.register_sequence('food_order', {
        'format': 'ORD-YYYY-MM-DD-{seq:04}', 'reset': 'daily'})
    replay_after_restart = qs.allocate_sequence(
        'food_order', now=NOW, idempotency_key='offline-retry-1')
    assert replay_after_restart['value'] == keyed['value']
    assert replay_after_restart['replayed'] is True
    # Register the rest again for later checks.
    qs.register_sequences({'sequences': {
        'lab_accession': {'format': 'LAB-####-####-####'},
        'food_rand': {'format': 'ORD-YYYY-MM-DD-####'},
        'us_order': {'format': 'US-YYYY-{MM}-{DD}-{seq:6}'},
        'device_id': {'format': 'RCP-{device}-{ulid}'},
        'uuid_id': {'format': 'U-{uuid}'},
        'hex_id': {'format': 'H-{hex:6}'},
        'escaped': {'format': '{{LIT}}-{YYYY}-{seq:02}'},
        'scoped': {
            'format': 'BR-{seq:04}',
            'scope': {'param': 'branch_id', 'default': 'global'},
        },
        'monthly': {'format': 'MO-{YYYY}{MM}-{seq:03}', 'reset': 'monthly'},
        'api_rule': {'format': 'API-{seq:04}'},
    'conc_seq': {'format': 'C-{seq:04}'},
    }})
print('OK idempotent replay survives registry/process reload and conflicts fail closed')

# --- declarative integrations ----------------------------------------------
with app.app_context():
    ctx = {'actor': None}
    data = {'request_id': 'cmd-seq-1'}
    source = {'sequence': 'food_order', 'idempotency_key': '$request_id'}
    code1 = _command_value(source, data, data, ctx)
    code2 = _command_value(source, data, data, ctx)
    assert code1 == code2 and re.fullmatch(r'ORD-\d{4}-\d{2}-\d{2}-\d{4}', code1), (code1, code2)

    step_spec = {'steps': [
        {'primitive': {'name': 'sequence', 'key': 'us_order',
                       'idempotency_key': '$request_id', 'as': 'num'}},
        {'return': {'num': '@num'}},
    ]}
    step1 = run_steps(step_spec, ctx, {'request_id': 'step-seq-1'})
    step2 = run_steps(step_spec, ctx, {'request_id': 'step-seq-1'})
    assert step1['num'] == step2['num'] and step1['num'].startswith(f"US-{datetime.now().year}-"), (step1, step2)

    expr1 = safe_eval("sequence('us_order', 'expr-seq-1')")
    expr2 = safe_eval("sequence('us_order', 'expr-seq-1')")
    assert expr1 == expr2 and expr1.startswith(f"US-{datetime.now().year}-"), (expr1, expr2)
    db.session.commit()
print('OK command field source, step sequence primitive and safe expression')

# --- concurrency: 6 workers allocate 4 IDs each; all unique -----------------
def worker(_):
    values = []
    with app.app_context():
        for _i in range(4):
            values.append(qs.generate_sequence(
                'food_rand', now=NOW).split('-')[-1])
        db.session.commit()
    return values


with ThreadPoolExecutor(max_workers=6) as pool:
    batches = list(pool.map(worker, range(6)))
all_values = [value for batch in batches for value in batch]
assert len(all_values) == 24 and len(set(all_values)) == 24, all_values
print('OK concurrent allocations produce 24 unique values')


def seq_worker(_):
    values = []
    with app.app_context():
        for _i in range(3):
            values.append(qs.generate_sequence('conc_seq'))
        db.session.commit()
    return values


with ThreadPoolExecutor(max_workers=6) as pool:
    seq_batches = list(pool.map(seq_worker, range(6)))
seq_values = sorted(value for batch in seq_batches for value in batch)
expected = [f'C-{index:04d}' for index in range(1, 19)]
assert seq_values == expected, (seq_values, expected)
print('OK concurrent sequential allocations are duplicate-free and contiguous')

# --- local API endpoint -----------------------------------------------------
client = app.test_client()
login = client.post('/api/token', json={'username': 'admin', 'password': 'admin123'})
assert login.status_code == 200, login.get_data(as_text=True)
headers = {'Authorization': 'Bearer ' + login.get_json()['access_token'],
           'Idempotency-Key': 'api-retry-1'}
response = client.post('/api/sequences/api_rule', json={'branch': 'x'},
                       headers=headers)
assert response.status_code == 200, response.get_data(as_text=True)
api_first = response.get_json()['data']
assert api_first['value'] == 'API-0001' and api_first['replayed'] is False, api_first
response = client.post('/api/sequences/api_rule', json={'branch': 'x'},
                       headers=headers)
api_second = response.get_json()['data']
assert api_second['value'] == api_first['value'] and api_second['replayed'] is True
print('OK POST /api/sequences/<key> with Idempotency-Key header')

# --- validation failures fail closed ---------------------------------------
for bad in (
    {'format': ''},
    {'format': 'BAD-{nope}'},
    {'format': 'BAD-{seq:00}'},
    {'format': 'BAD-{rand:999}'},
    {'format': 'BAD-{YYYY'},
    {'format': 'OK', 'reset': 'hourly'},
    {'format': 'OK', 'unknown_key': True},
):
    try:
        qs.validate_sequence_spec('bad_rule', bad)
    except qs.QFSequenceError:
        pass
    else:
        raise AssertionError(f'invalid sequence accepted: {bad}')
try:
    qs.validate_sequence_spec('bad name', {'format': 'X-{seq}'})
except qs.QFSequenceError:
    pass
else:
    raise AssertionError('invalid sequence name accepted')
print('OK malformed formats, names and resets rejected')

# --- builder Page Studio sequence editor -----------------------------------
from qf_builder_app import create_builder_app  # noqa: E402
from hms.services import qf_builder  # noqa: E402

manifest = qf_builder.language_manifest()
assert 'sequence_keys' in manifest and 'format' in manifest['sequence_keys']
assert 'daily' in manifest['sequence_resets']
assert not manifest['parity_errors'], manifest['parity_errors']
builder = create_builder_app()
builder.config['WTF_CSRF_ENABLED'] = False
bclient = builder.test_client()
assert bclient.post('/builder/auth/login',
                    data={'username': 'admin', 'password': 'admin123'},
                    follow_redirects=False).status_code == 302
assert bclient.post('/builder/projects',
                    data={'name': 'Sequence Studio', 'slug': 'sequences'},
                    follow_redirects=False).status_code == 302
page_yaml = '''key: sequences.studio
version: 1
status: draft
name: Sequence Studio
page:
  title: Sequence Studio
  tabs:
    - {key: main, label: Main, view: main}
views:
  main: {type: list, query: main}
queries:
  main: {model: User, rows: {id: id, username: username}}
actions: {}
commands: {}
'''
assert bclient.post('/builder/sequences/pages/new',
                    data={'filename': 'studio.yaml', 'page': page_yaml},
                    follow_redirects=False).status_code == 302
base = '/builder/sequences/pages/studio.yaml/designer'
html = bclient.get(f'{base}?section=sequences').get_data(as_text=True)
assert 'Sequences' in html and 'section=sequences' in html
response = bclient.post(f'{base}/sequence/save', data={
    'key': 'food_order', 'format': 'ORD-YYYY-MM-DD-{seq:04}',
    'reset': 'daily', 'scope': '', 'device': '', 'permission': '',
    'description': 'Food orders', 'original': '',
}, follow_redirects=False)
assert response.status_code == 302, response.status_code
saved = qf_builder.load_page('sequences', 'studio.yaml')
assert saved['sequences']['food_order']['format'] == 'ORD-YYYY-MM-DD-{seq:04}'
assert saved['sequences']['food_order']['reset'] == 'daily'
html = bclient.get(f'{base}?section=sequences&edit=food_order').get_data(as_text=True)
assert 'ORD-YYYY-MM-DD-{seq:04}' in html and 'Edit sequence' in html
response = bclient.post(f'{base}/sequence/delete',
                        data={'key': 'food_order'}, follow_redirects=False)
assert response.status_code == 302
assert 'food_order' not in (qf_builder.load_page('sequences', 'studio.yaml')
                            .get('sequences') or {})
print('OK Page Studio sequences section saves, edits and deletes rules')

print('QF SEQUENCES TESTS PASSED')
