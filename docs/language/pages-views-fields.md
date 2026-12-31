# Pages, views and fields

## Page shell

```yaml
key: warehouse.items
version: 1
status: published
name: Items
description: Item master and catalogue.
page:
  title: Items
  actions:
    - {type: link, label: New item, icon: 'fas fa-plus', page: warehouse.items, tab: new, variant: primary}
  header_widgets: [page_banner]   # optional, rendered above tabs on all tabs
  tabs:
    - key: list
      label: Items
      view: items.list
      permission: view_dashboard
      default: true
    - key: new
      label: New item
      view: items.new
      permission: manage_data
      hidden: true
    - key: edit
      label: Edit item
      view: items.edit
      permission: manage_data
      hidden: true
```

### Tabs and subtabs

A tab entry supports:

| Key | Meaning |
|---|---|
| `key` | unique tab id in the page |
| `label`, `icon` | tab text/icon |
| `view` | required view key in `views:` |
| `permission` | hide/deny tab without permission |
| `default: true` | initial tab |
| `hidden: true` | routable but not shown in tab bar |
| `subtabs: [{key, label, view, permission, ...}]` | nested tabs |
| `badge`, `description`, `params` | optional display/state |

`context_params: [patient_id]` at page top controls which query params survive tab links. Page URLs are `/q/<page.key>/<tab_key>[/<subtab_key>][?params]`.

### Page actions

`page.actions` render in the page header. Types: `link`, `route`, `endpoint`, `command`, `menu`, `modal`. Action keys include `label`, `icon`, `variant`, `page`, `tab`, `params`, `url`, `permission`, `confirm`, `action` (command action key), `type`.

View-row actions live in `row_actions` / `row_links`. `row_permission` hides row navigation links if the actor lacks the target permission; `confirm` on destructive actions shows a browser confirmation before POST.

`page.header_widgets` (or singular `page.header_widget`) accepts widget names/inline widget maps and renders the same widget grid above the tab bar on every tab.

---

## Views

Current view types (17):

`dashboard`, `list`, `detail`, `timeline`, `board`, `report`, `custom`, `workflow`, `form`, `related`, `print`, `widget`, `chart`, `thread`, `patient_chart`, `grouped`, `page_index`

Common view keys:

| Key | Used by | Meaning |
|---|---|---|
| `type` | all | view renderer type |
| `query` / `summary_query` / `chips_query` / `columns_query` | list/detail/board/report/grouped/chart | query bindings |
| `permission` | all | view permission gate |
| `title`, `description` | headers | optional view title/description |
| `layout` | list/grouped | `table`/`cards` |
| `group_by`, `group_unit` | list/grouped/board | grouping field/unit label |
| `search` | list | `{param, label, placeholder}` search box |
| `filters` | list/board/report/chart | filter controls bound to params/catalogs/queries |
| `columns` | list/report/board | column definitions `{key,label,type,format,...}` |
| `fields` | form/detail | field definitions (see below) |
| `details` | list | row details `summary`/`tables`/`text` |
| `card` | list cards/board | card title/subtitle/status/meta/chips |
| `row_page`, `row_tab`, `row_param`, `row_key`, `row_label` | list/board | row link destination |
| `row_actions`, `row_links` | list/board | declarative row action buttons/links |
| `actions` | page/view/board | action bar entries |
| `empty` | all | empty-state message |
| `hidden` | form | hidden input values |
| `context`, `context_values` | context | page context bindings |
| `widgets` / `widget` | any/widget | attach widgets above view content / single widget |
| `sections`, `charts`, `tabs`, `options` | dashboard/report/chart/workflow | nested view configuration |
| `banner_query`, `banner_params` | all | optional banner data |
| `fields_query`, `fields_path` | form | dynamic extra fields |

### Form view

```yaml
views:
  patient.register:
    type: form
    action: patient.create
    submit: Register patient
    cancel_page: patient.list
    hidden: {}
    fields:
      - {key: first_name, label: First name, type: text, required: true, col: 6, section: Basic}
      - {key: gender, label: Gender, type: select, options: {catalog: genders, use_code: true}}
```

### List / board / chart / report

- **list**: table or cards; search/filters/columns/pagination/row links/actions; `details` expands a row summary/tables/text/client-side without extra code.
- **board**: `group_by` field, `lanes` (`value,label,color,empty`), `item` projection (`title,subtitle,meta,badge,badge_color`), `stats`; used by emergency board/ERP boards.
- **chart**: `charts` list / `series` query data; Chart.js canvas; card per series.
- **report**: report template rendering scalar metrics + list sections; supports exports.
- **dashboard**: legacy dashboard template when no widgets; when `widgets:` present renders widget grid.
- **widget**: renders widget grid if `widget`/`widgets` declared; otherwise legacy query-driven sandbox preview.
- **workflow**: task form for workflow instance/task (fields from `workflow.task_fields` when started/completed).
- **print**: printable record layout.
- **related**: compact related-record list for workspace pages.
- **thread**: conversational timeline view.
- **page_index**: lists published QF pages (admin QF pages tab).
- **grouped / patient_chart**: specialized grouped/patient-chart layouts.

---

## Fields

Field types (21):

`text`, `textarea`, `number`, `email`, `tel`, `url`, `password`, `date`, `time`, `datetime-local`, `select`, `multiselect`, `autocomplete`, `checkbox`, `checkbox_group`, `radio`, `file`, `repeater`, `selection_rows`, `static`, `hidden`

Field keys:

```yaml
- key: patient_id
  label: Patient
  type: autocomplete
  required: true
  col: 6
  section: Basic information
  icon: fas fa-user
  placeholder: Search patients
  help: Choose an existing patient
  options_query: clinical.patients
  options_value: id
  options_label: name
  options_params: {ward_id: '$ward_id'}
  depends_on: [ward_id]
  free_text: true
  live: true
  multiple: false
  readonly: false
  hidden: false
  value: default-value
  edit_permission: edit_patients
  required_permission: ...
  fixed_by_permission: {...}
  readonly_by_permission: {...}
  required_by_permission: ...
  options_by_permission: ...
  options_permission: ...
  field_rules:
    - {permission: edit_items, edit: false}
```

- **Required/readonly/hidden/col/section** control layout & validation.
- **Options**: static list, catalog (`options: {catalog: key, use_code: true, all_label: ...}`), or `options_query` (value/label fields, extra data passed to autocomplete fill).
- **Reusable fields**: `- {use: patient_picker, with: {required: false}}` referencing `definitions:` (shared `_shared.yaml` or page-local).
- **Repeaters**: `type: repeater` with nested `fields` and array submission.
- **Selection rows / dynamic forms**: `selection_rows` + `fields_query`/`dynamic_fields` build row editors from records/JSON.
- **Permissions**: view/edit/required/options restrictions via permission expressions.

### Declarative details

List rows can expand details without Python:

```yaml
details:
  summary:
    - {label: Patient, field: patient}
    - {label: Total, field: total, format: money}
  tables:
    - title: Invoice lines
      rows: services
      columns:
        - {key: description, label: Description}
        - {key: amount, label: Amount, format: money}
    - title: Payments
      query: payment.by_bill
      params: {bill_id: id}
      columns: [{key: amount, label: Amount, format: money}]
  text:
    - {label: Notes, field: notes}
```

Formats: `money`, `number`, `date`, `datetime`, `title`, `bool`, `patient`, `catalog`, plus choices.
