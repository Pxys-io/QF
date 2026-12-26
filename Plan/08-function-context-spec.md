# Qrokflow FunctionContext specification

**Status:** proposed contract, version 0.1.0.
**Audience:** workflow runtime authors, function authors, clinical informatics, security reviewers.
**Scope:** the contract between a Qrokflow workflow step and a code-side Python function.

This document defines how a function receives data, reads records, issues commands, commits work, reports errors, emits audit evidence and is tested. It does not define the workflow definition language or the visual editor.

## 1. Purpose

A Qrokflow function is a code-side capability. It runs complex logic that should not live in YAML. The workflow definition calls it by logical key and pinned version.

The function does not receive a database session. It receives a scoped context. The runtime enforces permissions, scope, limits, transactions and audit.

The contract has seven parts:

1. Function package and manifest.
2. Capability declaration.
3. Context object.
4. Read API.
5. Command API.
6. Transaction and error semantics.
7. Audit and test harness.

## 2. Terms

| Term | Meaning |
|---|---|
| Function | A versioned Python package that exposes one entrypoint with typed inputs and outputs. |
| Invocation | One execution of a function for one workflow step attempt. |
| Actor | The authenticated user or service identity that caused the invocation. |
| Scope | The facility, department, patient and encounter boundary of the invocation. |
| Capability | A declared permission to read an entity or field, run a command, emit an event, call a connector or use files. |
| Manifest | The machine-readable contract for a function version. |
| Deferred command | A command queued by the function and executed after it returns. |
| Immediate command | A command executed during the function call in its own transaction. |
| Command receipt | The durable result of a command execution. |
| Preflight | Validation of manifest, actor, scope, capabilities and limits before the function runs. |
| Read DTO | A read-only data object returned by the read API. It is not an ORM object. |
| Service identity | A non-human actor used by scheduled or system workflows. It has explicit capabilities. |

## 3. Design principles

1. **Deny by default.** A function can access only what its manifest declares.
2. **No raw database.** Functions never receive a session, connection or SQL string.
3. **No ambient authority.** The context carries the actor and scope. The function cannot widen either.
4. **One write path.** Commands use the same domain command bus as the workflow runtime.
5. **Atomic by default.** Deferred commands commit with the workflow transition.
6. **Deterministic where possible.** Inject the clock, random source and external connectors.
7. **Audit survives failure.** An invocation record is written even when the transaction rolls back.
8. **Code is reviewed and versioned.** Functions are packages, not database text.
9. **Fail safely.** A function failure routes to retry or manual review. It never continues silently.
10. **Short and focused.** A function is a step, not a hidden workflow engine.

## 4. Architecture

```text
Workflow definition
  function step: triage.assess@1.0.0
        │
        ▼
Runtime preflight
  manifest + actor + scope + limits
        │
        ▼
FunctionContext
  read API ──► scoped query layer ──► core data
  command API ──► command bus ──► domain services ──► core data
        │
        ▼
Function package
  typed input ──► code ──► typed output
        │
        ▼
Commit coordinator
  output + deferred commands + workflow transition + events + audit
```

The runtime is the only component that talks to the database. The function talks to the runtime.

## 5. Function package

A function is a normal Python package. It must contain:

- a typed entrypoint
- a manifest
- tests
- a dependency lock
- an owner and risk classification

Example layout:

```text
qrokflow_functions/triage_assess/
  pyproject.toml
  src/triage_assess/
    __init__.py
    function.py
    models.py
  tests/
    test_function.py
  function.yaml          # generated from the code and build metadata
```

The package exposes an entry point:

```toml
[project.entry-points."qrokflow.functions"]
triage_assess = "triage_assess.function:assess"
```

The entrypoint uses typed models:

```python
from pydantic import BaseModel, Field
from qrokflow import function, FunctionContext


class Input(BaseModel):
    encounter_id: int
    service: str


class Output(BaseModel):
    score: int
    risk: str
    reasons: list[str]


@function(
    key="triage.assess",
    version="1.0.0",
    risk="clinical",
    transaction="deferred",
)
def assess(ctx: FunctionContext, data: Input) -> Output:
    ...
```

The decorator declares identity and defaults. The runtime loads the manifest, not the decorator, in production.

## 6. Capability manifest

The manifest is the contract. The runtime validates it before execution.

```yaml
manifest_version: 1
key: triage.assess
version: 1.0.0
title: Triage assessment
description: Calculates acuity, records it and assigns a service queue.
risk: clinical
owner: clinical-informatics

runtime:
  language: python
  version: "3.12"
  entrypoint: triage_assess.function:assess
  artifact: registry://qrokflow/triage_assess/1.0.0
  artifact_hash: sha256:0000000000000000000000000000000000000000000000000000000000000000

transaction: deferred

limits:
  timeout_seconds: 5
  memory_mb: 256
  max_reads: 20
  max_rows: 200
  max_commands: 10
  max_payload_bytes: 65536

capabilities:
  read:
    - entity: Encounter
      fields: [id, patient_id, department_id, status]
      max_rows: 1
    - entity: VitalSign
      fields: [respiratory_rate, spo2, systolic, pulse, recorded_at]
      max_rows: 50
  commands:
    - name: triage.record_acuity
    - name: queue.assign
  events:
    - name: triage.assessed
  connectors: []
  files: false
```

### 6.1 Manifest rules

1. `key` and `version` identify an immutable function version.
2. `risk` must be one of `pure`, `read`, `write`, `clinical`, `integration` or `system`.
3. `transaction` must be one of `pure`, `read_only`, `deferred` or `immediate`.
4. `capabilities.read` lists entities and fields. Wildcards are not allowed.
5. `capabilities.commands` lists command names. Wildcards are not allowed.
6. `capabilities.events` lists event names the function may emit.
7. `capabilities.connectors` lists allowlisted connector names.
8. `capabilities.files` is a boolean or a scoped file policy.
9. `limits` must be within the platform maximum.
10. A published version is immutable. A capability change requires a new version.

### 6.2 Risk levels

| Risk | Meaning | Minimum review |
|---|---|---|
| `pure` | No reads, commands, events or connectors. | Code review and tests. |
| `read` | Reads scoped data only. | Code review, permission tests and data-scope tests. |
| `write` | Issues commands that change non-clinical data. | Code review, idempotency tests and security review. |
| `clinical` | Issues commands that change clinical data or influence care. | Clinical owner, UAT, version lock and audit review. |
| `integration` | Calls an external connector. | Security review, contract tests and failure-mode tests. |
| `system` | Runs as a service identity. | Security review, explicit capability grant and operational approval. |

## 7. Context object

```python
class FunctionContext(Protocol):
    actor: Actor
    scope: Scope
    instance: WorkflowInstanceRef
    idempotency_key: str
    now: datetime
    read: ReadContext
    commands: CommandContext
    events: EventContext
    connectors: ConnectorContext
    files: FileContext
    logger: Logger

    def require(self, condition: bool, code: str, message: str,
                details: Mapping[str, Any] | None = None) -> None: ...
    def fail(self, code: str, message: str,
             details: Mapping[str, Any] | None = None) -> NoReturn: ...
```

### 7.1 Actor

| Field | Type | Notes |
|---|---|---|
| `id` | integer or string | User or service identity ID. |
| `type` | `user` or `service` | The actor kind. |
| `roles` | list of strings | Effective roles at invocation time. |
| `facility_id` | integer | Active facility. |
| `department_id` | integer or null | Active department. |
| `display_name` | string | For audit and messages. Do not expose sensitive profile fields. |

The function must not receive passwords, tokens, email addresses or authentication secrets.

### 7.2 Scope

| Field | Type | Notes |
|---|---|---|
| `facility_id` | integer | Required. |
| `department_id` | integer or null | Optional unit scope. |
| `patient_id` | integer or null | Present for patient workflows. |
| `encounter_id` | integer or null | Present for encounter workflows. |
| `workflow_instance_id` | string | Correlation ID. |

The runtime injects scope. The function cannot pass a different scope to a read or command.

### 7.3 Workflow instance reference

| Field | Type | Notes |
|---|---|---|
| `instance_id` | string | Workflow instance ID. |
| `definition_key` | string | Workflow definition key. |
| `definition_version` | string | Pinned definition version. |
| `step_key` | string | Current step. |
| `attempt` | integer | Starts at 1. |
| `trace_id` | string | Distributed trace ID. |

### 7.4 Clock and logger

`ctx.now` is an aware UTC datetime. Clinical logic must use it instead of `datetime.now()` or `time.time()`.

`ctx.logger` writes structured, correlated logs. It must redact patient identifiers and clinical free text by default. It must not be used to write audit records.

### 7.5 Assertions and failure helpers

Production code must not use bare `assert` for contract checks. Python removes `assert` statements under optimisation. Use `ctx.require()` for explicit invariants.

```python
ctx.require(encounter["status"] == "active",
            "INVARIANT_FAILED",
            "Encounter must be active before triage",
            {"encounter_id": encounter["id"]})
```

`ctx.require()` raises `InvariantError` when the condition is false. `ctx.fail()` raises a typed `QrokflowError` immediately.

Rules for assertions:

1. `assert` is allowed in tests only.
2. Production checks use `ctx.require()` or a typed exception.
3. A failed assertion must not be caught and ignored.
4. The error code must be stable and documented.
5. The error message must be safe for an operator to read.
6. Details must not contain PHI, secrets or SQL.
7. The runtime also enforces input schema, output schema, command schema and limits. Function assertions do not replace those checks.

## 8. Read API

The read API is a typed, scoped query layer. It is not SQL and it is not an ORM.

```python
class ReadContext(Protocol):
    def one(
        self,
        entity: str,
        *,
        id: int | str | None = None,
        where: Mapping[str, Any] | None = None,
        fields: Sequence[str] | None = None,
    ) -> ReadRecord: ...

    def many(
        self,
        entity: str,
        *,
        where: Mapping[str, Any] | None = None,
        fields: Sequence[str] | None = None,
        order: Sequence[str | tuple[str, str]] | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[ReadRecord]: ...

    def count(
        self,
        entity: str,
        *,
        where: Mapping[str, Any] | None = None,
    ) -> int: ...

    def exists(
        self,
        entity: str,
        *,
        where: Mapping[str, Any] | None = None,
    ) -> bool: ...
```

### 8.1 Read rules

1. The entity must appear in `capabilities.read`.
2. Every requested field must appear in the manifest and pass actor field permissions.
3. The runtime injects facility, department, patient and encounter scope.
4. The runtime applies a row limit. The manifest and platform limit both apply.
5. The runtime returns `ReadRecord` objects, not ORM instances.
6. The read API does not expose lazy relationships.
7. A read cannot request a different actor or scope.
8. A read cannot execute raw SQL or a stored procedure.
9. A read cannot access audit, authentication, secret or migration tables.
10. A read with no matching row raises `NotFoundError` for `one()`.
11. A read with more than one row raises `ConflictError` for `one()`.
12. A read must support optimistic concurrency. If the entity has a version field, `ReadRecord` includes it.

### 8.2 Filters

Supported operators:

| Operator | Example |
|---|---|
| equality | `{"status": "active"}` |
| list membership | `{"status": ["active", "waiting"]}` |
| comparison | `{">=": {"age": 18}}` |
| range | `{"between": {"created_at": [start, end]}}` |
| null check | `{"is_null": "discharged_at"}` |
| text match | `{"like": {"family_name": "Ab%"}}` |
| relation ID | `{"patient_id": 42}` |

The exact query object is defined by the runtime. The function must not build SQL strings.

### 8.3 Read DTO

```python
class ReadRecord(Mapping[str, Any]):
    entity: str
    data: Mapping[str, Any]
    version: int | None
```

`ReadRecord` supports mapping access and attribute access for declared fields. It is immutable.

### 8.4 Read errors

| Condition | Error |
|---|---|
| Entity or field not declared | `CapabilityError` |
| Actor lacks field or row permission | `PermissionDeniedError` |
| No row for `one()` | `NotFoundError` |
| Multiple rows for `one()` | `ConflictError` |
| Row or query limit exceeded | `LimitExceededError` |
| Invalid filter or order | `QueryError` |

## 9. Command API

The command API is the only write path for a function. It uses the same command bus as workflow command steps.

```python
class CommandContext(Protocol):
    def defer(
        self,
        name: str,
        payload: Mapping[str, Any],
        *,
        expected_version: int | None = None,
    ) -> CommandIntent: ...

    def defer_many(
        self,
        commands: Sequence[CommandRequest],
    ) -> list[CommandIntent]: ...

    def run(
        self,
        name: str,
        payload: Mapping[str, Any],
        *,
        expected_version: int | None = None,
    ) -> CommandResult: ...

    def validate(
        self,
        name: str,
        payload: Mapping[str, Any],
    ) -> ValidationResult: ...
```

### 9.1 Command rules

1. The command name must appear in `capabilities.commands`.
2. The actor must have the command permission and the required scope.
3. The command payload is validated against the command input schema before queueing or execution.
4. A deferred command does not receive a database ID when it is queued. It receives a command intent.
5. A function that needs a generated ID must use `run()` or split the work into a workflow command step followed by a function step.
6. A command may declare `idempotent: true`. The runtime attaches the invocation idempotency key.
7. A command may require an `expected_version`. A stale write raises `ConflictError`.
8. Deferred commands execute in declaration order.
9. A command cannot be used to bypass a workflow state transition.
10. A command cannot be used to write to an undeclared table.

### 9.2 Command result

```python
class CommandResult:
    command: str
    receipt_id: str
    data: Mapping[str, Any]
    version: int | None
```

### 9.3 Deferred command intent

```python
class CommandIntent:
    command: str
    payload_hash: str
    idempotency_key: str
```

The intent is not a durable record. The runtime writes the receipt when it executes the command.

### 9.4 Command failure

A deferred command failure rolls back the whole deferred batch, the workflow transition, the function output, the outbox events and the work-transaction audit entries. The invocation, capability-use and failure audit records remain outside that transaction.

An immediate command failure leaves earlier immediate commands committed. The function must treat immediate mode as a partial-failure mode.

### 9.5 Command compensation metadata

Every command that can appear in immediate mode must declare a compensation contract in the command registry.

```yaml
name: queue.assign
permissions: [queue.assign]
idempotent: true
independently_safe: true
compensation:
  command: queue.remove
  input_from_result: [assignment_id]
  timeout_seconds: 5
```

Rules:

1. A deferred command does not need compensation. The transaction rollback reverts it.
2. An immediate command must declare compensation or be explicitly marked `non_compensatable`.
3. A non-compensatable command requires a manual repair procedure.
4. Compensation is a new domain command. It is not a database rollback and it is not a hard delete.
5. Compensation must be idempotent.
6. Compensation runs in reverse execution order.
7. A failed compensation creates a repair-queue item, alerts the owner and records `COMPENSATION_FAILED`.
8. The runtime records the original receipt, compensation receipt and link between them.
9. Clinical records are voided, amended or reversed. They are not deleted.
10. A command cannot declare a compensation that the actor is not allowed to run. The runtime uses a reviewed service identity for compensation and audits it.

## 10. Transaction modes

| Mode | Reads | Commands | Atomicity | Use |
|---|---|---|---|---|
| `pure` | No | No | Not applicable | Pure calculation or transformation. |
| `read_only` | Yes | No | Read snapshot only | Validation, scoring and decision support. |
| `deferred` | Yes | Deferred | All commands, output and workflow transition commit together. | Default for functions with writes. |
| `immediate` | Yes | Immediate | Each command commits separately. | Exceptional create-and-read or independent actions. |

### 10.1 Deferred mode

This is the default.

```text
function executes
  reads data
  computes output
  queues commands
function returns
runtime validates output
runtime opens transaction
  executes commands
  updates workflow instance
  writes output
  writes outbox events
  writes audit
runtime commits
```

If any step fails, the transaction rolls back. The workflow routes to retry or manual review.

### 10.2 Immediate mode

Immediate mode is allowed only when:

- the manifest declares `transaction: immediate`
- every immediate command is marked `independently_safe: true`
- the function has a documented reason
- the risk owner approves the mode

The runtime must warn reviewers that multiple immediate commands are not atomic.

### 10.3 Read-after-write

A deferred function cannot read a record that a deferred command will create. Use one of these patterns:

1. Use `run()` for that command, then read the result.
2. Split the work into a command step followed by a function step.
3. Use a workflow state transition and a later step.

Prefer option 2. It keeps transaction boundaries visible.

### 10.4 Long-running work

A function must not hold a database transaction during a long external call. Use an async connector or a workflow wait step. The function returns an intent, and a later step completes the work.

### 10.5 Failure and rollback semantics

The runtime must treat a function as incomplete until the commit succeeds. Output, workflow state and events are not visible before commit.

| Failure point | Effects already applied | Required behavior |
|---|---|---|
| Preflight rejects | None | Do not execute the function. Record a denied invocation. |
| Input validation fails | None | Do not execute. Record `INPUT_INVALID`. |
| Function raises before any command | None | Roll back the work transaction. Record the error. Route to retry or manual review. |
| Function fails after queueing deferred commands | None | Discard the queued commands. Do not execute them. Roll back. Record the error. |
| Read fails | None | Roll back the work transaction. Route to retry or manual review. |
| Function returns invalid output | None in deferred mode | Roll back. Record `OUTPUT_INVALID`. Alert the owner. |
| Function raises after an immediate command | Earlier immediate commands are committed | Stop. Compensate in reverse order. Record the original and compensation errors. |
| Output is invalid after an immediate command | Earlier immediate commands are committed | Compensate in reverse order. Record `OUTPUT_INVALID` and the compensation result. |
| Deferred command validation fails | None | Roll back. Record `COMMAND_REJECTED`. Route to manual review. |
| Deferred command execution fails | The transaction is open | Roll back all deferred commands, output, workflow transition and outbox events. Record the failure. Route to retry or manual review. |
| Commit fails | The transaction is open | Roll back. Record `COMMIT_FAILED`. Retry if safe. |
| Response is lost after commit | Effects are committed | Retry with the same idempotency key. Reconcile by receipt. Do not duplicate. |
| Immediate command fails | Earlier immediate commands are committed | Stop. Run compensation in reverse order. Record `COMPENSATION_FAILED` if any compensation fails. |
| Connector fails | External effect may be applied | Use the connector idempotency key. Reconcile. Compensate or create a manual repair item. |
| Function timeout | Deferred commands are not executed. Immediate commands may be committed. | Roll back deferred work. Compensate immediate work. Route to manual review. |
| Worker crash | Unknown state | Recovery job reads the effect log and receipts. Resolve to committed or compensated. Never assume success. |
| Audit write fails | Work may be uncommitted | Fail the transaction. Queue the audit record. Alert operations. |
| Event publish fails after commit | Work is committed | Outbox retries. The event consumer is idempotent. Do not roll back clinical work for a notification failure. |

Rules:

1. The workflow instance stays at its previous state until commit.
2. The function output is not persisted until commit.
3. Deferred commands are all-or-nothing.
4. Immediate commands are not all-or-nothing. They require compensation.
5. External effects are never assumed to be reversible. They require idempotency or manual reconciliation.
6. A timeout is not a success. The runtime must inspect receipts and effect state.
7. A crash after commit is recovered through the idempotency key and receipt.
8. Audit for a failed invocation is written outside the work transaction.
9. The runtime must never mark an invocation `succeeded` before commit.
10. The runtime must never delete a receipt or effect-log row to hide a failure.

### 10.6 Snapshots and undo

A snapshot is an audit and consistency record. It is not a full database copy and it is not a time machine.

The runtime captures an `InvocationSnapshot` at the start of the invocation:

| Field | Purpose |
|---|---|
| `snapshot_id` | Unique snapshot ID. |
| `invocation_id` | Link to the invocation. |
| `workflow_instance_id` | Workflow correlation. |
| `workflow_state` | State before the step. |
| `workflow_version` | Optimistic-lock version. |
| `definition_key` and `definition_version` | Pinned workflow version. |
| `step_key` and `attempt` | Step correlation. |
| `input_hash` | Hash of validated input. |
| `read_set` | Entity, record ID and version for each record read. |
| `expected_versions` | Versions used by command preconditions. |
| `output_hash` | Hash of validated output, when available. |
| `command_intents` | Ordered deferred command intents and payload hashes. |
| `created_at` | UTC timestamp. |

The runtime captures an `EffectLog` entry for every non-read effect:

| Field | Purpose |
|---|---|
| `effect_id` | Unique effect ID. |
| `invocation_id` | Parent invocation. |
| `effect_type` | `command`, `connector`, `file` or `event`. |
| `effect_name` | Command, connector, file or event name. |
| `idempotency_key` | Deduplication key. |
| `status` | `pending`, `applied`, `compensated`, `failed`, `uncertain`. |
| `original_receipt_id` | Original command receipt. |
| `compensation_receipt_id` | Compensation receipt, when applied. |
| `snapshot_id` | Related snapshot. |
| `created_at` | UTC timestamp. |

Snapshot rules:

1. The snapshot records versions, not full clinical rows. This limits PHI exposure.
2. The runtime checks the workflow instance version at commit. A mismatch raises `SNAPSHOT_MISMATCH`.
3. A command with `expected_version` checks the record version before execution. A mismatch raises `CONFLICT`.
4. A read-set version mismatch may require a retry or manual review.
5. The snapshot is retained under the audit policy.
6. A full-row snapshot requires explicit approval, encryption and restricted access.
7. A snapshot must not be used to overwrite clinical data silently.
8. Undo is a compensating command with its own audit record.
9. Clinical undo means void, amend or reverse. It never means hard delete.
10. A failed compensation creates a repair-queue item. It does not disappear.

Undo rules by mode:

| Mode | Undo mechanism |
|---|---|
| `pure` | No effect. |
| `read_only` | No effect. |
| `deferred` | Transaction rollback before commit. |
| `immediate` | Reverse-order compensation commands. |
| External connector | Connector idempotency, compensation or manual reconciliation. |
| Event | Outbox retry or a corrective event. Do not delete the original event. |

## 11. Invocation lifecycle

1. Resolve the function key and pinned version.
2. Validate the manifest and artifact hash.
3. Preflight actor, scope, capabilities and limits.
4. Create the invocation record with status `started`.
5. Capture the invocation snapshot and effect-log baseline.
6. Build the context.
7. Execute the function with a timeout and resource limit.
8. Validate the output schema.
9. Validate deferred command payloads.
10. Execute commands according to the transaction mode.
11. Verify the workflow and record versions before commit.
12. Commit output, workflow transition, events and audit.
13. Mark the invocation `succeeded`.
14. On failure, roll back the work transaction.
15. On immediate or external failure, run compensation in reverse order.
16. Record the failure, effect state and recovery action.
17. Route to retry, manual review or repair queue.

The invocation record and snapshot metadata must be written in a separate transaction or audit outbox so they survive a rollback. The effect log must survive a rollback for immediate and external effects.

## 12. Error model

### 12.1 Exception hierarchy

```python
class QrokflowError(Exception):
    code: str
    category: str
    retryable: bool
    details: Mapping[str, Any]
    correlation_id: str

class ValidationError(QrokflowError): ...
class InvariantError(QrokflowError): ...
class CapabilityError(QrokflowError): ...
class PermissionDeniedError(QrokflowError): ...
class NotFoundError(QrokflowError): ...
class ConflictError(QrokflowError): ...
class QueryError(QrokflowError): ...
class LimitExceededError(QrokflowError): ...
class SnapshotError(QrokflowError): ...
class CommitError(QrokflowError): ...
class CompensationError(QrokflowError): ...
class TransientError(QrokflowError): ...
class IntegrationError(QrokflowError): ...
class FatalError(QrokflowError): ...
```

### 12.2 Error fields

| Field | Type | Meaning |
|---|---|---|
| `code` | string | Stable machine-readable code. |
| `message` | string | Safe message for the workflow operator. |
| `category` | string | `validation`, `permission`, `domain`, `infrastructure`, `security` or `fatal`. |
| `retryable` | boolean | Whether the runtime may retry the step. |
| `details` | object | Safe structured details. No PHI by default. |
| `correlation_id` | string | Invocation or trace ID. |

### 12.3 Error codes

| Code | Category | Retry | Workflow action |
|---|---|---|---|
| `INPUT_INVALID` | validation | No | Manual review or correct input. |
| `OUTPUT_INVALID` | validation | No | Manual review and alert. |
| `INVARIANT_FAILED` | validation | No | Manual review and alert. |
| `FUNCTION_CRASHED` | fatal | No | Fail, alert and retain the trace. |
| `CAPABILITY_UNDECLARED` | security | No | Fail and alert. |
| `CAPABILITY_DENIED` | permission | No | Manual review or role change. |
| `NOT_FOUND` | domain | No | Manual review. |
| `CONFLICT` | domain | Conditional | Reload and retry once, then manual review. |
| `QUERY_INVALID` | validation | No | Fail and alert. |
| `LIMIT_EXCEEDED` | security | No | Fail and alert. |
| `COMMAND_REJECTED` | domain | No | Manual review. |
| `SNAPSHOT_MISMATCH` | domain | Conditional | Reload and retry once, then manual review. |
| `COMMIT_CONFLICT` | domain | Conditional | Reload and retry once, then manual review. |
| `COMMIT_FAILED` | infrastructure | Conditional | Retry if safe, then manual review. |
| `COMPENSATION_FAILED` | fatal | No | Repair queue and alert. |
| `EFFECT_UNCERTAIN` | infrastructure | No | Reconcile before any retry. |
| `AUDIT_FAILED` | infrastructure | Conditional | Fail or queue audit, then alert operations. |
| `TRANSIENT` | infrastructure | Yes | Retry with backoff. |
| `INTEGRATION_FAILED` | infrastructure | Conditional | Retry, then manual review. |
| `TIMEOUT` | infrastructure | Conditional | Retry, then manual review. |
| `FATAL` | fatal | No | Fail and alert. |

### 12.4 Error rules

1. A function must not catch and suppress an error without recording it.
2. A function must not catch `BaseException`, `KeyboardInterrupt` or `SystemExit`.
3. An error message must not contain PHI, secrets or SQL.
4. A function must not retry commands internally. The runtime owns retry.
5. A validation error from a command is a domain rejection, not a transient failure.
6. An output schema failure is a contract failure and must alert the function owner.
7. A timeout is not a success. The runtime must inspect effect state before retrying.
8. A crash after commit is recovered through idempotency and receipts.

### 12.5 Error propagation

Errors must propagate upward with their cause chain intact.

```text
function code
  raises QrokflowError
    │
    ▼
FunctionContext
  adds invocation_id and capability context
    │
    ▼
Runtime
  maps to StepFailure
  adds workflow instance, step and attempt
    │
    ▼
Workflow engine
  applies retry, manual-review or fail policy
    │
    ▼
Operator and audit
  safe message and recovery action
```

Rules:

1. A function must raise a `QrokflowError` subclass for expected failures.
2. An unexpected exception is wrapped as `FUNCTION_CRASHED` with the original exception as `__cause__`.
3. The runtime must preserve the cause chain. Do not replace an error with a generic message.
4. The workflow receives a `StepFailure` with:
   - `code`
   - `message`
   - `retryable`
   - `action`
   - `correlation_id`
   - `invocation_id`
5. The operator sees a safe message and the next action. The developer sees the trace in the secure log.
6. A function must not catch an error and return a success-shaped output.
7. A function that catches a command error must either re-raise it or raise a new `QrokflowError` with `raise ... from exc`.
8. A `finally` block must not mask the original error.
9. `BaseException`, `KeyboardInterrupt` and `SystemExit` must not be caught.
10. The runtime must not retry a non-retryable error.
11. The runtime must not retry an `EFFECT_UNCERTAIN` error until reconciliation completes.
12. A failed deferred command must be reported to the workflow even though the function already returned.
13. A failed compensation must be reported as `COMPENSATION_FAILED`, not as the original command error.
14. An audit failure must be visible to operations. It must not be swallowed.
15. A function error must not include PHI, secrets or SQL in its public message.

### 12.6 Assertion and contract checks

Use these layers:

| Layer | Check | Failure |
|---|---|---|
| Manifest | Declared key, version, risk, capabilities and limits | `CAPABILITY_UNDECLARED` or `INPUT_INVALID` |
| Input | Pydantic or typed schema validation | `INPUT_INVALID` |
| Preconditions | Actor, scope, record version and state | `CAPABILITY_DENIED`, `CONFLICT` or `INVARIANT_FAILED` |
| Function invariants | `ctx.require()` | `INVARIANT_FAILED` |
| Command payload | Command schema validation | `COMMAND_REJECTED` |
| Output | Output schema validation | `OUTPUT_INVALID` |
| Commit | Workflow and record version check | `SNAPSHOT_MISMATCH` or `COMMIT_CONFLICT` |
| Post-commit | Effect log and receipt reconciliation | `EFFECT_UNCERTAIN` |

Assertions must be explicit, typed and auditable. A bare Python `assert` is not a production contract.

## 13. Audit

### 13.1 Function invocation

| Field | Type | Notes |
|---|---|---|
| `invocation_id` | string | Primary key. |
| `function_key` | string | Logical function key. |
| `function_version` | string | Pinned version. |
| `artifact_hash` | string | Artifact integrity. |
| `workflow_instance_id` | string | Workflow correlation. |
| `definition_key` | string | Workflow key. |
| `definition_version` | string | Workflow version. |
| `step_key` | string | Step key. |
| `attempt` | integer | Attempt number. |
| `actor_id` | string | User or service ID. |
| `actor_type` | string | `user` or `service`. |
| `facility_id` | integer | Scope. |
| `department_id` | integer | Scope. |
| `patient_id` | integer | Scope, if applicable. |
| `encounter_id` | integer | Scope, if applicable. |
| `idempotency_key` | string | Retry key. |
| `input_hash` | string | Hash of validated input. |
| `output_hash` | string | Hash of validated output. |
| `status` | string | `started`, `succeeded`, `failed`, `rolled_back`. |
| `error_code` | string | Stable code. |
| `duration_ms` | integer | Execution time. |
| `started_at` | timestamp | UTC. |
| `finished_at` | timestamp | UTC. |
| `trace_id` | string | Trace correlation. |

### 13.2 Capability use

| Field | Type | Notes |
|---|---|---|
| `use_id` | string | Primary key. |
| `invocation_id` | string | Parent invocation. |
| `capability_type` | string | `read`, `command`, `event`, `connector` or `file`. |
| `capability_name` | string | Entity, command, event or connector. |
| `fields` | JSON | Declared/used fields for a read. |
| `filter_hash` | string | Hash of filters. |
| `row_count` | integer | Rows returned. |
| `payload_hash` | string | Command or event payload hash. |
| `status` | string | `ok`, `denied`, `failed`. |
| `duration_ms` | integer | Capability time. |
| `created_at` | timestamp | UTC. |

### 13.3 Command receipt

| Field | Type | Notes |
|---|---|---|
| `receipt_id` | string | Primary key. |
| `invocation_id` | string | Parent invocation. |
| `command_name` | string | Command. |
| `idempotency_key` | string | Deduplication. |
| `payload_hash` | string | Input hash. |
| `status` | string | `executed`, `rejected`, `duplicate`. |
| `domain_audit_id` | string | Link to the domain audit record. |
| `result_hash` | string | Output hash. |
| `created_at` | timestamp | UTC. |

### 13.4 Audit rules

1. Audit records must survive a rolled-back work transaction.
2. Audit records must not contain raw PHI unless the audit policy explicitly allows it.
3. Read filters are stored as hashes. The runtime may store normalized filter values for approved audit use.
4. Command payloads are stored as hashes. The domain command writes its own audit record.
5. A denied capability is an audit event.
6. Audit retention is separate from clinical-record retention.
7. Audit readers need a dedicated permission.
8. A failed invocation must record the failure before the workflow retry begins.
9. A retry must link to the previous invocation through the idempotency key.
10. A compensation must record both the original and compensating receipts.

### 13.5 Invocation snapshot and effect log

The runtime must persist these records outside the work transaction when the effect may survive a rollback.

**Invocation snapshot**

| Field | Notes |
|---|---|
| `snapshot_id` | Unique ID. |
| `invocation_id` | Parent invocation. |
| `workflow_instance_id` | Workflow correlation. |
| `workflow_state` | State before the step. |
| `workflow_version` | Optimistic-lock version. |
| `definition_key` | Workflow key. |
| `definition_version` | Pinned workflow version. |
| `step_key` | Step key. |
| `attempt` | Attempt number. |
| `input_hash` | Hash of validated input. |
| `read_set` | JSON list of entity, ID and version read. |
| `expected_versions` | JSON map of record versions used by commands. |
| `output_hash` | Hash of validated output. |
| `command_intents` | JSON list of command names, payload hashes and idempotency keys. |
| `created_at` | UTC timestamp. |

**Effect log**

| Field | Notes |
|---|---|
| `effect_id` | Unique ID. |
| `invocation_id` | Parent invocation. |
| `effect_type` | `command`, `connector`, `file` or `event`. |
| `effect_name` | Command, connector, file or event. |
| `idempotency_key` | Deduplication key. |
| `status` | `pending`, `applied`, `compensated`, `failed`, `uncertain`. |
| `snapshot_id` | Related snapshot. |
| `original_receipt_id` | Original command receipt. |
| `compensation_receipt_id` | Compensation receipt. |
| `created_at` | UTC timestamp. |
| `updated_at` | UTC timestamp. |

**Rules**

1. The snapshot is written before the function starts.
2. The effect log is written before an immediate or external effect executes.
3. The deferred command batch is written in the work transaction.
4. The effect log for immediate and external effects is written outside the work transaction.
5. A crash recovery job reads `pending` and `uncertain` effects and reconciles them.
6. A retry must not create a second effect for the same idempotency key.
7. A compensated effect remains in the log. Do not delete it.
8. A snapshot is not a full clinical-record copy. It stores versions and hashes.
9. A full-row snapshot requires explicit approval, encryption and restricted access.
10. Snapshot and effect-log retention follow the audit policy.

## 14. Limits and security

### 14.1 Limits

| Limit | Default | Hard maximum |
|---|---|---|
| Timeout | 5 seconds | 30 seconds |
| Memory | 256 MB | 1 GB |
| Reads per invocation | 20 | 100 |
| Rows per read | 100 | 1,000 |
| Total rows read | 200 | 10,000 |
| Deferred commands | 10 | 50 |
| Input payload | 64 KB | 256 KB |
| Output payload | 256 KB | 1 MB |
| Log lines | 1,000 | 10,000 |

The platform owner may lower a limit. Raising a hard maximum requires an approved exception.

### 14.2 Security rules

A function **must not**:

- receive a database session, connection or credentials
- receive network access by default
- read environment secrets
- write to the filesystem
- execute raw SQL
- import a module named by workflow YAML
- bypass the context to access a model directly
- call a command that is not declared
- read an entity or field that is not declared
- change its actor or scope
- spawn a subprocess
- disable audit

A function **may**:

- use approved Python libraries inside its runtime
- use typed inputs and outputs
- use the read API
- use the command API
- emit declared events
- call declared connectors
- use scoped file APIs
- use the injected clock and logger

### 14.3 Execution isolation

| Risk | Execution |
|---|---|
| `pure` | In-process is acceptable after review. |
| `read` | In-process is acceptable after review. |
| `write` | In-process or isolated worker, depending on review. |
| `clinical` | Isolated worker or a formally reviewed in-process mode. |
| `integration` | Isolated connector worker. |
| `system` | Isolated worker with a service identity. |

The worker must use the same context contract. It must not receive database credentials. If the worker needs the context APIs, it calls them over an authenticated, scoped channel.

## 15. Versioning

1. Function versions use semantic versioning.
2. A manifest change to inputs, outputs or capabilities requires a version change.
3. A patch version may fix behavior without changing the contract.
4. A minor version may add optional inputs or outputs.
5. A major version may remove or rename inputs, outputs or capabilities.
6. Workflows pin exact versions. `latest` is forbidden.
7. Running instances keep the version they started with.
8. Deprecated versions remain available for existing instances until migration.
9. The registry reports which workflows use each version.
10. A function cannot read a workflow definition version other than its own instance context.

## 16. FakeContext test harness

Every function package must be testable without a database, network or workflow runtime.

### 16.1 Harness API

```python
ctx = FakeContext(
    actor=Actor(id=7, type="user", roles={"nurse"}, facility_id=1, department_id=2),
    scope=Scope(facility_id=1, department_id=2, patient_id=10, encounter_id=99),
    instance=WorkflowInstanceRef(
        instance_id="wf-123",
        definition_key="triage",
        definition_version="2",
        step_key="assess",
        attempt=1,
        trace_id="trace-1",
    ),
    now=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
    reads={
        "Encounter": [{"id": 99, "patient_id": 10, "department_id": 2, "status": "active"}],
        "VitalSign": [{"respiratory_rate": 22, "spo2": 94, "systolic": 100, "pulse": 110, "recorded_at": "..."}],
    },
)
```

### 16.2 Test example

```python
def test_assess_records_acuity_and_queue():
    ctx = make_context()
    result = assess(ctx, Input(encounter_id=99, service="opd"))

    assert result.score == 6
    assert result.risk == "high"
    assert ctx.commands.deferred == [
        CommandCall(
            name="triage.record_acuity",
            payload={"encounter_id": 99, "score": 6, "risk": "high"},
        ),
        CommandCall(
            name="queue.assign",
            payload={"encounter_id": 99, "service": "opd"},
        ),
    ]
```

### 16.3 Required contract tests

1. A declared read returns the seeded record.
2. An undeclared read raises `CapabilityError`.
3. A denied field raises `PermissionDeniedError`.
4. A read outside scope raises `PermissionDeniedError`.
5. A declared command records a deferred call.
6. An undeclared command raises `CapabilityError`.
7. A denied command raises `PermissionDeniedError`.
8. A deferred command failure rolls back the batch.
9. A repeated invocation with the same idempotency key does not duplicate commands.
10. An invalid output raises `ValidationError`.
11. A timeout raises `TimeoutError` and routes to retry.
12. The injected clock is used. Direct wall-clock access is not testable.
13. The logger redacts PHI.
14. A function cannot access `ctx.db`, `ctx.sql`, `ctx.http` or `ctx.secrets`.
15. A function cannot exceed read, row, command or payload limits.

### 16.4 Fault injection

`FakeCommandBus` supports:

- `fail_next(name, error)`
- `deny_next(name, error)`
- `duplicate_next(name)`
- `delay_next(name, milliseconds)`
- `receipts` for assertions

`FakeReadContext` supports:

- `deny_entity(entity)`
- `deny_field(entity, field)`
- `raise_next(entity, error)`
- `row_limit(entity, limit)`

### 16.5 Golden cases

Each clinical function should include golden cases with:

- input fixture
- expected output
- expected commands
- expected audit summary
- owner approval reference

### 16.6 Failure and undo tests

Every function test suite must include the failure matrix.

| Test | Setup | Expected result |
|---|---|---|
| Preflight denied | Actor lacks a declared command | Function does not execute. No effects. `CAPABILITY_DENIED` recorded. |
| Input invalid | Missing or invalid input | No execution. `INPUT_INVALID`. |
| Unexpected exception | Function raises `ValueError` | Wrapped as `FUNCTION_CRASHED` with the cause chain. No effects. |
| Invariant fails | `ctx.require()` receives false | `INVARIANT_FAILED`. No effects. |
| Invariant fails after deferred commands are queued | Function queues commands, then `ctx.require()` fails | No command executes. No output. `INVARIANT_FAILED`. |
| Read fails | Fake read raises `TransientError` | No effects. Retry policy applied. |
| Output invalid | Function returns wrong shape | No effects. `OUTPUT_INVALID`. Alert owner. |
| Deferred command rejected | Command validation fails | No effects. `COMMAND_REJECTED`. |
| Deferred command fails | Command bus raises | Transaction rolls back. No output, no event, no partial command. Receipt and invocation record remain. |
| Commit conflict | Workflow or record version changed | `SNAPSHOT_MISMATCH` or `COMMIT_CONFLICT`. No effects. Retry or manual review. |
| Timeout with deferred work | Function exceeds timeout | No deferred command executes. No output. |
| Timeout with immediate work | Function exceeds timeout after one immediate command | Earlier command is compensated. `EFFECT_UNCERTAIN` if compensation cannot complete. |
| Immediate command failure | Second immediate command fails | First command is compensated in reverse order. |
| Compensation fails | Compensation command raises | `COMPENSATION_FAILED`. Repair-queue item created. Original effect remains. |
| Lost response after commit | Runtime raises after commit | Retry with the same idempotency key returns the existing receipt. No duplicate effect. |
| Audit failure | Audit store unavailable | Work transaction fails or audit is queued according to policy. Operations is alerted. |
| Event failure | Outbox publish fails | Clinical work remains committed. Outbox retries. Event is not lost. |
| Worker crash | Worker dies after effect | Recovery job marks effect `uncertain`, reconciles, then commits or compensates. |
| Retry after crash | Same idempotency key | No duplicate command. Existing receipt is reused. |
| Snapshot mismatch | Read-set version changed before commit | No effects. `SNAPSHOT_MISMATCH`. Retry with fresh read. |

Assertions in tests may use Python `assert`. The function under test must use `ctx.require()` for production invariants.

## 17. Acceptance criteria for this contract

The contract is implemented when:

1. A function package can declare a manifest and be discovered by entry point.
2. Preflight rejects undeclared or unauthorized capabilities before execution.
3. The read API enforces entity, field, scope, row and query limits.
4. The command API enforces declaration, permission, validation and idempotency.
5. Deferred commands commit atomically with the workflow transition.
6. Immediate commands are restricted and visibly marked as non-atomic.
7. Errors map to the documented workflow actions.
8. Invocation and capability audit records survive rollback.
9. A FakeContext can test reads, commands, errors, limits and idempotency without a database.
10. A function cannot access a raw database, network, filesystem or secrets through the context.
11. Function versions are immutable and workflow-pinned.
12. A clinical function cannot publish without a clinical owner and golden cases.
13. A deferred failure leaves no output, workflow transition, event or partial command.
14. An immediate failure triggers reverse-order compensation.
15. A failed compensation creates a repair-queue item and never disappears.
16. The snapshot detects a workflow or record version mismatch before commit.
17. A retry after commit or crash does not duplicate an effect.
18. A timeout or worker crash leaves an `uncertain` effect state until reconciliation completes.
19. The function error chain, invocation ID and workflow step are preserved for investigation.
20. The failure matrix has automated tests for every row.

## 18. Open decisions

| Decision | Why it matters | Owner |
|---|---|---|
| In-process versus isolated worker for each risk level | Affects latency, safety and operations. | Architecture/security |
| Default and hard limits | Affects usability and abuse resistance. | Platform owner |
| Whether `run()` is available in v1 | Immediate mode breaks atomicity. | Architecture/clinical safety |
| Whether capability-bearing functions may call other capability functions | Complicates audit and transactions. | Architecture |
| Connector scope in v1 | External integrations add egress and secret risk. | Integration owner |
| PHI policy for audit filters and logs | Affects privacy and investigation quality. | Data protection/clinical governance |
| Multi-facility capability overrides | Affects scope and versioning. | Product/architecture |
| Whether system identities can use actor-scoped reads | Affects scheduled workflows. | Security |
| Who owns compensation commands and repair queues | Failed immediate effects need a manual recovery owner. | Clinical operations/platform |
| Snapshot retention and full-row policy | Affects privacy, storage and investigation quality. | Data protection/architecture |
| Whether immediate mode ships at all in v1 | Deferred mode is safer and simpler. | Architecture/clinical safety |
| How long an `uncertain` effect may remain unresolved | Affects patient safety and reconciliation. | Clinical operations |

## 19. Appendix A — manifest fields

| Field | Required | Type | Notes |
|---|---|---|---|
| `manifest_version` | Yes | integer | Starts at 1. |
| `key` | Yes | string | Stable logical key. |
| `version` | Yes | string | Semantic version. |
| `title` | Yes | string | Human label. |
| `description` | No | string | Purpose and limits. |
| `risk` | Yes | enum | `pure`, `read`, `write`, `clinical`, `integration`, `system`. |
| `owner` | Yes | string | Team or role. |
| `runtime.language` | Yes | string | `python`. |
| `runtime.version` | Yes | string | Pinned runtime. |
| `runtime.entrypoint` | Yes | string | Module and attribute. |
| `runtime.artifact` | Yes | string | Registry URI. |
| `runtime.artifact_hash` | Yes | string | Integrity hash. |
| `transaction` | Yes | enum | `pure`, `read_only`, `deferred`, `immediate`. |
| `limits.timeout_seconds` | Yes | integer | Execution timeout. |
| `limits.memory_mb` | Yes | integer | Worker memory. |
| `limits.max_reads` | Yes | integer | Read calls. |
| `limits.max_rows` | Yes | integer | Total rows. |
| `limits.max_commands` | Yes | integer | Deferred and immediate commands. |
| `limits.max_payload_bytes` | Yes | integer | Input and output size. |
| `capabilities.read` | No | list | Entity and field grants. |
| `capabilities.commands` | No | list | Command grants. |
| `capabilities.events` | No | list | Event grants. |
| `capabilities.connectors` | No | list | Connector grants. |
| `capabilities.files` | No | boolean or object | File policy. |

## 20. Appendix B — Python protocols

```python
from datetime import datetime
from typing import Any, Mapping, Protocol, Sequence


class ReadRecord(Mapping[str, Any], Protocol):
    entity: str
    data: Mapping[str, Any]
    version: int | None


class ReadContext(Protocol):
    def one(self, entity: str, *, id: int | str | None = None,
            where: Mapping[str, Any] | None = None,
            fields: Sequence[str] | None = None) -> ReadRecord: ...

    def many(self, entity: str, *, where: Mapping[str, Any] | None = None,
             fields: Sequence[str] | None = None,
             order: Sequence[str | tuple[str, str]] | None = None,
             limit: int = 100, offset: int = 0) -> list[ReadRecord]: ...

    def count(self, entity: str, *, where: Mapping[str, Any] | None = None) -> int: ...

    def exists(self, entity: str, *, where: Mapping[str, Any] | None = None) -> bool: ...


class CommandContext(Protocol):
    def defer(self, name: str, payload: Mapping[str, Any],
              *, expected_version: int | None = None) -> "CommandIntent": ...

    def defer_many(self, commands: Sequence["CommandRequest"]) -> list["CommandIntent"]: ...

    def run(self, name: str, payload: Mapping[str, Any],
            *, expected_version: int | None = None) -> "CommandResult": ...

    def validate(self, name: str, payload: Mapping[str, Any]) -> "ValidationResult": ...
```

## 21. Appendix C — audit table names

Proposed physical tables:

- `qrokflow_function_invocations`
- `qrokflow_capability_uses`
- `qrokflow_command_receipts`
- `qrokflow_function_versions`
- `qrokflow_function_dependencies`
- `qrokflow_invocation_snapshots`
- `qrokflow_effect_log`
- `qrokflow_compensations`
- `qrokflow_repair_queue`

The exact schema belongs to the Qrokflow data model. These names establish the audit and recovery contract.

## 22. Appendix D — example manifest with an isolated worker

```yaml
manifest_version: 1
key: clinical.egfr
version: 1.1.0
title: Estimated glomerular filtration rate
risk: clinical
owner: renal-service
runtime:
  language: python
  version: "3.12"
  entrypoint: clinical_egfr.function:calculate
  artifact: registry://qrokflow/clinical_egfr/1.1.0
  artifact_hash: sha256:0000000000000000000000000000000000000000000000000000000000000000
  isolation: worker
  worker_image: registry://qrokflow/runtime-python312-renal@sha256:0000000000000000000000000000000000000000000000000000000000000000
transaction: read_only
limits:
  timeout_seconds: 3
  memory_mb: 256
  max_reads: 0
  max_rows: 0
  max_commands: 0
  max_payload_bytes: 16384
capabilities:
  read: []
  commands: []
  events: []
  connectors: []
  files: false
```

This function receives typed inputs and returns typed outputs. It has no data access. It still runs in a worker because it carries clinical risk and a pinned dependency image.
