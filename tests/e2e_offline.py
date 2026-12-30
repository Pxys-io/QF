"""Offline (air-gapped) E2E test.

Runs the app with all external network blocked and verifies that the key
pages still load with zero console/page/HTTP errors and that the vendored JS
enhancements (Bootstrap, Select2, Chart.js, Alpine) are available.
"""
import os
import re
import subprocess
import sys
import time
import urllib.request
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

BASE = os.environ.get('HMS_URL', 'http://127.0.0.1:5002').rstrip('/')
BUILDER = os.environ.get('BUILDER_URL', 'http://127.0.0.1:5001').rstrip('/')
DB_URL = os.environ.get('DATABASE_URL', 'sqlite:///' + os.path.join(ROOT, 'instance', 'test-suite.db'))

CHROMIUM_CANDIDATES = [
    os.environ.get('CHROMIUM_PATH'),
    '/repl/tools/bin/chromium',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
]
CHROMIUM = next((p for p in CHROMIUM_CANDIDATES if p and os.path.exists(p)), None)

external_requests = []
errors = []
console_errors = []
http_errors = []


def chromium_path():
    if CHROMIUM is None:
        raise RuntimeError('no chromium executable found; set CHROMIUM_PATH')
    return CHROMIUM


def wait_ready(url, path='/health', timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url.rstrip('/') + path, timeout=3) as resp:
                if resp.status < 500:
                    return True
        except Exception:
            pass
        time.sleep(1)
    return False


def spawn_server(module, port, url):
    """Spawn a gunicorn server if it is not already responding."""
    probe = '/health' if '5002' in url or module == 'app' else '/builder/auth/login'
    if wait_ready(url, probe, timeout=3):
        return None
    env = os.environ.copy()
    env['DATABASE_URL'] = DB_URL
    if not env.get('BEND_BIN'):
        for c in ['/home/runner/workspace/GoodWill/state/bend/bin/bend',
                  os.path.expanduser('~/.bend/bin/bend'),
                  '/usr/local/bin/bend', '/usr/bin/bend']:
            if os.path.isfile(c):
                env['BEND_BIN'] = c
                env.setdefault('BEND_HOME', os.path.dirname(os.path.dirname(c)))
                break
    env['BIND'] = '127.0.0.1:' + str(port)
    env['BUILDER_PORT'] = str(port)
    env['GUNICORN_RELOAD'] = '0'
    env['QF_PROJECTS_DIR'] = '/tmp/qf-offline-builder-projects'
    subprocess.run(['rm', '-rf', env['QF_PROJECTS_DIR']], check=False)
    os.makedirs(env['QF_PROJECTS_DIR'], exist_ok=True)
    log = open(os.path.join(ROOT, 'logs', 'offline-' + module + '.log'), 'w')
    proc = subprocess.Popen(
        [os.path.join(ROOT, '.venv', 'bin', 'gunicorn'),
         '--config', os.path.join(ROOT, 'gunicorn.conf.py'),
         module + ':app'],
        cwd=ROOT, env=env, stdout=log, stderr=log)
    if not wait_ready(url, probe, timeout=60):
        proc.terminate()
        raise RuntimeError(module + ' did not become ready')
    return proc


def is_local(url):
    parsed = urlparse(url)
    host = parsed.hostname
    if host in (None, 'localhost', '127.0.0.1'):
        return True
    if url.startswith('data:') or url.startswith('blob:') or url.startswith('file:'):
        return True
    return False


def handle_route(route, request):
    if is_local(request.url):
        route.continue_()
    else:
        external_requests.append(request.url)
        route.abort()


def record_response(resp):
    if resp.status >= 400:
        http_errors.append((resp.status, resp.url))


def check_page(page, label):
    body = page.inner_text('body')
    if 'Internal Server Error' in body or 'Traceback (most recent call last)' in body:
        raise AssertionError(label + ': server error page rendered')
    for marker in ('Error creating', 'Error processing', 'Error submitting', 'Error updating'):
        if marker in body:
            flash = body[body.find(marker):body.find(marker) + 300]
            raise AssertionError(label + ': ' + flash)
    print('  OK  ' + label)


procs = []
try:
    p = spawn_server('app', 5002, BASE)
    if p is not None:
        procs.append(p)
    p = spawn_server('app_builder', 5001, BUILDER)
    if p is not None:
        procs.append(p)

    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True,
            executable_path=chromium_path(),
            args=['--no-sandbox', '--disable-dev-shm-usage'],
        )
        context = browser.new_context(viewport={'width': 1440, 'height': 1000})
        context.route('**/*', handle_route)
        page = context.new_page()
        page.set_default_timeout(60000)
        page.set_default_navigation_timeout(60000)
        page.on('pageerror', lambda exc: errors.append(str(page.url) + ': ' + str(exc)))
        page.on('console', lambda msg: console_errors.append(msg.text) if msg.type == 'error' else None)
        page.on('response', record_response)

        # 1. Login page loads offline.
        page.goto(BASE + '/auth/login', wait_until='domcontentloaded')
        page.wait_for_selector('input[name="username"]', timeout=60000)
        assert page.evaluate('() => typeof bootstrap !== "undefined"')
        print('  OK  offline login page + bootstrap')

        # 2. Login and dashboard.
        page.fill('input[name="username"]', 'admin')
        page.fill('input[name="password"]', 'admin123')
        page.click('button[type="submit"], input[type="submit"]')
        page.wait_for_url(re.compile(r'/(dashboard)?$|/core'), timeout=30000)
        check_page(page, 'offline login -> dashboard')
        assert page.evaluate('() => typeof Chart !== "undefined"')

        # 3. Patient list.
        page.goto(BASE + '/q/patient.list', wait_until='domcontentloaded')
        check_page(page, 'offline patient list')

        # 4. Staff form with searchable dropdowns.
        page.goto(BASE + '/q/staff.directory/new', wait_until='domcontentloaded')
        page.wait_for_function(
            "() => document.querySelectorAll('.select2-container').length >= 1",
            timeout=30000)
        print('  OK  offline searchable dropdowns')

        # 5. Register a patient and open chart tab.
        page.goto(BASE + '/q/patient.list/register', wait_until='domcontentloaded')
        page.fill('input[name="first_name"]', 'Offline')
        page.fill('input[name="last_name"]', 'Patient')
        page.fill('input[name="date_of_birth"]', '1990-05-12')
        page.select_option('select[name="gender"]', label='Female')
        page.fill('input[name="phone"]', '+1-555-0199')
        with page.expect_navigation(wait_until='domcontentloaded'):
            page.click('#qrokflow-form button[type="submit"]', force=True)
        check_page(page, 'offline create patient')
        m = re.search(r'patient_id=(\d+)', page.url)
        assert m, page.url
        pid = m.group(1)
        page.goto(BASE + '/q/patient.workspace?patient_id=' + pid + '&tab=vitals',
                  wait_until='domcontentloaded')
        check_page(page, 'offline patient chart tab')
        assert page.evaluate('() => typeof Chart !== "undefined"')

        # 6. Builder login + shell.
        page.goto(BUILDER + '/builder/auth/login', wait_until='domcontentloaded')
        page.wait_for_selector('input[name="username"]', timeout=60000)
        page.fill('input[name="username"]', 'admin')
        page.fill('input[name="password"]', 'admin123')
        page.click('button[type="submit"], input[type="submit"]')
        page.wait_for_url(re.compile(r'/builder'), timeout=30000)
        check_page(page, 'offline builder')
        assert page.evaluate('() => typeof bootstrap !== "undefined"')
        print('  OK  offline builder')

        browser.close()

    if external_requests:
        print('EXTERNAL REQUESTS (should be none):')
        for u in external_requests:
            print('  - ' + u)
        raise AssertionError('external network requests attempted while offline')

    if errors:
        print('JS page errors:')
        for e in errors:
            print('  - ' + e)
        raise AssertionError('JS page errors present')
    if console_errors:
        print('Console errors:')
        for e in console_errors:
            print('  - ' + e)
        raise AssertionError('console errors present')
    if http_errors:
        print('HTTP errors:')
        for e in http_errors:
            print('  - ' + str(e))
        raise AssertionError('HTTP errors present')

    print('OFFLINE E2E PASSED')
finally:
    for proc in procs:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
