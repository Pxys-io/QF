# QF DSL Reference

Generated from runtime registries. Do not hand-edit; run `python manage.py docs-build`.

## Sources

- `builder_manifest`: `hms.services.qf_builder.language_manifest()`
- `runtime_view_types`: `hms.services.pages.VIEW_TYPES`
- `widget_types`: `hms.services.qf_language.WIDGET_TYPES`
- `expression_functions`: `hms.services.qf_language.EXPRESSION_FUNCTIONS`
- `schema_types`: `hms.services.qf_schema.TYPE_NAMES/COLUMN_KEYS`

## Vocabularies

### view_types

| Name | Description | Consumed by |
|---|---|---|
| `board` | Lane/column board grouped by a field or query lane spec. | `hms.services.pages.VIEW_TYPES / qf_builder.language_manifest` |
| `chart` | Chart/series visualization view. | `hms.services.pages.VIEW_TYPES / qf_builder.language_manifest` |
| `custom` | Custom registered view rendered by a named Python/view hook. | `hms.services.pages.VIEW_TYPES / qf_builder.language_manifest` |
| `dashboard` | Dashboard container that renders a set of widgets/sections. | `hms.services.pages.VIEW_TYPES / qf_builder.language_manifest` |
| `detail` | Read-only detail view for one record. | `hms.services.pages.VIEW_TYPES / qf_builder.language_manifest` |
| `form` | Form view that submits to a QF action/command. | `hms.services.pages.VIEW_TYPES / qf_builder.language_manifest` |
| `grouped` | Grouped/sectioned record view. | `hms.services.pages.VIEW_TYPES / qf_builder.language_manifest` |
| `list` | Tabular/query-backed list with search, filters, columns and row actions. | `hms.services.pages.VIEW_TYPES / qf_builder.language_manifest` |
| `page_index` | Index of pages/links for a section. | `hms.services.pages.VIEW_TYPES / qf_builder.language_manifest` |
| `patient_chart` | Patient chart composite view. | `hms.services.pages.VIEW_TYPES / qf_builder.language_manifest` |
| `print` | Print-friendly record/document view. | `hms.services.pages.VIEW_TYPES / qf_builder.language_manifest` |
| `related` | Related-record list/detail block embedded in another view. | `hms.services.pages.VIEW_TYPES / qf_builder.language_manifest` |
| `report` | Report view combining scalar metrics and tabular sections. | `hms.services.pages.VIEW_TYPES / qf_builder.language_manifest` |
| `thread` | Conversation/thread view. | `hms.services.pages.VIEW_TYPES / qf_builder.language_manifest` |
| `timeline` | Chronological event/record timeline. | `hms.services.pages.VIEW_TYPES / qf_builder.language_manifest` |
| `widget` | Single widget view. | `hms.services.pages.VIEW_TYPES / qf_builder.language_manifest` |
| `workflow` | Workflow/state-machine view driven by a workflow definition. | `hms.services.pages.VIEW_TYPES / qf_builder.language_manifest` |

### builder_view_types

| Name | Description | Consumed by |
|---|---|---|
| `dashboard` | Dashboard container that renders a set of widgets/sections. | `hms.services.qf_builder.VIEW_TYPES` |
| `list` | Tabular/query-backed list with search, filters, columns and row actions. | `hms.services.qf_builder.VIEW_TYPES` |
| `detail` | Read-only detail view for one record. | `hms.services.qf_builder.VIEW_TYPES` |
| `timeline` | Chronological event/record timeline. | `hms.services.qf_builder.VIEW_TYPES` |
| `board` | Lane/column board grouped by a field or query lane spec. | `hms.services.qf_builder.VIEW_TYPES` |
| `report` | Report view combining scalar metrics and tabular sections. | `hms.services.qf_builder.VIEW_TYPES` |
| `custom` | Custom registered view rendered by a named Python/view hook. | `hms.services.qf_builder.VIEW_TYPES` |
| `workflow` | Workflow/state-machine view driven by a workflow definition. | `hms.services.qf_builder.VIEW_TYPES` |
| `form` | Form view that submits to a QF action/command. | `hms.services.qf_builder.VIEW_TYPES` |
| `related` | Related-record list/detail block embedded in another view. | `hms.services.qf_builder.VIEW_TYPES` |
| `print` | Print-friendly record/document view. | `hms.services.qf_builder.VIEW_TYPES` |
| `widget` | Single widget view. | `hms.services.qf_builder.VIEW_TYPES` |
| `chart` | Chart/series visualization view. | `hms.services.qf_builder.VIEW_TYPES` |
| `thread` | Conversation/thread view. | `hms.services.qf_builder.VIEW_TYPES` |
| `patient_chart` | Patient chart composite view. | `hms.services.qf_builder.VIEW_TYPES` |
| `grouped` | Grouped/sectioned record view. | `hms.services.qf_builder.VIEW_TYPES` |
| `page_index` | Index of pages/links for a section. | `hms.services.qf_builder.VIEW_TYPES` |

### field_types

| Name | Description | Consumed by |
|---|---|---|
| `text` | Single-line text input. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `textarea` | Multi-line text input. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `number` | Numeric input. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `email` | Email input. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `tel` | Telephone input. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `url` | URL input. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `password` | Password input. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `date` | Date input. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `time` | Time input. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `datetime-local` | Local date/time input. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `select` | Single-select dropdown (catalog/options/query backed). | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `multiselect` | Multi-select input. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `autocomplete` | Searchable autocomplete backed by a query. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `checkbox` | Boolean checkbox. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `checkbox_group` | Group of checkbox options. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `radio` | Radio-button choice group. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `file` | File upload input. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `repeater` | Repeatable child-row editor. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `selection_rows` | Selectable row picker. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `static` | Read-only static/display field. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |
| `hidden` | Hidden value field. | `hms.services.qf_builder.FIELD_TYPES / form rendering` |

### query_modes

| Name | Description | Consumed by |
|---|---|---|
| `rows` | List rows from a model with projection, filters, search, order and pagination. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_MODES` |
| `single` | Load one record by lookup/context/defaults for detail/edit views. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_MODES` |
| `summary` | Aggregate counts/sums/expressions for KPIs and reports. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_MODES` |
| `compose` | Compose named sub-query sections into one payload. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_MODES` |
| `switch` | Select a query spec by parameter/context case. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_MODES` |
| `series` | Build chart series points from records. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_MODES` |
| `union` | Merge rows from multiple model/query sources. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_MODES` |
| `board` | Group records into lanes with item projection/stats. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_MODES` |
| `expand` | Expand options/rows from a model/value cross-product. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_MODES` |
| `aggregate` | Group and aggregate rows (count/sum/avg). | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_MODES` |
| `context` | Resolve page context label/value/meta for a record. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_MODES` |
| `constant` | Return constant/setting-derived data. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_MODES` |
| `service` | Bridge to a registered Python query capability after QF contract checks. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_MODES` |
| `dynamic_fields` | Project dynamic/meta-driven form fields and values. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_MODES` |

### filter_ops

| Name | Description | Consumed by |
|---|---|---|
| `eq` | Equals value. | `hms.services.qf_language filter ops / qf_builder.FILTER_OPS` |
| `ne` | Not equal to value. | `hms.services.qf_language filter ops / qf_builder.FILTER_OPS` |
| `like` | Case-insensitive contains/LIKE match. | `hms.services.qf_language filter ops / qf_builder.FILTER_OPS` |
| `in` | Value is in a list/set. | `hms.services.qf_language filter ops / qf_builder.FILTER_OPS` |
| `gte` | Greater than or equal. | `hms.services.qf_language filter ops / qf_builder.FILTER_OPS` |
| `lte` | Less than or equal. | `hms.services.qf_language filter ops / qf_builder.FILTER_OPS` |
| `gt` | Greater than. | `hms.services.qf_language filter ops / qf_builder.FILTER_OPS` |
| `lt` | Less than. | `hms.services.qf_language filter ops / qf_builder.FILTER_OPS` |
| `period` | Named period window (today/week/upcoming). | `hms.services.qf_language filter ops / qf_builder.FILTER_OPS` |
| `in_query` | Value is in a subquery result. | `hms.services.qf_language filter ops / qf_builder.FILTER_OPS` |
| `exists` | Related rows exist (relation existence filter). | `hms.services.qf_language filter ops / qf_builder.FILTER_OPS` |
| `empty` | Related rows do not exist / relation is empty. | `hms.services.qf_language filter ops / qf_builder.FILTER_OPS` |

### command_operations

| Name | Description | Consumed by |
|---|---|---|
| `create` | Create a new record. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_OPERATIONS` |
| `update` | Update an existing record resolved by lookup. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_OPERATIONS` |
| `upsert` | Create or update by lookup/unique/upsert key. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_OPERATIONS` |
| `delete` | Delete a record. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_OPERATIONS` |
| `soft_delete` | Mark a record inactive/deleted without hard delete. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_OPERATIONS` |
| `settings` | Upsert declared system settings keys/values. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_OPERATIONS` |
| `service` | Bridge to a registered Python command capability after QF contract checks. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_OPERATIONS` |

### action_types

| Name | Description | Consumed by |
|---|---|---|
| `command` | Submit to a QF command/action spec. | `hms.services.pages / qf_builder.ACTION_TYPES` |
| `link` | Navigate to a page/tab with params. | `hms.services.pages / qf_builder.ACTION_TYPES` |
| `route` | Navigate to a named route/endpoint. | `hms.services.pages / qf_builder.ACTION_TYPES` |
| `endpoint` | Call/render a named endpoint. | `hms.services.pages / qf_builder.ACTION_TYPES` |
| `menu` | Menu/navigation action. | `hms.services.pages / qf_builder.ACTION_TYPES` |
| `modal` | Open a modal action target. | `hms.services.pages / qf_builder.ACTION_TYPES` |

### widget_types

| Name | Description | Consumed by |
|---|---|---|
| `metric` | Headline KPI metric from a summary query value/expression. | `hms.services.qf_language.WIDGET_TYPES / pages.resolve_widgets` |
| `list` | Compact list/table widget. | `hms.services.qf_language.WIDGET_TYPES / pages.resolve_widgets` |
| `chart` | Chart widget from query series/rows. | `hms.services.qf_language.WIDGET_TYPES / pages.resolve_widgets` |
| `detail` | Record detail card widget. | `hms.services.qf_language.WIDGET_TYPES / pages.resolve_widgets` |
| `quick_actions` | Action button group. | `hms.services.qf_language.WIDGET_TYPES / pages.resolve_widgets` |
| `custom` | Sandboxed custom widget rendered by published widget key. | `hms.services.qf_language.WIDGET_TYPES / pages.resolve_widgets` |

### page_statuses

| Name | Description | Consumed by |
|---|---|---|
| `draft` | Draft page; not treated as published. | `hms.services.pages.sync_pages / qf_builder.PAGE_STATUSES` |
| `published` | Published page available to users. | `hms.services.pages.sync_pages / qf_builder.PAGE_STATUSES` |
| `archived` | Archived/inactive page definition. | `hms.services.pages.sync_pages / qf_builder.PAGE_STATUSES` |

### column_types

| Name | Description | Consumed by |
|---|---|---|
| `integer` | Integer column. | `hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES` |
| `bigint` | Big integer column. | `hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES` |
| `string` | Variable-length string (default length). | `hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES` |
| `string(40)` | String up to 40 chars. | `hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES` |
| `string(80)` | String up to 80 chars. | `hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES` |
| `string(120)` | String up to 120 chars. | `hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES` |
| `string(255)` | String up to 255 chars. | `hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES` |
| `text` | Long text column. | `hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES` |
| `boolean` | Boolean column. | `hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES` |
| `date` | Date column. | `hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES` |
| `time` | Time column. | `hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES` |
| `timestamp` | Timestamp column. | `hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES` |
| `datetime` | Date/time column. | `hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES` |
| `float` | Floating point number. | `hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES` |
| `numeric` | Numeric/decimal column. | `hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES` |
| `numeric(12,2)` | Numeric(12,2) money/amount column. | `hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES` |
| `json` | JSON column. | `hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES` |
| `blob` | Binary blob column. | `hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES` |

## Key groups

### page

| Key | Type | Default | Description | Consumed by |
|---|---|---|---|---|
| `key` | `string` | `omitted` | Stable page key (dot-namespaced). | `hms.services.pages.load_page_file/validate_page` |
| `version` | `int` | `required` | Definition version number. | `hms.services.pages.load_page_file/validate_page` |
| `status` | `enum` | `draft (published by sync)` | Page status (draft/published/archived). | `hms.services.pages.load_page_file/validate_page` |
| `name` | `string` | `omitted` | Human page name. | `hms.services.pages.load_page_file/validate_page` |
| `description` | `string` | `omitted` | Page description. | `hms.services.pages.load_page_file/validate_page` |
| `page` | `object` | `omitted` | Page shell config (title, actions, tabs, header_widgets). | `hms.services.pages.load_page_file/validate_page` |
| `views` | `map` | `omitted` | Map of view id to view definition. | `hms.services.pages.load_page_file/validate_page` |
| `queries` | `map` | `omitted` | Map of query id to declarative query spec. | `hms.services.pages.load_page_file/validate_page` |
| `commands` | `map` | `omitted` | Map of command id to declarative command spec. | `hms.services.pages.load_page_file/validate_page` |
| `actions` | `map` | `omitted` | Map of action id to action definition. | `hms.services.pages.load_page_file/validate_page` |
| `widgets` | `map` | `omitted` | Map of widget name to widget definition. | `hms.services.pages.load_page_file/validate_page` |
| `exports` | `map` | `omitted` | Map of export id to export definition. | `hms.services.pages.load_page_file/validate_page` |
| `field_sets` | `map` | `omitted` | Reusable named field lists. | `hms.services.pages.load_page_file/validate_page` |
| `definitions` | `map` | `omitted` | Reusable local definitions for use/with expansion. | `hms.services.pages.load_page_file/validate_page` |

### tab

| Key | Type | Default | Description | Consumed by |
|---|---|---|---|---|
| `key` | `string` | `omitted` | Stable tab identifier used in URLs/params. | `hms.services.pages / qf_builder.TAB_KEYS` |
| `label` | `string` | `omitted` | Human label shown in the tab bar. | `hms.services.pages / qf_builder.TAB_KEYS` |
| `icon` | `string` | `omitted` | Optional icon class/name. | `hms.services.pages / qf_builder.TAB_KEYS` |
| `view` | `string` | `omitted` | View id rendered by this tab. | `hms.services.pages / qf_builder.TAB_KEYS` |
| `permission` | `string\|object` | `omitted` | Permission required to see/use the tab. | `hms.services.pages / qf_builder.TAB_KEYS` |
| `default` | `bool` | `false` | Marks the default active tab. | `hms.services.pages / qf_builder.TAB_KEYS` |
| `hidden` | `bool` | `false` | Hides tab from navigation (still routable when allowed). | `hms.services.pages / qf_builder.TAB_KEYS` |
| `subtabs` | `list` | `omitted` | Nested subtabs under this tab. | `hms.services.pages / qf_builder.TAB_KEYS` |
| `params` | `object` | `omitted` | Static params merged when opening tab. | `hms.services.pages / qf_builder.TAB_KEYS` |
| `badge` | `object` | `omitted` | Badge/count config for the tab label. | `hms.services.pages / qf_builder.TAB_KEYS` |
| `description` | `string` | `omitted` | Optional description/help text. | `hms.services.pages / qf_builder.TAB_KEYS` |

### view

| Key | Type | Default | Description | Consumed by |
|---|---|---|---|---|
| `type` | `enum` | `omitted` | View type (see View types). | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `query` | `any` | `omitted` | Query id providing view data. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `action` | `any` | `omitted` | Action id used by form submissions. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `start_action` | `any` | `omitted` | Action id used to start a workflow/process. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `permission` | `any` | `omitted` | Permission required to render the view. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `title` | `any` | `omitted` | View title/heading. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `layout` | `any` | `omitted` | Layout variant/hint. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `group_by` | `any` | `omitted` | Field used to group rows/items. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `group_unit` | `any` | `omitted` | Grouping unit (e.g. date grouping). | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `summary_query` | `any` | `omitted` | Query id for summary/metric strip. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `summary_layout` | `any` | `omitted` | Layout for summary strip. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `search` | `any` | `omitted` | Search config/fields. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `filters` | `list\|object` | `omitted` | Filter definitions for the view. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `columns` | `list` | `omitted` | Column definitions for list/table rendering. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `fields` | `list` | `omitted` | Field definitions for forms/details. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `details` | `any` | `omitted` | Declarative row/detail expansion config. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `card` | `any` | `omitted` | Card template/config for board/timeline items. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `row_page` | `any` | `omitted` | Target page for row navigation. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `row_endpoint` | `any` | `omitted` | Target endpoint for row navigation. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `row_tab` | `any` | `omitted` | Target tab for row navigation. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `row_param` | `any` | `omitted` | Query param name carrying row identity. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `row_key` | `any` | `omitted` | Row field used as row identity value. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `row_label` | `any` | `omitted` | Label for row action/link. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `row_actions` | `any` | `omitted` | Per-row actions. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `row_links` | `any` | `omitted` | Per-row links. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `empty` | `any` | `omitted` | Empty-state text. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `submit` | `any` | `omitted` | Submit button label. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `cancel_page` | `any` | `omitted` | Page to navigate to on cancel. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `hidden` | `any` | `omitted` | Hides view from normal navigation. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `context` | `any` | `omitted` | Context binding requirements/labels. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `context_values` | `any` | `omitted` | Static/derived context values. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `charts` | `any` | `omitted` | Chart configs for report/dashboard views. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `series` | `any` | `omitted` | Series config for chart views. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `lanes` | `any` | `omitted` | Lane definitions for board views. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `sections` | `any` | `omitted` | Section blocks inside composite views. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `tabs` | `any` | `omitted` | Nested tabs inside a view (where supported). | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `permission_message` | `any` | `omitted` | Message shown when permission is missing. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `actions` | `any` | `omitted` | View-level actions. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `options` | `any` | `omitted` | View options/config. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `banner` | `any` | `omitted` | Banner/message config. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `description` | `any` | `omitted` | Description/help text. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `expandable` | `any` | `omitted` | Enables row/detail expansion. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `metrics` | `any` | `omitted` | Metric widget/list config. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `back_page` | `any` | `omitted` | Back-navigation target page. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `action_url` | `any` | `omitted` | Explicit action URL. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `item_label` | `any` | `omitted` | Label for item links. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `item_page` | `any` | `omitted` | Target page for item links. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `item_param` | `any` | `omitted` | Param name for item links. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `summary` | `any` | `omitted` | Summary config block. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `chart` | `any` | `omitted` | Single chart config. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `table` | `any` | `omitted` | Table config block. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `widgets` | `list` | `omitted` | Widget refs/defs rendered by the view. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |
| `widget` | `any` | `omitted` | Single widget ref/def rendered by the view. | `hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS` |

### field

| Key | Type | Default | Description | Consumed by |
|---|---|---|---|---|
| `key` | `string` | `omitted` | Field key / payload name. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `label` | `string` | `omitted` | Human label. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `type` | `enum` | `omitted` | Field type (see Field types). | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `required` | `bool\|object` | `omitted` | Field is required. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `col` | `int` | `omitted` | Column width (grid span). | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `section` | `any` | `omitted` | Form section/group label. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `icon` | `any` | `omitted` | Icon hint. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `help` | `any` | `omitted` | Help text. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `value` | `any` | `omitted` | Default/static value. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `placeholder` | `any` | `omitted` | Placeholder text. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `rows` | `any` | `omitted` | Textarea rows. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `options` | `list\|object` | `omitted` | Static options or catalog/options spec. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `options_query` | `any` | `omitted` | Query id providing options. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `options_value` | `any` | `omitted` | Option value field. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `options_label` | `any` | `omitted` | Option label field. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `options_params` | `any` | `omitted` | Params passed to options query. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `depends_on` | `any` | `omitted` | Field dependency for dynamic options. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `free_text` | `any` | `omitted` | Allow free-text entry alongside options. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `live` | `any` | `omitted` | Live/auto-submit behavior. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `fill` | `any` | `omitted` | Auto-fill mapping. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `permission` | `any` | `omitted` | Permission required for field visibility/use. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `edit_permission` | `any` | `omitted` | Permission required to edit. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `required_permission` | `any` | `omitted` | Permission that makes field required. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `fixed_by_permission` | `any` | `omitted` | Permission that fixes/locks value. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `readonly_by_permission` | `any` | `omitted` | Permission that makes field read-only. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `required_by_permission` | `any` | `omitted` | Permission that controls required state. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `options_by_permission` | `any` | `omitted` | Permission-filtered options mapping. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `options_permission` | `any` | `omitted` | Permission for options loading. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `field_rules` | `any` | `omitted` | Declarative rule constraints. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `access` | `any` | `omitted` | Access control config. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `hidden` | `any` | `omitted` | Hide field. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `readonly` | `any` | `omitted` | Read-only field. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `multiple` | `any` | `omitted` | Allow multiple values. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `size` | `any` | `omitted` | Input size hint. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `name` | `any` | `omitted` | HTML/input name override. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `name_prefix` | `any` | `omitted` | Name prefix for repeated inputs. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `fields` | `any` | `omitted` | Nested field definitions (repeater/selection rows). | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `row_inputs` | `any` | `omitted` | Row input config for selection rows. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `label_column` | `any` | `omitted` | Label column key. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `search_placeholder` | `any` | `omitted` | Search input placeholder. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `format` | `any` | `omitted` | Display format. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `width` | `any` | `omitted` | Column width hint. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `align` | `any` | `omitted` | Alignment hint. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `sortable` | `any` | `omitted` | Sortable column. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `default` | `any` | `omitted` | Default value. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `filter` | `any` | `omitted` | Filter config. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `empty` | `any` | `omitted` | Empty-state text. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `banner` | `any` | `omitted` | Banner config. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `expandable` | `any` | `omitted` | Expandable row/detail config. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `group_unit` | `any` | `omitted` | Grouping unit. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `metrics` | `any` | `omitted` | Metrics config. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `back_page` | `any` | `omitted` | Back page target. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `action_url` | `any` | `omitted` | Action URL. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `item_label` | `any` | `omitted` | Item label. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `item_page` | `any` | `omitted` | Item page target. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `item_param` | `any` | `omitted` | Item param name. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `summary_layout` | `any` | `omitted` | Summary layout. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `chart` | `any` | `omitted` | Chart config. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `table` | `any` | `omitted` | Table config. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |
| `row_endpoint` | `any` | `omitted` | Row endpoint target. | `pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS` |

### query

| Key | Type | Default | Description | Consumed by |
|---|---|---|---|---|
| `permission` | `any` | `omitted` | Permission required to run the query. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `model` | `string\|object` | `omitted` | Model/table name (or dynamic model spec). | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `service` | `any` | `omitted` | Registered Python service/query name for service bridge. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `service_name` | `any` | `omitted` | Alternate service name key. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `rows` | `object` | `omitted` | Row projection mapping for list rows. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `single` | `any` | `omitted` | Single-record lookup/default spec. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `summary` | `any` | `omitted` | Summary aggregate spec. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `compose` | `any` | `omitted` | Named composed sub-query specs. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `switch` | `any` | `omitted` | Case-switched query specs. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `series` | `any` | `omitted` | Series/chart query spec. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `union` | `any` | `omitted` | Union source specs. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `board` | `any` | `omitted` | Board lanes/grouping spec. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `expand` | `any` | `omitted` | Option/row expansion spec. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `aggregate` | `any` | `omitted` | Grouping/aggregation spec. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `context` | `any` | `omitted` | Context resolution spec. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `constant` | `any` | `omitted` | Constant payload spec. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `filters` | `list` | `omitted` | Declarative filters. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `search` | `list` | `omitted` | Searchable fields. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `search_param` | `any` | `omitted` | Request param name for search term. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `search_from` | `any` | `omitted` | Fields used to derive search options. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `order` | `list` | `omitted` | Order clauses. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `limit` | `int` | `omitted` | Max rows/points. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `offset` | `any` | `omitted` | Offset for pagination. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `paginate` | `bool` | `omitted` | Enable pagination (or false to disable). | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `rows_only` | `any` | `omitted` | Return rows array only. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `distinct` | `any` | `omitted` | Distinct/dedupe spec. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `lookups` | `any` | `omitted` | Related lookups to attach per row/record. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `relations` | `any` | `omitted` | Relation projections/aggregates. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `counts` | `any` | `omitted` | Count aggregates. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `relation_aggregates` | `any` | `omitted` | Relation aggregate specs. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `computed` | `any` | `omitted` | Computed field expressions. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `chips` | `any` | `omitted` | Chip/badge projection spec. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `dynamic` | `any` | `omitted` | Dynamic/meta-driven behavior. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `row_class` | `any` | `omitted` | Row CSS/class expression mapping. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `prepend_rows` | `any` | `omitted` | Static rows prepended to results. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `extra_rows` | `any` | `omitted` | Static rows appended to results. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `post_filters` | `any` | `omitted` | Filters applied after row projection. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `fallback` | `any` | `omitted` | Fallback query spec when primary is empty/missing. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `fallback_when` | `any` | `omitted` | Condition for fallback. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `ensure` | `any` | `omitted` | Seeder/dictionary ensure hook before query. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `group_by` | `any` | `omitted` | Grouping field(s). | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `key` | `any` | `omitted` | Key field name. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `index` | `any` | `omitted` | Index/key config. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |
| `dynamic_fields` | `any` | `omitted` | Dynamic form field projection spec. | `hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS` |

### command

| Key | Type | Default | Description | Consumed by |
|---|---|---|---|---|
| `operation` | `enum` | `omitted` | Command operation (see Command operations). | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `model` | `any` | `omitted` | Target model/table. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `service` | `any` | `omitted` | Registered Python command service for service bridge. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `service_name` | `any` | `omitted` | Alternate service name key. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `permission` | `any` | `omitted` | Permission required to run command. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `all_permissions` | `any` | `omitted` | All listed permissions required. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `any_permissions` | `any` | `omitted` | Any listed permission required. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `fields` | `object` | `omitted` | Field mappings/transforms written to model. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `set` | `any` | `omitted` | Static/expr values set on model. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `defaults` | `any` | `omitted` | Default values applied when missing. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `required` | `list` | `omitted` | Required input field names. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `validate` | `any` | `omitted` | Validation rules/expressions. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `validate_fields` | `any` | `omitted` | Field-level validation specs. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `key` | `any` | `omitted` | Generated key/slug spec. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `unique` | `any` | `omitted` | Uniqueness constraints. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `unique_error` | `any` | `omitted` | Error message for uniqueness violation. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `upsert` | `bool` | `omitted` | Enable upsert behavior. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `upsert_key` | `any` | `omitted` | Tuple/key fields for upsert lookup. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `lookup` | `any` | `omitted` | Lookup spec for target record. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `related` | `any` | `omitted` | Related record writes. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `children` | `list` | `omitted` | Child record creation specs. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `audit` | `any` | `omitted` | Audit record config. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `events` | `list` | `omitted` | Domain events to emit. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `session` | `any` | `omitted` | Session set/clear side effects. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `result` | `any` | `omitted` | Result payload mapping. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `settings` | `any` | `omitted` | Settings entries for settings operation. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `not_found` | `any` | `omitted` | Not-found error message. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `active_field` | `any` | `omitted` | Field used for soft-delete active flag. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |
| `expression_fields` | `any` | `omitted` | Fields evaluated as expressions. | `hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS` |

### action

| Key | Type | Default | Description | Consumed by |
|---|---|---|---|---|
| `command` | `any` | `omitted` | Command id to execute. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `command_spec` | `any` | `omitted` | Inline command spec. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `permission` | `any` | `omitted` | Permission required. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `all_permissions` | `any` | `omitted` | All listed permissions required. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `any_permissions` | `any` | `omitted` | Any listed permission required. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `required` | `any` | `omitted` | Required params/inputs. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `message` | `any` | `omitted` | Success/message text. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `redirect` | `any` | `omitted` | Redirect target after action. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `type` | `enum` | `omitted` | Action type. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `label` | `any` | `omitted` | Action label. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `icon` | `any` | `omitted` | Action icon. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `variant` | `any` | `omitted` | Visual variant. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `page` | `any` | `omitted` | Target page key. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `tab` | `any` | `omitted` | Target tab key. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `params` | `object` | `omitted` | Params passed to target. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `url` | `any` | `omitted` | External/internal URL. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `endpoint` | `any` | `omitted` | Endpoint name. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `confirm` | `any` | `omitted` | Confirmation prompt. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `success_url` | `any` | `omitted` | URL after success. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `hidden` | `bool` | `omitted` | Hide action. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `context` | `any` | `omitted` | Context requirements. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `method` | `any` | `omitted` | HTTP method. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |
| `style` | `any` | `omitted` | Style hint. | `hms.services.pages action resolution / qf_builder.ACTION_KEYS` |

### export

| Key | Type | Default | Description | Consumed by |
|---|---|---|---|---|
| `query` | `any` | `omitted` | Query id providing export rows. | `hms.services.pages.run_page_export / qf_builder.EXPORT_KEYS` |
| `format` | `any` | `omitted` | Export format (e.g. csv). | `hms.services.pages.run_page_export / qf_builder.EXPORT_KEYS` |
| `filename` | `any` | `omitted` | Download filename. | `hms.services.pages.run_page_export / qf_builder.EXPORT_KEYS` |
| `permission` | `any` | `omitted` | Permission required to export. | `hms.services.pages.run_page_export / qf_builder.EXPORT_KEYS` |
| `title` | `any` | `omitted` | Export title. | `hms.services.pages.run_page_export / qf_builder.EXPORT_KEYS` |
| `columns` | `list` | `omitted` | Export columns. | `hms.services.pages.run_page_export / qf_builder.EXPORT_KEYS` |

### widget_common

| Key | Type | Default | Description | Consumed by |
|---|---|---|---|---|

## Widget type keys

### metric

| Key | Type | Default | Description |
|---|---|---|---|
| `query` | `any` | `omitted` | Summary query id. |
| `value` | `any` | `omitted` | Field/key in query result to display. |
| `expr` | `any` | `omitted` | Expression to compute value. |
| `format` | `any` | `omitted` | Display format. |
| `variant` | `any` | `omitted` | Visual variant. |
| `empty` | `any` | `omitted` | Empty-state value/text. |

### chart

| Key | Type | Default | Description |
|---|---|---|---|
| `query` | `any` | `omitted` | Series/rows query id. |
| `x` | `any` | `omitted` | X-axis field. |
| `y` | `any` | `omitted` | Y-axis field. |

### detail

| Key | Type | Default | Description |
|---|---|---|---|
| `query` | `any` | `omitted` | Single-record query id. |
| `fields` | `any` | `omitted` | Detail fields to render. |
| `empty` | `any` | `omitted` | Empty-state text. |

### quick_actions

| Key | Type | Default | Description |
|---|---|---|---|
| `actions` | `any` | `omitted` | Action buttons/links. |

### custom

| Key | Type | Default | Description |
|---|---|---|---|
| `key` | `any` | `omitted` | Published custom widget key. |
| `query` | `any` | `omitted` | Optional query id for widget data. |

## Expression functions

| Function | Description |
|---|---|
| `abs` | Absolute value. |
| `any` | True if any item is truthy. |
| `audit_detail` | Render audit detail payload as readable text. |
| `coalesce` | Return first non-empty value. |
| `datetime` | Combine/parse datetime values. |
| `days_ago` | Date N days ago. |
| `days_between` | Whole-day difference between two dates. |
| `elapsed` | Human elapsed time from a datetime. |
| `enabled_keys` | Extract enabled keys from a mapping/list. |
| `first_where` | Return first item matching condition. |
| `isinstance` | Type check (restricted). |
| `join` | Join values with separator. |
| `join_parts` | Join non-empty parts. |
| `lower` | Lowercase string. |
| `max` | Maximum value. |
| `min` | Minimum value. |
| `money` | Format number as money string. |
| `page_url` | Build a QF page URL. |
| `parse_days` | Parse day schedule expressions. |
| `period_range` | Resolve a named period to start/end range. |
| `round` | Round number. |
| `setting` | Read a system setting value. |
| `sum` | Sum numeric values. |
| `summary` | Render summary text. |
| `today` | Current date. |
| `upper` | Uppercase string. |
| `user_name` | Render user display name. |

## Formatters

| Formatter | Description |
|---|---|
| `money` | Format number as money (2 decimals). |
| `number` | Format number with trimming of trailing zeros. |
| `date` | Format date/datetime as YYYY-MM-DD. |
| `datetime` | Format datetime as ISO-like display string. |
| `title` | Title-case/label formatting. |
| `bool` | Render boolean as Yes/No. |
| `patient` | Render patient display name with privacy-aware context. |
| `choices` | Map raw value through a choices mapping. |
| `catalog` | Resolve code/value to catalog item label. |

## Schema vocabulary

- Type names: `bigint`, `blob`, `boolean`, `date`, `datetime`, `float`, `integer`, `json`, `numeric`, `string`, `text`, `time`, `timestamp`
- Column keys: `autoincrement`, `default`, `index`, `nullable`, `primary_key`, `server_default`, `type`, `unique`
- Table keys: `columns`, `description`, `foreign_keys`, `indexes`, `unique_constraints`
- Index keys: `columns`, `name`, `unique`
- Foreign key keys: `columns`, `name`, `ondelete`, `onupdate`, `target`

## Catalogs

### HMS pages (42)

| File | Key | Name | Status | Views | Queries | Commands |
|---|---|---|---|---:|---:|---:|
| `admin_qf_pages.yaml` | `admin.qf_pages` | QF pages | `published` | 1 | 0 | 0 |
| `care_chat.yaml` | `care.chat` | Chat | `published` | 2 | 1 | 2 |
| `care_worklists.yaml` | `care.worklists` | Worklists | `published` | 11 | 3 | 2 |
| `clinical_appointments.yaml` | `clinical.appointments` | Appointments | `published` | 3 | 2 | 2 |
| `clinical_beds.yaml` | `clinical.beds` | Bed management | `published` | 12 | 14 | 6 |
| `clinical_bloodbank.yaml` | `clinical.bloodbank` | Blood bank | `published` | 3 | 1 | 5 |
| `clinical_bloodbank_inventory.yaml` | `clinical.bloodbank_inventory` | Blood inventory | `published` | 5 | 5 | 5 |
| `clinical_clinics.yaml` | `clinical.clinics` | Clinics | `published` | 6 | 4 | 4 |
| `clinical_criticalcare.yaml` | `clinical.criticalcare` | Critical care | `published` | 7 | 9 | 4 |
| `clinical_dialysis.yaml` | `clinical.dialysis` | Hemodialysis | `published` | 8 | 6 | 5 |
| `clinical_lab_pipeline.yaml` | `clinical.lab_pipeline` | Lab pipeline | `published` | 5 | 3 | 6 |
| `clinical_labs.yaml` | `clinical.labs` | Laboratory | `published` | 4 | 4 | 3 |
| `clinical_leave.yaml` | `clinical.leave` | Doctor leave | `published` | 2 | 1 | 1 |
| `clinical_medications.yaml` | `clinical.medications` | Bulk prescribing | `published` | 1 | 0 | 1 |
| `clinical_pharmacy.yaml` | `clinical.pharmacy` | Pharmacy | `published` | 6 | 7 | 4 |
| `clinical_queue.yaml` | `clinical.queue` | Service queue | `published` | 1 | 1 | 3 |
| `clinical_radiology.yaml` | `clinical.radiology` | Radiology | `published` | 7 | 4 | 4 |
| `clinical_radiology_reports.yaml` | `clinical.radiology_reports` | Radiology reports | `published` | 4 | 4 | 2 |
| `clinical_records.yaml` | `clinical.records` | Medical records | `published` | 5 | 5 | 3 |
| `clinical_referrals.yaml` | `clinical.referrals` | Referrals | `published` | 5 | 2 | 1 |
| `clinical_results.yaml` | `clinical.results` | Investigation results | `published` | 2 | 1 | 1 |
| `clinical_surgery.yaml` | `clinical.surgery` | Operating theatre | `published` | 5 | 7 | 8 |
| `clinical_vitals.yaml` | `clinical.vitals` | Vital signs | `published` | 3 | 3 | 1 |
| `core_data.yaml` | `core.data` | Dynamic records | `published` | 4 | 4 | 3 |
| `core_tables.yaml` | `core.tables` | Table builder | `published` | 8 | 5 | 7 |
| `emergency_admissions.yaml` | `emergency.admissions` | Admissions | `published` | 5 | 3 | 5 |
| `emergency_board.yaml` | `emergency.board` | Emergency board | `published` | 9 | 3 | 6 |
| `emergency_encounters.yaml` | `emergency.encounters` | Outpatient and home encounters | `published` | 4 | 4 | 1 |
| `financial_billing.yaml` | `financial.billing` | Billing | `published` | 12 | 9 | 7 |
| `forms_builder.yaml` | `forms.builder` | Forms | `published` | 11 | 9 | 8 |
| `home_dashboard.yaml` | `home.dashboard` | Dashboard | `published` | 3 | 2 | 0 |
| `operations_equipment.yaml` | `operations.equipment` | Equipment | `published` | 5 | 5 | 2 |
| `operations_housekeeping.yaml` | `operations.housekeeping` | Housekeeping | `published` | 4 | 4 | 3 |
| `patient_list.yaml` | `patient.list` | Patients | `published` | 0 | 0 | 0 |
| `patient_workspace.yaml` | `patient.workspace` | Patient workspace | `published` | 23 | 18 | 11 |
| `rcm_overview.yaml` | `rcm.overview` | Revenue cycle | `published` | 13 | 8 | 10 |
| `reports_overview.yaml` | `reports.overview` | Reports | `published` | 10 | 9 | 1 |
| `settings_catalogs.yaml` | `settings.catalogs` | Clinical catalogs | `published` | 6 | 5 | 4 |
| `settings_operations.yaml` | `settings.operations` | Operations settings | `published` | 1 | 1 | 1 |
| `settings_organisation.yaml` | `settings.organisation` | Organisation settings | `published` | 1 | 0 | 0 |
| `staff_directory.yaml` | `staff.directory` | Staff and roles | `published` | 7 | 5 | 6 |
| `system_admin.yaml` | `system.admin` | System administration | `published` | 16 | 13 | 11 |

### Shared fragments (2)

| File | Definitions | Widgets | Queries | Commands |
|---|---:|---:|---:|---:|
| `_global.yaml` | 0 | 0 | 46 | 0 |
| `_shared.yaml` | 6 | 0 | 0 | 0 |

### Schema tables (83)

| Table | Columns | File |
|---|---:|---|
| `blood_units` | 12 | `qf/db/tables/blood.yaml` |
| `blood_crossmatches` | 12 | `qf/db/tables/blood.yaml` |
| `care_units` | 8 | `qf/db/tables/care.yaml` |
| `care_episodes` | 17 | `qf/db/tables/care.yaml` |
| `care_observations` | 15 | `qf/db/tables/care.yaml` |
| `audit_logs` | 10 | `qf/db/tables/core.yaml` |
| `catalog_items` | 8 | `qf/db/tables/core.yaml` |
| `catalogs` | 8 | `qf/db/tables/core.yaml` |
| `menu_items` | 16 | `qf/db/tables/core.yaml` |
| `meta_fields` | 21 | `qf/db/tables/core.yaml` |
| `meta_relationships` | 10 | `qf/db/tables/core.yaml` |
| `meta_tables` | 13 | `qf/db/tables/core.yaml` |
| `modules` | 12 | `qf/db/tables/core.yaml` |
| `quick_actions` | 14 | `qf/db/tables/core.yaml` |
| `roles` | 9 | `qf/db/tables/core.yaml` |
| `system_settings` | 5 | `qf/db/tables/core.yaml` |
| `users` | 14 | `qf/db/tables/core.yaml` |
| `drawing_annotations` | 9 | `qf/db/tables/core.yaml` |
| `file_uploads` | 14 | `qf/db/tables/core.yaml` |
| `form_field_values` | 7 | `qf/db/tables/core.yaml` |
| `form_fields` | 16 | `qf/db/tables/core.yaml` |
| `form_sections` | 8 | `qf/db/tables/core.yaml` |
| `form_submissions` | 9 | `qf/db/tables/core.yaml` |
| `form_templates` | 12 | `qf/db/tables/core.yaml` |
| `qrokflow_pages` | 10 | `qf/db/tables/core.yaml` |
| `qrokflow_widgets` | 16 | `qf/db/tables/core.yaml` |
| `workflow_attachments` | 13 | `qf/db/tables/core.yaml` |
| `workflow_definitions` | 10 | `qf/db/tables/core.yaml` |
| `workflow_events` | 8 | `qf/db/tables/core.yaml` |
| `workflow_instances` | 15 | `qf/db/tables/core.yaml` |
| `workflow_tasks` | 13 | `qf/db/tables/core.yaml` |
| `dialysis_machines` | 10 | `qf/db/tables/dialysis.yaml` |
| `dialysis_sessions` | 20 | `qf/db/tables/dialysis.yaml` |
| `equipment_assets` | 17 | `qf/db/tables/equipment.yaml` |
| `equipment_maintenance` | 10 | `qf/db/tables/equipment.yaml` |
| `clinics` | 11 | `qf/db/tables/healthcare.yaml` |
| `clinic_holidays` | 5 | `qf/db/tables/healthcare.yaml` |
| `clinical_codes` | 7 | `qf/db/tables/healthcare.yaml` |
| `appointments` | 14 | `qf/db/tables/healthcare.yaml` |
| `beds` | 11 | `qf/db/tables/healthcare.yaml` |
| `blood_requests` | 12 | `qf/db/tables/healthcare.yaml` |
| `clinical_certificates` | 8 | `qf/db/tables/healthcare.yaml` |
| `encounter_events` | 6 | `qf/db/tables/healthcare.yaml` |
| `encounters` | 27 | `qf/db/tables/healthcare.yaml` |
| `lab_test_types` | 10 | `qf/db/tables/healthcare.yaml` |
| `laboratory_tests` | 13 | `qf/db/tables/healthcare.yaml` |
| `medical_records` | 15 | `qf/db/tables/healthcare.yaml` |
| `nursing_order_logs` | 6 | `qf/db/tables/healthcare.yaml` |
| `nursing_orders` | 11 | `qf/db/tables/healthcare.yaml` |
| `patient_profile_entries` | 12 | `qf/db/tables/healthcare.yaml` |
| `patients` | 22 | `qf/db/tables/healthcare.yaml` |
| `radiology_exams` | 9 | `qf/db/tables/healthcare.yaml` |
| `radiology_orders` | 16 | `qf/db/tables/healthcare.yaml` |
| `referrals` | 20 | `qf/db/tables/healthcare.yaml` |
| `result_views` | 11 | `qf/db/tables/healthcare.yaml` |
| `rooms` | 7 | `qf/db/tables/healthcare.yaml` |
| `service_queues` | 12 | `qf/db/tables/healthcare.yaml` |
| `vital_observations` | 17 | `qf/db/tables/healthcare.yaml` |
| `wards` | 7 | `qf/db/tables/healthcare.yaml` |
| `medication_administrations` | 13 | `qf/db/tables/healthcare.yaml` |
| `medications` | 8 | `qf/db/tables/healthcare.yaml` |
| `pharmacy_dispenses` | 21 | `qf/db/tables/healthcare.yaml` |
| `pharmacy_stock` | 9 | `qf/db/tables/healthcare.yaml` |
| `pharmacy_stock_movements` | 10 | `qf/db/tables/healthcare.yaml` |
| `billing` | 13 | `qf/db/tables/healthcare.yaml` |
| `charge_rules` | 6 | `qf/db/tables/healthcare.yaml` |
| `claim_events` | 7 | `qf/db/tables/healthcare.yaml` |
| `claim_lines` | 8 | `qf/db/tables/healthcare.yaml` |
| `claims` | 16 | `qf/db/tables/healthcare.yaml` |
| `payers` | 6 | `qf/db/tables/healthcare.yaml` |
| `payments` | 14 | `qf/db/tables/healthcare.yaml` |
| `prior_authorizations` | 13 | `qf/db/tables/healthcare.yaml` |
| `service_catalog` | 7 | `qf/db/tables/healthcare.yaml` |
| `chat_messages` | 6 | `qf/db/tables/healthcare.yaml` |
| `chat_participants` | 5 | `qf/db/tables/healthcare.yaml` |
| `chat_rooms` | 9 | `qf/db/tables/healthcare.yaml` |
| `housekeeping_tasks` | 14 | `qf/db/tables/housekeeping.yaml` |
| `lab_specimens` | 19 | `qf/db/tables/lab.yaml` |
| `radiology_reports` | 9 | `qf/db/tables/radiology_reports.yaml` |
| `surgery_cases` | 22 | `qf/db/tables/surgery.yaml` |
| `surgery_team` | 5 | `qf/db/tables/surgery.yaml` |
| `surgery_checklist` | 8 | `qf/db/tables/surgery.yaml` |
| `surgery_notes` | 6 | `qf/db/tables/surgery.yaml` |

### Example apps

- `warehouse_erp` (`examples/warehouse_erp`): pages=10, tables=2
  - pages: `_global.yaml`, `_shared.yaml`, `home_dashboard.yaml`, `items.yaml`, `partners.yaml`, `purchase_orders.yaml`, `sales_orders.yaml`, `shipments.yaml`, `stock.yaml`, `warehouses.yaml`
  - tables: `core.yaml`, `warehouse.yaml`

## Examples

### Minimal page with list and form views (page-minimal)

A complete page definition with tabs, a list view, a form view, native query and command.

```yaml
key: demo.items
version: 1
status: published
name: Items
page:
  title: Items
  actions:
    - {type: link, label: New item, page: demo.items, tab: new, permission: manage_data}
  tabs:
    - {key: list, label: Items, view: items.list, default: true, permission: view_dashboard}
    - {key: new, label: New item, view: items.new, hidden: true, permission: manage_data}
views:
  items.list:
    type: list
    query: demo.items
    columns:
      - {key: name, label: Name}
      - {key: is_active, label: Active, format: bool}
    empty: No items yet.
  items.new:
    type: form
    action: demo.item.create
    submit: Create item
    cancel_page: demo.items
    fields:
      - {key: name, label: Name, type: text, required: true}
      - {key: is_active, label: Active, type: checkbox, value: '1'}
queries:
  demo.items:
    model: Item
    rows:
      id: id
      name: name
      is_active: is_active
    order: [{field: name, dir: asc}]
commands:
  demo.item.create:
    operation: create
    model: Item
    required: [name]
    fields:
      name: {field: name, transform: strip}
      is_active: {field: is_active, transform: bool}
actions:
  demo.item.create:
    command: demo.item.create
    permission: manage_data
    message: Item created.
    redirect: {page: demo.items}
```

### Dashboard widgets (widget-dashboard)

Dashboard view with metric/list/chart/quick_actions widgets.

```yaml
widgets:
  kpi_items:
    type: metric
    title: Active items
    col: 3
    query: demo.dashboard
    value: items
    format: number
  recent_items:
    type: list
    title: Recent items
    col: 6
    query: demo.items
    columns:
      - {key: name, label: Name}
    limit: 5
    empty: No items yet.
  stock_chart:
    type: chart
    title: Stock by item
    col: 12
    query: demo.stock
    x: item_name
    y: quantity
  actions:
    type: quick_actions
    title: Quick actions
    col: 12
    actions:
      - {label: New item, page: demo.items, tab: new, variant: primary, permission: manage_data}
views:
  demo.overview:
    type: dashboard
    widgets: [kpi_items, recent_items, stock_chart, actions]
```

### Query modes (query-modes)

Examples of common query modes (rows, single, summary, aggregate).

```yaml
queries:
  demo.items:
    model: Item
    rows:
      id: id
      name: name
    filters:
      - {param: q, field: name, op: like}
    search: [name]
    order: [{field: name, dir: asc}]
  demo.item:
    model: Item
    single:
      lookup: {param: item_id, field: id}
  demo.dashboard:
    summary:
      items: {model: Item, where: {is_active: true}}
  demo.stock_by_item:
    aggregate:
      model: StockLevel
      group_by: item_name
      sum: {quantity: quantity}
      rows:
        item_name: item_name
        quantity: quantity
```

### Command spec (command-spec)

Declarative create command with required fields, defaults, key generation and audit.

```yaml
commands:
  demo.item.create:
    operation: create
    model: Item
    required: [name]
    key: {field: code, from: name, transform: slug}
    fields:
      name: {field: name, transform: strip}
      is_active: {field: is_active, transform: bool}
    defaults:
      is_active: true
    audit: {table: items, fields: [name, is_active]}
    result: {item_id: id}
```

## Build / drift workflow

- Regenerate: `python manage.py docs-build`
- Drift check (CI/test): `python manage.py docs-check` or `tests/qf_docs.py`
- The generator is offline and deterministic; no CDN or external service is used.
- When adding a QF primitive/key/type/operator/formatter/expression function, update runtime registries and the curated descriptions in `hms/services/qf_docs.py`, then regenerate.
