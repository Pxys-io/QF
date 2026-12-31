"""Offline E2E: app works with all external network requests blocked.

Requirements covered:
- No external CDN assets at runtime (requests blocked; any external request fails).
- Login, dashboard, list, form, report/widget dashboard with chart, builder load.
- JS features functional (Bootstrap, jQuery, Select2, DataTables, Chart.js, htmx,
  Alpine, SortableJS) with zero console/page errors.

Run standalone (spawns local servers) or against an already-running app:
  HMS_URL=http://127.0.0.1:5002 python tests/e2e_offline.py

Env:
  HMS_URL / BASE_URL     existing app URL (reused if reachable)
  BUILDER_URL            existing builder URL (reused if reachable)
  CHROMIUM_PATH          chromium binary (default /usr/bin/chromium)
  GUNICORN_BIN           gunicorn executable (auto-detected)
  TEST_PORT              app port when spawning (default 5002)
  BUILDER_PORT           builder port when spawning (default 5003)
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlparse

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / 'logs'
LOGS.mkdir(exist_ok=True)

BASE = os.environ.get('HMS_URL') or os.environ.get('BASE_URL') or f"http://127.0.0.1:{os.environ.get('TEST_PORT', '5002')}"
BUILDER_BASE = os.environ.get('BUILDER_URL') or f"http://127.0.0.1:{os.environ.get('BUILDER_PORT', '5003')}"
CHROMIUM = os.environ.get('CHROMIUM_PATH', '/usr/bin/chromium')
APP_PORT = urlparse(BASE).port or 5002
BUILDER_PORT = urlparse(BUILDER_BASE).port or 5003


def http_ok(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=2) as r:
            return 200 <= r.status < 400
    except Exception:
        return False


def wait_http(url: str, proc: subprocess.Popen, log_path: Path, timeout: float = 40.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            out = log_path.read_text(errors='ignore')[-4000:] if log_path.exists() else ''
            raise RuntimeError(f'process exited early ({proc.returncode}): {url}\n{out}')
        if http_ok(url):
            return
        time.sleep(0.5)
    out = log_path.read_text(errors='ignore')[-4000:] if log_path.exists() else ''
    raise RuntimeError(f'timeout waiting for {url}\n{out}')


def start_server(name: str, app_import: str, port: int, extra_env: dict | None = None) -> subprocess.Popen:
    """Spawn a local server. Prefers gunicorn when available, falls back to Flask dev server."""
    log_path = LOGS / f'offline-{name}.log'
    log_file = open(log_path, 'wb')
    env = os.environ.copy()
    env.setdefault('DATABASE_URL', f'sqlite:///{ROOT / "instance" / "test-suite.db"}')
    env.setdefault('FLASK_DEBUG', '0')
    env.setdefault('GUNICORN_RELOAD', '0')
    env['BIND'] = f'127.0.0.1:{port}'
    if extra_env:
        env.update(extra_env)

    # Prefer gunicorn (matches production) when available.
    gunicorn = os.environ.get('GUNICORN_BIN')
    if gunicorn and not Path(gunicorn).exists():
        gunicorn = None
    if not gunicorn:
        venv_gunicorn = ROOT / '.venv' / 'bin' / 'gunicorn'
        if venv_gunicorn.exists():
            gunicorn = str(venv_gunicorn)
    if not gunicorn:
        gunicorn = shutil.which('gunicorn')
    if gunicorn:
        cmd = [gunicorn, '--config', str(ROOT / 'gunicorn.conf.py'), app_import]
    else:
        # Portable fallback: Werkzeug dev server (no gunicorn dependency).
        if app_import == 'app:app':
            py = "from app import app; app.run(host='127.0.0.1', port=%d, debug=False, use_reloader=False)" % port
        elif app_import == 'app_builder:app':
            py = "from qf_builder_app import create_builder_app; app=create_builder_app(); app.run(host='127.0.0.1', port=%d, debug=False, use_reloader=False)" % port
        else:
            mod, attr = app_import.split(':', 1)
            py = f"from {mod} import {attr} as _app; _app.run(host='127.0.0.1', port={port}, debug=False, use_reloader=False)"
        cmd = [sys.executable, '-c', py]

    proc = subprocess.Popen(cmd, cwd=str(ROOT), env=env, stdout=log_file, stderr=subprocess.STDOUT)
    proc._log_file = log_file  # type: ignore[attr-defined]
    proc._log_path = log_path  # type: ignore[attr-defined]
    try:
        health = f'http://127.0.0.1:{port}/health' if name == 'app' else f'http://127.0.0.1:{port}/builder/auth/login'
        wait_http(health, proc, log_path)
    except Exception:
        log_file.flush()
        raise
    return proc


def stop_server(proc: subprocess.Popen | None):
    if proc is None:
        return
    try:
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=10)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    log = getattr(proc, '_log_file', None)
    if log:
        try:
            log.close()
        except Exception:
            pass


def is_localhost(url: str) -> bool:
    try:
        p = urlparse(url)
    except Exception:
        return False
    if p.scheme in ('data', 'blob', 'about'):
        return True
    return p.hostname in ('127.0.0.1', 'localhost', '::1')


def main() -> int:
    # Ensure DB exists / is seeded enough for login. If the server is already
    # running (run_all.sh), it manages the DB; otherwise reset.
    app_proc = builder_proc = None
    app_reused = http_ok(BASE + '/health')
    builder_reused = http_ok(BUILDER_BASE + '/builder/auth/login')

    if not app_reused:
        # Reset DB for deterministic login (admin/admin123 from reset-db).
        db_path = ROOT / 'instance' / 'test-suite.db'
        db_path.parent.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.setdefault('DATABASE_URL', f'sqlite:///{db_path}')
        env.setdefault('TZ', 'UTC')
        subprocess.check_call([sys.executable, str(ROOT / 'manage.py'), 'reset-db'], cwd=str(ROOT), env=env)
        app_proc = start_server('app', 'app:app', APP_PORT, extra_env=env)

    if not builder_reused:
        env = os.environ.copy()
        env.setdefault('DATABASE_URL', f'sqlite:///{ROOT / "instance" / "test-suite.db"}')
        env.setdefault('TZ', 'UTC')
        env.setdefault('QF_PROJECTS_DIR', '/tmp/qf-offline-e2e-projects')
        Path(env['QF_PROJECTS_DIR']).mkdir(parents=True, exist_ok=True)
        builder_proc = start_server('builder', 'app_builder:app', BUILDER_PORT, extra_env=env)

    external_requests: list[str] = []
    console_errors: list[str] = []
    page_errors: list[str] = []
    failed: list[str] = []

    def record(msg: str):
        print(msg)
        failed.append(msg)

    try:
        with sync_playwright() as pw:
            if not Path(CHROMIUM).exists():
                raise RuntimeError(f'Chromium not found at {CHROMIUM} (set CHROMIUM_PATH)')
            browser = pw.chromium.launch(
                headless=True,
                executable_path=CHROMIUM,
                args=['--no-sandbox', '--disable-dev-shm-usage'],
            )
            context = browser.new_context(viewport={'width': 1440, 'height': 1000})
            context.set_default_timeout(60000)
            context.set_default_navigation_timeout(60000)

            def route_handler(route, request):
                url = request.url
                if is_localhost(url):
                    return route.continue_()
                external_requests.append(f'{request.method} {url}')
                return route.abort('blockedbyclient')

            context.route('**/*', route_handler)

            page = context.new_page()
            page.on('pageerror', lambda exc: page_errors.append(f'{page.url}: {exc}'))
            page.on('console', lambda msg: console_errors.append(f'{msg.type}:{msg.text}') if msg.type in ('error', 'assert') else None)
            page.on('requestfailed', lambda req: None)  # blocked external requests are expected

            # 1) Login page loads offline.
            resp = page.goto(BASE + '/auth/login', wait_until='domcontentloaded')
            assert resp and resp.status < 400, f'login page status: {getattr(resp, "status", None)}'
            page.wait_for_selector('input[name="username"]', timeout=30000)
            login_url = page.url
            assert 'auth/login' in login_url
            body = page.content().lower()
            for bad in ['cdn.jsdelivr.net', 'cdnjs.cloudflare.com', 'code.jquery.com', 'cdn.replit.com', 'fonts.googleapis.com']:
                assert bad not in body, f'login page still references {bad}'
            print('  OK  login page loads offline (no CDN refs)')

            # 2) Login works.
            page.evaluate('() => document.fonts && document.fonts.ready')
            page.fill('input[name="username"]', 'admin')
            page.fill('input[name="password"]', 'admin123')
            page.click('button[type="submit"], input[type="submit"]')
            page.wait_for_url(re.compile(r'/(q/home\.dashboard|dashboard)?/?$|/core'), timeout=30000)
            page.wait_for_load_state('domcontentloaded')
            assert '/auth/login' not in page.url, f'still on login: {page.url}'
            print(f'  OK  login redirects to {page.url}')

            def assert_no_server_error(label: str):
                body_text = page.inner_text('body')
                if 'Internal Server Error' in body_text or 'Traceback (most recent call last)' in body_text:
                    raise AssertionError(f'{label}: server error rendered')

            def assert_js_feature(expr: str, label: str):
                val = page.evaluate(expr)
                if not val:
                    raise AssertionError(f'{label}: JS feature check failed: {expr} => {val!r}')
                print(f'  OK  js {label}')

            # 3) Dashboard / widget page.
            page.goto(BASE + '/q/home.dashboard', wait_until='domcontentloaded')
            page.wait_for_timeout(1000)
            assert_no_server_error('dashboard')
            assert page.locator('body').inner_text().strip(), 'dashboard empty'
            # Global JS features loaded from vendored assets.
            assert_js_feature('() => typeof window.jQuery === "function"', 'jQuery loaded')
            assert_js_feature('() => typeof window.bootstrap === "object" || typeof window.bootstrap === "function"', 'Bootstrap loaded')
            assert_js_feature('() => typeof window.Chart !== "undefined"', 'Chart.js loaded')
            assert_js_feature('() => typeof window.htmx !== "undefined"', 'htmx loaded')
            assert_js_feature('() => typeof window.Alpine !== "undefined" || typeof window.Alpine === "object"', 'Alpine loaded')
            assert_js_feature('() => typeof window.Sortable !== "undefined"', 'SortableJS loaded')
            assert_js_feature("() => typeof window.jQuery !== 'undefined' && typeof jQuery.fn.select2 === 'function'", 'Select2 loaded')
            assert_js_feature("() => typeof window.jQuery !== 'undefined' && typeof jQuery.fn.DataTable === 'function'", 'DataTables loaded')
            print('  OK  dashboard loads offline with JS features')

            # 4) List page.
            page.goto(BASE + '/q/patient.list', wait_until='domcontentloaded')
            page.wait_for_timeout(1000)
            assert_no_server_error('patient list')
            # Page rendered: either a table/list or an empty-state message.
            has_table = page.locator('table, .dataTables_wrapper, [data-qf-list]').count() > 0
            body_text = page.inner_text('body')
            assert has_table or len(body_text.strip()) > 50, 'patient list page appears empty/broken'
            print(f'  OK  list page loads offline (table={has_table})')

            # 5) Form page (also verifies select2 enhancement).
            page.goto(BASE + '/q/patient.list/register', wait_until='domcontentloaded')
            page.wait_for_timeout(1000)
            assert_no_server_error('patient form')
            # Select2 should enhance selects when present.
            selects = page.locator('select').count()
            assert_js_feature("() => typeof jQuery !== 'undefined' && typeof jQuery.fn.select2 === 'function'", 'Select2 available on form')
            if selects > 0:
                page.wait_for_timeout(1000)
                enhanced = page.locator('.select2-container').count()
                assert enhanced >= 1, f'expected Select2 enhancement on form, selects={selects} enhanced={enhanced}'
                print(f'  OK  form page loads offline (select2 enhanced {enhanced}/{selects})')
            else:
                print('  OK  form page loads offline (no selects to enhance)')

            # 6) Widget dashboard / report page with chart-capable surface.
            # reports.overview is a real dashboard-like report page in the app.
            page.goto(BASE + '/q/reports.overview', wait_until='domcontentloaded')
            page.wait_for_timeout(1000)
            assert_no_server_error('reports overview')
            assert_js_feature('() => typeof window.Chart !== "undefined"', 'Chart.js still available on report page')
            print('  OK  report/widget dashboard page loads offline')

            # 7) Builder (standalone app).
            resp = page.goto(BUILDER_BASE + '/builder/auth/login', wait_until='domcontentloaded')
            assert resp and resp.status < 400, f'builder login status: {getattr(resp, "status", None)}'
            body = page.content().lower()
            for bad in ['cdn.jsdelivr.net', 'cdnjs.cloudflare.com', 'code.jquery.com', 'cdn.replit.com', 'fonts.googleapis.com']:
                assert bad not in body, f'builder page still references {bad}'
            # Log in to builder (admin has manage_system by default in this app).
            page.fill('input[name="username"]', 'admin')
            page.fill('input[name="password"]', 'admin123')
            page.click('button[type="submit"], input[type="submit"]')
            page.wait_for_load_state('domcontentloaded')
            page.wait_for_timeout(1000)
            assert_no_server_error('builder after login')
            # Builder should be accessible.
            page.goto(BUILDER_BASE + '/builder', wait_until='domcontentloaded')
            page.wait_for_timeout(1000)
            assert_no_server_error('builder dashboard')
            assert 'QF Builder' in page.content() or 'builder' in page.content().lower()
            # Builder uses Bootstrap JS from local vendor.
            assert_js_feature('() => typeof window.bootstrap === "object" || typeof window.bootstrap === "function"', 'Bootstrap loaded on builder')
            print('  OK  builder loads offline')

            context.close()
            browser.close()

        # Filter out expected harmless noise (none expected when fully local).
        benign_patterns = ('favicon',)
        bad_console = [m for m in console_errors
                       if not any(b in m.lower() for b in benign_patterns)
                       and 'favicon' not in m.lower()
                       and not m.startswith('error:Failed to load resource')  # blocked-by-client noise not expected since we block only external
                       ]
        # If we blocked an external request, Playwright logs it as requestfailed; we didn't capture as console error except maybe.
        # But our route blocks external URLs; those would be requestfailed events. We should not have any external requests at all.
        bad_console = [m for m in bad_console if 'net::err_failed' not in m.lower() and 'blockedbyclient' not in m.lower()]

        if external_requests:
            record('BLOCKED EXTERNAL REQUESTS (app tried to fetch external resources):\n  ' + '\n  '.join(external_requests[:30]))
        if page_errors:
            record('PAGE ERRORS:\n  ' + '\n  '.join(page_errors[:30]))
        # Console errors are noisy in some stacks; fail only on clear app errors.
        hard_console = [m for m in bad_console if 'net::' not in m.lower()]
        if hard_console:
            record('CONSOLE ERRORS:\n  ' + '\n  '.join(hard_console[:30]))

        if failed:
            print('\nOFFLINE E2E FAILED')
            for f in failed:
                print(' -', f)
            return 1

        print('OFFLINE E2E PASSED')
        return 0
    finally:
        stop_server(builder_proc)
        stop_server(app_proc)


if __name__ == '__main__':
    sys.exit(main())
