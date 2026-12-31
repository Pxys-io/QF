# QF Integrations: Webhooks, Rate Limits, Connectors (Issue 2.3)

This runtime is declarative-first and generic (no per-screen routes).

## Outbound webhooks

Declare subscriptions in `qf/services/*.yaml` (`webhook_subscriptions:`) or manage
DB records in **Admin > Integrations** (`admin.integrations`).

Example (`qf/services/integrations.yaml`):

```yaml
webhook_subscriptions:
  erp.invoice_paid:
    event: "command.billing.*"      # selector: exact, prefix*, "*", comma list
    url: "https://example.invalid/webhooks/qf"
    secret_ref: "env:QF_WEBHOOK_SECRET"  # env ref; DB secrets are encrypted
    headers:
      X-Source: qf
    payload_template: |
      {"event":"{{ event }}","tenant":"{{ tenant_key }}","payload":{{ payload }}}
    active: true
    tenant_key: default
    retry_max: 5
    timeout_seconds: 10
```

Delivery behavior:
- Triggered from command execution (`command.<name>`) and domain events (`event.<type>`).
- Signed with HMAC-SHA256 over `"<timestamp>.<body>"` when a secret is configured.
  Headers: `X-QF-Signature`, `X-QF-Timestamp`, `X-QF-Event`, `X-QF-Delivery`,
  `X-Idempotency-Key`.
- Retries with exponential backoff; exhausted/blocked deliveries become `dead_letter`.
- SSRF guard blocks private/local targets by default; allow/deny via
  `QF_WEBHOOK_ALLOWLIST`, `QF_WEBHOOK_DENYLIST`, `QF_WEBHOOK_ALLOW_PRIVATE`.
- Delivery log visible in admin; replay via admin action or
  `POST /api/webhooks/deliveries/<id>/replay` (authenticated, manage_system).

## Inbound webhooks

Generic endpoint: `POST /api/webhooks/inbound/<source>` (also `/api/integrations/inbound/<source>`).

Sources are declared in `qf/services/*.yaml` (`inbound_webhooks:`) or connector config.
Each source maps to a QF command and enforces HMAC signature + timestamp tolerance.
Idempotency is enforced by `(source_name, idempotency_key)` (header/payload/deterministic hash).

Example:

```yaml
inbound_webhooks:
  partner.erp:
    command: integrations.noop
    secret_ref: "env:QF_INBOUND_PARTNER_SECRET"
    signature_header: "X-QF-Signature"
    timestamp_header: "X-QF-Timestamp"
    idempotency_header: "X-Idempotency-Key"
    mapping:
      external_id: "$.id"
      message: "$.message"
```

## Rate limiting

Generic middleware (`hms/services/qf_rate_limit.py`) enforces per-route-class limits
for `api`, `auth`, `upload`, `action`.

- Keys include tenant + principal (token/user) + IP.
- 429 responses include `Retry-After` and `X-RateLimit-*` headers.
- Decisions are audited (`rate_limit.rate_limited`).
- Env overrides: `QF_RATELIMIT_{CLASS}_LIMIT`, `QF_RATELIMIT_{CLASS}_WINDOW`
  (CLASS = API|AUTH|UPLOAD|ACTION), and global `QF_RATELIMIT_LIMIT/WINDOW`.

## Connectors

Declarative connector specs live in `qf/services/*.yaml` (`connectors:`) and/or DB
records managed by Admin > Integrations.

Example:

```yaml
connectors:
  erp.http:
    provider: http
    auth_type: bearer
    config:
      base_url: "https://erp.example"
    secret_refs:
      token_ref: "env:ERP_TOKEN"
    request_mapping: {}
    response_mapping: {}
    test_action:
      method: GET
      url: "https://erp.example/health"
      timeout: 5
    active: true
```

Secrets are env-referenced or encrypted at rest and redacted from logs/API responses.
