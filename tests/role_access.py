"""Role-based access checks for seeded roles."""
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DATABASE_URL', 'sqlite:///' + os.path.join(PROJECT_ROOT, 'instance', 'test.db'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import Role, User
from werkzeug.security import generate_password_hash

app.config['WTF_CSRF_ENABLED'] = False

USERS = {
    'doctor': ('Doctor', 'doctor123'),
    'nurse': ('Nurse', 'nurse123'),
    'reception': ('Receptionist', 'reception123'),
    'basic': ('User', 'user123'),
}

with app.app_context():
    for username, (role_name, password) in USERS.items():
        role = Role.query.filter_by(name=role_name).first()
        user = User.query.filter_by(username=username).first()
        if not user:
            user = User(username=username, email=f'{username}@hms.local',
                        first_name=username.title(), last_name='Tester',
                        employee_id=f'EMP-{username.upper()}',
                        password_hash=generate_password_hash(password),
                        role_id=role.id, active=True)
            db.session.add(user)
        else:
            user.role_id = role.id
            user.active = True
            user.password_hash = generate_password_hash(password)
    db.session.commit()


def client_for(username, password):
    c = app.test_client()
    r = c.post('/auth/login', data={'username': username, 'password': password},
               follow_redirects=True)
    assert b'Invalid username or password' not in r.data, f'{username} login failed'
    return c


def status(client, path):
    return client.get(path, follow_redirects=False).status_code


EXPECTED = {
    'doctor': {
        'allowed': ['/q/patient.list', '/q/patient.list/register', '/q/clinical.appointments/new',
                    '/q/clinical.records/new', '/q/clinical.labs/order',
                    '/q/staff.directory', '/q/reports.overview', '/q/forms.builder'],
        'denied': ['/q/system.admin', '/q/staff.directory/new', '/q/staff.directory/role-new',
                   '/q/financial.billing/new', '/q/core.tables'],
    },
    'nurse': {
        'allowed': ['/q/patient.list', '/q/patient.list/register', '/q/clinical.appointments/new',
                    '/q/clinical.records/new', '/q/clinical.labs',
                    '/q/staff.directory'],
        'denied': ['/q/system.admin', '/q/staff.directory/new', '/q/reports.overview',
                   '/q/financial.billing/new', '/q/core.tables'],
    },
    'reception': {
        'allowed': ['/q/patient.list', '/q/patient.list/register', '/q/clinical.appointments/new',
                    '/q/financial.billing/new', '/q/financial.billing'],
        'denied': ['/q/system.admin', '/q/staff.directory/new', '/q/reports.overview',
                   '/q/clinical.records/new', '/q/clinical.labs/order',
                   '/q/core.tables'],
    },
    'basic': {
        'allowed': ['/q/patient.list'],
        'denied': ['/q/patient.list/register', '/q/clinical.appointments/new',
                   '/q/clinical.records/new', '/q/financial.billing',
                   '/q/staff.directory', '/q/reports.overview', '/q/core.tables'],
    },
}

failures = []
for username, (role_name, password) in USERS.items():
    c = client_for(username, password)
    spec = EXPECTED[username]
    for path in spec['allowed']:
        code = status(c, path)
        ok = code in (200, 302)  # 302 may be a permitted redirect (e.g. aliases)
        print(f"{'OK ' if ok else 'FAIL'} {username:10} allowed {code} {path}")
        if not ok:
            failures.append((username, 'allowed', path, code))
    for path in spec['denied']:
        code = status(c, path)
        ok = code in (302, 403)
        print(f"{'OK ' if ok else 'FAIL'} {username:10} denied  {code} {path}")
        if not ok:
            failures.append((username, 'denied', path, code))

if failures:
    print('\nROLE ACCESS FAILURES:', failures)
    sys.exit(1)
print('\nROLE ACCESS PASSED')
