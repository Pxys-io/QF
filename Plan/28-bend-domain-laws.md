# Plan 28 — Exhaustive Bend domain laws

Status: COMPLETE
Branch: `rewrite`

## Scope

Replace the six ad-hoc Bend laws and the `generic` command fallback with an
exhaustive, strict law suite covering every domain model and every mutating QF
service. Laws are pure Bend under `qf/bend/`; the QF engine maps every command
to an explicit law and refuses writes when Bend is missing or a law fails.

## Law modules (disjoint ownership)

| Module | Domain | Owner |
|--------|--------|-------|
| `qf/bend/laws/common.bend` | IDs, text, ranges, enums, dates/times | lead |
| `qf/bend/laws/clinical.bend` | patient, encounter, appointment, bed/ward/room, vitals, records, nursing, queue, chat, referral, blood, radiology, lab, medication | crew A |
| `qf/bend/laws/finance.bend` | billing, lines, payment, deposit/refund, claims, prior auth, charge rules | crew B |
| `qf/bend/laws/inventory.bend` | medication stock, batches, movements, dispense, administration | crew C |
| `qf/bend/laws/platform.bend` | workflow, forms, meta tables, roles/users, settings, catalogs, menus, widgets | crew D |
| `qf/bend/proofs/*.bend` | executable proof per module | same crew |
| `qf/bend/PROOF.bend` | aggregate proof, prints `PROOF OK` | lead |

## Steps

1. Foundation: `common.bend`, contract, module smoke harness. Verify imports.
2. Fan out four crews, one per domain module + proof (disjoint files).
3. Integrate `hms/services/qf_bend.py`:
   - `COMMAND_LAWS` explicit map for all 83 command services.
   - `law_for` never returns `generic`; unknown command raises.
   - Per-command argument extraction feeding the real law.
   - `validate_command` runs Bend for every command.
4. State-aware guards in `qf_steps`/YAML: keep booking, bed, payment, refund,
   dispense, vitals; add claim, stock adjust, forms, workflow task. Add
   `with_lock` to bed allocation.
5. Tests: `tests/bend_laws.py` (proof, mapping, unsafe payloads per domain,
   concurrency, fail-closed), keep `tests/bend_booking.py` green, add to
   `tests/run_all.sh`.
6. Builder: lock records every law; services page shows law per command.
7. Full suite, commit, push, deploy, verify public `/health`, builder and
   server proof.

## Verification

- `cd qf/bend && bend PROOF.bend` → `PROOF OK`, exit 0.
- `tests/bend_laws.py` and `tests/bend_booking.py` pass.
- `./tests/run_all.sh` → `ALL TESTS PASSED`, exit 0.
- `https://his.pxysio.top/health` → `bend.available=true`.
- Builder services page 200 and lists all 83 commands with laws.
- Public server `bend PROOF.bend` → `PROOF OK`.
