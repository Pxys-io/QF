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
    if env:
        e.update(env)
    r = subprocess.run([sys.executable, '-m', 'hms.cli', *args], cwd=cwd, env=e,
                       capture_output=True, text=True)
    if check and r.returncode != 0:
        raise AssertionError(f"cmd failed: {args}\nstdout={r.stdout}\nstderr={r.stderr}")
    return r


class QFCliTest(unittest.TestCase):
    def test_help_and_version(self):
        r = _run('--help')
        self.assertEqual(r.returncode, 0)
        self.assertIn('qf', r.stdout.lower())
        r = _run('--version')
        self.assertEqual(r.returncode, 0)
        self.assertIn('1.1.0', r.stdout + r.stderr)

    def test_new_validate_test_flow(self):
        with tempfile.TemporaryDirectory() as td:
            demo = Path(td) / 'demo'
            r = _run('new', 'demo', cwd=td)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(demo.exists())
            self.assertTrue((demo / 'qf.project.yaml').is_file())
            # validate
            r = _run('validate', str(demo))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn('ok', r.stdout.lower())
            # test (isolated sqlite)
            r = _run('test', str(demo), env={'QF_TEST_DB': str(Path(td) / 'test.db')})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn('OK', r.stdout + r.stderr)

    def test_json_output(self):
        with tempfile.TemporaryDirectory() as td:
            r = _run('new', 'demo', '--json', cwd=td)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            data = json.loads(r.stdout)
            self.assertTrue(data['ok'])
            self.assertEqual(data['template'], 'starter')

            r = _run('validate', str(Path(td) / 'demo'), '--json')
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            data = json.loads(r.stdout)
            self.assertTrue(data['ok'])
            self.assertIn('files_checked', data)

            r = _run('doctor', str(Path(td) / 'demo'), '--json')
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            data = json.loads(r.stdout)
            self.assertIn('checks', data)

    def test_error_paths(self):
        with tempfile.TemporaryDirectory() as td:
            # validate non-project
            r = _run('validate', str(Path(td) / 'nope'))
            self.assertNotEqual(r.returncode, 0)
            # new into existing non-empty dir
            d = Path(td) / 'exists'
            d.mkdir()
            (d / 'x.txt').write_text('x')
            r = _run('new', 'exists', str(d))
            self.assertNotEqual(r.returncode, 0)
            # bad pack action
            r = _run('pack', 'install')
            self.assertNotEqual(r.returncode, 0)

    def test_doctor_outside_project(self):
        with tempfile.TemporaryDirectory() as td:
            r = _run('doctor', td, '--json')
            # may warn but should not crash
            self.assertIn(r.returncode, (0, 1))
            data = json.loads(r.stdout)
            self.assertIn('checks', data)


if __name__ == '__main__':
    unittest.main()
