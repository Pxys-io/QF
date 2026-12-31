#!/usr/bin/env bash
# OncoEngine (QF-only oncology EMR project) launcher.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export QF_APP_DIR="$ROOT/projects/oncoengine/qf"
export QF_DB_DIR="$QF_APP_DIR/db"
export QF_DB_MANIFEST="$QF_DB_DIR/manifest.yaml"
export QF_PAGES_DIR="$ROOT/projects/oncoengine/pages"
export QF_PACKS="${QF_PACKS:-core_platform}"
export QF_SEED_PROFILE="${QF_SEED_PROFILE:-oncology}"
export DATABASE_URL="${DATABASE_URL:-sqlite:///$ROOT/projects/oncoengine/oncoengine.db}"
cd "$ROOT"
if [ "${1:-}" = "serve" ]; then
  shift
  BIND="${BIND:-0.0.0.0:8060}" exec .venv/bin/gunicorn --config gunicorn.conf.py app:app "$@"
fi
exec .venv/bin/python manage.py "$@"
