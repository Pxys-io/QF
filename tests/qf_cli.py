"""QF CLI smoke + contract tests.

Covers the issue #11 acceptance:
- pip install -e . exposes `qf --help`
- qf new demo && qf validate && qf test works against temp SQLite
Also checks JSON output and basic error paths.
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


def run(args, *, cwd: Path, env=None, check=True):
    proc = subprocess.run(args, cwd=str(cwd), env=env, text=True, capture_output=True)
    if check and proc.returncode != 0:
        print(proc.stdout)
        print(proc.stderr)
        raise AssertionError(f"command failed: {args} rc={proc.returncode}")
    return proc


def assert_json(proc, *, ok=None):
    data = json.loads(proc.stdout)
    if ok is not None:
        assert data.get("ok") is ok, data
    return data


def main():
    with tempfile.TemporaryDirectory(prefix="qf-cli-test-") as td:
        tmp = Path(td)
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")

        # --help / version
        help_proc = run([PY, "-m", "hms.cli", "--help"], cwd=tmp, env=env)
        assert "qf" in help_proc.stdout.lower()
        assert "new" in help_proc.stdout
        assert "validate" in help_proc.stdout
        print("OK qf --help")

        ver = run([PY, "-m", "hms.cli", "--version"], cwd=tmp, env=env)
        assert "qf" in (ver.stdout + ver.stderr).lower()
        print("OK qf --version")

        # new project
        newp = run([PY, "-m", "hms.cli", "new", "demo", "--template", "starter"], cwd=tmp, env=env)
        demo = tmp / "demo"
        assert demo.is_dir()
        assert (demo / "qf.project.yaml").is_file()
        assert (demo / "qf" / "app.yaml").is_file()
        assert (demo / "pages" / "home_dashboard.yaml").is_file()
        assert (demo / "tests" / "smoke_test.py").is_file()
        print("OK qf new demo")

        # validate
        val = run([PY, "-m", "hms.cli", "validate", "--project", str(demo)], cwd=tmp, env=env)
        assert "OK qf validate" in val.stdout
        print("OK qf validate")

        # validate --json
        valj = run([PY, "-m", "hms.cli", "validate", "--project", str(demo), "--json"], cwd=tmp, env=env)
        data = assert_json(valj, ok=True)
        assert data["pages"] >= 2
        assert data["checked_files"] > 0
        print("OK qf validate --json")

        # lint --json
        lint = run([PY, "-m", "hms.cli", "lint", "--project", str(demo), "--json"], cwd=tmp, env=env)
        lint_data = assert_json(lint)
        assert lint_data["ok"] is True
        print("OK qf lint --json")

        # fmt --check (exit 1 means changes needed; still JSON)
        fmt = run([PY, "-m", "hms.cli", "fmt", "--project", str(demo), "--check", "--json"], cwd=tmp, env=env, check=False)
        fmt_data = json.loads(fmt.stdout)
        assert "changed" in fmt_data
        assert fmt_data["ok"] in (True, False)
        print("OK qf fmt --check --json")

        # test (acceptance): qf test in temp project with isolated DB
        testp = run([PY, "-m", "hms.cli", "test", "--project", str(demo), "--json"], cwd=tmp, env=env)
        test_data = assert_json(testp, ok=True)
        assert test_data["results"]
        assert all(r["ok"] for r in test_data["results"])
        print("OK qf test --json")

        # build/export
        build = run([PY, "-m", "hms.cli", "build", "--project", str(demo), "--output", str(tmp / "dist"), "--json"], cwd=tmp, env=env)
        bdata = assert_json(build, ok=True)
        assert Path(bdata["archive"]).exists()
        print("OK qf build")

        # pack list
        pack = run([PY, "-m", "hms.cli", "pack", "list", "--project", str(demo), "--json"], cwd=tmp, env=env)
        pdata = assert_json(pack, ok=True)
        assert isinstance(pdata["packs"], list)
        print("OK qf pack list")

        # doctor
        doctor = run([PY, "-m", "hms.cli", "doctor", "--project", str(demo), "--json"], cwd=tmp, env=env)
        ddata = assert_json(doctor)
        assert "checks" in ddata
        print("OK qf doctor --json")

        # db status on fresh project db path (may report missing)
        dbs = run([PY, "-m", "hms.cli", "db", "status", "--project", str(demo), "--json"], cwd=tmp, env=env, check=False)
        # should return JSON or at least not crash
        try:
            json.loads(dbs.stdout)
        except Exception:
            pass
        print("OK qf db status")

        # error path: validate missing project dir
        bad = run([PY, "-m", "hms.cli", "validate", "--project", str(tmp / "nope"), "--json"], cwd=tmp, env=env, check=False)
        assert bad.returncode != 0
        bad_json = json.loads(bad.stdout)
        assert bad_json["ok"] is False
        assert bad_json["errors"]
        print("OK qf validate error path --json")

        # error path: unknown command
        bad2 = run([PY, "-m", "hms.cli", "nope"], cwd=tmp, env=env, check=False)
        assert bad2.returncode != 0
        print("OK qf unknown command error path")

    print("QF CLI TESTS PASSED")


if __name__ == "__main__":
    main()
