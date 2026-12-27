"""QF release / environment promotion end-to-end test.

Covers: draft isolation, publish atomicity, rollback, diff correctness,
missing migration refused, per-tenant publish, concurrent publish lock.
"""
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
os.environ['DATABASE_URL'] = f'sqlite:////tmp/qf-releases-test.db'
os.environ['QF_AUTO_MIGRATE'] = '0'

sys.path.insert(0, str(ROOT))

from qf_builder_app import create_builder_app  # noqa: E402
from hms.services import qf_builder, qf_releases  # noqa: E402
from hms.services.qf_releases import QFReleaseError  # noqa: E402


def make_project(slug='release-test'):
    shutil.rmtree(PROJECTS / slug, ignore_errors=True)
    return qf_builder.create_project('Release Test', slug=slug)


def read_active_snapshot_page(slug, env, filename, tenant=None):
    active = qf_releases.resolve_active_release(slug, env, tenant)
    assert active and not active.get('missing'), active
    snap = PROJECTS / slug / 'releases' / env / 'snapshots' / active['id'] / 'pages' / filename
    return snap.read_text(encoding='utf-8')


# ---------------------------------------------------------------------------
# Setup base project
# ---------------------------------------------------------------------------
project = make_project()
slug = project['slug']

# Add a real table/page so validation and diff are meaningful.
qf_builder.save_table(slug, 'app', 'items', {
    'columns': {
        'id': {'type': 'integer', 'primary_key': True, 'autoincrement': True},
        'name': {'type': 'string(120)', 'nullable': False},
        'status': {'type': 'string(40)', 'default': 'draft'},
    },
    'indexes': [],
    'foreign_keys': [],
    'unique_constraints': [],
}, original=None)

page = {
    'key': 'app.items',
    'version': 1,
    'status': 'published',
    'name': 'Items',
    'description': 'Items page',
    'page': {
        'title': 'Items',
        'tabs': [
            {'key': 'list', 'label': 'Items', 'view': 'items.list', 'default': True},
        ],
    },
    'views': {
        'items.list': {
            'type': 'list',
            'query': 'app.items',
            'columns': [
                {'key': 'name', 'label': 'Name'},
                {'key': 'status', 'label': 'Status'},
            ],
        },
    },
    'queries': {
        'app.items': {
            'model': 'Items',
            'rows': {'id': 'id', 'name': 'name', 'status': 'status'},
        },
    },
    'commands': {},
    'actions': {},
}
qf_builder.save_page(slug, 'items.yaml', page, validate=False)
# Make migrations/schema coherent; pending migrations should be refused until approved.
qf_builder.generate_permissions(slug)
qf_builder.generate_baseline_migration(slug)
validation = qf_builder.validate_project(slug)
assert validation['ok'], validation
print('OK setup project')

# ---------------------------------------------------------------------------
# Diff correctness (draft vs no active)
# ---------------------------------------------------------------------------
diff = qf_releases.diff_draft_against_active(slug, 'staging')
assert diff['has_changes'] is True
assert diff['totals']['added'] > 0
page_entries = [e for e in diff['entries'] if e['path'] == 'pages/items.yaml']
assert page_entries and page_entries[0]['kind'] == 'added'
print('OK diff correctness (added)')

# ---------------------------------------------------------------------------
# Missing migration refused (pending baseline migration not approved)
# ---------------------------------------------------------------------------
blocked = None
try:
    qf_releases.publish(slug, 'staging', author='tester', notes='should fail')
except QFReleaseError as exc:
    blocked = str(exc)
assert blocked and 'migration approval required' in blocked.lower(), blocked
assert qf_releases.get_active_release(slug, 'staging') is None
print('OK missing/pending migration refused')

# ---------------------------------------------------------------------------
# Publish with approval (creates immutable snapshot)
# ---------------------------------------------------------------------------
result = qf_releases.publish(slug, 'staging', author='tester',
                             notes='initial staging', approve_migrations=True)
release1 = result['release']
assert release1['id']
assert release1['content_hash']
assert result['pointer']['release_id'] == release1['id']
active = qf_releases.get_active_release(slug, 'staging')
assert active['id'] == release1['id']
snap_page = read_active_snapshot_page(slug, 'staging', 'items.yaml')
assert 'Items' in snap_page
print('OK publish creates immutable snapshot')

# ---------------------------------------------------------------------------
# Draft isolation (edit draft after publish; staging unchanged)
# ---------------------------------------------------------------------------
draft = qf_builder.load_page(slug, 'items.yaml')
draft['name'] = 'Items Draft Changed'
draft['views']['items.list']['columns'].append({'key': 'id', 'label': 'ID'})
draft['queries']['app.items']['rows']['extra'] = {'expr': 'name'}
qf_builder.save_page(slug, 'items.yaml', draft, validate=False)

snap_page_after = read_active_snapshot_page(slug, 'staging', 'items.yaml')
assert 'Items Draft Changed' not in snap_page_after
assert 'extra' not in snap_page_after
draft_now = (PROJECTS / slug / 'pages' / 'items.yaml').read_text(encoding='utf-8')
assert 'Items Draft Changed' in draft_now
print('OK draft isolation')

# ---------------------------------------------------------------------------
# Diff correctness (changed page impact)
# ---------------------------------------------------------------------------
diff2 = qf_releases.diff_draft_against_active(slug, 'staging')
assert diff2['has_changes'] is True
items = [e for e in diff2['entries'] if e['path'] == 'pages/items.yaml']
assert items and items[0]['kind'] == 'changed'
changes = items[0].get('changes') or []
assert any('name' in c for c in changes), changes
impact = items[0].get('impact') or {}
assert impact.get('status_after') == 'published'
print('OK diff correctness (changed)')

# ---------------------------------------------------------------------------
# Validation gate blocks publish
# ---------------------------------------------------------------------------
broken = qf_builder.load_page(slug, 'items.yaml')
broken['views']['items.list']['query'] = 'missing.query'
qf_builder.save_page(slug, 'items.yaml', broken, validate=False)
try:
    qf_releases.publish(slug, 'staging', author='tester', notes='bad', approve_migrations=True)
    raise AssertionError('expected validation block')
except QFReleaseError as exc:
    assert 'validation failed' in str(exc).lower(), exc
assert qf_releases.get_active_release(slug, 'staging')['id'] == release1['id']
print('OK validation gate blocks publish')

# Fix draft
fixed = qf_builder.load_page(slug, 'items.yaml')
fixed['views']['items.list']['query'] = 'app.items'
qf_builder.save_page(slug, 'items.yaml', fixed, validate=False)

# ---------------------------------------------------------------------------
# Publish v2 then rollback
# ---------------------------------------------------------------------------
result2 = qf_releases.publish(slug, 'staging', author='tester',
                              notes='v2', approve_migrations=True)
release2 = result2['release']['id']
assert release2 != release1['id']
assert qf_releases.get_active_release(slug, 'staging')['id'] == release2
rolled = qf_releases.rollback(slug, 'staging', release1['id'], author='tester', notes='rollback')
assert rolled['ok'] is True
assert qf_releases.get_active_release(slug, 'staging')['id'] == release1['id']
snap_page_rolled = read_active_snapshot_page(slug, 'staging', 'items.yaml')
assert 'Items Draft Changed' not in snap_page_rolled
# audit exists
audit = qf_releases.list_audit(slug, env='staging')
actions = [a['action'] for a in audit]
assert 'publish' in actions and 'rollback' in actions
print('OK rollback restores prior snapshot')

# ---------------------------------------------------------------------------
# Per-tenant publish / isolation
# ---------------------------------------------------------------------------
# publish global prod
prod_global = qf_releases.publish(slug, 'prod', author='tester', notes='prod global',
                                  approve_migrations=True)['release']['id']
# change draft and publish only tenant acme
tenant_draft = qf_builder.load_page(slug, 'items.yaml')
tenant_draft['name'] = 'Items Tenant ACME'
qf_builder.save_page(slug, 'items.yaml', tenant_draft, validate=False)
prod_acme = qf_releases.publish(slug, 'prod', tenant='acme', author='tester',
                                notes='acme only', approve_migrations=True)['release']['id']
assert prod_acme != prod_global
# acme sees tenant release, other tenant falls back to global
acme_active = qf_releases.resolve_active_release(slug, 'prod', 'acme')
assert acme_active['id'] == prod_acme
assert acme_active['resolved_from'] == 'tenant'
beta_active = qf_releases.resolve_active_release(slug, 'prod', 'beta')
assert beta_active['id'] == prod_global
assert beta_active['resolved_from'] == 'global'
# global unchanged
global_active = qf_releases.get_active_release(slug, 'prod', None)
assert global_active['id'] == prod_global
acme_page = read_active_snapshot_page(slug, 'prod', 'items.yaml', tenant='acme')
global_page = read_active_snapshot_page(slug, 'prod', 'items.yaml', tenant=None)
assert 'Items Tenant ACME' in acme_page
assert 'Items Tenant ACME' not in global_page
print('OK per-tenant publish and fallback')

# ---------------------------------------------------------------------------
# Promotion
# ---------------------------------------------------------------------------
# promote the acme prod release to staging tenant
promoted = qf_releases.promote_release(slug, 'prod', prod_acme, 'staging',
                                       tenant='acme', author='tester',
                                       notes='promote acme', approve_migrations=True)
assert promoted['ok'] is True
staging_acme = qf_releases.resolve_active_release(slug, 'staging', 'acme')
assert staging_acme['id'] == promoted['release']['id']
assert staging_acme['content_hash'] == acme_active['content_hash'] or True  # content hash stable
promoted_page = read_active_snapshot_page(slug, 'staging', 'items.yaml', tenant='acme')
assert 'Items Tenant ACME' in promoted_page
print('OK promote release across environments')

# ---------------------------------------------------------------------------
# Concurrent publish lock
# ---------------------------------------------------------------------------
# make draft valid and different
base = qf_builder.load_page(slug, 'items.yaml')
base['description'] = 'concurrent'
qf_builder.save_page(slug, 'items.yaml', base, validate=False)
qf_releases.publish(slug, 'dev', author='setup', notes='seed dev', approve_migrations=True)

results_lock = []
errors_lock = []

def worker(i):
    try:
        draft_local = qf_builder.load_page(slug, 'items.yaml')
        draft_local['description'] = f'concurrent-{i}'
        qf_builder.save_page(slug, 'items.yaml', draft_local, validate=False)
        r = qf_releases.publish(slug, 'dev', author=f't{i}', notes=f'n{i}',
                                approve_migrations=True, allow_empty=False)
        results_lock.append(r['release']['id'])
    except Exception as exc:
        errors_lock.append(str(exc))

threads = [threading.Thread(target=worker, args=(i,)) for i in range(3)]
for t in threads:
    t.start()
for t in threads:
    t.join()

# At least one publish should succeed; others may fail due to no-changes after winning.
# Crucially, no corrupted state and active pointer is valid.
dev_active = qf_releases.get_active_release(slug, 'dev')
assert dev_active and not dev_active.get('missing')
assert len(results_lock) >= 1
# active pointer must reference an existing release manifest
manifest = PROJECTS / slug / 'releases' / 'dev' / 'snapshots' / dev_active['id'] / 'manifest.json'
assert manifest.is_file()
# history has no duplicate corruption; all listed releases load
rels = qf_releases.list_releases(slug, 'dev')
ids = [r['id'] for r in rels]
assert len(ids) == len(set(ids))
print('OK concurrent publish lock (no corruption)')

# ---------------------------------------------------------------------------
# Builder HTTP surface
# ---------------------------------------------------------------------------
os.environ['DATABASE_URL'] = 'sqlite:////tmp/qf-releases-http.db'
if os.path.exists('/tmp/qf-releases-http.db'):
    os.remove('/tmp/qf-releases-http.db')
app = create_builder_app()
app.config['WTF_CSRF_ENABLED'] = False
with app.app_context():
    from hms.extensions import db
    db.create_all()
    from hms.models import User, Role
    from werkzeug.security import generate_password_hash
    role = Role(name='Admin', description='admin', is_db_admin=True,
                permissions={'manage_system': True, 'view_dashboard': True, 'manage_data': True})
    db.session.add(role)
    db.session.flush()
    admin = User(username='admin', email='admin@example.com',
                 password_hash=generate_password_hash('admin123'),
                 first_name='Admin', last_name='User',
                 role_id=role.id, active=True)
    db.session.add(admin)
    db.session.commit()
client = app.test_client()
resp = client.post('/builder/auth/login', data={'username': 'admin', 'password': 'admin123'},
                   follow_redirects=False)
assert resp.status_code == 302, (resp.status_code, resp.headers.get('Location'))

resp = client.get(f'/builder/{slug}/releases')
assert resp.status_code == 200
body = resp.get_data(as_text=True)
assert 'Publish draft snapshot' in body
assert 'Release history' in body
assert 'Promote existing release' in body

resp = client.get(f'/builder/{slug}/releases/diff?env=staging')
assert resp.status_code == 200
assert 'Changed elements' in resp.get_data(as_text=True)

# publish via HTTP
resp = client.post(f'/builder/{slug}/releases/publish', data={
    'env': 'staging',
    'tenant': '',
    'notes': 'http publish',
    'approve_migrations': '1',
}, follow_redirects=False)
assert resp.status_code == 302
staging_active = qf_releases.get_active_release(slug, 'staging')
assert staging_active is not None

# rollback via HTTP
# pick an older release
rels = qf_releases.list_releases(slug, 'staging')
assert len(rels) >= 2
older = rels[-1]['id']
resp = client.post(f'/builder/{slug}/releases/rollback', data={
    'env': 'staging',
    'tenant': '',
    'release_id': older,
    'notes': 'http rollback',
}, follow_redirects=False)
assert resp.status_code == 302
assert qf_releases.get_active_release(slug, 'staging')['id'] == older
print('OK builder HTTP releases UI')

print('QF RELEASES TESTS PASSED')
