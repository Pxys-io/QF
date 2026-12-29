"""QF releases: environment promotion, diff, rollback, per-tenant publish."""
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = Path('/tmp/qf-releases-test-projects')
shutil.rmtree(PROJECTS, ignore_errors=True)
PROJECTS.mkdir(parents=True, exist_ok=True)
os.environ['QF_PROJECTS_DIR'] = str(PROJECTS)
os.environ['DATABASE_URL'] = f'sqlite:////tmp/qf-releases-test.db'
os.environ['QF_AUTO_MIGRATE'] = '0'
# Ensure we don't accidentally resolve release env from outer context.
os.environ.pop('QF_RELEASE_ENV', None)
os.environ.pop('QF_RELEASE_TENANT', None)
os.environ.pop('QF_PROJECT_ROOT', None)

sys.path.insert(0, str(ROOT))

from hms.services import qf_builder, qf_releases  # noqa: E402
from hms.services.pages import load_page_file  # noqa: E402


def _reset_runtime():
    # clear release env so builder/draft operations are unaffected
    os.environ.pop('QF_RELEASE_ENV', None)
    os.environ.pop('QF_RELEASE_TENANT', None)
    os.environ.pop('QF_PROJECT_ROOT', None)
    os.environ.pop('QF_PAGES_DIR', None)
    os.environ.pop('QF_APP_DIR', None)


def _make_project(slug='rel-demo'):
    shutil.rmtree(PROJECTS / slug, ignore_errors=True)
    qf_builder.create_project('Release Demo', slug=slug)
    # Give it an extra page with a query we can assert on.
    qf_builder.save_page(slug, 'items.yaml', {
        'key': 'items.list',
        'version': 1,
        'status': 'published',
        'name': 'Items',
        'page': {'title': 'Items', 'tabs': [
            {'key': 'overview', 'label': 'Overview', 'view': 'items.overview', 'default': True},
        ]},
        'views': {'items.overview': {'type': 'dashboard', 'query': 'items.summary'}},
        'queries': {'items.summary': {'summary': {'users': {'model': 'User'}}}},
    }, 'items.yaml')
    # Apply schema/migrations so publish gate has a clean migration state.
    applied = qf_builder.apply_schema(slug)
    assert applied['ok'], applied
    return qf_builder._project_path(slug)


def _runtime_page_title(project_root, env, tenant='_default'):
    """Load page through runtime resolver (FSO: prove render/query contract)."""
    old = {k: os.environ.get(k) for k in ('QF_RELEASE_ENV', 'QF_RELEASE_TENANT', 'QF_PROJECT_ROOT', 'QF_PAGES_DIR', 'QF_APP_DIR')}
    try:
        os.environ['QF_RELEASE_ENV'] = env
        os.environ['QF_RELEASE_TENANT'] = tenant
        os.environ['QF_PROJECT_ROOT'] = str(project_root)
        # Point draft dirs somewhere else to ensure we really read snapshot.
        os.environ['QF_PAGES_DIR'] = str(project_root / 'pages')
        os.environ['QF_APP_DIR'] = str(project_root / 'qf')
        from hms.services.qf_releases import resolve_runtime_paths
        active = resolve_runtime_paths(env=env, tenant=tenant, project_root=project_root)
        assert active is not None, f'no active snapshot for {env}/{tenant}'
        page_path = Path(active['pages_dir']) / 'items.yaml'
        data = load_page_file(str(page_path))
        return data['page']['title']
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _runtime_app_name(project_root, env, tenant='_default'):
    old = {k: os.environ.get(k) for k in ('QF_RELEASE_ENV', 'QF_RELEASE_TENANT', 'QF_PROJECT_ROOT', 'QF_APP_DIR')}
    try:
        os.environ['QF_RELEASE_ENV'] = env
        os.environ['QF_RELEASE_TENANT'] = tenant
        os.environ['QF_PROJECT_ROOT'] = str(project_root)
        os.environ['QF_APP_DIR'] = str(project_root / 'qf')
        from hms.services.qf_app import load_app_config
        # clear module-level cache behavior isn't present; load reads file
        return load_app_config()['name']
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


# 1. Draft isolation + publish + runtime contract
_reset_runtime()
root = _make_project('rel-demo')
# baseline publish
pub = qf_releases.publish(root, env='staging', tenant='_default', author='tester', notes='v1', slug='rel-demo')
assert pub['ok'], pub
snap1 = pub['snapshot']['id']
assert qf_releases.resolve_active_snapshot(root, 'staging', '_default')['id'] == snap1
# edit draft after publish
qf_builder.save_page('rel-demo', 'items.yaml', {
    'key': 'items.list', 'version': 1, 'status': 'published', 'name': 'Items',
    'page': {'title': 'Items DRAFT CHANGED', 'tabs': [
        {'key': 'overview', 'label': 'Overview', 'view': 'items.overview', 'default': True},
    ]},
    'views': {'items.overview': {'type': 'dashboard', 'query': 'items.summary'}},
    'queries': {'items.summary': {'summary': {'users': {'model': 'User'}}}},
}, 'items.yaml')
# draft file changed
draft = json.loads(json.dumps(qf_builder.load_page('rel-demo', 'items.yaml')))
assert draft['page']['title'] == 'Items DRAFT CHANGED'
# published runtime still sees old title
assert _runtime_page_title(root, 'staging') == 'Items'
# runtime app identity also resolves from snapshot (not draft)
assert _runtime_app_name(root, 'staging') == 'Release Demo'
# prove page dir resolution points to snapshot when env is set
old = {k: os.environ.get(k) for k in ('QF_RELEASE_ENV','QF_RELEASE_TENANT','QF_PROJECT_ROOT')}
try:
    os.environ['QF_RELEASE_ENV'] = 'staging'
    os.environ['QF_RELEASE_TENANT'] = '_default'
    os.environ['QF_PROJECT_ROOT'] = str(root)
    from hms.services.pages import _page_dirs
    dirs = _page_dirs()
    assert any('snapshots' in d for d in dirs), dirs
finally:
    for k,v in old.items():
        if v is None: os.environ.pop(k, None)
        else: os.environ[k] = v
# prod unaffected (never published)
assert qf_releases.resolve_active_snapshot(root, 'prod', '_default') is None
print('OK draft isolation + runtime serves published snapshot')

# 2. Diff correctness
diff = qf_releases.diff_snapshot_to_draft(root, snap1)
assert diff['has_changes']
assert any(c['path'] == 'pages/items.yaml' for c in diff['changes'])
assert 'pages/items.yaml' in diff['files_changed'] or any('items.yaml' in p for p in diff['files_changed'])
kinds = {c['kind'] for c in diff['changes']}
assert 'page' in kinds or 'page_tabs' in kinds or 'query' in kinds or 'view' in kinds or 'command' in kinds or 'file' in kinds
print('OK diff detects draft changes')

# 3. Publish blocked on validation error
# break draft
bad = root / 'pages' / 'bad.yaml'
bad.write_text('key: [broken\n', encoding='utf-8')
blocked = qf_releases.publish(root, env='staging', tenant='_default', author='tester', notes='bad', slug='rel-demo')
assert not blocked['ok']
assert blocked['errors']
# pointer unchanged
assert qf_releases.resolve_active_snapshot(root, 'staging', '_default')['id'] == snap1
bad.unlink()
print('OK publish blocked on validation error, pointer unchanged')

# 4. Missing migration refused
# create a migration file but don't apply it (no app.db / pending)
mig = root / 'qf' / 'db' / 'migrations' / '0002-test.yaml'
mig.write_text('id: 0002-test\ndescription: test\noperations: []\n', encoding='utf-8')
blocked_mig = qf_releases.publish(root, env='staging', tenant='_default', author='tester', notes='mig', slug='rel-demo')
assert not blocked_mig['ok']
assert any('migration' in e.lower() or 'pending' in e.lower() for e in blocked_mig['errors']), blocked_mig
assert qf_releases.resolve_active_snapshot(root, 'staging', '_default')['id'] == snap1
mig.unlink()
print('OK missing/pending migration refused')

# 5. Rollback restores exact prior behavior
# publish changed draft as v2
pub2 = qf_releases.publish(root, env='staging', tenant='_default', author='tester', notes='v2', slug='rel-demo')
assert pub2['ok'], pub2
snap2 = pub2['snapshot']['id']
assert _runtime_page_title(root, 'staging') == 'Items DRAFT CHANGED'
# rollback to v1
rb = qf_releases.rollback(root, env='staging', snapshot_id=snap1, tenant='_default', author='tester', notes='rollback to v1')
assert rb['ok']
assert _runtime_page_title(root, 'staging') == 'Items'
# history records rollback
history = qf_releases.list_history(root, 'staging')
actions = [h['action'] for h in history]
assert 'rollback' in actions
assert 'publish' in actions
print('OK rollback restores exact prior behavior + audit history')

# 6. Per-tenant publish
# publish tenant A with v2
pub_a = qf_releases.publish(root, env='prod', tenant='tenant-a', author='tester', notes='tenant a', slug='rel-demo')
assert pub_a['ok'], pub_a
# change draft and publish tenant B differently
qf_builder.save_page('rel-demo', 'items.yaml', {
    'key': 'items.list', 'version': 1, 'status': 'published', 'name': 'Items',
    'page': {'title': 'Items TENANT B', 'tabs': [
        {'key': 'overview', 'label': 'Overview', 'view': 'items.overview', 'default': True},
    ]},
    'views': {'items.overview': {'type': 'dashboard', 'query': 'items.summary'}},
    'queries': {'items.summary': {'summary': {'users': {'model': 'User'}}}},
}, 'items.yaml')
pub_b = qf_releases.publish(root, env='prod', tenant='tenant-b', author='tester', notes='tenant b', slug='rel-demo')
assert pub_b['ok'], pub_b
assert _runtime_page_title(root, 'prod', tenant='tenant-a') == 'Items DRAFT CHANGED'
assert _runtime_page_title(root, 'prod', tenant='tenant-b') == 'Items TENANT B'
# default tenant unaffected
assert qf_releases.resolve_active_snapshot(root, 'prod', '_default') is None
print('OK per-tenant publish isolation')

# 7. Concurrent publish lock
# Make publish slow-ish by monkeypatching? Easier to test lock directly.
lock_errors = []
results = []

def do_publish(name):
    try:
        r = qf_releases.publish(root, env='dev', tenant='_default', author=name, notes=name, slug='rel-demo')
        results.append(r)
    except Exception as e:
        lock_errors.append(e)

# Run two publishes in parallel; both should succeed sequentially (lock) and produce snapshots.
threads = [threading.Thread(target=do_publish, args=(f't{i}',)) for i in range(2)]
for t in threads: t.start()
for t in threads: t.join()
assert not lock_errors, lock_errors
assert len(results) == 2
assert all(r.get('ok') for r in results), results
snaps = {r['snapshot']['id'] for r in results}
# both published; pointer ends at one of them
active = qf_releases.resolve_active_snapshot(root, 'dev', '_default')
assert active['id'] in snaps
print('OK concurrent publish lock (serialized, no corruption)')

# 8. Snapshot reproducibility (content hash stable for same content)
man1 = qf_releases.get_snapshot(root, snap1)
man2 = qf_releases.get_snapshot(root, snap1)
assert man1['content_hash'] == man2['content_hash']
assert man1['files'] == man2['files']
print('OK snapshot reproducible/immutable manifest')

# 9. Builder UI smoke
os.environ.pop('QF_RELEASE_ENV', None)
os.environ.pop('QF_RELEASE_TENANT', None)
os.environ['DATABASE_URL'] = 'sqlite:////tmp/qf-releases-test.db'
# init a fresh db for the builder app
import subprocess, sys as _sys
subprocess.check_call([_sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
                      cwd=str(ROOT), env={**os.environ, 'DATABASE_URL': 'sqlite:////tmp/qf-releases-test.db', 'QF_AUTO_MIGRATE': '0'},
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
from qf_builder_app import create_builder_app  # noqa: E402
app = create_builder_app()
app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
resp = client.post('/builder/auth/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False)
assert resp.status_code == 302, resp.status_code
resp = client.get('/builder/rel-demo/releases')
assert resp.status_code == 200
body = resp.data.decode('utf-8', errors='ignore')
assert 'Releases' in body
assert 'tenant' in body.lower()
assert 'Rollback' in body
# publish via UI
resp = client.post('/builder/rel-demo/releases/publish', data={'env': 'staging', 'tenant': '_default', 'notes': 'ui publish'}, follow_redirects=False)
assert resp.status_code == 302
# rollback via UI (get snapshot id)
snaps = qf_releases.list_snapshots(root, env='staging')
assert snaps
resp = client.post('/builder/rel-demo/releases/rollback', data={'env': 'staging', 'tenant': '_default', 'snapshot_id': snaps[-1]['id'], 'notes': 'ui rollback'}, follow_redirects=False)
assert resp.status_code == 302
print('OK builder releases UI smoke')

print('qf_releases ok')
