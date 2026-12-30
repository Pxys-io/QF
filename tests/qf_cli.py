"""CLI smoke tests for the QF developer tool.

Run:
    .venv/bin/python tests/qf_cli.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


def run(args, cwd=None, env=None, check=False):
    e = os.environ.copy()
    if env:
        e.update(env)
    return subprocess.run([PY, '-m', 'qf_cli', *args], cwd=cwd, env=e,
                          capture_output=True, text=True, timeout=120)


def assert_true(cond, msg):
    if not cond:
        raise AssertionError(msg)


def main():
    # --help
    r = run(['--help'])
    assert_true(r.returncode == 0, f'--help failed: {r.returncode} {r.stderr}')
    assert_true('qf' in r.stdout.lower() and 'new' in r.stdout, 'help missing commands')

    # --version
    r = run(['--version'])
    assert_true(r.returncode == 0, f'--version failed: {r.returncode}')
    assert_true('1.1.0' in r.stdout + r.stderr, f'version missing: {r.stdout!r} {r.stderr!r}')

    # JSON error path: validate on non-project dir
    with tempfile.TemporaryDirectory(prefix='qf-cli-') as td:
        # empty dir: validate should fail with JSON
        r = run(['validate', '--project', td, '--json'])
        assert_true(r.returncode != 0, f'validate should fail on empty dir, got {r.returncode}')
        data = json.loads(r.stdout)
        assert_true(data['ok'] is False, f'validate json ok should be false: {data}')
        assert_true(data['error_count'] > 0, f'validate should report errors: {data}')

    # new + validate + test (acceptance flow)
    with tempfile.TemporaryDirectory(prefix='qf-cli-') as td:
        proj = Path(td) / 'demo'
        r = run(['new', 'demo', '--directory', str(proj), '--json'])
        assert_true(r.returncode == 0, f'new failed: {r.returncode} {r.stdout} {r.stderr}')
        data = json.loads(r.stdout)
        assert_true(data['ok'] is True, data)
        assert_true(proj.is_dir(), 'project dir not created')
        assert_true((proj / 'qf.project.yaml').is_file(), 'missing qf.project.yaml')
        assert_true((proj / 'pages' / 'home_dashboard.yaml').is_file(), 'missing dashboard page')
        assert_true((proj / 'tests' / 'test_smoke.py').is_file(), 'missing smoke test')

        # validate
        r = run(['validate', '--project', str(proj), '--json'])
        assert_true(r.returncode == 0, f'validate failed: {r.returncode} {r.stdout} {r.stderr}')
        data = json.loads(r.stdout)
        assert_true(data['ok'] is True, data)

        # test (isolated temp DB)
        r = run(['test', '--project', str(proj), '--json'])
        assert_true(r.returncode == 0, f'test failed: {r.returncode} {r.stdout} {r.stderr}')
        data = json.loads(r.stdout)
        assert_true(data['ok'] is True, data)
        assert_true(data['passed'] >= 1, data)

        # doctor
        r = run(['doctor', '--project', str(proj), '--json'])
        assert_true(r.returncode == 0, f'doctor failed: {r.returncode} {r.stdout} {r.stderr}')
        data = json.loads(r.stdout)
        assert_true(data['ok'] is True, data)

        # db reset/status/migrate
        r = run(['db', 'reset', '--project', str(proj), '--json'])
        assert_true(r.returncode == 0, f'db reset failed: {r.returncode} {r.stdout} {r.stderr}')
        data = json.loads(r.stdout)
        assert_true(data['ok'] is True, data)
        assert_true(data['pages_synced'] >= 1, data)

        r = run(['db', 'status', '--project', str(proj), '--json'])
        assert_true(r.returncode == 0, f'db status failed: {r.returncode} {r.stdout} {r.stderr}')
        data = json.loads(r.stdout)
        assert_true(data['ok'] is True, data)

        r = run(['db', 'migrate', '--project', str(proj), '--json'])
        assert_true(r.returncode == 0, f'db migrate failed: {r.returncode} {r.stdout} {r.stderr}')
        data = json.loads(r.stdout)
        assert_true(data['ok'] is True, data)

        # lint
        r = run(['lint', '--project', str(proj), '--json'])
        assert_true(r.returncode == 0, f'lint failed: {r.returncode} {r.stdout} {r.stderr}')
        data = json.loads(r.stdout)
        assert_true(data['ok'] is True, data)

        # fmt
        r = run(['fmt', '--project', str(proj), '--json'])
        assert_true(r.returncode == 0, f'fmt failed: {r.returncode} {r.stdout} {r.stderr}')

        # build
        r = run(['build', '--project', str(proj), '--json'])
        assert_true(r.returncode == 0, f'build failed: {r.returncode} {r.stdout} {r.stderr}')
        data = json.loads(r.stdout)
        assert_true(data['ok'] is True, data)
        assert_true(Path(data['archive']).is_file(), f'archive missing: {data}')

    # error path: bad subcommand/unknown pack action
    r = run(['pack', 'nope', '--json'])
    # argparse will exit 2 for invalid choice
    assert_true(r.returncode != 0, 'bad pack action should fail')

    # error path: new into non-empty dir without --force
    with tempfile.TemporaryDirectory(prefix='qf-cli-') as td:
        (Path(td) / 'existing.txt').write_text('x')
        r = run(['new', 'demo', '--directory', td, '--json'])
        assert_true(r.returncode != 0, 'new into non-empty dir should fail')
        data = json.loads(r.stdout)
        assert_true(data['ok'] is False, data)

    print('QF CLI TESTS PASSED')


if __name__ == '__main__':
    main()
