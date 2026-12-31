"""Crawl every page, collect internal links, and report ones that 404/405."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('DATABASE_URL', 'sqlite:///' + os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'instance', 'test.db'))
from urllib.parse import urljoin, urlparse
from playwright.sync_api import sync_playwright
from app import app

BASE = os.environ.get('HMS_URL', 'http://127.0.0.1:5000')
CHROMIUM = os.environ.get('CHROMIUM_PATH', '/usr/bin/chromium')

# /builder is a cross-process redirect to the standalone builder; nginx
# proxies it in production. The HMS crawler only validates HMS pages.
skip_prefixes = ('/auth/logout', '/uploads/', '/q/files/', '/q/reports.overview/export/',
                 '/health', '/favicon.ico', '/static/', '/builder', '/api/', '/q/api/')
pages = sorted({r.rule for r in app.url_map.iter_rules()
                if 'GET' in r.methods and '<' not in r.rule
                and not r.rule.startswith('/static')
                and r.rule not in ('/favicon.ico', '/health')
                and r.endpoint not in ('static', 'builder_redirect')
                and not r.endpoint.startswith(('api.', 'q_api.', 'api_v1.'))})

failures = []
checked = set()

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True, executable_path=CHROMIUM,
                                 args=['--no-sandbox'])
    context = browser.new_context()
    page = context.new_page()
    page.goto(BASE + '/auth/login', wait_until='domcontentloaded')
    page.fill('input[name="username"]', 'admin')
    page.fill('input[name="password"]', 'admin123')
    page.click('button[type="submit"], input[type="submit"]')
    page.wait_for_load_state('domcontentloaded')
    page.wait_for_timeout(500)

    links = set()
    for path in pages:
        if path in ('/auth/login', '/auth/logout'):
            continue
        resp = page.goto(BASE + path, wait_until='domcontentloaded')
        if resp and resp.status >= 400:
            failures.append((resp.status, path, 'page'))
            continue
        hrefs = page.eval_on_selector_all('a[href]', 'els => els.map(e => e.getAttribute("href"))')
        for href in hrefs:
            if not href or href.startswith(('#', 'mailto:', 'javascript:', 'data:')):
                continue
            url = urljoin(BASE + path, href)
            parsed = urlparse(url)
            if f'{parsed.scheme}://{parsed.netloc}' != BASE:
                continue
            if any(parsed.path.startswith(p) for p in skip_prefixes):
                continue
            links.add(parsed.path + (('?' + parsed.query) if parsed.query else ''))

    for path in sorted(links):
        if path in checked:
            continue
        checked.add(path)
        r = context.request.get(BASE + path, max_redirects=0)
        location = r.headers.get('location', '') or ''
        if r.status >= 400:
            failures.append((r.status, path, 'link'))
        elif r.status in (301, 302, 303) and '/auth/login' in location:
            failures.append((r.status, path, 'auth-redirect'))
    browser.close()

print(f'pages checked: {len(pages)}  unique links checked: {len(checked)}')
for status, path, kind in failures:
    print(f'BROKEN {status} {kind} {path}')
if failures:
    sys.exit(1)
print('LINK CHECK PASSED')
