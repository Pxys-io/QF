# Operations

## Configuration (environment variables)

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | SQLAlchemy URL (`sqlite:///...` default or PostgreSQL) |
| `QF_APP_DIR` | directory containing `app.yaml`, `navigation.yaml`, `db/`, `services/`, `locales/` |
| `QF_DB_DIR`, `QF_DB_MANIFEST` | project database definitions/manifest path |
| `QF_PAGES_DIR` | page directory (os.pathsep/comma separated list overrides) |
| `QF_PACKS` | enabled connector packs, default `core_platform,healthcare` |
| `QF_DEVICE_ID` | device token used by sequence `{device}` tokens (offline multi-device identifiers; default `local`) |
| `QF_AUTO_MIGRATE` | `0` disables startup additive schema sync |
| `QF_DB_VERSION_STRICT` | `1` fails app startup unless `db_version()` is in sync (pending/failed/checksum mismatch) |
| `QF_BEND_REQUIRED` | `0` explicit degraded mode when Bend missing (default fail-closed) |
| `QF_BEND_BIN` / `BEND_HOME` | Bend binary location |
| `QF_PROJECTS_DIR` | builder projects directory |
| `BUILDER_PORT` / `BUILDER_URL` | builder local port / redirect target |
| `QF_SEED_PROFILE` | seed profile name (`warehouse`, `oncology`, etc.) |
| `QF_PACK_ROOT` | root for project pack installs/registry |
| `QF_PACK_SIGNING_KEY` | optional pack verification key |
| `QF_LOCALE` / locale headers/session | locale negotiation fallback |
| `.env` | gitignored local environment; `.env.example` template |

## Database lifecycle

```bash
python manage.py init-db            # create schema (no drop) + sync migrations + seed
python manage.py reset-db           # drop all tables, create schema, sync migrations, seed
python manage.py schema-check       # diff YAML schema vs DB
python manage.py schema-sync        # additive auto-migrate; --destructive for rebuild
python manage.py schema-migrate     # apply declarative migrations (see migration docs)
python manage.py schema-migrate --dry-run
python manage.py schema-migration-status
python manage.py db-version         # current/head/pending/failed/checksum summary
python manage.py schema-migration-new --slug <slug> --description "..."
```

For production upgrades: backup -> `schema-migrate --dry-run` -> `schema-migrate` -> `schema-sync`/schema check -> tests -> restart services. Use `QF_DB_VERSION_STRICT=1` to refuse serving with pending/out-of-sync migrations. See [Database, migrations & versioning](language/database-migrations.md).

## Services / deployment topology

Typical single-host deployment (for production consult nginx/systemd files in `deploy/`):

- Gunicorn runs `app:app` (`gunicorn.conf.py`), bound to `127.0.0.1:5000` behind nginx TLS reverse proxy.
- QF Builder runs separately `app_builder.py` on `127.0.0.1:5001`; nginx `/builder` proxies to it.
- Uploads stored locally (default) or R2 if credentials configured; ensure backup/volume persistence.
- Static files served by Flask/nginx from `static/`.
- Health endpoint: `GET /health` (app checks + Bend status).
- Background/export jobs: see reporting/jobs; for heavy production workloads deploy dedicated worker process (future job subsystem in backlog).

Release steps:

1. Pull/checkout released SHA.
2. Install dependencies (`pip install -r requirements.txt`).
3. Backup DB and uploads (manifest/checksum; see backup tooling/roadmap).
4. `python manage.py schema-migrate --dry-run` then `schema-migrate`.
5. Run targeted tests or full `tests/run_all.sh` on staging/isolated DB.
6. Restart app + builder services; verify `/health`, login, key pages, builder, Bend proof.
7. Rollback: restore previous code + DB backup, or roll back migration snapshot if supported (backups are the primary restore mechanism; destructive migrations require explicit flag).

## Testing

- `tests/run_all.sh` resets isolated SQLite DBs under `/tmp`, runs backend tests in order, Playwright E2E smoke, and link check.
- Individual tests set their own DB paths (e.g. `/tmp/qf-migrations.db`, `/tmp/perm-p3.db`, `/tmp/warehouse-erp-test.db`); never run destructive tests against a live DB.
- New feature checklist:
  1. add targeted tests covering render + action + DB side-effect + permission + regression;
  2. run `python -m py_compile` / relevant test scripts;
  3. run full `TZ=UTC bash tests/run_all.sh`;
  4. run Bend proofs if laws changed (`cd qf/bend && bend PROOF.bend`);
  5. update docs/Plan/16 registry for new language primitives.
- Existing widget/migration/API tests are good examples: `tests/qf_widgets.py`, `tests/qf_db_versioning.py`, `tests/qf_api.py`, `tests/qf_search.py`, `tests/metering.py`.

## Backup and restore

Minimum operational policy (until dedicated backup tooling lands):

- SQLite: use `sqlite3 <db> ".backup '<dest>'"` (not raw copy while WAL active) or ensure app stopped; keep periodic snapshots with checksums.
- Uploads/storage: copy `uploads/` (or configured storage bucket) alongside DB backup.
- Verify restore periodically on an isolated host/DB; keep manifests of migration version/checksum (`db-version` output).
- Never restore an older DB over a newer schema without replaying migrations/backups intentionally.

## Security checklist

- Change default admin credentials; restrict `manage_system` role.
- Use HTTPS/TLS in production; secure session cookies (`SESSION_COOKIE_SECURE`, etc. via reverse proxy/config).
- Keep API tokens/secret settings encrypted (cryptography dependency), never commit `.env`/keys.
- Upload validation: sniff MIME/extensions, size limits, safe `Content-Disposition`; never serve user HTML inline.
- Review permissions (CRUD/rules/field rules) and record scopes for tenant isolation.
- Keep Bend required in production; fail closed if Bend binary unavailable.
- Log/audit sensitive operations; monitor errors/metrics.
- Review dependency versions; run tests after upgrades.
- Do not run tests against production data.

## Observability & troubleshooting

- `/health` returns app status and Bend availability.
- Logs: application logs (`logs/`), gunicorn/nginx; audit/events in `audit_logs` (and `events`).
- `python manage.py db-version` and `schema-migration-status` diagnose DB drift/pending/failed migrations and checksum mismatches.
- Builder **Validate**, **Language**, **Services** and **Migrations** panels expose project validation errors, vocabulary parity and schema status.
- For query/command failures, check permission/rule gates, required/validate messages, Bend law refusal messages, and connector availability (`QF_PACKS`).

## Known limitations / roadmap

See [Platform gap backlog](PLATFORM_GAPS.md) for the FOCUS issue queue (multi-tenancy depth, enterprise auth/API tokens, durable jobs/notifications, transaction/idempotency semantics, full data migration DSL, pack page split/registry, visual workflow/report builders, specialized widgets, ERP primitives, accessibility/security hardening). Current merged features are noted in `docs/language/` and `CHANGELOG`/Kanban history.
