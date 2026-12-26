# Bundled clinical terminology

- `ichi_codes.tsv.gz` — WHO International Classification of Health
  Interventions (ICHI), English simple tabulation, version 2026-11-23.
  Source: https://icd.who.int/dev11/downloads/ (ICHI simplified output).
  ICHI is published by WHO under the ICD-11 licensing terms; attribution is
  required when redistributing. The file is stored as `code<TAB>title`.
- `icd10_fallback.json` — small common-subset of ICD-10-CM used as an offline
  fallback. The live dictionary is fetched from the NLM Clinical Tables API
  (https://clinicaltables.nlm.nih.gov/api/icd10cm/v3/search), which is free
  and requires no key. ICD-10-CM is maintained by CDC/CMS.
