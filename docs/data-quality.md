# Generic data quality, duplicates and merge (P1.23 / #59)

QF provides a generic data-quality layer (no per-screen Python routes). Rules, scans and merges are declared/operated through QF domain capabilities and the `admin.data_quality` page.

## Rule metadata (per table/model)

`data_quality_rules` stores reusable rules:

- `rule_type`: `unique`/`normalize`, `format` (regex/email/phone), `range`, `presence`, `cross_field` (safe expression), `cross_record`, `fuzzy` (duplicate match).
- `config` JSON examples:
  - normalization: `{"normalization":"email"}` or `{"normalization":"phone"}`
  - fuzzy: `{"fields":[{"field":"first_name","algorithm":"ratio","weight":1},{"field":"phone","algorithm":"exact","normalization":"phone","weight":2}],"threshold":0.8}`
  - format: `{"regex":"^[A-Z0-9-]+$"}` or `{"format":"email"}`
  - range: `{"min":0,"max":100}`
  - cross-field: `{"expr":"end_date >= start_date","message":"End date must be after start date"}`
- `severity`/`action`: `warn` (flag), `block` (fail closed), `merge_candidate`.
- `dedupe_policy`: `warn`/`block`/`ignore`/`merge` (for import/command write policy).

Normalization is deterministic and local: casefold/whitespace, email, phone digit canonicalization. Fuzzy matching is local (token overlap, Levenshtein/edit distance, Soundex-like, ratio) with weighted field scores and threshold.

## Validation hook / import dedupe policy

Declarative command specs can opt into quality enforcement:

```yaml
quality:
  table: patients
  context: import   # save|import
  policy: block     # block fails closed on blocking issues
```

The hook evaluates active rules and blocks when configured (`severity/action` block or blocking policy). This is the generic integration point for P1.10/P1.9 style flows.

## Duplicate scan worklist

- `data_quality.scan` (domain.system command) creates/runs a duplicate scan (`mode: sync` or background job thread).
- `duplicate_scans` / `duplicate_candidates` store scan status and candidate pairs with score + reasons.
- UI: Settings -> Data quality -> Duplicate candidates / Run scan.

## Generic merge / unmerge

- `data_quality.preview` previews FK remaps/conflicts for any model/table.
- `data_quality.merge` remaps FK references to the survivor, deactivates/redirects the duplicate, writes `merge_audits` snapshot + audit log. It fails closed on unique/FK conflicts.
- `data_quality.unmerge` restores row FKs and duplicate state from the audit snapshot (when feasible).
- UI: Settings -> Data quality -> Merges / Merge records / Unmerge.

## QF primitives

Step primitives (generic): `data_quality.evaluate`, `data_quality.scan`, `data_quality.merge_preview`, `data_quality.merge`, `data_quality.unmerge`.

Domain capabilities (domain.system): `data_quality.rules/rule/candidates/preview/merges/evaluate` and commands `data_quality.rule.save/scan/merge/unmerge`.
