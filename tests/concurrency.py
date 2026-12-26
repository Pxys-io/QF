"""Concurrent write smoke test against the SQLite/WAL setup."""
import os
import sys
import threading

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DATABASE_URL', 'sqlite:///' + os.path.join(PROJECT_ROOT, 'instance', 'test.db'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.models import Patient

app.config['WTF_CSRF_ENABLED'] = False

RESULTS = []
LOCK = threading.Lock()


def worker(index):
    client = app.test_client()
    client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
                follow_redirects=True)
    r = client.post('/q/patient.list/action/patient.create', data={
        'first_name': f'Load{index}', 'last_name': 'Tester',
        'date_of_birth': '1991-01-01', 'gender': 'O',
        'email': f'load{index}@example.com',
    }, follow_redirects=True)
    body = r.get_data(as_text=True)
    ok = r.status_code < 400 and 'Error creating patient' not in body and 'database is locked' not in body
    with LOCK:
        RESULTS.append((index, r.status_code, ok))
    if not ok:
        print('FAILED', index, r.status_code, body[:300])


threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
for t in threads:
    t.start()
for t in threads:
    t.join()

failures = [x for x in RESULTS if not x[2]]
with app.app_context():
    created = Patient.query.filter(Patient.last_name == 'Tester').count()
print(f'requests: {len(RESULTS)}  failures: {len(failures)}  patients created: {created}')
if failures:
    raise SystemExit(1)
print('CONCURRENCY PASSED')
