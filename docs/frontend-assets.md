# Self-hosted frontend assets

QF ships all runtime frontend dependencies locally under `static/vendor/`. No
page, template, widget or builder surface references a public CDN at runtime,
so the application is fully offline/air-gapped capable.

## Vendored libraries

Versions and per-file SHA-256 hashes are recorded in
`vendor/manifest.json`.

| Library | Version | License |
|---|---|---|
| Bootstrap (+ RTL) | 5.3.0 | MIT |
| jQuery | 3.7.1 | MIT |
| Select2 | 4.1.0-rc.0 | MIT |
| select2-bootstrap-5-theme | 1.3.0 | MIT |
| DataTables (+ Bootstrap 5) | 1.13.6 | MIT |
| Chart.js | 4.4.1 | MIT |
| htmx | 1.9.12 | BSD-2-Clause |
| Alpine.js (CSP build) | 3.14.1 | MIT |
| SortableJS | 1.15.2 | MIT |
| Font Awesome Free | 6.4.0 | Icons CC BY 4.0, Fonts SIL OFL 1.1, Code MIT |
| swagger-ui | 5.x | Apache-2.0 |

## Offline guarantees

- Templates use `url_for('static', filename='vendor/...')` for every asset.
- Font Awesome fonts are vendored under `static/vendor/fontawesome/6.4.0/webfonts/`
  and referenced relatively from the vendored CSS.
- `tests/offline_assets.py` fails if any `templates/` or `static/` source
  references a CDN host, or if a required vendored asset is missing or empty.
- `tests/e2e_offline.py` runs the full key-page flow with Playwright blocking
  every external network request and requires zero console/page/HTTP errors.

## Updating a vendored library

1. Download the exact release tarball from the project's official source into a
   temporary directory (never fetch at runtime).
2. Replace the contents of the matching `static/vendor/<library>/<version>/`
   directory. Keep the versioned directory name in sync with the release.
3. Update the version string in templates and `vendor/manifest.json`.
4. Recompute SHA-256 hashes: run the manifest generation snippet in the PR or
   `python -c` equivalent and commit the updated `manifest.json`.
5. Update the version table in this document.
6. Run `python tests/offline_assets.py` and `tests/e2e_offline.py`.

## Content-Security-Policy

The custom-widget sandbox uses a restrictive CSP (`hms/widgets/__init__.py`).
For the main document, inline scripts are used for QF payloads; tightening
`script-src` to `'self'` is optional and should be validated against the
inline payloads before enabling in production. No external hosts are required.
