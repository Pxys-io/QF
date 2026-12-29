# Typed settings and feature flags

Qrokflow loads typed setting/flag definitions from `qf/settings/*.yaml`.

## Settings

Each setting declares:
- `type`: `bool`, `int`, `string`, `secret`, `json`, `enum`
- `default`, `validation`, `scope` (`system`/`tenant`/`user`/`page`)
- `label`/`description`/`group`
- `permissions.read` / `permissions.write`

Runtime API (`hms.services.qf_settings`):
- `resolve_setting(key, default=_MISSING, tenant_id=None, user_id=None, page=None)`
- `set_setting(key, value, scope='system', tenant_id=None, user_id=None, actor=None)`
- `clear_setting_override(...)`
- `setting(key, default)` / `get_int(key, default)` remain backward compatible.

Precedence (highest first): env override (`QF_SETTING__<UPPER_KEY>`) > user override > tenant override > page override > system override/`SystemSetting` row > schema default > caller default.

Secrets (`type: secret`) are encrypted at rest (`enc:v1:`) using `QF_SETTINGS_SECRET` (falls back to `SECRET_KEY` derivation). API/UI helpers mask secrets (`setting_json`, list rows); runtime resolution returns the decrypted value for authorized programmatic use.

## Feature flags

Each flag declares `default`, `description`, `owner`, `percentage`, `roles`, `start_at`/`end_at`, and `kill_switch`.

Evaluation order: kill switch > schedule window > role filter > deterministic percentage rollout > explicit enabled > registry default.
Percentage rollout is deterministic by subject (`user:<id>` / `tenant:<id>` / `role:<name>`).

Runtime API:
- `is_flag_enabled(key, tenant_id=None, user_id=None, role=None, now=None)`
- `set_flag_override(...)` / `clear_flag_override(...)`

## Qrokflow

- Admin page: `settings.flags` (lists registry, edits setting values and flag overrides).
- Declarative commands: `operation: setting_set`, `operation: flag_set`, `operation: flag_clear`; legacy `operation: settings` remains supported.
- Queries: `settings.registry`, `settings.flags`, `settings.setting_detail`, `settings.flag_detail`.

## Compatibility

Existing `SystemSetting` rows and `operation: settings` pages continue to work. Unknown keys remain writable as legacy string settings; known keys are validated/coerced by type.
