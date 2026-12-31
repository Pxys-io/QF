# Qrokflow DSL Reference

Generated from runtime/source-of-truth registries. Do not hand-edit this file.
Regenerate with `python manage.py docs-build` and verify with `python manage.py docs-check`.

## Contents

- [Widget types](#widget-types)
- [View types](#view-types)
- [Query modes](#query-modes)
- [Filter operators](#filter-operators)
- [Runtime filter modes](#runtime-filter-modes)
- [Command operations](#command-operations)
- [Expression functions](#expression-functions)
- [Formatters](#formatters)
- [Field types](#field-types)
- [Page/action keys](#pageaction-keys)
- [Schema vocabulary](#schema-vocabulary)
- [Schema catalog](#schema-catalog)
- [Page catalog](#page-catalog)
- [Examples catalog](#examples-catalog)

## Widget types

| name | description |
| --- | --- |
| metric | Single KPI/value card backed by a query or expression. |
| list | Compact table/list of rows from a query. |
| chart | Chart visualization bound to query series data. |
| detail | Read-only key/value detail block from a single-record query. |
| quick_actions | Action button group for common navigation or commands. |
| custom | Extension point for a registered custom widget key. |
| search | Global/local search widget that routes to a search query/page. |

### Widget keys

- Common keys: `type`, `title`, `subtitle`, `description`, `icon`, `col`, `permission`, `params`, `link`, `url`
- All widget keys: `type`, `title`, `subtitle`, `description`, `icon`, `col`, `permission`, `params`, `link`, `url`, `query`, `value`, `expr`, `format`, `variant`, `empty`, `columns`, `limit`, `row_page`, `row_tab`, `row_param`, `row_key`, `x`, `y`, `fields`, `actions`, `key`

- `metric` keys: `query`, `value`, `expr`, `format`, `variant`, `empty`
- `list` keys: `query`, `columns`, `limit`, `row_page`, `row_tab`, `row_param`, `row_key`, `empty`
- `chart` keys: `query`, `x`, `y`
- `detail` keys: `query`, `fields`, `empty`
- `quick_actions` keys: `actions`
- `custom` keys: `key`, `query`

## View types

| name | description |
| --- | --- |
| dashboard | Dashboard container that renders widgets/metrics. |
| list | Tabular list view backed by a query. |
| detail | Read-only detail view for one record. |
| timeline | Chronological/timeline rendering of rows. |
| board | Lane/column board view. |
| report | Report view with summary/chart/table sections. |
| custom | Custom registered view renderer. |
| workflow | Stateful workflow view. |
| form | Form view that submits to an action/command. |
| related | Related-record list/detail composition. |
| print | Print-friendly record/report rendering. |
| widget | Single widget view. |
| chart | Chart-focused view. |
| thread | Conversation/thread view. |
| patient_chart | Patient chart composite view. |
| grouped | Rows grouped by a field/value. |
| page_index | Index/navigation view for child pages. |

## Query modes

| name | description |
| --- | --- |
| rows | List/query rows from a model with filters/search/order/pagination. |
| single | Load one record by id/lookup/resolve. |
| summary | Aggregate summary/count metrics. |
| compose | Compose named sub-query sections into one payload. |
| switch | Select a query spec by parameter value. |
| series | Build chart series points from rows. |
| union | Merge rows from multiple source specs. |
| board | Group rows into board lanes with stats. |
| expand | Expand model rows into generated option/value rows. |
| aggregate | Group and aggregate rows (count/sum/avg). |
| context | Resolve page/context label/value metadata. |
| constant | Return a constant payload. |
| service | Dispatch query to a registered service/connector. |
| dynamic_fields | Generate form fields/options dynamically from data. |

## Filter operators

Builder-declared filter operators:

| name | description |
| --- | --- |
| eq | Equals comparison. |
| ne | Not-equals comparison. |
| like | Case-insensitive contains/LIKE match. |
| in | Membership in a list of values. |
| gte | Greater than or equal. |
| lte | Less than or equal. |
| gt | Greater than. |
| lt | Less than. |
| period | Named period window (today/week/upcoming). |
| in_query | Membership via a subquery spec. |
| exists | Relation existence filter (mode exists). |
| empty | Relation emptiness filter (mode empty). |
| within | Relative datetime window (e.g. 24h/7d/30d). |
| date | Compare date part of a datetime column to a date/today. |
| date_eq | Compare date part of a datetime column to a date/today (alias). |
| column_lte | Compare a column to another column (<=). |
| column_gte | Compare a column to another column (>=). |

Runtime-handled filter operators (from `qf_language`):

| name | description |
| --- | --- |
| column_gte | Compare a column to another column (>=). |
| column_lte | Compare a column to another column (<=). |
| date | Compare date part of a datetime column to a date/today. |
| date_eq | Compare date part of a datetime column to a date/today (alias). |
| eq | Equals comparison. |
| gt | Greater than. |
| gte | Greater than or equal. |
| in | Membership in a list of values. |
| in_query | Membership via a subquery spec. |
| like | Case-insensitive contains/LIKE match. |
| lt | Less than. |
| lte | Less than or equal. |
| ne | Not-equals comparison. |
| period | Named period window (today/week/upcoming). |
| within | Relative datetime window (e.g. 24h/7d/30d). |

## Runtime filter modes

`exists`/`empty` are relation filter modes (`mode:`), not comparison `op` values.

| name | description |
| --- | --- |
| empty | Match rows where a relation has no matching related rows. |
| exists | Match rows where a relation has at least one matching related row. |

## Command operations

| name | description |
| --- | --- |
| create | Insert a new record. |
| update | Update an existing record. |
| upsert | Create or update based on lookup/upsert key. |
| delete | Delete a record. |
| soft_delete | Mark a record inactive/deleted without hard delete. |
| settings | Upsert system settings values. |
| session | Read/write session context values. |
| service | Dispatch command to a registered service/connector. |

## Expression functions

| name | description |
| --- | --- |
| abs | Absolute numeric value. |
| action_url | Build an action URL for a page/action target. |
| age | Compute age in years from a date/datetime value. |
| parse_days | Expand schedule/day expressions (D/W ranges) into day numbers. |
| days | Expand schedule/day expressions (alias of parse_days). |
| audit_detail | Render an audit/details mapping as readable text. |
| bool | Convert a value to boolean. |
| chips | Build chip objects from rows with label/variant mapping. |
| coalesce | Return the first non-empty value. |
| collect | Collect prefixed keys from a mapping into a nested dict/list structure. |
| date | Parse/coerce a value to a date. |
| datetime | Combine/parse a date and time into a datetime. |
| to_datetime | Coerce value to datetime. |
| decimal | Parse a decimal number; raises WorkflowError on invalid input. |
| days_ago | Number of days since a date/datetime. |
| days_between | Number of days between two dates. |
| deposit_balance | Compute deposit/balance value for billing context. |
| elapsed | Human-readable elapsed time since a datetime. |
| enabled_keys | Return enabled keys from a settings/feature mapping. |
| first_where | Return first row matching a field/value condition. |
| flatten_dict | Flatten nested dict keys with a prefix. |
| float | Convert a value to float. |
| int | Convert a value to integer. |
| join_parts | Join non-empty parts with a separator. |
| join_with | Join values with separator, skipping empty values. |
| len | Length of a string/list/dict. |
| list | Convert value to a list. |
| lower | Lowercase a string value. |
| max | Maximum value. |
| medication_summary | Summarize medication rows for display. |
| min | Minimum value. |
| minutes_since | Minutes elapsed since a datetime. |
| money | Format a numeric value as money text. |
| now | Current datetime. |
| number_series | Generate the next dated/numbered series value. |
| round | Round a numeric value. |
| isinstance | Type check (restricted to safe runtime use). |
| sorted | Return sorted values. |
| timedelta | Construct a timedelta for date arithmetic. |
| any | True when any item in an iterable is truthy. |
| all | True when all items in an iterable are truthy. |
| join | Join iterable values with a separator. |
| page_url | Build a QF page URL with params/tab. |
| summary | Build a compact text summary from a row/value. |
| setting | Read a system setting value. |
| split_list | Split text into a cleaned list. |
| str | Convert value to string. |
| sum | Sum numeric values. |
| title | Title-case a string value. |
| to_json | Serialize a value to JSON text. |
| today | Current date. |
| upper | Uppercase a string value. |
| user_name | Resolve a user id/object to display name. |
| max_priority | Return highest priority from rows/values. |
| pluck | Extract a field from each row/item. |
| period_range | Resolve a named period into start/end range. |
| metric_rows | Build metric rows for dashboard/report rendering. |
| t | Translate an i18n key (alias of translate). |
| translate | Translate an i18n key. |
| is_rtl | Return True when locale direction is RTL. |
| format_date | Format a date for a locale. |
| format_number | Format a number for a locale. |
| format_money | Format a money value for a locale/currency. |

## Formatters

| name | description |
| --- | --- |
| money | Format numeric values as fixed money text. |
| number | Format numeric values with grouping/trimmed decimals. |
| date | Format date/datetime values as YYYY-MM-DD. |
| datetime | Format datetime values for display. |
| title | Title-case string values. |
| bool | Render boolean values as Yes/No. |
| patient | Render a patient record/id as patient display name. |
| choices | Map a raw value through a choices mapping. |
| catalog | Resolve a code/value through a named catalog. |

## Field types

`text`, `textarea`, `number`, `email`, `tel`, `url`, `password`, `date`, `time`, `datetime-local`, `select`, `multiselect`, `autocomplete`, `checkbox`, `checkbox_group`, `radio`, `file`, `repeater`, `selection_rows`, `static`, `hidden`

## Page/action keys

### Page statuses

`draft`, `published`, `archived`

### Action types

`command`, `link`, `route`, `endpoint`, `menu`, `modal`

### Tab keys

`key`, `label`, `icon`, `view`, `permission`, `default`, `hidden`, `subtabs`, `params`, `badge`, `description`

### View keys

`type`, `query`, `action`, `start_action`, `permission`, `title`, `layout`, `group_by`, `group_unit`, `summary_query`, `summary_layout`, `search`, `filters`, `columns`, `fields`, `details`, `card`, `row_page`, `row_endpoint`, `row_tab`, `row_param`, `row_key`, `row_label`, `row_actions`, `row_links`, `empty`, `submit`, `cancel_page`, `hidden`, `context`, `context_values`, `charts`, `series`, `lanes`, `sections`, `tabs`, `permission_message`, `actions`, `options`, `banner`, `description`, `expandable`, `metrics`, `back_page`, `action_url`, `item_label`, `item_page`, `item_param`, `summary`, `chart`, `table`, `widgets`, `widget`

### Query keys

`permission`, `model`, `service`, `service_name`, `rows`, `single`, `summary`, `compose`, `switch`, `series`, `union`, `board`, `expand`, `aggregate`, `context`, `constant`, `filters`, `search`, `search_param`, `search_from`, `order`, `limit`, `offset`, `paginate`, `rows_only`, `distinct`, `lookups`, `relations`, `counts`, `relation_aggregates`, `computed`, `chips`, `dynamic`, `row_class`, `prepend_rows`, `extra_rows`, `post_filters`, `fallback`, `fallback_when`, `ensure`, `group_by`, `key`, `index`, `dynamic_fields`

### Command keys

`operation`, `model`, `service`, `service_name`, `permission`, `all_permissions`, `any_permissions`, `fields`, `set`, `defaults`, `required`, `validate`, `validate_fields`, `key`, `unique`, `unique_error`, `upsert`, `upsert_key`, `lookup`, `related`, `children`, `audit`, `events`, `session`, `result`, `settings`, `not_found`, `active_field`, `expression_fields`

### Action keys

`command`, `command_spec`, `permission`, `all_permissions`, `any_permissions`, `required`, `message`, `redirect`, `type`, `label`, `icon`, `variant`, `page`, `tab`, `params`, `url`, `endpoint`, `confirm`, `success_url`, `hidden`, `context`, `method`, `style`

### Export keys

`query`, `format`, `filename`, `permission`, `title`, `columns`

### Field keys

`key`, `label`, `type`, `required`, `col`, `section`, `icon`, `help`, `value`, `placeholder`, `rows`, `options`, `options_query`, `options_value`, `options_label`, `options_params`, `depends_on`, `free_text`, `live`, `fill`, `permission`, `edit_permission`, `required_permission`, `fixed_by_permission`, `readonly_by_permission`, `required_by_permission`, `options_by_permission`, `options_permission`, `field_rules`, `access`, `hidden`, `readonly`, `multiple`, `size`, `name`, `name_prefix`, `fields`, `row_inputs`, `label_column`, `search_placeholder`, `format`, `width`, `align`, `sortable`, `default`, `filter`, `empty`, `banner`, `expandable`, `group_unit`, `metrics`, `back_page`, `action_url`, `item_label`, `item_page`, `item_param`, `summary_layout`, `chart`, `table`, `row_endpoint`

## Schema vocabulary

### Type names

`bigint`, `blob`, `boolean`, `date`, `datetime`, `float`, `integer`, `json`, `numeric`, `string`, `text`, `time`, `timestamp`

### Column keys

`autoincrement`, `default`, `index`, `nullable`, `primary_key`, `server_default`, `type`, `unique`

### Table keys

`columns`, `description`, `foreign_keys`, `indexes`, `unique_constraints`

### Index keys

`columns`, `name`, `unique`

### Unique constraint keys

`columns`, `name`

### Foreign key keys

`columns`, `name`, `ondelete`, `onupdate`, `target`

## Schema catalog

Tables: **96**

### `appointments`

_None._

Foreign keys: `['created_by']` -> `users.id`, `['doctor_id']` -> `users.id`, `['encounter_id']` -> `encounters.id`, `['patient_id']` -> `patients.id`, `['updated_by']` -> `users.id`

Indexes: `ix_appointments_encounter_id`

### `audit_logs`

_None._

Foreign keys: `['user_id']` -> `users.id`

### `beds`

_None._

Foreign keys: `['encounter_id']` -> `encounters.id`, `['patient_id']` -> `patients.id`, `['room_id']` -> `rooms.id`, `['ward_id']` -> `wards.id`

Indexes: `ix_beds_encounter_id`, `ix_beds_patient_id`, `ix_beds_room_id`, `ix_beds_status`, `ix_beds_ward`, `ix_beds_ward_id`

Unique constraints: `uq_bed_ward_number`

### `billing`

_None._

Foreign keys: `['created_by']` -> `users.id`, `['encounter_id']` -> `encounters.id`, `['patient_id']` -> `patients.id`

Indexes: `ix_billing_encounter_id`

### `billing_records`

_None._

Foreign keys: `['created_by']` -> `users.id`

Indexes: `ix_billing_records_tenant`, `ix_billing_records_period`, `ix_billing_records_status`

### `blood_crossmatches`

_None._

Foreign keys: `['blood_request_id']` -> `blood_requests.id`, `['blood_unit_id']` -> `blood_units.id`, `['crossmatched_by']` -> `users.id`, `['issued_by']` -> `users.id`

Indexes: `ix_blood_crossmatches_request_id`, `ix_blood_crossmatches_unit_id`, `ix_blood_crossmatches_status`

### `blood_requests`

_None._

Foreign keys: `['encounter_id']` -> `encounters.id`, `['patient_id']` -> `patients.id`, `['requested_by']` -> `users.id`

Indexes: `ix_blood_requests_encounter_id`, `ix_blood_requests_patient_id`, `ix_blood_requests_status`

### `blood_units`

_None._

Indexes: `ix_blood_units_blood_type`, `ix_blood_units_status`, `ix_blood_units_expires_on`

Unique constraints: `uq_blood_unit_donation`

### `care_episodes`

_None._

Foreign keys: `['unit_id']` -> `care_units.id`, `['patient_id']` -> `patients.id`, `['encounter_id']` -> `encounters.id`, `['bed_id']` -> `beds.id`, `['attending_id']` -> `users.id`

Indexes: `ix_care_episodes_unit_id`, `ix_care_episodes_patient_id`, `ix_care_episodes_status`, `ix_care_episodes_admitted_at`

### `care_observations`

_None._

Foreign keys: `['episode_id']` -> `care_episodes.id`

Indexes: `ix_care_observations_episode_id`, `ix_care_observations_recorded_at`

### `care_units`

_None._

Indexes: `ix_care_units_unit_type`

Unique constraints: `uq_care_unit_code`

### `catalog_items`

_None._

Foreign keys: `['catalog_id']` -> `catalogs.id`

Indexes: `ix_catalog_items_catalog_id`

Unique constraints: `uq_catalog_item_name`

### `catalogs`

_None._

Indexes: `ix_catalogs_key`, `ix_catalogs_scope`

### `charge_rules`

_None._

### `chat_messages`

_None._

Foreign keys: `['room_id']` -> `chat_rooms.id`, `['user_id']` -> `users.id`

Indexes: `ix_chat_messages_created_at`, `ix_chat_messages_room_id`

### `chat_participants`

_None._

Foreign keys: `['room_id']` -> `chat_rooms.id`, `['user_id']` -> `users.id`

Indexes: `ix_chat_participants_room_id`, `ix_chat_participants_user_id`

Unique constraints: `uq_chat_participant`

### `chat_rooms`

_None._

Foreign keys: `['created_by']` -> `users.id`, `['encounter_id']` -> `encounters.id`, `['patient_id']` -> `patients.id`

Indexes: `ix_chat_rooms_encounter_id`, `ix_chat_rooms_patient_id`, `ix_chat_rooms_room_type`

### `claim_events`

_None._

Foreign keys: `['claim_id']` -> `claims.id`, `['user_id']` -> `users.id`

Indexes: `ix_claim_events_claim_id`

### `claim_lines`

_None._

Foreign keys: `['claim_id']` -> `claims.id`

Indexes: `ix_claim_lines_claim_id`

### `claims`

_None._

Foreign keys: `['billing_id']` -> `billing.id`, `['created_by']` -> `users.id`, `['patient_id']` -> `patients.id`, `['payer_id']` -> `payers.id`

Indexes: `ix_claims_patient_id`, `ix_claims_status`

### `clinic_holidays`

_None._

Foreign keys: `['clinic_id']` -> `clinics.id`

Indexes: `ix_clinic_holidays_clinic_id`, `ix_clinic_holidays_holiday_date`

### `clinical_certificates`

_None._

Foreign keys: `['created_by']` -> `users.id`, `['patient_id']` -> `patients.id`

Indexes: `ix_clinical_certificates_patient_id`

### `clinical_codes`

_None._

Indexes: `ix_clinical_codes_code`, `ix_clinical_codes_system`

Unique constraints: `uq_clinical_code_system_code`

### `clinics`

_None._

### `dialysis_machines`

_None._

Indexes: `ix_dialysis_machines_status`

Unique constraints: `uq_dialysis_machine_name`

### `dialysis_sessions`

_None._

Foreign keys: `['patient_id']` -> `patients.id`, `['machine_id']` -> `dialysis_machines.id`, `['encounter_id']` -> `encounters.id`, `['created_by']` -> `users.id`, `['updated_by']` -> `users.id`

Indexes: `ix_dialysis_sessions_patient_id`, `ix_dialysis_sessions_machine_id`, `ix_dialysis_sessions_scheduled_start`, `ix_dialysis_sessions_status`

### `drawing_annotations`

_None._

Foreign keys: `['base_image_id']` -> `file_uploads.id`, `['created_by']` -> `users.id`, `['form_field_id']` -> `form_fields.id`, `['form_submission_id']` -> `form_submissions.id`

### `encounter_events`

_None._

Foreign keys: `['encounter_id']` -> `encounters.id`, `['user_id']` -> `users.id`

Indexes: `ix_encounter_events_encounter_id`

### `encounters`

_None._

Foreign keys: `['created_by']` -> `users.id`, `['department_id']` -> `clinics.id`, `['doctor_id']` -> `users.id`, `['parent_encounter_id']` -> `encounters.id`, `['patient_id']` -> `patients.id`

Indexes: `ix_encounters_encounter_type`, `ix_encounters_patient_id`, `ix_encounters_status`

### `equipment_assets`

_None._

Foreign keys: `['department_id']` -> `clinics.id`

Indexes: `ix_equipment_assets_category`, `ix_equipment_assets_status`, `ix_equipment_assets_next_maintenance`, `ix_equipment_assets_department_id`

Unique constraints: `uq_equipment_asset_tag`

### `equipment_maintenance`

_None._

Foreign keys: `['asset_id']` -> `equipment_assets.id`, `['performed_by']` -> `users.id`

Indexes: `ix_equipment_maintenance_asset_id`, `ix_equipment_maintenance_performed_at`

### `file_uploads`

_None._

Foreign keys: `['form_field_id']` -> `form_fields.id`, `['form_submission_id']` -> `form_submissions.id`, `['uploaded_by']` -> `users.id`

### `form_field_values`

_None._

Foreign keys: `['field_id']` -> `form_fields.id`, `['submission_id']` -> `form_submissions.id`

Unique constraints: `['submission_id', 'field_id']`

### `form_fields`

_None._

Foreign keys: `['section_id']` -> `form_sections.id`, `['template_id']` -> `form_templates.id`

Unique constraints: `['template_id', 'name']`

### `form_sections`

_None._

Foreign keys: `['template_id']` -> `form_templates.id`

Unique constraints: `['template_id', 'name']`

### `form_submissions`

_None._

Foreign keys: `['submitted_by']` -> `users.id`, `['template_id']` -> `form_templates.id`

### `form_templates`

_None._

Foreign keys: `['created_by']` -> `users.id`, `['table_id']` -> `meta_tables.id`, `['updated_by']` -> `users.id`

### `housekeeping_tasks`

_None._

Foreign keys: `['bed_id']` -> `beds.id`, `['assigned_to']` -> `users.id`

Indexes: `ix_housekeeping_tasks_status`, `ix_housekeeping_tasks_bed_id`, `ix_housekeeping_tasks_priority`, `ix_housekeeping_tasks_requested_at`

### `lab_specimens`

_None._

Foreign keys: `['laboratory_test_id']` -> `laboratory_tests.id`, `['patient_id']` -> `patients.id`, `['encounter_id']` -> `encounters.id`, `['collected_by']` -> `users.id`, `['critical_noted_by']` -> `users.id`

Indexes: `ix_lab_specimens_patient_id`, `ix_lab_specimens_laboratory_test_id`, `ix_lab_specimens_status`, `ix_lab_specimens_collected_at`

Unique constraints: `uq_lab_specimen_barcode`

### `lab_test_types`

_None._

### `laboratory_tests`

_None._

Foreign keys: `['encounter_id']` -> `encounters.id`, `['lab_technician_id']` -> `users.id`, `['ordered_by']` -> `users.id`, `['patient_id']` -> `patients.id`

Indexes: `ix_laboratory_tests_encounter_id`

### `medical_records`

_None._

Foreign keys: `['doctor_id']` -> `users.id`, `['encounter_id']` -> `encounters.id`, `['patient_id']` -> `patients.id`

Indexes: `ix_medical_records_encounter_id`

### `medication_administrations`

_None._

Foreign keys: `['administered_by']` -> `users.id`, `['dispense_id']` -> `pharmacy_dispenses.id`, `['encounter_id']` -> `encounters.id`, `['patient_id']` -> `patients.id`

Indexes: `ix_medication_administrations_administered_at`, `ix_medication_administrations_dispense_id`, `ix_medication_administrations_encounter_id`, `ix_medication_administrations_patient_id`, `ix_medication_administrations_status`

### `medications`

_None._

### `menu_items`

_None._

Foreign keys: `['created_by']` -> `users.id`, `['parent_id']` -> `menu_items.id`, `['updated_by']` -> `users.id`

### `meta_fields`

_None._

Foreign keys: `['related_table_id']` -> `meta_tables.id`, `['table_id']` -> `meta_tables.id`

Unique constraints: `['table_id', 'name']`

### `meta_relationships`

_None._

Foreign keys: `['source_table_id']` -> `meta_tables.id`, `['target_table_id']` -> `meta_tables.id`

### `meta_tables`

_None._

Foreign keys: `['created_by']` -> `users.id`, `['updated_by']` -> `users.id`

### `modules`

_None._

Foreign keys: `['created_by']` -> `users.id`, `['updated_by']` -> `users.id`

### `nursing_order_logs`

_None._

Foreign keys: `['logged_by']` -> `users.id`, `['order_id']` -> `nursing_orders.id`

Indexes: `ix_nursing_order_logs_logged_at`, `ix_nursing_order_logs_order_id`

### `nursing_orders`

_None._

Foreign keys: `['encounter_id']` -> `encounters.id`, `['ordered_by']` -> `users.id`, `['patient_id']` -> `patients.id`

Indexes: `ix_nursing_orders_encounter_id`, `ix_nursing_orders_patient_id`, `ix_nursing_orders_status`

### `org_memberships`

_None._

Foreign keys: `['user_id']` -> `users.id`, `['org_unit_id']` -> `org_units.id`

Indexes: `ix_org_memberships_user_id`, `ix_org_memberships_org_unit_id`, `ix_org_memberships_active`

Unique constraints: `uq_org_membership_user_unit`

### `org_units`

_None._

Foreign keys: `['parent_id']` -> `org_units.id`

Indexes: `ix_org_units_parent_id`, `ix_org_units_type`, `ix_org_units_code`

### `patient_profile_entries`

_None._

Foreign keys: `['patient_id']` -> `patients.id`, `['recorded_by']` -> `users.id`

Indexes: `ix_patient_profile_entries_category`, `ix_patient_profile_entries_patient_id`, `ix_patient_profile_entries_status`

### `patients`

_None._

Foreign keys: `['created_by']` -> `users.id`, `['deleted_by']` -> `users.id`, `['updated_by']` -> `users.id`

### `payers`

_None._

### `payments`

_None._

Foreign keys: `['bill_id']` -> `billing.id`, `['created_by']` -> `users.id`, `['encounter_id']` -> `encounters.id`, `['patient_id']` -> `patients.id`

Indexes: `ix_payments_bill_id`, `ix_payments_created_at`, `ix_payments_direction`, `ix_payments_encounter_id`, `ix_payments_method`, `ix_payments_patient_id`

### `permission_delegations`

_None._

Foreign keys: `['delegator_id']` -> `users.id`, `['delegate_id']` -> `users.id`, `['created_by']` -> `users.id`, `['revoked_by']` -> `users.id`

Indexes: `ix_permission_delegations_delegate`, `ix_permission_delegations_delegator`, `ix_permission_delegations_permission`, `ix_permission_delegations_active`, `ix_permission_delegations_expires_at`

### `pharmacy_dispenses`

_None._

Foreign keys: `['dispensed_by']` -> `users.id`, `['encounter_id']` -> `encounters.id`, `['medical_record_id']` -> `medical_records.id`, `['medication_id']` -> `medications.id`, `['patient_id']` -> `patients.id`, `['prepared_by']` -> `users.id`

Indexes: `ix_pharmacy_dispenses_encounter_id`, `ix_pharmacy_dispenses_medical_record_id`, `ix_pharmacy_dispenses_medication_id`, `ix_pharmacy_dispenses_patient_id`, `ix_pharmacy_dispenses_status`

### `pharmacy_stock`

_None._

Foreign keys: `['medication_id']` -> `medications.id`

Indexes: `ix_pharmacy_stock_dispensary`, `ix_pharmacy_stock_medication_id`

### `pharmacy_stock_movements`

_None._

Foreign keys: `['medication_id']` -> `medications.id`, `['stock_id']` -> `pharmacy_stock.id`, `['user_id']` -> `users.id`

Indexes: `ix_pharmacy_stock_movements_medication_id`, `ix_pharmacy_stock_movements_stock_id`

### `prior_authorizations`

_None._

Foreign keys: `['created_by']` -> `users.id`, `['patient_id']` -> `patients.id`, `['payer_id']` -> `payers.id`

Indexes: `ix_prior_authorizations_patient_id`, `ix_prior_authorizations_status`

### `qrokflow_pages`

_None._

Foreign keys: `['created_by']` -> `users.id`

Indexes: `ix_qrokflow_pages_key`, `ix_qrokflow_pages_status`

Unique constraints: `uq_qrokflow_page_key_version`

### `qrokflow_widgets`

_None._

Foreign keys: `['created_by']` -> `users.id`

Indexes: `ix_qrokflow_widgets_category`, `ix_qrokflow_widgets_key`, `ix_qrokflow_widgets_status`

### `quick_actions`

_None._

Foreign keys: `['created_by']` -> `users.id`, `['updated_by']` -> `users.id`

### `radiology_exams`

_None._

Unique constraints: `uq_radiology_exam_name`

### `radiology_orders`

_None._

Foreign keys: `['encounter_id']` -> `encounters.id`, `['exam_id']` -> `radiology_exams.id`, `['ordered_by']` -> `users.id`, `['patient_id']` -> `patients.id`, `['reported_by']` -> `users.id`

Indexes: `ix_radiology_orders_encounter_id`, `ix_radiology_orders_exam_id`, `ix_radiology_orders_patient_id`, `ix_radiology_orders_status`

### `radiology_reports`

_None._

Foreign keys: `['radiology_order_id']` -> `radiology_orders.id`, `['author_id']` -> `users.id`

Indexes: `ix_radiology_reports_order_id`, `ix_radiology_reports_signed_at`

Unique constraints: `uq_radiology_report_version`

### `record_shares`

_None._

Foreign keys: `['granted_by']` -> `users.id`, `['revoked_by']` -> `users.id`

Indexes: `ix_record_shares_table_record`, `ix_record_shares_subject`, `ix_record_shares_active`, `ix_record_shares_expires_at`

### `referrals`

_None._

Foreign keys: `['created_by']` -> `users.id`, `['encounter_id']` -> `encounters.id`, `['parent_referral_id']` -> `referrals.id`, `['patient_id']` -> `patients.id`

Indexes: `ix_referrals_direction`, `ix_referrals_encounter_id`, `ix_referrals_patient_id`, `ix_referrals_status`

### `report_cache`

_None._

Indexes: `ix_report_cache_key`

### `report_deliveries`

_None._

Foreign keys: `['run_id']` -> `report_runs.id`

### `report_jobs`

_None._

Foreign keys: `['requested_by']` -> `users.id`

### `report_runs`

_None._

Foreign keys: `['schedule_id']` -> `report_schedules.id`

### `report_schedules`

_None._

Foreign keys: `['created_by']` -> `users.id`

### `result_views`

_None._

Foreign keys: `['encounter_id']` -> `encounters.id`, `['patient_id']` -> `patients.id`, `['viewed_by']` -> `users.id`

Indexes: `ix_result_views_encounter_id`, `ix_result_views_patient_id`

### `roles`

_None._

### `rooms`

_None._

Foreign keys: `['ward_id']` -> `wards.id`

Indexes: `ix_rooms_ward_id`

Unique constraints: `uq_room_ward_number`

### `service_catalog`

_None._

### `service_queues`

_None._

Foreign keys: `['called_by']` -> `users.id`, `['encounter_id']` -> `encounters.id`, `['patient_id']` -> `patients.id`, `['service_area_id']` -> `clinics.id`

Indexes: `ix_service_queues_arrival_time`, `ix_service_queues_encounter_id`, `ix_service_queues_patient_id`, `ix_service_queues_queue_type`, `ix_service_queues_service_area_id`, `ix_service_queues_status`

### `surgery_cases`

_None._

Foreign keys: `['patient_id']` -> `patients.id`, `['encounter_id']` -> `encounters.id`, `['surgeon_id']` -> `users.id`, `['anaesthetist_id']` -> `users.id`, `['created_by']` -> `users.id`, `['updated_by']` -> `users.id`

Indexes: `ix_surgery_cases_patient_id`, `ix_surgery_cases_encounter_id`, `ix_surgery_cases_scheduled_start`, `ix_surgery_cases_status`, `ix_surgery_cases_room`

### `surgery_checklist`

_None._

Foreign keys: `['case_id']` -> `surgery_cases.id`, `['completed_by']` -> `users.id`

Indexes: `ix_surgery_checklist_case_id`, `ix_surgery_checklist_phase`

Unique constraints: `uq_surgery_checklist_item`

### `surgery_notes`

_None._

Foreign keys: `['case_id']` -> `surgery_cases.id`, `['author_id']` -> `users.id`

Indexes: `ix_surgery_notes_case_id`

### `surgery_team`

_None._

Foreign keys: `['case_id']` -> `surgery_cases.id`, `['user_id']` -> `users.id`

Indexes: `ix_surgery_team_case_id`, `ix_surgery_team_user_id`

Unique constraints: `uq_surgery_team_member`

### `system_settings`

_None._

Foreign keys: `['updated_by']` -> `users.id`

Indexes: `ix_system_settings_key`

### `usage_counters`

_None._

Indexes: `ix_usage_counters_tenant_metric`, `ix_usage_counters_bucket`

Unique constraints: `uq_usage_counter_bucket`

### `usage_events`

_None._

Foreign keys: `['actor_user_id']` -> `users.id`

Indexes: `ix_usage_events_tenant_metric`, `ix_usage_events_occurred_at`, `ix_usage_events_period_month`, `ix_usage_events_tenant_day`

### `usage_plan_assignments`

_None._

Indexes: `ix_usage_plan_assignments_tenant`, `ix_usage_plan_assignments_status`

Unique constraints: `uq_usage_plan_assignment_tenant`

### `users`

_None._

Foreign keys: `['role_id']` -> `roles.id`

### `vital_observations`

_None._

Foreign keys: `['encounter_id']` -> `encounters.id`, `['patient_id']` -> `patients.id`, `['recorded_by']` -> `users.id`

Indexes: `ix_vital_observations_encounter_id`, `ix_vital_observations_measured_at`, `ix_vital_observations_patient_id`

### `wards`

_None._

Foreign keys: `['department_id']` -> `clinics.id`

Indexes: `ix_wards_department_id`

### `workflow_attachments`

_None._

Foreign keys: `['instance_id']` -> `workflow_instances.id`, `['task_id']` -> `workflow_tasks.id`, `['uploaded_by']` -> `users.id`

Indexes: `ix_workflow_attachments_instance_id`, `ix_workflow_attachments_task_id`

### `workflow_definitions`

_None._

Foreign keys: `['created_by']` -> `users.id`

Indexes: `ix_workflow_definitions_key`, `ix_workflow_definitions_status`

Unique constraints: `uq_workflow_key_version`

### `workflow_events`

_None._

Foreign keys: `['actor_id']` -> `users.id`, `['instance_id']` -> `workflow_instances.id`

Indexes: `ix_workflow_events_instance_id`

### `workflow_instances`

_None._

Foreign keys: `['created_by']` -> `users.id`, `['definition_id']` -> `workflow_definitions.id`, `['encounter_id']` -> `encounters.id`, `['patient_id']` -> `patients.id`

Indexes: `ix_workflow_instances_definition_id`, `ix_workflow_instances_encounter_id`, `ix_workflow_instances_patient_id`, `ix_workflow_instances_status`, `ix_workflow_instances_workflow_key`

### `workflow_tasks`

_None._

Foreign keys: `['assigned_to']` -> `users.id`, `['completed_by']` -> `users.id`, `['instance_id']` -> `workflow_instances.id`

Indexes: `ix_workflow_tasks_instance_id`, `ix_workflow_tasks_status`

## Page catalog

| file | kind | key | name | tabs | views |
| --- | --- | --- | --- | --- | --- |
| _global.yaml | fragment |  |  |  | 0 |
| _shared.yaml | fragment |  |  |  | 0 |
| admin_metering.yaml | page | admin.metering | Tenant metering | overview,counters,events,plans,plan-form,billing,billing-form | 7 |
| admin_qf_pages.yaml | page | admin.qf_pages | QF pages | pages | 1 |
| care_chat.yaml | page | care.chat | Chat | rooms,room | 2 |
| care_worklists.yaml | page | care.worklists | Worklists | waiting,vitals,administration,nursing,medications,procedures,appointments,results,referrals,billing,inpatients | 11 |
| clinical_appointments.yaml | page | clinical.appointments | Appointments | schedule,new,edit | 3 |
| clinical_beds.yaml | page | clinical.beds | Bed management | board,beds,wards,rooms,ward-new,ward-edit,room-new,room-edit,new,edit,assign,view | 12 |
| clinical_bloodbank.yaml | page | clinical.bloodbank | Blood bank | list,request,status | 3 |
| clinical_bloodbank_inventory.yaml | page | clinical.bloodbank_inventory | Blood inventory | inventory,requests,crossmatches,new,crossmatch | 5 |
| clinical_clinics.yaml | page | clinical.clinics | Clinics | list,new,edit,schedule,holidays,holiday | 6 |
| clinical_criticalcare.yaml | page | clinical.criticalcare | Critical care | board,episodes,units,new,episode,observation,unit-new | 7 |
| clinical_dialysis.yaml | page | clinical.dialysis | Hemodialysis | board,sessions,machines,new,session,complete,machine,machine-new | 8 |
| clinical_lab_pipeline.yaml | page | clinical.lab_pipeline | Lab pipeline | pipeline,critical,new,specimen,reject | 5 |
| clinical_labs.yaml | page | clinical.labs | Laboratory | worklist,order,bulk,results | 4 |
| clinical_leave.yaml | page | clinical.leave | Doctor leave | list,new | 2 |
| clinical_medications.yaml | page | clinical.medications | Bulk prescribing | order | 1 |
| clinical_pharmacy.yaml | page | clinical.pharmacy | Pharmacy | queue,dispense,stock,receive,adjust,history | 6 |
| clinical_queue.yaml | page | clinical.queue | Service queue | list | 1 |
| clinical_radiology.yaml | page | clinical.radiology | Radiology | list,order,report,view,catalog,exam-new,exam-edit | 7 |
| clinical_radiology_reports.yaml | page | clinical.radiology_reports | Radiology reports | awaiting,signed,sign,amend | 4 |
| clinical_records.yaml | page | clinical.records | Medical records | list,new,edit,vitals,print | 5 |
| clinical_referrals.yaml | page | clinical.referrals | Referrals | list,in,out,feedback,view | 5 |
| clinical_results.yaml | page | clinical.results | Investigation results | list,record | 2 |
| clinical_surgery.yaml | page | clinical.surgery | Operating theatre | board,cases,new,case,team | 5 |
| clinical_vitals.yaml | page | clinical.vitals | Vital signs | due,collect,recent | 3 |
| core_data.yaml | page | core.data | Dynamic records | list,new,edit,view | 4 |
| core_tables.yaml | page | core.tables | Table builder | list,new,edit,fields,field-new,field-edit,relationships,relationship-new | 8 |
| emergency_admissions.yaml | page | emergency.admissions | Admissions | list,new,move,transfer,discharge | 5 |
| emergency_board.yaml | page | emergency.board | Emergency board | board,visits,visit,new,triage,zone,order,admit,discharge | 9 |
| emergency_encounters.yaml | page | emergency.encounters | Outpatient and home encounters | list,new,view,timeline | 4 |
| financial_billing.yaml | page | financial.billing | Billing | list,new,quote,view,edit,claim-transfer,payment,print,deposits,deposit-new,payments,reports | 12 |
| forms_builder.yaml | page | forms.builder | Forms | list,new,edit,fields,field-new,field-edit,sections,section-new,submissions,submission,render | 11 |
| home_dashboard.yaml | page | home.dashboard | Dashboard | overview,activity | 3 |
| operations_equipment.yaml | page | operations.equipment | Equipment | assets,due,new,asset,maintenance | 5 |
| operations_housekeeping.yaml | page | operations.housekeeping | Housekeeping | board,tasks,new,complete | 4 |
| patient_list.yaml | page | patient.list | Patients | directory,register,edit | 3 |
| patient_workspace.yaml | page | patient.workspace | Patient workspace | overview,clinical,nursing,nursing-new,nursing-log,nursing-stop,medications,medication-admin,medication-view,profile,profile-edit,full-record,merge,merge-preview,appointments,vitals,billing,timeline,logs,chat,related | 23 |
| rcm_overview.yaml | page | rcm.overview | Revenue cycle | overview,claims,claim,claim-new,charge,response,resubmit,authorizations,auth-new,auth-decide,payers,payer-new,rules | 13 |
| reports_overview.yaml | page | reports.overview | Reports | dashboard,kpis,financial,activity,appointments,audit,certificates,certificate-new,certificate-view,builder | 10 |
| settings_catalogs.yaml | page | settings.catalogs | Clinical catalogs | catalogs,catalog-new,catalog-edit,items,item-new,item-edit | 6 |
| settings_operations.yaml | page | settings.operations | Operations settings | thresholds | 1 |
| settings_organisation.yaml | page | settings.organisation | Organisation settings | profile | 1 |
| staff_directory.yaml | page | staff.directory | Staff and roles | list,new,edit,view,roles,role-new,role-edit | 7 |
| system_access.yaml | page | system.access | Access control | shares,grant,delegations,delegate,simulator | 5 |
| system_admin.yaml | page | system.admin | System administration | modules,module-new,module-edit,quick,quick-new,quick-edit,menu,menu-new,menu-edit,roles,permissions,qf-pages,widgets,widget-new,widget-edit,widget-preview | 16 |
| system_search.yaml | page | system.search | Search | main | 1 |

### HMS page details

- `admin_metering.yaml` (admin.metering): views=7, queries=7, commands=2, actions=2
- `admin_qf_pages.yaml` (admin.qf_pages): views=1, queries=0, commands=0, actions=0
- `care_chat.yaml` (care.chat): views=2, queries=1, commands=2, actions=2
- `care_worklists.yaml` (care.worklists): views=11, queries=3, commands=2, actions=8
- `clinical_appointments.yaml` (clinical.appointments): views=3, queries=2, commands=2, actions=3
- `clinical_beds.yaml` (clinical.beds): views=12, queries=14, commands=6, actions=6
- `clinical_bloodbank.yaml` (clinical.bloodbank): views=3, queries=1, commands=5, actions=5
- `clinical_bloodbank_inventory.yaml` (clinical.bloodbank_inventory): views=5, queries=5, commands=5, actions=5
- `clinical_clinics.yaml` (clinical.clinics): views=6, queries=4, commands=4, actions=4
- `clinical_criticalcare.yaml` (clinical.criticalcare): views=7, queries=9, commands=4, actions=4
- `clinical_dialysis.yaml` (clinical.dialysis): views=8, queries=6, commands=5, actions=5
- `clinical_lab_pipeline.yaml` (clinical.lab_pipeline): views=5, queries=3, commands=6, actions=6
- `clinical_labs.yaml` (clinical.labs): views=4, queries=4, commands=3, actions=3
- `clinical_leave.yaml` (clinical.leave): views=2, queries=1, commands=1, actions=1
- `clinical_medications.yaml` (clinical.medications): views=1, queries=0, commands=1, actions=1
- `clinical_pharmacy.yaml` (clinical.pharmacy): views=6, queries=7, commands=4, actions=5
- `clinical_queue.yaml` (clinical.queue): views=1, queries=1, commands=3, actions=3
- `clinical_radiology.yaml` (clinical.radiology): views=7, queries=4, commands=4, actions=4
- `clinical_radiology_reports.yaml` (clinical.radiology_reports): views=4, queries=4, commands=2, actions=2
- `clinical_records.yaml` (clinical.records): views=5, queries=5, commands=3, actions=3
- `clinical_referrals.yaml` (clinical.referrals): views=5, queries=2, commands=1, actions=1
- `clinical_results.yaml` (clinical.results): views=2, queries=1, commands=1, actions=1
- `clinical_surgery.yaml` (clinical.surgery): views=5, queries=7, commands=8, actions=8
- `clinical_vitals.yaml` (clinical.vitals): views=3, queries=3, commands=1, actions=1
- `core_data.yaml` (core.data): views=4, queries=4, commands=3, actions=3
- `core_tables.yaml` (core.tables): views=8, queries=5, commands=7, actions=7
- `emergency_admissions.yaml` (emergency.admissions): views=5, queries=3, commands=5, actions=5
- `emergency_board.yaml` (emergency.board): views=9, queries=3, commands=6, actions=6
- `emergency_encounters.yaml` (emergency.encounters): views=4, queries=4, commands=1, actions=1
- `financial_billing.yaml` (financial.billing): views=12, queries=9, commands=7, actions=6
- `forms_builder.yaml` (forms.builder): views=11, queries=9, commands=8, actions=8
- `home_dashboard.yaml` (home.dashboard): views=3, queries=2, commands=0, actions=0
- `operations_equipment.yaml` (operations.equipment): views=5, queries=5, commands=2, actions=2
- `operations_housekeeping.yaml` (operations.housekeeping): views=4, queries=4, commands=3, actions=3
- `patient_list.yaml` (patient.list): views=3, queries=4, commands=3, actions=3
- `patient_workspace.yaml` (patient.workspace): views=23, queries=18, commands=11, actions=14
- `rcm_overview.yaml` (rcm.overview): views=13, queries=8, commands=10, actions=10
- `reports_overview.yaml` (reports.overview): views=10, queries=9, commands=1, actions=1
- `settings_catalogs.yaml` (settings.catalogs): views=6, queries=5, commands=4, actions=4
- `settings_operations.yaml` (settings.operations): views=1, queries=1, commands=1, actions=1
- `settings_organisation.yaml` (settings.organisation): views=1, queries=0, commands=0, actions=1
- `staff_directory.yaml` (staff.directory): views=7, queries=5, commands=6, actions=6
- `system_access.yaml` (system.access): views=5, queries=2, commands=3, actions=3
- `system_admin.yaml` (system.admin): views=16, queries=13, commands=11, actions=8
- `system_search.yaml` (system.search): views=1, queries=0, commands=0, actions=0

## Examples catalog

### `warehouse_erp`

- App: Warehouse ERP
- Tagline: Inventory, purchasing and fulfilment
- Navigation groups: Inventory, Partners, Operations
- Tables (47): `audit_logs`, `catalog_items`, `catalogs`, `customers`, `drawing_annotations`, `file_uploads`, `form_field_values`, `form_fields`, `form_sections`, `form_submissions`, `form_templates`, `item_categories`, `item_uoms`, `items`, `locations`, `menu_items`, `meta_fields`, `meta_relationships`, `meta_tables`, `modules`, `purchase_orders`, `qrokflow_pages`, `qrokflow_widgets`, `quick_actions`, `reorder_suggestions`, `roles`, `sales_orders`, `shipments`, `stock_batches`, `stock_levels`, `stock_movements`, `stock_reservations`, `stock_returns`, `stock_serials`, `stock_transfers`, `stocktake_lines`, `stocktakes`, `suppliers`, `system_settings`, `users`, `valuation_layers`, `warehouses`, `workflow_attachments`, `workflow_definitions`, `workflow_events`, `workflow_instances`, `workflow_tasks`
- Pages (10):
  - `_global.yaml` ()
  - `_shared.yaml` ()
  - `home_dashboard.yaml` (home.dashboard) Warehouse overview
  - `items.yaml` (warehouse.items) Items
  - `partners.yaml` (warehouse.partners) Partners
  - `purchase_orders.yaml` (warehouse.purchase_orders) Purchase orders
  - `sales_orders.yaml` (warehouse.sales_orders) Sales orders
  - `shipments.yaml` (warehouse.shipments) Shipments
  - `stock.yaml` (warehouse.stock) Stock
  - `warehouses.yaml` (warehouse.warehouses) Warehouses

## Validated snippets

The following minimal snippets are validated by `tests/qf_docs.py` against the real runtime/parser.

```yaml
key: docs.sample
version: 1
status: published
name: Sample
page:
  title: Sample
  tabs:
    - key: main
      label: Main
      view: sample.list
      default: true
views:
  sample.list:
    type: list
    query: sample.rows
    columns:
      - {key: name, label: Name}
    empty: No rows.
queries:
  sample.rows:
    model: User
    rows: [id, name]
    order: [{field: id, dir: asc}]
    limit: 10
commands: {}
actions: {}
```

```yaml
version: 1
tables:
  sample_item:
    description: Sample table for docs validation.
    columns:
      id: {type: integer, primary_key: true}
      name: {type: string(120), nullable: false}
      is_active: {type: boolean, default: true}
    indexes:
      - {name: ix_sample_item_name, columns: [name]}
```
