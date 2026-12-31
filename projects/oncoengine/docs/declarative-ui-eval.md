# Declarative UI evaluation for Qrokflow

**Status:** research / proposal — no application code changed
**Date:** 2026-12-12
**Scope:** how QF expresses intricate clinical screens (complex forms, master–detail
grids, patient timelines, multi-axis charts, drag/drop ordering, conditional
field visibility) while keeping YAML as the source of truth and the server as the
renderer.
**Reference app:** `projects/oncoengine` (cycle panel, pharmacy/nurse worklists,
`patient_chart` and `grouped` views).

---

## 1. Recommendation

| | Choice |
|---|---|
| **Primary** | **Alpine.js 3 (CSP build) + htmx 2 + SortableJS + Chart.js**, driven by generic YAML view schemas and one small client runtime (`qf-client.js`). |
| **Fallback** | **Lit 3 web components** for individual view renderers, behind the *same* YAML contract and the *same* endpoints. Incremental escape hatch, not a rewrite. |
| **Rejected** | Vue 3 + Vuetify/PrimeVue (weight / PrimeVue 5 licence), Svelte 5 (compile step), Formily (build + ecosystem), SurveyJS (bundle + licence lock-in), JSON Forms (forms only), DataTables/AG Grid as the primary grid. |
| **Watchlist** | Datastar (excellent philosophy, still beta, small ecosystem). |

Why this is the right fit in one sentence: **QF is already a server-rendered,
metadata-driven application; Alpine + htmx enhances that model instead of
replacing it, and every new behaviour can be expressed as a generic YAML
primitive that any page reuses.**

---

## 2. What QF must express, and where it breaks today

The requirement is not "pick a JS framework". It is "make six interaction
classes declarative enough that no screen needs hand-written Jinja or Python".
Here is the gap against the current engine.

| Interaction class | Today | Gap |
|---|---|---|
| **Conditional field visibility / requiredness** | `form.html` renders `fields` and `sections`; `depends_on` exists only to cascade select *options* (`form.html:196`, `dynamic-forms.js`). | No `visible_when` / `required_when`; any conditional form is hand-written JS or server branching. |
| **Complex forms** | `form.html` (861 lines) supports text/number/date/select/multiselect/autocomplete/repeater/selection_rows/file. | Sections are a flat `section:` string; no nested groups, no computed preview fields, no per-field risk banner, no wizard. |
| **Master–detail grids** | `list` view renders a server-side table with row links; `details` is a read-only expansion block (`pages.py:455`). | No inline edit, no batch save, no selection model, no dependent detail pane. `grid` does not exist. |
| **Patient timeline** | `timeline.html` is a flat `list-group`; events come as pre-shaped rows. | No lanes, grouping, zoom, markers, or dense clinical mode. |
| **Multi-axis charts** | `chart.html` renders one Chart.js canvas per series, each with its own y-axis; it explicitly warns clinicians not to compare cards. | No shared axis, no mixed bar+line, no reference bands (e.g. neutropenia < 1.5), no linked crosshair, no table fallback. |
| **Drag/drop ordering** | None. | No reorder command, no keyboard alternative. |
| **Clinical document layout** | `patient_chart.html` is a 231-line hardcoded sheet with a 45-line inline `<style>` block. | The screen is not YAML at all — it is exactly the "custom screen" AGENTS.md declares a release blocker. |

The underlying engine is healthy: `pages.py` dispatches a `VIEW_TYPES` renderer,
`build_page_context()` already assembles views/queries/actions/permissions, and
`/api/query/<name>` + `/<key>/action/<action_key>` are generic contracts. What is
missing is a **client-side declarative layer** and a handful of **generic view
types**, not a new application framework.

---

## 3. Constraints, and how hard they bind

| Constraint | Binding? | Consequence |
|---|---|---|
| YAML is the source of truth | **Hard** | The client must consume a server-produced schema; never a second hand-maintained JS schema. |
| Server-rendered | **Hard** | First paint and no-JS must still produce a usable clinical screen. Pure client rendering is disqualified. |
| No Node build pipeline (preferred) | **Strong** | Excludes Svelte, SFC-based Vue, Formily tooling, custom TS renderers. |
| No custom per-screen code | **Hard (AGENTS.md)** | One generic component per view type; no `cycle_panel.js`. |
| Complex forms, grids, timeline, charts, drag/drop, conditions | **Hard** | Must be *all* covered; a forms-only library cannot win. |
| Themable light clinical UI | **Hard** | CSS custom properties, no SASS/JS theme compiler, print styles. |
| WCAG 2.2 AA | **Hard** | Authoring discipline plus primitives that do not fight semantics. Canvas charts need a data-table fallback. Drag/drop needs a non-drag alternative (2.5.7). |
| Permissive licence (MIT/Apache/BSD) | **Hard** | Eliminates PrimeVue 5 and SurveyJS Creator. |
| Modest bundle | **Strong** | Clinical intranets and shared terminals; target < 120 KB JS added. |
| Python remains authoritative for clinical logic | **Hard** | Client may *preview* BSA/AUC/dose; server must recompute and reject. |

---

## 4. Options compared

Sizes are **minified + gzip**, measured from the published CDN artefact on
2026-12-12 (`alpinejs@3.17.6`, `htmx.org@2.0.11`, `vue@3.5.47`, `lit@3.3.3`,
`vuetify@4.4.0`, etc.). "Build" means a Node/compile step required for normal use.

| Option | Licence | Size (min+gzip) | Build | Declarative-ness | A11y | Jinja/YAML fit | Risk | Verdict |
|---|---|---|---|---|---|---|---|---|
| **Alpine 3 (CSP) + htmx 2** | MIT / 0BSD | **24 KB + 16 KB** (+14 KB Sortable) | **No** | High — attribute directives, logic in `Alpine.data` | Author-controlled; server HTML stays semantic | **Excellent** — attributes pass through Jinja; YAML keys map 1:1 | Low–medium (CSP build verbosity, htmx/Alpine re-init) | **Primary** |
| **Lit 3 web components** | BSD-3 | **~6 KB** core (+ per-component) | No (ESM CDN) | Low–medium — templates are JS literals | Author-controlled; shadow DOM needs care | Medium — needs a schema→component mapper | Medium (JS volume, shadow DOM theming, htmx interop) | **Fallback** |
| **Vue 3 CDN + Vuetify 4** | MIT | **62 KB + 273 KB** (≈335 KB) | No for CDN; **yes** for Vuetify theming | High (template DSL) | Vuetify improves yearly but data-grid keyboard gaps remain | **Poor** — `{{ }}` collides with Jinja; needs `v-text`/embedded JSON everywhere | Medium–high (weight, theme build, a11y audit debt) | Reject as primary |
| **Vue 3 + PrimeVue 5** | **Commercial / community eligibility** | ~60 KB + per-component | No (CDN) | High | Good component a11y | Same Jinja collision | **Licence blocker** | **Reject** (licence) |
| **JSON Forms** | MIT | **62 KB** core + renderers | Effectively yes for custom renderers | **Very high** (JSON Schema + UI Schema) | Basic labels/errors; complex arrays weak | Medium — needs YAML→JSON-Schema generation | Medium (forms only; dual schema) | Reject as platform |
| **SurveyJS** | MIT core; **Creator commercial** | **458 KB** core | No (CDN) | Very high (own JSON model) | Decent built-in survey a11y | Poor — own schema, not QF queries/commands | High (bundle, lock-in, licence) | Reject |
| **Formily** | MIT | ~50 KB+ | **Yes** | High (schema) | Weak | Poor — React/Vue toolchain, docs mostly Chinese | High | Reject |
| **Svelte 5** | MIT | ~10 KB runtime | **Yes (compiler)** | High | Author-controlled | Poor — cannot render from Jinja/YAML without build | High (violates no-build) | Reject |
| **Turbo + Stimulus** | MIT | **24 KB + 11 KB** | No | Low — HTML + imperative controllers | Author-controlled; server HTML semantics | Good for partial refresh, poor for schema-driven widgets | Medium (won't reduce template complexity) | Viable, but dominated by Alpine |
| **Datastar** | MIT | **15 KB** | No | High — `data-*` + signals + SSE | Author-controlled | Good | Medium–high (1.0 beta, small ecosystem) | Watchlist |
| petite-vue | MIT | 7 KB | No | Medium | Author-controlled | Good | No components; too limited | Not enough |

**Companions** (not platforms): SortableJS (MIT, 15 KB) for drag/drop;
Chart.js 4 (MIT, 69 KB, already shipped) for multi-axis; Tabulator (MIT, 101 KB)
only as an opt-in escape hatch; Select2 (already shipped) or TomSelect for
searchable selects.

### 4.1 Notes that changed the shortlist

- **PrimeVue 5 is no longer MIT.** `primevue@5.0.6` ships a PrimeUI licence:
  free only for organisations under $1M revenue, <5 developers, <10 employees,
  <$3M funding, and it requires a licence key. That fails the "permissively
  licensed" constraint outright. PrimeVue 4 was MIT but is the previous major.
- **htmx 2 is 0BSD**, even more permissive than the old BSD-2-Clause. Good.
- **Alpine's standard build needs `unsafe-eval`.** The official CSP build
  (`@alpinejs/csp`, 23.9 KB gzip) removes `new Function`; logic moves into
  `Alpine.data()` components. That is a *better* architecture for QF anyway
  (generic components, no inline per-screen JS) and is the recommended build.
  The app currently has a `csp` settings field but no enforced CSP header
  (`hms/pages/definitions/system_admin.yaml:137`), so this is the moment to
  design for it.
- **Vue's `{{ }}` collides with Jinja.** Every binding must become `v-text`,
  `v-bind`, or be moved into embedded JSON — a tax paid on every template.
- **SurveyJS core is 458 KB gzip** and its creator is commercial. It is a
  survey product, not a clinical application shell.
- **AG Grid Community is 530 KB gzip**; Tabulator is 101 KB but has weaker
  keyboard/ARIA semantics. Neither should be the default grid; a semantic
  `<table>` with roving tabindex beats both for WCAG 2.2 AA at QF's row counts.

---

## 5. Why Alpine + htmx wins, and why Lit is the fallback

### Top three reasons

1. **It extends the existing architecture instead of replacing it.**
   QF already renders HTML server-side from YAML. Alpine adds behaviour to that
   HTML; htmx (already loaded in `base.html`) refreshes fragments. No second
   source of truth, no SPA router, no build, no per-screen files. The YAML view
   block remains the only schema.

2. **It covers all six required interaction classes with small, generic
   primitives.** Conditional visibility is `x-show` driven by a declarative
   predicate; inline grid editing is `x-model` on a row object; ordering is
   SortableJS + a generic `reorder` command; multi-axis charts are Chart.js
   scales (already a dependency); timelines stay semantic HTML with CSS grid.
   Added weight: **~55 KB gzip** (Alpine CSP + SortableJS), with htmx already
   present. That is ~6× smaller than Vue + Vuetify.

3. **Lowest governance, licence and compliance risk.**
   MIT/0BSD, no eval, no commercial key, no vendor eligibility test. Server HTML
   remains the accessible baseline, so a JS failure degrades to a usable page
   rather than a blank one. Python stays authoritative for dose, BSA, AUC,
   permissions and audit — the client only previews.

### Why Lit is the fallback

If a single renderer (most likely the editable master–detail grid or the linked
timeline) outgrows attribute-driven templates, replace **that view type** with a
Lit custom element. Lit gives real encapsulation, typed properties, lifecycle
hooks and ~6 KB of runtime, while still loading from a CDN with no build.
Because the YAML contract, JSON envelope and POST endpoints do not change, this
is a per-renderer decision, not a migration.

Deliberately **not** the fallback: Vue/Vuetify. It is the right answer to a
different question ("we want a batteries-included SPA component suite"), and it
would import a build step, a 335 KB payload, a Jinja delimiter conflict and a
second rendering model.

---

## 6. Integration design for QF

### 6.1 Architecture

```
YAML page (source of truth)
   │  validate + resolve (qf_language)
   ▼
build_page_context()  ──►  Jinja shell + view template
   │                         │
   │                         ├─ semantic HTML (works without JS)
   │                         └─ <script type="application/json" data-qf-payload>
   │                              {view, data, params, context, permissions}
   ▼
POST /q/<page>/action/<action>        GET /q/api/query/<name>
   │  JSON or form-encoded               │  (existing, permission-gated)
   ▼                                     ▼
run_page_action() ─► command spec ─► domain/DB
```

Two rules keep this honest:

- **The JSON envelope is derived, never authored.** It is serialised from the
  same `view`/`view_data` that rendered the HTML. No client-side schema file.
- **Every mutation goes through a registered command.** Alpine never writes to
  an endpoint that is not a QF action.

### 6.2 New view types

Only two new types are needed; the rest are extensions. Keep the vocabulary
small so `VIEW_TYPES`, the builder parity list (`hms/services/qf_builder.py:673`)
and `language_manifest` stay in sync.

| Type | Purpose | Replaces |
|---|---|---|
| **`grid`** | Master–detail, editable, selectable, reorderable table. Inline edit, batch save, dependent detail pane, aggregates, keyboard model. | Row-link `list` + separate edit form for every cell. |
| **`sheet`** | Declarative clinical document: header, toned sections, key/value blocks, repeating tables, print rules. | The hardcoded `patient_chart.html` body. |

Extensions to existing types:

- `form`: declarative `sections`, `visible_when` / `enabled_when` /
  `required_when`, `computed` previews, `wizard`, richer `repeater`.
- `chart`: `axes`, `datasets`, `reference_bands`, `linked`, `table_fallback`.
- `timeline`: `lanes`, `group_by`, `markers`, `zoom`, `event_types`, `dense`.
- `board`: `drag` (status + order actions), `wip_limit`, card field map.
- `list`: optional `selection`, `bulk_actions`, `sticky_header`, `density`.

### 6.3 New YAML keys and the predicate grammar

Do **not** evaluate strings. Conditions are data, interpreted identically by
Python (initial render) and JS (live updates). One grammar, two interpreters,
one shared fixture file.

```yaml
# predicate grammar
visible_when:
  all:
    - {field: dose_reduction_pct, op: gt, value: 0}
    - {field: status, op: in, value: [planned, active]}
  # also: any, not, empty, not_empty, between, eq, ne, gte, lte, lt
```

Field-level additions:

```yaml
- key: dose_reduction_pct
  type: number
  visible_when: {field: status, op: ne, value: cancelled}
  required_when: {field: status, op: eq, value: active}
  computed:
    expr: "round(weight_kg * dose_mg_kg, 1)"
    mode: preview          # preview only; server recomputes
  risk:
    when: {field: dose, op: gt, value_field: max_dose}
    level: critical
    message: Dose exceeds the protocol maximum.
```

New command operations (generic, reusable):

```yaml
commands:
  onco.order.reorder:
    operation: reorder
    model: ChemoOrders
    key: id
    position: sort_order
    list_param: ordered_ids
    scope: {field: cycle_id, param: cycle_id}
    permission: manage_chemo

  onco.order.batch_update:
    operation: batch
    base: onco.order.update      # reuse validation/audit of the single command
    rows_param: rows
    max_rows: 200
    transaction: true
```

`reorder` must validate that every id belongs to the scope and that the set is
complete; otherwise a clinician could move another patient's order.

### 6.4 How data reaches the client

**Default: embed.** The view template renders HTML *and* one JSON envelope:

```jinja
<script type="application/json" data-qf-payload>
  {{ {'view': view, 'data': view_data, 'params': params,
      'context': view.get('context_values', {})}|tojson }}
</script>
```

Why embed:

- No extra round trip; the screen is interactive on first paint.
- No-JS users already have the rendered table/sheet.
- Jinja's `tojson` escapes `<`, `>`, `&` to `\u003c` etc., so `</script>`
  injection is not possible. Never use `|safe` for this payload.

**Escape hatch: fetch.** Add `data_mode: fetch` for large or live sets:

```yaml
cycle.drugs:
  type: grid
  query: onco.cycle_orders
  data_mode: fetch          # embed | fetch | hybrid
  refresh: {on: [focus], every: 30s}
```

- `fetch` calls the existing `GET /q/api/query/<name>` (already permission-gated
  at `hms/views/pages.py:97`) for row data, and `GET /q/<key>/<tab>` with
  `Accept: application/json` for the full view envelope when filters/chips are
  needed.
- **hybrid** embeds the first page and fetches subsequent pages — the right
  default for worklists.

Do not default to fetch. A JSON-first screen regresses no-JS, doubles the
request count on clinical terminals, and makes the embedded HTML and the JSON
drift.

### 6.5 How commands post back

Keep the current URL. Add content negotiation in `hms/views/pages.py`:

```python
def _wants_json() -> bool:
    return (request.headers.get('X-QF-Client') == '1'
            or request.accept_mimetypes.best == 'application/json')

def _payload() -> dict:
    if request.is_json:
        return request.get_json(silent=True) or {}
    return _form_payload()
```

Response envelope:

```json
{
  "ok": false,
  "message": "Dose exceeds the protocol maximum.",
  "errors": [{"field": "dose", "message": "Maximum is 240 mg."}],
  "version": 7
}
```

| Status | Meaning |
|---|---|
| 200 | saved; includes `redirect`, `message`, `result`, new `version` |
| 422 | validation / domain-law refusal; field errors |
| 409 | stale `version` (optimistic concurrency) |
| 403 | permission denied |
| 400 | malformed payload / id not in scope |

Non-JS requests keep the existing flash + redirect path unchanged.

Details that matter clinically:

- **CSRF**: Alpine reads `meta[name=csrf-token]` and sends `X-CSRFToken`.
  Flask-WTF honours that header by default (`CSRFProtect` is already installed in
  `hms/extensions.py:21`).
- **Concurrency**: grid rows carry `version` (or `updated_at`); commands accept
  `expect: {version}`. Two nurses signing the same order must produce a 409, not
  a silent overwrite.
- **Idempotency**: optional `client_token` on batch writes; a retried POST after
  a dropped connection must not double-administer a dose.
- **Batching**: `rows` limited server-side (e.g. 200), validated per row with
  `enforce_payload()`, and wrapped in one transaction when `transaction: true`.
- **Server authority**: `enforce_payload()` + command `validate` + `qf_bend`
  domain laws run exactly as today. The client's computed dose is a preview and
  is discarded/overridden on save.

### 6.6 Theming

Keep Bootstrap 5.3 and layer clinical tokens over it. Do not introduce a SASS
build.

```yaml
# projects/<app>/qf/app.yaml
app:
  theme: light
ui:
  engine: qf2                 # legacy | qf2 (per app; overridable per page)
  density: compact
  tokens:
    --qf-canvas:      "#f4f6f8"
    --qf-surface:     "#ffffff"
    --qf-text:        "#111827"
    --qf-muted:       "#4b5563"
    --qf-border:      "#d0d5dd"
    --qf-accent:      "#0b5cad"
    --qf-accent-weak: "#e8f0fb"
    --qf-ok:          "#087443"
    --qf-warning:     "#8a5a00"
    --qf-critical:    "#b42318"
    --qf-grid-stripe: "#f9fafb"
    --qf-radius:      "6px"
  chart_palette: ["#0b5cad", "#087443", "#8a5a00", "#b42318", "#5b21b6"]
```

- Emit tokens as `:root` custom properties and map the important ones onto
  Bootstrap (`--bs-body-bg`, `--bs-body-color`, `--bs-primary`, `--bs-border-color`)
  so existing widgets inherit the theme.
- **No dark mode by default** for clinical work; keep the token layer so a
  high-contrast preset can be added without touching templates.
- Density: 32 px control height, 28–32 px grid rows, ≥24×24 px hit targets
  (WCAG 2.5.8), visible focus ring `2px solid var(--qf-accent)` with 3:1
  contrast, `scroll-padding-top` for sticky headers (2.4.11).
- Print: `@media print` hides nav/actions, expands grids, repeats `<thead>`,
  uses the `sheet` view's `print:` block.
- **Self-host** Alpine/htmx/Sortable under `static/vendor/` with pinned versions
  and SRI. Hospital networks should not depend on jsDelivr for a clinical screen.

### 6.7 Accessibility contract (WCAG 2.2 AA)

These are non-negotiable per view type, not "nice to have":

| Concern | Rule |
|---|---|
| Grid | `role="grid"` only if you implement the full keyboard model; otherwise a semantic `<table>` with a roving `tabindex`, `aria-rowcount`/`aria-colcount`, and labelled headers. Enter edits, Esc cancels, Ctrl+Enter saves. |
| Drag/drop | 2.5.7: every reorder UI also has **Move up / Move down** buttons and a numeric position input. Sorting must never be drag-only. |
| Charts | Canvas gets `role="img"` + `aria-label`; a visually-hidden data table (or "View as table" toggle) carries the values; never encode meaning by colour alone (1.4.1) — use dash patterns and point shapes. |
| Timeline | Semantic `<ol>` with `<time datetime>`; DOM order = chronological; no canvas positioning. |
| Forms | Visible `<label for>`, `aria-describedby` for help/errors, errors in an `aria-live="polite"` region and focused on submit failure; no placeholder-as-label. |
| Focus | Focus moves to the first invalid field on 422; focus is never trapped except in a true modal dialog; sticky bars respect scroll padding. |
| Motion | Honour `prefers-reduced-motion`; chart animations off (already done in `chart.html`). |
| Touch | ≥24×24 px targets (2.5.8); 44 px for primary clinical actions. |

Automate with axe-core (MIT) in a Playwright (Apache-2) dev-only CI job. The
runtime stays build-free; the test tooling may use Node.

### 6.8 Client runtime sketch

One file, no build, loaded with `defer`. All logic lives in registered
components — compatible with the CSP build and with the "no per-screen code"
rule.

```js
// static/js/qf-client.js
(function () {
  const csrf = () => document.querySelector('meta[name=csrf-token]')?.content || '';
  const payload = (el) => JSON.parse(el.querySelector('[data-qf-payload]').textContent);

  // Declarative predicate interpreter — mirrors qf_language.evaluate_predicate.
  function test(pred, scope) {
    if (!pred) return true;
    if (pred.all) return pred.all.every(p => test(p, scope));
    if (pred.any) return pred.any.some(p => test(p, scope));
    if (pred.not) return !test(pred.not, scope);
    const v = scope[pred.field];
    switch (pred.op) {
      case 'eq': return String(v) === String(pred.value);
      case 'ne': return String(v) !== String(pred.value);
      case 'in': return (pred.value || []).map(String).includes(String(v));
      case 'gt': return Number(v) > Number(pred.value);
      case 'gte': return Number(v) >= Number(pred.value);
      case 'lt': return Number(v) < Number(pred.value);
      case 'lte': return Number(v) <= Number(pred.value);
      case 'empty': return v === null || v === undefined || v === '';
      case 'not_empty': return !(v === null || v === undefined || v === '');
      default: return true;
    }
  }

  document.addEventListener('alpine:init', () => {
    Alpine.data('qfGrid', (el) => ({
      view: {}, rows: [], params: {}, dirty: new Map(), saving: false, error: '',
      init() {
        const p = payload(el);
        this.view = p.view; this.rows = p.data.rows || []; this.params = p.params || {};
      },
      visible(row, field) { return test(field.visible_when, { ...this.params, ...row }); },
      required(row, field) { return !!field.required || test(field.required_when, { ...this.params, ...row }); },
      cellClass(row, col) { return this.dirty.has(row[this.view.row_key]) ? 'qf-cell qf-dirty' : 'qf-cell'; },
      edit(row, col, value) { row[col.key] = value; this.dirty.set(row[this.view.row_key], row); },
      async save() {
        if (!this.dirty.size) return;
        this.saving = true; this.error = '';
        const body = { rows: [...this.dirty.values()], _next: location.pathname + location.search };
        const res = await fetch(this.view.action_url, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': csrf(),
            'X-QF-Client': '1',
            'Accept': 'application/json'
          },
          body: JSON.stringify(body)
        });
        const out = await res.json().catch(() => ({}));
        this.saving = false;
        if (!res.ok) { this.error = out.message || 'Could not save.'; this.$nextTick(() => this.$refs.err?.focus()); return; }
        this.dirty.clear();
        if (out.redirect) location.assign(out.redirect);
      },
      move(i, delta) {                       // keyboard-accessible reorder
        const j = i + delta;
        if (j < 0 || j >= this.rows.length) return;
        this.rows.splice(j, 0, this.rows.splice(i, 1)[0]);
        this.$refs.live.textContent = `Moved to position ${j + 1}`;
      }
    }));
  });

  // Re-initialise Alpine after htmx swaps a fragment.
  document.addEventListener('htmx:afterSwap', (e) => window.Alpine?.initTree(e.detail.target));
})();
```

Notes:

- `qfPredicate.test` is the only shared logic; keep the Python and JS versions
  identical and test them against one JSON fixture.
- Template markup uses method calls (`:class="cellClass(row, col)"`) rather than
  inline object literals, so the CSP build is happy.
- Grid saves are JSON; the no-JS fallback is the per-row edit link that already
  exists in QF today.

### 6.9 Worked example A — oncology cycle panel

Current `cycle.drugs` is a read-only `list` whose row link opens a separate
`drug_edit` form (one round trip per drug). The `grid` version keeps the same
query and command but edits in place and supports ordering.

```yaml
views:
  cycle.drugs:
    type: grid
    query: onco.cycle_orders
    row_key: order_id
    action: onco.order.batch_update       # JSON batch endpoint
    selection: multi
    density: compact
    sticky_header: true
    data_mode: hybrid
    reorder:
      enabled: true
      action: onco.order.reorder
      param: ordered_ids
      label: Administration order
      keyboard: true                       # adds Move up/down buttons
    columns:
      - {key: day_number, label: Day, width: 6ch, editable: false}
      - {key: drug_name, label: Drug, editable: false}
      - {key: dose_type, label: Basis, type: badge}
      - {key: calculated_dose, label: Calc., align: end, editable: false,
         format: {decimals: 1}}
      - {key: dose, label: Actual, align: end, editable: true, type: number,
         required_when: {field: status, op: in, value: [ordered, prepared]},
         risk:
           when: {field: dose, op: gt, value_field: max_dose}
           level: critical
           message: Above protocol maximum.}
      - {key: dose_unit, label: Unit, width: 6ch, editable: false}
      - {key: status, label: Status, type: select, editable: true,
         options: [ordered, prepared, given, skipped]}
      - {key: notes, label: Notes, editable: true, type: text,
         visible_when: {field: status, op: eq, value: skipped}}
    # aggregate grammar to be added to the safe-expression subset
    aggregates:
      - {label: Drugs, expr: "count(rows)"}
      - {label: Pending, expr: "count(rows, where: {status: ordered})"}
    detail:
      query: onco.cycle_order
      param: order_id
      view: cycle.drug_detail
    empty: No drugs in this cycle.
```

Result: the nurse/pharmacist edits doses inline, sees the protocol maximum
violation immediately, reorders the administration sequence with the keyboard,
and saves once — instead of opening eight forms. BSA/AUC remain server-computed;
`computed` fields are previews only.

### 6.10 Worked example B — patient chart as a `sheet`

Replace the hardcoded `patient_chart.html` body with a reusable document
renderer. Any clinical sheet (visit note, discharge summary, chemo consent) can
use it.

```yaml
views:
  chart.visit:
    type: sheet
    query: onco.patient_visit
    density: compact
    print: {page_size: A4, repeat_headers: true, hide_actions: true}
    header:
      title: "Patient Visit Date: {{ encounter.date }}"
      meta:
        - {field: patient.name, strong: true}
        - {field: patient.patient_number}
        - {field: patient.age, suffix: y}
        - {field: patient.gender}
    sections:
      - key: basic
        title: Basic Data
        tone: primary
        layout: key_value
        columns: 3
        bind: patient
        fields:
          - {label: Name, field: name}
          - {label: Age, field: age}
          - {label: Sex, field: gender}
          - {label: Job, field: occupation}
          - {label: Marital status, field: marital_status}
          - {label: Phone, field: phone}
          - {label: Address, field: address, span: 3}
      - key: habits
        title: Special Habits
        layout: key_value
        columns: 6
        bind: encounter
        fields:
          - {label: Smoking, field: smoking}
          - {label: Alcohol, field: alcohol}
          - {label: Diet, field: diet}
          - {label: Caffeine, field: caffeine}
          - {label: Other drugs, field: drugs}
          - {label: Other, field: other_habits}
      - key: labs
        title: Investigations
        tone: success
        layout: table
        bind: labs
        columns:
          - {key: order_number, label: Order}
          - {key: date, label: Plan date, type: date}
          - {key: test_name, label: Test}
          - {key: result_value, label: Result, align: end}
          - {key: reference_range, label: Reference}
          - {key: status, label: Execution, type: badge}
        empty: No investigations.
      - key: chemo
        title: Chemotherapy
        tone: neutral
        layout: table
        bind: cycles
        repeat_detail: orders          # parent rows expand to their drug lines
        columns:
          - {key: planned_date, label: Start, type: date}
          - {key: protocol_name, label: Protocol}
          - {key: cycle_number, label: Cycle}
          - {key: status, label: Status, type: badge}
      - key: diagnosis
        title: Final Diagnosis
        tone: critical
        layout: table
        bind: diagnoses
        columns:
          - {key: date, label: Date, type: date}
          - {key: code, label: Code}
          - {key: name, label: Diagnosis}
          - {key: stage, label: Stage}
          - {key: status, label: Status, type: badge}
        empty: No final diagnosis.
```

The template becomes ~60 lines of generic rendering; the 231-line hardcoded
sheet disappears. `tone` maps to the token palette, so the blue/green/red/black
banding is themed rather than hardcoded.

### 6.11 Engine work list (files, no code written yet)

| File | Change |
|---|---|
| `hms/services/pages.py` | `VIEW_TYPES += {'grid','sheet'}`; validate `visible_when`/`computed`/`reorder`; build the JSON envelope. |
| `hms/services/qf_language.py` | `evaluate_predicate()` + `validate_predicate()`; command ops `reorder` and `batch`; expose `expect`/version checks. |
| `hms/views/pages.py` | `_wants_json()` / `_payload()`; JSON success/error envelopes; 409; keep form fallback. |
| `templates/pages/shell.html` | Dispatch `grid`/`sheet`; emit `data-qf-payload`. |
| `templates/pages/views/grid.html` | New generic grid renderer (semantic table + Alpine). |
| `templates/pages/views/sheet.html` | New generic clinical document renderer. |
| `templates/pages/views/form.html` | Predicates, computed previews, nested sections; remove per-screen assumptions. |
| `templates/pages/views/chart.html` | `axes`/`datasets`/`reference_bands`/table fallback. |
| `templates/pages/views/timeline.html` | Lanes, grouping, `<time>`, filters. |
| `static/js/qf-client.js` | Registered Alpine components; predicate interpreter; JSON save. |
| `static/css/qf-tokens.css` | Token layer + focus/density/print rules. |
| `hms/services/qf_builder.py` | Mirror new view types/keys; `language_manifest` parity. |
| `tests/` | Shared predicate fixtures, JSON action contract tests, oncoengine render tests, axe scan. |

---

## 7. Migration and rollout

Additive, page-by-page, with the legacy renderer still available. No big-bang.

| Phase | Work | Gate |
|---|---|---|
| **0. Baseline** | Snapshot current HTML for the 14 oncoengine pages; add an axe/Playwright smoke test; record JS/CSS weight. | Baseline tests green; known a11y issues logged. |
| **1. Shell + tokens** | Add `qf-tokens.css`, `qf-client.js` (defer), Alpine CSP + SortableJS self-hosted; map tokens to Bootstrap. No view changes. | All pages render identically; no console errors; CSP header can be enabled without `unsafe-eval`. |
| **2. Predicates + form** | Add predicate grammar to `qf_language.py` + JS; server renders `hidden`/`disabled` correctly; port `cycle.issue` and `chart.vital_new`. | Python/JS predicate fixtures agree; forms work with JS disabled; 422 focuses the first invalid field. |
| **3. `sheet`** | Implement `sheet`; port `chart.visit`; delete the hardcoded body of `patient_chart.html` (keep a thin include for the type). | `tests/oncoengine.py` asserts each YAML section title; print layout checked; no hardcoded clinical layout remains. |
| **4. `grid`** | Implement `grid`; port `cycle.drugs`, `nurse.queue`, `pharmacy` queue; add `reorder`/`batch` commands. | Inline edit + batch save + keyboard reorder; 409 on stale version; no-JS row link still works. |
| **5. Charts, timeline, board** | Multi-axis chart with reference bands and table fallback; timeline lanes; board drag with Move buttons. | axe clean; colour-independent encoding; reduced-motion respected. |
| **6. Cleanup** | Remove DataTables + jQuery if no longer used (−57 KB); delete superseded templates; update `custom-views.md`; refresh builder palette. | Bundle ≤ target; `tests/run_all.sh` green; parity list matches runtime. |

Feature flag: `ui.engine` in `qf/app.yaml` (app-wide) with an optional per-page
override, so a page can stay on `legacy` while its replacement is validated.
Because the URL, query and command contracts do not change, rollback is a YAML
flag, not a deploy.

Test strategy per phase:

- **Server contract**: every page still returns 200; every view's YAML is
  validated; unknown predicate keys fail at `validate_page()` (not at runtime).
- **JSON contract**: action POST with `X-QF-Client: 1` returns the documented
  envelope for success, 422, 403, 409, 400 — never a 500.
- **Shared logic**: one `tests/fixtures/predicates.json` consumed by both Python
  and JS; a mismatch fails CI.
- **A11y**: axe scan + a scripted keyboard path (tab to grid, Enter, Esc,
  Ctrl+Enter, move up/down) on the cycle panel and patient chart.
- **Regression**: the existing `tests/oncoengine.py` assertions stay; add
  assertions by YAML section title, not by hardcoded HTML strings.

---

## 8. What NOT to do

1. **Do not add a Node build pipeline.** No Svelte, no Vue SFCs, no Vite, no
   Tailwind. The moment a build exists, YAML is no longer the only source of
   truth and deployments gain a second toolchain.
2. **Do not write per-screen JS or Jinja.** No `cycle_panel.js`, no
   `if page.key == 'oncology.cycle'`. If a screen needs behaviour, add a generic
   view key and one renderer.
3. **Do not let the client own clinical math.** BSA, AUC/Calvert, dose
   reduction, max-dose caps and interaction checks are server-authoritative.
   The client previews; the server recomputes and rejects.
4. **Do not enable `unsafe-eval`.** Use the Alpine CSP build and
   `htmx.config.allowEval = false`; avoid `hx-on`/`hx-vars`. A clinical app
   should not need `script-src 'unsafe-eval'`.
5. **Do not make JSON the primary render path.** Embedded HTML + embedded
   envelope first; fetch only for large/live sets. A JS failure must leave a
   usable screen.
6. **Do not adopt a heavyweight suite.** No Vuetify (273 KB + theme build), no
   AG Grid (530 KB), no SurveyJS (458 KB), no PrimeVue 5 (licence). Add
   Tabulator only behind a view type if a specific grid proves impossible.
7. **Do not use commercial or eligibility-gated components.** PrimeVue 5 and
   SurveyJS Creator are out; check the licence file, not the npm `license`
   field, before adding anything.
8. **Do not shadow-DOM the layout.** Lit components are fine for isolated
   widgets; a shadow root around a whole page breaks global theming, print
   styles, and cross-root label/ARIA references.
9. **Do not implement drag-only ordering.** WCAG 2.5.7 requires a single-pointer
   alternative: Move up/down buttons and a numeric position field.
10. **Do not duplicate the schema in JS.** No hand-written column definitions in
    `qf-client.js`. The client reads the server envelope.
11. **Do not trust client-side permissions.** Hiding a button is UX; the command
    and query checks remain the gate.
12. **Do not mix two reactive frameworks.** Pick Alpine; do not add Vue "just
    for the grid". The fallback is Lit, per renderer.

---

## 9. Risks and mitigations

| Risk | Likelihood | Mitigation |
|---|---|---|
| Alpine CSP build is more verbose; team writes inline expressions that fail | Medium | Lint templates for `@click="..."` with non-method expressions; all logic in `Alpine.data`. |
| Grid becomes a mini-framework | Medium | Cap scope: inline edit, selection, reorder, detail pane. No formulas, no pivot, no virtualization until measured. |
| htmx swap loses Alpine state | Medium | `htmx:afterSwap → Alpine.initTree`; prefer full-page nav for context changes, fragments only for lists. |
| Python/JS predicate drift | Medium | One JSON fixture, two test suites, fail on mismatch. |
| Chart canvas a11y | Medium | Table fallback, `role=img`, patterns, text summary; axe cannot catch this — manual review. |
| Self-hosted asset drift / CVEs | Low | Pin versions, SRI, a single `static/vendor/README` with upgrade steps. |
| Team unfamiliar with Alpine | Low–medium | Two-day spike on the cycle panel; patterns documented in `custom-views.md`. |
| Lit fallback tempts a rewrite | Low | Contract-first: same envelope, same endpoints; swap one renderer at a time. |

---

## 10. Open decisions

1. **Grid editing default**: inline always, or inline for ≤50 rows and
   row-form for larger sets? (Recommend: inline ≤50, else row-form.)
2. **`sheet` vs `detail`**: keep `detail` for record summaries and reserve
   `sheet` for printable clinical documents. Confirm with the onco chart.
3. **Version field**: add `version` to clinical tables now, or use `updated_at`
   as the concurrency token? (Recommend explicit `version`.)
4. **Asset hosting**: self-host all CDN assets, or only the new ones? (Recommend
   all, as a separate hardening ticket.)
5. **jQuery/DataTables removal**: phase 6, or keep DataTables for ad-hoc
   reports? (Recommend remove from clinical views; keep for reports if needed.)

---

## Appendix A — measurements (2026-12-12)

| Asset | Version | min+gzip |
|---|---|---|
| Alpine.js (CSP build) | 3.17.6 | 23.9 KB |
| Alpine.js (standard) | 3.17.6 | 19.5 KB |
| htmx | 2.0.11 | 16.4 KB |
| SortableJS | 1.15.7 | 14.7 KB |
| Chart.js (already shipped) | 4.x | 68.6 KB |
| Lit | 3.3.3 | 5.9 KB |
| Vue global prod build | 3.5.47 | 62.1 KB |
| Vuetify UMD | 4.4.0 | 273.4 KB |
| JSON Forms core | 3.9.0 | 61.9 KB |
| SurveyJS core | 3.3.1 | 458.1 KB |
| Turbo | 8.0.23 | 24.5 KB |
| Stimulus | 3.2.2 | 10.8 KB |
| Datastar | 1.0.0-beta.11 | 14.5 KB |
| petite-vue | 0.4.1 | 6.9 KB |
| Tabulator | 6.7.1 | 101.1 KB |
| AG Grid Community | 37.0.0 | 530.2 KB |
| jQuery (current) | 3.7.1 | 29 KB |
| DataTables (current) | 1.13.6 | 28 KB |
| Select2 (current) | 4.1.0-rc.0 | 19 KB |

Recommended addition: **~55 KB gzip** (Alpine CSP + SortableJS; htmx already
present). Phase 6 removes ~57 KB (jQuery + DataTables) if no reports depend on
them.

## Appendix B — primary sources

- `hms/services/pages.py` — view dispatch, `build_page_context`, `run_page_action`.
- `hms/services/qf_language.py` — query/command specs, safe expressions, command ops.
- `hms/views/pages.py` — `/api/query/<name>`, `/<key>/action/<action_key>`, `_form_payload`.
- `templates/pages/shell.html` — view-type include map.
- `templates/pages/views/{form,list,chart,timeline,patient_chart,grouped,board}.html`.
- `hms/services/qf_builder.py` — `VIEW_TYPES` parity list.
- `projects/oncoengine/pages/{cycle_panel,patient_chart,nurse_workspace}.yaml`.
- `projects/oncoengine/docs/custom-views.md` — how to add a view type today.
- npm registry + jsDelivr artefacts for licence and size measurements; PrimeVue
  `LICENSE.md` for the v5 licence terms.
