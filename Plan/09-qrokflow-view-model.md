# Qrokflow view model

**Status:** proposed architecture, version 0.1.0.
**Purpose:** define Qrokflow as the application surface for pages, views, tabs, subtabs, widgets, navigation and actions. A stateful workflow is one view type, not the whole model.

## 1. Principle

Qrokflow is not a linear workflow engine with a form at each step.

Qrokflow is a metadata-driven application surface:

- pages
- page headers
- tab bars
- nested subtabs
- views
- widgets
- actions
- navigation
- permissions
- data bindings
- optional stateful workflows

A patient workspace can have an Overview tab, an Encounters tab, a Results tab and an Orders tab. Each tab can have subtabs. A registration workflow can be one tab or one panel inside that workspace. The process does not own the page shell.

## 2. Definition shape

```yaml
key: patient.workspace
version: 1
name: Patient workspace
description: Longitudinal patient workspace.

scope:
  facility: "*"
  department: "*"

navigation:
  group: Patients
  label: Patient
  icon: fas fa-user

page:
  title: "{{ patient.first_name }} {{ patient.last_name }}"
  header_widget: patient.header
  tabs:
    - key: overview
      label: Overview
      icon: fas fa-house-medical
      view: patient.overview
      permission: view_patients
      subtabs:
        - key: summary
          label: Summary
          view: patient.summary
        - key: timeline
          label: Timeline
          view: patient.timeline
    - key: encounters
      label: Encounters
      view: encounter.list
      permission: view_medical_records
    - key: results
      label: Results
      view: result.timeline
      permission: view_lab_tests
    - key: registration
      label: Registration
      view: wf01.registration
      permission: start_workflow
      visible_when: "patient.registration_status != 'complete'"

views:
  patient.overview:
    type: detail
    query: patient.get
    widgets: [patient.banner, patient.demographics, patient.alerts]

  patient.timeline:
    type: timeline
    query: encounter.timeline
    empty: No encounters yet.

  encounter.list:
    type: list
    query: encounter.list
    columns: [date, type, service, clinician, status]
    actions: [open, start_workflow]

  wf01.registration:
    type: workflow
    definition: wf-01-registration
    subject: patient

widgets:
  patient.banner:
    widget: custom
    key: patient.banner
  patient.demographics:
    widget: detail_card
    fields: [mrn, sex, age, phone]

actions:
  open:
    label: Open
    command: encounter.open
    permission: view_medical_records
```

## 3. Page shell

A page is the outer frame:

| Part | Source |
|---|---|
| Title | Static text or bound expression. |
| Breadcrumb | Navigation and page hierarchy. |
| Header | Optional widget or view. |
| Tab bar | Ordered tabs. |
| Subtab bar | Nested tabs for the active tab. |
| Content | Active view. |
| Side panel | Optional context, actions or timeline. |
| Modals | Action forms and confirmations. |

The page shell is rendered by Qrokflow. A definition cannot inject a custom page route. Custom page regions are widgets.

## 4. Tabs and subtabs

A tab is a first-class object:

| Field | Meaning |
|---|---|
| `key` | Stable key within the page. |
| `label` | Display label. |
| `icon` | Optional icon. |
| `view` | View key. |
| `permission` | Required permission. |
| `scope` | Optional facility/department restriction. |
| `order` | Display order. |
| `badge` | Optional query or static badge. |
| `visible_when` | Safe expression. |
| `subtabs` | Nested tabs. |
| `default` | Landing tab flag. |

Rules:

1. The server resolves tab visibility. Hiding a tab in HTML is not authorization.
2. A tab without permission is not rendered and its view cannot be requested directly.
3. Subtabs inherit page and tab scope.
4. A tab can hold a stateful workflow view without changing the page.
5. A workflow can mark a tab complete, show a badge or hide the tab, but it cannot rewrite the page shell.
6. Tab URLs are stable and bookmarkable.
7. Unknown tabs render a safe not-found view.

## 5. View types

| Type | Purpose |
|---|---|
| `form` | Create or edit a record. |
| `list` | Searchable, filterable, paginated table. |
| `detail` | Read-only record summary. |
| `board` | Lanes by status, queue or role. |
| `timeline` | Chronological events and results. |
| `report` | Parameterized report or KPI view. |
| `print` | Print-ready document. |
| `workflow` | Stateful Qrokflow process with tasks and transitions. |
| `custom` | Sandboxed custom widget or panel. |

A view declares:

- query or command bindings
- fields and columns
- filters and search
- actions
- widgets
- permissions
- empty state
- pagination
- print layout
- refresh behavior

## 6. Widgets

Widgets are reusable UI elements. They are not pages or routes.

Built-in widget families:

- input: text, textarea, select, date, number, checkbox
- files: file upload, image upload, image gallery, download
- imaging: annotation canvas, external DICOM/PACS viewer
- record: patient banner, demographics card, timeline, result card
- layout: card, grid, columns, tabs, alert
- custom: sandboxed HTML/CSS/JS widget

Widget rules:

1. A widget declares its parameters, data bindings, permissions and value schema.
2. A widget can be used by any view or workflow.
3. A custom widget runs in a sandboxed iframe.
4. Custom widgets receive only declared context. Do not pass raw ORM objects.
5. Custom widgets cannot access parent cookies, DOM or server routes.
6. External assets are allowlisted HTTPS or local `/static/` files.
7. Default CSP blocks network access. A widget that needs DICOM/PACS network access must declare allowed origins.
8. A widget that uploads files uses the Qrokflow attachment capability. It does not create its own route.
9. A widget that downloads files uses the Qrokflow attachment route with permission checks.

## 7. Custom UI builder

The builder authors custom widgets, not whole pages.

| Field | Purpose |
|---|---|
| Key and name | Stable identity. |
| Category | Display grouping. |
| HTML | Jinja-like template with `data`, `value`, `field`, `widget`. |
| CSS | Scoped inside the iframe. |
| JS | Runs inside the iframe with `window.QROKFLOW_DATA`. |
| Assets | Allowlisted script/style URLs. |
| CSP | Optional extra policy for DICOM/PACS. |
| Preview data | Sample data for the builder. |
| Height | Initial iframe height. |
| Status | Draft or published. |

The template engine is sandboxed. It does not expose Python objects, request data, sessions or database access.

A DICOM viewer is a custom widget:

- it receives image or study URLs in `data`
- it loads an allowlisted viewer library
- it renders inside the sandbox
- it communicates resize/selection through `postMessage`
- it never receives a database session

## 8. Navigation

Qrokflow owns:

- sidebar groups and links
- page routes
- tab routes
- breadcrumbs
- quick actions
- menu badges
- role-based visibility

A page definition can add navigation, but it cannot hardcode a Flask route.

## 9. Data contracts

Views and widgets use Qrokflow capabilities:

- query: read
- command: write
- function: compute
- connector: external
- attachment: scoped file upload/download

No view or widget receives a raw database session. Every query and command enforces actor, scope, field permissions and audit.

## 10. Stateful workflow as a view

A workflow view adds:

- instance state
- current task
- forms
- transitions
- timeline
- actions
- completion rules

It can live inside a tab. The tab bar remains Qrokflow-owned. A workflow step can update a badge, reveal a subtab or complete the tab, but it cannot create a custom page.

## 11. Rendering pipeline

```text
Definition
  → validator
  → compiled view model
  → page shell renderer
  → tab/subtab resolver
  → view renderer
  → widget renderer
  → HTML/HTMX response
```

The compiled view model caches tab visibility, view bindings and widget context. It does not cache patient data.

## 12. Permissions and scope

Authorization applies at:

- page
- tab
- subtab
- view
- action
- widget
- field
- attachment

Rules:

1. Default deny.
2. Facility and department scope are injected server-side.
3. A hidden tab is not an authorization boundary.
4. Direct URL access is checked against the tab/view permission.
5. Attachment download checks the parent instance or record permission.
6. Custom widgets receive only permitted data.

## 13. Versioning

1. Pages, tabs, views and widgets are versioned.
2. Published versions are immutable.
3. A workflow instance pins its definition version.
4. A tab view pins its view version.
5. Widget versions are pinned by key and version.
6. Upgrading a page or widget is an explicit publish with impact analysis.
7. Old URLs continue to resolve or return a safe migration page.

## 14. What is forbidden

- Hardcoded tabs in Jinja.
- One route per tab.
- One template per workflow.
- One upload route per workflow.
- One DICOM page per workflow.
- Custom SQL in a view.
- Custom Python in a template.
- Direct ORM access from a custom widget.
- A custom widget that can read parent cookies or DOM.
- A tab that exists only in a menu template.

## 15. Acceptance criteria

1. A page renders tabs and subtabs from a definition.
2. Tab visibility and direct URL access enforce permission and scope.
3. A view renders list, detail, form, timeline, board or workflow from a definition.
4. A workflow view runs inside a tab without owning the page shell.
5. A file upload widget stores an attachment and produces a permission-checked download.
6. An annotation widget stores JSON paths over a base image.
7. A custom widget renders inside a sandboxed iframe with declared data.
8. A DICOM viewer widget can be authored with HTML/CSS/JS and an allowlisted asset URL.
9. No custom Flask route or template exists for a page, tab, workflow, upload or viewer.
10. Tests open a page, switch tabs, render widgets and drive a workflow.

## 16. Open decisions

| Decision | Owner |
|---|---|
| Initial page definitions and migration order | Product/clinical |
| Widget versioning model | Architecture |
| CSP allowlist for DICOM/PACS origins | Security/integration |
| Attachment retention and malware scanning | Security/operations |
| Tab URL scheme and bookmark stability | Frontend/architecture |
| Custom widget approval workflow | Clinical governance |
| HTMX versus richer frontend for tab switching | Frontend |
