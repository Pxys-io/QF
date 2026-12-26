# Qrokflow application specification

**Status:** proposed platform specification, version 0.1.0.
**Mandate:** replace every existing application feature with Qrokflow definitions. No feature screen, tab, form, list, board, report, widget or action may remain custom.

Qrokflow must be able to recreate every feature the application has today. If it cannot, add the missing generic primitive to Qrokflow. Do not build a custom route, template or callback.

## 1. Scope

This specification covers:

- authentication and session shell
- dashboard
- patients
- clinical operations
- financial and revenue cycle
- staff and roles
- reporting
- core metadata and table builder
- forms builder
- system configuration
- emergency and admissions
- Qrokflow pages, views, workflows, tasks and widgets
- files, images, annotations and DICOM viewers

## 2. Current feature inventory

| Domain | Current capabilities | Qrokflow replacement |
|---|---|---|
| Auth | login, logout, profile, password change, user registration | Platform auth shell plus Qrokflow profile page. Login/logout remain platform infrastructure. |
| Dashboard | statistics, recent patients, appointments, quick actions, table tree | Qrokflow dashboard page with metric, list and quick-action widgets. |
| Patients | list, search, create, edit, view, deactivate, context, appointments, records, related tables | Patient page with tabs and subtabs. List, detail, form, timeline and related-record views. |
| Clinical | appointments, medical records, labs, medications, vitals, clinics, schedules, holidays, doctor leave, dictionaries, coded procedures | Clinical pages with calendar, list, form, detail, bulk-order, schedule and dictionary-picker widgets. |
| Financial | bills, bill creation, view, payment, print, services, patient bills, financial report | Billing page with list, detail, form, payment modal, print view and report view. |
| Revenue cycle | dashboard, claims, claim detail, scrub, submit, response, resubmit, invoice, charges, payers, authorizations | RCM page with metric tiles, claims board, claim timeline, payer lists, auth forms and state actions. |
| Staff | users, roles, permissions, reset password, activate/deactivate, search | Staff page with list, detail, form, role permission matrix and action modals. |
| Reporting | dashboard, report list, report builder, financial, patient activity, appointments, audit, CSV export | Reports page with report catalogue, parameter form, chart/table views, export action and audit timeline. |
| Core | meta tables, fields, relationships, dynamic CRUD, table builder, data forms, table tree, sync | Data-modelling page with table list, field designer, relation designer, record list/detail/form and schema actions. |
| Forms | templates, sections, fields, submissions, render, upload, drawing, file download, defaults, ordering, status | Forms page with builder tabs, field palette, preview, submission list/detail, attachment and annotation widgets. |
| System | modules, menu items, quick actions, theme, APIs | System page with module list, navigation builder, quick-action builder, theme form and API-backed widgets. |
| Emergency | ER board, visits, triage, zone moves, orders, admit, discharge, admissions, encounters | Emergency page with zone boards, visit detail, triage form, order widget, admission form and disposition actions. |
| Qrokflow | definitions, instances, tasks, widgets, attachments | Qrokflow admin and runtime pages. |
| Files | upload, image, document, drawing, download | Attachment capability and file/image/gallery/annotation widgets. |

## 3. Required page and view primitives

Qrokflow must support these page features:

- page shell with title, breadcrumb, header, actions and side panel
- top-level tabs
- nested subtabs
- default tab and bookmarkable tab URLs
- tab badges and conditional visibility
- per-tab and per-subtab permissions and scope
- lazy-loaded tab content
- page-level action bar
- modals and confirmation dialogs
- empty, loading, error and unauthorized states

View types:

- form
- list
- detail
- board
- calendar
- timeline
- report
- print
- chart
- workflow
- custom widget

View features:

- query binding
- filters, search, sort and pagination
- field selection and formatting
- row actions and bulk actions
- inline edit where permitted
- export CSV
- print and PDF
- refresh and polling
- totals and summaries
- conditional visibility
- empty-state text
- patient/encounter context
- audit metadata

## 4. Required widget primitives

Inputs:

- text, textarea, number, decimal, date, datetime, time
- select, multi-select, radio, checkbox
- lookup/autocomplete
- patient, clinician, clinic, service, medication, lab test, diagnosis
- coded terminology picker
- address, phone, email
- currency and unit input

Files and imaging:

- file upload
- image upload and preview
- image gallery
- download link
- annotation canvas
- signature pad
- external DICOM/PACS viewer
- custom sandboxed HTML/CSS/JS widget

Clinical:

- vitals grid
- medication order table
- lab order table
- result card
- trend chart
- patient banner
- allergy/alert badge
- timeline
- triage colour badge
- bed board cell
- queue ticket

Layout:

- card
- metric tile
- grid and columns
- tabs and subtabs
- alert and banner
- modal content
- print header/footer

## 5. Required action primitives

- navigate
- open modal
- submit command
- query and refresh
- create record
- update record
- soft delete/void
- bulk action
- export
- print
- upload/download
- start workflow
- complete task
- assign/claim task
- schedule/reminder
- notification
- approval
- state transition

Every action must declare permission, scope, input schema, confirmation, success/error behavior and audit.

## 6. Required data primitives

Qrokflow must support:

- typed entities and fields
- relations and referential integrity
- dynamic metadata tables
- form schemas
- query DSL
- command contracts
- computed fields
- defaults
- validation rules
- conditional logic
- search indexes
- pagination
- aggregates
- reporting projections
- audit fields
- soft delete
- versioning/optimistic locking
- file attachments
- import/export
- background jobs for long exports/reports

## 7. Required builders

Qrokflow must include admin builders for:

1. **Page builder** — page shell, tabs, subtabs, layout and permissions.
2. **View builder** — list, detail, form, board, calendar, timeline, report and print.
3. **Widget builder** — built-in selection and custom HTML/CSS/JS.
4. **Workflow builder** — states, tasks, transitions and actions.
5. **Table builder** — entities, fields, relations and indexes.
6. **Form builder** — sections, fields, validation and preview.
7. **Report builder** — queries, parameters, charts, tables and export.
8. **Navigation builder** — menus, sidebar, quick actions and badges.
9. **Role builder** — roles, permissions, scope and field-level access.
10. **Theme builder** — logo, colours, typography and density.

## 8. Feature replacement rules

1. Freeze legacy features. Do not add new code to a legacy blueprint or template.
2. Build the missing Qrokflow primitive first.
3. Define the replacement page, tabs, views, widgets and actions.
4. Add parity tests for every existing route and behavior.
5. Run legacy and Qrokflow versions in parallel behind a route alias during migration.
6. Remove the legacy blueprint, templates and tests only when parity passes.
7. Keep the URL contract stable or provide redirects.
8. Keep data models and migrations stable. Replace the presentation and orchestration layer first.
9. Do not leave a legacy route reachable after its feature is marked migrated.
10. No feature is "done" until its Qrokflow definition passes the parity matrix.

## 9. Parity matrix

Each feature must prove:

| Check | Evidence |
|---|---|
| Every current route has a Qrokflow page/tab/view equivalent. | Route-to-definition map. |
| Every current form field exists. | Field parity test. |
| Every current action exists. | Action parity test. |
| Every current list/filter/search exists. | View test. |
| Every current print/export exists. | Print/export test. |
| Every role and permission behaves the same or better. | Role matrix test. |
| Every existing record remains readable. | Migration/read test. |
| Every new write is audited. | Audit test. |
| No custom feature route or template remains. | Static route/template check. |
| Browser E2E passes on the Qrokflow page. | Playwright evidence. |

## 10. Immediate gaps Qrokflow must close

The current engine cannot yet replace the application. It needs:

- page shell and tab/subtab rendering
- list, detail, board, calendar, timeline, report and print views
- query DSL and query builder
- action/modals and command forms
- navigation/menu builder
- table/form/report builders
- role and scope editor
- file/image/annotation widgets (in progress)
- custom widget builder (in progress)
- DICOM/PACS viewer widget
- chart and metric widgets
- CSV/PDF export
- background report jobs
- route aliases and parity tests
- static enforcement that no legacy feature route remains

## 11. Migration order

1. Qrokflow page/tab/subtab and view engine.
2. Widget registry and attachment layer.
3. Navigation, dashboard and patient workspace.
4. Patient list/detail/form and clinical tabs.
5. Appointments, records and labs.
6. Billing and revenue cycle.
7. Staff and roles.
8. Reports.
9. Core table/form builders.
10. System configuration.
11. Emergency and admissions.
12. Remove legacy blueprints and templates.

## 12. Acceptance

The application is Qrokflow-only when:

1. Every feature is a published Qrokflow definition.
2. Every page renders through the Qrokflow page shell.
3. Every tab and subtab is declared in a definition.
4. Every view and widget is rendered by a generic Qrokflow renderer.
5. Every write is a registered capability.
6. Every read is a Qrokflow query.
7. Every permission and scope is enforced by Qrokflow.
8. No feature blueprint or feature template remains in the repository.
9. The parity matrix passes for every feature.
10. The full E2E suite runs against Qrokflow pages only.
