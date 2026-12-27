"""Environment promotion, diff/rollback, publish history and tenant isolation.

Covers the acceptance criteria for issue #7 and the second-opinion findings:
draft isolation, immutable reproducible snapshots, runtime render/query
contract across publish and rollback, diff correctness for added/removed YAML,
validation/migration gates (including failed/unavailable migrations and
environment approval policy), stale validation cache invalidation for
``qf/services``, per-tenant release isolation and ownership checks, concurrent
publish locking, builder UI release controls, CLI commands, and existing
project export/import.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from urllib.parse import unquote

from werkzeug.security import generate_password_hash

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = Path('/tmp/qf-release-test-projects')
shutil.rmtree(PROJECTS, ignore_errors=True)
os.environ['QF_PROJECTS_DIR'] = str(PROJECTS)
os.environ.setdefault(
    'DATABASE_URL', f'sqlite:///{ROOT / "instance" / "test-suite.db"}')
os.environ['QF_AUTO_MIGRATE'] = '0'
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from hms.services import qf_builder, qf_releases as releases  # noqa: E402
from qf_builder_app import create_builder_app  # noqa: E402

SLUG = 'release-demo'
PROJECT = PROJECTS / SLUG


def page_doc(title: str) -> dict:
    return {
        'key': 'app.items',
        'version': 1,
        'status': 'published',
        'name': title,
        'description': f'{title} page',
        'page': {
            'title': title,
            'tabs': [{'key': 'list', 'label': 'List',
                      'view': 'items.list', 'default': True}],
        },
        'views': {
            'items.list': {
                'type': 'list',
                'query': 'app.items',
                'columns': [{'key': 'id', 'label': 'ID'},
                            {'key': 'name', 'label': 'Name'}],
            }
        },
        'queries': {
            'app.items': {
                'model': 'Items',
                'rows': {'id': 'id', 'name': 'name'},
            }
        },
        'actions': {},
        'commands': {},
    }


def home_page_doc() -> dict:
    return {
        'key': 'home.landing',
        'version': 1,
        'status': 'published',
        'name': 'Home Added',
        'description': 'Added page for diff and runtime checks.',
        'page': {
            'title': 'Home Added',
            'tabs': [{'key': 'overview', 'label': 'Overview',
                      'view': 'home.overview', 'default': True}],
        },
        'views': {
            'home.overview': {'type': 'dashboard', 'query': 'app.summary'},
        },
        'queries': {
            'app.summary': {'summary': {'users': {'model': 'User'}}},
        },
        'actions': {},
        'commands': {},
    }


def runtime_probe(environment: str, tenant: str = '') -> dict:
    """Render pages through the real HMS runtime against the active snapshot."""
    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith('QF_')
    }
    env.update({
        'PYTHONPATH': str(ROOT),
        'QF_PROJECT_DIR': str(PROJECT),
        'QF_PROJECTS_DIR': str(PROJECTS),
        'QF_ENVIRONMENT': environment,
        'QF_TENANT': tenant,
        'DATABASE_URL': f'sqlite:///{PROJECT / "app.db"}',
        'QF_AUTO_MIGRATE': '0',
        'QF_PACKS': 'core_platform',
    })
    script = r'''
import json, os
from app import app
app.config["WTF_CSRF_ENABLED"] = False
client = app.test_client()
login = client.post("/auth/login",
                    data={"username": "admin", "password": "admin123"},
                    follow_redirects=False)
item = client.get("/q/app.items")
body = item.get_data(as_text=True)
home = client.get("/q/home.landing")
home_body = home.get_data(as_text=True)
print(json.dumps({
    "login": login.status_code,
    "item_status": item.status_code,
    "home_status": home.status_code,
    "has_v1": "Items V1" in body,
    "has_v2": "Items V2" in body,
    "has_row": "RowOne" in body,
    "has_home": "Home Added" in home_body,
    "snapshot": os.environ.get("QF_RUNTIME_SNAPSHOT", ""),
    "release_id": os.environ.get("QF_RELEASE_ID", ""),
}))
'''
    result = subprocess.run(
        [sys.executable, '-c', script], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, (result.stdout, result.stderr)
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    assert lines, (result.stdout, result.stderr)
    return json.loads(lines[-1])


def sync_dev_pages() -> None:
    """Seed the shared project DB with draft pages (dev sync_pages)."""
    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith('QF_')
    }
    env.update({
        'PYTHONPATH': str(ROOT),
        'QF_PROJECT_DIR': str(PROJECT),
        'QF_PROJECTS_DIR': str(PROJECTS),
        'QF_ENVIRONMENT': 'dev',
        'QF_TENANT': '',
        'DATABASE_URL': f'sqlite:///{PROJECT / "app.db"}',
        'QF_AUTO_MIGRATE': '0',
        'QF_PACKS': 'core_platform',
    })
    script = '''
from app import app
from hms.extensions import db
from hms.services.pages import sync_pages
with app.app_context():
    sync_pages()
    db.session.commit()
print("SYNCED")
'''
    result = subprocess.run(
        [sys.executable, '-c', script], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert 'SYNCED' in result.stdout


def raises(exc_type, fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except exc_type as exc:
        return exc
    raise AssertionError(f'{fn.__name__} did not raise {exc_type.__name__}')


# ---------------------------------------------------------------------------
# Fixture: project + table + page + seeded admin/row + baseline applied
# ---------------------------------------------------------------------------
qf_builder.create_project('Release Demo', SLUG)
qf_builder.save_table(SLUG, 'app', 'items', {
    'columns': {
        'id': {'type': 'integer', 'primary_key': True, 'autoincrement': True},
        'name': {'type': 'string(100)'},
    },
    'indexes': [], 'foreign_keys': [], 'unique_constraints': [],
})
qf_builder.generate_permissions(SLUG)
qf_builder.generate_baseline_migration(SLUG)
qf_builder.save_page(SLUG, 'items.yaml', page_doc('Items V1'))
applied = qf_builder.apply_schema(SLUG)
assert applied['ok'], applied
role_id = qf_builder.insert_row(SLUG, 'roles', {
    'name': 'Admin', 'description': 'Admin', 'permissions': {},
    'table_permissions': {}, 'module_permissions': {},
    'is_system_role': 1, 'is_db_admin': 1,
})['inserted']
qf_builder.insert_row(SLUG, 'users', {
    'username': 'admin', 'email': 'admin@example.test',
    'password_hash': generate_password_hash('admin123'),
    'first_name': 'Admin', 'last_name': 'User', 'employee_id': 'E-1',
    'role_id': role_id, 'active': 1,
})
qf_builder.insert_row(SLUG, 'items', {'name': 'RowOne'})
print('OK project fixture with applied schema, admin and data row')

# ---------------------------------------------------------------------------
# Diff engine: added/removed/modified YAML and impact analysis
# ---------------------------------------------------------------------------
added_msgs = releases._summarize_yaml_changes(
    None, {'key': 'home.dashboard', 'name': 'Home'},
    'pages/home_dashboard.yaml')
assert added_msgs and 'Added' in added_msgs[0]
assert 'home_dashboard' in added_msgs[0] and 'home.dashboard' in added_msgs[0]
removed_msgs = releases._summarize_yaml_changes(
    {'key': 'app.items'}, None, 'pages/items.yaml')
assert removed_msgs and 'Removed' in removed_msgs[0]
table_msgs = releases._summarize_yaml_changes(
    None, {'tables': {'items': {'columns': {}}}},
    'qf/db/tables/app.yaml')
assert table_msgs and 'items' in table_msgs[0]
modified_msgs = releases._summarize_yaml_changes(
    {'page': {'title': 'Old'}}, {'page': {'title': 'New'}},
    'pages/items.yaml')
assert modified_msgs and 'Modified' in modified_msgs[0]
assert 'page.title' in modified_msgs[0]

old_map = {}
new_map = {
    'pages/home_dashboard.yaml': yaml.safe_dump(
        {**home_page_doc(), 'key': 'home.dashboard'},
        sort_keys=False).encode(),
    'qf/db/tables/app.yaml': yaml.safe_dump(
        {'version': 1, 'tables': {'items': {'columns': {}}}},
        sort_keys=False).encode(),
    'qf/services/app.yaml': yaml.safe_dump(
        {'version': 1, 'services': {'items.lookup': {'kind': 'query'}}},
        sort_keys=False).encode(),
}
diff_added = releases.diff_file_maps(old_map, new_map)
assert 'pages/home_dashboard.yaml' in diff_added['added']
assert 'qf/db/tables/app.yaml' in diff_added['added']
assert not diff_added['removed'] and not diff_added['modified']
assert all(change.startswith('Added') for change in diff_added['changes'])
assert 'home.dashboard' in diff_added['impact'].get('pages', [])
assert 'items' in diff_added['impact'].get('tables', [])
assert 'items.lookup' in diff_added['impact'].get('services', [])
diff_removed = releases.diff_file_maps(new_map, old_map)
assert set(diff_removed['removed']) == set(new_map)
assert not diff_removed['added']
print('OK diff engine classifies added/removed/modified YAML + impact')


# ---------------------------------------------------------------------------
# Publish v1 to staging, prove draft isolation and runtime contract
# ---------------------------------------------------------------------------
plan = releases.build_publish_plan(SLUG, 'staging')
assert plan['ok'] and not plan['blockers'], plan
assert not plan['requires_approval'], plan
v1 = releases.publish(SLUG, 'staging', notes='v1 items',
                      actor='tester')
v1_id = v1['id']
v1_hash = v1['content_hash']
assert v1['author'] == 'tester' and v1['notes'] == 'v1 items'
assert v1['environment'] == 'staging' and v1['tenant'] == ''
assert releases.verify_release(SLUG, v1_id)['ok']
assert releases.compute_content_hash(SLUG) == v1_hash
snapshot_text = releases.read_active_snapshot_page(
    SLUG, 'staging', '', 'items.yaml')
assert 'Items V1' in snapshot_text
probe = runtime_probe('staging')
assert probe['login'] == 302 and probe['item_status'] == 200, probe
assert probe['has_v1'] and not probe['has_v2'] and probe['has_row'], probe
assert probe['release_id'] == v1_id, probe
print('OK publish v1 immutable snapshot + runtime page render/query')

# Editing the dev draft must not affect the active staging snapshot.
qf_builder.save_page(SLUG, 'items.yaml', page_doc('Items V2'))
qf_builder.save_page(SLUG, 'landing.yaml', home_page_doc())
assert 'Items V1' in releases.read_active_snapshot_page(
    SLUG, 'staging', '', 'items.yaml')
assert 'Items V2' not in releases.read_active_snapshot_page(
    SLUG, 'staging', '', 'items.yaml')
assert releases.verify_release(SLUG, v1_id)['ok']
assert releases.active_release(SLUG, 'staging')['id'] == v1_id
probe = runtime_probe('staging')
assert probe['has_v1'] and not probe['has_v2'], probe
assert not probe['has_home'], probe
# The dev workspace serves the working files (the only mutable environment).
dev_probe = runtime_probe('dev')
assert dev_probe['has_v2'] and not dev_probe['has_v1'], dev_probe
assert dev_probe['has_home'], dev_probe
draft_diff = releases.diff_draft(SLUG, 'staging')
assert 'pages/landing.yaml' in draft_diff['added']
assert 'pages/items.yaml' in draft_diff['modified']
assert any('Added page pages/landing.yaml'
           in change for change in draft_diff['changes'])
assert 'app.items' in draft_diff['impact'].get('pages', [])
assert 'home.landing' in draft_diff['impact'].get('pages', [])
assert 'app.summary' in draft_diff['impact'].get('queries', [])
print('OK draft edit isolated from staging snapshot and runtime')

# Publish v2: diff vs previous and runtime serves the new behavior.
v2 = releases.publish(SLUG, 'staging', notes='v2 items + home')
v2_id = v2['id']
assert v2_id != v1_id and v2['content_hash'] != v1_hash
assert v2['previous_release'] == v1_id
assert any('landing' in change for change in v2['diff']['changes'])
assert any('Items V2' in change or 'Modified page pages/items.yaml'
           in change for change in v2['diff']['changes'])
assert releases.verify_release(SLUG, v1_id)['ok']
assert releases.verify_release(SLUG, v2_id)['ok']
probe = runtime_probe('staging')
assert probe['has_v2'] and not probe['has_v1'] and probe['has_row'], probe
assert probe['has_home'], probe
assert probe['release_id'] == v2_id, probe
print('OK publish v2 diff vs previous + runtime serves new snapshot')

# ---------------------------------------------------------------------------
# Rollback restores exact prior runtime behavior with audit
# ---------------------------------------------------------------------------
rolled = releases.rollback(SLUG, environment='staging', tenant='',
                           release_id=v1_id, notes='restore v1',
                           actor='operator')
assert rolled['id'] == v1_id
assert releases.active_release(SLUG, 'staging')['id'] == v1_id
assert releases.verify_release(SLUG, v2_id)['ok']  # release still immutable
probe = runtime_probe('staging')
assert probe['has_v1'] and not probe['has_v2'] and probe['has_row'], probe
assert not probe['has_home'], probe
assert probe['release_id'] == v1_id, probe
# Draft is untouched by rollback.
assert 'Items V2' in qf_builder.load_page(SLUG, 'items.yaml')['name']
history = releases.release_history(SLUG, 'staging', '')
rollback_events = [event for event in history
                   if event.get('action') == 'rollback']
assert rollback_events, history
event = rollback_events[-1]
assert event['release_id'] == v1_id and event['tenant'] == ''
assert event['environment'] == 'staging'
assert event['previous_release_id'] == v2_id
assert event['author'] == 'operator' and event['notes'] == 'restore v1'
# Rolling back without an explicit id selects the previous release.
rolled_forward = releases.rollback(SLUG, environment='staging', tenant='')
assert rolled_forward['id'] == v2_id
assert releases.active_release(SLUG, 'staging')['id'] == v2_id
releases.rollback(SLUG, environment='staging', tenant='',
                  release_id=v1_id, actor='operator')
assert releases.active_release(SLUG, 'staging')['id'] == v1_id
# Shared DB page rows from a dev sync must never leak into a snapshot
# environment or resurrect pages absent from the active release.
sync_dev_pages()
probe = runtime_probe('staging')
assert probe['has_v1'] and probe['has_v2'] is False, probe
assert probe['has_row'], probe
assert not probe['has_home'], probe
assert probe['home_status'] != 200, probe
print('OK rollback restores prior runtime behavior with audit')

# ---------------------------------------------------------------------------
# Migration / validation gates
# ---------------------------------------------------------------------------
# Drift without a migration is refused.
qf_builder.save_table(SLUG, 'app', 'extra', {
    'columns': {
        'id': {'type': 'integer', 'primary_key': True, 'autoincrement': True},
        'label': {'type': 'string(80)'},
    },
    'indexes': [], 'foreign_keys': [], 'unique_constraints': [],
})
qf_builder.generate_permissions(SLUG)
drift_plan = releases.build_publish_plan(SLUG, 'staging')
assert not drift_plan['ok'], drift_plan
assert any('extra' in blocker for blocker in drift_plan['blockers']), drift_plan
assert drift_plan['migration']['pending'] == []
assert 'extra' in drift_plan['schema_diff']['missing_tables']
count_before = len(releases.list_releases(SLUG, 'staging', ''))
err = raises(releases.QFReleaseError, releases.publish,
             SLUG, 'staging', approve_migrations=True)
assert 'migration' in str(err).lower() or 'schema' in str(err).lower()
assert len(releases.list_releases(SLUG, 'staging', '')) == count_before
print('OK schema drift without migration blocks publish')

# A pending migration covering the drift requires explicit approval.
qf_builder.save_migration(SLUG, '0002-extra.yaml', {
    'id': '0002-extra',
    'description': 'Add extra table',
    'operations': [{'type': 'create_table', 'table': 'extra'}],
})
pending_plan = releases.build_publish_plan(SLUG, 'staging')
assert pending_plan['ok'] and not pending_plan['blockers'], pending_plan
assert pending_plan['requires_approval']
assert pending_plan['pending_migrations'] == ['0002-extra']
assert any('approval' in reason.lower()
           for reason in pending_plan['approval_reasons'])
raises(releases.QFReleaseError, releases.publish, SLUG, 'staging')
v3 = releases.publish(SLUG, 'staging', approve_migrations=True,
                      notes='with approved migration')
assert v3['migration']['approved'] is True
assert v3['migration']['pending'] == ['0002-extra']
print('OK pending migration requires explicit approval and records it')

# Apply the approved migration so the registry has no pending entries.
applied_extra = qf_builder.apply_schema(SLUG)
assert applied_extra['ok'], applied_extra
assert releases._migration_state(SLUG)['pending'] == []
# Environment policy requires approval even when nothing is pending.
releases.save_environment(SLUG, 'prod', requires_migration_approval=True)
env_plan = releases.build_publish_plan(SLUG, 'prod')
assert env_plan['ok'] and not env_plan['blockers'], env_plan
assert env_plan['requires_approval']
assert env_plan['pending_migrations'] == []
assert any('requires migration approval' in reason
           for reason in env_plan['approval_reasons'])
raises(releases.QFReleaseError, releases.publish, SLUG, 'prod',
       approve_migrations=False)
prod_global = releases.publish(SLUG, 'prod', approve_migrations=True,
                               notes='prod global')
assert prod_global['environment'] == 'prod' and prod_global['tenant'] == ''
print('OK environment requires_migration_approval enforced without pending')

# Failed migrations are hard blockers even with approval.
qf_builder.save_migration(SLUG, '0003-ghost.yaml', {
    'id': '0003-ghost',
    'description': 'Ghost table',
    'operations': [{'type': 'create_table', 'table': 'ghost'}],
})
applied_bad = qf_builder.apply_schema(SLUG)
assert applied_bad['migrations']['failed'], applied_bad
assert applied_bad['migrations']['failed'][0]['id'] == '0003-ghost'
failed_state = releases._migration_state(SLUG)
assert failed_state['failed'] == ['0003-ghost']
assert failed_state['blocked'] and not failed_state['ok']
failed_plan = releases.build_publish_plan(SLUG, 'staging')
assert not failed_plan['ok'] and failed_plan['blockers']
raises(releases.QFReleaseError, releases.publish, SLUG, 'staging',
       approve_migrations=True)
qf_builder.delete_migration(SLUG, '0003-ghost.yaml')
assert releases._migration_state(SLUG)['ok']
print('OK failed migration blocks publish')

# Migration status unavailable blocks publish.
migrations_dir = PROJECT / 'qf' / 'db' / 'migrations'
backup_dir = PROJECT / 'qf' / 'db' / 'migrations-unavailable'
migrations_dir.rename(backup_dir)
try:
    unavailable_state = releases._migration_state(SLUG)
    assert not unavailable_state['available']
    assert unavailable_state['missing_files']
    assert unavailable_state['blocked'] and unavailable_state['blockers']
    unavailable_plan = releases.build_publish_plan(SLUG, 'staging')
    assert not unavailable_plan['ok']
    raises(releases.QFReleaseError, releases.publish, SLUG, 'staging',
           approve_migrations=True)
finally:
    backup_dir.rename(migrations_dir)
assert releases._migration_state(SLUG)['ok']
# A malformed migration file is unavailable (files exist) and still blocks.
bad_migration = migrations_dir / '_bad.yaml'
try:
    bad_migration.write_text('operations: [not-a-mapping\n', encoding='utf-8')
    malformed_state = releases._migration_state(SLUG)
    assert malformed_state['blocked']
    assert not malformed_state['missing_files']
    raises(releases.QFReleaseError, releases.publish, SLUG, 'staging',
           approve_migrations=True)
finally:
    bad_migration.unlink()
assert qf_builder.validate_project(SLUG)['ok']
print('OK unavailable/malformed migration status blocks publish')

# Stale validation cache: service edits invalidate validate_project cache.
assert qf_builder.validate_project(SLUG)['ok']
bad_service = PROJECT / 'qf' / 'services' / '_bad.yaml'
try:
    bad_service.write_text('services: [invalid\n', encoding='utf-8')
    invalid = qf_builder.validate_project(SLUG)
    assert not invalid['ok']
    service_plan = releases.build_publish_plan(SLUG, 'staging')
    assert not service_plan['ok']
    raises(releases.QFReleaseError, releases.publish, SLUG, 'staging',
           approve_migrations=True)
finally:
    bad_service.unlink()
assert qf_builder.validate_project(SLUG)['ok']
print('OK qf/services validation cache invalidation and publish gate')

# ---------------------------------------------------------------------------
# Per-tenant publishing and strict tenant isolation
# ---------------------------------------------------------------------------
acme = releases.publish(SLUG, 'prod', 'acme',
                        approve_migrations=True, notes='acme prod')
acme_id = acme['id']
assert acme['tenant'] == 'acme'
assert releases.active_release(SLUG, 'prod', 'acme')['id'] == acme_id
assert releases.active_release(SLUG, 'prod', 'beta') is None
assert releases.active_release(SLUG, 'prod', '')['id'] == prod_global['id']
# Listing is filtered strictly by tenant.
acme_list = releases.list_releases(SLUG, 'prod', 'acme')
assert len(acme_list) == 1 and acme_list[0]['id'] == acme_id
assert releases.list_releases(SLUG, 'prod', 'beta') == []
assert all(rec['id'] != acme_id
           for rec in releases.list_releases(SLUG, 'prod', ''))
assert all(rec['id'] != acme_id
           for rec in releases.list_releases(SLUG, None, ''))
# Global prod release from earlier must not appear in acme listing.
assert all(rec['id'] != prod_global['id'] for rec in acme_list)
# History / audit is tenant scoped.
assert all(event.get('tenant') == 'acme'
           for event in releases.release_history(SLUG, 'prod', 'acme'))
assert any(event.get('action') == 'publish'
           and event.get('release_id') == acme_id
           for event in releases.release_history(SLUG, 'prod', 'acme'))
assert releases.release_history(SLUG, 'prod', 'beta') == []
assert all(event.get('release_id') != acme_id
           for event in releases.release_history(SLUG, '', ''))
# Cross-tenant rollback / diff / promotion are refused.
raises(releases.QFReleaseError, releases.rollback, SLUG,
       environment='prod', tenant='beta', release_id=acme_id)
assert releases.active_release(SLUG, 'prod', 'beta') is None
raises(releases.QFReleaseError, releases.rollback, SLUG,
       environment='prod', tenant='', release_id=acme_id)
raises(releases.QFReleaseError, releases.diff_release, SLUG, acme_id,
       tenant='beta')
raises(releases.QFReleaseError, releases.promote_release, SLUG,
       environment='staging', tenant='beta', source=f'prod/{acme_id}')
raises(releases.QFReleaseError, releases.promote_release, SLUG,
       environment='staging', tenant='beta', source='prod/acme')
raises(releases.QFReleaseError, releases.promote_release, SLUG,
       environment='staging', tenant='', source=f'prod/{acme_id}')
assert releases.active_release(SLUG, 'prod', 'beta') is None
assert releases.active_release(SLUG, 'staging', 'beta') is None
# Same-tenant promotion succeeds and preserves ownership.
promoted = releases.promote_release(
    SLUG, environment='staging', tenant='acme',
    source=f'prod/{acme_id}', notes='acme to staging', actor='promoter')
assert promoted['tenant'] == 'acme'
assert promoted['environment'] == 'staging'
assert promoted['content_hash'] == acme['content_hash']
assert promoted['source_release'] == acme_id
assert releases.active_release(SLUG, 'staging', 'acme')['id'] == promoted['id']
# Beta gets its own independent release, not acme's metadata.
beta = releases.publish(SLUG, 'prod', 'beta', approve_migrations=True,
                        notes='beta prod')
assert beta['id'] != acme_id and beta['tenant'] == 'beta'
assert releases.active_release(SLUG, 'prod', 'beta')['id'] == beta['id']
assert releases.active_release(SLUG, 'prod', 'acme')['id'] == acme_id
print('OK per-tenant publish, listing, history, rollback/diff/promotion isolation')

# Runtime resolves a tenant override and never leaks acme into beta.
assert releases.runtime_layout(PROJECT, 'prod', 'acme')['release_id'] == acme_id
assert releases.runtime_layout(PROJECT, 'prod', 'beta')['release_id'] == beta['id']
# Global prod release applies to a tenant without an override only as fallback.
fallback = releases.runtime_layout(PROJECT, 'prod', 'unknown-tenant')
assert fallback['release_id'] == prod_global['id']
assert fallback['release_id'] != acme_id
# Non-dev environment with no project context fails closed.
clean_env = {key: value for key, value in os.environ.items()
             if not key.startswith('QF_')}
clean_env.update({
    'PYTHONPATH': str(ROOT), 'QF_ENVIRONMENT': 'prod',
    'QF_AUTO_MIGRATE': '0', 'DATABASE_URL': 'sqlite:///:memory:',
})
failed = subprocess.run(
    [sys.executable, '-c', 'import app; print("STARTED")'],
    cwd=ROOT, env=clean_env, capture_output=True, text=True, timeout=60)
assert failed.returncode != 0, (failed.stdout, failed.stderr)
assert 'QF_PROJECT_DIR' in failed.stderr or 'QFReleaseError' in failed.stderr
print('OK runtime layout resolves tenant-specific snapshots and fails closed')

# ---------------------------------------------------------------------------
# Builder UI: release history/diff/rollback, tenant targeting, approval UX
# ---------------------------------------------------------------------------
builder = create_builder_app()
builder.config['WTF_CSRF_ENABLED'] = False
client = builder.test_client()
login = client.post('/builder/auth/login',
                    data={'username': 'admin', 'password': 'admin123'},
                    follow_redirects=False)
assert login.status_code == 302
response = client.get(f'/builder/{SLUG}/releases?environment=prod&tenant=acme')
assert response.status_code == 200
acme_html = response.get_data(as_text=True)
assert acme_id in acme_html
assert 'Publish draft to prod' in acme_html
assert 'Rollback' in acme_html and 'Promote a release' in acme_html
# Global / beta views must not expose acme's release.
for query in ('?environment=prod&tenant=', '?environment=prod&tenant=beta'):
    html = client.get(f'/builder/{SLUG}/releases{query}').get_data(as_text=True)
    assert acme_id not in html, query
# Detail page enforces tenant ownership.
assert client.get(f'/builder/{SLUG}/releases/{acme_id}?tenant=acme'
                  ).status_code == 200
assert client.get(f'/builder/{SLUG}/releases/{acme_id}?tenant=beta'
                  ).status_code == 404
assert client.get(f'/builder/{SLUG}/releases/{acme_id}?tenant='
                  ).status_code == 404
# Cross-tenant rollback POST does not switch pointers.
response = client.post(f'/builder/{SLUG}/releases/{acme_id}/rollback',
                       data={'environment': 'prod', 'tenant': 'beta'},
                       follow_redirects=False)
assert response.status_code == 302
assert releases.active_release(SLUG, 'prod', 'beta')['id'] == beta['id']
assert releases.active_release(SLUG, 'prod', 'acme')['id'] == acme_id
# Pending migration text is approval-gated and must not disable the button.
qf_builder.save_table(SLUG, 'app', 'later', {
    'columns': {
        'id': {'type': 'integer', 'primary_key': True, 'autoincrement': True},
    },
    'indexes': [], 'foreign_keys': [], 'unique_constraints': [],
})
qf_builder.generate_permissions(SLUG)
qf_builder.save_migration(SLUG, '0003-later.yaml', {
    'id': '0003-later', 'description': 'Later table',
    'operations': [{'type': 'create_table', 'table': 'later'}],
})
html = client.get(f'/builder/{SLUG}/releases?environment=staging&tenant='
                  ).get_data(as_text=True)
assert 'Pending migrations require explicit approval before publish' in html
publish_button = next(part for part in html.split('<button')
                      if 'id="publish-release"' in part)
publish_button = publish_button.split('>', 1)[0]
assert 'disabled' not in publish_button, publish_button
assert 'name="approve_migrations"' in html
# UI publish with approval works and records the release.
client.post(f'/builder/{SLUG}/releases/publish',
            data={'environment': 'staging', 'tenant': 'ui-tenants',
                  'release_notes': 'ui publish', 'approve_migrations': '1'},
            follow_redirects=False)
ui_release = releases.active_release(SLUG, 'staging', 'ui-tenants')
assert ui_release and ui_release['notes'] == 'ui publish'
# Environment policy form is wired to backend.
client.post(f'/builder/{SLUG}/releases/environments',
            data={'name': 'qa', 'label': 'QA',
                  'requires_migration_approval': '1'},
            follow_redirects=False)
assert releases.get_environment(SLUG, 'qa')['requires_migration_approval']
# Clean up the pending migration/table so later checks stay unblocked.
qf_builder.delete_migration(SLUG, '0003-later.yaml')
qf_builder.delete_table(SLUG, 'app', 'later')
qf_builder.generate_permissions(SLUG)
assert qf_builder.validate_project(SLUG)['ok']
print('OK builder releases UI: history, diff, rollback, tenant targeting, approval')

# ---------------------------------------------------------------------------
# Concurrent publish lock
# ---------------------------------------------------------------------------
errors = []
results = []


def publish_worker(index: int):
    try:
        results.append(releases.publish(
            SLUG, 'staging', 'concurrency',
            notes=f'concurrent-{index}', actor=f'worker-{index}'))
    except Exception as exc:  # pragma: no cover - assertion below reports
        errors.append(exc)


threads = [threading.Thread(target=publish_worker, args=(index,))
           for index in range(6)]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join(timeout=120)
assert not errors, errors
assert len(results) == 6, results
concurrent_ids = {record['id'] for record in results}
assert len(concurrent_ids) == 6
listing = releases.list_releases(SLUG, 'staging', 'concurrency')
assert len(listing) == 6
assert {record['id'] for record in listing} == concurrent_ids
for record in listing:
    verification = releases.verify_release(SLUG, record['id'],
                                           tenant='concurrency')
    assert verification['ok'], verification
active = releases.active_release(SLUG, 'staging', 'concurrency')
assert active is not None and active['id'] in concurrent_ids
events = releases.release_history(SLUG, 'staging', 'concurrency')
assert len([event for event in events
            if event.get('action') == 'publish']) == 6
print('OK concurrent publish lock serializes snapshot/pointer writes')

# ---------------------------------------------------------------------------
# CLI commands
# ---------------------------------------------------------------------------
def cli(*args):
    env = {**os.environ, 'DATABASE_URL': os.environ.get(
        'DATABASE_URL', f'sqlite:///{ROOT / "instance" / "test-suite.db"}')}
    return subprocess.run(
        [sys.executable, str(ROOT / 'manage.py'), *args],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=90)


result = cli('release-list', '--project', SLUG, '--projects-dir', str(PROJECTS),
             '--environment', 'staging', '--tenant', 'concurrency', '--json')
assert result.returncode == 0, result.stderr
payload = json.loads(result.stdout)
assert len(payload) == 6 and {item['id'] for item in payload} == concurrent_ids
result = cli('release-environments', '--project', SLUG,
             '--projects-dir', str(PROJECTS), '--json')
assert result.returncode == 0, result.stderr
env_names = {item['name'] for item in json.loads(result.stdout)}
assert {'dev', 'staging', 'prod', 'qa'} <= env_names
result = cli('release-plan', '--project', SLUG,
             '--projects-dir', str(PROJECTS), '--environment', 'staging',
             '--tenant', 'cli-tenant', '--json')
assert result.returncode == 0, result.stderr
assert json.loads(result.stdout)['ok']
result = cli('release-publish', '--project', SLUG,
             '--projects-dir', str(PROJECTS), '--environment', 'staging',
             '--tenant', 'cli-tenant', '--notes', 'from cli', '--json')
assert result.returncode == 0, result.stderr
cli_record = json.loads(result.stdout)
assert cli_record['tenant'] == 'cli-tenant' and cli_record['notes'] == 'from cli'
result = cli('release-history', '--project', SLUG,
             '--projects-dir', str(PROJECTS), '--tenant', 'cli-tenant',
             '--json')
assert result.returncode == 0, result.stderr
assert any(event.get('release_id') == cli_record['id']
           for event in json.loads(result.stdout))
result = cli('release-rollback', '--project', SLUG,
             '--projects-dir', str(PROJECTS), '--environment', 'staging',
             '--tenant', 'cli-tenant', '--release', cli_record['id'],
             '--json')
assert result.returncode == 0, result.stderr
assert releases.active_release(SLUG, 'staging', 'cli-tenant')['id'] == cli_record['id']
print('OK CLI list/environments/plan/publish/history/rollback')

# ---------------------------------------------------------------------------
# Existing project export/import remains unaffected
# ---------------------------------------------------------------------------
exported = qf_builder.export_project(SLUG)
assert exported[:2] == b'PK'
imported = qf_builder.import_project(exported, name='Release Imported')
assert imported['slug'] == 'release-imported'
assert qf_builder.validate_project('release-imported')['ok']
assert not (PROJECTS / 'release-imported' / 'releases').exists()
qf_builder.delete_project('release-imported')
print('OK builder export/import unaffected')
print('QF RELEASES TEST PASSED')
