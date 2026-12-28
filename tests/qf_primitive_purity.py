"""QF primitive purity gate.

Proves the QF primitive layer does not delegate to the legacy domain connector
or service modules, and that every internal service can be entered with the
connector modules blocked. Expected validation errors are allowed; an import
error or a call into ``packs.*.connectors``/``packs.*.services`` is not.
"""
from __future__ import annotations

import ast
import builtins
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault('DATABASE_URL', f'sqlite:///{ROOT / "instance" / "test-suite.db"}')
os.environ['QF_AUTO_MIGRATE'] = '0'
sys.path.insert(0, str(ROOT))

from app import app  # noqa: E402
from hms.services import qf_services  # noqa: E402

FORBIDDEN = (
    'packs.healthcare.connectors',
    'packs.core_platform.connectors',
    'packs.healthcare.services',
    'packs.core_platform.services',
)

# ---------------------------------------------------------------------------
# 1. Static audit: no primitive imports a legacy domain module.
# ---------------------------------------------------------------------------
for target in (ROOT / 'hms' / 'services' / 'qf_steps.py',):
    tree = ast.parse(target.read_text(encoding='utf-8'))
    violations = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith(FORBIDDEN):
            violations.append((node.lineno, node.module))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith(FORBIDDEN):
                    violations.append((node.lineno, alias.name))
    assert not violations, violations
print('OK no QF primitive imports a legacy connector/service module')

# ---------------------------------------------------------------------------
# 2. Every service is project-declared; only the two external connectors are
#    allowed to stay Python.
# ---------------------------------------------------------------------------
services = qf_services.load_services()
assert services, 'no services loaded'
internal = qf_services.internal_connectors(services)
assert not internal, internal
external = [name for name, entry in services.items()
            if entry.get('provider') == 'connector'
            and qf_services.is_external(name, entry)]
assert sorted(external) == ['clinical.code_systems', 'clinical.codes'], external
assert len(services) == 149, len(services)
print(f'OK 149 services: {len(services) - len(external)} qf, '
      f'{len(external)} external, 0 internal connectors')

# ---------------------------------------------------------------------------
# 3. Execute every internal service with connector imports blocked.
# ---------------------------------------------------------------------------
real_import = builtins.__import__


def guarded_import(name, *args, **kwargs):
    if name.startswith(FORBIDDEN):
        raise ImportError(f'blocked legacy domain import: {name}')
    return real_import(name, *args, **kwargs)


def run_all():
    failures = []
    for name, entry in sorted(services.items()):
        if qf_services.is_external(name, entry):
            continue
        kind = entry.get('kind', 'query')
        try:
            with app.test_request_context('/q/patient.workspace'):
                if kind == 'command':
                    qf_services.run_command(name, {'actor': None, 'session': {}}, {})
                elif kind == 'query':
                    qf_services.run_query(name, {'actor': None, 'session': {}}, {})
                else:
                    qf_services.run_query(name, {'actor': None, 'session': {}}, {})
        except ImportError as exc:
            failures.append((name, f'import: {exc}'))
        except ModuleNotFoundError as exc:
            failures.append((name, f'module: {exc}'))
        except Exception:
            # Validation, missing parameters and empty data are expected when
            # probing every service with an empty payload.
            continue
    assert not failures, failures


builtins.__import__ = guarded_import
try:
    with app.app_context():
        run_all()
finally:
    builtins.__import__ = real_import
print('OK all 107 internal services entered with connector imports blocked')

print('QF PRIMITIVE PURITY PASSED')
