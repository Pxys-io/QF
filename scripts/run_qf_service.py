"""Execute one project service in the project's own QF runtime.

This runs in a separate process so the standalone builder never mixes the
project's ORM models/database with the builder/admin database.

``projects/<slug>`` is a generated builder import (its ``pages/`` directory is
a copy of the canonical pack-owned pages, not a second source of truth):

    .venv/bin/python scripts/run_qf_service.py \
        --project projects/healthos --name financial.deposit_balance \
        --params '{"patient_id": 1}'
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def project_path(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = (ROOT / 'projects' / value
                if not (ROOT / value).exists() else ROOT / value)
    return path.resolve()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', required=True)
    parser.add_argument('--name', required=True)
    parser.add_argument('--kind', choices=('query', 'command'))
    parser.add_argument('--params', default='{}')
    args = parser.parse_args()

    project = project_path(args.project)
    manifest = project / 'qf' / 'db' / 'manifest.yaml'
    if not manifest.is_file():
        print(json.dumps({'ok': False, 'error': f'{project}: no QF manifest'}))
        return 1
    try:
        import yaml
        loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
        data = yaml.load(manifest.read_text(encoding='utf-8'), Loader=loader) or {}
    except Exception as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}))
        return 1
    names = {'core': 'core_platform', 'healthcare': 'healthcare'}
    packs = ','.join(sorted(names.get(name, name)
                            for name in (data.get('packs') or {'core': {}})))
    os.environ.update({
        'QF_APP_DIR': str(project),
        'QF_DB_DIR': str(project / 'qf' / 'db'),
        'QF_DB_MANIFEST': str(manifest),
        'QF_PAGES_DIR': str(project / 'pages'),
        'QF_SERVICES_DIR': str(project / 'qf' / 'services'),
        'QF_PACKS': packs,
        'QF_AUTO_MIGRATE': '0',
        'DATABASE_URL': f'sqlite:///{project / "app.db"}',
    })
    try:
        params = json.loads(args.params or '{}')
        if not isinstance(params, dict):
            raise ValueError('params must be a JSON object')

        from app import app  # noqa: E402  (must import after env is set)
        from hms.extensions import db
        from hms.services.qf_services import resolve, run_command, run_query

        entry = resolve(args.name, args.kind)
        if entry is None:
            raise ValueError(f'unknown service {args.name!r}')
        kind = entry.get('kind', 'query')
        with app.app_context():
            context = {'actor': None, 'session': {
                'patient_context_id': params.get('patient_id')}}
            if kind == 'command':
                result = run_command(args.name, context, params)
                db.session.commit()
            else:
                result = run_query(args.name, context, params)
        print(json.dumps({'ok': True, 'kind': kind,
                          'provider': entry.get('provider', 'qf'),
                          'result': result}, default=str))
        return 0
    except Exception as exc:
        try:
            from hms.extensions import db
            db.session.rollback()
        except Exception:
            pass
        print(json.dumps({'ok': False, 'error': str(exc)}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
