#!/usr/bin/env bash
# Warehouse ERP (QF-only project) launcher.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export QF_APP_DIR="$ROOT/examples/warehouse_erp/qf"
export QF_DB_DIR="$QF_APP_DIR/db"
export QF_DB_MANIFEST="$QF_DB_DIR/manifest.yaml"
export QF_PAGES_DIR="$ROOT/examples/warehouse_erp/pages"
export QF_SERVICES_DIR="$ROOT/qf/services"
export QF_PACKS="${QF_PACKS:-core_platform}"
export QF_SEED_PROFILE="${QF_SEED_PROFILE:-warehouse}"
export DATABASE_URL="${DATABASE_URL:-sqlite:///$ROOT/examples/warehouse_erp/warehouse.db}"
cd "$ROOT"
if [ "${1:-}" = "serve" ]; then
  shift
  BIND="${BIND:-127.0.0.1:5050}" exec .venv/bin/gunicorn --config gunicorn.conf.py app:app "$@"
fi
exec .venv/bin/python manage.py "$@"
