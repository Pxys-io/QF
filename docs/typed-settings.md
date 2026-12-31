# Typed settings and feature flags (P1.29)

QF provides a typed settings/feature-flag registry declared in YAML and resolved by a local service.

## Registry

- Definitions: `qf/settings/*.yaml`
- Sections: `settings:` and `feature_flags:`
- Setting fields: `key`, `type` (`bool|int|float|string|secret|json|enum`), `default`, `scope` (`system|tenant|user|page`), `label/description/group`, `permission`, `validation`, `options`.
- Flag fields: `key`, `default`, `description`, `owner`, `scope`, `permission`, `rollout_percentage`, `kill_switch`, `start_at/end_at`.

## Precedence

- Settings: `env > page > user > tenant > system/legacy > default`.
- Env override: `QF_SETTING__<KEY>` (uppercase key), e.g. `QF_SETTING__WAITING_ALARM_MINUTES=77`.
- System-scoped settings reject tenant/user/page overrides.
- Unknown legacy `SystemSetting` keys remain readable/writable for compatibility.

## Secrets

- `type: secret` values are encrypted at rest (`cryptography` Fernet; key derived from `QF_SETTINGS_SECRET` or app `SECRET_KEY`).
- Secret values are masked (`********`) in list/detail/query/command responses.
- Legacy plaintext secret values are accepted (read path decrypts/accepts legacy plaintext).

## Feature flags

- Deterministic rollout by stable hash of flag key + subject (`tenant:<id>` / `user:<id>`).
- Evaluation order: schedule window (inactive outside `start_at/end_at`) -> kill switch -> enabled + rollout.
- Tenant/user/system overrides stored in `feature_flag_overrides`.
- Changes are audited.

## Storage

- `system_settings`: canonical legacy/system key/value store (kept compatible).
- `setting_overrides`: scoped typed overrides (tenant/user/page/system).
- `feature_flag_overrides`: scoped flag overrides/rollout/schedule/kill switch.

## QF surfaces

- Expression helper: `setting('key', default)` resolves via typed service with legacy fallback.
- Queries (services): `settings.registry`, `settings.flags`, `settings.detail`.
- Commands (services): `settings.set`, `flags.set`, `flags.clear`.
- Admin page: `settings.flags` (`hms/pages/definitions/settings_flags.yaml`).

## Notes

- No external SaaS/experimentation service.
- Schedule uses local `start_at/end_at` timestamps; jobs-based scheduling can be layered via QF jobs when present.
