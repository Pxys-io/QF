# Queries and expressions

## Query definition

Queries are declared under top-level `queries:` in a page or shared `_global.yaml`. Every query has `permission:` and chooses a query mode.

```yaml
queries:
  patient.census:
    permission: view_patients
    model: Patient
    rows:
      id: id
      name: {expr: "record.first_name + ' ' + record.last_name"}
      age: {expr: "age(record.date_of_birth)"}
      gender: gender
    filters:
      - {field: is_active, op: eq, value: true}
      - {param: q, field: last_name, op: like}
    search: [first_name, last_name, patient_number]
    order: [{field: created_at, dir: desc}]
    paginate: false
```

## Query modes (14)

| Mode | Shape | Returns / use |
|---|---|---|
| `rows` (default) | `model`, `rows`, `filters`, `search`, `order`, `limit`, pagination, `counts`, `relations`, `computed`, `lookups`, `distinct`, `union` etc. | list rows |
| `single` | `single: {model, lookup: {param, field}, defaults, resolve, order}` + `rows`/`relations`/`counts`/`lookups`/`dynamic_fields` | one record / form defaults |
| `summary` | `summary: {key: {model, filters, where, sum, avg, expr}}` + optional `computed` | counters/aggregates |
| `compose` | named sections each a full query/summary spec; `flatten_compose` merges maps | composite screens/reports |
| `switch` | `switch: {param, cases: {value: <query spec>}, default: <query spec>}` | conditional query choice |
| `series` | `series: {model, filters, x, order, limit, metrics}` | pivoted chart series points |
| `union` | `union: {sources: [<query spec> + kind], order, limit}` | merged timeline/different models |
| `board` | `board: {model, group_by, filters, lanes, item, stats}` | grouped board lanes + item cards + stats |
| `expand` | `expand: {model, filters, fields, each, value, label, order}` | option cross-product lists |
| `aggregate` | `aggregate: {model, group_by, group_date, count, sum, avg, filters, order, limit, rows}` | grouped aggregate rows |
| `context` | `context: {model, lookup, label, value, meta}` | `{label,value,meta[]}` context record |
| `constant` | `constant: {key: literal|{param, default}|{expr}}` | computed constants/settings |
| `service` | `service: <python connector / qf service name>` + `service_name` | delegate to service/connector |
| `dynamic_fields` | `dynamic_fields` / `single.dynamic` templates from JSON lists (`through`, `source`, `fields`, `append`, `values`) | dynamic form/row expansion |

Multi-section reports can also declare `compose` sections; reporting primitives add cache/schedule/export metadata.

## Filters and operators

Filter item keys: `param`, `field`, `op`, `value`, `default`, `default_expr`, `skip`, `map`, `column`, `other`, `mode`, `where`, `query` (for `in_query`).

Supported operators:

`eq`, `ne`, `like` (case-insensitive pattern `%value%`), `ilike` (alias expected), `in`, `gte`, `lte`, `gt`, `lt`, `period` (`today|week|upcoming`), `within` (windows `24h|48h|72h|7d|30d`), `column_lte`, `column_gte` (compare two columns), `date`/`date_eq` (compare date(column) to ISO/today), `in_query` (subquery membership), `exists`/`empty` (relation existence with `where` predicates).

Filter groups: `filters: [{any: [filter, ...]}]` ORs predicates from one parameter.

System behavior: filters with missing/empty values are skipped (unless default/value given); static `value:`, `map:` value mapping, `skip:` list, `all_if_patient_context`, dotted relation paths (`relation.field` with `.has()` search clauses), `distinct: {by, prefer}`, `post_filters` (expression filters over rendered rows), `fallback`/`fallback_when`, `ensure:` dictionary seeders.

## Rows projection

`rows:` map output keys to:

- string: attribute path (`patient`, `department.display_name`, dotted paths supported)
- `{field: name, format: money|date|datetime|title|bool|patient|catalog|...}` with `default`/`fallback_field`
- `{expr: "..."}` — safe expression evaluated with `record`/row/context/params
- `relations:` / `lookups:` / `counts:` / `relation_aggregates:` blocks render related record lists/one-latest/aggregate counts/sums
- `json_rows:` projects JSON columns as row lists with field maps
- `aggregates:` picks latest/aggregated related record values
- `computed:` expressions over partially built rows
- `row_class:` expression returning CSS class

`search:` fields use `ILIKE` clauses (dotted relation fields supported). `order:` list of `{field, dir}`; `paginate: false` or `{page_param, size}`; `limit` applies when pagination disabled.

`single` supports `defaults` with literal/`{param, default}`/`{expr}`, `resolve:` fallbacks, `context_model`/`context_param`/`context_as`, `relations`, `counts`, `lookups`, `dynamic_fields`, `record_fields` for meta tables.

## Global search indexes

Pages/shared YAML can declare search metadata:

```yaml
search_indexes:
  patients:
    model: Patient
    title: {expr: "record.first_name + ' ' + record.last_name"}
    permission: view_patients
    fields: [first_name, last_name, patient_number]
    url: {page: patient.workspace, params: {patient_id: id}}
```

Search uses SQLite FTS5 with a SQL LIKE fallback. See [Platform features](platform-features.md#global-search) for admin/CLI/facets/widgets.

## Catalogs

Use catalogs instead of hard-coded option queries:

```yaml
fields:
  - {key: gender, label: Gender, type: select,
     options: {catalog: genders, use_code: true}}
```

Catalog helpers (`ensure_catalogs`) are seeded from page/catalog definitions.

## Safe expressions

Expressions appear in `expr:` fields across queries/commands/widgets/fields/actions and run through a restricted AST evaluator (`safe_eval`). Allowed:

- literals, arithmetic, comparisons, boolean `and/or/not`, ternary (`a if cond else b`)
- indexing `d['key']`, attributes/methods on safe values (str/list/dict/date/datetime methods like `.lower()`, `.replace()`, `.title()`, `.split()`, `.isoformat()`)
- named functions: `abs`, `age`, `all`, `any`, `chips`, `coalesce`, `collect`, `date`, `datetime`, `days_ago`, `days_between`, `decimal`, `elapsed`, `first_where`, `flatten_dict`, `int`, `float`, `join_parts`, `join_with`, `len`, `lower`, `max`, `min`, `minutes_since`, `money`, `now`, `number_series`, `sequence(key, idempotency_key=None, scope=None)` (offline-idempotent sequence IDs, see [Sequences](sequences.md)), `round`, `setting`, `split_list`, `str`, `summary`, `medication_summary`, `title`, `to_json`, `today`, `upper`, `deposit_balance`, `page_url`, `audit_detail`, etc.
- common safe helpers: `summary(...)` for readable clinical JSON, `string`/list/dict/date methods.

Rejected: imports, arbitrary function calls, lambda/exec/eval/dunder escapes.

### Formatters

Field/row values format via `format:`: `money`, `number`, `date`, `datetime`, `title`, `bool`, `patient`, `catalog`, `choices`/`choice` maps, plus format args (`money` precision/currency formatting as supported by runtime helpers).

### Predicate grammar

`qf_predicates.evaluate(predicate, values)` evaluates safe declarative predicate trees used by client/server UI:

- `all: [pred,...]`, `any: [pred,...]`, `not: pred`
- leaf `{field, op, value}` with `eq`, `ne`, `in`, `not_in`, `contains`, `truthy`, `falsy`, `empty`, `not_empty`, `gt/gte/lt/lte`; `value` may be `{field: other_field}`
