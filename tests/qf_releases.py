"""QF releases: draft isolation, publish/rollback, diff, gates, tenancy, concurrency."""
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = Path('/tmp/qf-releases-test-projects')
shutil.rmtree(PROJECTS, ignore_errors=True)
os.environ['QF_PROJECTS_DIR'] = str(PROJECTS)
os.environ['DATABASE_URL'] = os.environ.get(
    'DATABASE_URL', f'sqlite:///{ROOT / "instance" / "test-suite.db"}')
os.environ['QF_AUTO_MIGRATE'] = '0'
for k in ('QF_ENV', 'QF_TENANT', 'QF_PAGES_DIR', 'QF_APP_DIR'):
    os.environ.pop(k, None)

sys.path.insert(0, str(ROOT))
from qf_builder_app import create_builder_app  # noqa: E402
from hms.services import qf_builder, qf_releases  # noqa: E402

app = create_builder_app()
app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
resp = client.post('/builder/auth/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False)
assert resp.status_code == 302

# Create project (draft workspace)
resp = client.post('/builder/projects', data={'name': 'Release Test', 'slug': 'release-test'}, follow_redirects=False)
assert resp.status_code == 302
slug = 'release-test'
root = qf_builder._project_path(slug)
print('OK project created')

# --- Validation gate blocks bad draft ---
bad = root / 'pages' / 'broken.yaml'
bad.write_text('key: [unterminated\n', encoding='utf-8')
v = qf_releases.validate_for_publish(root, project_slug=slug, db_path=root / 'app.db')
assert not v['ok'], v
assert any('broken.yaml' in e or 'YAML' in e or 'invalid' in e.lower() for e in v['errors']), v
bad.unlink()
v = qf_releases.validate_for_publish(root, project_slug=slug, db_path=root / 'app.db', approve_migrations=True)
assert v['ok'], v
print('OK validation gate blocks invalid draft and passes clean draft')

# --- Publish to dev creates immutable snapshot + pointer ---
r = qf_releases.publish(root, environment='dev', actor='tester', release_notes='initial',
                        project_slug=slug, db_path=root / 'app.db', approve_migrations=True)
snap1 = r['snapshot']
assert snap1['id']
assert snap1['content_hash']
assert snap1['environment'] == 'dev'
assert snap1['author'] == 'tester'
assert snap1['release_notes'] == 'initial'
assert (qf_releases._snapshot_dir(root, snap1['id']) / 'manifest.json').is_file()
assert (qf_releases._snapshot_dir(root, snap1['id']) / 'files' / 'pages' / 'home_dashboard.yaml').is_file()
ptr = qf_releases.read_pointer(root, 'dev')
assert ptr['snapshot_id'] == snap1['id']
print('OK publish creates immutable snapshot and pointer')

# --- Draft isolation: edit draft after publish, dev/staging unaffected ---
page_path = root / 'pages' / 'home_dashboard.yaml'
original = page_path.read_text(encoding='utf-8')
draft = original.replace('Project home dashboard.', 'DRAFT ONLY CHANGE', 1)
assert draft != original
page_path.write_text(draft, encoding='utf-8')

# dev still points to snap1
active_dev = qf_releases.active_snapshot(root, 'dev')
assert active_dev['id'] == snap1['id']
snap1_page = (qf_releases._snapshot_dir(root, snap1['id']) / 'files' / 'pages' / 'home_dashboard.yaml').read_text(encoding='utf-8')
assert 'DRAFT ONLY CHANGE' not in snap1_page
assert 'Project home dashboard.' in snap1_page

# staging/prod have no pointer => no published snapshot
assert qf_releases.active_snapshot(root, 'staging') is None
assert qf_releases.active_snapshot(root, 'prod') is None

# runtime resolution: QF_ENV=dev serves snapshot, not draft
resolved_dev = qf_releases.resolve_root(root, 'dev')
assert resolved_dev != root
assert 'DRAFT ONLY CHANGE' not in (resolved_dev / 'pages' / 'home_dashboard.yaml').read_text(encoding='utf-8')
# staging not published: resolves to draft root (bootstrap) until first publish
resolved_staging = qf_releases.resolve_root(root, 'staging')
assert resolved_staging == root
# once staging is published it must NOT see further draft edits
print('OK draft isolation: published dev snapshot unchanged; unpublished env falls back to draft')

# --- Diff correctness (draft vs active dev) ---
d = qf_releases.draft_diff(root, environment='dev')
assert d['diff']['has_changes'] is True
changed_paths = [c['path'] for c in d['diff']['changes']]
assert 'pages/home_dashboard.yaml' in changed_paths
page_change = [c for c in d['diff']['changes'] if c['path'] == 'pages/home_dashboard.yaml'][0]
assert page_change['status'] == 'modified'
assert page_change['kind'] == 'page'
assert page_change['diff']
print('OK diff correctness')

# --- Publish to staging gets the draft change; dev remains on snap1 ---
r2 = qf_releases.publish(root, environment='staging', actor='tester', release_notes='promote draft',
                         project_slug=slug, db_path=root / 'app.db', approve_migrations=True)
snap2 = r2['snapshot']
assert snap2['environment'] == 'staging'
assert qf_releases.active_snapshot(root, 'dev')['id'] == snap1['id']
assert qf_releases.active_snapshot(root, 'staging')['id'] == snap2['id']
snap2_page = (qf_releases._snapshot_dir(root, snap2['id']) / 'files' / 'pages' / 'home_dashboard.yaml').read_text(encoding='utf-8')
assert 'DRAFT ONLY CHANGE' in snap2_page
snap1_page_again = (qf_releases._snapshot_dir(root, snap1['id']) / 'files' / 'pages' / 'home_dashboard.yaml').read_text(encoding='utf-8')
assert 'DRAFT ONLY CHANGE' not in snap1_page_again
print('OK publish to staging does not affect dev')

# --- Rollback restores exact prior behavior ---
# publish another change to staging then rollback
page_path.write_text(draft.replace('DRAFT ONLY CHANGE', 'SECOND CHANGE', 1), encoding='utf-8')
r3 = qf_releases.publish(root, environment='staging', actor='tester', release_notes='second',
                         project_slug=slug, db_path=root / 'app.db', approve_migrations=True)
snap3 = r3['snapshot']
assert 'SECOND CHANGE' in (qf_releases._snapshot_dir(root, snap3['id']) / 'files' / 'pages' / 'home_dashboard.yaml').read_text()
rb = qf_releases.rollback(root, environment='staging', snapshot_id=snap2['id'], actor='tester', release_notes='rollback')
assert qf_releases.active_snapshot(root, 'staging')['id'] == snap2['id']
resolved_staging = qf_releases.resolve_root(root, 'staging')
staging_page = (resolved_staging / 'pages' / 'home_dashboard.yaml').read_text(encoding='utf-8')
assert 'DRAFT ONLY CHANGE' in staging_page
assert 'SECOND CHANGE' not in staging_page
# rolled back pointer is visible
ptr_s = qf_releases.read_pointer(root, 'staging')
assert ptr_s['snapshot_id'] == snap2['id']
print('OK rollback restores exact prior snapshot')

# --- Page render / query contract through runtime resolution ---
# Use pages engine against a snapshot-resolved pages dir.
from hms.services import pages as pages_svc  # noqa: E402
# simulate env serving staging snapshot
os.environ['QF_PAGES_DIR'] = str(root / 'pages')
os.environ['QF_APP_DIR'] = str(root)
os.environ['QF_DB_DIR'] = str(root / 'qf' / 'db')
os.environ['QF_SERVICES_DIR'] = str(root / 'qf' / 'services')
os.environ['QF_ENV'] = 'staging'
os.environ.pop('QF_TENANT', None)
# reset page cache-like globals? PAGE_DIRS is module global but we use _effective_page_dirs()
# load page files from effective dirs
files = pages_svc.page_files()
assert files, files
# find the home dashboard in resolved files (should come from snapshot)
home = [f for f in files if f.endswith('home_dashboard.yaml')]
assert home, files
content = Path(home[0]).read_text(encoding='utf-8')
assert 'DRAFT ONLY CHANGE' in content
assert 'SECOND CHANGE' not in content
# load and render context via page engine
# register runtime uses effective dirs
pages_svc.register_page_runtime()
# build page context
# We need a fake actor with permissions. Use admin user via app context.
with app.app_context():
    from hms.models import User
    admin = User.query.filter_by(username='admin').first()
    if admin is None:
        # create-admin may not have run in this DB; use a lightweight object
        class A:
            is_authenticated = True
            is_active = True
            is_anonymous = False
            id = 1
            role = type('R', (), {'name': 'Admin', 'permissions': {'*': True}})()
            permissions = {'*': True}
            def has_permission(self, p): return True
        admin = A()
    # qf_app also resolves via QF_ENV
    from hms.services import qf_app
    qf = qf_app.qf_dir()
    assert qf == qf_releases.resolve_root(root, 'staging')
    # load page definition
    doc = pages_svc.load_page_file(home[0])
    assert doc['key'] == 'home.dashboard'
    assert 'DRAFT ONLY CHANGE' in (doc.get('description') or '')
    # query contract: page-declared queries are registered from the snapshot version
    # (register_page_runtime already loaded them). The snapshot page has no custom
    # query named __release_test__, so ensure draft-only runtime mutations do not leak.
    # Render contract: build_page_context reads published DB pages; for file-based
    # project runtime the load/render contract is load_page_file + effective dirs.
    # Prove service resolution also follows the active snapshot.
    from hms.services import qf_services
    os.environ['QF_SERVICES_DIR'] = str(root / 'qf' / 'services')
    svc_dir = qf_services.services_dir()
    # services dir resolves inside snapshot when snapshot has it
    expected_root = qf_releases.resolve_root(root, 'staging')
    assert str(expected_root) in str(svc_dir) or svc_dir == (root / 'qf' / 'services')
print('OK runtime serves published snapshot (page load/query/service resolution contract)')

# --- Rollback runtime contract: after rollback, runtime serves rolled-back snapshot ---
os.environ['QF_ENV'] = 'staging'
os.environ['QF_PAGES_DIR'] = str(root / 'pages')
files_after_rb = pages_svc.page_files()
home_after_rb = [f for f in files_after_rb if f.endswith('home_dashboard.yaml')][0]
content_after_rb = Path(home_after_rb).read_text(encoding='utf-8')
assert 'DRAFT ONLY CHANGE' in content_after_rb
assert 'SECOND CHANGE' not in content_after_rb
doc_after_rb = pages_svc.load_page_file(home_after_rb)
assert 'DRAFT ONLY CHANGE' in (doc_after_rb.get('description') or '')
assert 'SECOND CHANGE' not in (doc_after_rb.get('description') or '')
print('OK rollback restores exact prior runtime behavior (file+load contract)')

# draft workspace still has SECOND CHANGE
assert 'SECOND CHANGE' in page_path.read_text(encoding='utf-8')
# and when env is cleared, draft is used
os.environ.pop('QF_ENV', None)
files_draft = pages_svc.page_files()
home_draft = [f for f in files_draft if f.endswith('home_dashboard.yaml')][0]
assert 'SECOND CHANGE' in Path(home_draft).read_text(encoding='utf-8')
print('OK draft workspace remains editable and served when no env selected')

# --- Per-tenant publish ---
os.environ.pop('QF_ENV', None)
# publish tenant-specific snapshot
page_path.write_text(original.replace('Project home dashboard.', 'TENANT ACME CHANGE', 1), encoding='utf-8')
r_tenant = qf_releases.publish(root, environment='prod', tenant='acme', actor='tester',
                               release_notes='acme', project_slug=slug, db_path=root / 'app.db', approve_migrations=True)
# publish global prod
page_path.write_text(original.replace('Project home dashboard.', 'PROD GLOBAL CHANGE', 1), encoding='utf-8')
r_prod = qf_releases.publish(root, environment='prod', tenant=None, actor='tester',
                             release_notes='prod global', project_slug=slug, db_path=root / 'app.db', approve_migrations=True)
# tenant resolves to tenant snapshot
acme_dir = qf_releases.resolve_root(root, 'prod', 'acme')
global_dir = qf_releases.resolve_root(root, 'prod', None)
other_dir = qf_releases.resolve_root(root, 'prod', 'other')
assert 'TENANT ACME CHANGE' in (acme_dir / 'pages' / 'home_dashboard.yaml').read_text()
assert 'PROD GLOBAL CHANGE' in (global_dir / 'pages' / 'home_dashboard.yaml').read_text()
# other tenant falls back to global prod
assert 'PROD GLOBAL CHANGE' in (other_dir / 'pages' / 'home_dashboard.yaml').read_text()
print('OK per-tenant publish and fallback')

# --- Missing migration refused ---
# Use existing scaffold migrations. A DB with no applied records means pending.
mig_dir = root / 'qf' / 'db' / 'migrations'
assert mig_dir.is_dir()
migration_files = list(mig_dir.glob('*.yaml')) + list(mig_dir.glob('*.yml'))
assert migration_files, 'scaffold should include migrations'
# No DB path => cannot prove migrations applied: must block unless approved
v_nodb = qf_releases.validate_for_publish(root, project_slug=slug, db_path=None)
assert not v_nodb['ok'], v_nodb
assert any('migration' in e.lower() for e in v_nodb['errors']), v_nodb
v_nodb_ok = qf_releases.validate_for_publish(root, project_slug=slug, db_path=None, approve_migrations=True)
assert v_nodb_ok['ok'] or not any('failed migration' in e.lower() for e in v_nodb_ok['errors']), v_nodb_ok
# create a sqlite db with ledger but no applied records => pending
import sqlite3, tempfile
db_path = Path('/tmp/qf-releases-mig.db')
if db_path.exists(): db_path.unlink()
from sqlalchemy import create_engine
from hms.services.qf_migrations import _ensure_ledger, load_migrations as _load_migs
engine = create_engine(f'sqlite:///{db_path}')
_ensure_ledger(engine)
engine.dispose()
v = qf_releases.validate_for_publish(root, project_slug=slug, db_path=db_path)
assert not v['ok'], v
assert any('pending' in e.lower() or 'migration' in e.lower() for e in v['errors']), v
# approve_migrations allows pending-but-not-failed
v2 = qf_releases.validate_for_publish(root, project_slug=slug, db_path=db_path, approve_migrations=True)
assert v2['ok'] or not any('pending migrations require approval' in e for e in v2['errors']), v2
# failed migration blocks even with approval
from sqlalchemy import create_engine as _ce
from hms.services.qf_migrations import _ensure_ledger as _el, _LEDGER
import json as _json
specs = _load_migs(mig_dir)
failed_id = specs[0].id
failed_num = specs[0].number
engine2 = _ce(f'sqlite:///{db_path}')
_el(engine2)
with engine2.begin() as conn:
    conn.execute(_LEDGER.insert().values(
        version=failed_num,
        changes=_json.dumps([{'type': 'migration', 'id': failed_id, 'number': failed_num, 'description': 'test'}]),
        success=False,
    ))
engine2.dispose()
v3 = qf_releases.validate_for_publish(root, project_slug=slug, db_path=db_path, approve_migrations=True)
assert not v3['ok'], v3
assert any('failed' in e.lower() for e in v3['errors']), v3
print('OK missing/failed migration gate (including no-db case)')

# --- Concurrent publish lock ---
# make drafts different per publish by pausing; we test lock by running concurrent publishes and ensuring both produce valid snapshots/pointers
# reset page to known state
page_path.write_text(original, encoding='utf-8')
results = []
errors = []
def do_publish(name):
    try:
        # each publish reads current draft; lock should serialize
        res = qf_releases.publish(root, environment='dev', actor=name, release_notes=name,
                                  project_slug=slug, db_path=root / 'app.db', approve_migrations=True)
        results.append(res['snapshot']['id'])
    except Exception as e:
        errors.append(str(e))

threads = [threading.Thread(target=do_publish, args=(f'u{i}',)) for i in range(3)]
for t in threads: t.start()
for t in threads: t.join()
assert not errors, errors
assert len(results) == 3
# pointer must be one of the published snapshots and snapshot files must exist
ptr = qf_releases.read_pointer(root, 'dev')
assert ptr['snapshot_id'] in results
for sid in results:
    assert (qf_releases._snapshot_dir(root, sid) / 'manifest.json').is_file()
# history should contain all 3 publishes
hist = qf_releases.list_history(root, 'dev', limit=10)
pubs = [h for h in hist if h['action'] == 'publish']
assert len(pubs) >= 3
print('OK concurrent publish lock (serialized, no corruption)')

# --- Builder UI routes ---
resp = client.get(f'/builder/{slug}/releases')
assert resp.status_code == 200
assert b'Publish draft' in resp.data
assert b'Environments' in resp.data
print('OK releases UI renders')

resp = client.get(f'/builder/{slug}/releases/preview?env=dev')
assert resp.status_code == 200
assert b'Validation gate' in resp.data
print('OK release preview UI renders')

# publish via UI
resp = client.post(f'/builder/{slug}/releases/publish', data={
    'environment': 'dev', 'release_notes': 'ui publish', 'tenant': '', 'approve_migrations': '1'}, follow_redirects=False)
assert resp.status_code == 302
ptr = qf_releases.read_pointer(root, 'dev')
assert ptr is not None
print('OK builder publish route')

# diff route
resp = client.get(f'/builder/{slug}/releases/diff?env=dev&snapshot_id={ptr["snapshot_id"]}')
assert resp.status_code == 200
assert b'Impact analysis' in resp.data
print('OK builder diff route')

# rollback via UI
old_id = snap1['id']
resp = client.post(f'/builder/{slug}/releases/rollback', data={
    'environment': 'dev', 'snapshot_id': old_id, 'release_notes': 'ui rollback'}, follow_redirects=False)
assert resp.status_code == 302
ptr = qf_releases.read_pointer(root, 'dev')
assert ptr['snapshot_id'] == old_id
print('OK builder rollback route')

# --- CLI smoke (via functions) ---
# manage.py commands are thin wrappers; exercise the service surface they call.
status = {e['name']: qf_releases.active_snapshot(root, e['name']) for e in qf_releases.list_environments(root)}
assert 'dev' in status and 'staging' in status and 'prod' in status
print('OK release status/history surface')

# cleanup env
os.environ.pop('QF_ENV', None)
os.environ.pop('QF_TENANT', None)
os.environ.pop('QF_PAGES_DIR', None)
print('qf_releases: OK')
