# Adding a custom view type to QF (Qrokflow)

A **view type** is a renderer the page engine can use. Pages/definitions stay
YAML; the view type is the reusable bridge between a query result and a Jinja
template. This is how the oncology **Visit** chart was built — no bespoke Flask
route, no per-screen controller.

## 1. Register the type

`hms/services/pages.py` → `VIEW_TYPES`:

```python
VIEW_TYPES = {
    ..., 'patient_chart',
}
```

Also add it to the builder parity list (`VIEW_TYPES` in
`hms/services/qf_builder.py`) so the visual builder offers it.

## 2. Route the type to a template

`templates/pages/shell.html`:

```jinja
{% elif view_type == 'patient_chart' %}
  {% include 'pages/views/patient_chart.html' %}
```

## 3. Write the template

`templates/pages/views/patient_chart.html` receives the normal page context:

| Name | Meaning |
|---|---|
| `page`, `page_def` | page row + YAML definition |
| `view` | the view block (`type`, `query`, options) |
| `view_data` | the query result |
| `params` | request args (e.g. `patient_id`) |
| `app_config` | `qf/app.yaml` |
| `request` | Flask request |

Keep CSS scoped to a wrapper class and keep it theme-aware where possible.

```jinja
{% set d = view_data if view_data is mapping else {} %}
{% set p = d.get('patient') or {} %}
<div class="visit-sheet">
  <div class="vc-head">Basic Data</div>
  <table class="vc-grid">… {{ p.get('name') }} …</table>
  {% for e in (d.get('encounters') or []) %}
    <tr><td>{{ e.get('date') }}</td><td>{{ e.get('present_history') }}</td></tr>
  {% endfor %}
</div>
```

## 4. Declare the view in a page

`projects/<app>/pages/patient_chart.yaml`:

```yaml
tabs:
  - key: visit
    label: Visit
    view: chart.visit
    permission: view_dashboard
    default: true
views:
  chart.visit:
    type: patient_chart
    query: onco.patient_visit
```

## 5. Supply the data with a query

Use a `compose` query to assemble everything the template needs in one read:

```yaml
onco.patient_visit:
  permission: view_dashboard
  compose:
    patient:
      single:
        model: Patients
        lookup: {param: patient_id, field: id}
      rows:
        patient_id: id
        name: {expr: "join_with(' ', [record.first_name, record.middle_name, record.last_name])"}
        age: {expr: "age(record.date_of_birth)"}
    encounters:
      model: Encounters
      filters: [{context: patient_id, field: patient_id, op: eq}]
      order: [{field: encounter_date, dir: desc}]
      paginate: false
    labs:
      model: LabTests
      filters: [{context: patient_id, field: patient_id, op: eq}]
      paginate: false
```

Return a **flat, template-shaped** payload (`patient`, `encounters`, `labs`, …)
so the template stays dumb: no joins, no SQL, no Python.

## 6. Test it

```python
html = client.get(f'/q/oncology.patient?patient_id={pid}').get_data(as_text=True)
for section in ('Basic Data', 'Present History', 'Investigations'):
    assert section in html
```

The repo already asserts this in `tests/oncoengine.py`
(`OK patient visit chart renders the legacy layout`).

## Rules of thumb

- The view type must be **generic**: any page can use it. Do not hardcode a
  patient key or a single page.
- No custom route or per-screen Python. If you need logic, add a query/command
  primitive or a view type.
- Enforce permissions on the **query** (`permission:`), not only on the tab.
- Never render internal keys (`id`, `_details`, raw JSON) to clinicians.
- Malformed/missing params must render an empty state, not a 500.
- Provide a print-friendly layout if the screen is clinical.

## Worked example: the oncology Visit chart

| Piece | File |
|---|---|
| Type registration | `hms/services/pages.py` (`VIEW_TYPES`) |
| Template routing | `templates/pages/shell.html` |
| Template | `templates/pages/views/patient_chart.html` |
| Page definition | `projects/oncoengine/pages/patient_chart.yaml` (`chart.visit`) |
| Data query | `projects/oncoengine/pages/_global.yaml` (`onco.patient_visit`) |

Result: one longitudinal sheet with Basic Data, Habits, Chief Complaint,
Past/Family/Present History, Examination, Investigations, Final/Full Diagnosis,
Chemotherapy, Recommendation, Treatment and Palliative Care — rendered from live
QF data.

## Patient in context

The original EMR keeps a selected patient across screens. QF supports the same
with two commands and session state:

```yaml
onco.patient.set_context:
  operation: session
  permission: view_dashboard
  required: [patient_id]
  session:
    set:
      patient_context_id: {expr: "int(data.get('patient_id'))"}

onco.patient.clear_context:
  operation: session
  permission: view_dashboard
  session:
    clear: [patient_context_id]
```

Wire them to page actions on the patient chart. The engine then renders the
context bar on every screen, using `patient_page` from `qf/app.yaml` for the
"Open chart" link.
