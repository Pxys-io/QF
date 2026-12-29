# Tenant metering, quotas and billing hooks (P1.26)

Local-first usage metering for QF. No external billing/SaaS dependency.

## What is recorded

`hms/services/qf_metering.py` records `UsageEvent` rows and rolls up
`UsageCounter` buckets (`day` and `month`) per tenant/metric. Metrics:

- `api_requests` — page renders and generic API/export requests
- `query_calls` — `/q/api/query/<name>` reads
- `action_calls` — Qrokflow page actions
- `rows_created` — declarative QF row creates
- `upload_bytes` — upload size (enforced before storage)
- `jobs` — workflow/job starts
- `reports` — CSV/export generation
- `emails` — reserved metric for email dispatch hooks
- `active_users` — derived as distinct actors in the bucket (not incremented)

## Plans and limits

Declarative config lives in `qf/plans.yaml` (or `app.yaml` `plans:`/`metering:`).
Each limit supports `hard`, `soft`, `period` (`day`/`month`/total), `overage`
(`deny`/`warn`/`allow`) and optional HTTP `code` (402/429).

Tenants resolve to `UsagePlanAssignment.plan_key`; unassigned tenants use
`metering.default_plan` (default plan ships as warn-only so single-tenant
behavior is unaffected). Set `QF_METERING=0` to disable recording.

## Enforcement

- Hard quota denials raise `QuotaExceededError` (a `WorkflowError`) with a
  structured envelope (`error.code=QUOTA_EXCEEDED`).
- Page actions flash the error and roll back the action.
- API/upload/export endpoints return JSON 402/429 with the same envelope.
- Denials are audited as `UsageEvent.status='denied'`.

## Admin UI

Qrokflow page `admin.metering` (`qf` page, permission `manage_system`) shows
usage vs limits, counters, raw events, plan assignments and billing records.
Exports use the generic QF export endpoint.

## Billing adapters

Pluggable local adapters:

- `manual` (default) — offline/manual invoice record, no network.
- `webhook` — optional HTTP POST JSON hook (std-lib), best-effort; failures are
  stored on the billing record and never crash serving.

`generate_billing_record()` prices the monthly summary from `billing.rates`.

## Tests

```bash
.venv/bin/python tests/metering.py
```

The test uses an isolated `/tmp` SQLite DB and covers recording/counters,
rollover, tenant isolation, reconciliation, active users, soft/hard enforcement,
HTTP denial envelopes, action/upload/query/report hooks, CSV/JSON export,
manual/webhook adapters, and missing-table/QF_METERING=0 degradation.
