# Frontend assets (offline / air-gapped)

QF serves all runtime frontend assets locally from `static/vendor/`. No page or
runtime script fetches CDN assets.

## Vendored assets

The authoritative inventory (exact versions, licenses, source URLs, SHA-256,
byte sizes) is `static/vendor/manifest.json`.

| Asset | Version | License | Local path |
|---|---:|---|---|
| Bootstrap CSS (LTR/RTL) + bundle JS | 5.3.0 | MIT | `static/vendor/bootstrap/5.3.0/` |
| Replit Bootstrap dark theme (login) | 0.1.0-replit-2024 | MIT (Bootstrap-based; Replit distribution) | `static/vendor/bootstrap/5.3.0/bootstrap-agent-dark-theme.min.css` |
| Font Awesome Free (CSS + webfonts) | 6.4.0 | Code MIT; Icons CC BY 4.0; Fonts SIL OFL 1.1 | `static/vendor/fontawesome/6.4.0/` |
| jQuery | 3.7.1 | MIT | `static/vendor/jquery/3.7.1/` |
| DataTables core + Bootstrap 5 integration | 1.13.6 | MIT | `static/vendor/datatables/1.13.6/` |
| Select2 | 4.1.0-rc.0 | MIT | `static/vendor/select2/4.1.0-rc.0/` |
| Select2 Bootstrap 5 theme | 1.3.0 | MIT | `static/vendor/select2-bootstrap-5-theme/1.3.0/` |
| Chart.js (UMD) | 4.4.7 | MIT | `static/vendor/chartjs/4.4.7/chart.umd.min.js` |
| htmx | 1.9.12 | BSD-2-Clause | `static/vendor/htmx/1.9.12/htmx.min.js` |
| Alpine.js (CSP build) | 3.14.1 | MIT | `static/vendor/alpinejs-csp/3.14.1/cdn.min.js` |
| SortableJS | 1.15.2 | MIT | `static/vendor/sortablejs/1.15.2/Sortable.min.js` |
| Swagger UI (CSS + bundle) | 5.17.14 | Apache-2.0 | `static/vendor/swagger-ui/5.17.14/` |

Notes:
- The Replit dark theme originally imported Google Fonts over HTTPS. That
  `@import` was removed for air-gapped/offline use; the theme falls back to
  system fonts.
- Chart.js was previously referenced as an unpinned CDN URL; it is now pinned to
  an exact version and served locally.
- Swagger UI is pinned to an exact version (not `5.x` / latest).

## Where assets are referenced

- Main app shell: `templates/base.html`
- Login: `templates/auth/login.html`
- Standalone builder shell/login: `templates/builder/standalone_base.html`,
  `templates/builder/standalone_login.html`
- API docs (Swagger UI): `hms/views/api.py` (`/api/docs`, `/api/swagger`)

All references use `url_for('static', filename='vendor/...')` (or the equivalent
`/static/vendor/...` path in the small API docs HTML response).

## Offline / air-gap deployment

- No runtime internet access is required for the UI.
- Fonts/icons are local (Font Awesome webfonts are vendored under
  `static/vendor/fontawesome/6.4.0/webfonts/`).
- Do not add CDN `<script src>`, `<link href>`, or CSS `@import url(https://...)`
  references to templates/static/runtime Python. The guard test fails on them.

## Update procedure (no runtime external fetch)

1. Choose the exact upstream version (no `latest`, no floating ranges).
2. Download the required distributable files (minified CSS/JS and any referenced
   fonts/images) from the official release/CDN.
3. Place them under `static/vendor/<name>/<version>/` preserving relative paths
   expected by the CSS (e.g. Font Awesome `../webfonts/`).
4. Remove/replace any external `@import`/`url(https://...)` runtime references in
   vendored CSS.
5. Update `static/vendor/manifest.json` with name, exact version, license,
   source URL, local path, sha256 and byte size.
6. Update this document.
7. Run verification:
   - `python3 tests/offline_assets.py`
   - `CHROMIUM_PATH=/path/to/chromium python3 tests/e2e_offline.py` (or via
     `tests/run_all.sh` which runs it after the main e2e)
8. Confirm `git grep -n "cdn.jsdelivr\|cdnjs.cloudflare\|code.jquery\|cdn.replit\|fonts.googleapis" -- templates static hms`
   only matches provenance metadata in `static/vendor/manifest.json`.

## Tests / evidence

- `tests/offline_assets.py` - forbids runtime CDN refs in templates/static/
  runtime Python surfaces, validates manifest coverage and SHA-256 hashes, and
  enforces exact-pinned versions (including Swagger UI).
- `tests/e2e_offline.py` - Playwright E2E with external requests blocked; proves
  login, dashboard, list, form, report/widget dashboard (Chart.js loaded), and
  builder load and key JS features work offline.
- `tests/run_all.sh` runs `offline_assets` in the unit-test loop and
  `e2e_offline.py` in the browser E2E phase.
