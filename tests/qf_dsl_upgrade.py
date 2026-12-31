"""DSL versioning, deprecation diagnostics and upgrade codemods (issue #54)."""
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hms.services.qf_dsl_upgrade import (
    CURRENT_SPEC_VERSION,
    SUPPORTED_SPEC_VERSIONS,
    collect_diagnostics,
    format_upgrade_report,
    format_validation_report,
    has_errors,
    migration_registry,
    plan_file_upgrade,
    upgrade_document,
    upgrade_file,
    upgrade_path,
    validate_path,
    validate_spec,
)
from hms.services.pages import PageError, validate_page


FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'qf_dsl'


def read(name):
    return (FIXTURES / name).read_text(encoding='utf-8')


# --- policy / registry ------------------------------------------------------
assert CURRENT_SPEC_VERSION == '1.1'
assert '1.0' in SUPPORTED_SPEC_VERSIONS
assert '1.1' in SUPPORTED_SPEC_VERSIONS
registry = migration_registry()
assert any(r['spec_kind'] == 'page' and r['from'] == '1.0' and r['to'] == '1.1'
           for r in registry), registry
print('OK DSL version policy and migration registry')


# --- diagnostics: missing spec_version (legacy 1.0) -------------------------
import yaml
legacy = yaml.safe_load(read('page_v1_0_legacy.yaml'))
diags = collect_diagnostics(legacy, source='page_v1_0_legacy.yaml', source_text=read('page_v1_0_legacy.yaml'))
codes = [d.code for d in diags]
assert 'QF-DSL-001' in codes, codes
missing = next(d for d in diags if d.code == 'QF-DSL-001')
assert missing.level == 'warning'
assert missing.replacement
assert missing.issue == 'https://github.com/Pxys-io/QF/issues/54'
assert missing.removal == '2.0'
assert missing.path == 'spec_version'
print('OK missing spec_version reports deprecation with location and replacement')


# --- strict mode turns deprecations into errors -----------------------------
strict = collect_diagnostics(legacy, source='page_v1_0_legacy.yaml',
                             source_text=read('page_v1_0_legacy.yaml'), strict=True)
assert all(d.level == 'error' for d in strict), [d.to_dict() for d in strict]
assert has_errors(strict)
print('OK strict mode controls errors')


# --- deprecated alias is reported ------------------------------------------
alias = yaml.safe_load(read('page_v1_0_aliases.yaml'))
alias_diags = collect_diagnostics(alias, source='page_v1_0_aliases.yaml',
                                  source_text=read('page_v1_0_aliases.yaml'))
alias_codes = [d.code for d in alias_diags]
assert 'QF-DSL-010' in alias_codes, alias_codes  # table -> list
assert 'QF-DSL-011' in alias_codes, alias_codes  # query_name -> query
assert 'QF-DSL-012' in alias_codes, alias_codes  # command_name -> command
for d in alias_diags:
    if d.code.startswith('QF-DSL-01'):
        assert d.replacement
        assert d.issue
        assert d.path
print('OK deprecated aliases report precise location and replacement guidance')


# --- upgrade document is deterministic and idempotent -----------------------
upgraded, changes = upgrade_document(yaml.safe_load(read('page_v1_0_legacy.yaml')), spec_kind='page')
assert upgraded['spec_version'] == '1.1'
assert changes
upgraded2, changes2 = upgrade_document(upgraded, spec_kind='page')
assert upgraded2 == upgraded
assert changes2 == []
print('OK upgrade document is deterministic and idempotent')

upgraded_alias, changes_alias = upgrade_document(yaml.safe_load(read('page_v1_0_aliases.yaml')), spec_kind='page')
assert upgraded_alias['spec_version'] == '1.1'
# table -> list
view = upgraded_alias['views']['items.list']
assert view['type'] == 'list'
assert 'query_name' not in view
assert view['query'] == 'items.list'
# command_name -> command
action = upgraded_alias['actions']['items.save']
assert 'command_name' not in action
assert action['command'] == 'items.save'
# unknown keys preserved
assert upgraded_alias.get('x_custom_meta') == {'owner': 'ops'}
assert upgraded_alias['views']['items.list'].get('x_widget_hint') == 'keep-me'
upgraded_alias2, changes_alias2 = upgrade_document(upgraded_alias, spec_kind='page')
assert upgraded_alias2 == upgraded_alias
assert changes_alias2 == []
print('OK upgrade transforms rename deprecated keys and preserve unknown keys')


# --- file upgrade: dry-run, backup, atomic, idempotent ----------------------
tmp = Path(os.environ.get('TMPDIR', '/tmp')) / 'qf_dsl_upgrade_test'
if tmp.exists():
    shutil.rmtree(tmp)
tmp.mkdir(parents=True)
src = tmp / 'legacy.yaml'
shutil.copy(FIXTURES / 'page_v1_0_legacy.yaml', src)

dry = upgrade_file(src, dry_run=True)
assert dry['changed'] is True
assert dry['dry_run'] is True
assert dry['written'] is False
assert 'spec_version' in dry['diff']
# file unchanged
assert src.read_text() == (FIXTURES / 'page_v1_0_legacy.yaml').read_text()
print('OK dry-run reports diff without writing')

applied = upgrade_file(src, dry_run=False, backup=True)
assert applied['changed'] is True
assert applied['written'] is True
assert applied['backup'] and Path(applied['backup']).exists()
after = yaml.safe_load(src.read_text())
assert after['spec_version'] == '1.1'
print('OK upgrade writes atomically with backup')

applied2 = upgrade_file(src, dry_run=False, backup=True)
assert applied2['changed'] is False
assert applied2['written'] is False
# no second backup
assert not src.with_suffix('.yaml.bak.bak').exists()
print('OK file upgrade is idempotent')


# --- directory upgrade report ----------------------------------------------
batch = tmp / 'batch'
batch.mkdir()
for name in ('page_v1_0_legacy.yaml', 'page_v1_0_aliases.yaml', 'page_v1_1_current.yaml'):
    shutil.copy(FIXTURES / name, batch / name)
report = upgrade_path(batch, dry_run=True)
assert report['files'] == 3
assert report['changed'] == 2
assert not report['errors']
text = format_upgrade_report(report)
assert 'UPGRADE' in text
print('OK directory upgrade produces report')


# --- validation report / strict --------------------------------------------
v_default = validate_path(batch, strict=False)
assert v_default['ok'] is True  # warnings only
assert v_default['warnings'] >= 1
v_strict = validate_path(batch, strict=True)
assert v_strict['ok'] is False
assert v_strict['errors'] >= 1
out = format_validation_report(v_strict)
assert 'QF-DSL-' in out
assert 'Replacement:' in out
print('OK validation report includes code/location/replacement and strict fails')


# --- runtime validation surfaces diagnostics -------------------------------
# current spec should be accepted
current = yaml.safe_load(read('page_v1_1_current.yaml'))
diags_current = validate_page(current, source='page_v1_1_current.yaml',
                              extra_queries={'items.list'}, extra_commands={'items.save'})
assert isinstance(diags_current, list)
assert not has_errors(diags_current)
# legacy alias should fail in strict mode through validate_page
try:
    validate_page(yaml.safe_load(read('page_v1_0_aliases.yaml')),
                  source='page_v1_0_aliases.yaml', strict=True,
                  extra_queries={'items.list'}, extra_commands={'items.save'})
    raise AssertionError('strict mode should reject deprecated syntax')
except PageError as exc:
    msg = str(exc)
    assert 'QF-DSL-' in msg
    assert 'Replacement' in msg
print('OK validate_page surfaces deprecation diagnostics and strict mode rejects')


# --- upgraded historical fixtures validate cleanly -------------------------
for name in ('page_v1_0_legacy.yaml', 'page_v1_0_aliases.yaml'):
    data = yaml.safe_load(read(name))
    upgraded, _ = upgrade_document(data, spec_kind='page')
    # Should validate with no deprecation diagnostics
    diags = collect_diagnostics(upgraded, source=name, strict=True)
    assert not has_errors(diags), [d.to_dict() for d in diags]
    # And the page structure validates
    # provide a dummy query/command name referenced? our fixtures use real-ish names
    # but validate_page checks references; fixtures reference items.list/items.save
    # so we pass extra_queries/commands
    validate_page(upgraded, source=name, strict=True,
                  extra_queries={'items.list'}, extra_commands={'items.save'})
print('OK upgraded historical fixture specs validate cleanly')


# --- existing repo page definitions validate without warnings ---------------
repo_defs = Path(__file__).resolve().parents[1] / 'hms' / 'pages' / 'definitions'
repo_report = validate_path(repo_defs, strict=False)
bad = [r for r in repo_report['results'] if r['diagnostics']]
# print diagnostics if any for debugging
for r in bad:
    for d in r['diagnostics']:
        print('DIAG', d)
assert repo_report['warnings'] == 0, f"existing apps have warnings: {bad[:2]}"
assert repo_report['ok'] is True
print('OK existing repo page definitions validate without warnings')


# --- manage.py commands smoke -----------------------------------------------
import subprocess
root = Path(__file__).resolve().parents[1]
py = sys.executable
# qf-validate default (repo defs) should pass
res = subprocess.run([py, 'manage.py', 'qf-validate', '--path', 'hms/pages/definitions'],
                     cwd=root, capture_output=True, text=True)
print(res.stdout)
print(res.stderr)
assert res.returncode == 0, res.returncode
assert 'OK' in res.stdout
# qf-upgrade dry-run on a temp legacy fixture
tmp2 = tmp / 'cli.yaml'
shutil.copy(FIXTURES / 'page_v1_0_legacy.yaml', tmp2)
res = subprocess.run([py, 'manage.py', 'qf-upgrade', '--path', str(tmp2), '--dry-run'],
                     cwd=root, capture_output=True, text=True)
print(res.stdout)
assert res.returncode == 0
assert 'changed: 1' in res.stdout.lower() or 'UPGRADE' in res.stdout
# actual upgrade
res = subprocess.run([py, 'manage.py', 'qf-upgrade', '--path', str(tmp2), '--no-backup'],
                     cwd=root, capture_output=True, text=True)
print(res.stdout)
assert res.returncode == 0
upgraded_text = tmp2.read_text()
assert 'spec_version: "1.1"' in upgraded_text or "spec_version: '1.1'" in upgraded_text
# idempotent
res = subprocess.run([py, 'manage.py', 'qf-upgrade', '--path', str(tmp2), '--no-backup'],
                     cwd=root, capture_output=True, text=True)
print(res.stdout)
assert res.returncode == 0
assert 'changed: 0' in res.stdout.lower()
print('OK manage.py qf-validate / qf-upgrade commands work')

print('qf_dsl_upgrade: all assertions passed')
