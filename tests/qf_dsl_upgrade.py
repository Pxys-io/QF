"""DSL versioning, deprecation diagnostics and upgrade codemods (QF #54)."""
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# Load the pure DSL module directly to avoid importing hms.__init__ (Flask app).
import importlib.util, pathlib
_mod_path = pathlib.Path(ROOT) / 'hms' / 'services' / 'qf_dsl_upgrade.py'
_spec = importlib.util.spec_from_file_location('qf_dsl_upgrade', _mod_path)
_mod = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _mod
assert _spec.loader is not None
_spec.loader.exec_module(_mod)

CODEMODS = _mod.CODEMODS
CURRENT_SPEC_VERSION = _mod.CURRENT_SPEC_VERSION
DEPRECATIONS = _mod.DEPRECATIONS
KNOWN_SPEC_VERSIONS = _mod.KNOWN_SPEC_VERSIONS
SPEC_VERSION_POLICY = _mod.SPEC_VERSION_POLICY
SUPPORTED_SPEC_VERSIONS = _mod.SUPPORTED_SPEC_VERSIONS
format_validation_report = _mod.format_validation_report
has_errors = _mod.has_errors
upgrade_document = _mod.upgrade_document
upgrade_file = _mod.upgrade_file
upgrade_tree = _mod.upgrade_tree
validate_dsl = _mod.validate_dsl
validate_tree = _mod.validate_tree


def _page(version=None, **extra):
    doc = {
        'key': 'demo.page',
        'version': 1,
        'name': 'Demo',
        'page': {'title': 'Demo', 'tabs': [{'key': 'main', 'label': 'Main', 'view': 'main'}]},
        'views': {'main': {'type': 'list', 'query': 'demo.rows'}},
        'queries': {'demo.rows': {'model': 'Patient', 'rows': {'id': 'id'}}},
    }
    if version is not None:
        doc['spec_version'] = version
    doc.update(extra)
    return doc


# --- policy / registry ------------------------------------------------------
assert CURRENT_SPEC_VERSION == '1.1'
assert '1.1' in SUPPORTED_SPEC_VERSIONS
assert '1.0' in SUPPORTED_SPEC_VERSIONS
assert SPEC_VERSION_POLICY['current'] == CURRENT_SPEC_VERSION
assert SPEC_VERSION_POLICY['compatibility'].startswith('N/N-1')
assert isinstance(DEPRECATIONS, tuple)
assert len(CODEMODS) >= 2
# registry entries carry the required metadata
for dep in DEPRECATIONS:
    assert dep.code and dep.message and dep.replacement and dep.issue and dep.removal
print('OK DSL policy/registry')


# --- diagnostics: missing spec_version -------------------------------------
missing = _page(version=None)
diags = validate_dsl(missing, source='demo.yaml', strict=False)
assert len(diags) == 1
d = diags[0]
assert d.code == 'DSL100'
assert d.severity == 'warning'
assert d.location == 'spec_version'
assert d.replacement and 'spec_version' in d.replacement
assert d.issue == 'QF-DSL-100'
assert d.path == 'demo.yaml'
print('OK missing spec_version warning with location/replacement/issue')

# strict escalation
strict_diags = validate_dsl(missing, source='demo.yaml', strict=True)
assert strict_diags and all(item.severity == 'error' for item in strict_diags)
assert has_errors(strict_diags)
print('OK strict mode escalates warnings to errors')

# current version is clean
clean = validate_dsl(_page(version='1.1'), source='ok.yaml', strict=True)
assert clean == []
print('OK current spec_version validates cleanly')


# --- deprecated key diagnostics ---------------------------------------------
legacy = _page(version=None)
legacy.pop('spec_version', None)
legacy['spec'] = '1.0'  # deprecated alias
legacy_diags = validate_dsl(legacy, source='legacy.yaml', strict=False)
codes = {item.code for item in legacy_diags}
assert 'DSL001' in codes
legacy_strict = validate_dsl(legacy, source='legacy.yaml', strict=True)
assert has_errors(legacy_strict)
dep = [item for item in legacy_diags if item.code == 'DSL001'][0]
assert dep.location == 'spec'
assert dep.replacement and 'spec_version' in dep.replacement
assert dep.issue and dep.removal == '2.0'
print('OK deprecated key diagnostics carry replacement/issue/removal')


# --- unknown / unsupported version diagnostics ------------------------------
unknown = validate_dsl(_page(version='9.9'), source='future.yaml', strict=False)
assert any(item.code == 'DSL102' and item.severity == 'error' for item in unknown)
old = validate_dsl(_page(version='0.9'), source='old.yaml', strict=False)
assert any(item.code in ('DSL102', 'DSL103') for item in old)
old_strict = validate_dsl(_page(version='0.9'), source='old.yaml', strict=True)
assert has_errors(old_strict)
print('OK unknown/unsupported versions reported')


# --- deterministic/idempotent upgrade ---------------------------------------
upgraded, changes = upgrade_document(_page(version=None), source='demo.yaml')
assert upgraded['spec_version'] == CURRENT_SPEC_VERSION
assert changes
# idempotent
upgraded2, changes2 = upgrade_document(upgraded, source='demo.yaml')
assert upgraded2 == upgraded
assert changes2 == []
# legacy alias renamed
legacy_doc = _page(version=None)
legacy_doc.pop('spec_version', None)
legacy_doc['dsl_version'] = '1.0'
up3, ch3 = upgrade_document(legacy_doc, source='legacy.yaml')
assert up3['spec_version'] == CURRENT_SPEC_VERSION
assert 'dsl_version' not in up3
up4, ch4 = upgrade_document(up3, source='legacy.yaml')
assert up4 == up3 and ch4 == []
print('OK upgrade is deterministic and idempotent')


# --- diagnostics include 1-based line numbers ------------------------------
with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, 'legacy.yaml')
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write('key: demo.page\nversion: 1\nspec: "1.0"\nname: Demo\n'
                 'page:\n  title: Demo\n  tabs:\n'
                 '    - {key: main, label: Main, view: main}\n'
                 'views:\n  main:\n    type: list\n    query: demo.rows\n')
    report = validate_tree([path], strict=False)
    dep = [item for item in report['diagnostics'] if item['code'] == 'DSL001'][0]
    assert dep['path'] == path
    assert dep['location'] == 'spec'
    assert dep['line'] == 3, dep
    # Missing keys still identify the document root line.
    missing_path = os.path.join(tmp, 'missing.yaml')
    with open(missing_path, 'w', encoding='utf-8') as fh:
        fh.write('key: demo.page\nversion: 1\nname: Demo\n'
                 'page:\n  title: Demo\n  tabs: []\nviews:\n  main:\n'
                 '    type: list\n    query: demo.rows\n')
    missing_diag = validate_tree([missing_path])['diagnostics'][0]
    assert missing_diag['code'] == 'DSL100'
    assert missing_diag['line'] == 1, missing_diag
    # Malformed YAML is reported as DSL900 with the parser line, and upgrade
    # reports it instead of crashing the tree walk.
    bad_path = os.path.join(tmp, 'bad.yaml')
    with open(bad_path, 'w', encoding='utf-8') as fh:
        fh.write('key: broken\nversion: 1\npage:\n  title: Broken\nbad: [\n')
    bad_report = validate_tree([bad_path])
    bad_diag = bad_report['diagnostics'][0]
    assert bad_diag['code'] == 'DSL900' and bad_diag['severity'] == 'error'
    assert bad_diag['line'] and bad_diag['line'] >= 4, bad_diag
    bad_upgrade = upgrade_file(bad_path, dry_run=True)
    assert bad_upgrade['changed'] is False
    assert bad_upgrade['diagnostics'][0]['code'] == 'DSL900'
print('OK diagnostics carry source file line numbers and parse errors')


# --- file upgrade: dry-run diff, atomic backup ------------------------------
with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, 'page.yaml')
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write('key: demo.page\nversion: 1\nname: Demo\npage:\n  title: Demo\n  tabs:\n    - key: main\n      label: Main\n      view: main\nviews:\n  main:\n    type: list\n    query: demo.rows\nqueries:\n  demo.rows:\n    model: Patient\n    rows:\n      id: id\n')
    before = open(path).read()
    # dry run
    report = upgrade_file(path, dry_run=True, backup=True)
    assert report['changed'] is True
    assert report['dry_run'] is True
    assert report['diff']
    assert 'spec_version' in report['diff']
    assert open(path).read() == before  # no write
    assert not os.path.exists(path + '.bak')
    # real run
    report2 = upgrade_file(path, dry_run=False, backup=True)
    assert report2['changed'] is True
    assert os.path.exists(path + '.bak')
    assert open(path + '.bak').read() == before
    after = open(path).read()
    assert "spec_version: '1.1'" in after or 'spec_version: "1.1"' in after
    # idempotent
    report3 = upgrade_file(path, dry_run=False, backup=True)
    assert report3['changed'] is False
    assert open(path).read() == after
    # atomic: no temp file left behind
    assert not os.path.exists(path + '.tmp')

    # A file already at current version but with custom formatting (double
    # quotes, flow mappings) must be a no-op: no rewrite, diff, or backup.
    current_path = os.path.join(tmp, 'current.yaml')
    current_text = (
        'key: demo.current\nversion: 1\nspec_version: "1.1"\nname: Demo\n'
        'page:\n  title: Demo\n  tabs:\n'
        '    - {key: main, label: Main, view: main}\n'
        'views:\n  main: {type: list, query: demo.rows}\n'
        'queries:\n  demo.rows:\n    model: Patient\n'
    )
    with open(current_path, 'w', encoding='utf-8') as fh:
        fh.write(current_text)
    noop = upgrade_file(current_path, dry_run=False, backup=True)
    assert noop['changed'] is False
    assert noop['diff'] == ''
    assert noop['changes'] == []
    assert open(current_path).read() == current_text
    assert not os.path.exists(current_path + '.bak')
print('OK dry-run diff, atomic write, backup, idempotent file upgrade')


# --- in-repo app pages are already upgraded (dry-run is a no-op) -----------
repo_dirs = [path for path in (
    os.path.join(ROOT, 'hms', 'pages', 'definitions'),
    os.path.join(ROOT, 'examples', 'warehouse_erp', 'pages'),
    os.path.join(ROOT, 'projects', 'oncoengine', 'pages'),
) if os.path.isdir(path)]
if repo_dirs:
    dry = upgrade_tree(repo_dirs, dry_run=True)
    assert dry['changed'] == [], dry['changed']
print('OK in-repo app page definitions are already at current spec_version')


# --- tree upgrade + validate ------------------------------------------------
with tempfile.TemporaryDirectory() as tmp:
    app_dir = os.path.join(tmp, 'pages')
    os.makedirs(app_dir)
    p1 = os.path.join(app_dir, 'a.yaml')
    p2 = os.path.join(app_dir, 'b.yaml')
    for p in (p1, p2):
        with open(p, 'w', encoding='utf-8') as fh:
            fh.write('key: x\nversion: 1\nname: X\npage:\n  title: X\n  tabs:\n    - {key: main, label: Main, view: main}\nviews:\n  main:\n    type: list\n    query: q\nqueries:\n  q:\n    model: Patient\n')
    tree = upgrade_tree([app_dir], dry_run=False, backup=False)
    assert len(tree['changed']) == 2
    # validate clean
    v = validate_tree([app_dir], strict=True)
    assert v['ok'] is True
    assert v['errors'] == []
    # second run no changes
    tree2 = upgrade_tree([app_dir], dry_run=False, backup=False)
    assert tree2['changed'] == []
print('OK tree upgrade/validate and idempotence')


# --- CLI smoke --------------------------------------------------------------
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with tempfile.TemporaryDirectory() as tmp:
    p = os.path.join(tmp, 'p.yaml')
    with open(p, 'w', encoding='utf-8') as fh:
        fh.write('key: demo.page\nversion: 1\nname: Demo\npage:\n  title: Demo\n  tabs:\n    - {key: main, label: Main, view: main}\nviews:\n  main:\n    type: list\n    query: q\nqueries:\n  q:\n    model: Patient\n')
    env = os.environ.copy()
    env['PYTHONPATH'] = root + os.pathsep + env.get('PYTHONPATH', '')
    # validate (non-strict) warns but exits 0? missing spec_version is warning in non-strict => ok
    proc = subprocess.run([sys.executable, 'manage.py', 'qf-validate', '--path', tmp],
                          cwd=root, env=env, capture_output=True, text=True)
    out = proc.stdout + proc.stderr
    assert 'DSL100' in out
    assert proc.returncode == 0, out
    # strict flag fails
    proc2 = subprocess.run([sys.executable, 'manage.py', 'qf-validate', '--strict', '--path', tmp],
                           cwd=root, env=env, capture_output=True, text=True)
    out2 = proc2.stdout + proc2.stderr
    assert proc2.returncode != 0
    assert 'error' in out2.lower()
    # QF_DSL_STRICT=1 is equivalent to --strict
    strict_env = env.copy()
    strict_env['QF_DSL_STRICT'] = '1'
    proc_env = subprocess.run([sys.executable, 'manage.py', 'qf-validate', '--path', tmp],
                              cwd=root, env=strict_env, capture_output=True, text=True)
    out_env = proc_env.stdout + proc_env.stderr
    assert proc_env.returncode != 0, out_env
    assert 'error' in out_env.lower()
    # upgrade dry-run
    proc3 = subprocess.run([sys.executable, 'manage.py', 'qf-upgrade', '--dry-run', '--no-backup', '--path', tmp],
                           cwd=root, env=env, capture_output=True, text=True)
    out3 = proc3.stdout + proc3.stderr
    assert proc3.returncode == 0, out3
    assert 'spec_version' not in open(p).read()
    # real upgrade
    proc4 = subprocess.run([sys.executable, 'manage.py', 'qf-upgrade', '--no-backup', '--path', tmp],
                           cwd=root, env=env, capture_output=True, text=True)
    out4 = proc4.stdout + proc4.stderr
    assert proc4.returncode == 0, out4
    assert "spec_version" in open(p).read()
    # strict now passes
    proc5 = subprocess.run([sys.executable, 'manage.py', 'qf-validate', '--strict', '--path', tmp],
                           cwd=root, env=env, capture_output=True, text=True)
    out5 = proc5.stdout + proc5.stderr
    assert proc5.returncode == 0, out5
print('OK CLI smoke (validate/strict/upgrade dry-run/apply)')

# --- builder surfaces DSL diagnostics --------------------------------------
with tempfile.TemporaryDirectory() as tmp:
    os.environ['QF_PROJECTS_DIR'] = tmp
    os.environ['DATABASE_URL'] = 'sqlite:///' + os.path.join(tmp, 'builder.db')
    os.environ['QF_AUTO_MIGRATE'] = '0'
    os.environ.pop('QF_DSL_STRICT', None)
    from hms.services import qf_builder
    qf_builder.create_project('DSL Check', 'dsl-check')
    project_dir = pathlib.Path(tmp) / 'dsl-check'
    home_text = (project_dir / 'pages' / 'home_dashboard.yaml').read_text()
    assert 'spec_version' in home_text, home_text
    clean = qf_builder.validate_project('dsl-check')
    assert clean['ok'], clean
    assert clean['warnings'] == [], clean['warnings']
    (project_dir / 'pages' / 'legacy.yaml').write_text(
        'key: legacy.page\nversion: 1\nspec: "1.0"\nname: Legacy\n'
        'page:\n  title: Legacy\n  tabs:\n'
        '    - {key: main, label: Main, view: main}\n'
        'views:\n  main:\n    type: list\n    query: app.summary\n',
        encoding='utf-8')
    (project_dir / 'pages' / 'missing.yaml').write_text(
        'key: missing.page\nversion: 1\nname: Missing\n'
        'page:\n  title: Missing\n  tabs:\n'
        '    - {key: main, label: Main, view: main}\n'
        'views:\n  main:\n    type: list\n    query: app.summary\n',
        encoding='utf-8')
    page_check = qf_builder.validate_page_definition('dsl-check', 'legacy.yaml')
    assert page_check['ok'] is True, page_check
    assert any('DSL001' in warning for warning in page_check['warnings'])
    assert any(item['code'] == 'DSL001' and item['replacement']
               and item['line'] == 3
               for item in page_check['diagnostics'])
    project_check = qf_builder.validate_project('dsl-check')
    assert project_check['ok'] is True, project_check
    assert any('DSL001' in warning for warning in project_check['warnings'])
    assert any('DSL100' in warning for warning in project_check['warnings'])
    os.environ['QF_DSL_STRICT'] = '1'
    try:
        strict_page = qf_builder.validate_page_definition('dsl-check', 'legacy.yaml')
        assert strict_page['ok'] is False, strict_page
        assert any('DSL001' in error for error in strict_page['errors'])
        strict_project = qf_builder.validate_project('dsl-check')
        assert strict_project['ok'] is False, strict_project
        assert any('DSL100' in error for error in strict_project['errors'])
    finally:
        os.environ.pop('QF_DSL_STRICT', None)
    # Builder writes normalize legacy keys to the current spec version.
    saved = qf_builder.save_page(
        'dsl-check', 'legacy.yaml',
        qf_builder.load_page('dsl-check', 'legacy.yaml'), validate=True)
    assert saved['page']['spec_version'] == CURRENT_SPEC_VERSION, saved
    assert 'spec' not in saved['page'], saved
    saved_text = (project_dir / 'pages' / 'legacy.yaml').read_text()
    assert '\nspec:' not in saved_text, saved_text
    repaired = qf_builder.validate_page_definition('dsl-check', 'legacy.yaml')
    assert repaired['ok'] is True, repaired
    assert not any('DSL001' in item for item in repaired['warnings']), repaired
print('OK builder surfaces deprecation/upgrade diagnostics and strict mode')

print('qf_dsl_upgrade: all assertions passed')
