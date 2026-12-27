#!/usr/bin/env bash
# Run the full backend + browser suite against an isolated SQLite database.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${QF_TEST_PYTHON:-$ROOT/.venv/bin/python}"
PORT="${TEST_PORT:-5002}"
DB="$ROOT/instance/test-suite.db"

if [ ! -x "$PY" ]; then
  PY="$(command -v python3 || true)"
fi
if [ -z "$PY" ] || [ ! -x "$PY" ]; then
  echo "Missing Python interpreter (expected $ROOT/.venv/bin/python or python3)." >&2
  exit 1
fi

export DATABASE_URL="sqlite:///$DB"
# SQLite's current_timestamp is UTC. Keep date.today() in tests consistent with
# stored timestamps so the KPI custom-period assertions do not flip at local
# midnight in positive-offset timezones.
export TZ=UTC

echo "== resetting $DB =="
"$PY" "$ROOT/manage.py" reset-db

echo "== resetting permission databases =="
for perm_db in perm-p1 perm-p2 perm-p3 perm-p4; do
  DATABASE_URL="sqlite:////tmp/$perm_db.db" "$PY" "$ROOT/manage.py" reset-db >/dev/null
done

echo "== resetting QF migration databases =="
for qf_db in qf-m1 qf-m2 qf-m3 qf-m4 qf-q1 qf-schema qf-r1; do
  DATABASE_URL="sqlite:////tmp/$qf_db.db" "$PY" "$ROOT/manage.py" reset-db >/dev/null
done

for test in crawl_get post_flows post_flows_extended security navigation dynamic_fields regressions role_access upload_test concurrency codes rcm workflows encounters ux_forms pharmacy radiology deposits billing kpis clinical_ux arrival surgery dialysis equipment housekeeping criticalcare lab_pipeline radiology_reports bloodbank qf_language qf_migration_audit qf_advanced_language catalogs chat profile flow nursing vitals medications beds printing qrokflow qrokflow_pages qrokflow_widgets qf_widgets fmoh_features permissions_clinical permissions_emergency permissions_finance permissions_admin qf_schema qf_purity qf_packs qf_cli qf_module_purity qf_db_registry qf_crud_permissions qf_rules qf_migrations qf_global_queries qf_writes_clinical qf_writes_patient qf_writes_finance qf_writes_admin routes_qf warehouse_erp qf_erp_widgets oncoengine qf_builder builder_standalone qf_builder_parity qf_builder_battle qf_builder_widgets qf_services qf_primitive_purity bend_laws bend_booking bend_warehouse hms_builder_representation admin_qf_pages; do
  echo "== $test =="
  "$PY" "$ROOT/tests/$test.py"
done

echo "== e2e =="
"$PY" "$ROOT/manage.py" reset-db >/dev/null
if curl -sf "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
  echo "Port $PORT is already serving; stop it or set TEST_PORT." >&2
  exit 1
fi
mkdir -p "$ROOT/logs"
BIND="127.0.0.1:$PORT" GUNICORN_RELOAD=0 \
  "$PY" -m gunicorn --config "$ROOT/gunicorn.conf.py" app:app \
  >"$ROOT/logs/test-e2e-server.log" 2>&1 &
SERVER_PID=$!
cleanup() {
  kill "$SERVER_PID" 2>/dev/null || true
  for _ in $(seq 1 20); do
    kill -0 "$SERVER_PID" 2>/dev/null || return 0
    sleep 0.5
  done
  kill -9 "$SERVER_PID" 2>/dev/null || true
}
trap cleanup EXIT
READY=0
for _ in $(seq 1 40); do
  if ! kill -0 "$SERVER_PID" 2>/dev/null; then
    echo "e2e server exited during startup:" >&2
    cat "$ROOT/logs/test-e2e-server.log" >&2
    exit 1
  fi
  if curl -sf "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 1
done
if [ "$READY" -ne 1 ]; then
  echo "e2e server did not become healthy on port $PORT" >&2
  exit 1
fi
HMS_URL="http://127.0.0.1:$PORT" "$PY" "$ROOT/tests/e2e_smoke.py"
HMS_URL="http://127.0.0.1:$PORT" "$PY" "$ROOT/tests/link_check.py"

echo "ALL TESTS PASSED"
