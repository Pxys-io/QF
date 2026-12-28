"""Headless-browser E2E smoke test for HMS (SQLite).

Runs against a live server (HMS_URL, default http://127.0.0.1:5000).
Reset the database first: ./hms.sh reset
"""
import base64
import os
import re
import sys
from urllib.parse import urljoin, urlparse
from playwright.sync_api import sync_playwright, expect

BASE = os.environ.get('HMS_URL', 'http://127.0.0.1:5000')
CHROMIUM = os.environ.get('CHROMIUM_PATH', '/usr/bin/chromium')
SCREENSHOT = os.environ.get('HMS_SCREENSHOT', '/tmp/hms-dashboard.png')
errors = []
http_errors = []
console_errors = []


def fill_autocomplete(page, field, text, select=True):
    """Fill an autocomplete. Select an existing option, or type free text."""
    input_selector = f'input#field-{field}-label'
    if select:
        options = page.locator(f'#field-{field}-options option')
        target = None
        for index in range(options.count()):
            label = options.nth(index).get_attribute('value')
            if label and text.lower() in label.lower():
                target = label
                break
        if target is None:
            raise AssertionError(f'no autocomplete option containing {text!r} for {field}')
        page.fill(input_selector, target)
    else:
        page.fill(input_selector, text)
    page.dispatch_event(input_selector, 'change')


def select_contains(page, selector, text):
    """Select the first <option> whose visible text contains `text`."""
    options = page.locator(selector + ' option')
    count = options.count()
    for i in range(count):
        label = options.nth(i).inner_text()
        if text.lower() in label.lower():
            page.select_option(selector, index=i)
            return
    raise AssertionError(f'option containing {text!r} not found in {selector}')


def follow_link(page, selector):
    """Follow a link by href even when it lives inside a closed dropdown menu."""
    link = page.locator(selector).first
    href = link.get_attribute('href')
    if href:
        page.goto(urljoin(page.url, href), wait_until='domcontentloaded')
    else:
        link.click(force=True)


def record_response(resp):
    if resp.status >= 400:
        http_errors.append((resp.status, resp.url))


def check_page(page, label):
    body = page.inner_text('body')
    if 'Internal Server Error' in body or 'Traceback (most recent call last)' in body:
        raise AssertionError(f'{label}: server error page rendered')
    for marker in ('Error creating', 'Error processing', 'Error submitting', 'Error updating'):
        if marker in body:
            flash = body[body.find(marker):body.find(marker) + 300]
            raise AssertionError(f'{label}: {flash}')
    print(f'  OK  {label}')


with sync_playwright() as pw:
    browser = pw.chromium.launch(
        headless=True,
        executable_path=CHROMIUM,
        args=['--no-sandbox', '--disable-dev-shm-usage'],
    )
    context = browser.new_context(viewport={'width': 1440, 'height': 1000})
    page = context.new_page()
    # The app loads Bootstrap/jQuery/Select2 from public CDNs, which are slow
    # or intermittent on some networks. Allow them to finish rather than racing
    # a 30s default against a half-rendered page.
    page.set_default_timeout(120000)
    page.set_default_navigation_timeout(120000)
    page.on('pageerror', lambda exc: errors.append(f'{page.url}: {exc}'))
    page.on('console', lambda msg: console_errors.append(msg.text) if msg.type == 'error' else None)
    page.on('response', record_response)

    # 1. Login
    page.goto(BASE + '/auth/login', wait_until='domcontentloaded')
    page.wait_for_selector('input[name="username"]', timeout=60000)
    # Remote icon fonts widen the submit button when they arrive; wait for them
    # so the click does not race a layout shift.
    page.evaluate('() => document.fonts.ready')
    page.fill('input[name="username"]', 'admin')
    page.fill('input[name="password"]', 'admin123')
    page.click('button[type="submit"], input[type="submit"]')
    page.wait_for_url(re.compile(r'/(dashboard)?$|/core'), timeout=30000)
    assert 'HealthOS' in page.content()
    check_page(page, 'login -> dashboard')

    # Searchable dropdowns: every .form-select is enhanced.
    page.goto(BASE + '/q/staff.directory/new', wait_until='domcontentloaded')
    page.wait_for_function(
        "() => document.querySelectorAll('.select2-container').length >= 1",
        timeout=30000)
    dropdowns = page.evaluate(
        "() => ({selects: document.querySelectorAll('select.form-select').length,"
        " enhanced: document.querySelectorAll('.select2-container').length})")
    assert dropdowns['enhanced'] >= 1, dropdowns
    print('  OK  dropdowns are searchable')

    # 2. Create a doctor (needed for appointment dropdown)
    page.goto(BASE + '/q/staff.directory/new', wait_until='domcontentloaded')
    # Select2 replaces the native selects; wait for enhancement before choosing
    # a role, otherwise a late initialisation can reset the value.
    page.wait_for_function(
        "() => document.querySelectorAll('.select2-container').length >= 1",
        timeout=30000)
    page.fill('input[name="first_name"]', 'Gregory')
    page.fill('input[name="last_name"]', 'House')
    page.fill('input[name="username"]', 'drhouse')
    page.fill('input[name="email"]', 'house@example.com')
    page.fill('input[name="employee_id"]', 'EMP-100')
    page.select_option('select[name="role_id"]', label='Doctor')
    page.check('input[name="is_active"]')
    with page.expect_navigation(wait_until='domcontentloaded'):
        page.click('#qrokflow-form button[type="submit"]', force=True)
    check_page(page, 'create doctor (staff)')

    # 3. Create a patient
    page.goto(BASE + '/q/patient.list/register', wait_until='domcontentloaded')
    page.fill('input[name="first_name"]', 'Jane')
    page.fill('input[name="last_name"]', 'Doe')
    page.fill('input[name="date_of_birth"]', '1990-05-12')
    page.select_option('select[name="gender"]', label='Female')
    page.fill('input[name="phone"]', '+1-555-0100')
    page.fill('input[name="email"]', 'jane.doe@example.com')
    page.fill('input[name="address_street"]', '1 Main St')
    page.fill('input[name="address_city"]', 'Testville')
    page.fill('input[name="address_state"]', 'TS')
    page.fill('input[name="address_zip_code"]', '12345')
    with page.expect_navigation(wait_until='domcontentloaded'):
        page.click('#qrokflow-form button[type="submit"]', force=True)
    check_page(page, 'create patient')
    assert 'Jane Doe' in page.content()
    patient_url = page.url
    patient_id = re.search(r'patient_id=(\d+)', patient_url).group(1)

    # 4. Appointment (patient preselected on the patient view page is not guaranteed; use dropdown)
    page.goto(BASE + '/q/clinical.appointments/new', wait_until='domcontentloaded')
    page.wait_for_function(
        "() => document.querySelectorAll('.select2-container').length >= 1",
        timeout=30000)
    fill_autocomplete(page, 'patient_id', 'Doe')
    select_contains(page, 'select[name="doctor_id"]', 'House')
    page.fill('input[name="appointment_date"]', '2026-11-25')
    page.dispatch_event('input[name="appointment_date"]', 'change')
    page.wait_for_function("document.querySelector('select[name=\"appointment_time\"]').options.length > 1")
    page.select_option('select[name="appointment_time"]', value='10:30')
    page.fill('input[name="duration_minutes"]', '30')
    page.select_option('select[name="appointment_type"]', label='Consultation')
    page.fill('textarea[name="notes"]', 'First visit')
    with page.expect_navigation(wait_until='domcontentloaded'):
        page.click('#qrokflow-form button[type="submit"]', force=True)
    check_page(page, 'create appointment')

    # 5. Medical record
    page.goto(BASE + '/q/clinical.records/new', wait_until='domcontentloaded')
    fill_autocomplete(page, 'patient_id', 'Doe')
    page.fill('textarea[name="chief_complaint"]', 'Headache')
    page.fill('input[name="blood_pressure"]', '120/80')
    page.fill('input[name="heart_rate"]', '72')
    page.fill('input[name="temperature"]', '36.7')
    page.fill('input[name="weight"]', '65')
    page.fill('input[name="height"]', '170')
    fill_autocomplete(page, 'primary_diagnosis', 'Tension headache', select=False)
    page.fill('input[name="primary_diagnosis_code"]', 'G44.2')
    page.fill('textarea[name="treatment_plan"]', 'Rest and hydration')
    page.click('[data-repeater-key="medications"] [data-add-row]')
    med_row = page.locator('[data-repeater-key="medications"] .repeater-row').last
    med_row.locator('[data-row-autocomplete="medications__name"]').fill('Paracetamol')
    med_row.locator('[data-row-autocomplete="medications__name"]').dispatch_event('change')
    page.fill('input[name="medication_dosage[]"]', '500mg')
    page.fill('input[name="medication_frequency[]"]', 'TID')
    page.fill('input[name="medication_duration[]"]', '3 days')
    page.fill('textarea[name="notes"]', 'Follow up in a week')
    with page.expect_navigation(wait_until='domcontentloaded'):
        page.click('#qrokflow-form button[type="submit"]', force=True)
    check_page(page, 'create medical record')

    # 6. Lab test
    page.goto(BASE + '/q/clinical.labs/order', wait_until='domcontentloaded')
    fill_autocomplete(page, 'patient_id', 'Doe')
    page.select_option('select[name="test_type"]', label='Complete Blood Count (CBC)')
    page.fill('textarea[name="notes"]', 'Routine screening')
    with page.expect_navigation(wait_until='domcontentloaded'):
        page.click('#qrokflow-form button[type="submit"]', force=True)
    check_page(page, 'create lab test')

    # 7. Bill with a quick-add service
    page.goto(BASE + '/q/financial.billing/new', wait_until='domcontentloaded')
    fill_autocomplete(page, 'patient_id', 'Doe')
    page.fill('input[name="invoice_date"]', '2026-11-24')
    page.click('[data-add-row]', force=True)
    page.wait_for_selector('input[name="service_name[]"]')
    page.fill('input[name="service_name[]"]', 'Outpatient consultation')
    page.fill('input[name="service_amount[]"]', '50')
    page.click('#qrokflow-form button[type="submit"]', force=True)
    page.wait_for_url(re.compile(r'/q/financial\.billing/view\?bill_id=\d+'), timeout=30000)
    page.wait_for_load_state('domcontentloaded')
    check_page(page, 'create bill')
    assert 'Bill' in page.content() and 'INV' in page.content()
    bill_url = page.url

    # 8. Payment (the bill page exposes Record Payment in the Actions menu)
    page.goto(bill_url, wait_until='domcontentloaded')
    page.click('button.dropdown-toggle:has-text("Actions")')
    page.click('a:has-text("Record Payment"), a:has-text("Payment")')
    page.wait_for_load_state('domcontentloaded')
    page.fill('input[name="payment_amount"]', '100')
    page.select_option('select[name="payment_method"]', index=1)
    page.fill('textarea[name="payment_notes"]', 'partial payment')
    with page.expect_navigation(wait_until='domcontentloaded'):
        page.click('#qrokflow-form button[type="submit"]', force=True)
    check_page(page, 'record payment')

    # 9. Role
    page.goto(BASE + '/q/staff.directory/role-new', wait_until='domcontentloaded')
    page.fill('input[name="name"]', 'Lab Technician')
    page.fill('input[name="description"]', 'Runs laboratory tests')
    page.check('input[name="perm_view_patients"]')
    with page.expect_navigation(wait_until='domcontentloaded'):
        page.click('#qrokflow-form button[type="submit"]', force=True)
    check_page(page, 'create role')

    # 10. Module
    page.goto(BASE + '/q/system.admin/module-new', wait_until='domcontentloaded')
    page.fill('input[name="name"]', 'laboratory')
    page.fill('input[name="display_name"]', 'Laboratory')
    page.fill('textarea[name="description"]', 'Laboratory module')
    page.fill('input[name="icon"]', 'fas fa-flask')
    page.fill('input[name="sort_order"]', '10')
    with page.expect_navigation(wait_until='domcontentloaded'):
        page.click('#qrokflow-form button[type="submit"]', force=True)
    check_page(page, 'create module')

    # 11. Dynamic table through the Qrokflow table builder
    page.goto(BASE + '/q/core.tables/new', wait_until='domcontentloaded')
    page.fill('input[name="name"]', 'vitals')
    page.fill('input[name="display_name"]', 'Vital Signs')
    page.fill('textarea[name="description"]', 'Vitals recorded per visit')
    with page.expect_navigation(wait_until='domcontentloaded'):
        page.click('#qrokflow-form button[type="submit"]', force=True)
    check_page(page, 'create dynamic table')
    assert 'table_id=' in page.url, page.url

    # 12. Add a field to the new dynamic table
    follow_link(page, 'a:has-text("Add field")')
    page.wait_for_load_state('domcontentloaded')
    page.fill('input[name="name"]', 'temperature')
    page.fill('input[name="display_name"]', 'Temperature')
    page.select_option('select[name="field_type"]', value='float')
    page.fill('input[name="display_order"]', '0')
    with page.expect_navigation(wait_until='domcontentloaded'):
        page.click('#qrokflow-form button[type="submit"]', force=True)
    check_page(page, 'add dynamic table field')

    # 13. Form builder creates a template through the Qrokflow form page
    page.goto(BASE + '/q/forms.builder/new', wait_until='domcontentloaded')
    page.fill('input[name="name"]', 'vitals_form')
    page.fill('input[name="display_name"]', 'Vitals Form')
    page.fill('textarea[name="description"]', 'Capture patient vitals')
    with page.expect_navigation(wait_until='domcontentloaded'):
        page.click('#qrokflow-form button[type="submit"]', force=True)
    check_page(page, 'create form template')
    form_id = re.search(r'form_id=(\d+)', page.url).group(1)

    # 13b. Add a textarea field and a file field.
    follow_link(page, 'a:has-text("Add field")')
    page.wait_for_load_state('domcontentloaded')
    page.select_option('select[name="field_type"]', value='textarea')
    page.fill('input[name="name"]', 'notes')
    page.fill('input[name="label"]', 'Notes')
    with page.expect_navigation(wait_until='domcontentloaded'):
        page.click('#qrokflow-form button[type="submit"]', force=True)
    check_page(page, 'add text form field')

    follow_link(page, 'a:has-text("Add field")')
    page.wait_for_load_state('domcontentloaded')
    page.select_option('select[name="field_type"]', value='file')
    page.fill('input[name="name"]', 'attachment')
    page.fill('input[name="label"]', 'Attachment')
    with page.expect_navigation(wait_until='domcontentloaded'):
        page.click('#qrokflow-form button[type="submit"]', force=True)
    check_page(page, 'add file form field')

    page.goto(BASE + f'/q/forms.builder/render?form_id={form_id}',
              wait_until='domcontentloaded')
    page.fill('textarea[name="notes"]', 'Uploaded from the E2E test')
    png = base64.b64decode(
        'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=')
    page.set_input_files('input[name="attachment"]', files=[{
        'name': 'dot.png', 'mimeType': 'image/png', 'buffer': png,
    }])
    with page.expect_navigation(wait_until='domcontentloaded'):
        page.click('#qrokflow-form button[type="submit"]', force=True)
    check_page(page, 'submit form with file upload')
    assert 'submitted' in page.inner_text('body').lower() or 'successful' in page.inner_text('body').lower()

    # 14. Visit the major list/report pages and assert they render cleanly
    for path, label in [
        ('/q/patient.list', 'patients list'),
        (f'/q/patient.workspace?patient_id={patient_id}', 'patient chart'),
        (f'/q/patient.workspace/vitals?patient_id={patient_id}', 'patient vitals chart'),
        (f'/q/patient.workspace/profile?patient_id={patient_id}', 'patient clinical profile'),
        ('/q/clinical.vitals', 'vital signs worklist'),
        (f'/q/patient.workspace/nursing?patient_id={patient_id}', 'patient nursing orders'),
        (f'/q/patient.workspace/medications?patient_id={patient_id}', 'patient medications'),
        (f'/q/patient.workspace/full-record?patient_id={patient_id}', 'patient full record'),
        (f'/q/patient.workspace/logs?patient_id={patient_id}', 'patient audit log'),
        (f'/q/patient.workspace/chat?patient_id={patient_id}', 'patient chat'),
        ('/q/care.chat', 'chat rooms'),
        ('/q/care.worklists', 'worklists'),
        ('/q/care.worklists/nursing', 'nursing worklist'),
        ('/q/care.worklists/administration', 'medication administration worklist'),
        ('/q/emergency.admissions', 'admissions'),
        ('/q/settings.catalogs', 'clinical catalogs'),
        ('/q/settings.operations', 'operations settings'),
        ('/q/settings.organisation', 'organisation settings'),
        ('/q/home.dashboard', 'dashboard queues'),
        ('/q/clinical.appointments', 'appointments list'),
        ('/q/clinical.records', 'medical records list'),
        ('/q/clinical.labs', 'lab tests list'),
        ('/q/financial.billing', 'billing list'),
        ('/q/accounting.core', 'accounting overview'),
        ('/q/accounting.core/accounts', 'chart of accounts'),
        ('/q/accounting.core/reports', 'trial balance'),
        ('/q/accounting.core/statement', 'account statements'),
        ('/q/staff.directory', 'staff list'),
        ('/q/staff.directory/roles', 'roles list'),
        ('/q/system.admin', 'modules list'),
        ('/q/system.admin/menu', 'menu management'),
        ('/q/system.admin/quick', 'quick actions'),
        ('/q/core.tables', 'dynamic tables list'),
        ('/q/forms.builder', 'forms list'),
        ('/q/reports.overview', 'reports dashboard'),
        ('/q/financial.billing/reports', 'financial report'),
        ('/q/reports.overview/activity', 'patient activity report'),
        ('/q/reports.overview/appointments', 'appointment report'),
        ('/q/reports.overview/audit', 'audit report'),
    ]:
        page.goto(BASE + path, wait_until='domcontentloaded')
        check_page(page, label)

    # 15. QF sidebar navigation should render (top-bar menu is intentionally empty)
    page.goto(BASE + '/', wait_until='domcontentloaded')
    nav = page.inner_text('.app-sidebar')
    assert 'Patients' in nav or 'Clinical' in nav, 'QF sidebar nav did not render'
    print('  OK  QF sidebar navigation rendered')

    page.screenshot(path=SCREENSHOT, full_page=True)

    # 16. Logout
    page.goto(BASE + '/auth/logout', wait_until='domcontentloaded')
    assert '/auth/login' in page.url
    print('  OK  logout')

    browser.close()

print('\nJS page errors:', len(errors))
for e in errors:
    print('  -', e)
print('HTTP >=400:', len(http_errors))
for s, u in http_errors[:10]:
    print('  -', s, u)
print('Console errors:', len(console_errors))
for c in console_errors[:10]:
    print('  -', c)

# CDN assets may be blocked in some sandboxes; only fail on app-route 4xx/5xx.
app_http_errors = [(s, u) for s, u in http_errors if BASE in u]
if errors or app_http_errors:
    print('\nE2E FAILED')
    sys.exit(1)
print('\nE2E PASSED')
