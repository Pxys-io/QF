# Sequences and offline ID generation

QF has a first-class **sequence / ID generator** for business identifiers such as lab accessions, order numbers and offline receipts. Rules are declarative YAML; counters, generated values and idempotency records live in the local SQLite/PostgreSQL database, so generation works **offline** with no network, external service or distributed lock.

## Declaring a rule

Sequences can be declared in any of these places (all merge into one global registry, later declarations win):

- top-level `sequences:` in a page file (`pages/*.yaml`) or shared fragment (`pages/_*.yaml`)
- `qf/sequences.yaml` / `qf/sequences.yml`
- `qf/sequences/*.yaml` files

```yaml
sequences:
  lab_accession:
    format: "LAB-####-####-####"
    description: Lab accession number (random digits)

  food_order:
    format: "ORD-YYYY-MM-DD-{seq:04}"
    reset: daily
    description: Daily food-order sequence

  offline_receipt:
    format: "RCP-{device}-{ulid}"
    device: pharmacy-1
```

### Rule keys

| Key | Meaning |
|---|---|
| `format` | Required format string (max 200 chars). See tokens below. |
| `description` | Optional text shown in the builder. |
| `reset` | Counter reset period: `never` (default), `daily`, `monthly` or `yearly`. |
| `scope` | Counter isolation: literal text (default `global`), `$param` or `{param: branch_id, default: global}`. |
| `device` | Default value for `{device}`; falls back to env `QF_DEVICE_ID`, then `local`. Can also be `{param: key}` / `{env: NAME}`. |
| `permission` | Optional capability checked before allocation (`actor.has(permission)`). |

### Format tokens

| Token | Output |
|---|---|
| `YYYY`, `YY`, `MM`, `DD`, `HH`, `mm`, `ss` (bare or braced e.g. `{YYYY}`) | Local date/time parts of the allocation moment. |
| `####` (each `#` is one digit) or `{rand:4}` / `{rng:4}` | Cryptographically secure random decimal digits. |
| `{hex:8}` | Random lowercase hex characters. |
| `{uuid}` | Random UUIDv4 string. |
| `{ulid}` | Time-sortable 26-character Crockford Base32 ULID. |
| `{device}` | Sanitized device identifier (`device:` / `QF_DEVICE_ID` / `local`). |
| `{seq}`, `{seq:04}`, `{seq:6}`, `{sequence:04}` | Sequential counter (default width 4, range 1–18). Multiple `{seq}` tokens in one format share the same allocated number. |
| `{{` / `}}` | Literal `{` / `}`. |

Notes:
- `####` means **random digits (RNG)**. For sequential suffixes use `{seq:04}`; `ORD-YYYY-MM-DD-{seq:04}` resets daily to `-0001`, `-0002`, ….
- Bare date tokens are replaced wherever they appear; wrap literal braces with `{{`/`}}` if needed.
- Malformed formats (unknown tokens, unclosed braces, bad widths) are rejected when the page/project is validated.

## Using a sequence

### 1. Command field source (recommended for writes)

```yaml
commands:
  food_order.create:
    model: FoodOrder
    fields:
      order_number:
        sequence: food_order
        idempotency_key: '$request_id'    # from the submitted payload
      customer_name: customer_name
    unique: {order_number: order_number}
    unique_error: This order was already submitted.
```

`sequence:` can appear anywhere a field source is accepted (`fields`, `defaults`, `set`, children). Optional keys: `idempotency_key` (also `idempotency`), `scope`, `device`. If `idempotency_key` is omitted, QF uses payload `idempotency_key` / `request_id` if present.

### 2. Step primitive

```yaml
- primitive:
    name: sequence
    key: food_order
    idempotency_key: '$request_id'
    as: order_number
- create:
    model: FoodOrder
    fields: {order_number: '@order_number', customer_name: '$customer_name'}
```

Set `meta: true` to bind the full result dict (`value`, `scope`, `replayed`, `idempotency_key`, `key`) instead of the string value.

### 3. Safe expression helper

```yaml
fields:
  order_number:
    expr: "sequence('food_order', data.get('request_id'))"
```

Signature: `sequence(key, idempotency_key=None, scope=None)`.

### 4. HTTP API

```http
POST /api/sequences/food_order
Authorization: Bearer <token>
Idempotency-Key: request-123

{"branch_id": "B1"}
```

Returns `{ "data": { "key", "value", "scope", "idempotency_key", "replayed" }, "request_id": ... }`. The idempotency key may also be supplied as body `idempotency_key`; `scope` and `device` may be body fields. Other body fields become the payload included in the idempotency fingerprint. Requests with a sequence `permission` are checked against the authenticated actor.

## Idempotency, offline behaviour and concurrency

- **Local/offline:** counters (`qf_sequence_counters`) and every allocation (`qf_sequence_allocations`) are ordinary database rows in the project database. There is no network or external clock/RNG service dependency; the generator works disconnected.
- **Replay-safe:** when an `idempotency_key` is supplied, the first allocation stores the generated value and a SHA-256 fingerprint of `{sequence, scope, format, device, params}`. A retry with the same key and same fingerprint returns the original value with `replayed: true` and does **not** increment the counter — even for random/ULID/UUID formats and even after a process restart/offline reconnect.
- **Conflict:** reusing the same key with a different sequence, scope, format, device or payload raises `QFSequenceConflictError` (HTTP 409 via the API) instead of silently returning a mismatched ID.
- **Atomic counters:** sequential allocation uses an atomic `INSERT … ON CONFLICT DO UPDATE … RETURNING` (SQLite/PostgreSQL) inside a savepoint with the ledger insert; concurrent workers cannot allocate the same number. A failed insert/collision rolls the counter back, so there are no sequence gaps from rolled-back retries.
- **Unique values:** `(sequence_key, scope_key, value)` is unique. Random-only formats retry automatically on collision (up to 8 attempts); a constant format with no random/seq token fails closed.
- **Transaction boundary:** allocation participates in the caller's database transaction. Page actions/commands commit the sequence together with the record. If the transaction rolls back, the counter and idempotency record roll back too. The direct HTTP endpoint commits its own transaction.
- **Device IDs:** set `QF_DEVICE_ID` (or rule `device:`) to include a stable per-device token for multi-device/offline receipts; `{device}` is sanitized to `[A-Za-z0-9._-]`.
- **Scopes and resets:** `scope` isolates counters (e.g. per branch); `reset` adds a period bucket (`|YYYYMMDD`, `|YYYYMM`, `|YYYY`) to the counter scope and date-based formats naturally reflect the same period.
- **Retention:** allocations are kept as the audit/idempotency ledger. Counters and allocations are platform tables in `qf/db/tables/platform.yaml` (`qf_sequence_counters`, `qf_sequence_allocations`, migration `0009-platform-sequences`).

> Scope note: full command-level idempotency (replaying an entire multi-table command) remains tracked in issue #28. This feature makes the **ID/sequence allocation** replay-safe and offline-capable, including persisting retry keys in the local ledger.

## Builder

Page Studio → **Sequences** lists, creates, edits and deletes page-level `sequences:` rules with structured fields (key, format, reset, scope, device, permission, description), advanced YAML and full-YAML mode. Sequences declared in shared fragments and imported project files are global to the app.

## Tests

`tests/qf_sequences.py` covers the format grammar, date/reset/scope handling, idempotent replay and conflict, registry/reload persistence, command/step/expression integration, API endpoint, concurrent workers and the Page Studio sequence editor.
