import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(*args, cwd=None, env=None, check=True):
    e = os.environ.copy()
    if env:
        e.update(env)
    proc = subprocess.run(
        [sys.executable, '-m', 'hms.cli', *args],
        cwd=str(cwd or ROOT),
        env=e,
        text=True,
        capture_output=True,
    )
    if check and proc.returncode != 0:
        raise AssertionError(
            f"command failed: {' '.join(args)}\nrc={proc.returncode}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
    return proc


def assert_contains(haystack, needle, label):
    if needle not in haystack:
        raise AssertionError(f"missing {label}: {needle!r}\n---\n{haystack[:2000]}")


def main():
    # --help / --version
    p = run('--help')
    assert_contains(p.stdout, 'qf', 'help prog')
    assert_contains(p.stdout, 'new', 'help new')
    assert_contains(p.stdout, 'validate', 'help validate')
    p = run('--version')
    assert_contains(p.stdout, 'qf 1.1.0', 'version')
    print('OK help/version')

    # JSON error path
    p = run('--json', 'pack', 'install', 'nope-does-not-exist', check=False)
    assert p.returncode != 0
    data = json.loads(p.stdout)
    assert data['ok'] is False
    assert 'Unknown pack' in data['error']
    print('OK json error path')

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        # new scaffold
        p = run('new', 'demo', '--json', cwd=td)
        data = json.loads(p.stdout)
        assert data['ok'] is True
        demo = td / 'demo'
        assert (demo / 'qf.project.yaml').exists()
        assert (demo / 'pages' / 'home_dashboard.yaml').exists()
        assert (demo / 'pages' / 'items.yaml').exists()
        assert (demo / 'tests' / 'test_smoke.py').exists()
        assert (demo / 'instance').is_dir()
        print('OK scaffold')

        # validate
        p = run('--project', str(demo), 'validate', '--json')
        data = json.loads(p.stdout)
        assert data['ok'] is True
        assert data['pages']['validated'] >= 2
        assert data['schema']['tables'] >= 1
        print('OK validate json')

        # db reset (isolated temp sqlite from project config)
        p = run('--project', str(demo), 'db', 'reset', '--json')
        data = json.loads(p.stdout)
        assert data['ok'] is True
        assert data['action'] == 'reset'
        print('OK db reset')

        # db migrate (idempotent on fresh DB)
        p = run('--project', str(demo), 'db', 'migrate', '--json')
        data = json.loads(p.stdout)
        assert data['ok'] is True
        assert data['action'] == 'migrate'
        print('OK db migrate')

        # test (generated smoke test, temp sqlite)
        p = run('--project', str(demo), 'test')
        assert_contains(p.stdout + p.stderr, 'OK: tests passed', 'test pass')
        print('OK scaffold tests')

        # lint/fmt
        p = run('--project', str(demo), 'lint', '--json')
        data = json.loads(p.stdout)
        assert data['ok'] is True
        print('OK lint')

        # fmt --check may report formatting differences on hand-written templates;
        # fmt applies them and a second check should pass.
        p = run('--project', str(demo), 'fmt', '--json', check=False)
        data = json.loads(p.stdout)
        assert 'changed' in data
        p = run('--project', str(demo), 'fmt', '--check', '--json')
        data = json.loads(p.stdout)
        assert data['ok'] is True
        print('OK fmt')

        # build/export
        p = run('--project', str(demo), 'build', '--json')
        data = json.loads(p.stdout)
        assert data['ok'] is True
        assert Path(data['archive']).exists()
        print('OK build')

        # doctor
        p = run('--project', str(demo), 'doctor', '--json')
        data = json.loads(p.stdout)
        assert 'checks' in data
        print('OK doctor')

        # pack list
        p = run('pack', 'list', '--json')
        data = json.loads(p.stdout)
        assert data['ok'] is True
        assert isinstance(data['packs'], list)
        print('OK pack list')

    # missing project error path
    with tempfile.TemporaryDirectory() as td:
        p = run('--project', td, 'validate', '--json', check=False)
        assert p.returncode != 0
        data = json.loads(p.stdout)
        assert data['ok'] is False
        print('OK missing project error')

    print('QF CLI TESTS PASSED')


if __name__ == '__main__':
    main()
