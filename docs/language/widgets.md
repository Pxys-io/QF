# Widgets

Widgets are reusable UI blocks declared once and composed onto pages/views. They can be page-local or shared in fragments (`_shared.yaml`).

## Widget types (7)

| Type | Purpose | Key fields |
|---|---|---|
| `metric` | KPI/stat tile | `query`, `value` (dotted field), `expr`, `format`, `variant`, `empty`, `link`/`url` |
| `list` | Compact table/list | `query`, `columns`, `limit`, `row_page`, `row_tab`, `row_param`, `row_key`, `empty`, `link` |
| `chart` | Chart.js line/bar/etc | `query`, `x`, `y`, or query returning `series`; `chart_type`, `unit`, `empty` |
| `detail` | Record field summary | `query` (single/first row), `fields: [{label,field,format}]`, `empty` |
| `quick_actions` | Permission-filtered action buttons/links | `actions: [{label,icon,page,tab,params,url,variant,permission}]` |
| `custom` | Published `QrokflowWidget` in sandboxed iframe | `key` (widget key), optional `query` payload |
| `search` | Global search box/results widget | search configuration/query bindings |

## Common keys

`type` (required), `title`, `subtitle`, `description`, `icon`, `col` (1–12, default 4), `permission`, `params`, `link` (`{page, tab, params}` or page-key string), `url`.

Language `widgets:` definitions are resolved by the generic runtime; validation checks type, `col`, links, query existence, permission and per-type shapes. Unauthorized widgets are omitted; query errors degrade the widget to a friendly error/empty state without failing the page.

## Declaration

```yaml
widgets:
  kpi_items:
    type: metric
    title: Active items
    subtitle: Items in the catalogue
    icon: fas fa-box
    col: 3
    variant: primary
    permission: view_dashboard
    query: warehouse.dashboard
    value: items
    format: number
    empty: No items yet
    link: warehouse.items

  quick_actions:
    type: quick_actions
    title: Quick actions
    col: 12
    permission: view_dashboard
    actions:
      - {label: New item, icon: 'fas fa-box', page: warehouse.items, tab: new, variant: primary, permission: manage_data}
      - {label: Adjust stock, icon: 'fas fa-sliders', page: warehouse.stock, tab: adjust, variant: outline-secondary, permission: manage_data}

  recent_items:
    type: list
    title: Recent items
    col: 6
    query: warehouse.items
    columns:
      - {key: sku, label: SKU}
      - {key: name, label: Item}
      - {key: sale_price, label: Sale price, format: money}
    limit: 5
    row_page: warehouse.items
    row_tab: edit
    row_param: item_id
    row_key: id
    empty: No items yet.

  stock_chart:
    type: chart
    title: Stock by item
    col: 12
    query: warehouse.stock_by_item
    x: item_name
    y: quantity
```

## Composing widgets on a view

```yaml
views:
  warehouse.overview:
    type: dashboard
    query: warehouse.dashboard   # optional summary query still available
    widgets:
      - kpi_items
      - quick_actions
      - {widget: recent_items, col: 6, params: {limit: 10}, title: Latest items}
      - {type: metric, title: Inline metric, query: warehouse.dashboard, value: total, col: 4}
```

View entry forms:

- string: named widget from page `widgets:` or shared `_dashboards.yaml` fragments
- `{widget: name, col, params, permission, title}`: per-instance overrides
- inline mapping with `type` + widget keys

`widget:` (singular) attaches one widget.

## Page header widgets

`page.header_widgets` (or `page.header_widget`) renders widgets above the tab bar on **every tab** of the page:

```yaml
page:
  title: Patient chart
  header_widgets:
    - patient_banner
    - {widget: allergy_badges, col: 4}
```

Shared widget libraries live in top-level `widgets:` of `_*.yaml` fragments; page definitions override identical keys.

## Custom sandboxed widgets

`custom` widgets reference a published `QrokflowWidget` row (managed by the System page or builder custom-widget editor):

```yaml
widgets:
  custom_widget:
    type: custom
    key: test.custom_widget
    title: Custom widget card
    query: widgets.custom      # optional payload -> window.QROKFLOW_DATA
    col: 12
```

Rendering details:

- Server prepares HTML from `html_template` with a Jinja sandbox, bundles `css`/`js`, optional safe assets.
- Renders inside `<iframe sandbox="allow-scripts">` with `srcdoc` and CSP from widget.csp (default restrictive CSP).
- `window.QROKFLOW_DATA` contains payload + widget context; parent listens for resize messages (`qrokflow:resize`).
- `QrokflowWidget` fields: `key`, `name`, `category`, `description`, `status`, `html_template`, `css`, `js`, `csp`, `assets`, `height`, `preview_data`.

## Search widget

`type: search` integrates global search results/facets. Search indexes are declared in page/shared YAML `search_indexes:`; see [Platform features](platform-features.md#global-search).

## Validation rules

- `widgets:` must be a mapping; named widget keys non-empty strings.
- `col` must be integer `1..12`; invalid types/col/links fail page load with a clear `PageError`.
- View `widgets:` must be a list; string refs must resolve to page/shared widget definitions.
- Widget queries should exist in page/global/shared query registries.
- List/quick_actions/custom shapes validated (columns, actions list, custom key).
- A page widget definition may use reusable `definitions:` (`use:`/`with:`).
- Seeded `search` widget type must be in builder manifest (`WIDGET_TYPES`).

## Builder support

Page Studio → **Widgets** edits definitions (type, title, query, permission, col, link, advanced/full YAML). The view form has **Widgets (YAML list)** and **Single widget** fields; **Tabs & header** edits header widgets. Shared widget count appears in fragments.

## Testing

`tests/qf_widgets.py`, `tests/qf_builder_widgets.py`, `tests/qf_erp_widgets.py` cover all widget types, shared/override/params, permission hiding, degraded queries, validation rejects, custom iframe markers/CSP/payload, header widgets and legacy dashboard/widget preview compatibility.
