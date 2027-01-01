import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(*args, cwd=None, env=None, check=False):
    e = os.environ.copy()
    e.update(env or {})
    # Ensure local source is importable.
    pp = str(ROOT)
    e['PYTHONPATH'] = pp + (os.pathsep + e['PYTHONPATH']) if e.get('PYTHONPATH') else pp
    cmd = [sys.executable, '-m', 'hms.cli', *args]
    p = subprocess.run(cmd, cwd=str(cwd or ROOT), env=e, text=True,
                       capture_output=True)
    if check and p.returncode != 0:
        raise AssertionError(f"cmd failed: {cmd}\nstdout={p.stdout}\nstderr={p.stderr}")
    return p


class QfCliTests(unittest.TestCase):
    def test_help_and_version(self):
        p = _run('--help')
        self.assertEqual(p.returncode, 0)
        self.assertIn('qf', p.stdout.lower())
        self.assertIn('new', p.stdout)
        p2 = _run('--version')
        self.assertEqual(p2.returncode, 0)
        self.assertIn('1.1.0', p2.stdout + p2.stderr)

    def test_new_validate_test_starter(self):
        with tempfile.TemporaryDirectory() as td:
            p = _run('new', 'demo', '--dir', td)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            demo = Path(td) / 'demo'
            self.assertTrue((demo / 'qf.project.yaml').is_file())
            self.assertTrue((demo / 'qf' / 'app.yaml').is_file())
            self.assertTrue((demo / 'pages' / 'home_dashboard.yaml').is_file())
            p = _run('validate', cwd=demo)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn('Validation OK', p.stdout)
            p = _run('test', cwd=demo)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn('OK', p.stdout + p.stderr)

    def test_json_output_and_error_paths(self):
        with tempfile.TemporaryDirectory() as td:
            # JSON validate on missing project should fail clearly.
            p = _run('validate', '--json', cwd=td)
            self.assertNotEqual(p.returncode, 0)
            data = json.loads(p.stdout)
            self.assertFalse(data['ok'])
            self.assertTrue(data['errors'])

            # new with bad template
            p = _run('new', 'x', '--template', 'nope', '--dir', td, '--json')
            # argparse exits 2 for bad choice
            self.assertNotEqual(p.returncode, 0)

            # create project then JSON validate
            _run('new', 'demo', '--dir', td, check=True)
            p = _run('validate', '--json', cwd=Path(td) / 'demo')
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            data = json.loads(p.stdout)
            self.assertTrue(data['ok'])
            self.assertIn('checked_files', data)

    def test_new_existing_dir_fails(self):
        with tempfile.TemporaryDirectory() as td:
            demo = Path(td) / 'demo'
            demo.mkdir()
            (demo / 'existing.txt').write_text('x')
            p = _run('new', 'demo', '--dir', td)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn('not empty', (p.stdout + p.stderr).lower())

    def test_warehouse_template(self):
        with tempfile.TemporaryDirectory() as td:
            p = _run('new', 'wh', '--template', 'warehouse_erp', '--dir', td)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            wh = Path(td) / 'wh'
            p = _run('validate', cwd=wh)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            p = _run('test', cwd=wh)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn('OK', p.stdout + p.stderr)


if __name__ == '__main__':
    unittest.main()
