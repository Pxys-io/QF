import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ['DATABASE_URL'] = 'sqlite:////tmp/qf-integrations.db'
os.environ.setdefault('SECRET_KEY', 'test-secret')
os.environ.setdefault('QF_WEBHOOK_ALLOW_PRIVATE', '1')
# generous limits for tests; specific rate-limit tests set their own env
os.environ.setdefault('QF_RATELIMIT_LIMIT', '1000')

from app import app
from hms.extensions import db
from hms.services.qf_models import get_model


def reset_db():
    with app.app_context():
        try:
            db.drop_all()
        except Exception:
            db.session.rollback()
        db.create_all()
        # ensure a user exists for auth tests
        from hms.models import User
        from werkzeug.security import generate_password_hash
        if not User.query.filter_by(username='admin').first():
            u = User(username='admin', email='admin@example.com',
                     first_name='Admin', last_name='User',
                     password_hash=generate_password_hash('admin123'),
                     is_active=True)
            db.session.add(u)
            db.session.commit()


class Collector:
    def __init__(self):
        self.items = []
        self.status = 200
        self.body = b'{"ok":true}'

    def handler(self):
        parent = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get('Content-Length') or 0)
                body = self.rfile.read(length)
                parent.items.append({
                    'path': self.path,
                    'headers': {k: v for k, v in self.headers.items()},
                    'body': body,
                })
                self.send_response(parent.status)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(parent.body)

            def log_message(self, fmt, *args):
                return

        return H


def start_server(collector):
    server = HTTPServer(('127.0.0.1', 0), collector.handler())
    t = threading.Thread(target=server.handle_request)
    t.daemon = True
    t.start()
    return server, t


def start_multi_server(collector, count=5):
    server = HTTPServer(('127.0.0.1', 0), collector.handler())
    t = threading.Thread(target=lambda: [server.handle_request() for _ in range(count)])
    t.daemon = True
    t.start()
    return server, t


if __name__ == '__main__':
    reset_db()

    # --- signature + redaction ---
    with app.app_context():
        from hms.services.qf_integrations import sign_payload, verify_signature, encrypt_secret, decrypt_secret, redact
        body = b'{"hello":"world"}'
        ts = str(int(time.time()))
        sig = sign_payload('secret', ts, body)
        assert verify_signature('secret', ts, body, sig)
        assert not verify_signature('secret', ts, body + b'!', sig)
        assert not verify_signature('wrong', ts, body, sig)

        enc = encrypt_secret('top-secret')
        assert enc.startswith('enc:v1:')
        assert decrypt_secret(enc) == 'top-secret'
        assert decrypt_secret(None) is None

        red = redact({'Authorization': 'Bearer abc', 'token': 'x', 'nested': {'password': 'p', 'ok': 1}, 'name': 'n'})
        assert red['Authorization'] == '***redacted***'
        assert red['token'] == '***redacted***'
        assert red['nested']['password'] == '***redacted***'
        assert red['nested']['ok'] == 1
        assert red['name'] == 'n'
        print('ok - signature and redaction')

    # --- outbound webhook delivery + signed payload + secret redaction in stored delivery ---
    collector = Collector()
    server, t = start_server(collector)
    port = server.server_port
    with app.app_context():
        Sub = (get_model('WebhookSubscription') or get_model('WebhookSubscriptions'))
        Delivery = (get_model('WebhookDelivery') or get_model('WebhookDeliveries'))
        sub = Sub()
        sub.name = 'test.invoice'
        sub.event_selector = 'command.billing.*'
        sub.target_url = f'http://127.0.0.1:{port}/hook'
        sub.secret_ref = None
        sub.secret_encrypted = encrypt_secret('hook-secret')
        sub.headers_json = {'X-Custom': 'yes'}
        sub.payload_template = '{"event":"{{ event }}","id":"{{ payload.id }}"}'
        sub.is_active = True
        sub.tenant_key = 'default'
        sub.retry_max = 3
        sub.timeout_seconds = 5
        db.session.add(sub)
        db.session.commit()
        sub_id = sub.id

        from hms.services.qf_integrations import dispatch_event
        dispatch_event('command.billing.create', {'id': 42}, tenant_key='default', context={})
        db.session.commit()
        # wait for worker
        for _ in range(40):
            db.session.expire_all()
            row = Delivery.query.filter_by(subscription_id=sub_id).first()
            if row and row.status in ('delivered', 'dead_letter', 'retry'):
                break
            time.sleep(0.1)

        row = Delivery.query.filter_by(subscription_id=sub_id).first()
        assert row is not None, 'delivery created'
        # wait for delivered
        for _ in range(40):
            db.session.expire_all()
            row = db.session.get(Delivery, row.id)
            if row.status == 'delivered':
                break
            time.sleep(0.1)
        assert row.status == 'delivered', row.status
        assert row.response_status == 200
        assert row.attempt_count >= 1
        # secret not exposed
        assert 'hook-secret' not in json.dumps(row.request_headers or {}, default=str)
        assert row.request_headers.get('X-QF-Signature') == '***redacted***'
        assert row.request_headers.get('X-Custom') == 'yes'
        print('ok - outbound delivery signed and stored redacted')

    t.join(timeout=2)
    server.server_close()
    assert len(collector.items) == 1
    req = collector.items[0]
    got_body = req['body']
    hdrs = {k.lower(): v for k, v in req['headers'].items()}
    got_ts = hdrs.get('x-qf-timestamp')
    got_sig = hdrs.get('x-qf-signature')
    assert got_sig, hdrs
    with app.app_context():
        from hms.services.qf_integrations import verify_signature
        assert verify_signature('hook-secret', got_ts, got_body, got_sig)
    payload = json.loads(got_body.decode())
    assert payload['event'] == 'command.billing.create'
    assert payload['id'] == '42'
    print('ok - webhook signature verified on wire')

    # --- disabled subscription does not deliver ---
    collector2 = Collector()
    server2, t2 = start_server(collector2)
    with app.app_context():
        Sub = (get_model('WebhookSubscription') or get_model('WebhookSubscriptions'))
        Delivery = (get_model('WebhookDelivery') or get_model('WebhookDeliveries'))
        sub = Sub()
        sub.name = 'disabled.sub'
        sub.event_selector = 'command.*'
        sub.target_url = f'http://127.0.0.1:{server2.server_port}/hook'
        sub.is_active = False
        sub.tenant_key = 'default'
        db.session.add(sub)
        db.session.commit()
        from hms.services.qf_integrations import dispatch_event
        dispatch_event('command.anything', {'x': 1}, tenant_key='default')
        db.session.commit()
        time.sleep(0.3)
        count = Delivery.query.filter_by(subscription_name='disabled.sub').count()
        assert count == 0, count
        print('ok - disabled subscription not delivered')
    server2.server_close()

    # --- retry then dead-letter ---
    collector3 = Collector()
    collector3.status = 500
    collector3.body = b'fail'
    server3, t3 = start_multi_server(collector3, count=10)
    with app.app_context():
        Sub = (get_model('WebhookSubscription') or get_model('WebhookSubscriptions'))
        Delivery = (get_model('WebhookDelivery') or get_model('WebhookDeliveries'))
        sub = Sub()
        sub.name = 'failing.sub'
        sub.event_selector = 'event.fail'
        sub.target_url = f'http://127.0.0.1:{server3.server_port}/hook'
        sub.is_active = True
        sub.tenant_key = 'default'
        sub.retry_max = 2
        sub.timeout_seconds = 2
        db.session.add(sub)
        db.session.commit()
        from hms.services.qf_integrations import dispatch_event
        dispatch_event('event.fail', {'x': 1}, tenant_key='default')
        db.session.commit()
        # wait for dead letter
        row = None
        for _ in range(80):
            db.session.expire_all()
            row = Delivery.query.filter_by(subscription_name='failing.sub').first()
            if row and row.status == 'dead_letter':
                break
            time.sleep(0.2)
        assert row is not None
        assert row.status == 'dead_letter', (row.status, row.error, row.attempt_count)
        assert row.attempt_count >= 2
        assert row.dead_lettered_at is not None
        assert row.error
        print('ok - retries then dead-letter')

        # replay dead-lettered delivery
        collector3.status = 200
        collector3.body = b'{"ok":true}'
        # drain remaining server requests
        from hms.services.qf_integrations import replay_delivery
        # start one more handler for replay
        # server3 still has threads; just replay and handle manually
        # easiest: create a fresh server for replay
    server3.server_close()

    collector4 = Collector()
    server4, t4 = start_server(collector4)
    with app.app_context():
        Delivery = (get_model('WebhookDelivery') or get_model('WebhookDeliveries'))
        row = Delivery.query.filter_by(subscription_name='failing.sub').first()
        row.target_url = f'http://127.0.0.1:{server4.server_port}/hook'
        row.max_attempts = 2
        db.session.commit()
        from hms.services.qf_integrations import replay_delivery
        replay_delivery(row.id)
        for _ in range(40):
            db.session.expire_all()
            row2 = db.session.get(Delivery, row.id)
            if row2.status == 'delivered':
                break
            time.sleep(0.1)
        assert row2.status == 'delivered', row2.status
        print('ok - replay works')
    t4.join(timeout=2)
    server4.server_close()

    # --- inbound webhook signature + idempotency + command mapping ---
    with app.app_context():
        from hms.services.qf_integrations import receive_inbound, IntegrationError
        # source from yaml metadata: example.partner requires secret by default? we set no allow_unsigned and secret_ref env missing => should fail
        try:
            receive_inbound('example.partner', {'id': '1', 'message': 'hi'}, {'X-Idempotency-Key': 'k1'}, raw_body=b'{}')
            assert False, 'should have required signature/secret'
        except IntegrationError as e:
            assert 'secret' in str(e).lower() or 'signature' in str(e).lower()
        print('ok - inbound requires secret/signature')

        # create a signed source in DB via connector-style source using env secret
        os.environ['QF_INBOUND_TEST_SECRET'] = 'in-secret'
        # use a direct call with a fake source by monkeypatching load_inbound_sources
        import hms.services.qf_integrations as integ
        real = integ.load_inbound_sources
        integ.load_inbound_sources = lambda: {
            'testsrc': {
                'command': 'integrations.noop',
                'secret_ref': 'env:QF_INBOUND_TEST_SECRET',
                'signature_header': 'X-QF-Signature',
                'timestamp_header': 'X-QF-Timestamp',
                'idempotency_header': 'X-Idempotency-Key',
                'tenant_key': 'default',
                'mapping': {'external_id': '$.id', 'message': '$.message'},
            }
        }
        try:
            payload = {'id': 'ext-1', 'message': 'hello'}
            raw = json.dumps(payload).encode()
            ts = str(int(time.time()))
            sig = integ.sign_payload('in-secret', ts, raw)
            headers = {'X-QF-Signature': sig, 'X-QF-Timestamp': ts, 'X-Idempotency-Key': 'idem-1'}
            r1 = receive_inbound('testsrc', payload, headers, raw_body=raw)
            assert r1['status'] == 'processed'
            assert r1['idempotent'] is False
            assert r1['result']['ok'] is True
            # idempotent replay
            r2 = receive_inbound('testsrc', payload, headers, raw_body=raw)
            assert r2['idempotent'] is True
            assert r2['status'] == 'processed'
            print('ok - inbound signature + idempotency + command mapping')

            # bad signature
            bad_headers = {'X-QF-Signature': 'bad', 'X-QF-Timestamp': ts, 'X-Idempotency-Key': 'idem-2'}
            try:
                receive_inbound('testsrc', payload, bad_headers, raw_body=raw)
                assert False, 'should fail bad signature'
            except IntegrationError:
                pass
            print('ok - inbound rejects bad signature')
        finally:
            integ.load_inbound_sources = real

    # --- rate limit headers and 429 ---
    # use a fresh app client; set tight limit
    os.environ['QF_RATELIMIT_API_LIMIT'] = '2'
    os.environ['QF_RATELIMIT_API_WINDOW'] = '60'
    # clear buckets
    from hms.services import qf_rate_limit
    qf_rate_limit._BUCKETS.clear()
    client = app.test_client()
    # login to get auth? /api/auth/token is auth class; use api endpoint
    # call /api/entities (may 401 but still rate limited after middleware)
    # need to auth - easier to use /api/health which is exempt? no /api/health is under /api so class api, but our classifier exempts /health not /api/health
    # /api/health path is /api/health -> startswith /api/ so class api, not exempt.
    headers = {}
    # get a token
    resp = client.post('/api/auth/token', json={'username': 'admin', 'password': 'admin123'})
    # login may fail if password differs; try common test creds
    if resp.status_code != 200:
        # try seeded admin password
        resp = client.post('/api/auth/token', json={'username': 'admin', 'password': 'admin'})
    if resp.status_code == 200:
        token = resp.get_json().get('token') or resp.get_json().get('access_token')
        headers = {'Authorization': f'Bearer {token}'}
    # make requests
    r1 = client.get('/api/entities', headers=headers)
    r2 = client.get('/api/entities', headers=headers)
    r3 = client.get('/api/entities', headers=headers)
    # r1/r2 may be 200 or 401 depending on auth, but should have rate limit headers
    assert 'X-RateLimit-Limit' in r2.headers
    assert 'X-RateLimit-Remaining' in r2.headers
    assert 'X-RateLimit-Reset' in r2.headers
    assert r3.status_code == 429, (r3.status_code, r3.get_json())
    assert r3.headers.get('Retry-After') is not None
    body = r3.get_json()
    assert body['error'] == 'Rate limit exceeded'
    assert 'retry_after' in body
    print('ok - rate limit headers and 429')

    print('QF_INTEGRATIONS_OK')
