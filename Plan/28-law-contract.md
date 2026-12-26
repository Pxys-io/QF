# Plan 28 — Bend law contract

All law modules are pure Bend, live under `qf/bend/laws/`, and import the shared
helpers:

```bend
import ./common.bend as C
```

Proof modules live under `qf/bend/proofs/`, import their law module plus
`Base`, and expose exactly:

```bend
def proof() -> Bool:
  checks : List<Bool> = [ ... ]
  List.all(&1, Bool, b => b, checks)
```

`PROOF.bend` aggregates every `proof()` and prints `PROOF OK`.

## Hard Bend rules

- No `if`; use `match` on a parameter/bound variable. `match` cannot head a
  term inside `do`; put it outside.
- Prefix a parameter with `+` whenever it is used more than once (affine).
- Use `U32.is_eq/is_lt/is_le/is_gt/is_ge`, `Bool.and/or/not`,
  `List.all(&1, Bool, b => b, checks)`.
- `U32` has no negatives; encode sign separately (`Bool` or a kind code).
- Use `(a * b : U32)`, `(a + b : U32)`, `(a - b : U32)` with type ascription
  where the solver needs it. Never subtract unless the law already proved
  `a >= b`.
- String length: `String.length(value)` returns U32. Text is nonempty via
  `C.text_ok(value)`.
- Keep functions total: no partial matches without a default case.

## Signatures (must match exactly)

All identifiers are entities: `C.id_ok` is `> 0`. Enum codes are 0-based and
inclusive. `Bool` flags are passed as `True{}`/`False{}`.

### `laws/clinical.bend` (crew A)

```bend
type Booking is Data:
  Booking{doctor: U32, start: U32, duration: U32}

def overlaps(a: Booking, b: Booking) -> Bool
def valid(booking: Booking) -> Bool
def booking_valid(doctor: U32, start: U32, +duration: U32) -> Bool
def bed_status_ok(status: U32) -> Bool                 # 0..3
def bed_free(+status: U32, same_patient: Bool) -> Bool # same contract as today
def vitals_ok(+systolic: U32, +diastolic: U32, +pulse: U32,
              +temperature_x10: U32, +spo2: U32) -> Bool
def patient_ok(patient_id: U32, +name_len: U32, age: U32,
               gender_code: U32, identifier_len: U32) -> Bool
def patient_update_ok(patient_id: U32, +name_len: U32, age: U32) -> Bool
def patient_context_ok(patient_id: U32, has_actor: Bool) -> Bool
def patient_clear_ok(cleared: Bool) -> Bool
def merge_ok(target: U32, duplicate: U32) -> Bool      # both ids, distinct
def encounter_ok(patient_id: U32, type_code: U32, status_code: U32) -> Bool
def encounter_status_ok(status: U32) -> Bool           # 0..6
def appointment_status_ok(status: U32) -> Bool         # 0..5
def ward_ok(capacity: U32, occupied: U32) -> Bool
def room_ok(ward_id: U32, capacity: U32) -> Bool
def record_ok(encounter_id: U32, diagnosis_count: U32,
              medication_count: U32) -> Bool
def nursing_ok(patient_id: U32, priority_code: U32,
               status_code: U32) -> Bool
def queue_ok(patient_id: U32, priority_code: U32, status_code: U32) -> Bool
def chat_ok(room_id: U32, +body_len: U32) -> Bool
def referral_ok(patient_id: U32, direction_code: U32,
                +reason_len: U32) -> Bool
def blood_ok(patient_id: U32, units: U32, blood_type_code: U32) -> Bool
def radiology_ok(patient_id: U32, +exam_len: U32, urgency_code: U32) -> Bool
def lab_ok(patient_id: U32, +test_len: U32, urgency_code: U32) -> Bool
def result_view_ok(patient_id: U32, result_id: U32) -> Bool
def medication_ok(medication_id: U32, quantity: U32,
                  duration_days: U32) -> Bool
def profile_ok(patient_id: U32, category_code: U32,
               +value_len: U32) -> Bool
def leave_ok(doctor_id: U32, start: U32, +duration: U32) -> Bool
```

Bounds: age 0..130, gender 0..3, encounter type 0..4, encounter status 0..6,
appointment status 0..5, priority 0..3, nursing status 0..4, queue status 0..4,
referral direction 0..2, blood type 0..7, urgency 0..3, record counts 0..100,
medication quantity 1..1000, duration 0..365, chat body 1..4000,
profile category 0..9. `leave_ok` reuses `booking_valid` and requires the
duration to be 1..1440.

### `laws/finance.bend` (crew B)

```bend
def payment_ok(+amount: U32, +total: U32, +paid: U32) -> Bool
def refund_ok(+amount: U32, +balance: U32) -> Bool
def deposit_ok(amount: U32, balance: U32) -> Bool
def invoice_ok(total: U32, paid: U32, line_count: U32,
               sum_lines: U32) -> Bool
def invoice_line_ok(quantity: U32, unit_price: U32, total: U32) -> Bool
def claim_ok(total: U32, sum_lines: U32, approved: U32) -> Bool
def claim_line_ok(quantity: U32, unit_price: U32, total: U32) -> Bool
def claim_response_ok(approved: U32, total: U32, status_code: U32) -> Bool
def claim_transition_ok(from_code: U32, to_code: U32) -> Bool
def prior_auth_ok(amount: U32, status_code: U32) -> Bool
def charge_ok(amount: U32, quantity: U32) -> Bool
def payer_ok(+name_len: U32) -> Bool
```

Rules: `payment_ok` positive, `paid <= total`, `amount <= total - paid`.
`refund_ok` positive and `<= balance`. `deposit_ok` positive and `<= balance`.
`invoice_ok`: `paid <= total`, `sum_lines == total`, and `line_count > 0`
whenever `total > 0`; zero total must have zero lines. `invoice_line_ok`:
`quantity > 0`, `unit_price > 0`, `total == quantity * unit_price`.
`claim_ok`: `sum_lines == total`, `approved <= total`. `claim_line_ok` same as
invoice line. `claim_response_ok`: `approved <= total`, status 0..6.
`claim_transition_ok` uses claim status enum: 0 draft, 1 ready, 2 submitted,
3 denied, 4 paid, 5 hold, 6 void. Allowed: draft→ready/hold/void,
ready→submitted/hold/void, submitted→paid/denied/hold, denied→submitted/void,
hold→ready/submitted/void. Everything else false.
`prior_auth_ok`: amount nonnegative, status 0..4. `charge_ok`: amount
nonnegative, quantity 1..1000. `payer_ok`: name nonempty.

### `laws/inventory.bend` (crew C)

```bend
def dispense_ok(+quantity: U32, remaining: U32, stock: U32) -> Bool
def stock_ok(quantity: U32) -> Bool                    # always true (compat)
def batch_ok(quantity: U32, expiry_year: U32,
             current_year: U32, reorder_level: U32) -> Bool
def movement_ok(quantity: U32, resulting_stock: U32,
                kind_code: U32) -> Bool
def dispense_status_ok(status_code: U32, dispensed: U32,
                       ordered: U32) -> Bool
def administration_ok(dose: U32, ordered: U32, status_code: U32) -> Bool
def medication_stock_ok(stock: U32, reorder_level: U32) -> Bool
def prescription_ok(quantity: U32, duration_days: U32) -> Bool
```

Rules: `dispense_ok` quantity > 0, `quantity <= remaining`,
`quantity <= stock`. `batch_ok`: expiry_year >= current_year (expiry must not
be in the past), reorder_level <= 1_000_000. `movement_ok`: quantity > 0,
kind 0..3 (receive, dispense, adjust, transfer), resulting_stock is already
nonnegative (the law is the explicit post-condition). `dispense_status_ok`:
status 0..4 (pending, prepared, partial, dispensed, unavailable),
`dispensed <= ordered`. `administration_ok`: dose > 0, `dose <= ordered`,
status 0..3 (given, held, refused, missed). `medication_stock_ok`: stock
nonnegative and reorder_level <= stock + 1_000_000 (no negative). Actually
keep it simple: `reorder_level <= 1_000_000`. `prescription_ok`: quantity
1..1000, duration 0..365.

### `laws/platform.bend` (crew D)

```bend
def workflow_ok(definition_id: U32, version: U32, step_count: U32) -> Bool
def workflow_task_ok(status_code: U32) -> Bool          # 0..4
def workflow_transition_ok(from_code: U32, to_code: U32) -> Bool
def form_ok(field_count: U32, required_count: U32,
            provided_count: U32) -> Bool
def form_field_ok(type_code: U32, +label_len: U32, required: Bool) -> Bool
def form_submission_ok(template_id: U32, value_count: U32,
                       required_count: U32) -> Bool
def meta_table_ok(+name_len: U32, field_count: U32) -> Bool
def meta_field_ok(+name_len: U32, type_code: U32) -> Bool
def meta_record_ok(table_id: U32, value_count: U32) -> Bool
def role_ok(+name_len: U32, permission_count: U32) -> Bool
def user_ok(user_id: U32, +username_len: U32, role_count: U32) -> Bool
def setting_ok(+key_len: U32, value_len: U32) -> Bool
def catalog_ok(+key_len: U32, item_count: U32) -> Bool
def menu_ok(+label_len: U32, order: U32) -> Bool
def module_ok(+name_len: U32) -> Bool
def widget_ok(+name_len: U32, kind_code: U32) -> Bool
def schema_name_ok(snake_case: Bool, +name_len: U32) -> Bool
```

Rules: workflow definition/version/step_count all > 0. Task status 0..4
(pending, in_progress, completed, cancelled, skipped). Workflow task
transitions: 0→1/3, 1→2/3, 2→2, 3→3, 4→4; others false. `form_ok`:
`field_count > 0`, `required_count <= provided_count <= field_count`.
`form_field_ok`: type 0..12, label nonempty; required is accepted either way
(it is part of the signature and proof). `form_submission_ok`: template > 0,
`value_count >= required_count`. `meta_table_ok`: name nonempty, field_count
0..200. `meta_field_ok`: name nonempty, type 0..12. `meta_record_ok`:
table > 0. `role_ok`: name nonempty. `user_ok`: id > 0, username nonempty,
role_count >= 1. `setting_ok`: key nonempty. `catalog_ok`: key nonempty,
items 0..10000. `menu_ok`: label nonempty, order 0..10000. `module_ok`: name
nonempty. `widget_ok`: name nonempty, kind 0..5. `schema_name_ok`:
snake_case true and name nonempty.

## Proof requirements

Each `proofs/<domain>.bend` must include, at minimum:

- one accepted and one refused case for every bound in every signature;
- the exact rejection cases that the runtime tests rely on;
- the valid baseline payloads used by `tests/bend_laws.py` (listed in the
  prompt for each crew).

Do not edit `common.bend`, `PROOF.bend`, `LAWS.bend`, Python, YAML, tests or
other crews' files. Do not commit. Test only your own module with a temporary
harness under `qf/bend/`, then delete the harness.
