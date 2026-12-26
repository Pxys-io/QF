import os, re, sys
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DATABASE_URL', 'sqlite:///' + os.path.join(PROJECT_ROOT, 'instance', 'test.db'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()

# login
r = client.post('/auth/login', data={'username':'admin','password':'admin123'}, follow_redirects=True)
print('login status', r.status_code, 'len', len(r.data))
assert b'Invalid username' not in r.data, 'login failed'

rules = sorted({str(r.rule) for r in app.url_map.iter_rules() if 'GET' in r.methods and '<' not in str(r.rule) and not str(r.rule).startswith('/static')})
fail = []
for rule in rules:
    if rule in ('/auth/logout',): continue
    resp = client.get(rule, follow_redirects=False)
    flag = 'OK' if resp.status_code < 400 else 'FAIL'
    if resp.status_code >= 400:
        fail.append((rule, resp.status_code))
    print(f'{flag:4} {resp.status_code} {rule}')
print('\nFAILURES:', fail)
