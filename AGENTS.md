# Agent Operating Rules

## Qrokflow is the only application surface

This rule overrides any earlier workflow implementation habit.

Qrokflow is **not only a linear workflow engine**. It is the metadata-driven application surface: pages, views, tabs, subtabs, layouts, widgets, actions, navigation, permissions, data bindings and optional state machines. A stateful workflow is one possible Qrokflow view, not the whole model.

- **No screen or workflow may be written custom.** Every WF-01 through WF-20 and every patient/staff/admin screen must be defined, rendered, authorized, audited and tested through Qrokflow.
- **Tabs and subtabs are first-class.** A Qrokflow definition owns the page shell, tab bar, nested subtabs, landing tab, tab visibility, badges, actions and per-tab permissions. Do not hardcode tabs in Jinja or Python.
- **Views are first-class.** Each tab or subtab binds to a view: form, list, detail, board, timeline, report, print, custom widget or stateful workflow. A definition may contain many views and switch between them without changing process state.
- **Widgets are first-class.** Uploads, downloads, image previews, galleries, annotations, DICOM/external viewers and custom HTML/CSS/JS widgets are reusable Qrokflow widgets. Do not create one-off upload forms or viewer pages.
- **Navigation is first-class.** Menu groups, sidebar items, page links, quick actions, breadcrumbs and tab routes come from Qrokflow definitions, not hardcoded templates.
- **No per-screen Flask routes, templates, callbacks or hand-written views.** A route that exists only to implement one workflow or one tab is a defect.
- **Python is allowed only as a registered domain capability.** Python may provide a command, query, function or connector that Qrokflow calls. Python must not own page layout, tabs, views, widgets, navigation, permissions or acceptance logic.
- **All reads and writes go through Qrokflow contracts.** Views and widgets use the Qrokflow query and command APIs. They do not get custom data-access routes.
- **Every workflow must have 100% requirement conformity.** The definition and its tests must trace every required input, role, state, transition, exception path, output, permission and measurable outcome in the FMOH requirement for that WF.
- **A custom screen or workflow is a release blocker.** If anything is found outside Qrokflow, stop feature work and refactor it into Qrokflow before merging.
- **Tests must run through Qrokflow.** Acceptance tests open a Qrokflow page, switch tabs/subtabs, render views/widgets and drive actions. Testing a bespoke route is not acceptance.
- **The Qrokflow definition is the source of truth.** If the engine cannot express a requirement, extend Qrokflow generically. Do not bypass it with a one-off route.
- **Extend the platform, not the workflow.** When Qrokflow lacks a capability, add a generic Qrokflow feature: a page/tab/view type, widget, field type, query operator, command contract, transition rule, permission rule, audit field or validation primitive. The extension must be reusable by any definition.
- **Use registered Python capabilities for domain logic.** When code is required, add a versioned Python function, command, query or connector with typed inputs and outputs. Reference it from the definition. Do not paste application logic into a route or template.
- **No workaround by custom code.** A one-off Python script, Flask route, Jinja template or callback that exists only for one screen is a defect. Move the need into Qrokflow or a registered capability before merging.
- **Document every extension.** A new Qrokflow capability needs its contract, permissions, tests and one definition that proves it.
- **All existing features are migration debt.** Patients, clinical, financial, RCM, staff, reporting, core, forms, system, emergency, dashboard and every other feature must be replaced by Qrokflow definitions. Legacy feature blueprints and templates are frozen. Remove each one after its Qrokflow parity tests pass. Do not extend a legacy feature.
- **The Qrokflow spec must absorb the feature gap.** If Qrokflow cannot recreate an existing feature, add the missing primitive to the Qrokflow specification and implementation. Do not preserve the legacy feature as the workaround.
- **No feature is done until the legacy path is gone.** A migrated feature must leave no reachable custom route or template. Keep a redirect only when the URL contract requires it.

Required review question for every change:

> Is this page, tab, subtab, view, widget, navigation item and workflow defined, rendered, executed and tested entirely through Qrokflow, and does its definition trace 100% of the requirement?

If the answer is not an unconditional yes, the change is not done.

## Never stop mid-task
- **Stopping early is a failure mode.** Do not hand back a summary of remaining work while actionable Kanban cards exist.
- Do not ask permission to continue. Do not say "next I will..." and end the turn. Do the next card.
- If a tool/context limit is reached, make the smallest safe commit, record the exact resume point in `kanban.md`, and continue in the next turn without waiting for the user.
- Never mark a card Done without test/HTTP/browser evidence.
- Do not end a work turn while assigned tasks remain incomplete.
- Work in a loop: pick next Kanban card → implement → test → update Kanban → commit → continue.
- Only stop when the Kanban has no actionable cards left, or a card is genuinely blocked and explicitly marked **Blocked** with the reason and what is needed to unblock it.

## Kanban is the task list
- `kanban.md` is the single source of truth for pending work.
- Every new request, bug report, or error gets a card before code changes.
- Priorities: P0 broken now, P1 user-facing next, P2 important, P3 later.
- Move a card to **Done** only after the relevant test/check passes.
- Update `kanban.md` before ending a turn so the next agent can resume exactly.

## Delivery discipline
- Prefer small, verified, committed increments.
- Run the relevant tests (`./tests/run_all.sh` for broad changes) before marking done.
- If a change touches schema, ensure the migration is applied and the live service restarted.
- Never claim a task is complete without evidence (HTTP status, test output, or browser check).

## Meaningful UI, not generic dumps

These rules are release-blocking for any list, card, form or action:

- **Expansion must be domain-meaningful.** Every expandable row/chip must show the record a clinician or cashier needs: a summary, the related line items, payments, results with reference ranges, or a who/when/notes history. A generic dump of row fields is a defect.
- **Never show internal keys.** Do not render raw IDs, JSON blobs, `_details`, `patient_id` or other implementation fields in a user-facing expansion.
- **Money must be complete.** Invoice and claim expansions must show total, paid, outstanding, status, invoice/claim lines and payments. A total alone is not enough.
- **Clinical results must be legible.** Lab/radiology expansions must show the test, result, reference range, status and report or notes.
- **Logging is not editing.** A log/administration screen shows the source order as static text and posts only the outcome, reason and notes. Never allow changing the order while recording it.
- **All dropdowns are searchable.** Every `select` is enhanced with Select2, including options loaded dynamically. Static clinical enumerations must come from tenant catalogs where the value is configuration, not a protocol/state machine.
- **Catalogs are the source of enumerations.** Dispensaries, routes, frequencies, room/bed types, document types, appointment types, blood groups/components, dispositions and similar lists belong in `settings.catalogs`, not in YAML literals.
- **Actions need visible context.** Never render an action that has no visibly selected record. Show the selected record in a context bar and hide/clear the action when nothing is selected.
- **Context survives tabs.** Tab and subtab links must carry the page's context parameters; record-specific IDs must not leak into unrelated tabs.
- **Malformed input never 500s.** Invalid IDs/params must be validated and produce a friendly empty state or form error.
- **Tests are part of the feature.** Every expansion, dropdown, log flow and context rule needs a regression assertion. “Renders 200” is not enough.

## Qrokflow 1.1 language rules

- **Definitions are the source of truth.** A screen, tab, field group, column set, detail panel or action is a Qrokflow definition, not a feature route/template.
- **Reuse before repetition.** Shared field groups, filters, columns and detail blocks belong in the owning pack's `packs/<pack>/pages/_shared.yaml` (e.g. `packs/core_platform/pages/_shared.yaml` or `packs/healthcare/pages/_shared.yaml`) and are consumed with `use`/`with`. Do not paste the same field block into several pages.
- **Choices are catalog references.** Use `options: {catalog: key, use_code: true}` for tenant-editable choices. Do not call a Python query to list catalog items. Use `all_label` for filters.
- **Details are declarative.** List-row expansion belongs in the view's `details` block (summary/tables/text). Python `_details` is legacy and must not be added to new queries.
- **Queries are declarative where possible.** Use `queries:` with `model`, `rows`, `filters`, `search`, `order`, `counts`, `computed`, `single` and `summary`. Python queries are reserved for logic the language cannot express yet.
- **Commands are declarative where possible.** Use `commands:` for create/update/soft-delete with required, validate, defaults, unique, key generation, audit and result mapping. Python commands are reserved for domain services and external connectors.
- **Extend the language, not the page.** If a migration needs a primitive (new filter op, formatter, relation path, aggregate), add it to `hms/services/qf_language.py` and cover it with a `tests/qf_language.py` assertion.
- **Expressions are safe.** Only the documented AST subset and named functions are allowed. Never evaluate user strings, import modules, or expose ORM sessions.
