"""End-to-end regression tests for the standalone QF CLI.

Run with the project virtualenv::

    .venv/bin/python tests/qf_cli.py

Everything happens in isolated temporary directories under ``/tmp/opencode``;
the repository's live database and server are never touched.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
TMP_BASE = Path(os.environ.get('QF_CLI_TEST_TMP', '/tmp/opencode'))
SYSTEM_TMP = Path(tempfile.gettempdir()).resolve()
try:
    TMP_BASE.mkdir(parents=True, exist_ok=True)
except OSError:
    TMP_BASE = Path(tempfile.gettempdir())
PY = sys.executable


def clean_env() -> dict[str, str]:
    env = os.environ.copy()
    for key in list(env):
        if key == 'DATABASE_URL' or key.startswith('QF_') or key == 'FLASK_ENV':
            env.pop(key, None)
    existing = env.get('PYTHONPATH')
    env['PYTHONPATH'] = str(ROOT) + (
        os.pathsep + existing if existing else '')
    return env


def qf(args: list[str], cwd: Path, *, expect: int | None = 0,
       timeout: int = 180) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        [PY, '-m', 'hms.cli', *args],
        cwd=str(cwd), env=clean_env(), capture_output=True, text=True,
        timeout=timeout,
    )
    if expect is not None:
        assert proc.returncode == expect, (
            f"qf {' '.join(args)} exited {proc.returncode} (expected {expect})\n"
            f'stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}')
    return proc


def qf_json(args: list[str], cwd: Path, *, expect: int | None = 0,
            timeout: int = 180) -> tuple[dict, subprocess.CompletedProcess]:
    proc = qf(args, cwd, expect=expect, timeout=timeout)
    assert proc.stdout.strip(), (
        f"qf {' '.join(args)} produced no JSON output\n"
        f'stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}')
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(
            f"qf {' '.join(args)} did not emit valid JSON: {exc}\n"
            f'stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}') from exc
    assert isinstance(data, dict), f'expected JSON object, got {type(data)}'
    return data, proc


def load_yaml(path: Path):
    return yaml.safe_load(path.read_text(encoding='utf-8'))


def write_yaml(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(data, sort_keys=False, allow_unicode=True,
                       default_flow_style=False),
        encoding='utf-8')


def sqlite_path(url: str, project_root: Path) -> Path:
    assert isinstance(url, str) and url.startswith('sqlite:///'), url
    raw = url[len('sqlite:///'):]
    path = Path(raw)
    if not path.is_absolute():
        path = project_root / path
    return path.resolve()


def repoint_database(project: Path) -> None:
    config_path = project / 'qf.project.yaml'
    config = load_yaml(config_path)
    config['database_url'] = (
        f"sqlite:///{(project / 'instance' / 'app.db').resolve()}")
    write_yaml(config_path, config)


def copy_project(source: Path, destination: Path) -> Path:
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(source, destination)
    if (destination / 'qf.project.yaml').is_file():
        repoint_database(destination)
    return destination


with tempfile.TemporaryDirectory(prefix='qf-cli-', dir=str(TMP_BASE)) as tmp:
    WORK = Path(tmp).resolve()
    started = time.time()

    # ------------------------------------------------------------------
    # 1. Help, version, error handling and JSON failure contract
    # ------------------------------------------------------------------
    help_out = qf(['--help'], WORK).stdout
    assert 'new' in help_out and 'validate' in help_out
    assert 'deploy' in help_out and 'doctor' in help_out
    assert 'pack' in help_out and 'generate' in help_out
    print('OK qf --help lists the project commands')

    version_out = qf(['--version'], WORK).stdout.strip()
    assert 'qf' in version_out and '1.1.0' in version_out, version_out
    print('OK qf --version reports 1.1.0')

    unknown = qf(['definitely-not-a-command'], WORK, expect=None)
    assert unknown.returncode != 0, unknown.returncode
    assert (unknown.stderr or unknown.stdout).strip()
    print('OK unknown command exits non-zero')

    # Names such as "bad name!" are slugified to "bad-name" by design; use a
    # value that cannot produce a valid slug to cover the friendly error path.
    bad_name = qf(['new', '!!!'], WORK, expect=None)
    assert bad_name.returncode != 0, bad_name.returncode
    combined = (bad_name.stdout + bad_name.stderr).lower()
    assert 'invalid' in combined and 'name' in combined, combined
    assert 'traceback' not in combined, combined
    print('OK qf new rejects an invalid project name with a friendly error')

    bad_name_json = qf(['new', '!!!', '--json'], WORK, expect=None)
    assert bad_name_json.returncode != 0, bad_name_json.returncode
    error_payload = json.loads(bad_name_json.stdout)
    assert error_payload.get('ok') is False, error_payload
    assert isinstance(error_payload.get('error'), str) and error_payload['error']
    print('OK --json error output is valid JSON with ok=false')

    no_project = qf(['validate', '--json'], WORK, expect=None)
    assert no_project.returncode == 1, no_project.returncode
    no_project_payload = json.loads(no_project.stdout)
    assert no_project_payload.get('ok') is False, no_project_payload
    assert 'qf new' in str(no_project_payload.get('error', '')).lower()
    print('OK project commands fail cleanly without qf.project.yaml')

    # ------------------------------------------------------------------
    # 2. qf new starter scaffold, idempotence and --force
    # ------------------------------------------------------------------
    demo_data, _ = qf_json(['new', 'demo', '--json'], WORK)
    assert demo_data.get('ok') is True, demo_data
    assert demo_data.get('template') == 'starter', demo_data
    demo = Path(demo_data['path'])
    assert demo.is_dir() and (demo / 'qf.project.yaml').is_file()

    demo_config = load_yaml(demo / 'qf.project.yaml')
    raw_db_url = str(demo_config.get('database_url') or '')
    expected_demo_db = (demo / 'instance' / 'app.db').resolve()
    assert sqlite_path(raw_db_url, demo) == expected_demo_db, raw_db_url
    assert str(expected_demo_db).startswith(str(demo.resolve()) + os.sep)
    assert (demo / 'instance').is_dir()
    run_sh = (demo / 'run.sh').read_text(encoding='utf-8')
    assert '.venv' not in run_sh, run_sh
    assert 'examples/warehouse_erp' not in run_sh, run_sh
    assert 'hms.cli' in run_sh, run_sh
    print('OK qf new creates starter project with project-local database')
    print('OK generated run.sh is generic and not repo-relative')

    sentinel = demo / 'sentinel.txt'
    sentinel.write_text('keep', encoding='utf-8')
    refused = qf(['new', 'demo', '--json'], WORK, expect=None)
    assert refused.returncode == 1, refused.returncode
    refused_payload = json.loads(refused.stdout)
    assert refused_payload.get('ok') is False, refused_payload
    refusal_text = str(refused_payload.get('error', '')).lower()
    assert 'exists' in refusal_text or 'empty' in refusal_text, refused_payload
    assert sentinel.exists(), 'refused qf new modified the project directory'
    print('OK qf new refuses an existing non-empty directory')

    forced_data, _ = qf_json(['new', 'demo', '--force', '--json'], WORK)
    assert forced_data.get('ok') is True, forced_data
    assert Path(forced_data['path']) == demo
    assert not sentinel.exists(), '--force did not replace the old project'
    print('OK qf new --force replaces an existing project')

    init_data, _ = qf_json(['init', 'initdemo', '--json'], WORK)
    assert init_data.get('ok') is True, init_data
    assert init_data.get('template') == 'starter', init_data
    assert (Path(init_data['path']) / 'qf.project.yaml').is_file()
    print('OK qf init aliases qf new')

    # ------------------------------------------------------------------
    # 3. Database lifecycle, validation, lint and formatting
    # ------------------------------------------------------------------
    reset_data, _ = qf_json(['db', 'reset', '--json'], demo)
    assert reset_data.get('ok') is True, reset_data
    assert reset_data.get('action') == 'reset', reset_data
    reset_db = sqlite_path(reset_data.get('database'), demo)
    assert reset_db == expected_demo_db, (reset_db, expected_demo_db)
    assert reset_db.is_file() and reset_db.stat().st_size > 0
    schema_reset = reset_data.get('schema') or {}
    assert schema_reset.get('tables_created', 0) > 0, schema_reset
    seed_reset = reset_data.get('seed') or {}
    assert seed_reset.get('admin'), seed_reset
    migrations_reset = reset_data.get('migrations') or {}
    assert not migrations_reset.get('failed'), migrations_reset
    print('OK qf db reset creates project-local tables and seed data')

    status_data, _ = qf_json(['db', 'status', '--json'], demo)
    assert status_data.get('ok') is True, status_data
    assert status_data.get('exists') is True, status_data
    assert status_data.get('in_sync') is True, status_data
    assert sqlite_path(status_data.get('database'), demo) == expected_demo_db
    print('OK qf db status reports an existing in-sync database')

    migrate_data, _ = qf_json(['db', 'migrate', '--json'], demo)
    assert migrate_data.get('ok') is True, migrate_data
    assert sqlite_path(migrate_data.get('database'), demo) == expected_demo_db
    schema_migrate = migrate_data.get('schema') or {}
    assert schema_migrate.get('applied') == 0, schema_migrate
    assert not (migrate_data.get('migrations') or {}).get('failed')
    print('OK qf db migrate succeeds as a no-op on an in-sync database')

    validate_data, _ = qf_json(['validate', '--json'], demo)
    assert validate_data.get('ok') is True, validate_data
    assert validate_data.get('errors') == [], validate_data.get('errors')
    counts = validate_data.get('counts') or {}
    assert counts.get('tables', 0) > 0, counts
    assert counts.get('pages', 0) >= 2, counts
    summary = validate_data.get('project') or {}
    assert summary.get('slug') == 'demo', summary
    print('OK qf validate passes with zero errors')

    lint_data, _ = qf_json(['lint', '--json'], demo)
    assert lint_data.get('ok') is True, lint_data
    assert lint_data.get('errors') == [], lint_data.get('errors')
    print('OK qf lint passes')

    fmt_data, _ = qf_json(['fmt', '--check', '--json'], demo)
    assert fmt_data.get('ok') is True, fmt_data
    assert fmt_data.get('changed') == [], fmt_data.get('changed')
    print('OK qf fmt --check reports canonical project YAML')

    # ------------------------------------------------------------------
    # 4. Project smoke test runs create/edit/update in isolation
    # ------------------------------------------------------------------
    with sqlite3.connect(expected_demo_db) as conn:
        conn.execute(
            "INSERT INTO starter_items "
            "(name, sku, quantity, unit_price, is_active) "
            "VALUES (?, ?, ?, ?, ?)",
            ('Isolation Marker', 'ISO-001', 2, 3.5, 1),
        )
        conn.commit()
        before_count = conn.execute(
            'SELECT COUNT(*) FROM starter_items').fetchone()[0]
    assert before_count == 1, before_count
    before_digest = hashlib.sha256(expected_demo_db.read_bytes()).hexdigest()

    test_data, _ = qf_json(['test', '--json'], demo, timeout=240)
    assert test_data.get('ok') is True, test_data
    assert test_data.get('isolated') is True, test_data
    test_rows = test_data.get('tests') or []
    assert test_rows and all(item.get('ok') for item in test_rows), test_rows
    test_output = '\n'.join(
        str(item.get('output') or '') for item in test_rows).lower()
    assert 'prefill' in test_output, test_output
    assert 'update' in test_output, test_output
    assert 'without duplicating' in test_output, test_output
    assert 'starter smoke test passed' in test_output, test_output
    print('OK qf test runs starter create/edit/update smoke test')

    test_db_url = str(test_data.get('database') or '')
    assert test_db_url.startswith(f'sqlite:///{SYSTEM_TMP}/'), test_db_url
    test_db_path = sqlite_path(test_db_url, demo)
    assert str(test_db_path).startswith(f'{SYSTEM_TMP}{os.sep}'), test_db_path
    assert test_db_path != expected_demo_db
    assert demo.resolve() not in test_db_path.parents
    assert not test_db_path.exists(), (
        f'isolated test database was not cleaned up: {test_db_path}')
    print('OK qf test runs against a temporary database under /tmp')

    after_digest = hashlib.sha256(expected_demo_db.read_bytes()).hexdigest()
    assert after_digest == before_digest, (
        'qf test modified the project instance/app.db')
    with sqlite3.connect(expected_demo_db) as conn:
        after_count = conn.execute(
            'SELECT COUNT(*) FROM starter_items').fetchone()[0]
        marker = conn.execute(
            "SELECT name FROM starter_items WHERE sku = 'ISO-001'").fetchone()
    assert after_count == 1, after_count
    assert marker and marker[0] == 'Isolation Marker', marker
    print('OK qf test leaves the project instance/app.db untouched')

    # ------------------------------------------------------------------
    # 5. Deep validation through isolated scaffold mutations
    # ------------------------------------------------------------------
    mut_base_data, _ = qf_json(['new', 'mutbase', '--json'], WORK)
    assert mut_base_data.get('ok') is True
    mut_base = Path(mut_base_data['path'])

    bad_type = copy_project(mut_base, WORK / 'mut_bad_type')
    app_tables_path = bad_type / 'qf' / 'db' / 'tables' / 'app.yaml'
    app_tables = load_yaml(app_tables_path)
    app_tables['tables']['starter_items']['columns']['name']['type'] = (
        'not-a-real-type')
    write_yaml(app_tables_path, app_tables)
    bad_type_payload, bad_type_proc = qf_json(
        ['validate', '--json'], bad_type, expect=None)
    assert bad_type_proc.returncode == 1, bad_type_proc.returncode
    assert bad_type_payload.get('ok') is False, bad_type_payload
    bad_type_errors = bad_type_payload.get('errors') or []
    assert any(
        'not-a-real-type' in str(error).lower()
        or 'unknown type' in str(error).lower()
        for error in bad_type_errors), bad_type_errors
    print('OK validate rejects an invalid column type in app.yaml')

    bad_model = copy_project(mut_base, WORK / 'mut_bad_model')
    global_pages_path = bad_model / 'pages' / '_global.yaml'
    global_pages = load_yaml(global_pages_path)
    global_pages['queries']['starter.items']['model'] = 'NoSuchModel'
    write_yaml(global_pages_path, global_pages)
    bad_model_payload, bad_model_proc = qf_json(
        ['validate', '--json'], bad_model, expect=None)
    assert bad_model_proc.returncode == 1, bad_model_proc.returncode
    assert bad_model_payload.get('ok') is False, bad_model_payload
    bad_model_errors = bad_model_payload.get('errors') or []
    assert any(
        'NoSuchModel' in str(error)
        and 'unknown model' in str(error).lower()
        for error in bad_model_errors), bad_model_errors
    print('OK validate rejects a nonexistent query model')

    bad_rules = copy_project(mut_base, WORK / 'mut_bad_rules')
    rules_path = bad_rules / 'qf' / 'db' / 'permissions' / 'rules.yaml'
    rules_data = load_yaml(rules_path)
    rules_data['rules']['starter_items']['read'] = (
        "actor.has('view_dashboard'")
    write_yaml(rules_path, rules_data)
    bad_rules_payload, bad_rules_proc = qf_json(
        ['validate', '--json'], bad_rules, expect=None)
    assert bad_rules_proc.returncode == 1, bad_rules_proc.returncode
    assert bad_rules_payload.get('ok') is False, bad_rules_payload
    bad_rules_errors = bad_rules_payload.get('errors') or []
    assert any(
        str(error).startswith('rules:') for error in bad_rules_errors), (
            bad_rules_errors)
    assert any(
        'starter_items' in str(error) for error in bad_rules_errors), (
            bad_rules_errors)
    assert (bad_rules_payload.get('checks') or {}).get(
        'rules', {}).get('ok') is False
    print('OK validate rejects broken rules syntax')

    missing_crud = copy_project(mut_base, WORK / 'mut_missing_crud')
    crud_path = missing_crud / 'qf' / 'db' / 'permissions' / 'crud.yaml'
    crud_data = load_yaml(crud_path)
    del crud_data['tables']['starter_items']
    write_yaml(crud_path, crud_data)
    missing_crud_payload, missing_crud_proc = qf_json(
        ['validate', '--json'], missing_crud, expect=None)
    assert missing_crud_proc.returncode == 1, missing_crud_proc.returncode
    assert missing_crud_payload.get('ok') is False, missing_crud_payload
    missing_crud_errors = missing_crud_payload.get('errors') or []
    assert any(
        str(error).startswith('crud:') for error in missing_crud_errors), (
            missing_crud_errors)
    assert any(
        'starter_items' in str(error) and 'crud' in str(error).lower()
        for error in missing_crud_errors), missing_crud_errors
    assert (missing_crud_payload.get('checks') or {}).get(
        'crud', {}).get('ok') is False
    print('OK validate rejects a table missing from crud.yaml')

    bad_command = copy_project(mut_base, WORK / 'mut_bad_command')
    bad_command_path = bad_command / 'pages' / '_global.yaml'
    bad_command_data = load_yaml(bad_command_path)
    update_spec = bad_command_data['commands']['starter.item.update']
    update_spec['kind'] = update_spec.pop('operation')
    update_spec['input'] = update_spec.pop('fields')
    write_yaml(bad_command_path, bad_command_data)
    bad_command_payload, bad_command_proc = qf_json(
        ['validate', '--json'], bad_command, expect=None)
    assert bad_command_proc.returncode == 1, bad_command_proc.returncode
    assert bad_command_payload.get('ok') is False, bad_command_payload
    bad_command_errors = bad_command_payload.get('errors') or []
    assert any(
        "unsupported key 'kind'" in str(error).lower()
        for error in bad_command_errors), bad_command_errors
    assert any(
        "unsupported key 'input'" in str(error).lower()
        for error in bad_command_errors), bad_command_errors
    print('OK validate rejects unsupported kind/input command keys')

    bad_yaml = copy_project(mut_base, WORK / 'mut_bad_yaml')
    (bad_yaml / 'qf' / 'navigation.yaml').write_text(
        'navigation:\n  groups: [broken\n', encoding='utf-8')
    bad_yaml_payload, bad_yaml_proc = qf_json(
        ['validate', '--json'], bad_yaml, expect=None)
    assert bad_yaml_proc.returncode == 1, bad_yaml_proc.returncode
    assert bad_yaml_payload.get('ok') is False, bad_yaml_payload
    bad_yaml_errors = bad_yaml_payload.get('errors') or []
    assert any('navigation' in str(error) for error in bad_yaml_errors), (
        bad_yaml_errors)
    assert 'traceback' not in (
        bad_yaml_proc.stderr + bad_yaml_proc.stdout).lower()
    bad_yaml_doctor, bad_yaml_doc_proc = qf_json(
        ['doctor', '--json'], bad_yaml, expect=None)
    assert bad_yaml_doc_proc.returncode == 1, bad_yaml_doc_proc.returncode
    assert bad_yaml_doctor.get('ok') is False, bad_yaml_doctor
    assert 'validate' in (bad_yaml_doctor.get('failed') or []), bad_yaml_doctor
    assert 'traceback' not in (
        bad_yaml_doc_proc.stderr + bad_yaml_doc_proc.stdout).lower()
    print('OK malformed navigation YAML reports structured errors')

    bad_rules_yaml = copy_project(mut_base, WORK / 'mut_bad_rules_yaml')
    (bad_rules_yaml / 'qf' / 'db' / 'permissions' / 'rules.yaml').write_text(
        'version: 1\nrules: [broken\n', encoding='utf-8')
    bad_rules_yaml_payload, bad_rules_yaml_proc = qf_json(
        ['validate', '--json'], bad_rules_yaml, expect=None)
    assert bad_rules_yaml_proc.returncode == 1, bad_rules_yaml_proc.returncode
    assert bad_rules_yaml_payload.get('ok') is False, bad_rules_yaml_payload
    rules_yaml_errors = bad_rules_yaml_payload.get('errors') or []
    assert any(
        str(error).startswith('rules:') and 'rules.yaml' in str(error)
        for error in rules_yaml_errors), rules_yaml_errors
    print('OK validate surfaces broken rules YAML syntax')

    failed_migration = copy_project(mut_base, WORK / 'mut_failed_migration')
    baseline_path = (
        failed_migration / 'qf' / 'db' / 'migrations' / '0001-baseline.yaml')
    baseline_data = load_yaml(baseline_path)
    baseline_data['operations'].append({
        'type': 'add_column', 'table': 'no_such_table',
        'column': {'name': 'x', 'type': 'string(10)'},
    })
    write_yaml(baseline_path, baseline_data)
    failed_mig_payload, failed_mig_proc = qf_json(
        ['db', 'reset', '--json'], failed_migration, expect=None)
    assert failed_mig_proc.returncode == 1, failed_mig_proc.returncode
    assert failed_mig_payload.get('ok') is False, failed_mig_payload
    assert (failed_mig_payload.get('migrations') or {}).get('failed'), (
        failed_mig_payload)
    assert 'seed' not in failed_mig_payload, failed_mig_payload
    print('OK db reset exits non-zero and reports failed migrations')

    # ------------------------------------------------------------------
    # 6. warehouse_erp template scaffold, validation and smoke test
    # ------------------------------------------------------------------
    wh_data, _ = qf_json(
        ['new', 'x', '--template', 'warehouse_erp', '--json'], WORK)
    assert wh_data.get('ok') is True, wh_data
    assert wh_data.get('template') == 'warehouse_erp', wh_data
    wh = Path(wh_data['path'])
    assert wh.name == 'x', wh
    assert (wh / 'qf' / 'db' / 'tables' / 'warehouse.yaml').is_file()
    assert (wh / 'pages' / 'items.yaml').is_file()
    assert (wh / 'pages' / 'shipments.yaml').is_file()
    starter_page_count = len([
        path for path in (demo / 'pages').glob('*.yaml')
        if not path.name.startswith('_')])
    wh_page_count = len([
        path for path in (wh / 'pages').glob('*.yaml')
        if not path.name.startswith('_')])
    assert wh_page_count > starter_page_count, (
        wh_page_count, starter_page_count)
    print(f'OK warehouse template scaffolds {wh_page_count} pages '
          f'(> starter {starter_page_count})')

    readme = (wh / 'README.md').read_text(encoding='utf-8')
    assert '__PROJECT_NAME__' not in readme
    assert '__PROJECT_SLUG__' not in readme
    assert 'qf new x --template warehouse_erp' in readme
    placeholder_suffixes = ('.yaml', '.yml', '.md', '.py', '.sh', '.txt',
                            '.toml', '.json')
    for path in wh.rglob('*'):
        if not path.is_file() or path.suffix.lower() not in placeholder_suffixes:
            continue
        text = path.read_text(encoding='utf-8')
        assert '__PROJECT_NAME__' not in text, path
        assert '__PROJECT_SLUG__' not in text, path
        assert '__PROJECT_SHORT_NAME__' not in text, path
    print('OK warehouse template replaces all project placeholders')

    wh_run_sh = (wh / 'run.sh').read_text(encoding='utf-8')
    assert '.venv' not in wh_run_sh, wh_run_sh
    assert 'examples/warehouse_erp' not in wh_run_sh, wh_run_sh
    assert 'hms.cli' in wh_run_sh, wh_run_sh
    print('OK warehouse run.sh is generic and project-local')

    wh_config = load_yaml(wh / 'qf.project.yaml')
    assert wh_config.get('template') == 'warehouse_erp', wh_config
    assert wh_config.get('seed_profile') == 'warehouse', wh_config
    wh_packs = wh_config.get('packs')
    assert isinstance(wh_packs, list) and 'core_platform' in wh_packs, wh_packs
    wh_manifest = load_yaml(wh / 'qf' / 'db' / 'manifest.yaml')
    manifest_packs = wh_manifest.get('packs') or {}
    assert 'core' in manifest_packs and 'warehouse' in manifest_packs, (
        manifest_packs)
    print('OK warehouse config and manifest packs match the template')

    wh_validate, _ = qf_json(['validate', '--json'], wh)
    assert wh_validate.get('ok') is True, wh_validate
    assert wh_validate.get('errors') == [], wh_validate.get('errors')
    assert (wh_validate.get('counts') or {}).get('pages') == wh_page_count
    print('OK warehouse template validates with zero errors')

    wh_test, _ = qf_json(['test', '--json'], wh, timeout=240)
    assert wh_test.get('ok') is True, wh_test
    assert wh_test.get('isolated') is True, wh_test
    assert str(wh_test.get('database') or '').startswith(
        f'sqlite:///{SYSTEM_TMP}/')
    wh_output = '\n'.join(
        str(item.get('output') or '') for item in wh_test.get('tests') or []
    ).lower()
    assert 'warehouse erp smoke test passed' in wh_output, wh_output
    print('OK warehouse template smoke test passes in isolation')

    # ------------------------------------------------------------------
    # 7. Runtime packs: listing, enabling and no project vendoring
    # ------------------------------------------------------------------
    pack_data, _ = qf_json(['new', 'packproj', '--json'], WORK)
    assert pack_data.get('ok') is True
    pack_proj = Path(pack_data['path'])

    packs_before, _ = qf_json(['pack', 'list', '--json'], pack_proj)
    assert packs_before.get('ok') is True, packs_before
    pack_rows = {
        row.get('name'): row for row in packs_before.get('packs') or []}
    assert 'core_platform' in pack_rows and 'healthcare' in pack_rows, (
        sorted(pack_rows))
    for name in ('core_platform', 'healthcare'):
        row = pack_rows[name]
        assert 'enabled' in row and isinstance(row['enabled'], bool), row
    assert pack_rows['core_platform']['enabled'] is True, pack_rows['core_platform']
    assert pack_rows['healthcare']['enabled'] is False, pack_rows['healthcare']
    print('OK qf pack list reports runtime packs and enabled state')

    empty_project = WORK / 'pack_no_config'
    empty_project.mkdir()
    packs_plain, _ = qf_json(['pack', 'list', '--json'], empty_project)
    assert packs_plain.get('ok') is True, packs_plain
    plain_names = {
        row.get('name') for row in packs_plain.get('packs') or []}
    assert {'core_platform', 'healthcare'} <= plain_names, plain_names
    print('OK qf pack list works outside a project')

    broken_config_dir = WORK / 'pack_broken_config'
    broken_config_dir.mkdir()
    (broken_config_dir / 'qf.project.yaml').write_text(
        'name: [broken\n', encoding='utf-8')
    broken_pack_payload, broken_pack_proc = qf_json(
        ['pack', 'list', '--json'], broken_config_dir, expect=None)
    assert broken_pack_proc.returncode == 1, broken_pack_proc.returncode
    assert broken_pack_payload.get('ok') is False, broken_pack_payload
    print('OK qf pack list reports a malformed project config')

    install_data, _ = qf_json(
        ['pack', 'install', 'healthcare', '--json'], pack_proj)
    assert install_data.get('ok') is True, install_data
    assert 'healthcare' in (install_data.get('packs') or []), install_data
    installed_items = install_data.get('installed') or []
    if installed_items:
        assert any(
            item.get('name') == 'healthcare' for item in installed_items), (
                installed_items)
    assert not (pack_proj / 'packs').exists(), (
        'qf pack install must not vendor/copy packs/ into the project')
    pack_config = load_yaml(pack_proj / 'qf.project.yaml')
    enabled_config = pack_config.get('packs') or []
    assert 'healthcare' in enabled_config, enabled_config
    assert 'core_platform' in enabled_config, enabled_config
    print('OK qf pack install healthcare enables it in qf.project.yaml '
          'without copying packs/')

    pack_validate, _ = qf_json(['validate', '--json'], pack_proj)
    assert pack_validate.get('ok') is True, pack_validate
    assert pack_validate.get('errors') == [], pack_validate.get('errors')
    pack_test, _ = qf_json(['test', '--json'], pack_proj, timeout=240)
    assert pack_test.get('ok') is True, pack_test
    print('OK starter validate and test still pass with healthcare enabled')

    packs_after, _ = qf_json(['pack', 'list', '--json'], pack_proj)
    rows_after = {
        row.get('name'): row for row in packs_after.get('packs') or []}
    assert rows_after['healthcare'].get('enabled') is True, rows_after
    assert rows_after['core_platform'].get('enabled') is True, rows_after
    print('OK qf pack list then reports healthcare enabled')

    unknown_pack, unknown_pack_proc = qf_json(
        ['pack', 'install', 'not_a_runtime_pack', '--json'],
        pack_proj, expect=None)
    assert unknown_pack_proc.returncode == 1, unknown_pack_proc.returncode
    assert unknown_pack.get('ok') is False, unknown_pack
    print('OK qf pack install rejects an unknown pack')

    # ------------------------------------------------------------------
    # 8. Module generator and invalid module names
    # ------------------------------------------------------------------
    gen_data, _ = qf_json(['new', 'genproj', '--json'], WORK)
    assert gen_data.get('ok') is True
    gen_proj = Path(gen_data['path'])

    generated, _ = qf_json(
        ['generate', 'module', 'invoices', '--json'], gen_proj)
    assert generated.get('ok') is True, generated
    assert generated.get('module') == 'invoices', generated
    assert (gen_proj / 'qf' / 'db' / 'tables' / 'invoices.yaml').is_file()
    assert (gen_proj / 'pages' / 'invoices.yaml').is_file()
    generated_validation = generated.get('validation') or {}
    assert generated_validation.get('ok') is True, generated_validation
    assert generated_validation.get('errors') == [], generated_validation
    print('OK qf generate module creates invoices table and page')

    gen_validate, _ = qf_json(['validate', '--json'], gen_proj)
    assert gen_validate.get('ok') is True, gen_validate
    assert gen_validate.get('errors') == [], gen_validate.get('errors')
    gen_reset, _ = qf_json(['db', 'reset', '--json'], gen_proj)
    assert gen_reset.get('ok') is True, gen_reset
    gen_test, _ = qf_json(['test', '--json'], gen_proj, timeout=240)
    assert gen_test.get('ok') is True, gen_test
    print('OK generated module project still validates and passes qf test')

    invalid_module, invalid_module_proc = qf_json(
        ['generate', 'module', 'Bad-Name!', '--json'],
        gen_proj, expect=None)
    assert invalid_module_proc.returncode == 1, invalid_module_proc.returncode
    assert invalid_module.get('ok') is False, invalid_module
    assert invalid_module.get('error'), invalid_module
    print('OK qf generate module rejects an invalid module name')

    collision, collision_proc = qf_json(
        ['generate', 'module', 'users', '--json'], gen_proj, expect=None)
    assert collision_proc.returncode == 1, collision_proc.returncode
    assert collision.get('ok') is False, collision
    assert not (gen_proj / 'qf' / 'db' / 'tables' / 'users.yaml').exists()
    print('OK qf generate module rejects a collision with an existing table')

    # ------------------------------------------------------------------
    # 9. Portable export/build archives
    # ------------------------------------------------------------------
    ops_data, _ = qf_json(['new', 'ops', '--json'], WORK)
    assert ops_data.get('ok') is True
    ops = Path(ops_data['path'])
    ops_reset, _ = qf_json(['db', 'reset', '--json'], ops)
    assert ops_reset.get('ok') is True, ops_reset
    assert (ops / 'instance' / 'app.db').is_file()

    export_zip = WORK / 'app-export.zip'
    export_data, _ = qf_json(
        ['export', '-o', str(export_zip), '--json'], ops)
    assert export_data.get('ok') is True, export_data
    assert export_zip.is_file() and export_data.get('bytes', 0) > 0
    with zipfile.ZipFile(export_zip) as archive:
        export_names = archive.namelist()
    assert 'qf.project.yaml' in export_names, export_names
    assert any(
        name.startswith('pages/') and name.endswith('.yaml')
        for name in export_names), export_names
    assert not any(
        name.startswith('instance/') and name.endswith(('.db', '.sqlite'))
        for name in export_names), export_names
    assert not any(name.endswith('.db') for name in export_names), export_names
    print('OK qf export creates a zip with project files and no database')

    build_zip = WORK / 'app-build.zip'
    build_data, _ = qf_json(['build', '-o', str(build_zip), '--json'], ops)
    assert build_data.get('ok') is True, build_data
    assert build_zip.is_file()
    with zipfile.ZipFile(build_zip) as archive:
        build_names = archive.namelist()
    assert 'qf.project.yaml' in build_names, build_names
    assert any(name.startswith('pages/') for name in build_names), build_names
    assert not any(
        name.startswith('instance/') and name.endswith(('.db', '.sqlite'))
        for name in build_names), build_names
    print('OK qf build produces a deployable project zip')

    ops_bad_export = copy_project(ops, WORK / 'ops_bad_export')
    bad_export_crud_path = (
        ops_bad_export / 'qf' / 'db' / 'permissions' / 'crud.yaml')
    bad_export_crud = load_yaml(bad_export_crud_path)
    del bad_export_crud['tables']['starter_items']
    write_yaml(bad_export_crud_path, bad_export_crud)
    refused_export_zip = WORK / 'refused-export.zip'
    refused_export, refused_export_proc = qf_json(
        ['export', '-o', str(refused_export_zip), '--json'],
        ops_bad_export, expect=None)
    assert refused_export_proc.returncode == 1, refused_export_proc.returncode
    assert refused_export.get('ok') is False, refused_export
    assert not refused_export_zip.exists(), (
        'failed export must not leave an archive behind')
    print('OK qf export fails when project validation fails')

    # ------------------------------------------------------------------
    # 10. Deploy adapters: dry-run, local write, docker/systemd, unknown
    # ------------------------------------------------------------------
    deploy_dir = ops / 'deploy'
    assert not deploy_dir.exists()
    local_plan, _ = qf_json(
        ['deploy', '--adapter', 'local', '--dry-run', '--json'], ops)
    assert local_plan.get('ok') is True, local_plan
    assert local_plan.get('adapter') == 'local', local_plan
    assert local_plan.get('dry_run') is True, local_plan
    plan_files = local_plan.get('files') or []
    assert any(name == 'deploy/run.sh' for name in plan_files), plan_files
    assert not deploy_dir.exists(), 'deploy --dry-run wrote files'
    print('OK deploy --dry-run plans deploy/run.sh without writing files')

    local_real, _ = qf_json(['deploy', '--adapter', 'local', '--json'], ops)
    assert local_real.get('ok') is True, local_real
    assert local_real.get('dry_run') is False, local_real
    local_script = deploy_dir / 'run.sh'
    assert local_script.is_file()
    assert os.access(local_script, os.X_OK)
    assert stat.S_IMODE(local_script.stat().st_mode) & 0o111
    print('OK deploy --adapter local writes executable deploy/run.sh')

    docker_plan, _ = qf_json(
        ['deploy', '--adapter', 'docker', '--dry-run', '--json'], ops)
    assert docker_plan.get('ok') is True, docker_plan
    assert docker_plan.get('adapter') == 'docker', docker_plan
    docker_files = docker_plan.get('files') or []
    assert any(name.endswith('Dockerfile') for name in docker_files), docker_files
    assert any(
        name.endswith('docker-compose.yml') for name in docker_files), (
            docker_files)
    systemd_plan, _ = qf_json(
        ['deploy', '--adapter', 'systemd', '--dry-run', '--json'], ops)
    assert systemd_plan.get('ok') is True, systemd_plan
    assert systemd_plan.get('adapter') == 'systemd', systemd_plan
    systemd_files = systemd_plan.get('files') or []
    assert any(
        name.startswith('deploy/') and name.endswith('.service')
        for name in systemd_files), systemd_files
    assert not (deploy_dir / 'Dockerfile').exists()
    assert not any(
        path.suffix == '.service' for path in deploy_dir.glob('*'))
    print('OK deploy docker and systemd adapters report expected files')

    bad_adapter, bad_adapter_proc = qf_json(
        ['deploy', '--adapter', 'not-an-adapter', '--dry-run', '--json'],
        ops, expect=None)
    assert bad_adapter_proc.returncode == 1, bad_adapter_proc.returncode
    assert bad_adapter.get('ok') is False, bad_adapter
    assert 'adapter' in str(bad_adapter.get('error', '')).lower()
    print('OK deploy rejects an unknown adapter')

    # ------------------------------------------------------------------
    # 11. Doctor checks environment, validation and project DB handling
    # ------------------------------------------------------------------
    doc_data, _ = qf_json(['new', 'docproj', '--json'], WORK)
    assert doc_data.get('ok') is True
    doc_proj = Path(doc_data['path'])

    doctor, _ = qf_json(['doctor', '--json'], doc_proj)
    assert doctor.get('ok') is True, doctor
    assert doctor.get('failed') == [], doctor.get('failed')
    doctor_checks = {
        check.get('name'): check for check in doctor.get('checks') or []}
    assert 'validate' in doctor_checks, sorted(doctor_checks)
    assert doctor_checks['validate'].get('ok') is True, doctor_checks['validate']
    for name in ('database_url', 'database_dir', 'database'):
        assert name in doctor_checks, sorted(doctor_checks)
        assert doctor_checks[name].get('ok') is True, doctor_checks[name]
    database_url_detail = str(doctor_checks['database_url'].get('detail') or '')
    assert 'instance' in database_url_detail, database_url_detail
    assert str(doc_proj) in database_url_detail, database_url_detail
    assert 'instance' in str(
        doctor_checks['database_dir'].get('detail') or '')
    assert not any(
        check.get('required') and not check.get('ok')
        for check in doctor.get('checks') or [])
    print('OK qf doctor passes on a fresh project and inspects project DB')

    doc_bad = copy_project(doc_proj, WORK / 'doc_bad')
    doc_bad_crud_path = doc_bad / 'qf' / 'db' / 'permissions' / 'crud.yaml'
    doc_bad_crud = load_yaml(doc_bad_crud_path)
    del doc_bad_crud['tables']['starter_items']
    write_yaml(doc_bad_crud_path, doc_bad_crud)
    bad_doctor, bad_doctor_proc = qf_json(
        ['doctor', '--json'], doc_bad, expect=None)
    assert bad_doctor_proc.returncode == 1, bad_doctor_proc.returncode
    assert bad_doctor.get('ok') is False, bad_doctor
    assert 'validate' in (bad_doctor.get('failed') or []), bad_doctor
    bad_doctor_checks = {
        check.get('name'): check for check in bad_doctor.get('checks') or []}
    assert bad_doctor_checks['validate'].get('ok') is False, bad_doctor_checks
    print('OK qf doctor exits non-zero when validation fails')

    # ------------------------------------------------------------------
    # 12. Bundled template listing
    # ------------------------------------------------------------------
    templates, _ = qf_json(['templates', '--json'], WORK)
    assert templates.get('ok') is True, templates
    template_rows = {
        row.get('name'): row for row in templates.get('templates') or []}
    assert 'starter' in template_rows and 'warehouse_erp' in template_rows, (
        sorted(template_rows))
    assert template_rows['starter'].get('available') is True, template_rows
    assert template_rows['warehouse_erp'].get('available') is True, template_rows
    print('OK qf templates lists starter and warehouse_erp as available')

    # ------------------------------------------------------------------
    # 13. Relative database_url regression (reviewer defect #1)
    # ------------------------------------------------------------------
    rel_data, _ = qf_json(['new', 'reldb', '--json'], WORK)
    assert rel_data.get('ok') is True
    rel = Path(rel_data['path'])
    assert (rel / 'instance').is_dir()
    rel_config_path = rel / 'qf.project.yaml'
    rel_config = load_yaml(rel_config_path)
    rel_config['database_url'] = 'sqlite:///instance/app.db'
    write_yaml(rel_config_path, rel_config)
    assert load_yaml(rel_config_path).get('database_url') == (
        'sqlite:///instance/app.db')
    rel_db_path = (rel / 'instance' / 'app.db').resolve()

    def assert_rel_db(url: object) -> Path:
        path = sqlite_path(str(url), rel)
        assert path == rel_db_path, (url, path, rel_db_path)
        assert str(path).startswith(str(rel.resolve()) + os.sep)
        return path

    rel_status, _ = qf_json(['db', 'status', '--json'], rel)
    assert rel_status.get('ok') is True, rel_status
    assert_rel_db(rel_status.get('database'))
    print('OK relative database_url resolves under project root for db status')

    rel_reset, _ = qf_json(['db', 'reset', '--json'], rel)
    assert rel_reset.get('ok') is True, rel_reset
    assert_rel_db(rel_reset.get('database'))
    assert rel_db_path.is_file(), rel_db_path
    print('OK relative database_url resets the project instance/app.db')

    rel_status_after, _ = qf_json(['db', 'status', '--json'], rel)
    assert rel_status_after.get('ok') is True, rel_status_after
    assert rel_status_after.get('exists') is True, rel_status_after
    assert rel_status_after.get('in_sync') is True, rel_status_after
    assert_rel_db(rel_status_after.get('database'))
    print('OK relative database_url status is in sync after reset')

    rel_migrate, _ = qf_json(['db', 'migrate', '--json'], rel)
    assert rel_migrate.get('ok') is True, rel_migrate
    assert_rel_db(rel_migrate.get('database'))
    assert (rel_migrate.get('schema') or {}).get('applied') == 0, rel_migrate
    print('OK relative database_url works for db migrate')

    rel_digest_before = hashlib.sha256(rel_db_path.read_bytes()).hexdigest()
    rel_test, _ = qf_json(['test', '--json'], rel, timeout=240)
    assert rel_test.get('ok') is True, rel_test
    assert rel_test.get('isolated') is True, rel_test
    assert str(rel_test.get('database') or '').startswith(
        f'sqlite:///{SYSTEM_TMP}/'), rel_test.get('database')
    assert rel_db_path.is_file()
    assert hashlib.sha256(rel_db_path.read_bytes()).hexdigest() == (
        rel_digest_before), 'relative-db qf test modified instance/app.db'
    print('OK relative database_url works for qf test with isolated temp DB')

    # ------------------------------------------------------------------
    # 14. qf dev auto-migrates a fresh scaffold and serves on project DB
    # ------------------------------------------------------------------
    dev_data, _ = qf_json(['new', 'devfresh', '--json'], WORK)
    assert dev_data.get('ok') is True, dev_data
    dev_proj = Path(dev_data['path'])
    dev_db_path = (dev_proj / 'instance' / 'app.db').resolve()
    assert not dev_db_path.exists(), 'fresh scaffold must not ship a database'
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        dev_port = sock.getsockname()[1]
    dev_env = clean_env()
    dev_proc = subprocess.Popen(
        [PY, '-m', 'hms.cli', 'dev', '--port', str(dev_port)],
        cwd=str(dev_proj), env=dev_env, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True)
    try:
        health = None
        deadline = time.time() + 90
        while time.time() < deadline:
            if dev_proc.poll() is not None:
                output = dev_proc.stdout.read() if dev_proc.stdout else ''
                raise AssertionError(
                    f'qf dev exited {dev_proc.returncode}:\n{output}')
            try:
                with urllib.request.urlopen(
                        f'http://127.0.0.1:{dev_port}/health',
                        timeout=2) as response:
                    if response.status == 200:
                        health = json.loads(response.read().decode('utf-8'))
                        break
            except Exception:
                time.sleep(0.5)
        assert health and health.get('status') == 'ok', (
            f'qf dev did not become healthy: {health}')
        with urllib.request.urlopen(
                f'http://127.0.0.1:{dev_port}/auth/login',
                timeout=5) as response:
            assert response.status == 200, response.status
            assert b'<form' in response.read()
        assert dev_db_path.is_file(), (
            f'qf dev did not auto-migrate project DB at {dev_db_path}')
    finally:
        dev_proc.terminate()
        try:
            dev_proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            dev_proc.kill()
            dev_proc.wait(timeout=5)
        if dev_proc.stdout:
            dev_proc.stdout.close()
    print('OK qf dev auto-migrates a fresh scaffold and serves /health')

    nm_data, _ = qf_json(['new', 'devnomig', '--json'], WORK)
    assert nm_data.get('ok') is True, nm_data
    nm_proj = Path(nm_data['path'])
    nm_db_path = (nm_proj / 'instance' / 'app.db').resolve()
    assert not nm_db_path.exists(), 'fresh scaffold must not ship a database'
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        nm_port = sock.getsockname()[1]
    nm_proc = subprocess.Popen(
        [PY, '-m', 'hms.cli', 'dev', '--no-migrate', '--port', str(nm_port)],
        cwd=str(nm_proj), env=clean_env(), stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True)
    try:
        nm_health = None
        nm_deadline = time.time() + 90
        while time.time() < nm_deadline:
            if nm_proc.poll() is not None:
                output = nm_proc.stdout.read() if nm_proc.stdout else ''
                raise AssertionError(
                    f'qf dev --no-migrate exited {nm_proc.returncode}:\n'
                    f'{output}')
            try:
                with urllib.request.urlopen(
                        f'http://127.0.0.1:{nm_port}/health',
                        timeout=2) as response:
                    if response.status == 200:
                        nm_health = json.loads(
                            response.read().decode('utf-8'))
                        break
            except Exception:
                time.sleep(0.5)
        assert nm_health and nm_health.get('status') == 'ok', (
            f'qf dev --no-migrate did not become healthy: {nm_health}')
        if nm_db_path.is_file():
            with sqlite3.connect(nm_db_path) as conn:
                tables = {
                    row[0] for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'")
                }
            assert 'starter_items' not in tables, (
                'qf dev --no-migrate must not create schema tables')
    finally:
        nm_proc.terminate()
        try:
            nm_proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            nm_proc.kill()
            nm_proc.wait(timeout=5)
        if nm_proc.stdout:
            nm_proc.stdout.close()
    print('OK qf dev --no-migrate serves without applying schema migrations')

    # ------------------------------------------------------------------
    # 15. Missing instance/ directory diagnostics and recovery
    # ------------------------------------------------------------------
    missing_data, _ = qf_json(['new', 'missinginst', '--json'], WORK)
    assert missing_data.get('ok') is True, missing_data
    missing = Path(missing_data['path'])
    shutil.rmtree(missing / 'instance')
    missing_doc, missing_doc_proc = qf_json(
        ['doctor', '--json'], missing, expect=None)
    assert missing_doc_proc.returncode == 1, missing_doc_proc.returncode
    assert 'database_dir' in (missing_doc.get('failed') or []), missing_doc
    assert not (missing / 'instance').exists(), (
        'qf doctor must not create the missing instance directory')
    missing_status, _ = qf_json(['db', 'status', '--json'], missing)
    assert missing_status.get('ok') is True, missing_status
    assert missing_status.get('exists') is False, missing_status
    missing_reset, _ = qf_json(['db', 'reset', '--json'], missing)
    assert missing_reset.get('ok') is True, missing_reset
    assert (missing / 'instance' / 'app.db').is_file()
    print('OK missing instance/ is reported by doctor and recreated by db reset')

    elapsed = time.time() - started
    print(f'Completed in {elapsed:.1f}s')
    print('QF CLI TESTS PASSED')
